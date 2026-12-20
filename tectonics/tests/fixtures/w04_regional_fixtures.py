"""Shared W04 finite-region flexure policy, exterior-load, variable-rigidity, and evolving-support fixtures.
SPDX-License-Identifier: AGPL-3.0-only
"""
from dataclasses import replace

import numpy as np

from atlas_tectonics import (FlexureBoundary1D, FlexureParameters, RegionalGrid1D,
    RigidityProfile1D, VariableFlexureAccuracy, W04ExteriorLoads, W04SupportPolicy,
    W04SurfaceInputs)
from atlas_tectonics.mechanics.evolving_flexure import W04AbsoluteReferenceLoad, W04RigidityState

SOURCE = 'synthetic finite-region integration control'
VARIABLE_SOURCE = 'synthetic variable-support integration, not geological calibration'
EVOLVING_SOURCE = 'explicit synthetic absolute support datum and supplied property history'
WORKFLOW_SOURCE = 'authored synthetic W04 coupling control, not a physical calibration'
WORKFLOW_ELASTIC = FlexureParameters('w04-analytic', WORKFLOW_SOURCE, 12., 1., 0., 3300., 10.)
WORKFLOW_POLICY = W04SupportPolicy(WORKFLOW_SOURCE, 'periodic-repetition', 'flexure', 0.,
    100., .1, .01, WORKFLOW_ELASTIC)
ELASTIC = FlexureParameters('regional-control', SOURCE, 1584000., 1., 0., 3300., 10.)  # alpha=2m
CONTINUOUS = W04SupportPolicy(SOURCE, 'continuous-plate', 'flexure', 0., 100., .1, .01,
    ELASTIC, FlexureBoundary1D('continuous', 'continuous', SOURCE), 0.)
PERIODIC = replace(CONTINUOUS, boundary='periodic-repetition', region_boundary=None)
ACCURACY = VariableFlexureAccuracy(VARIABLE_SOURCE, 1e-3, 1e-10, 1e-10, 1e-10)


def exterior(state, left=(), right=(), far=(0.,0.), bounds=(0.,0.), source=SOURCE):
    return W04ExteriorLoads(state,left,right,far_left_pa=far[0],far_right_pa=far[1],
        omitted_left_bound_pa=bounds[0],omitted_right_bound_pa=bounds[1],source_id=source)


def profile(state,*,halo=0,frame=None,te=None,far=True,source=VARIABLE_SOURCE):
    grid=state.material.grid;n=grid.cells+2*halo
    full=RegionalGrid1D(n,n*grid.spacing_m,grid.origin_m-halo*grid.spacing_m)
    ids=state.source_workflow.initial_samples.descriptor()
    material=(ELASTIC.young_modulus_pa,1.,ELASTIC.poisson_ratio)
    return RigidityProfile1D(full,np.full(n,ELASTIC.young_modulus_pa),
        np.linspace(1.,1.5,n) if te is None else te,np.full(n,ELASTIC.poisson_ratio),
        source_id=source,frame_id=ids['frame_id'] if frame is None else frame,
        datum_id=state.binding.depth_reference_id,epoch_id=state.binding.epoch_id,
        far_left=material if far else None,far_right=material if far else None)


def supplied(state, p):
    return W04RigidityState(state, p, source_id=EVOLVING_SOURCE)


def datum(state, surface_input, pressure, policy=PERIODIC, **kwargs):
    return W04AbsoluteReferenceLoad(state, surface_input, policy, pressure, source_id=EVOLVING_SOURCE, **kwargs)


def cell_ids(state):
    return tuple(cell['cell_id'] for cell in
        state.source_workflow.initial_samples.descriptor()['cells'])


def surface(state, volumes=None, pressure=None, *, source=WORKFLOW_SOURCE):
    n = state.material.grid.cells
    if volumes is None:
        volumes = np.full(n, state.reservoir_fluid_m3/n)
    if pressure is None:
        pressure = np.zeros(n)
    return W04SurfaceInputs(state, cell_ids(state), volumes, pressure, source_id=source)
