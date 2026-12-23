"""#68 Wave 3A Priority #1: bit-for-bit exact parity, edge-case, and negative-control checks.

Single-core, <200 MB RAM checks covering:
1. atlas_shared.exact.exact_arithmetic.tree_sum
2. endpoint_assembly (_q, _fold, _assemble, assemble)
3. endpoint_inventory (derive, _derive_owned) and shared shape/slot primitives
4. polygon_moment_inventory (_plan, admit, second_moment)
5. support_basis_resources (Basis.__init__, Basis.point, Basis.flux)
6. certification_resources (screen_plan)
"""
from concurrent.futures import CancelledError
from decimal import Context, Decimal as D, localcontext, ROUND_HALF_EVEN
from fractions import Fraction as Q
from itertools import chain
import random
import sys
import unittest
from unittest import mock

from atlas_shared.exact import exact_arithmetic as EXACT_ARITH
from atlas_shared.exact.exact_arithmetic import CarrySum, tree_sum
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._exact_runtime import selected
from atlas_tectonics._private.integration.heat import certification_kernel as K
from atlas_tectonics._private.integration.heat import certification_resources as CERT_RES
from atlas_tectonics._private.integration.heat import endpoint_assembly as EA
from atlas_tectonics._private.integration.heat import endpoint_assembly_inventory as EAI
from atlas_tectonics._private.integration.heat import endpoint_inventory as EI
from atlas_tectonics._private.integration.heat import functionals_kernel as FK
from atlas_tectonics._private.integration.heat import gmp_resources as R
from atlas_tectonics._private.integration.heat import low_ledger_inventory as L
from atlas_tectonics._private.integration.heat import polygon_moment_inventory as PMI
from atlas_tectonics._private.integration.heat import rounding_inventory as ROUND
from atlas_tectonics._private.integration.heat import support_basis_resources as SBR

G = selected.library()


def _ref_tree_sum(count, item, zero, check=None, combine=None):
    def fold(lo, hi):
        if hi-lo == 1:
            return item(lo)
        mid = (lo+hi)//2
        left = fold(lo, mid)
        right = fold(mid, hi)
        if check is not None:
            check()
        return left+right if combine is None else combine(left, right)
    return fold(0, count) if count else zero


class _Expr:
    """Non-associative expression recorder verifying exact grouping and eval order."""
    __slots__ = ('tree',)

    def __init__(self, tree):
        self.tree = tree

    def __add__(self, other):
        return _Expr(('+', self.tree, other.tree))


class _ListSubclass(list):
    def __getitem__(self, index):
        return super().__getitem__(index)*10


class _TupleSubclass(tuple):
    def __getitem__(self, index):
        return super().__getitem__(index)*10


class _SpoofCallable:
    def __init__(self, seq):
        self.__self__ = seq
        self.__name__ = '__getitem__'

    def __call__(self, index):
        return self.__self__[index]+100


class TreeSumTests(unittest.TestCase):
    def test_exact_grouping_and_eval_order_across_sizes(self):
        for n in range(0, 21):
            nodes = [_Expr(i) for i in range(n)]
            want = _ref_tree_sum(n, nodes.__getitem__, _Expr('zero'))
            for seq_item in (nodes.__getitem__, tuple(nodes).__getitem__, lambda i, xs=nodes: xs[i]):
                got = tree_sum(n, seq_item, _Expr('zero'))
                self.assertEqual(got.tree, want.tree)
        # Verify BOTH list.__getitem__ and tuple.__getitem__ route through _fold_seq.
        with mock.patch.object(EXACT_ARITH, '_fold_seq', wraps=EXACT_ARITH._fold_seq) as spy:
            self.assertEqual(tree_sum(4, [1, 2, 3, 4].__getitem__, 0), 10)
            self.assertEqual(tree_sum(4, (1, 2, 3, 4).__getitem__, 0), 10)
            self.assertEqual(spy.call_count, 2)
        # Non-list/tuple containers and spoofed __self__ must NOT bypass __getitem__.
        sub_l = _ListSubclass([1, 2, 3, 4])
        self.assertEqual(tree_sum(4, sub_l.__getitem__, 0), 100)
        sub_t = _TupleSubclass((1, 2, 3, 4))
        self.assertEqual(tree_sum(4, sub_t.__getitem__, 0), 100)
        spoof = _SpoofCallable([1, 2, 3])
        self.assertEqual(tree_sum(3, spoof, 0), 306)

    def test_check_combine_and_cancellation(self):
        for n in range(0, 11):
            terms = [Q(i+1, 2*i+3) for i in range(n)]
            got_calls, want_calls = [], []
            got = tree_sum(n, terms.__getitem__, Q(0), check=lambda: got_calls.append(len(got_calls)))
            want = _ref_tree_sum(n, terms.__getitem__, Q(0), check=lambda: want_calls.append(len(want_calls)))
            self.assertEqual(got, want)
            self.assertEqual(len(got_calls), max(0, n-1))
            self.assertEqual(got_calls, want_calls)

            c_got, c_want = [], []
            got_c = tree_sum(n, terms.__getitem__, Q(0),
                             check=lambda: c_got.append(1),
                             combine=lambda a, b: a+b)
            want_c = _ref_tree_sum(n, terms.__getitem__, Q(0),
                                   check=lambda: c_want.append(1),
                                   combine=lambda a, b: a+b)
            self.assertEqual(got_c, want_c)
            self.assertEqual(len(c_got), len(c_want))

        seen = []
        with self.assertRaises(CancelledError):
            def check_cancel():
                seen.append(1)
                if len(seen) >= 2:
                    raise CancelledError('stop')
            tree_sum(6, [Q(1), Q(2), Q(3), Q(4), Q(5), Q(6)].__getitem__, Q(0), check=check_cancel)
        self.assertEqual(len(seen), 2)

        carry = CarrySum(Q(0))
        for k in range(13):
            carry.add(Q(k+1, k+5))
        self.assertEqual(carry.total(), sum((Q(k+1, k+5) for k in range(13)), Q(0)))


class EndpointAssemblyTests(unittest.TestCase):
    def test_q_dispatch_and_refusals(self):
        samples = [
            G.mpq(-7, 5),
            Q(11, 13),
            -42,
            0,
            True,
            D('0'),
            D('-0.0'),
            D('12.345'),
            D('1e-25'),
            0.25,
            G.mpz(9),
        ]
        for value in samples:
            got = EA._q(value, G)
            want_q = Q(value) if not isinstance(value, G.mpq) else value
            want = want_q if isinstance(want_q, G.mpq) else G.mpq(want_q.numerator, want_q.denominator)
            self.assertIs(type(got), G.mpq)
            self.assertEqual(got, want)
        for bad in (D('NaN'), D('sNaN'), D('Infinity'), D('-Infinity'), float('nan'), float('inf'), 'bad', None):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'Finite exact rational'):
                EA._q(bad, G)

    def test_fold_fast_paths_and_cancel_handling(self):
        zero = G.mpq(0)
        for count in (0, 1, 2, 3, 5, 9):
            items = [G.mpq(i+1, i+2) for i in range(count)]
            terms_single = [items, None]
            self.assertEqual(EA._fold(terms_single, zero, None), (sum(items, zero), sum(items, zero)))
            upper_items = [x+G.mpq(1, 100) for x in items]
            terms_pair = [items, upper_items] if count else [items, None]
            got_pair = EA._fold(terms_pair, zero, None)
            want_pair = (sum(items, zero), sum(upper_items if count else items, zero))
            self.assertEqual(got_pair, want_pair)

        # cancel=None must forward check=None into tree_sum.
        with mock.patch.object(EA, 'tree_sum', wraps=EA.tree_sum) as spy:
            EA._fold([[G.mpq(1), G.mpq(2), G.mpq(3), G.mpq(4)], None], zero, None)
            self.assertIsNone(spy.call_args[0][3])

        # cancel!=None checks once for len==2 and n-1 times for len>=3.
        polls = []
        def poll():
            polls.append(1)
            return False
        EA._fold([[G.mpq(1), G.mpq(2)], None], zero, poll)
        self.assertEqual(len(polls), 1)
        polls.clear()
        EA._fold([[G.mpq(1), G.mpq(2), G.mpq(3), G.mpq(4)], None], zero, poll)
        self.assertEqual(len(polls), 3)

    def test_rounded_sum_is_the_exact_sum_rounded_or_left_to_it(self):
        q, rng, narrow = G.mpq, random.Random(5), G.mpq(1, 10**200)
        wide = [q(rng.getrandbits(3000)+1, rng.getrandbits(3000)+1) for _ in range(40)]
        ulp = q(1, 10**79)                      # of a Decimal-80 between 1 and 10
        settled = [wide, [-x for x in wide], [x*(-1)**k for k, x in enumerate(wide)], [q(1, 3), q(1, 7)],
                   [q(2, 3)*10**400, q(1, 7)], [q(1), ulp/2+q(1, 3*10**90)]]
        exact = [[], [q(1, 3)], [q(1, 3), q(-1, 3)], [*wide, *(-x for x in wide)],    # no sum, one term, and zero
                 [q(1, 3), q(2, 3)], [q(1, 10), q(2, 10)],                            # a sum that is a Decimal
                 [q(1), ulp/2], [q(1)+ulp, ulp/2],                                    # a tie
                 [q(1, 3), q(-1, 3)+q(1, 3*10**120)]]                                 # below what 320 bits keep
        with localcontext(Context(prec=80, rounding=ROUND_HALF_EVEN)):
            arithmetic = EA.Arithmetic(EA.SUM_BITS)
            self.assertIsNone(EA._rounded_sum([wide, [x+q(1, 10**70) for x in wide]], arithmetic, G, None))  # ends round apart
            for sums, known in ((settled, True), (exact, False)):
                for terms in sums:
                    for upper in (None, [x+narrow for x in terms]):
                        word = EA._rounded_sum([terms, upper], arithmetic, G, None)
                        self.assertEqual(word is not None, known)
                        if known:
                            self.assertEqual(word.as_tuple(),
                                             EA._rounded(EA._fold([terms, upper], q(0), None), '', G).as_tuple())

    def test_assemble_parity_zero_boundary_dec_signature_and_labels(self):
        shared_val = Q(3, 4)
        rows = [
            {
                'face_id': 'f0',
                'owners': ((0, 1), (1, -1)),
                'ordered_keys': (('cell', 0), ('cell', 1)),
                'bounds': {
                    ('cell', 0): (shared_val, shared_val),
                    ('cell', 1): (G.mpq(-1, 2), G.mpq(-1, 2)),
                },
            },
            {
                'face_id': 'f_wall_zero',
                'owners': ((0, 1),),
                'ordered_keys': (('wall', 'w0'),),
                'bounds': {('wall', 'w0'): (D('2.5'), D('2.5'))},
            },
            {
                'face_id': 'f_wall_pos',
                'owners': ((1, 1),),
                'ordered_keys': (('power', 'p1'), ('cell', 1)),
                'bounds': {
                    ('power', 'p1'): (Q(1, 5), Q(1, 5)),
                    ('cell', 1): (Q(1, 8), Q(1, 8)),
                },
            },
        ]
        boundary = {'w0': ('temperature', 0), 'p1': ('power', Q(7, 2))}
        inv = EA.DiagnosticInventory(1 << 12, 1 << 18, 1 << 14, 'test')
        budget = WorkBudget(1 << 22)
        with mock.patch.object(EA, 'dec', wraps=EA.dec) as dec_spy:
            owner = EA.assemble(rows, 2, boundary, witness={'ok': True}, budget=budget, inventory=inv, cancel=None)
        try:
            cert = owner.value
            self.assertEqual(cert.wall, (D('0'), D('0.7')))
            self.assertEqual(cert.operator[0], ((0, D('0.75')), (1, D('-0.5'))))
            self.assertEqual(cert.operator[1], ((0, D('-0.75')), (1, D('0.625'))))
            self.assertTrue(all('cancelled' in call.kwargs for call in dec_spy.call_args_list))
        finally:
            owner.close()
        self.assertEqual(budget.reserved_bytes, 0)

        # UnresolvedRounding preserves exact deferred labels for face, operator, and wall.
        bad_face = [{
            'face_id': 'faceA',
            'owners': ((0, 1),),
            'ordered_keys': (('cell', 0),),
            'bounds': {('cell', 0): (Q(-1, 100), Q(1, 100))},
        }]
        with self.assertRaisesRegex(EA.UnresolvedRounding, r'^face faceA: endpoint Decimal-80'):
            EA.assemble(bad_face, 1, {}, witness={'w': 1}, budget=budget, inventory=inv)

        bad_op = [
            {'face_id': 'f1', 'owners': ((0, 1),), 'ordered_keys': (('cell', 0),),
             'bounds': {('cell', 0): (Q(1, 2), Q(1, 2))}},
            {'face_id': 'f2', 'owners': ((0, 1),), 'ordered_keys': (('cell', 0),),
             'bounds': {('cell', 0): (Q(-1, 2)-Q(1, 10**90), Q(-1, 2)+Q(1, 10**90))}},
        ]
        with self.assertRaisesRegex(EA.UnresolvedRounding, r'^operator \(0, 0\): endpoint Decimal-80'):
            EA.assemble(bad_op, 1, {}, witness={'w': 1}, budget=budget, inventory=inv)

        bad_wall = [
            {'face_id': 'fw1', 'owners': ((0, 1),), 'ordered_keys': (('wall', 'w'),),
             'bounds': {('wall', 'w'): (Q(1), Q(1))}},
            {'face_id': 'fw2', 'owners': ((0, 1),), 'ordered_keys': (('wall', 'w'),),
             'bounds': {('wall', 'w'): (Q(-1)-Q(1, 10**90), Q(-1)+Q(1, 10**90))}},
        ]
        with self.assertRaisesRegex(EA.UnresolvedRounding, r'^wall 0: endpoint Decimal-80'):
            EA.assemble(bad_wall, 1, {'w': ('temperature', 3)}, witness={'w': 1}, budget=budget, inventory=inv)
        real_dec = EA.dec
        def tiny_zero_dec(val, *, cancelled=None, _gmp=None):
            if abs(val) < G.mpq(1, 10):
                return D('0')
            return real_dec(val, cancelled=cancelled, _gmp=_gmp)
        with mock.patch.object(EA, 'dec', tiny_zero_dec):
            with self.assertRaisesRegex(EA.UnresolvedRounding, r'^operator \(0, 0\): non-singleton zero'):
                EA.assemble(bad_op, 1, {}, witness={'w': 1}, budget=budget, inventory=inv)
        # Cancellation inside assemble releases budget cleanly.
        polls = [0]
        def cancel_soon():
            polls[0] += 1
            return polls[0] > 4
        with self.assertRaises(CancelledError):
            EA.assemble(rows, 2, boundary, witness={'ok': True}, budget=budget, inventory=inv, cancel=cancel_soon)
        self.assertEqual(budget.reserved_bytes, 0)


def _ref_endpoint_derive(rows, cells, boundary, *, witness, budget, cancel, owned):
    """Exact Shape/RationalShape dataclass reference for endpoint_inventory._derive."""
    def check():
        if cancel is not None and cancel():
            raise CancelledError('Endpoint inventory cancelled')

    check()
    gmp = EA._library()
    from atlas_tectonics.integration.coupling.spatial_transport import _json_encoding_capacity

    def owned_bytes(value):
        if type(value) is Q:
            shallow = sys.getsizeof(value)
            return shallow+sys.getsizeof(value.numerator)+sys.getsizeof(value.denominator), shallow
        size = sys.getsizeof(value)
        return size, size

    weights = owners = input_bytes = 0
    largest = 2048
    refinement_original_maximum, refinement_original_eligible = 1, True
    for row in rows:
        check()
        weights += len(row['bounds'])
        owners += len(row['owners'])*len(row['bounds'])
        input_bytes += 2048+4*len(row['face_id'])+1024*len(row['ordered_keys'])
        for key, pair in row['bounds'].items():
            input_bytes += 512+sum(sys.getsizeof(item) for item in key)
            for value in pair:
                size, shallow = owned_bytes(value)
                refinement_original_maximum = max(refinement_original_maximum, shallow)
                refinement_original_eligible = refinement_original_eligible and type(value) in (gmp.mpq, int)
                input_bytes += size
                largest = max(largest, size)
    shallow_maximum = max(2048, refinement_original_maximum)
    for key, entry in boundary.items():
        size, shallow = owned_bytes(entry[1])
        shallow_maximum = max(shallow_maximum, shallow)
        input_bytes += 1024+4*len(key)+size
        largest = max(largest, size)
    scan_bytes = (1 << 20)+2048*(owners+cells+len(boundary))+16*largest
    with R.OwnedWorkspace(budget, scan_bytes, category='heat-endpoint-inventory-metadata', cancelled=cancel):
        witness_bytes, witness_codec = _json_encoding_capacity(witness, budget)
        input_bytes += witness_codec+sys.getsizeof(rows)+sys.getsizeof(boundary)

        def shape(value):
            check()
            if type(value) in (Q, gmp.mpq):
                n, d = value.numerator, value.denominator
            elif type(value) is int:
                n, d = value, 1
            elif type(value) is float:
                n, d = value.as_integer_ratio()
            else:
                raise ValueError('Unsupported owned rational type')
            return EI.Shape(max(1, n.bit_length()), d.bit_length(), d.bit_count() == 1)

        zero = EI.Shape(1, 1, True)
        wall = [[zero, zero] for _ in range(cells)]
        op = {}
        max_bits = conversion_bits = conversion_part = 1
        tie_bits = tie_part = 0
        retained_endpoint_bytes = 0
        owned_retained = owned_endpoint_storage = 0
        bshape = {key: shape(entry[1]) for key, entry in boundary.items()}
        for row in rows:
            for key, pair in row['bounds'].items():
                check()
                kind, index = key
                bounds = tuple(map(shape, pair))
                endpoint_zero = tuple(value == 0 for value in pair)
                source_bounds = bounds
                unequal = pair[0] != pair[1]
                for s in bounds:
                    conversion_bits = max(conversion_bits, s.numerator+s.denominator)
                    conversion_part = max(conversion_part, s.numerator, s.denominator)
                    if unequal:
                        tie_bits = max(tie_bits, s.numerator+s.denominator)
                        tie_part = max(tie_part, s.numerator, s.denominator)
                for owner, sign in row['owners']:
                    if kind == 'cell':
                        op_key = (owner, index)
                        target = op.get(op_key)
                        if target is None:
                            target = op[op_key] = [zero, zero]
                        zero_incoming = endpoint_zero
                    elif kind in ('wall', 'power') and index in bshape:
                        if owned:
                            check()
                            check()
                        else:
                            source_bounds = tuple(map(shape, pair))
                        factor = bshape[index]
                        products = tuple(EI.multiply_shape(s, factor) for s in source_bounds)
                        factor_zero = boundary[index][1] == 0
                        zero_incoming = tuple(factor_zero or item for item in endpoint_zero)
                        for shape_in, is_zero in zip(source_bounds, zero_incoming, strict=True):
                            if is_zero:
                                max_bits = max(max_bits, 4*(shape_in.numerator+shape_in.denominator
                                    +factor.numerator+factor.denominator))
                        bounds = tuple(zero if flag else product for product, flag in zip(products, zero_incoming, strict=True))
                        if boundary[index][1] < 0:
                            bounds = tuple(reversed(bounds))
                            zero_incoming = tuple(reversed(zero_incoming))
                        target = wall[owner]
                    else:
                        raise ValueError('Complete declared physical observations required')
                    incoming = bounds if sign == 1 else tuple(reversed(bounds))
                    known_zero = zero_incoming if sign == 1 else tuple(reversed(zero_incoming))
                    for j in (0, 1):
                        if known_zero[j]:
                            continue
                        a, b = target[j], incoming[j]
                        result = EI.add_shape(a, b)
                        max_bits = max(max_bits, 4*(a.numerator+a.denominator+b.numerator+b.denominator))
                        conversion_bits = max(conversion_bits, result.numerator+result.denominator)
                        conversion_part = max(conversion_part, result.numerator, result.denominator)
                        target[j] = result
                if owned and not (all(value == 0 for value in pair)
                                  or kind != 'cell' and boundary[index][1] == 0):
                    owned_retained += len(row['owners'])
                    for value, s in zip(pair, source_bounds, strict=True):
                        if kind != 'cell':
                            s = zero if value == 0 else EI.multiply_shape(s, bshape[index])
                        owned_endpoint_storage += len(row['owners'])*max(
                            R.native_slot_allowance(R.RationalShape(s.numerator, s.denominator)), sys.getsizeof(value))
        for pair in chain(op.values(), wall):
            for s in pair:
                retained_endpoint_bytes += R.native_slot_allowance(R.RationalShape(s.numerator, s.denominator))
                tie_bits = max(tie_bits, s.numerator+s.denominator)
                tie_part = max(tie_part, s.numerator, s.denominator)
        growth = ROUND._derived_conversion_growth(conversion_bits, conversion_part,
            tie_part_bits=tie_bits, tie_maximum_part_bits=tie_part)
        scalar = R.native_workspace_allowance(max(max_bits, growth.exact_scalar_expression_bits), 64)
        decimal = growth.python_conversion_bytes
        containers = 2048*(weights+owners+cells+len(rows)+len(boundary)+1)
        codec = 2*witness_codec+4*witness_bytes
        result = (4096+2048*(2*len(rows)+cells+len(boundary))
                  +1024*(weights+len(op)+cells)+2*witness_bytes)
        work = scalar+decimal+containers+retained_endpoint_bytes+codec+scan_bytes
        inventory = EA.DiagnosticInventory(max(1, input_bytes), work, result,
            'Derived per-coefficient exact growth with proved-zero results after operand scratch; '
            'fast converter and adjacent-tie scalar widths derived, no arithmetic changed; not allocator/RSS or whole-method admission.')
        inventory.total()
        check()
        return EI.InventoryPlan(inventory, (('exact_accumulators', retained_endpoint_bytes),
            ('native_scalar_work', scalar), ('decimal_conversion', decimal), ('containers', containers),
            ('metadata_scan', scan_bytes), ('codec', codec)), len(op)+cells, conversion_bits, growth,
            contribution_count=owners, shallow_maximum=shallow_maximum,
            refinement_original_maximum=refinement_original_maximum,
            refinement_original_eligible=refinement_original_eligible,
            owned_retained_count=owned_retained, owned_endpoint_storage=owned_endpoint_storage)


class EndpointInventoryTests(unittest.TestCase):
    def test_derive_and_owned_exact_parity(self):
        v_shared = G.mpq(3, 8)
        rows = [
            {
                'face_id': 'f0',
                'owners': ((0, 1), (1, -1)),
                'ordered_keys': (('cell', 0), ('cell', 1)),
                'bounds': {
                    ('cell', 0): (v_shared, v_shared),
                    ('cell', 1): (Q(-5, 7), Q(-5, 7)+Q(1, 1024)),
                },
            },
            {
                'face_id': 'f1',
                'owners': ((1, 1),),
                'ordered_keys': (('wall', 'w0'), ('power', 'p0'), ('wall', 'wz')),
                'bounds': {
                    ('wall', 'w0'): (G.mpq(0), G.mpq(1, 3)),
                    ('power', 'p0'): (0.5, 0.75),
                    ('wall', 'wz'): (2, 2),
                },
            },
            {
                'face_id': 'f2',
                'owners': ((2, -1), (0, 1)),
                'ordered_keys': (('wall', 'wn'), ('cell', 2)),
                'bounds': {
                    ('wall', 'wn'): (G.mpq(-11, 3), G.mpq(0)),
                    ('cell', 2): (0, 0),
                },
            },
        ]
        boundary = {'w0': ('temperature', Q(5, 3)), 'p0': ('power', G.mpq(-7, 4)),
                    'wz': ('temperature', 0), 'wn': ('temperature', -4)}
        witness = {'source': 'wave3a-test'}

        for owned in (False, True):
            for cancel in (None, lambda: False):
                b_got, b_want = WorkBudget(1 << 24), WorkBudget(1 << 24)
                got = EI._derive(rows, 3, boundary, witness=witness, budget=b_got, cancel=cancel, owned=owned)
                want = _ref_endpoint_derive(rows, 3, boundary, witness=witness, budget=b_want, cancel=cancel, owned=owned)
                self.assertEqual(got, want)
                self.assertEqual((b_got.reserved_bytes, b_got.peak_reserved_bytes),
                                 (b_want.reserved_bytes, b_want.peak_reserved_bytes))

        # Policy validation runs once before loop when cancel is None (plus once in native_workspace_allowance).
        with mock.patch.object(R, '_installed_policy', wraps=R._installed_policy) as spy:
            EI.derive(rows, 3, boundary, witness=witness, budget=WorkBudget(1 << 24))
            self.assertEqual(spy.call_count, 2)

        # Cancellation mid-loop raises CancelledError.
        calls = [0]
        def cancel_soon():
            calls[0] += 1
            return calls[0] > 8
        with self.assertRaises(CancelledError):
            EI._derive_owned(rows, 3, boundary, witness=witness, budget=WorkBudget(1 << 24), cancel=cancel_soon)


def _ref_moment_plan(face, metadata_bytes, ar):
    def vector(raw):
        return tuple(ar.retain(PMI._hex_shape(pair)) for pair in raw)

    def sub(a, b):
        return tuple(ar.op('subtract', x, y) for x, y in zip(a, b, strict=True))

    def cross(a, b):
        return tuple(ar.op('subtract', ar.op('multiply', a[i], b[j]),
                           ar.op('multiply', a[j], b[i])) for i, j in ((1, 2), (2, 0), (0, 1)))

    def dot(a, b):
        return ar.total(ar.op('multiply', x, y) for x, y in zip(a, b, strict=True))

    two, twelve = (ar.q(value) for value in (2, 12))
    points = [vector(p) for p in face['vertices_m']]
    centre, normal = vector(face['centroid_m']), vector(face['area_vector_m2'])
    count = len(points)
    square = dot(normal, normal)
    shifted = [sub(p, centre) for p in points]
    fan = [(shifted[0], a, b) for a, b in zip(shifted[1:-1], shifted[2:], strict=True)]
    areas = [tuple(ar.op('divide', v, two) for v in cross(sub(b, a), sub(c, a))) for a, b, c in fan]
    for j in range(3):
        ar.total(v[j] for v in areas)
    weights = [ar.op('divide', ar.op('multiply', PMI.ONE, dot(a, normal)), square) for a in areas]
    output = []
    for i in range(3):
        row = []
        for j in range(3):
            terms = []
            for w, tri in zip(weights, fan, strict=True):
                diagonal = ar.total(ar.op('multiply', v[i], v[j]) for v in tri)
                product = ar.op('multiply', ar.total(v[i] for v in tri), ar.total(v[j] for v in tri))
                terms.append(ar.op('divide', ar.op('multiply', w, ar.op('add', diagonal, product)), twelve))
            shape = ar.total(terms)
            row.append((shape.numerator, shape.denominator))
        output.append(tuple(row))
    components = (('all_generated_exact_scalars', ar.generated_bytes),
        ('polygon_containers_and_validation', L.CONTAINER_UNIT*(80*count+128)),
        ('maximum_expression_workspace', ar.scalar_work(rational_slots=32)),
        ('owned_result_and_plan', L.CONTAINER_UNIT*128+sum(ar.slot(EAI.Shape(nb, db, False))
             for row in output for nb, db in row)))
    plan = PMI.MomentPlan(metadata_bytes, components, count, ar.operations, tuple(output), ar.expression_bits)
    plan.total_bytes
    return plan


def _encode_vec(vec):
    return [[Q(v).numerator.digits(16) if isinstance(v, G.mpq) else hex(Q(v).numerator)[2:] if Q(v).numerator >= 0 else '-'+hex(-Q(v).numerator)[2:],
             hex(Q(v).denominator)[2:]] for v in vec]


def _make_polygon_face(n_verts, seed=1):
    rng = random.Random(seed)
    verts = []
    for k in range(n_verts):
        # Simple 2D polygon in z=1 plane with varying rational widths.
        denom = rng.choice([1, 3, 5, 7, 16, 65537])
        verts.append((Q(k*k+1, denom), Q((k % 3)*5-2, denom+2), Q(1, 2)))
    p0 = verts[0]
    area = [Q(0), Q(0), Q(0)]
    for a, b in zip(verts[1:-1], verts[2:], strict=True):
        ax, ay, az = a[0]-p0[0], a[1]-p0[1], a[2]-p0[2]
        bx, by, bz = b[0]-p0[0], b[1]-p0[1], b[2]-p0[2]
        area[0] += (ay*bz-az*by)/2
        area[1] += (az*bx-ax*bz)/2
        area[2] += (ax*by-ay*bx)/2
    centroid = tuple(sum((v[j] for v in verts), Q(0))/n_verts for j in range(3))
    def enc_pt(pt):
        return [[format(q.numerator, 'x'), format(q.denominator, 'x')] for q in pt]
    return {
        'vertices_m': [enc_pt(v) for v in verts],
        'centroid_m': enc_pt(centroid),
        'area_vector_m2': enc_pt(area),
    }


class PolygonMomentInventoryTests(unittest.TestCase):
    def test_plan_and_second_moment_parity(self):
        for n_verts in (3, 4, 5, 7):
            face = _make_polygon_face(n_verts, seed=n_verts)
            meta = 262144+L.CONTAINER_UNIT*(100*n_verts+512)
            got = PMI._plan(face, meta, PMI._Growth(G, R, None))
            want = _ref_moment_plan(face, meta, PMI._Growth(G, R, None))
            self.assertEqual(got, want)
            self.assertEqual((got.total_bytes, got.retained_bytes), (want.total_bytes, want.retained_bytes))

        face = _make_polygon_face(6, seed=6)
        with mock.patch.object(R, '_installed_policy', wraps=R._installed_policy) as spy:
            PMI._plan(face, 262144, PMI._Growth(G, R, None))
            # Once upfront in _plan + twice inside ar.scalar_work (native_workspace_allowance + slot).
            self.assertEqual(spy.call_count, 3)

        # Full second_moment + WorkBudget resize parity & cleanup.
        budget = WorkBudget(1 << 28)
        resizes = []
        orig_resize = R.OwnedWorkspace.resize_before_allocation_or_after_drop
        def rec_resize(ws, count):
            resizes.append((ws.lease.category, count))
            return orig_resize(ws, count)
        with mock.patch.object(R.OwnedWorkspace, 'resize_before_allocation_or_after_drop', rec_resize):
            owned = PMI.second_moment(face, budget=budget)
        try:
            self.assertEqual(len(owned.value['moment']), 3)
            plan = owned.value['inventory']
            self.assertIn(('heat-polygon-moment-inventory', plan.total_bytes), resizes)
            self.assertIn(('heat-polygon-moment-inventory', plan.retained_bytes), resizes)
        finally:
            owned.close()
        self.assertEqual(budget.reserved_bytes, 0)

        # Cancellation inside _plan.
        ticks = [0]
        def cancel_mid():
            ticks[0] += 1
            return ticks[0] > 10
        with self.assertRaises(CancelledError):
            PMI._plan(face, 262144, PMI._Growth(G, R, cancel_mid))


class SharedShapePrimitivesTests(unittest.TestCase):
    def test_promoted_shape_op_and_slot_primitives_match_wrappers(self):
        samples = [G.mpq(0), G.mpq(-7, 8), Q(5, 12), 19, 0.375]
        ar = L.RationalGrowth(G, R, None)
        for v in samples:
            t = EAI.shape_tuple(v, G.mpq)
            s_eai = EAI.Shape(*t)
            self.assertEqual(ar.q(v), s_eai)
        with self.assertRaisesRegex(ValueError, 'Unsupported owned rational type'):
            EAI.shape_tuple('bad', G.mpq)
        with self.assertRaisesRegex(ValueError, 'Exact owned rational or finite Decimal required'):
            ar.q('bad')

        pairs = [
            ((1, 1, True), (3, 4, True)),
            ((10, 5, True), (7, 9, False)),
            ((0, 1, True), (8, 3, False)),
        ]
        for a_t, b_t in pairs:
            sa, sb = EAI.Shape(*a_t), EAI.Shape(*b_t)
            ea, eb = EI.Shape(*a_t), EI.Shape(*b_t)
            self.assertEqual(EAI.Shape(*EAI.add_shape_raw(*a_t, *b_t)), EAI.add_shape(sa, sb))
            self.assertEqual(EI.Shape(*EAI.add_shape_raw(*a_t, *b_t)), EI.add_shape(ea, eb))
            self.assertEqual(EAI.Shape(*EAI.multiply_shape_raw(*a_t, *b_t)), EAI.multiply_shape(sa, sb))
            self.assertEqual(EI.Shape(*EAI.multiply_shape_raw(*a_t, *b_t)), EI.multiply_shape(ea, eb))
            for op_name in ('add', 'subtract', 'multiply', 'divide'):
                got_t, got_bits = L.op_raw(op_name, a_t, b_t)
                ar_cmp = L.RationalGrowth(G, R, None)
                want_s = ar_cmp.op(op_name, sa, sb)
                self.assertEqual(got_t, (want_s.numerator, want_s.denominator, want_s.dyadic))
                self.assertEqual(max(1, got_bits), ar_cmp.expression_bits)
            if a_t[2]:
                got_d, _ = L.op_raw('divide', a_t, b_t, divisor_power_two=True)
                want_d = L.RationalGrowth(G, R, None).op('divide', sa, sb, divisor_power_two=True)
                self.assertEqual(got_d, (want_d.numerator, want_d.denominator, want_d.dyadic))
            self.assertEqual(R.native_slot_bytes(a_t[0], a_t[1]),
                             R.native_slot_allowance(R.RationalShape(a_t[0], a_t[1])))
            self.assertEqual(L.slot_bytes(a_t[0], a_t[1]), ar.slot(sa))
            self.assertEqual(L.slot_bytes(a_t[0], a_t[1], R.native_slot_bytes), ar.slot(sa))
        with self.assertRaisesRegex(ValueError, 'operation must be add, subtract, multiply or divide'):
            L.op_raw('power', (1, 1, True), (1, 1, True))


class SupportBasisTests(unittest.TestCase):
    def test_basis_point_and_flux_exact_match_and_budget_cleanup(self):
        centre = (Q(1, 4), Q(-1, 2), Q(3, 8))
        samples = [
            (Q(3, 4), Q(0), Q(1)),
            (Q(-1, 2), Q(1, 4), Q(-1, 8)),
            (Q(2, 3), Q(-3, 5), Q(5, 7)),
        ]
        budget = WorkBudget(1 << 26)
        owner = SBR.basis(centre, samples, budget=budget)
        try:
            b = owner.value
            self.assertEqual(b._scale_sq, b.scale*b.scale)
            origin, scale = FK.dyadic_frame(centre, samples)
            self.assertEqual((b.origin, b.scale), (origin, scale))

            for pt in samples + [(Q(0), Q(0), Q(0)), (Q(1, 7), Q(-2, 9), Q(4, 11))]:
                got_pt = b.point(pt)
                want_pt = FK.point_basis(pt, origin, scale)
                self.assertEqual(got_pt, want_pt)
                self.assertTrue(all(type(v) is G.mpq for v in got_pt))

            normal = (Q(3, 5), Q(-4, 7), Q(2, 9))
            moment = [
                [Q(1, 12), Q(-1, 24), Q(1, 36)],
                [Q(-1, 24), Q(5, 48), Q(1, 18)],
                [Q(1, 36), Q(1, 18), Q(7, 60)],
            ]
            for conductivity in (Q(1), Q(5, 3), G.mpq(11, 7)):
                got_flux = b.flux(samples[2], normal, moment, conductivity)
                want_flux = FK.integrated_flux_basis(samples[2], normal, moment, origin, scale, conductivity)
                self.assertEqual(got_flux, want_flux)
                self.assertTrue(all(type(v) is G.mpq for v in got_flux))
        finally:
            owner.close()
        self.assertEqual(budget.reserved_bytes, 0)

        # Cancellation mid-flux raises CancelledError and unwinds budget.
        calls = [0]
        def cancel_soon():
            calls[0] += 1
            return calls[0] > 40
        b_cancel = WorkBudget(1 << 26)
        with self.assertRaises(CancelledError):
            with SBR.basis(centre, samples, budget=b_cancel, cancelled=cancel_soon) as own:
                own.value.flux(samples[0], (1, 1, 1), moment, 1)
        self.assertEqual(b_cancel.reserved_bytes, 0)


class CertificationResourcesScreenPlanTests(unittest.TestCase):
    def test_screen_plan_skips_multi_row_columns_and_matches_singleton_columns(self):
        # 1. All-multi-row columns: zero singleton work, shapes still valid for _shell_rank_precision_limit.
        dense_matrix = [
            [G.mpq(1), G.mpq(2, 3), G.mpq(-1, 5)],
            [G.mpq(4), G.mpq(-1, 7), G.mpq(3, 11)],
            [G.mpq(0), G.mpq(5, 2), G.mpq(7, 13)],
        ]
        rhs = [G.mpq(1, 2), G.mpq(3, 4), G.mpq(5, 6)]
        conv = [G.mpq(1), G.mpq(2), G.mpq(3)]
        plan, support = CERT_RES.screen_plan(
            dense_matrix, rhs, conv, G.mpq(1, 9), G, R, None,
            _with_support=True, _shell_rank_limited=True,
        )
        self.assertEqual(support, [-1, -1, -1])
        comps = dict(plan.components)
        self.assertEqual(comps['exact_values_and_generations'], 0)
        self.assertEqual(comps['encoded_witnesses'], 0)
        self.assertIn('shell_rank_precision_limit', dict(plan.counts))

        # 2. Mixed matrix: col 0 singleton (row 1), col 1 zero, col 2 multi-row (rows 0 and 2).
        mixed = [
            [G.mpq(0), G.mpq(0), G.mpq(2, 5)],
            [G.mpq(7, 3), G.mpq(0), G.mpq(0)],
            [G.mpq(0), G.mpq(0), G.mpq(-3, 4)],
        ]
        rhs_mix = [G.mpq(1, 2), G.mpq(0), G.mpq(5, 6)]
        plan_mix, sup_mix = CERT_RES.screen_plan(
            mixed, rhs_mix, conv, G.mpq(1, 9), G, R, None,
            _with_support=True, _shell_rank_limited=True,
        )
        self.assertEqual(sup_mix, [1, None, -1])
        self.assertNotIn('shell_rank_precision_limit', dict(plan_mix.counts))  # None in support
        forced = K.forced_coefficients(mixed, rhs_mix, _support=list(sup_mix))
        self.assertEqual(forced, {1: rhs_mix[0]/mixed[1][0]})
        with self.assertRaises(K.InconsistentConstraints):
            K.forced_coefficients(mixed, rhs, _support=list(sup_mix))

        # Verify singleton-column-only calculation matches exact manual singleton formula.
        ar_manual = L.RationalGrowth(G, R, None)
        t_m = [ar_manual.q(v) for v in rhs_mix]
        f_m, j_m = [ar_manual.q(v) for v in conv], ar_manual.q(G.mpq(1, 9))
        s_m = [[ar_manual.q(v) for v in row] for row in mixed]
        v0 = ar_manual.op('divide', t_m[0], s_m[1][0])
        o0 = ar_manual.op('multiply', ar_manual.op('add', v0, j_m), f_m[1])
        v0, o0 = ar_manual.choice([v0]), ar_manual.choice([o0])
        want_slots = 8*(ar_manual.slot(v0)+ar_manual.slot(o0))
        want_codec = sum(
            3*R.hex_buffers_allowance(R.RationalShape(sh.numerator, sh.denominator), ascii_copies=2, utf8_copies=0)
            for sh in (ar_manual.choice([row[0] for row in s_m]), t_m[0], v0)
        )
        self.assertEqual(dict(plan_mix.components)['exact_values_and_generations'], want_slots)
        self.assertEqual(dict(plan_mix.components)['encoded_witnesses'], want_codec)
        self.assertEqual(dict(plan_mix.components)['scalar_workspace'], ar_manual.scalar_work(rational_slots=32))

        # 3. End-to-end assess_weights consumes screen_plan within budget cleanly.
        budget = WorkBudget(1 << 24)
        keys = [('cell', 0), ('cell', 1), ('cell', 2)]
        with K.assess_weights(dense_matrix, rhs, keys, tuple(keys[:2]), G.mpq(1, 9), conv, budget=budget) as out:
            self.assertEqual(out.value['status'], 'CERTIFIED')
        self.assertEqual(budget.reserved_bytes, 0)


if __name__ == '__main__':
    unittest.main()
