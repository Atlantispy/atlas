"""Private exact integrated-transfer projection with actual-operation owners.

Same mathematical/provenance checks as frozen projection r2. Canonical integer
part equality avoids unused products; last-use scratch drops preserve output.
No numerical
solve, endpoint face trace, native issue or acceptance is inferred. Arithmetic
and output codec are separate owned lifetimes; no global interior denominator
growth estimate is used. Selected GMP is gated when the method is invoked.
JSON views follow resources r4; the metric decode is released after its one
cell-order check instead of being carried through projection and issuance.
"""
from fractions import Fraction
from itertools import zip_longest
import sys

from atlas_tectonics._private.integration.heat import finish_kernel as A
from atlas_tectonics._private.integration.heat import issuer_resources as R
from atlas_tectonics._private.integration.heat import public_float as PUBLIC
from atlas_tectonics._private.integration.heat import projection_numerics as NUMERICS
from atlas_tectonics._private.integration.heat import heat_ledger_issuer_patch as HEAT_LEDGER
from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
from atlas_tectonics._private.integration.heat import indexed_runtime as INDEXED


def _hex(value):
    return [hex(int(value.numerator)), hex(int(value.denominator))]


def _layer_values(record, bundled, field):
    raw = getattr(record, field) if bundled else record.get(field)
    if raw is None:
        return None
    if bundled:
        return raw
    return tuple(Fraction(int(n), int(d)) for n, d in raw)


def _encode(record, exact, geometry, ordered_cell_ids, arrays, state_id, dt, cancel, record_scope=None, *,
            issued_inputs=False, layer_loaded=None, layer_delta=None):
    from atlas_tectonics._private.integration.heat.finish_issue_owned import _IssuedSealBundle
    bundled = type(record) is _IssuedSealBundle
    metadata = dict(schema=PUBLIC.PROJECTED_SNAPSHOT,
        native_issue_performed=False, native_resource_admitted=False, production_acceptance=False,
        private_result_id=record.result_id if bundled else record['result_id'],
        geometry_id=geometry.geometry_id,
        unverified_advance_context=dict(state_id=state_id, duration_s=dt),
        origin_binding_status='NOT_ESTABLISHED: native plan, state, duration and numerical geometry provenance must be bound by the native producer before adoption',
        cell_ids=ordered_cell_ids, face_ids=(geometry._face_ids
            if issued_inputs and record_scope is None and type(geometry._face_ids) is tuple
            else list(geometry._face_ids)),
        endpoint_face_trace_status=A.TRACE_STATUS,
        method_id=record.method_id if bundled else record['method_id'],
        independently_supplied_absolute_residual_target=_hex(exact['target']),
        exact_corrected_enthalpy_j=(list(map(_hex, exact['new'])) if record_scope is None else HEAT_LEDGER.exact_rows(exact['new'], record_scope, lambda: R.check(cancel))),
        exact_cell_storage_residual_j=(list(map(_hex, exact['public'])) if record_scope is None else HEAT_LEDGER.exact_rows(exact['public'], record_scope, lambda: R.check(cancel))),
        exact_paired_face_energy_j=(list(map(_hex, exact['canonical'])) if record_scope is None else HEAT_LEDGER.exact_rows(exact['canonical'], record_scope, lambda: R.check(cancel))),
        exact_source_energy_j=_hex(exact['source_total']),
        exact_outward_boundary_energy_j=_hex(exact['outward']),
        accounting='Native storage residual is TOTAL public residual; signed exact face amounts are not projected to binary64.')
    if layer_loaded is not None:
        metadata['layer_loaded_enthalpy_j'] = (
            list(map(_hex, layer_loaded)) if record_scope is None
            else HEAT_LEDGER.exact_rows(layer_loaded, record_scope, lambda: R.check(cancel)))
    if layer_delta is not None:
        metadata['layer_split_delta_j'] = (
            list(map(_hex, layer_delta)) if record_scope is None
            else HEAT_LEDGER.exact_rows(layer_delta, record_scope, lambda: R.check(cancel)))
    # Native projection has already checked and captured these sequences. Its
    # owner stays live until the independent immutable snapshot is admitted.
    if not issued_inputs:
        arrays = tuple(map(LIVE_SPATIAL.float_list, arrays))
    output = dict(metadata=metadata, arrays=dict(
        enthalpy_j=record.enthalpy_j if bundled else record['enthalpy_j'],
        temperature_k=record.temperature_k if bundled else record['temperature_k'],
        input_enthalpy_j=arrays[0],
        input_capacity_j_k=arrays[1], input_source_w=arrays[2]))
    if record_scope is None:
        R.stream_hash(output, cancel)
    # Compact rows are authenticated once by the final ledger codec.
    return output


def project(result, geometry, *, cell_ids, enthalpy_j, capacity_j_k, source_w,
            duration_s, state_id, absolute_residual_target, budget, cancel=None, record_scope=None):
    """Return an owned projection and private metadata for the supplied inputs.

    Capture caller sequences, check cell order against the metric and verify
    the result seal and metric identity before returning. Issuance is separate.
    """
    return _project(result, geometry, cell_ids=cell_ids, enthalpy_j=enthalpy_j,
        capacity_j_k=capacity_j_k, source_w=source_w, duration_s=duration_s, state_id=state_id,
        absolute_residual_target=absolute_residual_target, budget=budget, cancel=cancel, record_scope=record_scope)


def _project(result, geometry, *, cell_ids, enthalpy_j, capacity_j_k, source_w,
             duration_s, state_id, absolute_residual_target, budget, cancel=None, record_scope=None,
             sealed_output=None):
    work = R.workspace(budget, 0, cancel=cancel, category='private-heat-projection-r3-owner')
    work.__enter__()
    try:
        n = geometry.cell_count
        work.stack.enter_context(R.workspace(budget, 65536+R.UNIT*(4*n+16), cancel=cancel,
                                             category='private-heat-projection-input-capture'))
        def capture(values):
            result = []
            for value in values:
                R.check(cancel)
                result.append(value)
            return result
        # The fixed issuers own decoded IDs and fresh Python float lists through packaging.
        issued_inputs = sealed_output is not None
        ordered = cell_ids if issued_inputs else capture(cell_ids)
        arrays = (enthalpy_j, capacity_j_k, source_w)
        if not issued_inputs:
            arrays = tuple(map(capture, arrays))
        dt = float(duration_s)
        blob = result._sealed
        record_owner, issued_record = R._verified_private(result,
            budget=budget, cancel=cancel, expected_seal=sealed_output.pop() if sealed_output else None)
        work.stack.enter_context(record_owner)
        record = record_owner.value
        # The complete metric decode serves this one order check; it is not
        # carried through exact projection, codec and issuance.
        if not issued_record and (
                record.get('schema') != A.SCHEMA or record.get('private_only') is not True
                or record.get('production_acceptance') is not False
                or record.get('endpoint_face_trace_status') != A.TRACE_STATUS):
            raise ValueError('Expected distinct private integrated-transfer result')
        # This workspace already funds the ordered identity list. Indexed
        # access replaces only the formerly whole-mesh decode/order check.
        # Exhaust the metric iterator so its decoded workspace exits normally even on mismatch.
        ids = INDEXED.ordered_cell_ids(geometry, cancel=cancel)
        mismatch = False
        for actual, expected in zip_longest(ordered, ids, fillvalue=object()):
            if actual != expected:
                mismatch = True
        if mismatch:
            raise ValueError('Original cell order differs from the actual metric complex')
        calculate = NUMERICS._calculate_issued if issued_record else NUMERICS.calculate
        numerical = work.stack.enter_context(calculate(record, geometry, *arrays, dt,
            absolute_residual_target, budget=budget, cancel=cancel))
        exact = numerical.value
        groups = tuple(exact[key] for key in ('new', 'public', 'canonical'))
        groups += ((exact['target'], exact['source_total'], exact['outward']),)
        from atlas_tectonics._private.integration.heat.finish_issue_owned import _IssuedSealBundle
        bundled = type(record) is _IssuedSealBundle
        layer_loaded = _layer_values(record, bundled, 'layer_loaded_enthalpy_j')
        layer_delta = _layer_values(record, bundled, 'layer_split_delta_j')
        if layer_loaded:
            groups += (layer_loaded,)
        if layer_delta:
            groups += (layer_delta,)
        # Native mpq getters can allocate part copies. Fund those from owned
        # object allocation before inspecting bit lengths in the codec plan.
        largest = max(sys.getsizeof(value) for group in groups for value in group)
        with R.workspace(budget, 65536+4*largest, cancel=cancel):
            codec = R.projection_output_plan(groups, budget=budget, cancel=cancel)
        work.stack.enter_context(R.workspace(budget, codec['bytes'] if record_scope is None else
                                             HEAT_LEDGER.compact_codec_bytes(exact, R, budget, cancel), cancel=cancel,
                                             category='private-heat-projection-actual-codec'))
        projected = _encode(record, exact, geometry, ordered, arrays, state_id, dt, cancel, record_scope,
                            issued_inputs=issued_inputs, layer_loaded=layer_loaded, layer_delta=layer_delta)
        if result._sealed is not blob or geometry.geometry_id != INDEXED.metric_identity(geometry, cancel=cancel):
            raise ValueError('Private result or actual metric identity changed during projection')
        projected['metadata']['projection_resource_policy'] = dict(
            derived_before_each_exact_operation=True, numerical=numerical.inventory,
            output_components=codec['components'], output_widths_derived_after_validation_before_encoding=True,
            allocator_or_rss_bound=False, native_admission=False, single_verified_private_decode=True)
        private_meta = (dict(result_id=record.result_id, method_id=record.method_id)
                        if hasattr(record, 'seal') else record)
        return R.P.OwnedSolve((projected, private_meta), work)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise
