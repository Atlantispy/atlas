"""Synthetic evolving regional mechanics inputs and plans for history tests.
SPDX-License-Identifier: AGPL-3.0-only
"""
import numpy as np

from atlas_tectonics.mechanics.evolving_mechanics import (
    PreparedEvolvingRegionalMechanics, RegionalInputBlock,
    RegionalInputContext, RegionalMechanicalRequest,
)
from atlas_tectonics.regional.execution import RegionalMechanicsScales
from atlas_tectonics.regional.stokes import boundary_coordinates


SIDES = ('left', 'right', 'bottom', 'top')


def context(**changes):
    values = dict(nx=4, nz=4, width_m=1., height_m=1.,
                  frame_id='synthetic-x-right-z-up', vertical_datum='bottom-z-zero',
                  epoch_id='synthetic-epoch', time_s=0., origin_x_m=12., origin_z_m=-3.)
    values.update(changes)
    return RegionalInputContext(**values)


def pattern(top_traction=False):
    values = {side: {'u': 'velocity', 'w': 'velocity'} for side in SIDES}
    if top_traction:
        values['top'] = {'u': 'traction', 'w': 'traction'}
    return values


def block(c, kind, fields, *, source='synthetic-producer', state='state-0',
          sampling='exact analytic values on declared supports', effects=(), **kwargs):
    return RegionalInputBlock(c, kind, fields, source_id=source,
                              producer_state_id=state, sampling=sampling,
                              effect_ids=effects, **kwargs)


def material(c, eta=1., **kwargs):
    return block(c, 'material', {'centre': np.full((c.nz, c.nx), eta),
                                 'vertex': np.full((c.nz+1, c.nx+1), eta)}, **kwargs)


def force(c, gravity=0., *, effects=('body-gravity',), **kwargs):
    return block(c, 'body-force', {'u': np.zeros((c.nz, c.nx+1)),
                                   'w': np.full((c.nz+1, c.nx), -gravity)},
                 effects=effects, **kwargs)


def boundary(c, shear=1., *, types=None, top_normal=0., effects=('boundary-motion',),
             **kwargs):
    types = pattern() if types is None else types
    values = {}
    for side, parts in types.items():
        for component, mode in parts.items():
            _, z = boundary_coordinates(c.nx, c.nz, c.width_m, c.height_m,
                                        side, component)
            values[side+'_'+component] = (
                shear*z if component == 'u' and mode == 'velocity' else np.zeros(z.shape))
    values['top_w'] = top_normal
    return block(c, 'boundary', values, effects=effects, boundary_types=types, **kwargs)


def pressure(c, value=2., **kwargs):
    return block(c, 'surface-pressure', {'downward': value},
                 effects=('surface-pressure',), **kwargs)


def request(c=None, *, eta=1., shear=1., gravity=0., state='state-0',
            top_traction=False, surface=None):
    c = context() if c is None else c
    return RegionalMechanicalRequest(
        material(c, eta, state=state),
        (force(c, gravity, state=state, includes_total_gravity=True),),
        boundary(c, shear, types=pattern(top_traction), state=state),
        surface_pressure=surface)


def prepare(c=None, *, types=None, budget=None, reference=None, cancel=None):
    c = context() if c is None else c
    types = pattern() if types is None else types
    datum = None if types['top']['w'] == 'traction' else 0.
    return PreparedEvolvingRegionalMechanics(
        c, types, scales=RegionalMechanicsScales(1., 1.), viscosity_scale_pa_s=1.,
        physical_mean_pressure_pa=datum, reference_pressure=reference,
        budget=budget, cancel=cancel)
