"""Initial heat method and finite-stock owner for the fresh interval driver."""
from atlas_tectonics._private.integration.geometry import runtime_spatial_fixture as _fixture
from atlas_tectonics._private.integration.runtime_initial_metrics import initial_metrics as initial_metrics

initial_partition = _fixture.initial_partition
initial_spatial_owner = _fixture.initial_spatial_owner
projection_allowances = _fixture.projection_allowances


def derivation():
    return dict(schema='atlas.private.initial-spatial-interface.v1', source=_fixture.__file__,
                default_heat_method='hybrid-mimetic')
