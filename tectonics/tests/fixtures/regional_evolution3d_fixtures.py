"""Shared synthetic Boussinesq 3D regional evolution fixtures.
SPDX-License-Identifier: AGPL-3.0-only
"""
from types import SimpleNamespace

import numpy as np

from atlas_tectonics.materials.constitutive import BoussinesqMaterial, DiffusiveScales, RheologyProfile
from atlas_tectonics.regional.evolution3d import PreparedRegionalEvolution3D
from atlas_tectonics.regional.execution import RegionalMechanicsScales
from atlas_tectonics.regional.execution3d import SIDES


PLASTIC = RheologyProfile('plastic-control', 'tosi-plastic', 'synthetic-Tosi-law',
    (('contrast_T', 1.), ('contrast_z', 1.), ('eta_star', 1.), ('sigma_y', .2)))


def prepare(profile=None, cells=(2, 2, 2), heating=False, **kwargs):
    material = BoussinesqMaterial('synthetic-control', 'analytical-test-only',
        1., 1., .1, 0., 1.5, .02, 0., (1., 2.))
    if profile is None:
        profile = RheologyProfile('constant-control', 'constant', 'analytic', (('eta', 1.),))
    return PreparedRegionalEvolution3D(cells, (1., 1., 1.), material, profile,
        DiffusiveScales('synthetic-SI-scales', 1., 1., 1., 1., 1., 1.),
        RegionalMechanicsScales(1., 1.), {s: ('velocity',)*3 for s in SIDES},
        composition_values=(0., 1.), frame_id='synthetic-Cartesian',
        vertical_datum='bottom-z-zero', include_viscous_heating=heating,
        divergence_rtol=1e-10, max_velocity_correction_m_s=1e-8,
        max_relative_correction=1e-6, **kwargs)


def initial(plan, T=1.5, C=None, damage=0., histories=None):
    C = np.full(plan.cells, .25) if C is None else C
    return plan.initial_state(T, np.stack((1-C, C)), damage,
        time_s=0., state_source='synthetic-initial', scalar_histories=histories)


def interval(plan, state, dt=.1, **kwargs):
    """Carried end state and its next-start solve, with nothing moved or conducted between them."""
    values = dict(velocity_m_s=0., dynamic_traction_pa={s: 0. for s in SIDES},
        gravity_m_s2=(0., 0., 0.), additional_body_force_n_m3=0.,
        driving_source='frozen-synthetic-driving', heat_source_w_m3=0.,
        heat_source='explicit-no-external-heating')
    values.update(kwargs)
    stage = plan.source_stage(state, dt, **values)
    fields = {name: stage.inventory.array(name) for name in stage.inventory.array_names}
    state = plan.endpoint_from_sources(stage, fields, transport_id='nothing-moved', heat_id='no-conduction')
    after = plan.source_stage(state, dt, **values)
    info = after.inventory.descriptor()['initial_constitutive']
    return stage, SimpleNamespace(state=state, mechanics=after.initial_mechanics,
        descriptor=lambda info=info: info)
