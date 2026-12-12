"""#68 Wave 2 2A-narrow: replayed aggregate contributions, the small-cell rule's GMP rounding, dec's exponent search."""
from decimal import Context, Decimal, ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext
from fractions import Fraction as Q
import random
import unittest
from unittest import mock

from atlas_tectonics._private.integration.heat import correction_owned as O
from atlas_tectonics._private.integration.heat import endpoint_assembly as B
from atlas_tectonics._private.integration.heat import gmp_resources as GMP
from atlas_tectonics._private.integration.heat import rational_decimal_kernel as K
from atlas_tectonics._private.integration.heat import small_cell_rule as S
from atlas_tectonics._private.integration.heat import unit_owner_interval_assembly as A

G = B._library()
BOUNDARY = {'b0': ('temperature', 300), 'b1': ('temperature', 0)}


def _rows(gmp):
    m = gmp.mpq
    return [dict(face_id='f0', owners=[(0, 1), (1, -1)], ordered_keys=[('cell', 0), ('cell', 1), ('wall', 'b0')],
                 bounds={('cell', 0): (m(1, 3), m(1, 3)), ('cell', 1): [Q(-1, 3), Q(-1, 3)],
                         ('wall', 'b0'): (m(1, 7), m(1, 7))}),
            dict(face_id='f1', owners=[(1, 1), (2, -1)], ordered_keys=[('cell', 1), ('cell', 2), ('wall', 'b1')],
                 bounds={('cell', 1): (m(2, 5), m(2, 5)), ('cell', 2): (m(-2, 5), m(-2, 5)),
                         ('wall', 'b1'): (m(1, 9), m(1, 9))}),
            dict(face_id='f2', owners=[(0, 1)], ordered_keys=[('cell', 0), ('wall', 'b0')],
                 bounds={('cell', 0): (Q(1, 11), Q(1, 11)), ('wall', 'b0'): (m(3, 11), m(3, 11))})]


def _assemble(rows, *, owned, collect=True):
    return A._assemble(rows, 3, BOUNDARY, witness={'w': 1}, cancel=None, gmp=G, collect=collect, owned=owned)


def _failing_aggregates(bounds, label, gmp, cancel=None):
    if not label:       # only aggregates are rounded with an empty label
        raise B.UnresolvedRounding(': forced')
    return ROUNDED(bounds, label, gmp, cancel)


ROUNDED = A._rounded


class ReplayedContributions(unittest.TestCase):
    def test_replay_equals_single_pass(self):
        with mock.patch.object(A, '_rounded', _failing_aggregates):
            replayed = _assemble(_rows(G), owned=True)
            once = _assemble(iter(_rows(G)), owned=False)
        self.assertIsInstance(replayed, A.RefinementRequired)
        self.assertEqual(replayed, once)
        parts = {issue.label: issue.contributions for issue in replayed.issues}
        self.assertEqual([p.face_id for p in parts['operator (0, 0)']], ['f0', 'f2'])
        self.assertEqual(parts['wall 2'], ())            # b1 is at nought: no contribution

    def test_certified_path_unchanged(self):
        self.assertEqual(_assemble(_rows(G), owned=True), _assemble(iter(_rows(G)), owned=False))
        self.assertEqual(_assemble(_rows(G), owned=True, collect=False),
                         _assemble(_rows(G), owned=False, collect=False))


    def test_aggregates_equal_the_running_sums(self):
        # W5-7: terms are held and added as a tree; every operator and wall word equals the face-by-face running sum,
        # for exact and interval terms of both signs, both rational types and a boundary that is not nought
        rng, m, narrow = random.Random(7), G.mpq, Q(1, 10**200)
        boundary = {'b0': ('temperature', 300), 'b1': ('temperature', -7), 'b2': ('temperature', 0)}
        rows, op, wall = [], {}, [[Q(0), Q(0)] for _ in range(3)]
        for n in range(120):
            owners = rng.choice(([(0, 1), (1, -1)], [(1, 1), (2, -1)], [(2, 1), (0, -1)], [(1, 1)]))
            keys = [('cell', owner) for owner, _ in owners]+[('wall', rng.choice(sorted(boundary)))]
            bounds = {}
            for key in keys:
                lo = Q(rng.randrange(-10**9, 10**9), rng.randrange(1, 10**9)) if rng.random() < .9 else Q(0)
                hi = lo+narrow if lo and rng.random() < .4 else lo
                bounds[key] = (m(lo), m(hi)) if rng.random() < .7 else [lo, hi]
                for owner, sign in owners:
                    scale = sign if key[0] == 'cell' else sign*boundary[key[1]][1]
                    total = op.setdefault((owner, key[1]), [Q(0), Q(0)]) if key[0] == 'cell' else wall[owner]
                    low, high = sorted((lo*scale, hi*scale))
                    total[0] += low
                    total[1] += high
            rows.append(dict(face_id='f%03d' % n, owners=owners, ordered_keys=keys, bounds=bounds))
        self.assertTrue(any(lo != hi for lo, hi in op.values()) and any(lo != hi for lo, hi in wall))
        # each aggregate's exact bounds in the order they are rounded: operator by owner then column, then walls
        exact = ([(m(lo), m(hi)) for _, (lo, hi) in sorted(op.items()) if lo or hi]
                 +[(m(lo), m(hi)) for lo, hi in wall])
        for owned in (True, False):
            with mock.patch.object(A, '_rounded', wraps=A._rounded) as rounded:
                system = A._assemble(rows if owned else iter(rows), 3, boundary, witness={'w': 1}, cancel=None, gmp=G,
                                     collect=True, owned=owned)
            # the exact bounds, before rounding hides a narrow interval's ends
            self.assertEqual(exact, [tuple(call.args[0]) for call in rounded.call_args_list if not call.args[1]])
            with localcontext(Context(prec=80, rounding=ROUND_HALF_EVEN)):
                self.assertEqual({(i, j): w.as_tuple() for i, row in enumerate(system.operator) for j, w in row},
                                 {key: A._rounded((m(lo), m(hi)), '', G).as_tuple()
                                  for key, (lo, hi) in op.items() if lo or hi})
                self.assertEqual([w.as_tuple() for w in system.wall],
                                 [A._rounded((m(lo), m(hi)), '', G).as_tuple() for lo, hi in wall])

    def test_rounding_tie_shortcut_decides_as_the_full_check(self):
        # W5-7 part 4: an interval whose ends both have denominators too large to be a tie skips the midpoints;
        # every outcome equals the full check, at ties on either end, just inside them, and at a change of exponent
        def full(bounds):
            lo, hi = bounds
            lower, upper = K.dec(lo, _gmp=G), K.dec(hi, _gmp=G)
            if lower != upper:
                return 'differs'
            if lo == hi:
                return lower.as_tuple()
            if not lower:
                return 'zero'
            for neighbour in (lower.next_minus(), lower.next_plus()):
                if lo <= (B._q(lower, G)+B._q(neighbour, G))/2 <= hi:
                    return 'tie'
            return lower.as_tuple()

        def new(bounds):
            outcomes = []
            for rounded in (A._rounded, B._rounded):        # the two assemblies share the shortcut
                try:
                    outcomes.append(rounded(bounds, '', G).as_tuple())
                except B.UnresolvedRounding as error:
                    text = str(error)
                    outcomes.append('tie' if 'tie' in text else 'zero' if 'zero' in text else 'differs')
            self.assertEqual(outcomes[0], outcomes[1])
            return outcomes[0]

        rng, m, cases, skipped = random.Random(11), G.mpq, [], 0
        for prec in (80, 7, 2):
            with localcontext(Context(prec=prec, rounding=ROUND_HALF_EVEN)):
                for _ in range(400):
                    centre = Decimal(rng.choice((1, -1))*rng.choice((10**(prec-1), 10**prec-1, rng.randrange(10**(prec-1), 10**prec)))
                                     ).scaleb(rng.randrange(-prec-5, 6))
                    c, below, above = (B._q(d, G) for d in (centre, centre.next_minus(), centre.next_plus()))
                    wide = m(1, rng.randrange(3, 10**9)*10**(2*prec+12)+1)      # a step far inside the half ulp
                    for lo, hi in (((c+below)/2, c), (c, (c+above)/2), ((c+below)/2+wide, (c+above)/2-wide),
                                   ((c+below)/2+wide, (c+above)/2), ((c+below)/2, (c+above)/2-wide),
                                   (c-wide, c+wide), (c-wide, c), ((c+below)/2-wide, c), (c, (c+above)/2+wide)):
                        cases.append((prec, lo, hi))
                        self.assertEqual(new((lo, hi)), full((lo, hi)), (prec, centre, lo, hi))
                        skipped += min(lo.denominator, hi.denominator) > 2*10**(3*prec+12)
        self.assertGreater(skipped, 1000)
        with localcontext(Context(prec=7, rounding=ROUND_DOWN)):   # not to nearest: a tie can lie strictly inside
            tie, wide = m(12345675, 10**7), m(1, 10**40+7)
            self.assertEqual((new((tie-wide, tie+wide)), full((tie-wide, tie+wide))), ('tie', 'tie'))


def _tuples(system):
    """Every rounded word as its Decimal tuple: equal Decimals can differ in exponent."""
    return ([[(j, w.as_tuple()) for j, w in row] for row in system.operator], [w.as_tuple() for w in system.wall],
            [[(k, w.as_tuple()) for k, w in face.weights] for face in system.rows])


class SmallCellRounding(unittest.TestCase):
    def _args(self, low):
        system = _assemble(_rows(G), owned=False, collect=False)
        plan = dict(counts=[2, 2, 1], face_share={'f0': Q(1, 2), 'f1': Q(1, 3), 'f2': Q(1)},
                    low_rows={fid: [(k, low) for k, _ in face.weights]
                              for fid, face in ((f.face_id, f) for f in system.rows)})
        return (system, plan, [Q(10**9)]*3, Q(1, 10), BOUNDARY)

    def test_gmp_and_decimal_division_agree(self):
        # small rationals take Decimal division, huge ones (past SMALL_BITS) dec: both equal the plain division
        for low in (Q(1, 13), Q(1, 13**600)):
            args = self._args(low)
            with mock.patch.object(K, 'dec', wraps=K.dec) as spy:
                with_gmp = S.apply(*args)
            self.assertEqual(spy.called, low.denominator.bit_length() > S.SMALL_BITS)
            with mock.patch('atlas_tectonics._exact_runtime.selected.library', return_value=None):
                without = S.apply(*args)
            self.assertEqual(with_gmp, without)
            self.assertEqual(_tuples(with_gmp[0]), _tuples(without[0]))
            self.assertTrue(with_gmp[1]['faces_blended_by_range'])
        inside, exited, real = [], [], K.dec

        def entered(*a, **k):      # cancel only once a conversion has begun: the stop comes from dec's own poll
            inside.append(True)
            value = real(*a, **k)
            exited.append(True)
            return value
        with mock.patch.object(K, 'dec', entered), self.assertRaises(RuntimeError):
            S.apply(*args, cancel=lambda: bool(inside))
        self.assertEqual((inside, exited), ([True], []))


class _Workspace:
    class lease:
        count = 0

    def resize_before_allocation_or_after_drop(self, amount):
        self.lease.count = amount


class LimitedCorrection(unittest.TestCase):
    def test_fct_fallback_steps_are_alpha_times_delta(self):
        # cells at 5 J of a [0, 10] J range: the full correction (8 J and 1 J into cell 0) overshoots, so Zalesak
        # limits both faces by cell 0's 5/9; each face and cell takes one alpha*delta (#68 Wave 2)
        m = G.mpq
        low_faces, high_faces = [(0, 1, m(0)), (0, None, m(0))], [(0, 1, m(-8)), (0, None, m(-1))]
        ar = O._Arithmetic(_Workspace(), G, GMP, 2, 2, 1075, lambda: False)
        energy, faces, alphas, evidence = O._correct(ar, [m(5), m(5)], [m(1), m(1)], low_faces, high_faces,
                                                     (m(0), m(10)), {1})
        self.assertEqual(evidence['branch'], 'UNCHANGED_SIGNWISE_FCT_FALLBACK')
        self.assertEqual([Q(a) for a in alphas], [Q(5, 9)]*2)
        self.assertEqual([(i, j, Q(q)) for i, j, q in faces], [(0, 1, Q(-40, 9)), (0, None, Q(-5, 9))])
        self.assertEqual([Q(e) for e in energy], [Q(10), Q(5, 9)])


class ExponentSearch(unittest.TestCase):
    def test_dec_matches_division(self):
        rng = random.Random(68)
        values = [Q(9, 8), Q(9, 7), Q(-9, 2**13), Q(1, 9), Q(10, 9), Q(1000, 999), Q(99, 10), Q(10), Q(-7, 10**90), Q(5, 10**81), Q(1, 2*10**80)]
        values += [Q(rng.randrange(1, 10**rng.randrange(1, 60)), rng.randrange(1, 10**rng.randrange(1, 60)))
                   for _ in range(300)]
        for context in (Context(prec=80, rounding=ROUND_HALF_EVEN), Context(prec=3, rounding=ROUND_HALF_EVEN, Emin=-5),
                        Context(prec=5, rounding=ROUND_HALF_UP)):
            for value in values:
                for given in (value, G.mpq(value.numerator, value.denominator)):
                    with self.subTest(value=value, kind=type(given).__name__, prec=context.prec):
                        want, got = context.copy(), context.copy()
                        expected = want.divide(Decimal(value.numerator), Decimal(value.denominator))
                        actual = K.dec(given, context=got, _gmp=G if type(given) is not Q else None)
                        self.assertEqual(actual.as_tuple(), expected.as_tuple())
                        self.assertEqual(got.flags, want.flags)


if __name__ == '__main__':
    unittest.main()
