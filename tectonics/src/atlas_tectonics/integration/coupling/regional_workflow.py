"""Atomic retained-region workflow with a frozen, explicitly dormant source.

This is a regional branch, not a global plate clock or a return to rigid columns.
Native ArrayStore transactions own publication, compression and deduplication.
SPDX-License-Identifier: AGPL-3.0-only
"""
from dataclasses import dataclass
from contextlib import contextmanager, ExitStack, nullcontext
from fractions import Fraction
import hashlib
import json
from atlas_shared.execution import profiling as TIMING
from atlas_tectonics._private.codecs import compact_restart_patch as _RESTART
from atlas_tectonics._private.integration.geometry import spatial_records_patch as _COMPACT_RECORDS
from atlas_tectonics._private.integration.geometry import spatial_workflow_patch as _COMPACT_SPATIAL
from atlas_tectonics._private.integration.geometry import partition_workflow_patch as _COMPACT_PARTITION
from atlas_tectonics._private.integration.geometry import publish_mesh_patch as _PUBLISH_MESH
from atlas_tectonics._private.integration.geometry import live_spatial_patch as _LIVE_SPATIAL
from types import SimpleNamespace

from atlas_tectonics.integration.geometry import sphere as S
from atlas_tectonics.integration.coupling.regional_evolution import RegionalOwnerRefused
from atlas_tectonics.integration.resources import canonical_json as _json, json_sha256 as _hash
from typing import Any, cast


def retained_inventory_accounts(collar_state, exterior_state, *, budget):
    """Exact current retained inventories with numerical accounts kept separate.

    This counts the active paired domain, not dormant/unselected source rock or
    the whole planet. It reads issued fields; no source is resampled or solved.
    Finite admission projections remain constant lineage accounts, counted once
    even after the physical stock has been exhausted or exported.
    """
    from atlas_tectonics.integration.coupling.regional_inventory import _encoded
    with budget.reserve(65536+4*exterior_state._snapshot.nbytes+3*collar_state.fields.nbytes,
                        category='retained-inventory-accounts'):
        record = _COMPACT_SPATIAL.logical_record(exterior_state)
        fields = collar_state.fields
        sections = _inventory_sections({k: fields.array(k) for k in fields.array_names},
                                       record, record['cells'], budget)
        native = sections['native']
        finite = record.get('finite_stock_state')
        accounted = {name: sum((section[name] for section in sections.values()), Fraction(0)) for name in native}
        result = dict(schema='atlas.retained-inventory-accounts.v1', collar_state_id=collar_state.result_id,
            exterior_state_id=exterior_state.state_id, finite_state_id=None if finite is None else finite['state_id'],
            time_s=record['time_s'], scope='active retained domain and separate numerical accounts, not whole-planet stock',
            sections={kind: {name: _encoded(v) for name, v in values.items()} for kind, values in sections.items()},
            accounted={name: _encoded(v) for name, v in accounted.items()})
        if 'material_quadrature_m3' in native:
            result['material_quadrature_convention'] = 'conserved bookkeeping measure B, not geometric volume G or new mass'
        return dict(account_id=_hash(result), **result)


def _inventory_sections(arrays, record, cells, budget, *, balance=False, cancel=None):
    """One fold for live inventories and the saved mass/enthalpy subset."""
    from atlas_shared.exact.exact_arithmetic import CarrySum, reduced_fraction
    from atlas_tectonics.integration.coupling.regional_inventory import _MPQ, _q, _total
    from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import iter_state_cells

    native = {'component_mass_kg:'+str(i): _total(a) for i, a in enumerate(arrays['component_mass_kg'])}
    native.update({k: _total(a) for k, a in arrays.items() if k != 'component_mass_kg'})
    sections = {kind: dict.fromkeys(native, Fraction(0)) for kind in
                ('finite', 'spatial_projection', 'finite_projection', 'admission_projection')}
    q_type = _MPQ or Fraction
    sums = {name: CarrySum(q_type(0)) for name in native}

    def terms(values, rational=Fraction):
        # The report excludes tracers and quadrature. Every requested field must exist.
        if balance:
            return ((name, _q(values[name], rational)) for name in native)
        return ((name, _q(value, rational)) for name, value in values.items())

    def add(kind, values):
        for name, value in terms(values):
            sections[kind][name] += value

    for cell in iter_state_cells(cells, budget):
        _COMPACT_RECORDS._check(cancel)
        for name, value in terms(cell['exact'], q_type):
            sums[name].add(value)
    sections['exterior'] = {k: reduced_fraction(carry.total()) for k, carry in sums.items()}
    sections['native'] = native
    add('spatial_projection', record['projection_accounts'])
    finite = record.get('finite_stock_state')
    if finite is not None:
        for row in finite['stocks']:
            add('finite', row['exact'])
            add('finite_projection', finite['projection_accounts'][row['stock_id']])
            if 'admission_projection' in row['lineage'] or (balance and row['kind'] == 'source'):
                admission = row['lineage']['admission_projection']
                if 'material_quadrature_m3' in native:
                    # B is declared exactly at admission, with no additional projection.
                    admission = dict(admission)
                    admission.setdefault('material_quadrature_m3', ['0', '1'])
                add('admission_projection', admission)
    return sections


def _spatial_blob(values, budget, stack):
    stack.enter_context(budget.reserve(65536+2*values.nbytes, category='spatial-record-read'))
    raw = values.tobytes()
    # Conservative lexical object-width admission before parsing.
    slots = 1+sum(raw.count(token) for token in (b'{', b'[', b':', b','))
    stack.enter_context(budget.reserve(65536+6*len(raw)+128*slots, category='spatial-record-decode'))
    try:
        return json.loads(raw)
    except (UnicodeDecodeError, ValueError) as exc:
        raise RegionalOwnerRefused('saved spatial record is not valid JSON') from exc


@dataclass(frozen=True)
class CoupledCollarAdvance:
    """Both actual sides of an atomically published material exchange."""
    collar: object
    exterior: object

    @property
    def state(self):
        return self.collar.state


class CollarWorkflow:
    """Single-store publication of a physically funded full-cell collar.

    This bounded route carries the entire resolved/collar state at one time.
    With an issued exterior owner, one transaction publishes both sides of the
    actual space-time exchange. Without one the outer material boundary remains
    closed. Neither route resamples an archived temperature or invents refill.
    A moving selected exterior is not a whole-planet force/topology acceptance.
    """
    _schema = 'atlas.funded-collar-workflow.v2'

    def __init__(self, *args, **kwargs):
        raise TypeError('CollarWorkflow is issued by create() or open()')

    @classmethod
    def _key(cls, kind, identity):
        return _hash(dict(schema=cls._schema, kind=kind, identity=identity))

    @classmethod
    def _issued(cls, store, collar, owner, funding, root, budget, exterior_owner=None):
        self = object.__new__(cls)
        self._store, self._collar, self._owner = store, collar, owner
        self._funding, self._root, self._budget = funding, _json(root), budget
        self._head, self._state, self._token, self._closed = None, None, None, False
        self._exterior_owner, self._exterior_state = exterior_owner, None
        self._owns_exterior_owner = False
        self._source_audit = None
        self._differential_interval = None
        self._differential_partition = None
        self._initial_current_geometry = None
        self._physical_geometry_family = root.get('geometry_family')
        return self

    @classmethod
    def _exterior_inputs(cls, exterior_owner, collar, funding, budget):
        if exterior_owner is None:
            return None
        record = exterior_owner.descriptor()
        return record

    @classmethod
    def _identity(cls, collar, funding, exterior_definition):
        parts = dict(collar=collar.plan_id, funding=funding.funding_id)
        if exterior_definition is not None:
            parts['exterior_owner'] = exterior_definition['owner_id']
        return cls._key('history', parts)

    @staticmethod
    def _payload(state, exterior, source_audit=None, spatial_audit=None):
        arrays = dict(state.arrays())
        if exterior is not None:
            arrays.update({'exterior-fv:'+k: v for k, v in exterior.arrays().items()})
        if source_audit is not None:
            arrays.update({'source-audit:'+k: source_audit.array(k) for k in source_audit.array_names})
        if spatial_audit is not None:
            arrays.update({'spatial-audit:'+k: v for k, v in spatial_audit.items()})
        return arrays

    def _is_spatial(self):
        from atlas_tectonics.integration.coupling.spatial_owner import PreparedSpatialOwner
        return type(self._exterior_owner) is PreparedSpatialOwner

    @staticmethod
    def _geometry_family(exterior_owner):
        from atlas_tectonics.integration.coupling.spatial_owner import PreparedSpatialOwner
        if type(exterior_owner) is PreparedSpatialOwner:
            return _COMPACT_SPATIAL.X.mesh_header(_COMPACT_SPATIAL.logical_record(exterior_owner.initial_state)['thermal_mesh'], exterior_owner._budget).value.get('physical_geometry_family')
        return None

    def _is_differential(self):
        return self._physical_geometry_family == 'differential-plate-component-partition-v1'

    @staticmethod
    def _certification_header(records, ref):
        s, i = records['solution'], records['iteration']
        keys = ('solution_id', 'parent_state_id', 'spatial_state_id', 'finite_state_id',
                'source_flow_stage_id', 'source_audit_id', 'force_exchange_id', 'native_measure_id',
                'interval_id', 'partition_id', 'trace_audit_id', 'bounds_id', 'graph_id')
        return dict({k: s[k] for k in keys}, **records['bindings'],
                    parent_partition_id=i['parent_partition_id'], current_geometry_id=i['current_geometry_id'],
                    record_blob=ref)

    def _validate_differential_solution(self, solution, source, interval, partition, bounds):
        # validate_source binds the source, interval, partition and bounds to this solution by identity.
        # They and the solution's records are immutable issued holders: decoding them again here, and
        # rebuilding the endpoint geometry, only to discard the results checked nothing further.
        solution.validate_source(source, interval, partition, bounds, spatial_state_id=self._exterior_state.state_id)
        return solution.graph

    @staticmethod
    def _certification_records(solution):
        from atlas_tectonics.integration.geometry.differential_geometry import current_geometry_from_interval
        p, owner = solution.proposal, solution.proposal._owner
        return dict(solution=solution.record(), proposal=p.record(), iteration=owner.descriptor(),
            force=p.force_exchange.descriptor(), bindings=dict(owner_id=owner._spatial_owner.owner_id,
                funding_id=owner._funding.funding_id, collar_plan_id=owner._collar.plan_id,
                endpoint_current_geometry_id=current_geometry_from_interval(p.interval, budget=solution._resource).geometry_id))

    @classmethod
    @contextmanager
    def _certification_payload(cls, solution, budget, *, store=None, source_producer=None, cancel=None):
        if getattr(store, 'scope', None) is not None:
            with _COMPACT_RECORDS.certification_payload(cls, solution, budget, store=store,
                    source_producer=source_producer, cancel=cancel) as result:
                yield result
            return
        import numpy as np
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        force = solution.proposal.force_exchange
        width = len(solution._json)+len(solution.proposal._json)+_width(solution.proposal._owner._definition)+force.nbytes
        with budget.reserve(65536+10*width, category='differential-certification-encode'):
            records = cls._certification_records(solution)
            raw = _json(records)
            name = 'certification-record:final'
            ref = dict(array=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            arrays = {'certification-force:'+k: force.array(k) for k in force.array_names}
            arrays[name] = np.frombuffer(raw, dtype=np.uint8)
            yield cls._certification_header(records, ref), arrays

    @classmethod
    def _restore_certification(cls, header, arrays, budget, *, graph=None, interval=None, expected=None, source_audit=None, store=None, source_producer=None):
        if 'compact' in header.get('record_blob', {}):
            return _COMPACT_RECORDS.restore_certification(cls, header, arrays, budget, store=store,
                graph=graph, interval=interval, expected=expected, source_audit=source_audit, source_producer=source_producer)
        from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
        values = arrays.get('certification-record:final')
        with ExitStack() as scratch:
            scratch.enter_context(budget.reserve(65536+4*values.nbytes, category='differential-certification-read'))
            raw = values.tobytes()
            slots = 1+sum(raw.count(token) for token in (b'{', b'[', b':', b','))
            scratch.enter_context(budget.reserve(65536+6*len(raw)+128*slots, category='differential-certification-decode'))
            try:
                records = json.loads(raw)
            except (UnicodeDecodeError, ValueError) as exc:
                raise RegionalOwnerRefused('saved differential certification is not canonical data') from exc
            fields = {k.removeprefix('certification-force:'): v for k, v in arrays.items() if k.startswith('certification-force:')}
            scratch.enter_context(budget.reserve(65536+3*sum(a.nbytes for a in fields.values())+2*len(raw),
                                                 category='differential-certification-force'))
            RegionalMechanicalSnapshot(records['force'], fields)

    @staticmethod
    def _partition_header(record, refs):
        keys = ('partition_id', 'scope', 'funding_id', 'collar_plan_id', 'grid_id',
                'start_time_s', 'end_time_s', 'current_geometry_id', 'interval_id', 'parent_partition_id')
        return dict({k: record[k] for k in keys if k in record}, record_blobs=refs)

    @classmethod
    @contextmanager
    def _partition_payload(cls, partition, geometry, funding, collar, budget, *, store=None,
                           source_producer=None, cancel=None):
        """One immutable partition/support bundle; no per-cell certificate copies."""
        if store is not None:
            with _COMPACT_PARTITION.payload(cls, partition, geometry, funding, collar, budget, store=store,
                    source_producer=source_producer, cancel=cancel) as result:
                yield result
            return
        import numpy as np
        row = partition.record()
        initial = row['scope'] == 'initial-current'
        width = len(partition._json)+sum(len(s._json) for s in partition.supports)
        if initial:
            width += len(geometry._json)
        with budget.reserve(65536+8*width, category='differential-partition-encode'):
            records = dict(partition=partition.descriptor())
            if initial:
                records['current'] = geometry.descriptor()
            arrays, refs = {}, {}
            for kind, record in records.items():
                name, raw = 'partition-record:'+kind, _json(record)
                arrays[name] = np.frombuffer(raw, dtype=np.uint8)
                refs[kind] = dict(array=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            yield cls._partition_header(records['partition'], refs), arrays

    @classmethod
    def _restore_partition(cls, header, arrays, funding, collar, budget, *, interval=None, store=None, opened=None):
        if type(header) is dict and 'compact_partition' in header:
            return _COMPACT_PARTITION.restore(cls, header, arrays, funding, collar, budget,
                                              interval=interval, store=store, opened=opened)
        from atlas_tectonics.integration.geometry.differential_geometry import DifferentialPartition, CurrentGeometry
        refs = header.get('record_blobs', {})
        kinds = {'partition', 'current'} if interval is None else {'partition'}
        with ExitStack() as scratch:
            records = {}
            for kind in sorted(kinds):
                _, values = refs[kind], arrays['partition-record:'+kind]
                # Raw and canonical-comparison buffers die before the typed
                # issuer runs. The decoded object graph remains charged until
                # its last use; it is not released just to admit nested work.
                with budget.reserve(65536+4*values.nbytes, category='differential-partition-read'):
                    raw = values.tobytes()
                    slots = 1+sum(raw.count(token) for token in (b'{', b'[', b':', b','))
                    scratch.enter_context(budget.reserve(65536+4*len(raw)+128*slots,
                                                         category='differential-partition-decode'))
                    try:
                        record = json.loads(raw)
                    except (UnicodeDecodeError, ValueError) as exc:
                        raise RegionalOwnerRefused('saved differential partition is not valid JSON') from exc
                    del raw
                records[kind] = record
            geometry = interval if interval is not None else CurrentGeometry.restore(records['current'], budget=budget)
            partition = DifferentialPartition.restore(records['partition'], funding, collar, geometry, budget=budget)
            return partition, geometry

    @staticmethod
    @contextmanager
    def _differential_payload(interval, budget, *, store=None, source_producer=None, cancel=None):
        if getattr(store, 'scope', None) is not None:
            with _COMPACT_RECORDS.differential_payload(interval, budget, store=store,
                    source_producer=source_producer, cancel=cancel) as result:
                yield result
            return
        import numpy as np
        network = interval.endpoint_network
        with budget.reserve(65536+8*len(interval._json)+8*network.nbytes,
                            category='differential-workflow-encode'):
            record = dict(interval=interval.descriptor(), endpoint_network=network.descriptor())
            raw = _json(record)
            ref = dict(array='differential-record:geometry', bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            body = record['interval']
            header = {k: body[k] for k in ('interval_id', 'parent_network_id', 'endpoint_network_id',
                                          'start_time_s', 'end_time_s', 'trajectory_id', 'prior_trajectory_id')}
            header['record_blob'] = ref
            arrays = {'differential-network:'+k: v for k, v in network.arrays().items()}
            arrays[ref['array']] = np.frombuffer(raw, dtype=np.uint8)
            yield header, arrays

    @staticmethod
    def _restore_differential(header, arrays, budget, *, store=None, source_producer=None):
        if 'compact' in header.get('record_blob', {}):
            return _COMPACT_RECORDS.restore_differential(header, arrays, budget, store=store, source_producer=source_producer)
        from atlas_tectonics.integration.geometry.differential_geometry import DifferentialInterval
        raw_array = arrays.get('differential-record:geometry')
        with ExitStack() as scratch:
            scratch.enter_context(budget.reserve(65536+2*raw_array.nbytes, category='differential-workflow-read'))
            raw = raw_array.tobytes()
            slots = 1+sum(raw.count(token) for token in (b'{', b'[', b':', b','))
            scratch.enter_context(budget.reserve(65536+6*len(raw)+128*slots, category='differential-workflow-decode'))
            try:
                record = json.loads(raw)
            except (UnicodeDecodeError, ValueError) as exc:
                raise RegionalOwnerRefused('saved differential geometry is not canonical data') from exc
            fields = {k.removeprefix('differential-network:'): v for k, v in arrays.items()
                      if k.startswith('differential-network:')}
            network = S.restore_network(record['endpoint_network'], fields, budget=budget)
            interval = DifferentialInterval.restore(record['interval'], network, budget=budget)
            return interval

    @staticmethod
    def _spatial_headers(state, exchange, refs):
        # The small lineage remains inspectable without loading old numerical
        # records. Large immutable records use the store's existing chunks.
        names = ('schema', 'state_id', 'owner_id', 'funding_id', 'time_s', 'intervals',
                 'parent_state_id', 'collar_state_id', 'support_id', 'trajectory_id',
                 'grid_id', 'thermal_mesh_id')
        state_header = {k: state[k] for k in names}
        state_header['record_blobs'] = {k: refs[k] for k in (('state',) if 'compact_mesh' in refs else ('state', 'mesh'))}
        if 'compact_mesh' in refs:
            state_header['compact_mesh'] = refs['compact_mesh']
        exchange_header = None
        if exchange is not None:
            names = ('schema', 'result_id', 'state_id', 'owner_id', 'parent_state_id',
                     'collar_state_id', 'source_flow_stage_id', 'source_audit_id',
                     'spatial_graph_id', 'global_transport_id', 'joined_heat_id')
            exchange_header = {k: exchange[k] for k in names}
            exchange_header['parent_collar_state_id'] = exchange['spatial_graph']['parent_state_id']
            exchange_header['record_blobs'] = {k: refs[k] for k in ('exchange', 'graph', 'transport', 'heat')}
        return state_header, exchange_header

    @classmethod
    @contextmanager
    def _spatial_records(cls, state, exchange, budget, *, store=None, source_producer=None, persist_mesh=True, cancel=None, aliases=False, support_source=None):
        if type(getattr(state, '_snapshot', None)) is _COMPACT_SPATIAL.X.IndexedSpatialSnapshot:
            with _COMPACT_SPATIAL.records(cls, state, exchange, budget, store=store,
                    source_producer=source_producer, persist=persist_mesh, cancel=cancel, aliases=aliases, support_source=support_source) as result:
                yield result
            return
        import numpy as np
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        records = dict(state={k: v for k, v in state.items() if k != 'thermal_mesh'},
                       mesh=state['thermal_mesh'])
        if exchange is not None:
            records.update(exchange={k: v for k, v in exchange.items()
                                     if k not in ('spatial_graph', 'transport', 'joined_heat')},
                graph=exchange['spatial_graph'], transport=exchange['transport'], heat=exchange['joined_heat'])
        with budget.reserve(65536+2*sum(_width(r) for r in records.values()), category='spatial-record-encode'):
            arrays, refs = {}, {}
            for kind, record in records.items():
                raw = _json(record)
                name = 'spatial-record:'+kind
                arrays[name] = np.frombuffer(raw, dtype=np.uint8)
                refs[kind] = dict(array=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            a, b = cls._spatial_headers(state, exchange, refs)
            yield a, b, arrays

    @classmethod
    @contextmanager
    def _spatial_restore_records(cls, state_header, exchange_header, arrays, budget, *, store=None):
        if 'compact_mesh' in state_header:
            with _COMPACT_SPATIAL.restore_records(cls, state_header, exchange_header, arrays, budget, store=store) as result:
                yield result
            return
        refs = dict(state_header.get('record_blobs', {}))
        if exchange_header is not None:
            other = exchange_header.get('record_blobs', {})
            refs.update(other)
        kinds = {'state', 'mesh'} | (set() if exchange_header is None else {'exchange', 'graph', 'transport', 'heat'})
        with ExitStack() as stack:
            records = {}
            for kind in sorted(kinds):
                _, values = refs[kind], arrays['spatial-record:'+kind]
                records[kind] = _spatial_blob(values, budget, stack)
            state = dict(records['state'], thermal_mesh=records['mesh'])
            exchange = None if exchange_header is None else dict(records['exchange'],
                spatial_graph=records['graph'], transport=records['transport'], joined_heat=records['heat'])
            yield state, exchange

    @classmethod
    def create(cls, store, collar, owner, funding, *, budget, exterior_owner=None,
               differential_partition=None, current_geometry=None):
        definition = funding.descriptor()
        exterior_definition = cls._exterior_inputs(exterior_owner, collar, funding, budget)
        state = collar.initial_state_from_funding(funding, owner)
        exterior = None if exterior_owner is None else exterior_owner.initial_state
        identity = cls._identity(collar, funding, exterior_definition)
        root: dict[str, Any] = dict(schema=cls._schema, workflow_id=identity, key=cls._key('root', identity),
            kind='root', sequence=0, collar_plan=collar.descriptor(), funding=definition,
            funding_id=funding.funding_id, state=state.record(), native_state_id=state.native_state.result_id,
            exterior_remainder=funding.exterior_remainder(),
            outer_material_boundary='closed; no resampling, refill or global advancement',
            source_status='WORKING NON-CANON')
        if exterior_definition is not None:
            root.update(exterior_owner=exterior_definition, exterior_state=_COMPACT_SPATIAL.state_record(exterior),
                outer_material_boundary='paired space-time flux; carried finite exterior inventories')
        family = cls._geometry_family(exterior_owner)
        if family is not None:
            root['geometry_family'] = family
        differential = family == 'differential-plate-component-partition-v1'
        from atlas_tectonics.integration.coupling.spatial_owner import PreparedSpatialOwner
        if type(exterior_owner) is PreparedSpatialOwner:
            with ExitStack() as scratch:
                partition_arrays = {}
                if differential:
                    part_header, partition_arrays = scratch.enter_context(cls._partition_payload(
                        differential_partition, current_geometry, funding, collar, budget))
                    root['differential_partition'] = part_header
                header, _, blobs = scratch.enter_context(cls._spatial_records(_COMPACT_SPATIAL.state_record(exterior), None, budget, store=store, source_producer=_COMPACT_SPATIAL.producer(collar)))
                root['exterior_state'] = header
                store.put(root['key'], dict(cls._payload(state, exterior), **blobs, **partition_arrays), root, budget=budget)
        else:
            store.put(root['key'], cls._payload(state, exterior), root, budget=budget)
        self = cls._issued(store, collar, owner, funding, root, budget, exterior_owner)
        self._refresh()
        return self

    @classmethod
    def open(cls, store, workflow_id, collar, owner, funding, *, budget, exterior_owner=None):
        """Use rebuilt plans/funding identities; never replay an accepted interval."""
        root = store.metadata(cls._key('root', workflow_id))
        owns_exterior = False
        try:
            from atlas_tectonics.integration.coupling.spatial_owner import PreparedSpatialOwner
            saved_owner = root.get('exterior_owner')
            if (exterior_owner is None and type(saved_owner) is dict and
                    saved_owner.get('schema') == 'atlas.spatial-exterior-owner.v1'):
                # Reconstruct the admitted operator from its saved immutable
                # definition and initial actual fields. No initial flow solve,
                # ALE integration, source seeding or accepted heat is repeated.
                payload = _COMPACT_PARTITION.workflow_arrays(store, root['key'], budget=budget)
                if payload is None:
                    raise RegionalOwnerRefused('saved spatial admission arrays are missing')
                blobs = {k: v for k, v in payload.items() if k.startswith('spatial-record:')}
                fields = {k.removeprefix('exterior-fv:'): v for k, v in payload.items() if k.startswith('exterior-fv:')}
                with cls._spatial_restore_records(root['exterior_state'], None, blobs, budget, store=store) as (saved, _):
                    exterior_owner = PreparedSpatialOwner.from_saved(funding, collar, saved_owner, saved, fields,
                                                                     budget=budget)
                owns_exterior = True
                del payload, blobs, fields
            exterior_definition = cls._exterior_inputs(exterior_owner, collar, funding, budget)
            cls._identity(collar, funding, exterior_definition)
            # Decision 578: in both modes, today's refusal of an indexed initial state on a store with a scope.
            self = cls._issued(store, collar, owner, funding, root, budget, exterior_owner)
            self._owns_exterior_owner = owns_exterior
            self._refresh()
            return self
        except BaseException:
            if owns_exterior:
                exterior_owner.close()
            raise

    @classmethod
    def open_migrated(cls, store, workflow_id, base, *, budget):
        from atlas_tectonics._private.integration.workflow_transfer import open_migrated_root
        return open_migrated_root(cls, store, workflow_id, base, budget=budget)

    def _refresh(self):
        token = self._store.change_token()
        if token == self._token:
            return
        # Records are linked by digest and never rewritten: walk on from the head already held, if any.
        previous = json.loads(self._root) if self._head is None else self._head
        while (current := self._store.metadata(self._key('successor', previous['key']))) is not None:
            previous = current
        if previous is self._head:
            self._token = token
            return
        if previous['kind'] == 'migrated-root':
            from atlas_tectonics._private.integration.workflow_transfer import restore_migrated_root
            restore_migrated_root(self, previous, token)
            return
        arrays = cast(dict, _COMPACT_PARTITION.workflow_arrays(self._store, previous['key'], budget=self._budget))
        prefix = 'exterior-fv:'
        exterior_arrays = {k[len(prefix):]: v for k, v in arrays.items() if k.startswith(prefix)}
        audit_prefix = 'source-audit:'
        audit_arrays = {k[len(audit_prefix):]: v for k, v in arrays.items() if k.startswith(audit_prefix)}
        spatial_prefix = 'spatial-audit:'
        record_prefix = 'spatial-record:'
        record_arrays = {k: v for k, v in arrays.items() if k.startswith(record_prefix)}
        geometry_prefixes = ('differential-network:', 'differential-record:')
        geometry_arrays = {k: v for k, v in arrays.items() if k.startswith(geometry_prefixes)}
        partition_prefix = 'partition-record:'
        partition_arrays = {k: v for k, v in arrays.items() if k.startswith(partition_prefix)}
        certification_prefixes = ('certification-record:', 'certification-force:')
        certification_arrays = {k: v for k, v in arrays.items() if k.startswith(certification_prefixes)}
        collar_arrays = {k: v for k, v in arrays.items() if not k.startswith((prefix, audit_prefix, spatial_prefix, record_prefix, partition_prefix)+geometry_prefixes+certification_prefixes)}
        state = self._collar.restore(previous['state'], collar_arrays)
        source_audit = None
        if previous['kind'] == 'successor':
            from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
            source_audit = RegionalMechanicalSnapshot(previous['source_audit'], audit_arrays)
        exterior_state, differential_interval, partition, current_geometry = None, None, None, None
        opened_partition = None
        if self._is_spatial():
            from atlas_tectonics._private.codecs.compact_contracts import proving
            from atlas_tectonics._private.integration import width_gate as WG

            state_header = previous['exterior_state']
            advance_header = previous.get('exterior_advance')
            prove = proving()
            exchange_header = advance_header
            if (advance_header is not None and 'compact_mesh' in state_header
                    and getattr(self._store, 'scope', None) is not None
                    and not prove and WG.active(self._store) is None):
                exchange_header = None
            with self._spatial_restore_records(state_header, exchange_header,
                                              record_arrays, self._budget, store=self._store) as (saved, _exchange):
                if ('compact_mesh' in state_header
                        and getattr(self._store, 'scope', None) is not None
                        and not prove):
                    exterior_state = _COMPACT_RECORDS.restore_state(self._exterior_owner, saved, exterior_arrays)
                else:
                    exterior_state = self._exterior_owner.restore(saved, exterior_arrays)
                if advance_header is not None:
                    if self._is_differential():
                        differential_interval = self._restore_differential(previous['differential_geometry'],
                                                                           geometry_arrays, self._budget, store=self._store,
                            source_producer=_COMPACT_SPATIAL.producer(self._collar))
                        # C-1: open B reuses the partition this open already holds (its descriptor decides)
                        opened_partition = _COMPACT_PARTITION.held_partition(saved['thermal_mesh'])
                        self._restore_certification(previous['differential_certification'], certification_arrays,
                            self._budget, store=self._store,
                            source_producer=_COMPACT_SPATIAL.producer(self._collar))
        if self._is_differential():
            partition, current_geometry = self._restore_partition(previous['differential_partition'], partition_arrays,
                self._funding, self._collar, self._budget, interval=differential_interval, store=self._store,
                opened=opened_partition)
        self._head, self._state, self._token = previous, state, token
        self._exterior_state = exterior_state
        self._differential_interval = differential_interval
        self._differential_partition = partition
        self._initial_current_geometry = current_geometry if differential_interval is None else None
        self._source_audit = source_audit

    @property
    def workflow_id(self):
        return json.loads(self._root)['workflow_id']

    @property
    def state(self):
        self._refresh(); return self._state

    @property
    def exterior_state(self):
        self._refresh(); return self._exterior_state

    @property
    def source_audit(self):
        self._refresh(); return self._source_audit

    @property
    def differential_interval(self):
        """Last accepted actual network/trajectory; None at initial admission."""
        self._refresh(); return self._differential_interval

    @property
    def differential_partition(self):
        """Actual accepted component supports; never reseeded on reopening."""
        self._refresh(); return self._differential_partition

    @property
    def current_geometry(self):
        self._refresh()
        if self._differential_interval is None:
            return self._initial_current_geometry
        from atlas_tectonics.integration.geometry.differential_geometry import current_geometry_from_interval
        return current_geometry_from_interval(self._differential_interval, budget=self._budget)

    @property
    def spatial_audit_arrays(self):
        """Read-only saved numerical evidence, not a replayed operator result."""
        self._refresh()
        if not self._is_spatial() or self._head['kind'] != 'successor':
            return None
        from types import MappingProxyType
        arrays = self._store.get(self._head['key'], budget=self._budget)
        return MappingProxyType({k.removeprefix('spatial-audit:'): v for k, v in arrays.items()
                                 if k.startswith('spatial-audit:')})

    def retained_inventory_accounts(self):
        """Inspect this accepted head without a physics replay or source refill."""
        self._refresh()
        return retained_inventory_accounts(self._state, self._exterior_state, budget=self._budget)

    def inspect(self):
        self._refresh()
        return dict(workflow_id=self.workflow_id, head=self._head['key'], intervals=self._head['sequence'],
            time_s=self._state.fields.descriptor()['time_s'], funding_id=self._funding.funding_id,
            state_id=self._state.result_id, global_background_advanced=False,
            exterior_state_id=None if self._exterior_state is None else self._exterior_state.state_id,
            exterior_time_s=None if self._exterior_state is None else self._exterior_state.time_s,
            source_audit_id=None if self._source_audit is None else self._source_audit.result_id,
            scope=('one physically funded native/collar clock; closed outer material interface'
                   if self._exterior_owner is None else
                   'one native/collar and moving funded-exterior clock; no whole-planet acceptance claim'))

    def advance_spatial(self, source_flow_stage, bounds, mesh, *, differential_interval,
                        differential_partition, differential_solution,
                        heat_boundary=None, finite_exchanges=None, cancel=None,
                        heat_execution=None, absolute_heat_residual_target=None,
                        endpoint_checkpoints=None, s8_walls=None):
        """One actual joint advection/heat/endpoint and one atomic publication.

        No callback or raw record can substitute for the issued source stage,
        physical geometry, conservative transport or current-capacity heat.
        The owner explicitly selects implicit backward-Euler upwinding before step one.
        """
        from atlas_tectonics.regional.execution3d import _cancel
        self._refresh(); _cancel(cancel)
        private_heat = (self._is_spatial() and self._exterior_owner._heat_label ==
            'PRIVATE uniform-k composed physical-face heat; original transported caloric stocks')
        if private_heat:
            from atlas_tectonics._private.integration.heat import joined_consumer as JOINED
            JOINED.I._target_text(absolute_heat_residual_target, cancel)
            JOINED.I._target_provenance(absolute_heat_residual_target)
        # The explicit original target is persisted in joined_heat_plan and its
        # tagged declaration/hash is bound by the separately committed heat CAS.
        # Live result/call ownership remains held through endpoint/publication.
        self._collar._check_source_flow_stage(source_flow_stage)
        parent, _ = self._head, self._state
        # The interval, partition and bounds are bound to the certified solution by identity below; the
        # endpoints are read where each operator uses them.
        graph = self._validate_differential_solution(
            differential_solution, source_flow_stage, differential_interval, differential_partition, bounds)
        _cancel(cancel)
        _LIVE_SPATIAL.release_bounds(bounds)
        TIMING.checkpoint('spatial-transport-inputs-ready')
        # One decode of the graph serves the exterior and the collar transport, which each held one in turn.
        # It ends here: the heat solve and the steps after it open their own, so nothing new is held over them.
        _s8_enabled = self._exterior_owner._definition.get('s8-layer-v1') not in (None, 'unresolved')
        _s8_budget = getattr(self._exterior_owner, '_budget', None) if _s8_enabled else None
        _s8_triggers = {} if _s8_enabled else None
        if _s8_enabled:
            self._s8_fold_backs = []
        _s8_trigger_lease = None
        _s8_unresolved = ()
        try:
            while True:
                layer_plan = _s8_active = step = transport = heat = _r3_mark = None
                try:
                    with _LIVE_SPATIAL.shared_read(graph):
                        transport_kwargs = {}
                        if _s8_enabled:
                            from atlas_tectonics._private.integration.coupling.s8_layer import (
                                STATE_KEY as _S8_STATE_KEY,
                                prepare_transport_disposition as _prepare_s8_disposition,
                            )
                            _state_record = _COMPACT_SPATIAL.logical_record(self._exterior_state)
                            _raw_s8_layer = _state_record.get(_S8_STATE_KEY)
                            if _raw_s8_layer is not None:
                                if not _s8_unresolved:
                                    from atlas_tectonics._private.integration.heat.contact_history import (
                                        Unresolved as _s8_unresolved,
                                    )
                                _s8_method = self._exterior_owner._definition['method']
                                from atlas_tectonics.integration.coupling.spatial_transport import GL3_METHODS, PLM_METHODS
                                with _LIVE_SPATIAL.record_access(graph, scope=getattr(self._exterior_owner, '_record_scope', None)) as _graph_record:
                                    _s8_admit = (type(_raw_s8_layer) is dict and bool(_raw_s8_layer.get('active'))
                                                 and (_s8_method not in PLM_METHODS or _s8_method in GL3_METHODS))
                                    with ExitStack() as _s8_scratch:
                                        if _s8_budget is not None:
                                            from atlas_tectonics.integration.coupling.regional_inventory import _width as _s8_width
                                            _s8_rows = (
                                                len(_graph_record.get('cells', ()))
                                                + len(_graph_record.get('transfers', ()))
                                                + len(_graph_record.get('selected_finite_inventory_volumes') or ())
                                                + len(finite_exchanges or ())
                                            ) if _s8_admit else 0
                                            _s8_scratch.enter_context(_s8_budget.reserve(
                                                4096 + 2 * _s8_width(_raw_s8_layer) + 512 * _s8_rows,
                                                category='s8-layer-disposition-scratch'))
                                        _s8_proved = _s8_cell_map = _s8_index = _s8_origins = None
                                        _s8_runtime = {}
                                        _s8_reasons = _s8_triggers
                                        if _s8_admit:
                                            from atlas_tectonics._private.integration.coupling import s8_layer as _s8
                                            if any(type(rec) is dict and _s8._is_moving_record(rec)
                                                   and pid not in _s8_triggers
                                                   and not any(m in _s8_triggers for m in (rec.get('members') or ()))
                                                   for pid, rec in _raw_s8_layer['active'].items()):
                                                _s8_cell_map = _s8.start_cell_map(_graph_record, finite_exchanges)
                                                _s8_index = _s8._index_transfers(_graph_record, finite_exchanges)
                                                from atlas_tectonics._private.integration.heat import contact_build
                                                _s8_lease = None
                                                if _s8_budget is not None:
                                                    from atlas_shared.execution.budgets import _ResizableLease
                                                    _s8_lease = _s8_scratch.enter_context(
                                                        _ResizableLease(_s8_budget, category='s8-moving-contacts'))
                                                _s8_proved, _refused, _s8_origins = contact_build.for_disposition(
                                                    _raw_s8_layer, _graph_record, mesh=mesh,
                                                    source_flow_stage=source_flow_stage, material=self._collar._native._material,
                                                    cell_map=_s8_cell_map, state=_state_record,
                                                    transfer_index=_s8_index, triggers_by_pair=_s8_triggers or None,
                                                    lease=_s8_lease, cancel=cancel, walls=s8_walls,
                                                    partition=differential_partition, exchanges=finite_exchanges,
                                                    **(dict(method=_s8_method, runtime_out=_s8_runtime)
                                                       if _s8_method in GL3_METHODS else {}))
                                                # Geometry scratch is gone. Proofs and their disposition copy still coexist.
                                                if _s8_lease is not None:
                                                    _s8_lease.resize(2 * _s8_width(_s8_proved) + _s8_width(_refused)
                                                                     + _s8_width(_s8_origins)
                                                                     + (_s8_width(_s8_runtime) if _s8_runtime else 0))
                                                _s8_reasons = _s8_triggers | _refused
                                                del _refused
                                                _cancel(cancel)
                                        layer_plan = _prepare_s8_disposition(
                                            _raw_s8_layer,
                                            _graph_record,
                                            method=_s8_method,
                                            parent_state_id=self._exterior_state.state_id,
                                            proved_transfers_by_pair=_s8_proved,
                                            origin_state=_s8_origins, origin_runtime=_s8_runtime or None,
                                            triggers_by_pair=_s8_reasons or None,
                                            finite_exchanges=finite_exchanges,
                                            cell_map=_s8_cell_map, transfer_index=_s8_index,
                                        )
                                        if _s8_budget is not None:
                                            # The plan outlives scratch on both fresh and restored transport.
                                            from atlas_tectonics.integration.resources import _retain_result
                                            _retain_result(layer_plan, _s8_width((
                                                layer_plan.post_transport_state, layer_plan.cell_anomaly_j,
                                                layer_plan.transfer_anomaly_j, layer_plan.active_pairs,
                                                layer_plan.closed_faces,
                                            )) + (_s8_width(layer_plan.pending_scores) if layer_plan.pending_scores else 0)
                                                + (_s8_width((layer_plan.contact_sides, layer_plan.rwall_cells,
                                                              layer_plan.mixed_receiver_donors, layer_plan.origin_start_k,
                                                              layer_plan.origin_start_sha256)) if _s8_method in GL3_METHODS else 0),
                                                _s8_budget, 'spatial-owner-retained')
                                        del _s8_proved, _s8_cell_map, _s8_index, _s8_reasons, _s8_origins, _s8_runtime
                                    del _graph_record
                                transport_kwargs['layer_plan'] = layer_plan
                            del _raw_s8_layer, _state_record
                        if layer_plan is not None:
                            _s8_active = set(layer_plan.active_pairs) | {
                                mid for rec in layer_plan.post_transport_state['active'].values()
                                for mid in (rec.get('members') or ())
                            }
                        step = self._exterior_owner.transport(self._exterior_state, source_flow_stage, graph,
                                                               finite_exchanges=finite_exchanges, cancel=cancel,
                                                               endpoint_checkpoints=endpoint_checkpoints,
                                                               differential_partition=differential_partition,
                                                               **transport_kwargs)
                        layer_plan = None
                        transport_kwargs.clear()
                        TIMING.checkpoint('exterior-transport-complete')
                        transport = self._collar.transport_from_spatial(source_flow_stage, step.result, graph,
                            method=self._exterior_owner._definition['method'],
                            finite_proposal=step.finite_proposal, cancel=cancel)
                        TIMING.checkpoint('collar-transport-complete')
                    if private_heat:
                        # R3: where this workflow's own heat checkpoint save starts (None: today's path).
                        _r3_mark = self._r3_write_mark()
                        heat = self._exterior_owner.heat(step, mesh, boundary=heat_boundary, cancel=cancel,
                            execution=heat_execution, absolute_residual_target=absolute_heat_residual_target,
                            checkpoint_store=self._store)
                        self._r3_after_heat_checkpoint(_r3_mark)
                    else:
                        heat = self._exterior_owner.heat(step, mesh, boundary=heat_boundary, cancel=cancel)
                    break
                except _s8_unresolved as exc:
                    if not _s8_active:
                        raise
                    newly_folded = {pid: items for pid, items in exc.reasons.items()
                                    if pid in _s8_active and items}
                    if not newly_folded:
                        raise
                    from atlas_shared.execution.run_logging import emit
                    summary = dict(newly_folded=newly_folded, failure_details=exc.failure_details)
                    self._s8_fold_backs.append(summary)
                    emit('WARNING', 'contact-fold-back ' + json.dumps(summary, separators=(',', ':')))
                    step = transport = heat = _r3_mark = _s8_active = None
                    layer_plan = None
                    transport_kwargs.clear()
                    from atlas_shared.execution.budgets import _drop_preserved_workspaces
                    _drop_preserved_workspaces(exc)
                    if _s8_budget is not None:
                        from atlas_shared.execution import process_meter as _HEAT_PROCESS_METER
                        from atlas_tectonics._private.integration.heat import meter_policy as _HEAT_METER_POLICY
                        _HEAT_PROCESS_METER.settle(_s8_budget, _HEAT_METER_POLICY.HEAT)
                        if _s8_trigger_lease is None:
                            from atlas_shared.execution.budgets import _ResizableLease
                            _s8_trigger_lease = _ResizableLease(_s8_budget, category='s8-layer-triggers')
                        # Previously folded ids cannot appear in the active set again.
                        prior = _s8_trigger_lease.count or _s8_width(_s8_triggers)
                        _s8_trigger_lease.resize(prior + sum(
                            _s8_width(pid) + _s8_width(items) for pid, items in newly_folded.items()))
                    _s8_triggers.update(newly_folded)
                    del newly_folded
                    TIMING.checkpoint('contact-fold-back')
                    _cancel(cancel)
        finally:
            _s8_triggers = None
            if _s8_trigger_lease is not None:
                _s8_trigger_lease.__exit__(None, None, None)
                _s8_trigger_lease = None
        # Share one read of an evicted closed graph across heat adoption and finish; drop before publish.
        with _LIVE_SPATIAL.shared_bytes(graph):
            adopted_heat = self._collar.heat_from_spatial(transport, heat, mesh, cancel=cancel)
            result = self._collar.endpoint_from_transport(transport, adopted_heat, cancel=cancel)
            if private_heat:
                exterior = self._exterior_owner.finish(step, mesh, heat, result, cancel=cancel)
            else:
                exterior = self._exterior_owner.finish(step, mesh, heat, result)
        return self._publish(parent, result, exterior, differential_interval=differential_interval,
                             differential_partition=differential_partition,
                             differential_solution=differential_solution, cancel=cancel)

    def _r3_write_mark(self):
        """R3 (WP-owned): where this workflow's own next store write starts, or None.

        Only a compact restart facade with a writing interval candidate, and only while
        this workflow's token is current; anything else keeps today's behaviour."""
        import sqlite3
        import sys
        try:
            from atlas_tectonics._private.codecs.interval_store_set import UnlistedCandidate
            facade = sys.modules.get('atlas_tectonics._private.codecs.compact_restart_store')
            candidate = getattr(self._store, 'candidate', None)
            if (self._token is None or facade is None or not facade.is_compact_restart_store(self._store) or
                    type(candidate) is not UnlistedCandidate):
                return None
            token = self._store.change_token()
            if token != self._token:
                return None
            return {'token': token, 'candidate': candidate}
        except (KeyError, ValueError, TypeError, AttributeError, sqlite3.Error):
            return None

    def _r3_heat_checkpoint_reason(self, mark):
        """R3: why the token after this workflow's own heat checkpoint save cannot be kept, or None.
        Compares tokens only: the save is not read back."""
        candidate, before = mark['candidate'], mark['token']
        after = self._store.change_token()
        if self._token != before or self._store.candidate is not candidate:
            return 'workflow token or candidate changed during the heat step', after
        if after[:2] != before[:2] or after[2][0] != before[2][0]:
            return 'catalog or interval changed during the heat step', after
        return None, after

    def _r3_after_heat_checkpoint(self, mark):
        """R3 (WP-owned): keep the token across this workflow's OWN heat checkpoint save.

        Adopted only when _r3_heat_checkpoint_reason finds nothing; otherwise nothing is
        set and the next _refresh() runs in full, exactly as today."""
        import sqlite3
        reason = 'workflow not current on a compact candidate before the save'
        if mark is not None:
            try:
                reason, after = self._r3_heat_checkpoint_reason(mark)
            except (KeyError, ValueError, TypeError, AttributeError, sqlite3.Error) as error:
                reason = 'check refused: ' + type(error).__name__
            if reason is None:
                self._token = after
        self._r3_heat_checkpoint = {'token_kept': reason is None, 'reason': reason}

    def _publish(self, parent, result, exterior_advance, *, differential_interval=None,
                 differential_partition=None, differential_solution=None, cancel=None):
        """One immutable successor for every supported paired operator route."""
        duration_s = result.source_stage.source_audit.descriptor()['duration_s']
        row = dict(schema=self._schema, workflow_id=self.workflow_id,
            key=self._key('successor', parent['key']), kind='successor', sequence=parent['sequence']+1,
            parent_key=parent['key'], parent_digest=_hash(parent), funding_id=self._funding.funding_id,
            native_state_id=result.state.native_state.result_id,
            source_audit=result.source_stage.source_audit.descriptor(),
            state=result.state.record(), advance=dict(duration_s=float(duration_s),
                source_audit_id=result.source_stage.source_audit.result_id,
                flow_id=result.flow.result_id, transport_id=result.transport.result_id, heat_id=result.heat.result_id))
        endpoint_rescue = result.endpoint.descriptor().get('constitutive_rescue')
        if endpoint_rescue is not None:
            row['advance']['endpoint_constitutive_rescue'] = endpoint_rescue
        if exterior_advance is not None:
            row.update(exterior_state=_COMPACT_SPATIAL.state_record(exterior_advance.state),
                       exterior_advance=_COMPACT_RECORDS.advance_header(exterior_advance))

        _r2_tokens = []

        def check():
            # R2: the change token this writer produced, read inside its own transaction.
            _r2_tokens.append(self._store.change_token())

        if cancel is not None and not hasattr(cancel, 'is_set'):
            cancel = SimpleNamespace(is_set=cancel)
        exterior_state = None if exterior_advance is None else exterior_advance.state
        spatial_audit = exterior_advance.audit_arrays() if self._is_spatial() else None
        payload = self._payload(result.state, exterior_state, result.source_stage.source_audit, spatial_audit)
        if self._is_spatial():
            with ExitStack() as scratch:
                support_source = None
                if differential_interval is not None:
                    header, certification_arrays = scratch.enter_context(self._certification_payload(
                        differential_solution, self._budget, store=self._store,
                        source_producer=_COMPACT_SPATIAL.producer(self._collar), cancel=cancel))
                    row['differential_certification'] = header
                    payload.update(certification_arrays)
                    header, geometry_arrays = scratch.enter_context(self._differential_payload(differential_interval, self._budget, store=self._store,
                        source_producer=_COMPACT_SPATIAL.producer(self._collar), cancel=cancel))
                    row['differential_geometry'] = header
                    payload.update(geometry_arrays)
                    # (b') the selected route issues native proposals: convert once here (payload would
                    # convert inside), so the published view's support source can serve the mesh.
                    publication_partition = _PUBLISH_MESH.compact_partition(differential_partition,
                        differential_interval, self._funding, self._collar, self._budget, self._store)
                    header, partition_arrays = scratch.enter_context(self._partition_payload(
                        publication_partition, differential_interval, self._funding, self._collar, self._budget,
                        store=self._store, source_producer=_COMPACT_SPATIAL.producer(self._collar), cancel=cancel))
                    row['differential_partition'] = header
                    payload.update(partition_arrays)
                    # (b') D1: the mesh built at JC 408 is compact and unpublished; persist_mesh
                    # publishes it below, after this partition, from that partition's support source.
                    support_source = _PUBLISH_MESH.published_support_source(publication_partition,
                        self._store, scratch, source_producer=_COMPACT_SPATIAL.producer(self._collar))
                saved, exchange, blobs = scratch.enter_context(self._spatial_records(
                    row['exterior_state'], scratch.enter_context(_COMPACT_RECORDS.advance_record(exterior_advance)),
                    self._budget, store=self._store, source_producer=_COMPACT_SPATIAL.producer(self._collar), cancel=cancel,
                    support_source=support_source))
                row.update(exterior_state=saved, exterior_advance=exchange)
                self._store.put(row['key'], dict(payload, **blobs), row, publication_check=
                                _COMPACT_RECORDS.publication_check(check, self._store, row, budget=self._budget, cancel=cancel,
                                source_producer=_COMPACT_SPATIAL.producer(self._collar)),
                                cancel=cancel, budget=self._budget)
        else:
            self._store.put(row['key'], payload, row, publication_check=check, cancel=cancel, budget=self._budget)
        # R2: adopt only the in-transaction token, and only when no write intervened
        # after commit; the adopted head is the persisted metadata. Otherwise None.
        _r2_after = self._store.change_token()
        _r2_head = None
        if len(_r2_tokens) == 1 and _r2_tokens[0] == _r2_after:
            _r2_head = self._store.metadata(row['key'])
            if (_r2_head is None or _hash(_r2_head) != _hash(row) or
                    self._store.change_token() != _r2_after):
                _r2_head = None
        self._published_identity = dict(key=row['key'], sha256=_hash(row),
                                        token_adopted=_r2_head is not None)
        if _r2_head is None:
            self._head, self._state, self._token = row, result.state, None
        else:
            self._head, self._state, self._token = _r2_head, result.state, _r2_tokens[0]
        # Mirror the full _refresh post-state for a successor head: _refresh keeps a head it already holds.
        self._initial_current_geometry = None
        self._exterior_state = exterior_state
        self._source_audit = result.source_stage.source_audit
        self._differential_interval = differential_interval
        self._differential_partition = differential_partition
        _RESTART.postpublication(self)
        return result if exterior_advance is None else CoupledCollarAdvance(result, exterior_advance)

    def close(self):
        if not self._closed and self._owns_exterior_owner:
            self._exterior_owner.close()
        self._closed = True             # caller owns plans and immutable funding

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
