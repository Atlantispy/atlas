"""Fixed FINISH with completed-conversion custody before numerical stages.

Frozen FINISH7 mathematics, exact values, source checks and observer events are
unchanged. The conversion producer returns its COMPLETE needed graph before
LIFE.compact admits that graph and retires conversion/metadata scratch. Caller
inputs retain their pre-existing external custody. No supplied producer or
saved-result callback is accepted; this remains private accounted ownership,
not a whole-case fit, allocator/RSS theorem or native production admission.

R10 is R9 on finish issue owned r4, which declares its two encodings as a single
step of a metered call, and on stage lifetime r3. Nothing else differs.

R11 is R10 on closed owned r5 (exact endpoint certificate reuse in the closed
guard). Nothing else differs.
"""
from concurrent.futures import CancelledError
import math
from time import perf_counter
import sys
from typing import TYPE_CHECKING, cast
if TYPE_CHECKING:
    from atlas_tectonics._private.integration.heat.finish_inventory import InventoryPlan

from atlas_tectonics._private.integration.heat import finish_kernel as K
from atlas_tectonics._private.integration.heat import correction_owned as C
from atlas_tectonics._private.integration.heat import closed_owned as Q
from atlas_tectonics._private.integration.heat import finish_entry_arithmetic as E
from atlas_tectonics._private.integration.heat import finish_issue_owned as I
from atlas_tectonics._private.integration.heat import predictor_saves as SAVES
from atlas_tectonics._private.integration.heat import stage_lifetime as LIFE

A, PUBLIC = K.A, K.PUBLIC
METHOD = I.METHOD  # Numerical issuer unchanged.
EndpointTraceUnavailable = K.EndpointTraceUnavailable
PrivateNumericalResult = K.PrivateNumericalResult
_q = A.rational


def _convert_values(old, capacity, dt, source, normalized_boundary, face_ids,
                    low, high, target_value, check):
    """The unchanged conversion producer; omitted locals die on this return."""
    started = perf_counter()
    def walk(values):
        return K._walk(values, check)
    try:
        target = _q(target_value)
        if target <= 0 or not math.isfinite(PUBLIC.public_float(target)):
            raise ValueError('Nonpositive or nonfinite absolute residual target')
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError('An independently supplied positive finite absolute residual target is required') from error
    cap, previous, physical_source = [[_q(float(v)) for v in walk(values)]
                                      for values in (capacity, old, source)]
    n = len(cap)
    timestep = _q(float(dt))
    source_energy = [timestep*p for p in walk(physical_source)]
    load = [e+s for e, s in walk(zip(previous, source_energy, strict=True))]
    low_energy = [_q(e) for e in walk(low['energy'])]
    low_faces, low_pair_defect = K._face_fluxes(low, n, check)
    high_faces, high_pair_defect = K._face_fluxes(high, n, check)
    face_ids = list(walk(face_ids))
    if len(face_ids) != len(low_faces) or len(set(face_ids)) != len(face_ids) or any(
            not isinstance(fid, str) or not fid for fid in walk(face_ids)):
        raise ValueError('One unique supplied physical identifier per face required')
    boundary = dict(normalized_boundary)
    fixed, prescribed = {}, {}
    for f, fid in walk(enumerate(face_ids)):
        if fid not in boundary:
            continue
        kind, value = boundary[fid]
        if kind == 'temperature':
            fixed[f] = _q(float(value))
        else:
            prescribed[f] = timestep*_q(float(value))
    loaded = load[:]
    for f, energy in walk(prescribed.items()):
        loaded[low_faces[f][0]] -= energy
    hull = [e/c for e, c in walk(zip(loaded, cap, strict=True))]+list(fixed.values())
    bounds = min(hull), max(hull)
    return dict(started=started, target=target, cap=cap, previous=previous,
        source_energy=source_energy, load=load, low_energy=low_energy,
        low_faces=low_faces, high_faces=high_faces, low_pair_defect=low_pair_defect,
        high_pair_defect=high_pair_defect, face_ids=face_ids, fixed=fixed,
        prescribed=prescribed, bounds=bounds)


def _converted_inputs(old, capacity, dt, source, normalized_boundary, face_ids,
                      low, high, target_value, budget, check):
    """Own input planning and conversion until their complete producer returns."""
    operands = dict(old=old, capacity=capacity, dt=dt, source=source,
        normalized_boundary=normalized_boundary, face_ids=face_ids, low=low, high=high,
        absolute_residual_target=target_value)
    initial = K.INVENTORY.admit('inputs', operands, budget=budget, cancel=check)
    from atlas_tectonics._private.integration.heat import gmp_resources as resources
    try:
        work = resources.OwnedWorkspace(budget, cast('InventoryPlan', initial.value).inventory.total(),
            category='heat-finish-inputs-private', cancelled=check)
        work.__enter__()
    except BaseException:
        initial.__exit__(*sys.exc_info())
        raise
    work.stack.enter_context(initial)
    try:
        value = _convert_values(old, capacity, dt, source, normalized_boundary,
            face_ids, low, high, target_value, check)
        return K.OWNERS.OwnedSolve(value, work)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise


def _orchestration_bytes(face_count):
    """Fixed later metadata/owner references, never rational-width estimates.

    256 KiB baseline; 128 container units for three stage inventories, stability,
    result/diagnostic dictionaries, owner/stack frames and iterators; one unit
    per face for the temporary permitted-face set. Numerical graphs have
    separate owners.
    """
    return 262144+1024*(128+face_count)


def _finish_info(started, low_pair_defect, high_pair_defect, limited, stability,
                 correction, closed_guard_selection, stages):
    return dict(
        seconds=perf_counter()-started,
        phase='post-predictor-finish-only',
        predictor_solves_performed=0,
        low_pair_defect=low_pair_defect,
        high_pair_defect=high_pair_defect,
        limited_nonzero_faces=limited,
        stability=stability,
        correction=correction,
        closed_guard_selection=closed_guard_selection,
        production_resource_admitted=False,
        paired_global_identity=True,
        production_acceptance=False,
        endpoint_face_trace_available=False,
        resource_route='FIXED_EXACT_OPERATION_LIVE_ARRAY_POLICY_NOT_NATIVE_OR_RSS',
        stage_inventories=stages,
        retained_owner_required=True,
        debug_record_views='New caller-owned allocations; not an unbounded borrowed-view allowance',
    )


def _validate_restored_state(saved, n, low_faces, label):
    if len(saved['corrected']) != n or len(saved['faces']) != len(low_faces):
        raise ValueError(f'Saved finish {label} vector length mismatch')
    for (i, j, _), (li, lj, _) in zip(saved['faces'], low_faces, strict=True):
        if (i, j) != (li, lj):
            raise ValueError(f'Saved finish {label} face owners differ from supplied faces')


def _recompute_residual(low_energy, low_faces, load, *, budget, cancelled):
    """Recompute the exact LOW cell ledger residual from fresh inputs under arithmetic custody."""
    from atlas_tectonics._private.integration.heat import gmp_resources as resources
    G = A.exact_library()
    work = resources.OwnedWorkspace(budget, 65536, category='heat-finish-saved-residual', cancelled=cancelled)
    work.__enter__()
    owner = C._OwnerWorkspace(work)
    try:
        ar = E.Arithmetic(work, G, resources, len(low_energy), len(low_faces), 1, cancelled)
        owner.arithmetic = ar
        residual = Q._residual(ar, low_energy, low_faces, load)
        ar.settle(residual)
        return C.CorrectionOwner(residual, owner)
    except BaseException:
        owner.__exit__(*sys.exc_info())
        raise


def _restore_issue(saved_issue, cell_count, work, budget, check, started, amount, saves):
    if len(saved_issue['correction']['full_candidate']) != cell_count:
        raise ValueError('Saved finish result cell count mismatch')
    work.stack.enter_context(budget.reserve(SAVES.finish_held(saved_issue, check),
        category='heat-finish-saved-result'))
    saves.finish_taken.append('issue')
    result = K.PrivateNumericalResult(saved_issue['sealed'])
    info = _finish_info(
        started, saved_issue['low_pair_defect'], saved_issue['high_pair_defect'],
        saved_issue['limited'], saved_issue['stability'], saved_issue['correction'],
        saved_issue['closed_guard_selection'], saved_issue['stage_inventories'])
    info.update(input_conversion_custody=saved_issue['input_conversion_custody'],
        input_conversion_producer_workspace_released=True,
        orchestration_accounted_bytes=amount)
    return result, info


def _run(work, budget, converted, check, observe, sealed_output, saves=None, input_conversion_custody=None):
    started = converted['started']
    (target, cap, previous, source_energy, load, low_energy, low_faces, high_faces,
     low_pair_defect, high_pair_defect, face_ids, fixed, prescribed, bounds) = (
        converted[key] for key in ('target', 'cap', 'previous', 'source_energy', 'load',
            'low_energy', 'low_faces', 'high_faces', 'low_pair_defect', 'high_pair_defect',
            'face_ids', 'fixed', 'prescribed', 'bounds'))
    def walk(values):
        return K._walk(values, check)
    def retain(owner, stage):
        retained = work.stack.enter_context(owner)
        if observe is not None:
            observe('finish-'+stage+'-workspace-admitted')
        return retained
    closed = not fixed and not any(source_energy) and not any(prescribed.values())
    stability = dict(kind='loaded-temperature-convex-hull', closed_source_free=closed,
        high_spatial_coercivity_claimed=False, spatial_accuracy_separately_required=True)
    saved_guard = None if (saves is None or not closed) else saves.take_finish('guard', budget, check=check)
    saved_correction = None if (saved_guard is not None or saves is None) else saves.take_finish(
        'correction', budget, check=check)
    restored = saved_guard if saved_guard is not None else saved_correction
    if restored is not None:
        stage_name = 'guard' if saved_guard is not None else 'correction'
        _validate_restored_state(restored, len(low_energy), low_faces, stage_name)
        work.stack.enter_context(budget.reserve(SAVES.finish_held(restored, check),
            category=f'heat-finish-saved-{stage_name}'))
        saves.finish_taken.append(stage_name)
        corrected, faces = restored['corrected'], restored['faces']
        limited, correction = restored['limited'], restored['correction']
        stages = list(restored['stage_inventories'])
        residual = work.stack.enter_context(
            _recompute_residual(low_energy, low_faces, load, budget=budget, cancelled=check)).value
        if saved_guard is not None:
            guard_selection = saved_guard['selection']
            stability.update(kind='loaded-bounds-and-closed-stock-quadratic-decay',
                             scalar=saved_guard['theta'], certificate=saved_guard['certificate'])
    if saved_guard is None:
        if saved_correction is None:
            correction_owner = retain(C.correct(low_energy, cap, low_faces, high_faces,
                bounds, set(fixed), budget=budget, cancelled=check), 'correction')
            corrected, faces, alphas, correction = correction_owner.value
            ar = correction_owner._workspace.arithmetic
            # C-1 (ruling 4d): the correction keeps this ledger; the re-check lives in its test only.
            residual = Q._residual(ar, low_energy, low_faces, load)
            ar.settle((correction_owner.value, residual))
            # Comparisons here inspect only exact alpha 0..1, and prior existing face
            # equality. Their conservative cross-products are explicitly admitted.
            limited = 0
            for alpha, lo, hi in walk(zip(alphas, low_faces, high_faces, strict=True)):
                if ar.less(alpha, 1) and not ar.equal(lo[2], hi[2]):
                    limited += 1
            ar.settle()
            stages = [dict(stage='correction', **correction_owner.inventory)]
            if saves is not None:
                saves.save_finish('correction', dict(
                    corrected=corrected, faces=faces, limited=limited,
                    correction=correction, stage_inventories=stages), budget, check=check)
        guard_selection = None
        if closed:
            closed_owner = retain(Q.closed_guard(previous, cap, low_energy, corrected, low_faces, faces,
                bounds, budget=budget, cancelled=check), 'closed_guard')
            guard = closed_owner.value
            corrected, faces = guard['exact_energy'], guard['physical_faces']
            guard_selection = guard['selection']
            stability.update(kind='loaded-bounds-and-closed-stock-quadratic-decay',
                             scalar=guard['theta'], certificate=guard['certificate'])
            stages.append(dict(stage='closed_guard', **closed_owner.inventory))
            if saves is not None:
                saves.save_finish('guard', dict(
                    corrected=corrected, faces=faces, theta=guard['theta'],
                    certificate=guard['certificate'], selection=guard_selection, limited=limited,
                    correction=correction, stage_inventories=stages), budget, check=check)
    issue_owner = retain(I.issue(previous, cap, corrected, faces, face_ids, source_energy,
        residual, target, fixed, prescribed, check, budget=budget,
        _sealed_output=sealed_output), 'issue')
    result = issue_owner.value
    check()
    if hasattr(issue_owner, 'inventory'):
        stages.append(dict(stage='issue', **issue_owner.inventory))
    info = _finish_info(started, low_pair_defect, high_pair_defect, limited, stability,
                        correction, guard_selection, stages)
    if saves is not None:
        ar_issue = getattr(getattr(issue_owner, '_workspace', None), 'arithmetic', None)
        retained_rec = getattr(ar_issue, 'retained_record', None)
        result_id = (retained_rec['result_id']
                     if type(retained_rec) is dict and 'result_id' in retained_rec
                     else result.result_id)
        saves.save_finish('issue', dict(
            result_id=result_id, sealed=result._sealed,
            low_pair_defect=low_pair_defect, high_pair_defect=high_pair_defect,
            limited=limited, stability=stability, correction=correction,
            closed_guard_selection=guard_selection, stage_inventories=stages,
            input_conversion_custody={} if input_conversion_custody is None else input_conversion_custody),
            budget, check=check)
    return result, info


def finish(old, capacity, dt, source, normalized_boundary, face_ids, low, high,
           absolute_residual_target, cancelled=None, *, budget, observe=None,
           _sealed_output=None, saves=None, issue_checked: bool = False):
    """Same fixed FINISH API; input and output borrows require their owners."""
    started = perf_counter()
    def check():
        if cancelled is not None and cancelled():
            raise CancelledError('Private conservative heat finish cancelled')
        return False
    check()
    from atlas_tectonics._private.integration.heat import gmp_resources as resources
    amount = _orchestration_bytes(len(face_ids))
    work = resources.OwnedWorkspace(budget, amount,
        category='heat-finish-orchestration-private', cancelled=check)
    work.__enter__()
    try:
        saved_issue = (None if (saves is None or issue_checked)
                       else saves.take_finish('issue', budget, check=check))
        if saved_issue is not None:
            result = _restore_issue(saved_issue, len(old), work, budget, check, started, amount, saves)
            return K.OWNERS.OwnedSolve(result, work)
        raw = work.stack.enter_context(_converted_inputs(old, capacity, dt, source,
            normalized_boundary, face_ids, low, high,
            absolute_residual_target, budget, check))
        # The complete conversion frame has gone before any release credit.
        # No converted value is borrowed by this frame before full transfer.
        converted = work.stack.enter_context(LIFE.compact(raw, budget=budget,
            cancelled=check, category='heat-completed-finish-inputs'))
        raw = None  # its closed handle may remain on the stack, never its graph
        # External callers keep their own input custody; drop OUR aliases.
        old = capacity = dt = source = normalized_boundary = face_ids = None
        low = high = absolute_residual_target = None
        result = _run(work, budget, converted.value, check, observe, _sealed_output,
                      saves, converted.retention)
        result[1].update(input_conversion_custody=converted.retention,
            input_conversion_producer_workspace_released=True,
            orchestration_accounted_bytes=amount)
        return K.OWNERS.OwnedSolve(result, work)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise
