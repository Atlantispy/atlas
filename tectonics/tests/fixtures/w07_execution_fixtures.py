"""Steady 2D regional Stokes plans and sampled W07 reference inputs.
SPDX-License-Identifier: AGPL-3.0-only
"""
import numpy as np

from atlas_tectonics.regional import stokes as regional_stokes
from atlas_tectonics.regional.execution import PreparedRegionalStokes2D, RegionalMechanicsScales
from tests.fixtures.w07_reference_fields import boundaries, dimensions, fields


def pattern(case):
    return {side: {c: kind for c, (kind, _) in parts.items()}
            for side, parts in boundaries(case).items()}


def prepare(case='couette', n=4, **kwargs):
    width, height = dimensions(case)
    defaults = dict(scales=RegionalMechanicsScales(1., 1.), frame_id='synthetic-x-right-z-up',
                    vertical_datum='bottom-z-zero', material_source='synthetic-constant-Newtonian')
    defaults.update(kwargs)
    return PreparedRegionalStokes2D(n, n, width, height, 1., pattern(case), **defaults)


def inputs(case, plan):
    d = plan.descriptor()
    xu, zu = np.meshgrid(np.arange(d['nx']+1)*d['width_m']/d['nx'],
                         (np.arange(d['nz'])+.5)*d['height_m']/d['nz'])
    xw, zw = np.meshgrid((np.arange(d['nx'])+.5)*d['width_m']/d['nx'],
                         np.arange(d['nz']+1)*d['height_m']/d['nz'])
    values = {}
    for side, components in boundaries(case).items():
        values[side] = {}
        for c, (_, value) in components.items():
            x, z = regional_stokes.boundary_coordinates(d['nx'], d['nz'], d['width_m'], d['height_m'], side, c)
            values[side][c] = value(x, z) if callable(value) else value
    return fields(case, xu, zu)[3], fields(case, xw, zw)[4], values


def solve(case, plan, **kwargs):
    request = dict(frame_id='synthetic-x-right-z-up', epoch_id='steady-reference', time_s=0.,
                   force_source='independent continuous derivative', boundary_source='exact analytic trace')
    request.update(kwargs)
    return plan.solve(*inputs(case, plan), **request)
