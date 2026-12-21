"""#68 Wave 3B: regression and adversarial checks for budgets.py and exact_gmp.py."""
from fractions import Fraction as Q
import gc
from types import SimpleNamespace
import unittest
from unittest import mock
import weakref

from atlas_shared.execution import budgets as B
from atlas_shared.execution.budgets import (
    MemoryLimitError,
    PredicateWorkLimitError,
    WorkBudget,
    _GrowingLease,
    _GrowingPredicateLease,
    reserve_budgets,
)
from atlas_tectonics._exact_runtime import BACKEND
from atlas_tectonics._private.integration.geometry import partition_routing_patch as PRP
from atlas_tectonics.integration.geometry import differential_geometry as DG
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import volume_bounds as VB


class _FaultyDict(dict):
    """Dict subclass that fails on the Nth __setitem__ to test mid-add rollback."""

    def __init__(self, fail_on, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._fail_on = fail_on
        self._writes = 0

    def __setitem__(self, key, value):
        self._writes += 1
        if self._writes == self._fail_on:
            raise MemoryError("synthetic dict growth failure")
        super().__setitem__(key, value)


class _BadCount:
    """Numeric stand-in whose __radd__ raises on the second addition."""

    def __init__(self, value, fail_on=2):
        self.value = value
        self.fail_on = fail_on
        self.calls = 0

    def __gt__(self, other):
        return self.value > other

    def __radd__(self, other):
        self.calls += 1
        if self.calls == self.fail_on:
            raise ArithmeticError("synthetic addition failure")
        return other + self.value

    def __rsub__(self, other):
        return other - self.value


class BudgetsWave3BTests(unittest.TestCase):
    def test_growing_lease_rollback_on_memory_limit_new_and_existing_keys(self):
        budget = WorkBudget(200)
        with _GrowingLease(budget) as lease:
            lease.add(80, category="alpha")
            self.assertEqual(budget.reserved_bytes, 80)
            self.assertEqual(lease.charges, {(budget, "alpha"): 80})

            # Incrementing an existing key that exceeds budget leaves old charge intact.
            with self.assertRaises(MemoryLimitError):
                lease.add(150, category="alpha")
            self.assertEqual(budget.reserved_bytes, 80)
            self.assertEqual(lease.charges, {(budget, "alpha"): 80})
            self.assertEqual(budget.statistics()["categories"], {"alpha": 80})

            # Adding a brand-new key that exceeds budget does not insert into lease.charges.
            with self.assertRaises(MemoryLimitError):
                lease.add(150, category="beta")
            self.assertEqual(budget.reserved_bytes, 80)
            self.assertEqual(lease.charges, {(budget, "alpha"): 80})
            self.assertNotIn((budget, "beta"), lease.charges)

            # A valid new key still succeeds afterward.
            lease.add(40, category="beta")
            self.assertEqual(budget.reserved_bytes, 120)
        self.assertEqual(budget.reserved_bytes, 0)
        self.assertEqual(budget.statistics()["categories"], {"alpha": 0, "beta": 0})
        self.assertEqual(budget.statistics()["refusals"], 2)

    def test_growing_lease_multi_budget_ancestor_rollback_on_limit_and_partial_write(self):
        grandparent = WorkBudget(500)
        parent = WorkBudget(300, parent=grandparent)
        child_a = WorkBudget(250, parent=parent)
        child_b = WorkBudget(120, parent=parent)

        with _GrowingLease(child_a, child_b) as lease:
            lease.add(50, category="shared")
            self.assertEqual(
                [b.reserved_bytes for b in (grandparent, parent, child_a, child_b)],
                [50, 50, 50, 50],
            )
            # Refusal on child_b leaves all four budgets and lease.charges unchanged.
            with self.assertRaises(MemoryLimitError):
                lease.add(80, category="shared")
            self.assertEqual(
                [b.reserved_bytes for b in (grandparent, parent, child_a, child_b)],
                [50, 50, 50, 50],
            )
            self.assertEqual(len(lease.charges), 4)
            self.assertTrue(all(v == 50 for v in lease.charges.values()))

            # Inject a mid-update failure on the 2nd dict write while incrementing existing keys.
            lease.charges = _FaultyDict(2, lease.charges)
            with self.assertRaises(MemoryError):
                lease.add(30, category="shared")
            self.assertEqual(
                [b.reserved_bytes for b in (grandparent, parent, child_a, child_b)],
                [50, 50, 50, 50],
            )
            self.assertTrue(all(v == 50 for v in lease.charges.values()))

            # Inject a mid-update failure on the 2nd dict write while adding brand-new keys.
            lease.charges = _FaultyDict(2, lease.charges)
            with self.assertRaises(MemoryError):
                lease.add(20, category="fresh")
            self.assertEqual(
                [b.reserved_bytes for b in (grandparent, parent, child_a, child_b)],
                [50, 50, 50, 50],
            )
            self.assertFalse(any(label == "fresh" for _, label in lease.charges))

            # Invalid non-numeric count fails inside _admit_budgets without mutating any ledger.
            with self.assertRaises(TypeError):
                lease.add("bad", category="shared")
            self.assertEqual(
                [b.reserved_bytes for b in (grandparent, parent, child_a, child_b)],
                [50, 50, 50, 50],
            )

            # Inject an arithmetic failure inside _GrowingLease.add after _admit_budgets (4 nodes * 2 adds = 8).
            bad = _BadCount(10, fail_on=10)
            with self.assertRaises(ArithmeticError):
                lease.add(bad, category="shared")
            self.assertEqual(
                [b.reserved_bytes for b in (grandparent, parent, child_a, child_b)],
                [50, 50, 50, 50],
            )
        self.assertEqual([b.reserved_bytes for b in (grandparent, parent, child_a, child_b)], [0, 0, 0, 0])

    def test_growing_lease_single_node_internal_write_failure_and_predicate_lease(self):
        budget = WorkBudget(200, max_predicate_work_units=100)
        with _GrowingLease(budget) as lease:
            lease.charges = _FaultyDict(1)
            with self.assertRaises(MemoryError):
                lease.add(25, category="only")
            self.assertEqual(budget.reserved_bytes, 0)
            self.assertEqual(lease.charges, {})

        with _GrowingPredicateLease(budget) as pred:
            pred.add(60, category="pred-cat")
            with self.assertRaises(PredicateWorkLimitError) as caught:
                pred.add(50, category="pred-cat")
            self.assertEqual(caught.exception.requested_units, 50)
            self.assertEqual(caught.exception.category, "pred-cat")
            self.assertEqual(budget.statistics()["predicate_work"]["reserved_units"], 60)
        self.assertEqual(budget.statistics()["predicate_work"]["reserved_units"], 0)

    def test_reserve_budgets_lifecycle_unwind_scope_and_guard_charges(self):
        root = WorkBudget(1000)
        child = WorkBudget(500, parent=root)

        # Calling reserve() does not admit until __enter__().
        guard = root.reserve(100, category="deferred")
        self.assertEqual(root.reserved_bytes, 0)
        self.assertIsNone(PRP._guard_charges(guard))
        # Exiting before __enter__() is a safe no-op.
        self.assertFalse(guard.__exit__(None, None, None))
        self.assertEqual(root.reserved_bytes, 0)

        guard.__enter__()
        self.assertEqual(root.reserved_bytes, 100)
        self.assertEqual(PRP._guard_charges(guard), [(root, "deferred", 100)])
        self.assertFalse(guard.__exit__(None, None, None))
        self.assertIsNone(PRP._guard_charges(guard))
        self.assertEqual(root.reserved_bytes, 0)
        # Double __exit__() is harmless.
        self.assertFalse(guard.__exit__(None, None, None))

        # Duplicate single-budget arguments charge once via single-node fast path.
        with reserve_budgets(75, root, root, category="dup"):
            self.assertEqual(root.reserved_bytes, 75)
        self.assertEqual(root.reserved_bytes, 0)

        # Exception inside with-block releases all ancestors and propagates original error.
        with self.assertRaisesRegex(RuntimeError, "boom"):
            with reserve_budgets(80, child, root, category="unwind"):
                self.assertEqual((child.reserved_bytes, root.reserved_bytes), (80, 80))
                raise RuntimeError("boom")
        self.assertEqual((child.reserved_bytes, root.reserved_bytes), (0, 0))

        # _scope redirect to a parented budget retains full ancestor locking.
        class _Scope:
            def admit(self, budget, count, category):
                return child

        scoped = WorkBudget(100)
        scoped._scope = _Scope()
        with reserve_budgets(60, scoped, category="scoped"):
            self.assertEqual((scoped.reserved_bytes, child.reserved_bytes, root.reserved_bytes), (0, 60, 60))
        self.assertEqual((child.reserved_bytes, root.reserved_bytes), (0, 0))

        # Finalizer release via weakref works without deadlocking.
        class _Holder:
            pass

        holder = _Holder()
        fin_guard = root.reserve(64, category="fin")
        fin_guard.__enter__()
        weakref.finalize(holder, fin_guard.__exit__, None, None, None)
        del holder
        gc.collect()
        self.assertEqual(root.reserved_bytes, 0)

    def test_zero_and_category_overflow_peaks_match_contract(self):
        budget = WorkBudget(1024)
        for i in range(65):
            with budget.reserve(0 if i == 0 else 1, category=f"c{i}"):
                pass
        stats = budget.statistics()
        self.assertEqual(len(stats["categories"]), 64)
        self.assertIn("c0", stats["category_peaks"])
        self.assertEqual(stats["category_peaks"]["c0"], 0)
        self.assertEqual(stats["categories"]["other"], 0)
        self.assertEqual(stats["category_peaks"]["other"], 1)

    def test_release_settles_pending_returned_and_ticket_returns(self):
        budget = WorkBudget(1000)
        c1 = B._admit_budgets(100, budget, category="q")
        c2 = B._admit_budgets(200, budget, category="t")
        ticket = B._ReturnTicket(c2)
        B._release(c2, 50, _ticket=ticket)
        self.assertEqual(budget.reserved_bytes, 250)

        # Simulate a pending _returned entry and _ticket_returns entry before single-node _release.
        c3 = B._admit_budgets(40, budget, category="q")
        budget._returned.append((40, "q"))
        B._release(c2, 200, _ticket=ticket)
        self.assertEqual(budget.reserved_bytes, 100)

        # Next single-node _release sees nothing stale and leaves exact zero.
        B._release(c1, 100)
        self.assertEqual(budget.reserved_bytes, 0)
        self.assertEqual(budget.statistics()["categories"], {"q": 0, "t": 0})
        # Also exercise queued _returned drained inside single-node _release when lock is free.
        c4 = B._admit_budgets(30, budget, category="q")
        c5 = B._admit_budgets(70, budget, category="q")
        with budget._lock:
            B._release(c4, 30)
            self.assertEqual(len(budget._returned), 1)
        B._release(c5, 70)
        self.assertEqual(budget.reserved_bytes, 0)
        del c3

        # Interrupted _settle leaving _return_active must settle before single-node _release subtracts.
        c6 = B._admit_budgets(100, budget, category="q")
        c7 = B._admit_budgets(200, budget, category="t")
        tkt = B._ReturnTicket(c7)
        entry = tkt.entries[0]
        entry.returned = 200
        budget._return_draining = {entry: None}
        budget._return_active = (entry, 200, 100, 0)
        B._release(c6, 100)
        self.assertEqual(budget.reserved_bytes, 0)
        self.assertEqual(budget.statistics()["categories"], {"q": 0, "t": 0})

    def test_reserve_budgets_refuses_double_enter_nested_and_sequential(self):
        root = WorkBudget(500)
        child = WorkBudget(300, parent=root)

        # Nested re-entry inside outer with-block raises RuntimeError and keeps outer charge until outer exit.
        nested_guard = root.reserve(100, category="nested")
        with nested_guard:
            self.assertEqual(root.reserved_bytes, 100)
            with self.assertRaisesRegex(RuntimeError, "entered twice"):
                with nested_guard:
                    self.fail("nested __enter__ must raise RuntimeError")
            self.assertEqual(root.reserved_bytes, 100)
        self.assertEqual(root.reserved_bytes, 0)
        self.assertIsNone(PRP._guard_charges(nested_guard))
        self.assertEqual(root.statistics()["categories"], {"nested": 0})

        # Uncaught RuntimeError on nested re-entry unwinds outer with-block with zero leak.
        unwind_guard = root.reserve(120, category="nested-unwind")
        with self.assertRaisesRegex(RuntimeError, "entered twice"):
            with unwind_guard:
                with unwind_guard:
                    pass
        self.assertEqual(root.reserved_bytes, 0)

        # Sequential second entry on a finished single-budget guard raises RuntimeError with zero charge.
        seq_guard = root.reserve(50, category="seq")
        with seq_guard:
            self.assertEqual(root.reserved_bytes, 50)
        self.assertEqual(root.reserved_bytes, 0)
        with self.assertRaisesRegex(RuntimeError, "entered twice"):
            with seq_guard:
                self.fail("sequential re-enter must raise RuntimeError")
        self.assertEqual(root.reserved_bytes, 0)

        # Sequential second entry on a multi-budget guard raises RuntimeError and leaves ancestors at zero.
        multi_guard = reserve_budgets(40, child, root, category="multi-seq")
        with multi_guard:
            self.assertEqual((child.reserved_bytes, root.reserved_bytes), (40, 40))
        with self.assertRaisesRegex(RuntimeError, "entered twice"):
            with multi_guard:
                pass
        self.assertEqual((child.reserved_bytes, root.reserved_bytes), (0, 0))

        # Failed first __enter__ (MemoryLimitError) still marks the guard single-shot.
        tight = WorkBudget(20)
        failed_guard = tight.reserve(100, category="fail-first")
        with self.assertRaises(MemoryLimitError):
            with failed_guard:
                pass
        with self.assertRaisesRegex(RuntimeError, "entered twice"):
            with failed_guard:
                pass
        self.assertEqual(tight.reserved_bytes, 0)

    def test_reserve_budgets_decorator_fresh_reservation_per_call(self):
        root = WorkBudget(200)
        child = WorkBudget(100, parent=root)
        seen = []

        @root.reserve(20, category="dec")
        def work(value, *, fail=False):
            """Decorated worker."""
            seen.append(root.reserved_bytes)
            if fail:
                raise ValueError("dec boom")
            return value * 2

        self.assertEqual(work.__name__, "work")
        self.assertEqual(work.__doc__, "Decorated worker.")
        self.assertTrue(hasattr(work, "__wrapped__"))

        self.assertEqual(work(3), 6)
        self.assertEqual(root.reserved_bytes, 0)
        self.assertEqual(work(4), 8)
        self.assertEqual(root.reserved_bytes, 0)
        self.assertEqual(seen, [20, 20])

        with self.assertRaisesRegex(ValueError, "dec boom"):
            work(5, fail=True)
        self.assertEqual(root.reserved_bytes, 0)
        self.assertEqual(seen, [20, 20, 20])
        self.assertEqual(root.statistics()["categories"], {"dec": 0})

        # Recursive decorated calls each admit a fresh reservation and unwind cleanly.
        depths = []

        @root.reserve(20, category="dec-rec")
        def recurse(n):
            depths.append(root.reserved_bytes)
            return 0 if n == 0 else recurse(n - 1)

        recurse(2)
        self.assertEqual(depths, [20, 40, 60])
        self.assertEqual(root.reserved_bytes, 0)

        # Multi-budget decorator via reserve_budgets and tight-budget refusal before body execution.
        entered_tight = False

        @reserve_budgets(25, child, root, category="dec-multi")
        def multi(fail=False):
            self.assertEqual((child.reserved_bytes, root.reserved_bytes), (25, 25))
            if fail:
                raise KeyError("multi fail")
            return "ok"

        self.assertEqual(multi(), "ok")
        self.assertEqual((child.reserved_bytes, root.reserved_bytes), (0, 0))
        with self.assertRaisesRegex(KeyError, "multi fail"):
            multi(fail=True)
        self.assertEqual((child.reserved_bytes, root.reserved_bytes), (0, 0))

        tight = WorkBudget(10)

        @tight.reserve(20, category="dec-tight")
        def blocked():
            nonlocal entered_tight
            entered_tight = True

        with self.assertRaises(MemoryLimitError):
            blocked()
        self.assertFalse(entered_tight)
        self.assertEqual(tight.reserved_bytes, 0)


@unittest.skipUnless(BACKEND == "gmpy2", "the GMP twin is not the selected backend")
class ExactGmpWave3BTests(unittest.TestCase):
    def setUp(self):
        from atlas_tectonics.integration.geometry import exact_gmp as EG
        self.EG = EG

    def test_untouched_faces(self):
        EG = self.EG
        half = Q(1, 2)
        unit = V.CartesianCell((0, 0, 0), (1, 1, 1))
        flat = V.CartesianCell((0, 0, 0), (0, 1, 1))
        singular = V.CartesianCell((0, 0, 0), (1, 1, 1), basis=((1, 0, 2), (0, 1, 0), (0, 0, 0)))
        along_y = (0, 1, 0, half)

        def compare(name, cell, planes):
            for split in (False, True):
                with self.subTest(case=name, split=split), VB._Arena(WorkBudget(1 << 26)) as ref, \
                        VB._Arena(WorkBudget(1 << 26)) as arena:
                    if cell is None:
                        # Only the coplanar triangle supplies cap vertices.
                        faces = tuple(tuple((Q(x), Q(y), Q(z)) for x, y in ((0, 0), (1, 0), (0, 1)))
                                      for z in (0, -1, 1))
                        settled = {p: EG._settle(tuple(EG.mpq(q) for q in p)) for p in VB._points(faces)}
                        native = tuple(tuple(settled[p][0] for p in face) for face in faces)
                        poly = EG._poly(native, {}, dict(settled.values()))
                        poly.clean = True
                    else:
                        faces = VB._box(cell)
                        poly = EG._owned_box(cell, arena)
                        if name == "unmarked":
                            poly = EG._poly(tuple(poly), poly.info, {})
                    for plane in planes:
                        row = tuple(map(Q, plane))
                        expected = VB._cut(faces, row, ref, split)
                        actual = EG._cut(poly, EG._plane(row), arena, split)
                        self.assertEqual(actual, expected)
                        for part, rings in zip(actual, expected, strict=True):
                            self.assertEqual(EG._exact(EG._volume(part, arena)), VB._volume(rings, ref))
                        faces, poly = expected[1], actual[1]

        compare("quad", unit, [(1, 0, 0, half), along_y])
        compare("vertex", unit, [(1, 1, 1, 1)])
        compare("edge", unit, [(1, 1, 0, 1)])
        compare("coplanar", None, [(0, 0, 1, 0)])
        for name, cell in (("flat", flat), ("unmarked", flat), ("singular", singular)):
            compare(name, cell, [along_y, (0, 1, 0, Q(1, 4))])

    def test_volume_fan_parity(self):
        EG = self.EG
        o = (Q(0), Q(0), Q(0))
        for width in (0, 1 << 1100):
            y, z, w = (Q(1, width+k) for k in (5, 7, 11))
            b, c, d, e = (Q(0), y, Q(0)), (Q(0), Q(0), z), (Q(1), y, Q(0)), (Q(0), Q(0), w)
            for da in (1, width+3):
                a = (Q(1, da), Q(0), Q(0))
                # The first two signed triangles cancel. A third must still contribute.
                for ring in ((a, b, c), (a, b, c, d), (a, b, c, d, e),
                             (a, o, b, c), (a, b, c, o, d, e)):
                    with self.subTest(bits=da.bit_length(), vertices=len(ring), second=ring[1]):
                        faces = ((o, b, c), ring)
                        with VB._Arena(WorkBudget(1 << 26)) as ref:
                            expected = VB._volume(faces, ref)
                        settled = {p: EG._settle(tuple(EG.mpq(q) for q in p)) for p in VB._points(faces)}
                        native = tuple(tuple(settled[p][0] for p in face) for face in faces)
                        poly = EG._poly(native, {}, dict(settled.values()))
                        with VB._Arena(WorkBudget(1 << 26)) as arena:
                            self.assertEqual(EG._exact(EG._volume(poly, arena)), expected)

    def test_work_failure_payload_locals_and_fallback_guard(self):
        EG = self.EG

        # 1. MemoryLimitError inside _work preserves bits, pairs, count, and category.
        tight = WorkBudget(128)
        try:
            with EG._work(1234, 5, tight, pairs=9):
                self.fail("expected MemoryLimitError")
        except MemoryLimitError as exc:
            payload = DG._wall_failure_payload({"id": "s"}, {"id": "q"}, tight, exc)
        self.assertEqual(payload["arithmetic_requests"], [{"input_bits": 1234, "pairs": 9}])
        self.assertEqual(len(payload["requested_reservations"]), 1)
        self.assertEqual(payload["requested_reservations"][0]["category"], "i03-physical-volume")
        self.assertEqual(tight.reserved_bytes, 0)

        # 2. VolumeError at CEILING_BITS preserves bits/pairs and releases admitted bytes.
        huge = WorkBudget(1 << 40)
        try:
            with EG._work(EG.CEILING_BITS + 1, 3, huge, pairs=4):
                self.fail("expected VolumeError")
        except V.VolumeError as exc:
            payload = DG._wall_failure_payload({"id": "s"}, {"id": "q"}, huge, exc)
        self.assertEqual(payload["arithmetic_requests"], [{"input_bits": EG.CEILING_BITS + 1, "pairs": 4}])
        self.assertEqual(huge.reserved_bytes, 0)

        # 3. Body exception inside with _work(...) releases admitted bytes.
        with self.assertRaisesRegex(KeyError, "inner"):
            with EG._work(64, 2, huge, pairs=1):
                self.assertGreater(huge.reserved_bytes, 0)
                raise KeyError("inner")
        self.assertEqual(huge.reserved_bytes, 0)

        # 4. Patched WorkBudget.reserve & custom resource fallback both honor ceiling exit.
        calls = []
        orig_reserve = WorkBudget.reserve

        def tracked_reserve(self_b, count, *, category="work"):
            calls.append((count, category))
            return orig_reserve(self_b, count, category=category)

        with mock.patch.object(WorkBudget, "reserve", tracked_reserve):
            with EG._work(16, 2, huge, pairs=0):
                self.assertGreater(huge.reserved_bytes, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(huge.reserved_bytes, 0)

        exits = []

        class _CustomGuard:
            def __enter__(self):
                return self

            def __exit__(self, kind, err, tb):
                exits.append(kind)
                return False

        custom_budget = SimpleNamespace(reserve=lambda count, category="work": _CustomGuard())
        with self.assertRaises(V.VolumeError):
            with EG._work(EG.CEILING_BITS + 1, 2, custom_budget, pairs=0):
                pass
        self.assertEqual(exits, [V.VolumeError])

    def test_cut_volume_and_side_parity_across_straddle_nonstraddle_and_degenerate(self):
        EG = self.EG
        unit = V.CartesianCell((-1, -1, -1), (1, 1, 1))
        reflected = V.CartesianCell(
            (Q(1, 3), Q(-1, 2), 0),
            (Q(4, 3), Q(1, 2), Q(3, 2)),
            origin_m=(Q(1, 5), Q(-1, 7), Q(2, 3)),
            basis=((0, 1, 0), (1, 0, 0), (0, 0, 1)),
        )
        # Wide plane (>= FILTER_PLANE_BITS = 1024) exercises _filtered_poly_side & _filtered_relation.
        wide_den = (1 << 1100) + 3
        plane_specs = [
            # Non-cutting planes
            (0, 0, 0, 1),
            (0, 0, 0, 0),
            (0, 0, 0, -1),
            # Strictly inside / outside (non-straddling)
            (1, 0, 0, 10),
            (1, 0, 0, -10),
            # Touching a single face / edge / vertex with na == 0
            (1, 0, 0, 1),
            (1, 0, 0, -1),
            (1, 1, 0, 2),
            (1, 1, 1, 3),
            (1, 1, 1, -3),
            # Straddling oblique cuts + cap generation
            (Q(1, 2), Q(2, 3), Q(-3, 5), Q(1, 7)),
            (Q(-2, 3), Q(1, 4), Q(5, 6), Q(-1, 3)),
            # Filtered-predicate bit width
            (Q(1, wide_den), Q(2, wide_den), Q(3, wide_den), Q(100, wide_den)),
            (Q(1, wide_den), Q(2, wide_den), Q(3, wide_den), Q(0)),
        ]

        for cell in (unit, reflected):
            for spec in plane_specs:
                with self.subTest(cell=cell.origin_m, spec=spec[:2] + (spec[3],)):
                    b_gmp = WorkBudget(1 << 36)
                    b_ref = WorkBudget(1 << 36)
                    with VB._Arena(b_gmp) as a_gmp, VB._Arena(b_ref) as a_ref:
                        poly_g = EG._owned_box(cell, a_gmp)
                        poly_r = VB._box(cell)
                        pl_g = EG._plane(spec)

                        self.assertEqual(
                            EG._all_beyond(pl_g, poly_g.points, resource=a_gmp.resource, poly=poly_g),
                            all(sum(spec[i]*p[i] for i in range(3)) >= spec[3] for p in VB._points(poly_r)),
                        )
                        self.assertEqual(
                            EG._all_within(pl_g, poly_g.points, resource=a_gmp.resource, poly=poly_g),
                            all(sum(spec[i]*p[i] for i in range(3)) <= spec[3] for p in VB._points(poly_r)),
                        )

                        out_g, in_g = EG._split(poly_g, pl_g, a_gmp)
                        out_r, in_r = VB._split(poly_r, spec, a_ref)
                        for hg, hr in ((out_g, out_r), (in_g, in_r)):
                            if not hr:
                                self.assertEqual(hg, ())
                                self.assertEqual(EG._volume(hg, a_gmp), 0)
                            else:
                                exact_faces = tuple(
                                    tuple(tuple(EG._exact(c) for c in pt) for pt in face)
                                    for face in hg
                                )
                                self.assertEqual(exact_faces, hr)
                                self.assertEqual(EG._exact(EG._volume(hg, a_gmp)), VB._volume(hr, a_ref))
                    self.assertEqual(b_gmp.reserved_bytes, 0)
                    self.assertEqual(b_ref.reserved_bytes, 0)

        # Empty polyhedron parity
        b_empty = WorkBudget(1 << 20)
        with VB._Arena(b_empty) as arena:
            self.assertEqual(EG._cut((), EG._plane((1, 0, 0, 0)), arena, True), ((), ()))
            self.assertEqual(EG._volume((), arena), 0)
        self.assertEqual(b_empty.reserved_bytes, 0)


if __name__ == "__main__":
    unittest.main()
