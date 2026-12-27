"""Explicit private recovery factory for the frozen I12/J6 endpoint.

All provenance, original-input, exact ledger and endpoint checks are the frozen
B1 factory, except its collar index is read with the actual native flat-int or
XYZ-list policy. This factory legitimately issues the existing B1 detached
binding after those checks; it constructs neither a live heat call nor a new
heat result. Native runtime/producer source identity is never rewritten.

Additive RAM recovery successor; historical producer source identity is
separate from the immutable original producer identity.
JSON views follow resources r4, exactly as in the B1 successor it wraps.
"""
from atlas_tectonics._private.integration.heat import restored_binding_ram_context as B1

R, I, C, STORE = B1.R, B1.I, B1.C, B1.STORE
EXCHANGE_SCHEMA = B1.EXCHANGE_SCHEMA
RestoredHeatBinding = B1.RestoredHeatBinding


def restore(store, receipt, *, owner, parent_spatial_state, parent_collar_state, spatial_state,
            collar_state, mesh, transport_snapshot, source_audit, exchange, execution,
            absolute_residual_target, expected_heat_result_id, budget, cancel=None, coarse_policy=None):
    """Authenticate stored I12 heat against separately restored committed state.

    The workflow reader must provide its committed parent/head and expected ID;
    this is not a replacement for native workflow source/transaction recovery.
    No producer is called. Returned ownership includes every decoded heat view.
    """
    return B1._restore(store, receipt, owner, parent_spatial_state, parent_collar_state, spatial_state,
                       collar_state, mesh, transport_snapshot, source_audit, exchange, execution,
                       absolute_residual_target, expected_heat_result_id, budget, cancel,
                       context_for=B1._context, binding_type=RestoredHeatBinding, coarse_policy=coarse_policy,
                       collar_value=B1._collar_value, finish_verify=B1._verify)
