"""O41: _donor_radial_pressure_grid gives today's _donor_radial_pressure result exactly: every endpoint's type,
numerator and denominator, every container's type, the flag, and the same object where today returns one."""
from fractions import Fraction as Q
import random
import unittest

from atlas_tectonics.integration.coupling import pressure_coupling as PC


def exact(value):
    if isinstance(value, tuple):
        return type(value), tuple(exact(x) for x in value)
    return type(value), value.numerator, value.denominator


def grid_pair(rng, bits, sign):
    lo = rng.randrange(-(1 << (bits + 2)), 1 << (bits + 2)) * sign
    hi = lo + rng.choice((0, rng.randrange(1 << bits)))
    if rng.random() < 0.1:
        lo, hi = hi, lo                                      # order not fixed
    return Q(lo, 1 << bits), Q(hi, 1 << bits)


def make_jet(rng, bits, kind):
    if kind == 'grid':
        sign = rng.choice((1, 1, -1))
        return grid_pair(rng, bits, sign), grid_pair(rng, bits, 1), grid_pair(rng, bits, rng.choice((1, -1)))
    if kind == 'small':                                      # few bits: products round to nought
        return (Q(1, 1 << bits), Q(2, 1 << bits)), (Q(1, 1 << bits),) * 2, (Q(-1, 1 << bits), Q(0))
    if kind == 'const':
        return PC._jet_constant(Q(rng.randrange(-40, 40), rng.choice((1, 3, 7, 1 << bits, 1 << (bits + 1)))))
    if kind == 'zero':
        return PC._jet_constant(Q(0))
    if kind == 'one':
        return PC._jet_constant(Q(1))
    if kind == 'offgrid':                                    # T-E2
        return (Q(1, 3), Q(1, 2)), PC._ZERO_PAIR, PC._ZERO_PAIR
    if kind == 'over':                                       # denominator above 2**bits
        return (Q(1, 1 << (bits + 1)), Q(1)), PC._ZERO_PAIR, PC._ZERO_PAIR
    raise KeyError(kind)


KINDS = ('grid', 'grid', 'grid', 'grid', 'small', 'const', 'zero', 'one', 'offgrid', 'over')


class GridEndpointTest(unittest.TestCase):
    def check(self, args):
        old_value, old_flag = PC._donor_radial_pressure(*args)
        new_value, new_flag = PC._donor_radial_pressure_grid(*args)
        self.assertEqual(exact(new_value), exact(old_value))
        self.assertIs(type(new_flag), type(old_flag))
        self.assertEqual(new_flag, old_flag)
        if any(old_value is x for x in (*args, PC._JET_ZERO)):
            self.assertIs(new_value, old_value)              # a returned operand is that object (E-1)

    def test_generated_calls(self):
        rng = random.Random(41)
        for bits in (8, 96, 160):
            token = PC._JET_PRECISION.set(bits)
            try:
                for _ in range(1500):
                    jets = [make_jet(rng, bits, rng.choice(KINDS)) for _ in range(4)]
                    if rng.random() < 0.2:                   # equal lower and upper: the same-radial shortcut
                        jets[1] = jets[0] = PC._RadialJet(jets[0], ('e', 1))
                    if rng.random() < 0.1:                   # equal donor ends: a difference turns constant
                        jets[3] = tuple(list(jets[2]))
                    if rng.random() < 0.2:
                        jets[3] = PC._RadialJet(jets[3], ('e', 2))
                        jets[1] = PC._RadialJet(jets[1], ('e', 2))
                    with self.subTest(bits=bits, jets=jets):
                        self.check(jets)
            finally:
                PC._JET_PRECISION.reset(token)

    def test_unchanged_operand_is_returned_as_itself(self):
        # A whole call returns a non-constant input only if a constant (u**3-l**3)/3 is 1, not generated: the
        # identity is checked at the exit itself.
        jet = PC._RadialJet(make_jet(random.Random(1), 96, 'grid'), ('e', 3))
        self.assertIs(PC._grid_out(PC._grid_in(jet, 1 << 96), 96), jet)

    def test_off_grid_takes_todays_function(self):
        calls = []
        today = PC._donor_radial_pressure
        PC._donor_radial_pressure = lambda *args: calls.append(args) or today(*args)
        try:
            for bits in (96, 160):
                token = PC._JET_PRECISION.set(bits)
                try:
                    rng = random.Random(bits)
                    grid = make_jet(rng, bits, 'grid')
                    for kind in ('offgrid', 'over'):
                        args = (grid, make_jet(rng, bits, kind), grid, grid)
                        PC._donor_radial_pressure_grid(*args)
                        for actual, original in zip(calls[-1], args, strict=True):
                            self.assertIs(actual, original)
                finally:
                    PC._JET_PRECISION.reset(token)
        finally:
            PC._donor_radial_pressure = today
        self.assertEqual(len(calls), 4)


if __name__ == '__main__':
    unittest.main()
