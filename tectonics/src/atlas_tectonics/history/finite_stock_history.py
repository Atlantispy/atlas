"""Chronological W08 finite stocks, exact regime events and atomic restart.

Prescribed affine regional footprints and homogeneous finite material stocks.
Steady wedge temperature is a separate accepted diagnostic, not a transient heat
history. A regime label never supplies missing kinematics or a continental law.
"""
from contextlib import nullcontext
from dataclasses import dataclass
import hashlib
import json
import math
import threading
from time import perf_counter

import numpy as np

from atlas_tectonics._validation import TectonicsError, scalar, frozen, _immutable_view, _float_quanta, _quanta_float
from atlas_tectonics._validation import within_budget
from . import _stock_funding as _history
from atlas_tectonics.materials.materials import _json, _name
from atlas_tectonics.planet.geometry import PlanarGeometry
from atlas_tectonics.integration.resources import select_budget
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.resources import _budget_statistics
from atlas_tectonics.integration.resources import check_event_or_callable
from atlas_tectonics.integration.resources import json_sha256
from atlas_tectonics.integration.reuse import ExecutionContext, content_record
from atlas_tectonics.mechanics.stokes_execution import _native_operation
from atlas_tectonics.plates.transform import AffineMotionInterval, PreparedAffineMotion
from atlas_tectonics.history.finite_stock_inventory import W08Inventory, advance_magmatic, advance_retirement
from atlas_tectonics.history.regional_stock_observations import _regional_view
from atlas_tectonics.subduction.materials import RetirementExhaustionError
from atlas_tectonics.thermal.magmatic_transfer import MagmaticExhaustionError


CAP = 128*1024**2
REGIMES = ('shortening', 'transform', 'oblique', 'subduction', 'magmatism', 'cessation')
OWNERS = dict(material='w08-finite-inventory', geometry='w08-affine-region',
              thermal='stored-enthalpy-not-extra-heating', load='current-minus-reference-column-mass',
              emplacement='terminal-stock-view-not-second-inventory')


def _array_id(a):
    h = hashlib.sha256(_json((a.shape, a.dtype.str)))
    h.update(a.tobytes())
    return h.hexdigest()


@dataclass(frozen=True, init=False)
class RegimeInterval:
    """One supplied constant-forcing interval; transitions occur at its start."""
    end_time_s: float
    regime: str
    source_id: str
    _record: bytes

    def __init__(self, end_time_s, regime, source_id, *, transition=None,
                 motion=None, retirement=None, magmatism=None):
        _name(source_id, 'regime source')
        end = scalar(end_time_s, 'regime end')
        if motion is not None:
            m = AffineMotionInterval(end, motion['gradient_s'], motion['velocity_m_s'],
                                     motion['anchor_m'], source_id)
            motion_descriptor = m.descriptor()
            motion = {k:motion_descriptor[k] for k in motion}
        for value, keys, label in ((retirement, {'selected_node_ids','destination_ids','parameters'}, 'retirement'),
                (magmatism, {'selected_node_ids','rates_kg_s','heat_w'}, 'magmatism')):
            if value is not None and (type(value) is not dict or set(value) != keys):
                raise TectonicsError(label+' needs an exact explicit input contract')
        if transition is not None:
            keys = {'event_id','from_regime','to_regime','boundary_id','geometry_policy',
                    'polarity','coupling_source','kinematics_source','thermal_source'}
            for k,v in transition.items(): _name(v, 'transition '+k)
        record = dict(end_time_s=end,regime=regime,source_id=source_id,transition=transition,
                      motion=motion,retirement=retirement,magmatism=magmatism)
        record_bytes = _json(record)
        if len(record_bytes) > 131072: raise TectonicsError('regime input metadata exceeds128KiB')
        for k,v in dict(end_time_s=end,regime=regime,source_id=source_id,_record=record_bytes).items():
            object.__setattr__(self,k,v)

    def descriptor(self): return json.loads(self._record)


@dataclass(frozen=True)
class W08Output:
    inventory: W08Inventory
    polygons: tuple
    reference_polygons: tuple
    deformation_gradient: np.ndarray
    regional: object
    interval_index: int
    checkpoint_id: str
    _receipt: bytes

    def descriptor(self): return json.loads(self._receipt)

    @property
    def output_id(self):
        return self._output_id(_array_id(self.deformation_gradient))

    def _output_id(self, deformation_digest):
        return json_sha256(content_record(dict(receipt=self.descriptor(),inventory=self.inventory.inventory_id,
                          geometry=[g.geometry_id for g in self.polygons],
                          reference=[g.geometry_id for g in self.reference_polygons],
                          deformation=deformation_digest)), _json)


class W08ExhaustionError(TectonicsError):
    """The valid finite-stock endpoint was committed; no continuation invented."""
    def __init__(self,output):
        self.output=output
        self.exhaustion_time_s=output.inventory.time_s
        super().__init__('W08 stopped at exact finite-stock exhaustion at '+repr(self.exhaustion_time_s)+
                         ' s; the endpoint is retained, but continuation needs a supplied next event')


class PreparedW08Workflow:
    """Serial physical owner; retains only one output and one prepared motion.

    Checkpoints exist only after complete event intervals. Observation requests
    cannot create half-applied transitions. Reopening a store verifies the chain
    before continuing from its last endpoint, without re-evaluating its transfers.
    """
    def __init__(self, initial, region, intervals, *, source_id, thermodynamics=None,
                 store=None, budget=None, cancel=None):
        if type(intervals) is not tuple or not intervals or any(type(i) is not RegimeInterval for i in intervals):
            raise TectonicsError('at least one complete event interval required')
        _name(source_id,'workflow source')
        self._history_enabled = (isinstance(budget, WorkBudget)
                                 and getattr(budget, '_w08_history_qualification', False) is True)
        if self._history_enabled:
            _schedule_decode = _history.Hold(2*_history.GRAPH+_history.PARSE, budget,
                                              category='w08-schedule-decode')
        previous = None; events = set()
        for interval in intervals:
            d = interval.descriptor(); t = d['transition']
            if previous is None:
                if t is not None: raise TectonicsError('initial regime has no preceding workflow regime')
            elif previous != interval.regime and t is None:
                raise TectonicsError('regime changes require a dated transition')
            if t is not None:
                events.add(t['event_id'])
            if d['retirement'] is not None:
                pass
            _,previous = interval.end_time_s,interval.regime
        self._resource = WorkBudget(CAP,parent=select_budget(budget))
        if store is not None: within_budget(self._resource,store._budget, 'call budget must descend from the prepared run budget')
        self._owner = threading.get_ident(); self._closed = self._active = False
        self.initial,self.region,self.intervals,self.store = initial,region,intervals,store
        self.thermodynamics = thermodynamics
        self._context = self._motion = self._guard = self._current_guard = None
        self._current = None
        self._stats = dict(computed_intervals=0,restored_outputs=0,latest_hits=0,
                           physics_seconds=0.,storage_seconds=0.)
        prepared = 2*1024**2+4*initial.nbytes+region.nbytes+sum(len(i._record) for i in intervals)
        if self._history_enabled:
            self._guard = self._history_hold(prepared, 'w08-workflow-prepared')
        else:
            self._guard = self._resource.reserve(prepared, category='w08-workflow-prepared')
            self._guard.__enter__()
        try:
            self._context = ExecutionContext('scipy'); self.execution_id = self._context.identity
            # Validates represented owners before any state is accepted.
            _regional_view(region, initial, region.polygons, initial, None, self._resource, cancel, emit=False)
            # The preparation allowance covers this schedule during affine setup.
            histories, schedule = [], []
            for i in intervals:
                descriptor = d if i is interval else i.descriptor()
                schedule.append(descriptor)
                m = descriptor['motion'] or dict(gradient_s=[[0.,0.],[0.,0.]],velocity_m_s=[0.,0.],anchor_m=[0.,0.])
                histories.append(AffineMotionInterval(i.end_time_s,**m,source_id=i.source_id))
            self._motion = PreparedAffineMotion(region.polygons,tuple(histories),parcel_ids=region.parcel_ids,
                time_s=initial.time_s,source_id=source_id,budget=self._resource,cancel=cancel)
            self._history_binding_funds = self._history_hold(_history.GRAPH, 'w08-history-prepared-binding')
            _binding_scratch = self._history_hold(_history.ENCODE+_history.BODY+_history.PARSE,
                                                   'w08-history-binding-scratch')
            self._binding = dict(schema='atlas.w08-workflow.v1',source_status='WORKING NON-CANON',
                source_id=source_id,initial_id=initial.inventory_id,region_id=region.region_id,
                intervals=schedule,execution=self.execution_id,
                thermodynamics=None if thermodynamics is None else thermodynamics.thermodynamics_id,
                owners=OWNERS,limits=dict(work_bytes=CAP,native_threads=1))
            self.plan_id = json_sha256(content_record(self._binding), _json)
            self._check(cancel)
        except BaseException:
            # Drop the staged graph before close releases the ordinary preparation lease.
            schedule = descriptor = m = None
            self.close(); raise

    def _history_hold(self, size, category):
        if self._history_enabled:
            return _history.Hold(size, self._resource, category=category)
        return None

    def _retain_workspace(self, size, category):
        if self._history_enabled:
            return _history.retained_context(size, self._resource, category=category)
        return self._resource.reserve(size, category=category)

    def _fund_store(self, caller_holds):
        if self._history_enabled:
            return _history.bind(self.store, '_w08_history_holds', caller_holds)
        return nullcontext()

    def _output_receipt(self, record):
        # Keep the emitted bytes paid if later materialisation or admission fails.
        charge = self._history_hold(_history.BODY+_history.ENCODE, 'w08-history-issued-receipt')
        raw = _json(record)
        if charge is not None:
            charge.resize(64+len(raw))
        return raw, charge

    def _stopped(self, out):
        _descriptor_work = self._history_hold(_history.GRAPH+_history.PARSE, 'w08-history-stop-decode')
        return out.descriptor()['stopped_at_exhaustion']

    def _check(self,cancel=None):
        check_event_or_callable(cancel, 'constitutive work cancelled')

    _reentrant_message = 'reentrant W08 spending refused'
    _operation = _native_operation

    def _index(self,index):
        return index

    def checkpoint_id(self,index):
        return json_sha256(dict(plan=self.plan_id,index=index), _json)

    statistics = _budget_statistics

    def _validate(self,out,*,issued_here=False):
        _validation_work = self._history_hold(2*_history.GRAPH+_history.PARSE+_history.NUMERIC,
                                               'w08-history-validation')
        i = out.interval_index; d = out.descriptor(); inv = out.inventory
        if inv.node_kinds != self.initial.node_kinds or inv.time_s != d['end_time_s']:
            raise TectonicsError('restored inventory catalogue/time/thermal provenance mismatch')
        if (d['owners'] != OWNERS or d['plan_id'] != self.plan_id or d['execution'] != self.execution_id or
                d['interval_index'] != i or d['phase'] != 'complete'):
            raise TectonicsError('incomplete or wrong-owner event checkpoint')
        for j in range(len(inv.component_ids)):
            values = [*inv.component_mass_kg[:,j], *(-self.initial.component_mass_kg[:,j])]
            if abs(math.fsum(values)) > 128*np.finfo(float).eps*math.fsum(map(abs,values)):
                raise TectonicsError('cross-regime component account does not close')
        q = scalar(d['cumulative_external_heat_j'],'booked heat')
        aq = scalar(d['cumulative_absolute_heat_j'],'absolute heat',nonnegative=True)
        values = [*inv.enthalpy_j,*(-self.initial.enthalpy_j),-q]
        if abs(math.fsum(values)) > 128*np.finfo(float).eps*(math.fsum(map(abs,values))+aq):
            raise TectonicsError('cross-regime enthalpy account does not close')
        if not issued_here:
            self._motion.evaluate(inv.time_s)

    def _compute(self,index,parent,cancel):
        specification_funds = self._history_hold(_history.GRAPH+_history.PARSE, 'w08-history-interval-spec')
        s = self.intervals[index]; spec = self._binding['intervals'][index]
        if specification_funds is not None:
            specification_funds.resize(_history.GRAPH)
        inv = self.initial if parent is None else parent.inventory
        duration = s.end_time_s-inv.time_s
        a = spec['retirement']; m = spec['magmatism']; receipt = None; stopped=False
        # The declared interval end is published as is (shared end-time rule);
        # an exhaustion event ends at its derived start+duration instead.
        def transfer(dt,end=None):
            if a is not None:
                return advance_retirement(inv,tuple(a['selected_node_ids']),tuple(a['destination_ids']),dt,
                    source_id=s.source_id,parameters=a['parameters'],end_time_s=end,
                    budget=self._resource,cancel=cancel)
            return advance_magmatic(inv,tuple(m['selected_node_ids']),m['rates_kg_s'],dt,
                    source_id=s.source_id,heat_w=m['heat_w'],thermodynamics=self.thermodynamics,
                    context=self._context,end_time_s=end,budget=self._resource,cancel=cancel)
        if a is not None or m is not None:
            adapter_funds = self._history_hold(3*_history.GRAPH+_history.PARSE+_history.ENCODE+
                                               _history.BODY+_history.NUMERIC, 'w08-history-adapter-receipt')
            try: candidate,receipt=transfer(duration,s.end_time_s)
            except (RetirementExhaustionError,MagmaticExhaustionError) as exhausted:
                duration=exhausted.exhaustion_duration_s
                if duration<=0: raise
                # The rejected branch did not spend anything. Compute exactly
                # once up to its declared feasibility event, publish, then stop.
                candidate,receipt=transfer(duration);stopped=True
            if adapter_funds is not None:
                adapter_funds.resize(_history.GRAPH)
            inv=candidate
            # An exhaustion whose derived end start+duration rounds onto the
            # declared end completes the interval, exactly as an exhaustion whose
            # duration equals end-start does; the schedule continues from there.
            if stopped and inv.time_s == s.end_time_s: stopped=False
        else:
            inv = inv.retime(s.end_time_s,source_id=s.source_id,budget=self._resource,cancel=cancel)
        motion = self._motion.evaluate(inv.time_s,cancel=cancel)
        view = self.region.regional_view(inv,motion.polygons,reference_inventory=self.initial,
                                       budget=self._resource,cancel=cancel)
        _assembly_funds = self._history_hold(3*_history.GRAPH+_history.PARSE+_history.ENCODE+
                                             _history.BODY+_history.NUMERIC, 'w08-history-assembly')
        prior = None if parent is None else parent.descriptor()
        # Exact running totals, so the published heat is the correctly rounded sum of every entry so far.
        heat, absolute = (0,0) if prior is None else (int(prior['external_heat_quanta']),int(prior['absolute_heat_quanta']))
        for value in () if receipt is None else receipt['external_heat_j']:
            quanta = _float_quanta(value)
            heat += quanta; absolute += abs(quanta)
        steps = 1 if m is None else receipt['kernel']['accepted_intervals']
        accepted = (0 if prior is None else prior['accepted_intervals'])+steps
        record = dict(schema='atlas.w08-output.v2',source_status='WORKING NON-CANON',
            plan_id=self.plan_id,execution=self.execution_id,owners=OWNERS,
            interval_index=index,phase='complete',regime=s.regime,
            start_time_s=self.initial.time_s if index==0 else self.intervals[index-1].end_time_s,
            end_time_s=inv.time_s,stopped_at_exhaustion=stopped,parent_output_id=None if parent is None else parent.output_id,
            event_id=None if spec['transition'] is None else spec['transition']['event_id'],
            exhausted_node_ids=[n for n,m,old in zip(inv.node_ids,inv.mass_kg,self.initial.mass_kg) if m==0 and old>0],
            cumulative_external_heat_j=_quanta_float(heat),cumulative_absolute_heat_j=_quanta_float(absolute),
            external_heat_quanta=str(heat),absolute_heat_quanta=str(absolute),
            accepted_intervals=accepted,transfer=receipt)
        raw, receipt_funds = self._output_receipt(record)
        out = W08Output(inv,motion.polygons,self.region.polygons,frozen(motion.deformation_gradient),view,
                         index,self.checkpoint_id(index),raw)
        if receipt_funds is not None:
            object.__setattr__(out,'_issued_receipt_funds',receipt_funds)
        return out

    def _pack(self,out):
        funds = self._history_hold(2*_history.GRAPH+_history.PARSE+_history.ENCODE+
                                   _history.BODY+_history.NUMERIC, 'w08-history-packed-header')
        arrays = dict(components=out.inventory.component_mass_kg,enthalpy=out.inventory.enthalpy_j,
                      formation=out.inventory.formation_time_s,deformation=out.deformation_gradient,
                      reference_components=self.initial.component_mass_kg,reference_enthalpy=self.initial.enthalpy_j)
        for prefix,polygons in (('current',out.polygons),('reference',out.reference_polygons)):
            for j,g in enumerate(polygons): arrays[prefix+'_'+str(j)] = np.frombuffer(g.wkb,dtype=np.uint8)
        header = dict(schema='atlas.w08-checkpoint.v2',plan_id=self.plan_id,execution=self.execution_id,
            index=out.interval_index,checkpoint_id=out.checkpoint_id,parent_checkpoint_id=(
                None if out.interval_index==0 else self.checkpoint_id(out.interval_index-1)),
            output_id=out.output_id,inventory=out.inventory.descriptor(),receipt=out.descriptor(),
            arrays={k:_array_id(v) for k,v in arrays.items()})
        packed = dict(header,content_id=json_sha256(header, _json))
        if funds is not None:
            funds.resize(_history.GRAPH+_history.NUMERIC)
            caller_holds = getattr(self,'_w08_history_pack_holds',None)
            if caller_holds is not None:
                caller_holds.append(funds)
        return arrays,packed

    def _header(self,index,meta,parent,key,parent_key):
        _header_funds = self._history_hold(_history.GRAPH+_history.PARSE+_history.ENCODE+
                                            _history.BODY, 'w08-history-header-verification')
        header = {k:v for k,v in meta.items() if k!='content_id'}
        r = meta['receipt']
        if (meta['schema'] != 'atlas.w08-checkpoint.v2' or meta['plan_id'] != self.plan_id or
                meta['execution'] != self.execution_id or meta['index'] != index or
                meta['checkpoint_id'] != key or meta['content_id'] != json_sha256(header, _json) or
                meta['parent_checkpoint_id'] != parent_key or
                type(r) is not dict or r.get('parent_output_id') != parent or
                r.get('phase') != 'complete' or r.get('interval_index') != index or
                r.get('owners') != OWNERS):
            raise TectonicsError('stale, partial or misbound W08 checkpoint')

    def _scan(self,end,cancel,holds=None):
        latest,meta,parent,_ = -1,None,None,False
        latest_key = parent_key = None
        latest_holds = []
        for i in range(end+1):
            check_event_or_callable(cancel, 'constitutive work cancelled')
            candidate_holds = []
            key = self.checkpoint_id(i)
            with self._fund_store(candidate_holds):
                candidate = self.store.metadata(key)
            if candidate is None: continue
            self._header(i,candidate,parent,key,parent_key)
            latest,meta,parent = i,candidate,candidate['output_id']
            latest_key = parent_key = key
            latest_holds = candidate_holds
        if holds is not None:
            holds.extend(latest_holds)
        return latest,meta,latest_key

    def _restore(self,index,meta,cancel,key):
        # Store.get accounts decode work, not the caller-retained arrays after it
        # returns. Keep their known bounded shapes plus regional observation and
        # validation scratch admitted for the whole restore transaction.
        size = (8*self.initial.nbytes+4*self.region.nbytes+2*1024**2+
                32*len(self.region.node_ids)*len(self.region.parcel_ids)*len(self.initial.component_ids))
        with self._retain_workspace(size,'w08-restore-retained-and-scratch') as _restore_funds:
            out = self._restore_payload(index,meta,cancel,key)
            if self._history_enabled:
                self._output_guard(out,restored_reference=True)
            return out

    def _restore_payload(self,index,meta,cancel,key):
        loaded_holds = []
        with self._fund_store(loaded_holds):
            arrays = self.store.get(key,budget=self._resource)
        _restore_conversion = self._history_hold(_history.NUMERIC, 'w08-history-restore-conversion')
        if arrays is None or set(arrays) != set(meta['arrays']):
            raise TectonicsError('corrupt, partial or changed W08 checkpoint arrays')
        verified_deformation = deformation_digest = None
        for k,a in arrays.items():
            digest = _array_id(a)
            if k == 'deformation':
                verified_deformation = _immutable_view(a, compact=True)
                deformation_digest = digest
        d = meta['inventory']
        inv = W08Inventory(tuple(d['node_ids']),tuple(d['node_kinds']),tuple(d['component_ids']),
            arrays['components'],arrays['enthalpy'],source_id=d['source_id'],enthalpy_source=d['enthalpy_source'],
            time_s=d['time_s'],formation_time_s=arrays['formation'],origin_ids=tuple(d['origin_ids']),
            budget=self._resource,cancel=cancel)
        count = len(self.region.polygons)
        current = tuple(PlanarGeometry.from_wkb(arrays['current_'+str(j)].tobytes(),
            frame_id=self.region.polygons[0].frame_id,budget=self._resource) for j in range(count))
        def reference_parcel(j, issued):
            raw = arrays['reference_'+str(j)].tobytes()
            if raw == issued.wkb:
                return issued
            return PlanarGeometry.from_wkb(raw, frame_id=self.region.frame_id, budget=self._resource)
        reference = tuple(reference_parcel(j, g) for j,g in enumerate(self.region.polygons))
        view = self.region.regional_view(inv,current,reference_inventory=self.initial,
                                        budget=self._resource,cancel=cancel)
        raw, receipt_funds = self._output_receipt(meta['receipt'])
        reuse_digest = verified_deformation is not None
        deformation = verified_deformation if reuse_digest else arrays['deformation']
        out = W08Output(inv,current,reference,frozen(deformation),view,index,
                        key,raw)
        if receipt_funds is not None:
            object.__setattr__(out,'_issued_receipt_funds',receipt_funds)
        del a, verified_deformation, deformation, arrays, loaded_holds
        _identity_funds = self._history_hold(_history.GRAPH+_history.PARSE+_history.ENCODE+
                                            _history.BODY, 'w08-history-restored-identity')
        out._output_id(deformation_digest) if reuse_digest else out.output_id
        del _identity_funds
        self._validate(out); self._stats['restored_outputs'] += 1
        return out

    def _output_guard(self,out,*,restored_reference=False):
        if self._history_enabled:
            guard = getattr(out,'_history_output_funds',None)
            if guard is not None:
                return guard
        size = (4*out.inventory.nbytes+out.deformation_gradient.nbytes+len(out._receipt)+
                sum(g.retained_bytes for g in out.polygons)+getattr(out.regional,'nbytes',0)+65536)
        if self._history_enabled:
            if restored_reference:
                # A restored output can retain its references after the plan is released.
                size += sum(g.retained_bytes for g in out.reference_polygons)
            guard = self._history_hold(size,'w08-latest-output')
            object.__setattr__(out,'_history_output_funds',guard)
            if hasattr(out,'_issued_receipt_funds'):
                object.__delattr__(out,'_issued_receipt_funds')
            return guard
        guard = self._resource.reserve(size,category='w08-latest-output'); guard.__enter__()
        return guard

    def _adopt(self,out,guard=None):
        if guard is None: guard=self._output_guard(out)
        old = self._current_guard
        self._current,self._current_guard = out,guard
        if old is not None and not self._history_enabled: old.__exit__(None,None,None)

    def load(self,index,*,checkpoint_id=None,cancel=None):
        with self._operation(cancel):
            if self.store is None:
                return self._current if self._current and self._current.interval_index==index else None
            meta_holds = []
            last,meta,key = self._scan(index,cancel,meta_holds)
            if last != index: return None
            out = self._restore(index,meta,cancel,key)
            del meta, meta_holds
            self._adopt(out); return out

    def run(self,*,through=None,cancel=None):
        end = len(self.intervals)-1 if through is None else through
        with self._operation(cancel):
            current = self._current
            if current is not None and current.interval_index==end and self.store is None:
                if self._stopped(current): raise W08ExhaustionError(current)
                self._stats['latest_hits'] += 1; return current
            if self.store is not None:
                meta_holds = []
                last,meta,key = self._scan(end,cancel,meta_holds)
                current = None if last<0 else self._restore(last,meta,cancel,key)
                del meta, meta_holds
                if current is not None: self._adopt(current)
            elif current is not None and current.interval_index>end:
                raise TectonicsError('earlier outputs are not retained; use an explicit checkpoint store')
            first = 0 if current is None else current.interval_index+1
            if current is not None and self._stopped(current):
                raise W08ExhaustionError(current)
            for index in range(first,end+1):
                self._check(cancel); started = perf_counter()
                with self._retain_workspace(8*self.initial.nbytes+4*1024**2,'w08-step-scratch') as _step_funds:
                    candidate = self._compute(index,current,cancel)
                    pending_guard=self._output_guard(candidate)
                    try:
                        if type(self) is PreparedW08Workflow:
                            self._validate(candidate,issued_here=True)
                        self._stats['physics_seconds'] += perf_counter()-started
                        if self.store is not None:
                            started = perf_counter()
                            pack_holds = []
                            scope = (_history.bind(self,'_w08_history_pack_holds',pack_holds)
                                     if self._history_enabled else nullcontext())
                            with scope:
                                arrays,meta = self._pack(candidate)
                            with self._fund_store(pack_holds):
                                self.store.put(candidate.checkpoint_id,arrays,meta,budget=self._resource,cancel=cancel,
                                               publication_check=lambda:self._check(cancel))
                            del arrays, meta, pack_holds
                            self._stats['storage_seconds'] += perf_counter()-started
                        self._check(cancel); self._adopt(candidate,pending_guard); pending_guard=None
                    finally:
                        if pending_guard is not None and not self._history_enabled:
                            pending_guard.__exit__(None,None,None)
                    self._stats['computed_intervals'] += 1; current = candidate
                    if self._stopped(current): raise W08ExhaustionError(current)
                del _step_funds
            return current

    def close(self):
        if self._closed: return
        self._closed = True
        try:
            if self._motion is not None: self._motion.close()
            if self._context is not None: self._context.close()
        finally:
            if self._current_guard is not None and not self._history_enabled:
                self._current_guard.__exit__(None,None,None)
            self._current = None
            self._current_guard = None
            if self._guard is not None and not self._history_enabled:
                self._guard.__exit__(None,None,None)

    def __enter__(self): self._check(); return self
    def __exit__(self,*_): self.close()
