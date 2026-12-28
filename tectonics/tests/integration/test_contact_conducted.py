"""What the ordinary heat step does to the heat that the collar's walls gave (#138)."""
from fractions import Fraction as Q
import unittest

from atlas_tectonics._private.integration.heat import contact_history, forward_kernel as F, functionals_parallel as FP
from atlas_tectonics._private.integration.heat import heat_interval_spec as HIS
from atlas_tectonics._private.integration.heat.contact_conducted import conducted_terms
from atlas_tectonics.integration.heat.mimetic_heat import _q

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

    def run_step(self, old, **state):
        """One interval as the issuer does it, with 1000 K at birth. Gives the record after, and the terms."""
        state = _moving_state(self.ids, closed_faces=self.wall, **state)
        values = dict(enthalpy_j=[float(old[c]) for c in self.ids], capacity_j_k=[CAPACITY]*8, source_w=[0.]*8)
        loaded, layers, finish = contact_history.prepare(state, self.ids, values, DT, 1., CAPACITY, boundary={})
        with F.advance(self.geometry, loaded, [CAPACITY]*8, DT, [0.]*8, {}, conductivity=1.,
                       absolute_residual_target=HIS.TARGET, budget=self.budget, _layers=layers) as owner:
            new = owner.value[0].record()['enthalpy_j']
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

    def test_heat_a_layer_sends_through_a_face_is_not_conducted(self):
        old = self.even(3150)
        old[self.plate[0]] = 3300                                               # so that the range leaves room
        face = next(f for f in self.open if self.faces[f][1][0][0] in self.collar)
        a, b = (cell for cell, _ in self.faces[face][1])
        _, terms = self.run_step(old, hfinal_extra={a: -4, b: 4}, share_bounds_k={a: (990, 1100), b: (990, 1100)},
                                 flows={face: 4})
        self.assertLess(max(terms[c].interval_j for c in self.collar), FEW)
