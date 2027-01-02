"""W12 identified products and a supported stationary W01--W04 assembly.

SPDX-License-Identifier: AGPL-3.0-only
No new physics, global-regime inference, historical migration or terrain claim.
Native ArrayStore owns durable bytes; a graph receipt alone is not a checkpoint.
"""
from bisect import bisect_left
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json

import numpy as np

from atlas_tectonics.materials.materials import _json
from atlas_tectonics.integration.resources import select_budget
from atlas_tectonics.integration.resources import check_event_or_callable
from atlas_tectonics.integration.resources import json_sha256
from atlas_tectonics.integration.reuse import ExecutionContext, content_record
from atlas_tectonics.integration.workflows.drained_column_workflow import (W03ExecutionContext,
    advance_w03_columns, save_w03_columns, load_w03_columns)
from atlas_tectonics.integration.workflows.prescribed_support_workflow import W04SurfaceInputs, PreparedW04Support


SCHEMA = 'atlas.tectonics-product.v1'


def _little_endian(a):
    # ArrayStore uses little-endian C-order fields without rewriting values,
    # including the sign bit of floating-point zero.
    return np.array(a, dtype=a.dtype.newbyteorder('<'), order='C', copy=True)


def _field_record(a, specification):
    return dict(specification, dtype=a.dtype.str, shape=list(a.shape),
                sha256=hashlib.sha256(a.tobytes()).hexdigest())


def _native_owner_binding(output, owner):
    """Name the native owner supplied with a W06 output."""
    if owner is None:
        return None
    # 'authentication' is an old label for where such outputs come from. It is part of the
    # product id, so its text is fixed. It doesn't show that a load or check took place.
    binding = dict(schema='atlas.w12-native-w06-owner.v1', execution_id=owner.execution_id,
        plan_id=owner.plan_id, checkpoint_id=output.checkpoint_id, output_index=output.output_index,
        authentication='exact open native owner.load; no physical output computation')
    if not owner.is_margin:
        binding['frame_id'] = owner.prepared.spreading.grid.frame_id
    return binding


def _native_frame_binding(descriptor):
    """Record explicitly declared frame identities; never infer a spatial map."""
    frames = set()
    def visit(value):
        if type(value) is dict:
            for key, item in value.items():
                if key == 'frame_id' and type(item) is str and item:
                    frames.add(item)
                visit(item)
        elif type(value) in (list, tuple):
            for item in value:
                visit(item)
    visit(descriptor)
    # frame_identity_checked is a fixed field name: it says only that a frame id was present.
    return dict(native_frame_ids=sorted(frames), frame_identity_checked=bool(frames),
        scope='exact explicit frame identity only; no geometry/support transformation or datum/calendar inference')


def _identified(record):
    """The record as it is saved, with its content id."""
    return json.loads(_json(dict(record, product_id=json_sha256(content_record(record), _json))))


@contextmanager
def _workflow_capture(output, *, context, scope, execution_id, budget, cancel=None, native_owner=None):
    """Yield one output's export record, without its id, and private copies of its arrays."""
    from atlas_tectonics.integration.workflows.workflow_ports import describe_workflow_output
    check_event_or_callable(cancel, 'constitutive work cancelled')
    description = describe_workflow_output(output)
    owner_binding = _native_owner_binding(output, native_owner)
    frame_binding = _native_frame_binding(dict(native=description['descriptor'], native_owner=owner_binding))
    fields = description['fields']
    total = sum(v.nbytes for v in fields.values())
    with budget.reserve(3*total+65536, category='w12-export-capture'):
        arrays = {k: _little_endian(v) for k, v in fields.items()}
        record = dict(schema=SCHEMA, producer='atlas-tectonics-typed-export-v1',
            execution_id=execution_id, context=context, scope=scope,
            source_status='WORKING NON-CANON', route=description['route'],
            source_output_id=description['source_output_id'],
            native_descriptor=description['descriptor'],
            native_owner_binding=owner_binding, native_frame_binding=frame_binding,
            dependencies=description['dependencies'],
            fields={k: _field_record(v, description['field_specs'][k]) for k,v in arrays.items()},
            restart_semantics='consumer export only; use native owner and its complete restart dependencies')
        yield record, arrays


def publish_workflow_output(output, store, *, context, scope, budget=None, cancel=None, native_owner=None):
    """Export an existing typed result, not manufacture a new physical result.

    The export is an independently identified consumer product. Native restart
    dependencies remain with the owning workflow; this export is not its restart.
    Pass a W06 ocean checkpoint's native_owner, because its
    output state contains only opaque plan IDs, not a standalone runtime binding.
    """
    resource = store._budget if budget is None else select_budget(budget)
    with (resource.reserve(4 << 20, category='w12-export-verifier'), ExecutionContext() as verifier,
          _workflow_capture(output, context=context, scope=scope, execution_id=verifier.identity,
                            budget=resource, cancel=cancel, native_owner=native_owner) as (record, arrays)):
        product = _identified(record)
        store.put(product['product_id'], arrays, product, budget=resource, cancel=cancel)
        return product


def read_product(store, product, *, budget=None):
    """Load a published product's arrays from its native store."""
    resource = store._budget if budget is None else select_budget(budget)
    return store.get(product['product_id'], budget=resource)


class PreparedColumnAssembly:
    """One supplied W03 column history and W04 support, through native recovery.

    Reservoir placement and extra pressure are explicit prescribed policies, not
    inferred hydrology. Deflections are totals from the fixed reference, never
    incrementally added to a previous output. The initial state retains W01/W02.
    """
    def __init__(self, initial, initial_surface, support_policy, schedule, *, store,
                 context, source_id, reservoir_weights, external_pressure_pa,
                 budget=None, cancel=None):
        check_event_or_callable(cancel, 'constitutive work cancelled')
        self._context = dict(context)
        self._budget = store._budget if budget is None else select_budget(budget)
        weights, pressure = _little_endian(reservoir_weights), _little_endian(external_pressure_pa)
        policy_surface = W04SurfaceInputs(initial, initial_surface.cell_ids,
            weights*initial.reservoir_fluid_m3, pressure,
            source_id=initial_surface.source_id, budget=self._budget, cancel=cancel)
        weights.setflags(write=False); pressure.setflags(write=False)
        self._weights, self._pressure = weights, pressure
        self.initial, self.initial_surface, self.support_policy, self.store = initial, policy_surface, support_policy, store
        self._closed = False
        self._verifier = self._support = self._lease = None
        self._stats = dict(computed_outputs=0, restored_outputs=0)
        try:
            self._lease = self._budget.reserve(8*1024**2+16*initial.material.nbytes+65536,
                                               category='w12-assembly-retained')
            self._lease.__enter__()
            self._verifier = W03ExecutionContext()
            self._support = PreparedW04Support(initial, policy_surface, support_policy, budget=self._budget, cancel=cancel)
            self._definition = json.loads(_json(dict(schema='atlas.w12-column-assembly.v1', source_id=source_id,
                context=context, initial_state_id=initial.state_id, initial_surface_id=policy_surface.input_id,
                supplied_initial_surface_id=initial_surface.input_id,
                support_plan_id=self._support.plan_id, support_policy=asdict(support_policy), schedule=schedule,
                reservoir_weights=weights.tolist(), external_pressure_pa=pressure.tolist(),
                allocation='prescribed fixed fractions of current finite reservoir',
                pressure='prescribed fixed additional pressure; not effective compaction traction',
                execution_id=self._verifier.identity)))
            self.plan_id = json_sha256(content_record(self._definition), _json)
        except BaseException:
            self.close()
            raise

    @property
    def context(self):
        return dict(self._context)

    def _key(self, index):
        return json_sha256(dict(schema='atlas.w12-column-checkpoint.v1', plan_id=self.plan_id, index=index), _json)

    def _surface(self, state, cancel):
        return W04SurfaceInputs(state, self.initial_surface.cell_ids,
            self._weights*state.reservoir_fluid_m3, self._pressure,
            source_id=self._definition['source_id'], budget=self._budget, cancel=cancel)

    def _save(self, state, surface, result, index, cancel):
        # Persist native closure first; publish its graph-visible commit last.
        # Output 0 saved the source workflow that every later state shares.
        save_w03_columns(state, self.store, budget=self._budget, cancel=cancel, source_saved=index > 0)
        key = self._key(index)
        with _workflow_capture(result, context=self._context,
                scope='stationary described columns; prescribed loads; total elastic response from initial reference',
                execution_id=self._verifier.reference.identity, budget=self._budget, cancel=cancel) as (record, arrays):
            for name, value, unit, owner in (
                    ('cohort_thickness_m', state.material.thickness_m, 'm', 'W02-material'),
                    ('grain_volume_m3', state.compaction.grain_volume_m3, 'm3', 'W03-compaction'),
                    ('void_ratio', state.compaction.void_ratio, '1', 'W03-compaction'),
                    ('reservoir_volume_m3', surface.reservoir_volume_m3, 'm3', 'W03-finite-water')):
                arrays[name] = _little_endian(value)
                record['fields'][name] = _field_record(arrays[name], dict(units=unit,
                    support='actual ordered W01 sampled columns', owner=owner, known='all values known'))
            record.update(producer='atlas-tectonics-column-assembly-v1', plan_id=self.plan_id,
                definition=self._definition,
                time_s=state.time_s, epoch_id=state.material.epoch_id, output_index=index,
                native_state_id=state.state_id, native_state_descriptor=state.descriptor(),
                accounts=dict(total_fluid_m3=state.total_fluid_m3,
                    reservoir_fluid_m3=state.reservoir_fluid_m3,
                    pore_fluid_m3=float(np.sum(state.compaction.grain_volume_m3*state.compaction.void_ratio)),
                    surface_allocation_source=surface.source_id,
                    load_ownership='W04 total reference load; thermal exactly once; feedback not applied'),
                restart=dict(checkpoint_id=key, native_state_id=state.state_id,
                    plan_id=self.plan_id, store_dependency='complete ArrayStore including native W01/W02/W03 closure',
                    current_source_required=True, output_index=index),
                restart_semantics='reconstruct this exact prepared definition and reopen its complete native store')
            complete = _identified(record)
        self.store.put(complete['product_id'], arrays, complete, budget=self._budget, cancel=cancel)
        self.store.put(key, {'commit':np.empty(0, dtype='u1')},
            dict(schema='atlas.w12-column-checkpoint.v1', plan_id=self.plan_id,
                 output_index=index, product_id=complete['product_id']), budget=self._budget, cancel=cancel)
        return complete

    def read_fields(self, product):
        return read_product(self.store, product, budget=self._budget)

    def _saved_product(self, index):
        marker = self.store.metadata(self._key(index))
        return None if marker is None else self.store.metadata(marker['product_id'])

    def run(self, output_index=None, *, cancel=None):
        check_event_or_callable(cancel, 'constitutive work cancelled')
        schedule = self._definition['schedule']
        target = len(schedule) if output_index is None else output_index
        product = self._saved_product(target)
        if product is not None:
            self._stats['restored_outputs'] += target+1
            check_event_or_callable(cancel, 'constitutive work cancelled')
            return product
        # Steps are marked in order, each after its data, so the first missing marker ends the saved steps.
        first = bisect_left(range(target), True, key=lambda index: not self.store.contains(self._key(index)))
        state = self.initial
        if first:
            state = load_w03_columns(self.store, self._saved_product(first-1)['native_state_id'], budget=self._budget)
            self._stats['restored_outputs'] += first
        for index in range(first, target+1):
            check_event_or_callable(cancel, 'constitutive work cancelled')
            if index:
                state = advance_w03_columns(state, **schedule[index-1], store=self.store,
                    budget=self._budget, context=self._verifier, cancel=cancel)
            surface = self.initial_surface if index == 0 else self._surface(state, cancel)
            support = self._support.solve(state, surface, store=self.store, cancel=cancel)
            product = self._save(state, surface, support, index, cancel)
            self._stats['computed_outputs'] += 1
        check_event_or_callable(cancel, 'constitutive work cancelled')
        return product

    def statistics(self):
        return dict(self._stats)

    def close(self):
        if getattr(self, '_closed', False):
            return
        try:
            if self._support is not None:
                self._support.close()
        finally:
            try:
                if self._verifier is not None:
                    self._verifier.close()
            finally:
                if self._lease is not None:
                    self._lease.__exit__(None, None, None)
                self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
