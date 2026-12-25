"""I05.3 the reference-mass guard and the lateral-heat rule (tectonics/docs/I05_MOVING_STATE.md).

Lateral-heat admission parity: the package reproduction of the MC-06 omission bound equals
tools/check/check_i01_lateral_heat.py (R-5, no tool moved). The tool is imported here only.
SPDX-License-Identifier: AGPL-3.0-only
"""
from fractions import Fraction as Q
import importlib.util
from pathlib import Path
import sys
import unittest
import unittest.mock

PATH = Path(__file__).resolve().parents[2]/'tools'/'check/check_i01_lateral_heat.py'
SPEC = importlib.util.spec_from_file_location('i05_lateral_heat_parity', PATH)
tool = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = tool
SPEC.loader.exec_module(tool)

from atlas_tectonics.integration.heat import thermal as H        # noqa: E402

from dataclasses import replace                             # noqa: E402

import tests.fixtures.i03_fixtures as F                                    # noqa: E402
import tests.fixtures.i05_fixtures as X                                    # noqa: E402
from atlas_tectonics.integration import material as M      # noqa: E402


def contact(i=0, j=1, **changes):
    out = dict(left=i, right=j, conductivity_w_m_k=3, area_m2=1, distance_m=1000)
    out.update(changes)
    return out


def window(duration=1000000, bounds=None, kind='declared_whole_window'):
    return dict(duration_s=duration, envelope=dict(kind=kind, difference_bounds_k=[100] if bounds is None else bounds,
                                                   basis='authored whole-window analytical bound'))


def outcome(function, *args, **kwargs):
    try:
        return 'ok', function(*args, **kwargs)
    except ValueError as exc:                      # the tool raises ValueError; LateralRefused is a ValueError
        return 'refused', str(exc)


class LateralAdmissionParity(unittest.TestCase):
    def pair(self, capacities, contacts):
        return (H.LateralNetwork(capacities, contacts, assumptions=dict(H.LATERAL_ASSUMPTIONS)),
                tool.Network(capacities, contacts, assumptions=dict(tool.ASSUMPTIONS)))

    def test_assumptions_and_policy_are_the_tools(self):
        self.assertEqual(H.LATERAL_ASSUMPTIONS, tool.ASSUMPTIONS)
        self.assertEqual(H.LATERAL_POLICY['input_bits'], tool.POLICY['input_bits'])

    def test_admission_matches_including_restart_carry_and_uncertified_envelopes(self):
        ours, theirs = self.pair([2000000, 5000000], [contact()])
        runs = [([window()], dict(temperature_allowance_k=Q(3, 20))),
                ([window()], dict(temperature_allowance_k=Q(3, 20)-Q(1, 10**20))),
                ([window(), window()], dict(temperature_allowance_k=Q(1, 5))),
                ([window()], dict(temperature_allowance_k=Q(1, 5), initial_error_bound_k=Q(3, 20))),
                ([window(duration=2000000)], dict(temperature_allowance_k=1)),
                ([window(bounds=[0], kind='samples_only')], dict(temperature_allowance_k=1000)),
                ([window(), window(kind='unknown')], dict(temperature_allowance_k=1000))]
        statuses = []
        for windows, kwargs in runs:
            got, expected = H.lateral_admission(ours, windows, **kwargs), tool.admission(theirs, windows, **kwargs)
            self.assertEqual(got, expected)
            statuses.append(got['status'])
        self.assertEqual(set(statuses), {'PASS_CONDITIONAL_THERMAL_BOUND', 'REFUSED_TEMPERATURE_BUDGET',
                                         'REFUSED_UNCERTIFIED_ENVELOPE'})
        # The bound is a maximum over cells: each contact heats both of its ends, so the smaller-capacity cell may
        # be either endpoint; three cells put it on the right of one contact and the left of the other.
        three, three_tool = self.pair([5000000, 2000000, 7000000], [contact(), contact(1, 2, area_m2=3)])
        windows = [window(bounds=[100, 40])]
        self.assertEqual(H.lateral_admission(three, windows, temperature_allowance_k=1),
                         tool.admission(three_tool, windows, temperature_allowance_k=1))
        self.assertEqual(three.residual_bound([100, 40]), Q(3*100+9*40, 1000)/2000000)
        whole = H.lateral_admission(ours, [window(), window()], temperature_allowance_k=Q(1, 5))
        first = H.lateral_admission(ours, [window()], temperature_allowance_k=Q(1, 5))
        carried = H.lateral_admission(ours, [window()], temperature_allowance_k=Q(1, 5),
                                      initial_error_bound_k=Q(first['error_bound_exact_k']))
        self.assertEqual(carried['error_bound_exact_k'], whole['error_bound_exact_k'])

    def test_refusals_match(self):
        for capacities, contacts in (([1, 2], [contact(area_m2=0)]), ([], []), ([1, -2], [])):
            self.assertEqual(outcome(H.LateralNetwork, capacities, contacts, assumptions=dict(H.LATERAL_ASSUMPTIONS)),
                             outcome(tool.Network, capacities, contacts, assumptions=dict(tool.ASSUMPTIONS)))
            self.assertEqual(outcome(H.LateralNetwork, capacities, contacts,
                                     assumptions=dict(H.LATERAL_ASSUMPTIONS))[0], 'refused')
        ours, theirs = self.pair([2000000, 5000000], [contact()])
        for windows, kwargs in (([window()], dict(temperature_allowance_k=-1)),):
            self.assertEqual(outcome(H.lateral_admission, ours, windows, **kwargs),
                             outcome(tool.admission, theirs, windows, **kwargs))


def dense(cohort, units, **kwargs):
    """X.record(cohort) with its reference density raised by ``units`` eps relative."""
    sublayers = tuple(replace(s, reference_density_kg_m3=2900.*(1+units*2.**-52)) for s in X.sublayers())
    return replace(X.record(cohort, **kwargs), sublayers=sublayers)


class ReferenceMassGuard(unittest.TestCase):
    def setUp(self):
        self.state = X.crust(F.three_plates())

    def test_declaration_refuses_records_that_contradict_the_i03_mass(self):
        """basal-02: at declaration, sum(rho_ref t) A per phase must equal each piece's I03 mass within
        inventory_bound(0), as a birth column's must (RB-2); a contradicting density refuses there, not intervals
        later."""
        for density in (3000., 2900.*(1+1e-6), 1000.):
            records = tuple(replace(X.record(c.cohort_id), sublayers=tuple(replace(s, reference_density_kg_m3=density)
                                                                           for s in X.sublayers()))
                            for c in self.state.material.cohorts)
            with self.assertRaises(M.TransportRefused) as caught:
                M.declare_moving(self.state, records, enthalpy_reference_k=X.T_REF)
            self.assertEqual((caught.exception.code, caught.exception.detail), (M.INCOMPATIBLE, 'reference mass'))

    def test_the_inventory_bound_is_re_derived_per_step_since_declaration(self):
        """basal-05 (ruling (B)): the guard bound is (3.5 + (k + 1)) eps, k the steps since the moving state's
        declaration; it equals its formula at k = 0, and a density perturbation just beyond the step-k bound refuses
        while one within it passes."""
        eps = 2.**-52
        self.assertEqual(M.inventory_bound(0), 4.5*eps)
        self.assertEqual(M.inventory_bound(10), 14.5*eps)
        piece = self.state.material.pieces()[0]
        phases = self.state.material.phases

        def guarded(units, intervals):
            sublayers = tuple(replace(s, reference_density_kg_m3=2900.*(1+units*eps)) for s in X.sublayers())
            record = replace(X.record(piece.cohort_id), sublayers=sublayers)
            M._check_reference_mass(record, piece, M._thickness_ratios(record, piece, phases), phases, intervals)
        guarded(9, 10)                                   # within (3.5 + 11) eps whatever the roundings (<= 5 eps)
        for units, intervals in ((20, 10), (12, 0)):     # beyond the step-k bound by more than the roundings
            with self.assertRaises(M.TransportRefused) as caught:
                guarded(units, intervals)
            self.assertEqual((caught.exception.code, caught.exception.detail),
                             (M.INCOMPATIBLE, 'reference mass'))

    def test_declaration_and_birth_admit_only_records_within_the_bound(self):
        """RB-2 / P1-SHOULD-2: declaration and birth use one guard, at inventory_bound(0) and at the birth step."""
        admitted = 0
        for units in (0, 2, 4, 6, 9, 20, -6):
            records = tuple(dense(c.cohort_id, units) for c in self.state.material.cohorts)
            try:
                M.declare_moving(self.state, records, enthalpy_reference_k=X.T_REF)
            except M.TransportRefused as exc:
                self.assertEqual((exc.code, exc.detail), (M.INCOMPATIBLE, 'reference mass'))
                continue
            admitted += 1
        self.assertTrue(1 <= admitted < 7)
        network = F.three_plates()
        state = X.crust(network)
        moving = X.moving(state)
        born, refused = 0, {}
        for units in (0, 3, 4, 6, 12):
            sublayers = tuple(replace(s, reference_density_kg_m3=2900.*(1+units*2.**-52)) for s in X.sublayers(
                X.T_BASE, X.T_BASE))
            column = M.BirthColumn('test:birth-profile', X.SOURCE, sublayers, X.T_SURFACE, X.T_BASE)
            step = X.stepped(state, X.motion())
            try:
                M.advance_moving(moving, state, step, M.MovingAdvance(0, 1, births=((X.BIRTH_HISTORY,
                                                                                           column),)))
            except M.TransportRefused as exc:
                self.assertEqual(exc.code, M.INCOMPATIBLE)
                refused[units] = exc.detail
                continue
            born += 1
        self.assertTrue(1 <= born < 5)
        # The guard on the born piece refuses 4, 6 and 12 eps (the birth supply check is removed).
        self.assertEqual(refused, {4: 'reference mass', 6: 'reference mass', 12: 'reference mass'})


if __name__ == '__main__':
    unittest.main()
