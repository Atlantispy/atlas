"""#68 Wave 2 2A-narrow: replayed aggregate contributions, the small-cell rule's GMP rounding, dec's exponent search."""
from decimal import Context, Decimal, ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext
from fractions import Fraction as Q
import random
import unittest
from unittest import mock

from atlas_tectonics._private.integration.heat import endpoint_assembly as B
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


def _tuples(system):
    """Every rounded word as its Decimal tuple: equal Decimals can differ in exponent."""
    return ([[(j, w.as_tuple()) for j, w in row] for row in system.operator], [w.as_tuple() for w in system.wall],
            [[(k, w.as_tuple()) for k, w in face.weights] for face in system.rows])


class SmallCellRounding(unittest.TestCase):
    def test_gmp_and_decimal_division_agree(self):
        system = _assemble(_rows(G), owned=False, collect=False)
        plan = dict(counts=[2, 2, 1], face_share={'f0': Q(1, 2), 'f1': Q(1, 3), 'f2': Q(1)},
                    low_rows={fid: [(k, Q(1, 13)) for k, _ in face.weights]
                              for fid, face in ((f.face_id, f) for f in system.rows)})
        args = (system, plan, [Q(10**9)]*3, Q(1, 10), BOUNDARY)
        with_gmp = S.apply(*args)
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
