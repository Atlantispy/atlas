"""Shared R4.4 convection relocation and adaptive-inner test fixtures.
SPDX-License-Identifier: AGPL-3.0-only
"""
from pathlib import Path
import shutil

import numpy as np

import atlas_tectonics as at
from tests.fixtures.stokes_fixtures import request

ROOT = Path(__file__).resolve().parents[2]


def clone_runtime(destination):
    tectonics = destination/'tectonics'
    tectonics.mkdir(parents=True)
    for folder in ('src', 'tools', 'cases'):
        shutil.copytree(ROOT/folder, tectonics/folder)
    shutil.copy2(ROOT/'pyproject.toml', tectonics)  # the package reads its version beside src
    shutil.copytree(ROOT.parent/'shared/src', destination/'shared/src')
    return tectonics


def solve(q, family='tosi-2', zero=False):
    n = q.box.nx
    # A non-gradient force, not a hydrostatic-only convergence test.
    fx = np.broadcast_to(np.cos(np.pi*(np.arange(n)+.5)/n)[:, None], (n, n-1)).copy()
    fz = np.broadcast_to(-np.cos(np.pi*(np.arange(n)+.5)/n)[None, :], (n-1, n)).copy()
    if zero:
        fx[:] = 0
        fz[:] = 0
    return q.solve_rheology(fx, fz, np.full((n, n), 1.6), at.reference_rheology(family), **request(q.box))


def arrays(result):
    return {k: result.array(k).copy() for k in result.array_names}
