"""Uninstalled joined-caller seam for the q297 diagnostic END provider.

The selected derived joined source remains unchanged. This creates only a
separate candidate and does not select a provider or open a run/store.
"""

def transform(source):
    signature = ('                              before_advance=None, completed_observer=None, max_partition_components=8192,\n'
                 '                              endpoint_checkpoints=None):\n')
    signature_new = ('                              before_advance=None, completed_observer=None, max_partition_components=8192,\n'
                     '                              endpoint_checkpoints=None, end_geometry_provider_factory=None,\n'
                     '                              end_mesh_scope=nullcontext):\n')
    call = ("            mesh = H.build_differential_mesh(funding, bounds, partition.supports, endpoint='end',\n"
            '                max_geometry_volume_error_m3=volume_error, max_leaves=thermal_max_leaves,\n'
            '                max_witness_refinements=thermal_witness_refinements,\n'
            "                closed_graph=solution.graph, budget=budget, max_thermal_span_m=case.get('max_thermal_span_m'),\n"
            '                **_PUBLISH_MESH.mesh_options(workflow, partition, parallel=ale_parallel))\n')
    call_new = ('            with end_mesh_scope():\n'
                "                mesh = H.build_differential_mesh(funding, bounds, partition.supports, endpoint='end',\n"
                '                    max_geometry_volume_error_m3=volume_error, max_leaves=thermal_max_leaves,\n'
                '                    max_witness_refinements=thermal_witness_refinements,\n'
                "                    closed_graph=solution.graph, budget=budget, max_thermal_span_m=case.get('max_thermal_span_m'),\n"
                "                    **({} if end_geometry_provider_factory is None else {'end_geometry_provider':\n"
                '                        end_geometry_provider_factory(interval=interval, partition=partition,\n'
                '                            funding=funding, bounds=bounds, closed_graph=solution.graph, budget=budget)}),\n'
                '                    **_PUBLISH_MESH.mesh_options(workflow, partition, parallel=ale_parallel))\n')
    text = source
    for label, old, new in (('signature', signature, signature_new), ('call', call, call_new)):
        if text.count(old) != 1:
            raise ValueError('source-text anchor missing or ambiguous: q297-provider-'+label)
        text = text.replace(old, new, 1)
    compile(text, 'runtime_joined_control.py[q297-provider-candidate]', 'exec', dont_inherit=True)
    return text
