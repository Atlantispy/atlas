"""Endpoint passes of one-job supports still reach a first open, within one horizon of lookahead."""
from collections import deque
from fractions import Fraction as Q
import gc
import json
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

from atlas_shared.execution import budgets as R
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.integration.geometry import partition_adapter as PA
from atlas_tectonics._private.integration.geometry import partition_native_patch as PN
from atlas_tectonics._private.integration.geometry import partition_routing_patch as PR
from atlas_tectonics.integration.coupling import routing_views as RV
from atlas_tectonics.integration.geometry import component_volume_auto as A
from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.parallel import dispatch as D
from atlas_tectonics.integration.parallel import profile as PF
from atlas_tectonics.integration.parallel import selection as SEL

if __package__ == "integration.geometry":
    from integration.test_differential_mesh_support_reuse import _make_partition_data
else:
    from ..test_differential_mesh_support_reuse import _make_partition_data


def _parent(budget, policy):
    store = PF.open_store(None)[0]
    record = PF.current_binding(budget, code="a" * 64, family="endpoint-volume")
    return SimpleNamespace(policy=policy, budget=budget, store=store, code="a" * 64, admitted=True,
                           observer=SimpleNamespace(instrumented=False, session=None),
                           decision={"binding": dict(record, timing_changed=False), "notes": []})


def _pass(costs, *, defer=0, batch_jobs=512, horizon=4096):
    """Run a pass of one-job supports, (constraint count, seconds) each, on a simulated clock.

    Returns the router positions at which a first open was tried; the first `defer` tries are
    deferred by the machine gates, the next one ends the pass."""
    budget = R.WorkBudget(64 << 20, max_predicate_work_units=1 << 30)
    policy = SEL.InterfaceParallelPolicy(mode="auto", minimum_seconds=120.0, workers=6, lookahead=16,
                                         minimum_samples=5, benefit_ratio=1.0, use_exact=False,
                                         batch_seconds=20.0, batch_jobs=batch_jobs, horizon=horizon)
    parent = _parent(budget, policy)
    now, opened = [0.0], []
    clock = lambda: now[0]  # noqa: E731

    class Done(BaseException):  # past Schedule._guard, which turns an Exception into a stop
        pass

    def open_(*args, **kwargs):
        opened.append(schedule.position)
        if len(opened) > defer:
            raise Done
        return SEL.RB.LATER

    rows = [{"components": [dict(logical_cell_id="c%d" % i, parent_cell_id=None, constraints=[0] * k,
                                 partition_path=[0])]} for i, (k, _) in enumerate(costs)]
    supports = [SimpleNamespace(support_id="s%d" % i, record=lambda row=row: row) for i, row in enumerate(rows)]
    with mock.patch.object(A, "perf_counter", clock), mock.patch.object(SEL, "perf_counter", clock):
        ae = A.AutomaticEndpoints(parent, Q(1, 1000), None, ("end",))
        schedule = ae.schedule
        # A simulated clock and machine; transport is not under test.
        schedule.clock, schedule._open = clock, open_
        schedule._weigh, schedule._shippable = (lambda job: ()), (lambda job, *other: True)
        ae.prepare(supports)
        try:
            for i, (_, seconds) in enumerate(costs):
                ae.bind_support(supports[i], rows[i])
                ae.claim({"logical_cell_id": "c%d" % i, "endpoint": "end"}, budget)
                now[0] += seconds
                ae.observed()
        except Done:
            pass
    return opened, ae


class EndpointLookahead(unittest.TestCase):
    def test_one_job_supports_open_on_new_estimates_and_due_retries(self):
        # 64 x 8 s: the backoff (64 offers) never wakes, so only the new estimate can.
        self.assertEqual(_pass([(1, 8.0)] * 64)[0], [6])
        # Four deferred first opens with a 64-job horizon, and a second class learned while the
        # fourth waits: the due retry reads unread supports again and tries its open.
        with mock.patch.object(SEL.RB, "DEFER", 15.0), mock.patch.object(SEL.RB, "DEFER_MAX", 120.0):
            opened, ae = _pass([(1, 2.5)] * 70 + [(2, 2.0)] * 200, defer=4, batch_jobs=64, horizon=64)
            self.assertEqual(opened, [6, 12, 24, 48, 103])
            self.assertIsNone(ae.schedule.stopped)
        # Default DEFER=5.0, DEFER_MAX=30.0 schedule retries at +5, +10, +20, then +30 s once class 2 wakes at 65.
        opened_default, ae_default = _pass([(1, 1.0)] * 60 + [(2, 1.0)] * 200, defer=4, batch_jobs=64, horizon=64)
        self.assertEqual(opened_default, [6, 11, 21, 66, 96])
        self.assertIsNone(ae_default.schedule.stopped)

    def test_classes_learned_below_threshold_read_one_horizon(self):
        # 0.01 s jobs never reach 120 s; classes keep crossing minimum_samples after the
        # lookahead is sated, and none reads past one horizon.
        costs = [(k, 0.01) for k in range(1, 25) for _ in range(10)]
        with mock.patch.object(A.AutomaticEndpoints, "_read_ahead", autospec=True,
                               side_effect=A.AutomaticEndpoints._read_ahead) as read:
            opened, ae = _pass(costs, batch_jobs=8, horizon=32)
        self.assertEqual(opened, [])
        self.assertTrue(ae.sated)
        self.assertLessEqual(read.call_count, 32)


class DirectReadAhead(unittest.TestCase):
    """A small support of an in-memory partition is read ahead without writing out its JSON."""

    def setUp(self):
        self.budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        self.scope = create_retained_scope(self.budget, process_epoch="direct-read-ahead-test")
        body, row = _make_partition_data(self.budget)
        self.view = PA.pack_partition_v2(body, iter([row]), expected_partition_id=G._record_hash(body),
                                         scope=self.scope)

    def tearDown(self):
        self.view.close()
        gc.collect()
        self.scope.close()
        gc.collect()
        self.assertEqual(self.budget.reserved_bytes, 0, self.budget.statistics())

    def _read(self, storage, keep=None):
        """What one read-ahead leaves for the schedule, and the decoded size its handle states."""
        policy = SEL.InterfaceParallelPolicy(mode="auto", workers=6, lookahead=16, minimum_samples=5,
                                             use_exact=False, batch_seconds=20.0, batch_jobs=8, horizon=32)
        ae = A.AutomaticEndpoints(_parent(self.budget, policy), Q(1, 1000), keep, ("start", "end"))
        ae.prepare(PN._Supports(self.view))
        with mock.patch.object(D, "PARENT_STORAGE", storage):
            ae._read_ahead()
        jobs = list(ae.jobs or ())
        handles = [handle for _, handle in ae.handles]
        for held in handles:
            self.assertIs(type(held), PR.CompactSupport)
        found = ([(index, key, endpoint, rest) for index, _, key, endpoint, _, rest in jobs], list(ae.unbound),
                 ae.cursor, ae.left, ae.read, [(h.support_id, h.encoded_size, h._header.value, h._ref.index)
                                               for h in handles])
        sizes = [h.decoded_capacity for h in handles]
        ae.close()
        self.assertEqual((ae.handles, ae.unbound, ae.jobs), (deque(), deque(), None))
        return found, sizes

    def test_same_jobs_and_handle_as_the_full_route(self):
        # With no transport room the direct handle is refused, so the full route runs.
        for keep, count in ((None, 1), (lambda key: False, 0)):
            direct, unknown = self._read(D.PARENT_STORAGE, keep)
            full, exact = self._read(0, keep)
            self.assertEqual(direct, full)
            self.assertEqual(unknown, [None] * count)
            self.assertEqual(len(exact), count)
            self.assertTrue(all(type(size) is int for size in exact))

    def test_transport_of_an_unknown_size_uses_its_upper_bound(self):
        held = object.__new__(PR.CompactSupport)
        for name, value in (("support_id", "s"), ("decoded_capacity", None), ("encoded_size", 167116)):
            object.__setattr__(held, name, value)
        self.assertEqual(D.transport(held), ("s", 167116))
        object.__setattr__(held, "encoded_size", 167117)
        self.assertIsNone(D.transport(held))
        object.__setattr__(held, "decoded_capacity", 1 << 20)    # known, so the bound is not used
        self.assertEqual(D.transport(held), ("s", 167117))

    def test_decoded_size_stays_within_the_bound(self):
        digits = 10 ** (sys.int_info.str_digits_check_threshold - 1)
        for value in ({}, {"": {}}, {"": ""}, {"": 0}, [[[]]], [{}, {}], [0, 9], 0, "", '"\\\n', "\u0001\u00e9\U0001f600",
                      10 ** 9, -digits, 1.5, 1e-300, [True, False, None]):
            encoded = json.dumps(value, separators=(",", ":")).encode()
            with self.subTest(encoded=encoded[:40]):
                self.assertLessEqual(RV._decoded_json_capacity(encoded), 96 * len(encoded))


if __name__ == "__main__":
    unittest.main()
