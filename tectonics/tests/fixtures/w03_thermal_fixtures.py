"""Shared W03 Boussinesq material and local-compensation support test fixtures.
SPDX-License-Identifier: AGPL-3.0-only
"""
from atlas_tectonics import BoussinesqMaterial, ThermalSupportParameters

MAT = BoussinesqMaterial('thermal-support-test', 'Authored analytic fixture, not Earth fit',
    3300., 1000., 3.3, 3e-5, 1300., 0., 0., (300., 1300.), .05)
SUPPORT = ThermalSupportParameters('ridge-reference', 'synthetic uniform local compensation',
    'local-surface', 'column-isostasy', 3300., 1000., 10., .1)
