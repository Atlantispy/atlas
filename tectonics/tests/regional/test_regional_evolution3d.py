"""Focused 3D evolution controls; synthetic SI coefficients, not Earth fits.

SPDX-License-Identifier: AGPL-3.0-only
"""
from concurrent.futures import CancelledError
import threading
import unittest
import numpy as np
from numpy.testing import assert_allclose, assert_array_equal
from atlas_tectonics.materials.constitutive import RheologyProfile
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
from atlas_shared.execution.budgets import WorkBudget, MemoryLimitError
from tests.fixtures.regional_evolution3d_fixtures import PLASTIC, initial, interval, prepare


class RegionalEvolution3DTests(unittest.TestCase):
    def test_quiescent_connection_and_repeated_operator_reuse(self):
        with prepare() as plan:
            state = initial(plan)
            _, first = interval(plan, state)
            stage, second = interval(plan, first.state)
            for name in state.array_names:
                assert_allclose(second.state.array(name), state.array(name), rtol=5e-14, atol=1e-15)
            self.assertEqual(second.state.descriptor()['time_s'], .2)
            self.assertEqual(second.state.descriptor()['parent_state_id'], first.state.result_id)
            self.assertEqual(stage.initial_mechanics.result_id, first.mechanics.result_id)
            self.assertEqual(plan.statistics()['mechanical_preparations'], 1)
            self.assertEqual(plan.statistics()['endpoint_cache_hits'], 1)
            self.assertLess(first.mechanics.descriptor()['linear_relative_residual'], 2e-9)
            with self.assertRaises(ValueError):
                first.state.array('enthalpy_j').setflags(write=True)

    def test_solved_translation_matches_the_driving_on_every_axis(self):
        for axis in range(3):
            with self.subTest(axis=axis), prepare() as plan:
                state = initial(plan, C=np.indices(plan.cells)[axis]*.4+.1)
                nv = int(np.prod(2*np.array(plan.cells)+1))
                velocity = np.zeros((nv, 3)); velocity[:, axis] = .2
                _, end = interval(plan, state, velocity_m_s=velocity)
                assert_allclose(end.mechanics.array('velocity_m_s'), velocity, atol=2e-10)

    def test_more_than_24_cells_choose_gmres_solve_the_flow_and_book_the_heat(self):
        cells = (2, 25, 2)
        with prepare(cells=cells) as plan:
            nodes = np.indices(tuple(2*n+1 for n in cells)).reshape(3, -1).T
            velocity = np.zeros((len(nodes), 3)); velocity[:, 1] = .2*nodes[:, 2]/4     # u_y = 0.2 z
            stage, end = interval(plan, initial(plan, C=.1+.4*np.indices(cells)[1]/24),
                                  velocity_m_s=velocity, heat_source_w_m3=2.)
        self.assertEqual(end.mechanics.descriptor()['plan']['method'], 'gmres')
        assert_allclose(end.mechanics.array('velocity_m_s'), velocity, atol=1e-8)
        self.assertAlmostEqual(stage.source_audit.array('requested_source_energy_j').sum(), .2)
        self.assertAlmostEqual(end.state.array('enthalpy_j').sum(), 1.5+.2)

    def test_thermal_change_alters_viscosity_and_force_driven_motion(self):
        profile = RheologyProfile('thermal-control', 'tosi-linear', 'declared-analytic',
            (('contrast_T', 10.), ('contrast_z', 1.)))
        with prepare(profile) as plan:
            state = initial(plan, histories={'formation': 0.})
            xyz = np.indices((5, 5, 5)).reshape(3, -1).T/4
            mode = np.stack((xyz[:, 0], -xyz[:, 1], np.zeros(len(xyz))), axis=-1)[None]
            coupling = dict(boundary_modes_m=mode, external_generalized_force_j=np.array([1.]),
                external_resistance_j_s=np.array([[1.]]), source='synthetic-exterior-only')
            stage, end = interval(plan, state, .02, heat_source_w_m3=2., coupling=coupling)
            before = stage.initial_mechanics.array('velocity_m_s')
            after = end.mechanics.array('velocity_m_s')
            self.assertGreater(np.max(after[:, 0]), np.max(before[:, 0])*1.01)
            self.assertGreater(plan.statistics()['mechanical_preparations'], 1)
            self.assertLess(end.descriptor()['constitutive_log_residual'], 1e-8)
            self.assertAlmostEqual(stage.source_audit.array('requested_source_energy_j').sum(), .04)

    def test_carried_memory_heals_without_resetting_passive_history(self):
        profile = RheologyProfile('memory-control', 'bf23-memory', 'declared-BF-local-law',
            (('E', 0.), ('eta0', 1.), ('a', 10.), ('b', 0.), ('dcrit', 10.),
             ('weakening', .5), ('B', .1), ('Ed', 0.)))
        with prepare(profile) as plan:
            state = initial(plan, damage=2., histories={'formation': 42.})
            _, end = interval(plan, state, .2)
            assert_allclose(end.state.array('tracer:damage')/.125, 2*np.exp(-.02), rtol=2e-13)
            assert_array_equal(end.state.array('tracer:formation'), state.array('tracer:formation'))

    def test_yielding_rheology_uses_solved_three_dimensional_invariant(self):
        profile = RheologyProfile('plastic-control', 'tosi-plastic', 'synthetic-Tosi-law',
            (('contrast_T', 1.), ('contrast_z', 1.), ('eta_star', 1.), ('sigma_y', .2)))
        with prepare(profile) as plan:
            state = initial(plan, histories={'formation': 0.})
            xyz = np.indices((5, 5, 5)).reshape(3, -1).T/4
            velocity = np.zeros((125, 3)); velocity[:, 0] = .2*xyz[:, 2]
            _, end = interval(plan, state, .01, velocity_m_s=velocity)
            q = np.sqrt(2)*.1
            eta = 2/(1+q/(q+.2))
            assert_allclose(end.mechanics.array('extra_plus_viscous_stress_pa')[..., 0, 2], .2*eta, atol=2e-9)
            self.assertLess(end.descriptor()['constitutive_log_residual'], 1e-8)

    def test_viscous_heat_uses_actual_three_dimensional_strain_once(self):
        with prepare(heating=True) as plan:
            state = initial(plan, histories={'formation': 0.})
            xyz = np.indices((5, 5, 5)).reshape(3, -1).T/4
            velocity = np.stack((.1*xyz[:, 2], .2*xyz[:, 0], .3*xyz[:, 1]), axis=-1)
            stage, end = interval(plan, state, .1, velocity_m_s=velocity)
            self.assertAlmostEqual(stage.source_audit.array('requested_source_energy_j').sum(), .014, delta=3e-11)
            expected_rate = np.sqrt(.01+.04+.09)/2
            self.assertGreater(np.max(end.state.array('tracer:accumulated_strain_ii')), .002)
            self.assertLessEqual(np.max(end.state.array('tracer:accumulated_strain_ii'))/.125,
                                 expected_rate*.1+1e-10)

    def test_cancelled_interval_changes_nothing_and_can_be_retried(self):
        with prepare() as plan:
            state = initial(plan)
            originals = {k: state.array(k).copy() for k in state.array_names}
            event = threading.Event(); event.set()
            with self.assertRaises(CancelledError):
                interval(plan, state, cancel=event)
            self.assertEqual(plan.statistics()['mechanical_preparations'], 0)
            for name in originals:
                assert_array_equal(state.array(name), originals[name])
            interval(plan, state)

    def test_no_implicit_memory_or_temperature_extrapolation(self):
        with self.assertRaises(MemoryLimitError):
            prepare(budget=WorkBudget(1024))


METHODS = ('auto', 'multigrid', 'gmres', 'direct')


def shear(rate):
    xyz = np.indices((5, 5, 5)).reshape(3, -1).T/4
    velocity = np.zeros((125, 3)); velocity[:, 0] = rate*xyz[:, 2]
    return velocity


def yielding(plan, state):
    return interval(plan, state, .01, velocity_m_s=shear(.2))


def force_driven(plan, state):
    xyz = np.indices((5, 5, 5)).reshape(3, -1).T/4
    mode = np.stack((xyz[:, 0], -xyz[:, 1], np.zeros(len(xyz))), axis=-1)[None]
    coupling = dict(boundary_modes_m=mode, external_generalized_force_j=np.array([1.]),
        external_resistance_j_s=np.array([[10.]]), source='synthetic-exterior-only')
    return interval(plan, state, .02, coupling=coupling)


def published(result):
    """The interval's start solve, the carried state, the solve of that state and both constitutive records."""
    stage, end = result
    return (stage.result_id, end.state.result_id, end.mechanics.result_id,
            stage.inventory.descriptor()['initial_constitutive'], end.descriptor())


def saved(result):
    """What survives a restart: the state rebuilt from its descriptor and arrays."""
    state = result[1].state
    return RegionalMechanicalSnapshot(state.descriptor(),
        {name: state.array(name).copy() for name in state.array_names})


class DeclaredStartTests(unittest.TestCase):
    """Every mechanical solve starts from zero strain rate, so plan history is not an input."""
    _runs = {}

    @classmethod
    def runs(cls, method):
        """Two yielding intervals on one plan; then, on a new plan, the second and the first again.

        Computed once for each method and shared by the tests below.
        """
        if method not in cls._runs:
            with prepare(PLASTIC, mechanics_method=method) as plan:
                state = initial(plan, histories={'formation': 0.})
                first = yielding(plan, state)
                second = yielding(plan, first[1].state)
                hits = plan.statistics()['endpoint_cache_hits']
            with prepare(PLASTIC, mechanics_method=method) as plan:        # as after a process restart
                rebuilt = saved(first)
                restarted = yielding(plan, rebuilt)
                restart_hits = plan.statistics()['endpoint_cache_hits']
                after = yielding(plan, state)
            cls._runs[method] = dict(state=state, first=first, second=second, hits=hits,
                rebuilt=rebuilt, restarted=restarted, restart_hits=restart_hits, after=after)
        return cls._runs[method]

    def test_plan_definition_records_the_zero_start(self):
        with prepare() as plan:
            self.assertEqual(plan.descriptor()['constitutive_start'],
                             'zero strain rate at every mechanical solve')
            self.assertEqual(plan.descriptor()['constitutive_max_iterations'], 32)

    def test_restarted_interval_on_a_new_plan_reproduces_the_continuous_run(self):
        for method in METHODS:
            with self.subTest(method=method):
                run = self.runs(method)
                first, continuous, restarted = run['first'], run['second'], run['restarted']
                self.assertEqual(run['rebuilt'].result_id, first[1].state.result_id)
                # The continuous plan reused the solve of that state as the next synthetic start; the new plan solved it.
                self.assertEqual((run['hits'], run['restart_hits']), (1, 0))
                self.assertEqual(published(restarted), published(continuous))
                for name in continuous[1].state.array_names:
                    assert_array_equal(restarted[1].state.array(name), continuous[1].state.array(name))
                for name in continuous[1].mechanics.array_names:
                    assert_array_equal(restarted[1].mechanics.array(name), continuous[1].mechanics.array(name))

    def test_result_is_independent_of_earlier_solves_on_the_plan(self):
        for method in METHODS:
            with self.subTest(method=method):
                run = self.runs(method)
                # The first interval again, on a plan that had just solved the second one.
                self.assertEqual(published(run['after']), published(run['first']))
                for name in run['first'][1].state.array_names:
                    assert_array_equal(run['after'][1].state.array(name), run['first'][1].state.array(name))

    def test_first_interval_repeats_on_a_new_plan(self):
        run = self.runs('auto')
        with prepare(PLASTIC) as plan:
            after = yielding(plan, run['state'])
        self.assertEqual(published(after), published(run['first']))

    def test_force_driven_result_is_independent_of_earlier_solves(self):
        with prepare(PLASTIC) as plan:
            state = initial(plan, histories={'formation': 0.})
            fresh = force_driven(plan, state)
            yielding(plan, state)                  # replaces the operator and its mode response
            again = force_driven(plan, state)
        self.assertEqual(published(again), published(fresh))
        self.assertGreater(fresh[0].inventory.descriptor()['initial_constitutive']['iterations'], 2)
        self.assertGreater(float(fresh[1].mechanics.array('generalized_rates_s_inv')[0]), 0.)


class ConstitutiveDepthTests(unittest.TestCase):
    def test_depth_is_measured_down_from_the_box_top_whatever_the_datum(self):
        profile = RheologyProfile('depth-control', 'tosi-linear', 'declared-analytic',
            (('contrast_T', 1.), ('contrast_z', 8.)))
        with prepare(profile) as plan:
            definition = plan.descriptor()
            self.assertIn('depth', definition)
            self.assertEqual(definition['vertical_datum'], 'bottom-z-zero')
            state = initial(plan, histories={'formation': 0.})
            xyz = np.indices((5, 5, 5)).reshape(3, -1).T/4
            velocity = np.zeros((125, 3)); velocity[:, 0] = .2*xyz[:, 1]
            stage, _ = interval(plan, state, .01, velocity_m_s=velocity)
        # Horizontal shear is an exact solution for any viscosity layered in z,
        # so the published shear stress is 2*eta*D_xy = .2*eta at every Gauss point.
        points = np.polynomial.legendre.leggauss(3)[0]
        layer = np.indices((2, 2, 2)).reshape(3, -1).T[:, 2]
        point = np.indices((3, 3, 3)).reshape(3, -1).T[:, 2]
        height = (layer[:, None]+(points[point][None, :]+1)/2)/2
        stress = stage.initial_mechanics.array('extra_plus_viscous_stress_pa')[..., 0, 1]
        assert_allclose(stress, .2*8.**(1.-height), rtol=1e-8)
        self.assertLess(stress[height > .9].max(), stress[height < .1].min())


if __name__ == '__main__':
    unittest.main()
