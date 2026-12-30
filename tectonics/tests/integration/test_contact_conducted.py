"""What the ordinary heat step does to the heat that the collar's walls gave (#138)."""
from fractions import Fraction as Q
import unittest
from unittest.mock import patch

from atlas_tectonics._private.integration.heat import contact_history, contact_prefix, contact_score, forward_kernel as F, functionals_parallel as FP
from atlas_tectonics._private.integration.heat import heat_interval_spec as HIS
from atlas_tectonics._private.integration.heat.contact_conducted import conducted_terms, heat_inputs
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q

if __package__ == 'integration':
    from fixtures.heat_fixtures import heat_fixture
    from integration.test_moving_heat_split import CAPACITY, DT, _moving_state
else:
    from ..fixtures.heat_fixtures import heat_fixture
    from .test_moving_heat_split import CAPACITY, DT, _moving_state

FEW = Q(1, 10**9)       # J, for the step's own rest


class Conducted(unittest.TestCase):
    """Eight unit cells with the contact at x = 1/2. Cells 4 to 7 stand for the collar, 0 to 3 for the plate."""

    def setUp(self):
        self.grid, self.geometry, _, _, self.budget = heat_fixture(2, Q(0))
        self.addCleanup(FP.configure, workers=FP.configure())
        FP.configure(workers=1)
        self.ids = [cell['cell_id'] for cell in self.grid['cells']]
        owners = dict(zip(self.geometry._face_ids, self.geometry._incidence, strict=True))
        self.faces = {face: ((), [(self.ids[i], 1) for i, *_ in linked]) for face, linked in owners.items()}
        self.plate, self.collar = ([c for c, cell in zip(self.ids, self.grid['cells'], strict=True) if cell['index'][0] == s]
                                   for s in (0, 1))
        inner = [f for f, (_, cells) in self.faces.items() if len(cells) == 2]
        self.wall = [f for f in inner if len({c in self.collar for c, _ in self.faces[f][1]}) == 2]
        self.open = [f for f in inner if f not in self.wall]

    def run_step(self, old, pending=None, **state):
        """One interval as the issuer does it, with 1000 K at birth. Gives the record after, and the terms."""
        state = _moving_state(self.ids, closed_faces=self.wall, **state)
        values = dict(enthalpy_j=[float(old[c]) for c in self.ids], capacity_j_k=[CAPACITY]*8, source_w=[0.]*8)
        loaded, layers, finish = contact_history.prepare(state, self.ids, values, DT, 1., CAPACITY, boundary={},
                                                         pending_scores=pending)
        with F.advance(self.geometry, loaded, [CAPACITY]*8, DT, [0.]*8, {}, conductivity=1.,
                       absolute_residual_target=HIS.TARGET, budget=self.budget, _layers=layers) as owner:
            new = self.new = owner.value[0].record()['enthalpy_j']
        record = finish(new)['active']['grp-0']
        before, after = (dict(zip(self.ids, map(Q, v), strict=True)) for v in (values['enthalpy_j'], new))
        terms = conducted_terms(record['layers'], self.ids, before, after, self.faces, layers.moves)
        return record, {cell: row['mesh'] for (_, _, cell), row in terms.items()}

    def booked(self, heat):
        """``heat`` booked from the collar into the plate through each wall face, as `build` writes it."""
        out, moves = {}, {}
        for face in self.wall:
            first, second = (cell for cell, _ in self.faces[face][1])
            moves[face] = heat if first in self.collar else -heat
            out[first], out[second] = out.get(first, 0)+moves[face], out.get(second, 0)-moves[face]
        return dict(p_faces=moves, dp=out)

    def even(self, collar=3300):
        return dict.fromkeys(self.plate, 3000) | dict.fromkeys(self.collar, collar)

    def test_heat_booked_in_an_interval_is_not_conducted_in_it(self):
        held = self.plate[0]
        old = self.even()
        old[held] += 1
        record, terms = self.run_step(old, hfinal_l={held: 1}, hmid={held: 1}, **self.booked(5))
        self.assertEqual(set(terms), set(self.ids)-{held})
        self.assertLess(max(t.interval_j for t in terms.values()), FEW)
        self.assertLess(max(_q(row['d_L']) for row in record['layers'].values()), FEW)
        self.assertEqual({c: -_q(v) for c, v in record['Rwall'].items()}, {c: Q(v) for c, v in self.booked(5)['dp'].items()})

    def test_the_sink_payment_is_conducted_and_counted_once(self):
        """One cell paid 60 J before the step. A cell with a share has it in d_L, the others in these terms."""
        payer, near = self.plate[0], self.plate[1]
        old = self.even()
        old[payer] += Q(1, 4)-60
        record, terms = self.run_step(old, hfinal_l={payer: Q(1, 4)}, hmid={payer: Q(1, 4)}, rpre={payer: -60})
        self.assertNotIn(payer, terms)
        gone = max(_q(row['d_L']) for row in record['layers'].values())*Q(CAPACITY)
        self.assertGreater(gone, Q(1, 10))
        self.assertLess(abs(sum(terms[c].interval_j for c in self.plate if c != payer)-gone), FEW)
        self.assertGreater(terms[near].interval_j, 0)
        self.assertLessEqual(max(t.interval_j for t in terms.values()), 60)      # no cell further than the payer began
        self.assertLess(max(terms[c].interval_j for c in self.collar), FEW)     # the walls are closed

    def test_the_collars_open_faces_conduct_whatever_the_walls_book(self):
        old = self.even(3150)
        old[self.collar[0]] = 3300
        found = [self.run_step(old, **self.booked(heat))[1] for heat in (0, 7)]
        for terms in found:
            row = [terms[c].interval_j for c in self.collar]
            self.assertGreater(row[0], 1)
            self.assertLess(abs(row[0]-sum(row[1:])), FEW)                      # what one loses the others gain
            self.assertTrue(all(terms[c].bound for c in self.collar))
        self.assertLess(max(abs(found[0][c].interval_j-found[1][c].interval_j) for c in self.collar), FEW)

    def test_gap_counts_heat_before_cancellation_from_enthalpy_zero(self):
        # 3000 J background with -60 J anomaly, 3 J/K exact, 3.03 J/K stored.
        # The 1% relative gap acts on 1020 K, even though the net is only 980 K.
        _, gap = heat_inputs(dict(layers={}, Rwall={}), dict(capacity_j_k={'c': 3}), {}, {}, {'c': 0},
                             [2940], [2940], [Q(303, 100)], {'c': Q(3)}, [3000], [3000], [3000], {}, {})
        self.assertEqual(gap, Q(51, 5))

    def test_a_plate_cell_without_a_share_pays_all_that_it_is_off(self):
        # The step conducts nothing. What the transport got wrong stays, less the 6 J that the walls gave.
        cells = dict(plate=Q(3), collar=Q(5))
        terms, _ = heat_inputs(dict(layers={}, Rwall={'plate': _enc(Q(6))}), dict(capacity_j_k=cells), {}, {},
                               dict(plate=0, collar=1), [3015, 5015], [3015, 5015], [Q(4), Q(5)], cells, [3015, 5015],
                               [3015, 5015], [3015, 5015], {}, {'plate': Q(1000)})
        off = 3*(1000-Q(3009, 4))
        self.assertEqual({cell: row['mesh'] for (_, _, cell), row in terms.items()},
                         dict(plate=contact_score.Term(off, off), collar=contact_score.Term(Q(0))))

    def test_a_plate_cell_without_a_share_passes_only_with_its_plates_temperature(self):
        # 0.01 K off, against 0.1% of 100 K. The other causes are nought.
        nought = _enc(Q(0))
        record = dict(layers={'c0': dict(shares=[{}, {}], d_L=nought, d_R=nought, collar_bg_ret_k_m3=nought)}, Rwall={})
        fields = dict(capacity_j_k={'c': _enc(Q(3))})
        known = {cause: contact_score.Term(Q(0), Q(0)) for cause in contact_score.CAUSES['cell']
                 if cause not in ('mesh', 'capacity', 'background')}
        now = [Q(300003, 100)]
        for births, why in (({'c': Q(1000)}, None), ({}, "(None, 'cell', 'c') nobody bounded background")):
            mesh, gap = heat_inputs(record, fields, {}, {}, {'c': 0}, now, now, [3+Q(1, 10**9)], {'c': Q(3)}, now, now, now, {}, births)
            sure = contact_prefix._cell_background(dict(post_record=record, group_fields=fields), {}, -1500., Q(0), births)
            row = dict(age=1, heat_j=None, scale_j=Q(300), capacity_j_k=Q(3), terms=known | {'background': held for held in sure.values()})
            pending = dict(rows={(None, 'cell', 'c'): row}, before={}, supports={})
            saved, reason = contact_prefix.assess(pending, mesh, gap, {})
            self.assertEqual((reason, saved is None), (why, why is not None))

    def test_the_heat_step_hands_on_each_cells_own_offset(self):
        held, far, *_ = self.plate
        old = self.even()
        old[held] += 1
        old[far] += 7
        pending = {'grp-0': dict(faces=self.faces, lost=0, missing=0, background=(),
                                 plate_births=dict.fromkeys(self.plate, Q(1000)))}
        with (patch.object(contact_prefix, 'assess', return_value=([], None)) as assess,
              patch.object(contact_prefix, 'background', return_value={})):
            record, conducted = self.run_step(old, pending, hfinal_l={held: 1}, hmid={held: 1},
                                              capacity_j_k=dict.fromkeys(self.ids, CAPACITY), d_l_prior=50, **self.booked(5))
        terms = {cell: row['mesh'] for (_, _, cell), row in assess.call_args.args[1].items()}
        self.assertEqual(set(terms), set(self.ids))
        new = dict(zip(self.ids, map(Q, self.new), strict=True))
        for cell in self.plate:
            if cell != held:
                off = abs(new[cell]-_q(record['Rwall'][cell])-1000*CAPACITY)
                self.assertEqual(terms[cell], contact_score.Term(off, off))
        self.assertGreater(terms[far].interval_j, 1)
        self.assertEqual(terms[held], contact_score.Term(Q(150), Q(150)))       # with a share, the worst of its side so far: 50 K
        self.assertEqual({cell: terms[cell] for cell in self.collar}, {cell: conducted[cell] for cell in self.collar})

    def test_donors_outside_the_scored_group(self):
        from atlas_tectonics._private.integration.heat.contact_layer import HEAT_CAPACITY

        cell, stock = self.ids[0], 'finite-stock:r'
        state = _moving_state(self.ids)
        other = _moving_state(self.ids, group_id='grp-1', capacity_j_k={cell: CAPACITY}, htr={stock: -3})
        for key in ('active', 'groups'):
            state[key].update(other[key])
        state.update(origin_rounding_k=_enc(Q(0)), next_origin_rounding_k=_enc(Q(1, 10)),
                     retained_origins={stock: _enc(Q(1000))})
        pending = dict(faces={}, lost=0, missing=0, background=None, plate_births={}, donor_births={cell: Q(998)},
                       end_volume_m3=dict.fromkeys((cell, stock), Q(3)/HEAT_CAPACITY), reservoirs=(stock,))
        values = dict(enthalpy_j=[3000.]*8, capacity_j_k=[CAPACITY]*8)
        # The other group's cell is 2 K out. The stock can fall either side after removing its signed holding.
        for settled, expected in ((3000, Q(2)), (3006, Q(31, 10))):
            _, _, finish = contact_history.prepare(state, self.ids, values, DT, 1., CAPACITY, boundary={},
                                                  pending_scores={'grp-0': pending}, reservoir_j={stock: Q(settled)})
            with patch.object(contact_prefix, 'assess', return_value=([], None)):
                active = finish(values['enthalpy_j'])['active']
            self.assertEqual(_q(active['grp-0']['unscored_mesh_k']), expected)
            self.assertNotIn('unscored_mesh_k', active['grp-1'])

    def test_second_group_refusal_discards_first_prefix(self):
        state = _moving_state(self.ids)
        other = _moving_state(self.ids, group_id='grp-1')
        for key in ('active', 'groups'):
            state[key].update(other[key])
        pending = {g: dict(faces={}, lost=0, missing=0, background=(), plate_births={}) for g in state['active']}
        values = dict(enthalpy_j=[3000.]*8, capacity_j_k=[CAPACITY]*8)
        _, _, finish = contact_history.prepare(state, self.ids, values, DT, 1., CAPACITY,
                                              boundary={}, pending_scores=pending)
        with (patch.object(contact_prefix, 'assess', side_effect=[(['first'], None), (None, 'second refused')]) as assess,
              patch.object(contact_prefix, 'background', side_effect=['one', 'two']) as background):
            with self.assertRaises(contact_history.Unresolved) as caught:
                finish(values['enthalpy_j'])
        self.assertEqual(caught.exception.reasons, {'grp-1': ('second refused',)})
        self.assertNotIn('score_prefix', state['active']['grp-0'])
        self.assertEqual([call.args[3] for call in assess.call_args_list], ['one', 'two'])
        for call in background.call_args_list:                  # it needs the offsets after the heat step
            row = call.args[1]['layers']['c0']
            self.assertEqual(row['offset_history'], [[row['d_L'], row['d_R']]])

    def test_heat_a_layer_sends_through_a_face_is_not_conducted(self):
        old = self.even(3150)
        old[self.plate[0]] = 3300                                               # so that the range leaves room
        face = next(f for f in self.open if self.faces[f][1][0][0] in self.collar)
        a, b = (cell for cell, _ in self.faces[face][1])
        _, terms = self.run_step(old, hfinal_extra={a: -4, b: 4}, share_bounds_k={a: (990, 1100), b: (990, 1100)},
                                 flows={face: 4})
        self.assertLess(max(terms[c].interval_j for c in self.collar), FEW)
