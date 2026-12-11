"""#91 Slice 3: the joined control's final trace and exact closure are a save game.

One exact edit of runtime_joined_control's text, applied by both derived joined controls (heat/fresh_joined_control
for IV1, heat/prepared_joined_control for IV2 on) after the edit that gives them ``endpoint_checkpoints``. The
certification runs through ``iteration.saved_certify``: a restart of an interval that stopped after it reads the
saved solution instead of building the final trace and closing the graph again.
"""

_TRACE = (
    "            with T.PreparedDifferentialTrace(original_trace._native, case['volume_map'], interval,\n"
    "                    V.RadialLayer(*case.get('radial_layer', (10, 0, 3)), budget=budget), network=network,"
    " plate_ids=original_trace._plate_ids,\n"
    "                    endpoint=None, open_side='z0', max_moment_width=trace_moment_width(case['native']),\n"
    "                    max_volume_width=width, max_leaves=final_trace_max_leaves,\n"
    "                    component_partition=partition, budget=budget) as final_trace:\n"
    "                solution = iteration.certify(proposal, final_trace, bounds,\n"
    "                    max_l2_error_squared=10000, max_work_error=10000)\n")

_SAVED_TRACE = (
    "            with T.PreparedDifferentialTrace(original_trace._native, case['volume_map'], interval,\n"
    "                    V.RadialLayer(*case.get('radial_layer', (10, 0, 3)), budget=budget), network=network,"
    " plate_ids=original_trace._plate_ids,\n"
    "                    endpoint=None, open_side='z0', max_moment_width=trace_moment_width(case['native']),\n"
    "                    max_volume_width=width, max_leaves=final_trace_max_leaves,\n"
    "                    component_partition=partition, budget=budget,\n"
    "                    endpoint_checkpoints=endpoint_checkpoints) as final_trace:\n"
    "                solution = iteration.certify(proposal, final_trace, bounds,\n"
    "                    max_l2_error_squared=10000, max_work_error=10000)\n")

_SAVED = (
    "            def certify():\n"
    + ''.join('    '+line+'\n' for line in _SAVED_TRACE.splitlines()) +
    "                return solution\n"
    "            solution = iteration.saved_certify(endpoint_checkpoints, proposal, bounds, [\n"
    "                str(final_trace_max_leaves), str(width), str(trace_moment_width(case['native'])),\n"
    "                list(case.get('radial_layer', (10, 0, 3))), 10000, 10000], certify)\n")

EDIT = ('saved-final-trace-and-closure', _TRACE, _SAVED)
THREADING_EDITS = (
    ('forward-checkpoints-to-iteration',
     'max_orientation_leaves=orientation_max_leaves, max_partition_components=max_partition_components,',
     'max_orientation_leaves=orientation_max_leaves, max_partition_components=max_partition_components,\n'
     '            endpoint_checkpoints=endpoint_checkpoints,'),
    ('forward-checkpoints-to-spatial-advance',
     '            accepted = workflow.advance_spatial(source, bounds, mesh, cancel=cancel, **arguments)\n',
     '            accepted = workflow.advance_spatial(source, bounds, mesh, cancel=cancel,\n'
     '                                                endpoint_checkpoints=endpoint_checkpoints, **arguments)\n'),
)
