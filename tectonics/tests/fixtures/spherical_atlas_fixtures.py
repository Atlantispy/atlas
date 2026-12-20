"""Shared whole-sphere octant test fixtures (W01 spherical atlas controls).
SPDX-License-Identifier: AGPL-3.0-only
"""
import itertools

from atlas_tectonics import SphericalChart, SphericalFrame, SphericalPatch

SPHERE = SphericalFrame(2., 'test-world')


def octants(*, sphere=SPHERE, all_one=False, seven_one=False, chart_shift=0.):
    vertices = {'px': (1., 0, 0), 'nx': (-1., 0, 0), 'py': (0, 1., 0), 'ny': (0, -1., 0), 'pz': (0, 0, 1.), 'nz': (0, 0, -1.)}
    patches = []
    for sx, sy, sz in itertools.product((-1, 1), repeat=3):
        ids = [('p' if sx > 0 else 'n')+'x', ('p' if sy > 0 else 'n')+'y', ('p' if sz > 0 else 'n')+'z']
        if sx*sy*sz < 0:
            ids[1], ids[2] = ids[2], ids[1]
        name = ''.join('p' if s > 0 else 'n' for s in (sx, sy, sz))
        plate = 'E' if sx > 0 else 'W'
        if all_one:
            plate = 'world'
        if seven_one:
            plate = 'small' if name == 'ppp' else 'large'
        chart = SphericalChart(sphere, (sx*(1+chart_shift), sy, sz))
        patches.append(SphericalPatch(name, plate, plate, tuple(ids), chart))
    return vertices, tuple(patches)
