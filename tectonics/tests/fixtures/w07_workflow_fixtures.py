"""Shared W07 geological workflow fixtures from real W01/W02/W07 geology inputs."""
from contextlib import contextmanager
from dataclasses import replace

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.codecs.storage import ArrayStore, Compression, StoreLimits
from atlas_tectonics.integration.workflows.regional_mechanics_workflow import PreparedW07Workflow, W07BoundaryMotion
from atlas_tectonics.regional.execution import RegionalMechanicsScales
from atlas_tectonics.regional.geology import bind_regional_geology
from atlas_tectonics.regional.transport import HeatBoundary
from tests.fixtures.w01_geology_fixtures import SOURCE
from tests.fixtures.w07_geology_fixtures import geology_fixture


LIMITS = StoreLimits(65536, 8*1024**2, 64*1024**2)
SCALES = RegionalMechanicsScales(1., 1.)


def open_store(path, budget, cls=ArrayStore):
    """Explicit temporary-store policy, shared with the acceptance runner."""
    return cls(path, limits=LIMITS,
        compression=Compression(codec='raw', shuffle='none'), budget=budget)


@contextmanager
def make_workflow_fixture(route, *, layered=False, nx=4, nz=4, store=None,
        budget=None, output_times_s=None, interval_steps=None, speed=0.,
        thermal=False, heat_production=0., density_law='reference-constant',
        boundary_kind=None, shear_rate_s_1=0., surface_amplitude_m=0.,
        **workflow_changes):
    """Yield a real W01/W02 -> geological binding -> prepared W07 workflow.

    The fixture creates no store by itself. Default outputs are (0,) for steady
    and (0,.01,.02) for evolving routes. Public keyword overrides are explicit
    workflow inputs; source material fields remain owned by geology_fixture.
    """
    owner = WorkBudget(128*1024**2) if budget is None else budget
    state, bind = geology_fixture(layered=layered, thermal=thermal, speed=speed,
        density_law=density_law, nx=nx, nz=nz, heat_production=heat_production, budget=owner)
    kind = ('source-translation' if speed else 'closed') if boundary_kind is None else boundary_kind
    if kind != 'source-translation':
        bind['ownership'] = replace(bind['ownership'], boundary_motion_owner='W07-boundary', boundary_source=SOURCE)
    geology = bind_regional_geology(state, **bind, budget=owner)
    times = ((0.,) if route == 'steady' else (0., .01, .02)) if output_times_s is None else output_times_s
    arguments = dict(route=route, scales=SCALES, interval_steps=interval_steps, store=store, budget=owner)
    if route != 'surface':
        arguments.update(boundary_motion=W07BoundaryMotion(kind, SOURCE, shear_rate_s_1), physical_mean_pressure_pa=10.)
    if route == 'thermal':
        arguments.update(heat_boundaries={side: HeatBoundary(None, 'outward_flux', 0.)
            for side in ('left', 'right', 'bottom', 'top')}, heat_boundary_source=SOURCE)
    if route == 'surface' and surface_amplitude_m:
        arguments.update(surface_perturbation_m=surface_amplitude_m*np.cos(np.pi*np.linspace(0., 1., 2*nx+1)),
            perturbation_source=SOURCE)
    arguments.update(workflow_changes)
    with PreparedW07Workflow(geology, times, **arguments) as workflow:
        yield workflow


def output_signature(output):
    """Complete scientific identity, independent of the persistence codec."""
    return dict(output_id=output.output_id, checkpoint_id=output.checkpoint_id,
        output_index=output.output_index, state_id=output.state.result_id,
        mechanics_id=output.mechanics.result_id, receipt=output.descriptor())
