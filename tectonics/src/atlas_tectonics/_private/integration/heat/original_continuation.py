"""Current-state pressure and trace control for both successor routes."""
from atlas_tectonics._private.integration import runtime_continuation_control as _control

continuation_pressure_force = _control.continuation_pressure_force


def derivation():
    return dict(schema='atlas.private.continuation-interface.v1', source=_control.__file__,
                defaults=dict(pressure_max_leaves=4096, current_trace_max_leaves=64),
                compact_partition_support=True, original_funding_transfer=True,
                error_limits_changed=False)
