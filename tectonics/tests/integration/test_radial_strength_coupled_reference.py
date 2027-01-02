"""Coupled shear, pressure, plastic history and power-law creep.
SPDX-License-Identifier: AGPL-3.0-only
"""
import gc
import math
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
from numpy.testing import assert_allclose
from scipy.optimize import brentq

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.regional.runtime_regional_source import physical_map, physical_source
from atlas_tectonics.integration.coupling import radial_strength as strength
from atlas_tectonics.materials.constitutive import BoussinesqMaterial, DiffusiveScales
from atlas_tectonics.regional.evolution3d import PreparedRegionalEvolution3D
from atlas_tectonics.regional.execution import RegionalMechanicsScales
from atlas_tectonics.regional.execution3d import SIDES
from tests.fixtures.regional_execution3d_fixtures import (
    _RegionalExecutionAssertions, pattern, prepare, quadrature, request, zeros,
)
from tests.regional.test_stokes3d_accuracy import _velocity_l2


def _reference(pressure, temperature, kappa):
    """Balance uniform shear against the stresses of two equal-volume layers."""
    rt = 8.31446261815324 * temperature
    diffusion = 0.25 / math.sqrt(2.0) * np.exp(-25.0 / rt)
    dislocation = 10.0 * np.exp(-(35.0 + 2.0 * pressure) / rt)
    weakened = np.clip(kappa / 0.6, 0.0, 1.0)
    cohesion = 0.5 * (1.0 - 0.5 * weakened)
    phi = 0.2 * (1.0 - 0.2 * weakened)
    sine = np.sin(phi)
    strength = (6.0 * (cohesion * np.cos(phi) + max(pressure, 0.0) * sine)
                / (math.sqrt(3.0) * (3.0 + sine)))

    def layer_stress(rate, linear, power, threshold):
        def residual(tau):
            creep = linear * tau + power * tau**3.5
            return creep + max(tau - threshold, 0.0) - rate

        # At the upper bound plastic flow alone supplies the rate (2 eta_p = 1).
        return brentq(residual, 0.0, threshold + rate, xtol=1e-15, rtol=1e-14)

    stresses = {}

    def balance(gamma):
        if gamma == 0.0:
            return -2.0
        stresses[gamma] = np.array([
            layer_stress(gamma / 2.0, linear, power, threshold)
            for linear, power, threshold in zip(diffusion, dislocation, strength, strict=True)
        ])
        return 2.0 * gamma + stresses[gamma].mean() - 2.0

    gamma = brentq(balance, 0.0, 1.0, xtol=1e-15, rtol=1e-14)
    tau = stresses[gamma]
    creep = diffusion * tau + dislocation * tau**3.5
    kappa_rate = 2.0 * np.maximum(tau - strength, 0.0)
    return gamma, 2.0 * tau * creep, tau * kappa_rate, kappa_rate


def _plan(budget):
    fixture = physical_source(budget)
    sphere, moving, footprint = fixture[:3]
    law = strength.CreepLaw((
        dict(a=.25, n=1., energy_j_mol=25., grain_exponent=.5),
        dict(a=10., n=3.5, energy_j_mol=35., volume_m3_mol=2.),
    ), 'parallel diffusion and dislocation')
    plastic = strength.RadialPlasticity3D(.5, .2, .5, 2., (0., .6), .5, .8, 'partial weakening')
    source = strength.radial_strength_source(moving, sphere, physical_map(fixture, budget),
        materials={'synthetic': plastic}, creep_laws={'test:constant-creep': law},
        provenance='two-layer shear', budget=budget)
    material = BoussinesqMaterial('synthetic', 'two-layer shear', 1.1, 1., .1, 0., 1., 0., 0.,
                                  temperature_range_k=(.5, 20.))
    # The xy stress jumps across z, leaving the interface traction continuous.
    faces = {'x': ('traction', 'velocity', 'velocity'), 'y': ('velocity',)*3, 'z': ('traction',)*3}
    return PreparedRegionalEvolution3D((2, 2, 2), fixture[4], material, None,
        DiffusiveScales('unit scales', 1., 1., 1., 1., 1., 1.), RegionalMechanicsScales(1., 1.),
        {s: faces[s[0]] for s in SIDES}, composition_values=(0., 0.), frame_id=footprint.region_id,
        vertical_datum='bottom-z-zero', include_viscous_heating=True, divergence_rtol=1e-10,
        max_velocity_correction_m_s=1e-8, max_relative_correction=1e-6, budget=budget,
        mechanics_method='direct', radial_constitutive=source, pressure_space='q1-p0')


class RadialStrengthReferenceTests(unittest.TestCase):
    def test_coupled_shear(self):
        budget = WorkBudget(1 << 30)
        with _plan(budget) as plan:
            self._exercise(plan, budget)
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)

    def _exercise(self, plan, budget):
        temperature = np.array([1.25, 4.])
        kappa = np.full(2, .3)
        fractions = np.zeros((2, *plan.cells))
        fractions[0, 0] = fractions[1, 1] = 1.
        state = plan.initial_state(np.broadcast_to(temperature, plan.cells), fractions, 0.,
                                   time_s=0., state_source='stratified shear')
        mode = np.zeros((125, 3))
        mode[:, 0] = np.indices((5, 5, 5))[1].ravel() / 4
        coupling = dict(boundary_modes_m=mode[None], external_generalized_force_j=[2.],
                        external_resistance_j_s=[[2.]], source='uniform shear',
                        pressure_reference_id='explicit-uniform-ambient-pressure-traction')

        def stage(start, pressure):
            traction = {s: 0. for s in SIDES}
            for axis in (0, 2):
                load = np.zeros((4, 9, 3))
                load[..., axis] = pressure
                traction[SIDES[2*axis]] = load
                traction[SIDES[2*axis+1]] = -load
            return plan.source_stage(start, .5, velocity_m_s=0., dynamic_traction_pa=traction,
                gravity_m_s2=(0., 0., 0.), additional_body_force_n_m3=0., driving_source='normal load',
                heat_source_w_m3=0., heat_source='no external heating', coupling=coupling)

        high = stage(state, 2.)
        high_rate, _, _ = self._compare(high.initial_mechanics, high.source_audit, mode, 2., temperature, kappa)
        # Same retained base operator, different traction key so refusal cannot hit the cache.
        before = budget.reserved_bytes
        with mock.patch.object(strength, 'MAX_ITERATIONS', 1):
            with self.assertRaisesRegex(strength.RadialStrengthRefused, 'did not converge'):
                stage(state, 1.)
        self.assertEqual(budget.reserved_bytes, before)
        low = stage(state, 1.)
        rate, heated, weakened = self._compare(low.initial_mechanics, low.source_audit, mode, 1., temperature, kappa)
        self.assertLess(high_rate, rate)
        self.assertTrue(.3 < weakened[0] < .6)
        self.assertEqual(weakened[1], .3)
        fields = {name: low.inventory.array(name) for name in low.inventory.array_names}
        endpoint = plan.endpoint_from_sources(low, fields, transport_id='identity-no-movement',
                                              heat_id='identity-no-conduction')
        carried = stage(endpoint, 1.)
        next_rate, _, _ = self._compare(carried.initial_mechanics, carried.source_audit, mode, 1., heated, weakened)
        self.assertGreater(next_rate, rate)

    def _compare(self, mechanics, audit, mode, pressure, temperature, kappa):
        gamma, creep, plastic, history_rate = _reference(pressure, temperature, kappa)
        power = creep + plastic
        # Empirical comparison margin, independent of the viscosity iteration stopping rule.
        tol = 1e-7
        assert_allclose(mechanics.array('generalized_rates_s_inv'), gamma, rtol=tol)
        assert_allclose(mechanics.array('generalized_regional_force_j'), power.mean()/gamma, rtol=tol)
        assert_allclose(mechanics.array('generalized_drag_force_j'), 2*gamma, rtol=tol)
        expected = gamma * mode
        self.assertLessEqual(np.max(abs(mechanics.array('velocity_m_s') - expected)), tol*np.max(abs(expected)))
        assert_allclose(audit.array('physical_mean_pressure_pa'), pressure, rtol=1e-10, atol=1e-10)
        self.assertLessEqual(np.max(abs(audit.array('numerical_volumetric_viscous_work_w_m3'))), 1e-20)
        assert_allclose(audit.array('strain_rate_ii_s_inv'), gamma/2, rtol=tol)
        for name, values in (('viscous_dissipation_w_m3', power), ('creep_dissipation_w_m3', creep),
                             ('plastic_dissipation_w_m3', plastic), ('plastic_kappa_rate_s_1', history_rate)):
            actual = audit.array(name).reshape(2, 2, 2, 27)
            assert_allclose(actual, np.broadcast_to(values[:, None], actual.shape), rtol=tol, atol=0.)
            if name.startswith('plastic'):
                self.assertTrue(np.all(actual[:, :, 0] > 0.))
                self.assertTrue(np.all(actual[:, :, 1] == 0.))
        heated = temperature + .5*power/1.1
        weakened = kappa + .5*history_rate
        mass = 1.1/8
        for name, values in (('plastic_history_before_kg', kappa - .3),
                             ('plastic_history_after_sources_kg', weakened - .3),
                             ('enthalpy_before_sources_j', temperature),
                             ('enthalpy_after_sources_j', heated)):
            assert_allclose(audit.array(name), np.broadcast_to(mass*values, (2, 2, 2)), rtol=tol, atol=0.)
        return gamma, heated, weakened


_BELT_CELLS = (2, 8, 2)
_BELT_LENGTHS = np.array([1e6, 1e5, 1e5])
_RADIUS, _SPEED, _SCALE = 6.371e6, 0.05 / 3.15576e7, 1e5
_ORIGIN = np.array([-5e5, -5e4, _RADIUS - 1e5])
_A, _ENERGY, _GAS = 6.51e-16, 530e3, 8.31446261815324
_EDGES = np.linspace(-5e4, 5e4, 9)
_WARM = 1.0 / (1.0 / 1400.0 - _GAS * math.log(100.0) / _ENERGY)
_LAYERS = np.where(abs(_EDGES[1:] + _EDGES[:-1]) / 2 < 12500., _WARM, 1400.)
_RATE = _A * np.exp(-_ENERGY / _GAS / _LAYERS)
_C0 = _SPEED / _RADIUS / np.sum(_RATE * 1e5 / 8)
_OMEGA = np.concatenate(([0.], np.cumsum(_C0 * _RATE * 1e5 / 8))) - _SPEED / _RADIUS / 2
# Integrals of the exact shear traction and its moment on each half of the belt.
_TORQUE, _FORCE, _POWER = 2.275851345913e23, 3.592950001881e16, 5.659816143537e7


def _mode(x):
    return np.stack((x[..., 2], np.zeros_like(x[..., 0]), -x[..., 0]), axis=-1)


def _velocity(x):
    return np.interp(x[..., 1], _EDGES, _OMEGA)[..., None] * _mode(x)


def _stress(radius):
    return (_C0 * radius / 2.) ** (1. / 3.5)


def _belt_source(temperature, exponent):
    """Prescribe the quadrature temperatures directly, without a moving volume map."""
    rock = strength.RadialPlasticity3D(0., 0., None, 1e-3, (0., 1.), 1., 1., 'creep only')
    law = strength.CreepLaw((dict(a=_A * 1e5**(3.5 - exponent), n=exponent,
                                 energy_j_mol=_ENERGY, volume_m3_mol=0.),), 'turning belt')
    zero = np.zeros_like(temperature)
    fields = dict(temperature_k=temperature, plastic_kappa=zero, pore_pressure_pa=zero)
    return SimpleNamespace(_materials=(rock,) * len(temperature), _creep=(law,) * len(temperature),
                           array=fields.__getitem__, source_id='belt', bind=lambda plan: None,
                           descriptor=lambda: dict(source='belt', volume_map_id='belt'))


def _solve_belt(*, exponent=3.5):
    sides, traction = pattern(), zeros()
    sides['z0'] = ('traction',) * 3
    with prepare(cells=_BELT_CELLS, lengths=_BELT_LENGTHS, eta=1e21, boundary=sides,
                 pressure_space='q1-p0', scales=RegionalMechanicsScales(_SCALE, _SPEED),
                 reference_viscosity_pa_s=1e21, physical_mean_pressure_pa=None,
                 method='direct', budget=WorkBudget(1 << 30)) as plan:
        x = plan.coordinates('velocity') + _ORIGIN
        mode = _velocity(x)
        coupling = dict(boundary_modes_m=mode[None], external_generalized_force_j=np.array([_POWER]),
                        external_resistance_j_s=np.array([[0.]]), source='torque',
                        pressure_reference_id='zero-pressure-reference')
        if exponent == 3.5:
            points = quadrature(_BELT_CELLS, _BELT_LENGTHS) + _ORIGIN
            layer = np.searchsorted(_EDGES, points[..., 1]) - 1
            temperature = _LAYERS[layer]
            base = plan.coordinates('z0') + _ORIGIN
            radius = np.hypot(base[..., 0], base[..., 2])
            traction['z0'] = np.zeros_like(base)
            traction['z0'][..., 1] = _stress(radius) / radius * base[..., 0]
        else:
            cells = np.random.default_rng(2).uniform(1380., 1580., (math.prod(_BELT_CELLS), 1))
            temperature = np.repeat(cells, 27, axis=1)
        result = strength.solve_radial_strength(plan, _belt_source(temperature, exponent), 0.,
                                                np.zeros_like(mode), traction, coupling=coupling, **request())
        if exponent == 3.5:
            radius = np.hypot(points[..., 0], points[..., 2])
            eta = _stress(radius) / radius / (_C0 * _RATE[layer])
            return result, x, points, eta, plan._mesh.quadrature_weights
        return result


class PowerLawBeltTests(_RegionalExecutionAssertions, unittest.TestCase):
    def test_solved_turning_belt(self):
        result, x, points, eta, weights = _solve_belt()
        flow = result.mechanics
        self.assert_gates(flow)
        tol = 1e-6
        assert_allclose(flow.array('generalized_rates_s_inv'), 1., rtol=tol)
        reaction = flow.array('velocity_constraint_reaction_n')
        torque = np.sum(_mode(x) * reaction, axis=1)
        for sign in (-1, 1):
            half = sign * x[:, 1] >= 1e-6 * _BELT_LENGTHS[1]
            assert_allclose(torque[half].sum(), sign * _TORQUE, rtol=tol)
            assert_allclose(reaction[half, 0].sum(), sign * _FORCE, rtol=tol)
        power = flow.descriptor()['power_w']
        heat = _SCALE**3 * np.sum(weights * result.constitutive.array('dissipation_w_m3'))
        assert_allclose([power['velocity_constraint_work'], power['viscous_dissipation'], heat], _POWER, rtol=tol)
        exact = _velocity(points)
        error = _velocity_l2(flow.array('velocity_q_m_s') - exact, weights)
        self.assertLessEqual(error, tol * _velocity_l2(exact, weights))
        self.assertLessEqual(np.max(abs(flow.array('velocity_m_s') - _velocity(x))), tol * _SPEED)
        assert_allclose(result.constitutive.array('viscosity_pa_s'), eta, rtol=tol)

    def test_scattered_strength_solved_speeds(self):
        # With the tighter mixing limit this seed fails to converge with solved plate speeds.
        self.assert_gates(_solve_belt(exponent=8.).mechanics)
