"""Lossless W06 ocean snapshot payloads for the existing checked ArrayStore.

Thermal fields are retained; cheap exact geometry, validity and export provenance
are reconstructed from the bound plan. Restore never evaluates an age/depth
thermal kernel. Chunk authentication/publication belong to the workflow/store.
"""
from __future__ import annotations

import numpy as np

from atlas_tectonics._validation import TectonicsError, frozen, scalar
from atlas_tectonics._validation import within_budget
from atlas_tectonics.integration.resources import select_budget
from atlas_tectonics.integration.resources import check_event
from atlas_tectonics.spreading.cooling import PreparedSpreadingCooling, _export_history, _state as _constant_state
from atlas_tectonics.spreading.history_cooling import PreparedHistoryCooling, HistoryThermalExport, _state as _history_state


_SCHEMA = 'atlas.w06-ocean-checkpoint.v1'


def _kind(plan):
    if type(plan) is PreparedSpreadingCooling:
        return 'constant'
    if type(plan) is PreparedHistoryCooling:
        return 'history'
    raise TectonicsError('typed prepared W06 ocean cooling plan required')


def _work_bytes(plan, export_count):
    # Includes captured thermal buffers, derived geometry/fields and metadata
    # identity serialisation with maximally escaped 256-character identifiers.
    # The motion evaluator retains its own explicit, composable work admission.
    return ((128*(len(plan.spreading.phases)+5)+256)*plan.spreading.grid.cells
            +65536*export_count+65536)


def pack_ocean(plan, state, *, budget=None, cancel=None):
    """Return lossless arrays and a strict source/state-binding metadata record.

    Fixed keys: cell_values, centre_values, heat_accounts_j, water_accounts_m3.
    History adds export_accounts (one enthalpy/water pair per first-exit record).
    Returned arrays are immutable. No duplicate geometry, fractions or masks.
    """
    kind = _kind(plan); check_event(cancel, 'regional transport cancelled; no candidate published')
    count = len(state.exports)
    resource = plan._budget if budget is None else select_budget(budget)
    within_budget(resource, plan._budget, 'call budget must descend from the prepared run budget')
    with resource.reserve(_work_bytes(plan, count), category='ocean-checkpoint-pack'):
        plan._check(state); check_event(cancel, 'regional transport cancelled; no candidate published')
        arrays = dict(cell_values=state.cell_values, centre_values=state.centre_values,
            heat_accounts_j=state.heat_accounts_j, water_accounts_m3=state.water_accounts_m3)
        if kind == 'history':
            arrays['export_accounts'] = frozen(np.array(
                [(e.enthalpy_j, e.water_m3) for e in state.exports], dtype=np.float64).reshape(-1, 2))
        meta = dict(schema=_SCHEMA, kind=kind, plan_id=plan.plan_id,
            motion_plan_id=plan.spreading.plan_id, execution_id=plan.spreading.execution_id,
            time_s=state.time_s, intervals=state.motion.intervals,
            motion_parent_id=state.motion.parent_state_id, thermal_parent_id=state.parent_state_id,
            motion_state_id=state.motion.state_id, thermal_state_id=state.state_id, export_count=count)
        check_event(cancel, 'regional transport cancelled; no candidate published')
        return arrays, meta


def _geometry(plan, motion, kind):
    source = plan.spreading
    if kind == 'history':
        rows = motion.intersections
        occupied = np.bincount(rows[:, 0].astype(np.intp), weights=rows[:, 2], minlength=source.grid.cells)
        valid = motion.centre_valid
    else:
        occupied = motion.cell_geometry[..., 0].sum(axis=0)
        local_edges = source.grid.edges_m-source.motion.ridge_position_m
        centres = local_edges[:-1]+.5*np.diff(local_edges)
        left = source.motion.left_velocity_m_s*motion.elapsed_s
        right = source.motion.right_velocity_m_s*motion.elapsed_s
        valid = (centres >= left) & (centres <= right) & (motion.elapsed_s > 0)
    fraction = occupied/source.grid.widths_m
    return occupied, fraction, valid


def restore_ocean(plan, arrays, meta, *, time_s, intervals, motion_parent_id,
                  thermal_parent_id, budget=None, cancel=None):
    """Restore an exact typed thermal state without re-evaluating thermal fields."""
    kind = _kind(plan); check_event(cancel, 'regional transport cancelled; no candidate published')
    end = scalar(time_s, 'expected checkpoint time'); count = intervals
    origin = plan.spreading.time_s
    export_count = meta['export_count']
    resource = plan._budget if budget is None else select_budget(budget)
    within_budget(resource, plan._budget, 'call budget must descend from the prepared run budget')
    with resource.reserve(_work_bytes(plan, export_count), category='ocean-checkpoint-restore'):
        plan._check(plan.initial); check_event(cancel, 'regional transport cancelled; no candidate published')
        captured = {name: frozen(value) for name, value in arrays.items()}
        elapsed = scalar(end-origin, 'checkpoint elapsed time', nonnegative=True)
        motion = plan.spreading._evaluate(end, elapsed, count, motion_parent_id, resource, cancel)
        _, fraction, valid = _geometry(plan, motion, kind)
        if kind == 'history':
            values = captured['export_accounts']
            exports = tuple(HistoryThermalExport(history,
                plan.parameters.left_export_id if history.side == 'left' else plan.parameters.right_export_id,
                float(row[0]), float(row[1])) for history, row in zip(motion.exports, values, strict=True))
            make = _history_state
        else:
            exports = _export_history(plan.spreading, elapsed, plan.parameters)
            make = _constant_state
        result = make(plan, motion, thermal_parent_id, exports, captured['cell_values'],
            captured['centre_values'], fraction, valid, captured['heat_accounts_j'], captured['water_accounts_m3'])
        plan._check(result); check_event(cancel, 'regional transport cancelled; no candidate published')
        return result
