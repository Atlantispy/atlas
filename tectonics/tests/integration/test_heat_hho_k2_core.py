"""Private high-order heat controls on polygon-bearing native and compact meshes."""
from concurrent.futures import CancelledError
from fractions import Fraction as Q
import gc
from itertools import pairwise
import math
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
import warnings

import gmpy2
import numpy as np
from scipy.linalg import LinAlgWarning

from atlas_shared.execution.budgets import WorkBudget, MemoryLimitError, _drop_preserved_workspaces
from atlas_shared.execution.temp_arrays import temp_array
from atlas_tectonics._private.integration.heat import forward_kernel, heat_interval_spec
from atlas_tectonics._private.integration.heat import hho_k2_solver as core
from atlas_tectonics.integration.geometry.wall_measures import _decode
from atlas_tectonics.integration.heat import mimetic_heat as MH
if __package__ == 'integration':
    from fixtures.heat_fixtures import heat_fixture, reference as _reference, sheared_grid as _sheared_grid
    from fixtures.heat_save_fixtures import faces_folder as _faces_folder, low_view as _low_view
    from fixtures.shell_heat_fixtures import (
        mid as _shell_mid, polynomials as _shell_polynomials,
        radial_cells as _shell_radial_cells, radial_reference as _shell_radial_reference,
        shell_fixture as _shell_fixture, shell_geometry as _shell_geometry,
    )
else:
    from ..fixtures.heat_fixtures import heat_fixture, reference as _reference, sheared_grid as _sheared_grid
    from ..fixtures.heat_save_fixtures import faces_folder as _faces_folder, low_view as _low_view
    from ..fixtures.shell_heat_fixtures import (
        mid as _shell_mid, polynomials as _shell_polynomials,
        radial_cells as _shell_radial_cells, radial_reference as _shell_radial_reference,
        shell_fixture as _shell_fixture, shell_geometry as _shell_geometry,
    )

DT = 1/3300


def _kinds(wall):
    return dict.fromkeys(wall,'temperature')


def _net(geo,F):
    result = [[] for _ in geo._cells]
    for linked,q in zip(geo._incidence,F,strict=True):
        result[linked[0][0]].append(q)
        if len(linked)==2:
            result[linked[1][0]].append(-q)
    return np.array(list(map(math.fsum,result)))


def _rms(v,w):
    return math.sqrt(np.average(np.square(v),weights=w))


def _upper_twice(K):
    """What compiled_stiffness returns for the full Python result: its upper half, bit for bit, on both sides."""
    return np.where(np.tri(len(K), k=-1, dtype=bool), K.T, K)


def _direct_fixture():
    grid, _, cap, walls, budget = heat_fixture(2, Q(1, 4))

    def fresh():
        return MH.MimeticGeometry(grid, budget=budget)
    target = heat_interval_spec.TARGET
    from atlas_tectonics._private.integration.heat import native_issuer as issuer
    meta = dict(schema='atlas.private.composed-owner-call.r1', state_id='state-0',
                duration_s=DT, cell_ids=[c['cell_id'] for c in grid['cells']],
                source_policy='already-booked-transport; zero added heat source')
    arrays = dict(enthalpy_j=300.*np.asarray(cap), capacity_j_k=np.asarray(cap),
                  source_w=np.zeros(len(cap)))
    plan = dict(schema='atlas.private.composed-heat-plan.r1', method_id=issuer.METHOD,
                geometry_id=fresh().geometry_id, conductivity_w_m_k=[1.]*len(cap),
                absolute_residual_target=issuer._enc(Q(target)), absolute_residual_target_decimal=target,
                original_target=issuer._target_provenance(target), boundary={key: list(v) for key, v in walls.items()},
                endpoint_face_trace_status=issuer.N.A.TRACE_STATUS)
    return fresh, budget, target, meta, arrays, plan


class DirectHeat(unittest.TestCase):
    def test_coarse_policy_and_live_restore(self):
        from atlas_tectonics._private.integration.heat import restored_binding_ram_context as restore
        from types import SimpleNamespace
        l2 = core.L2
        forced = l2.direct_coarse_policy(force_l2=True)
        self.assertIsNone(l2.direct_coarse_policy())
        for knobs in (dict(force_l2=1), dict(leaf_cap=0), dict(inner_maxiter=-1),
                      dict(inner_maxiter=9), dict(inner_maxiter=True)):
            with self.assertRaises(ValueError):
                l2.direct_coarse_policy(**knobs)
        large = WorkBudget(1 << 24)
        for prior, current in ((forced, None), (None, forced)):
            plan = dict(boundary={})
            if prior:
                plan['direct_coarse_policy'] = prior
            def context(*args):
                return None, None, None, plan, None, None, None
            with patch.object(restore.STORE, 'restore') as lookup:
                try:
                    restore._restore(None, None, None, None, None, None, None, None, None, None,
                                     None, SimpleNamespace(provenance={}), None, None, large, None,
                                     context_for=context, binding_type=None, collar_value=None,
                                     cold=True, coarse_policy=current)
                except ValueError as error:
                    self.assertIn('before lookup', str(error))
                    _drop_preserved_workspaces(error)
                else:
                    self.fail('changed direct policy accepted')
                lookup.assert_not_called()
        self.assertFalse(forward_kernel._direct_boundary({'wall': ('power', 1.)}))

    def test_auto_coarse_policy(self):
        l2 = core.L2
        forced = l2.direct_coarse_policy(force_l2=True)
        self.assertIsNone(l2.direct_coarse_policy(inner_maxiter=0))
        for n, pairs, policy, expected in (
                (1025, 500, None, (1024, True, 4)),
                (1025, 1025, None, (1024, False, 0)),
                (1024, 500, None, (1024, False, 0)),
                (1025, 500, forced, (1024, True, 0)),
                (1025, 500, l2.direct_coarse_policy(leaf_cap=256), (256, True, 0)),
                (1025, 1025, l2.direct_coarse_policy(inner_maxiter=3), (1024, False, 3))):
            self.assertEqual(l2.effective_coarse_inner(n, pairs, policy), expected)

    def test_auto_multivector_correction(self):
        budget = WorkBudget(1 << 26)
        n = 1025
        c = core.sparse.diags([-.25, 3., -.25], [-1, 0, 1], shape=(n, n), format='csc')
        v = np.ones(n)
        with core._workspace(budget, 0, 'test') as stack:
            matrix = stack.enter_context(core._ResizableLease(budget, category='input'))
            null = stack.enter_context(core._ResizableLease(budget, category='candidate'))
            h = core.L2.build([v, c], [0, *range(2, n+1)], None, budget, stack, None, matrix, null)
            self.assertEqual((h.n_pairs, h.is_multivec, h.inner), (1024, True, 4))
            x = core.L2.correction(h, v, None)
            self.assertLess(np.linalg.norm(v-c@x), np.linalg.norm(v))
        self.assertEqual(budget.reserved_bytes, 0)

    def test_auto_checkpoint(self):
        with patch.object(core.L2, 'select_coarse_route', return_value='l2-sa-fgmres'):
            self._checkpoint(False)
            # Retain all six modes per interior face on this tiny grid.
            with patch.object(core, '_TAU', math.inf), patch.object(core.L2, '_LEAF_CAP', 60):
                self._checkpoint(True)

    def test_direct_checkpoint_and_predictors(self):
        self._checkpoint(None)

    def _checkpoint(self, auto_multi):
        from contextlib import closing
        from types import SimpleNamespace
        from atlas_tectonics._private.codecs.compact_contracts import proofs
        from atlas_tectonics._private.codecs.heat_ledger_tables import CompactHeatSnapshot
        from atlas_tectonics._private.codecs.interval_store_set import IntervalStoreSet
        from atlas_tectonics._private.codecs.content_cache import create_retained_scope
        from atlas_tectonics._private.integration.heat import joined_consumer as joined, predictor_saves as SAVES
        from atlas_tectonics._private.integration.heat import restored_binding as cold
        from atlas_tectonics.integration.reuse import ExecutionContext

        fresh, budget, target, meta, arrays, plan = _direct_fixture()
        issuer = joined.I
        walls = plan['boundary']
        with (_faces_folder() as folder, ExecutionContext('scipy') as execution, proofs(False),
              closing(create_retained_scope(budget, process_epoch='direct-heat-test')) as scope,
              closing(IntervalStoreSet.create_migration(str(folder/'catalog.json'),
                                                       workflow_id='1'*64, scope=scope)) as stores,
              closing(stores.begin_interval(None, producer_identity='2'*64, runtime_identity='3'*64)) as store):
            owner = SimpleNamespace(_budget=budget, _record_scope=scope)
            transport = SimpleNamespace(result_id=meta['state_id'])
            default_id = None
            cases = ((None, 'splu'), (dict(force_l2=True), 'l2-sa-fgmres'))
            if auto_multi is not None:
                cases = ((None, 'l2-sa-fgmres'),)
            for policy, route in cases:
                geo = fresh()    # as in a run: an issued solve gives its geometry's cells back
                # Substitute only the spatial caller and its fixture status. Use the real issuer and store.
                def bind(*args, coarse_policy, geo=geo, **kwargs):
                    definition = dict(plan)
                    if coarse_policy:
                        definition['direct_coarse_policy'] = issuer._plan_policy(coarse_policy)
                    return issuer._make_call(meta, arrays, geo, execution, definition, (),
                                             fixture=True, record_scope=scope)
                with patch.object(issuer, 'bind_owner_call', bind):
                    live = joined.forward(owner, SimpleNamespace(graph=None), None, boundary=walls, absolute_residual_target=target,
                                          execution=execution, store=store, coarse_policy=policy)
                ref = live.reference()
                if policy is None:
                    default_id = ref['call_id']
                else:
                    self.assertNotEqual(default_id, ref['call_id'])
                receipt = ref['checkpoint']
                self.assertTrue(SAVES.open_saves(ref['call_id'])._path('direct').is_file())
                self.assertFalse(list(folder.glob('*.heat-finish*.json')))
                self.assertIsInstance(live._result._snapshot, CompactHeatSnapshot)
                with live._result._snapshot.field('direct_coarse_solver') as field:
                    keys = {'route', 'nc', 'nz', 'pred_nnz', 'policy'}
                    if route == 'l2-sa-fgmres':
                        keys.update(('n_pairs', 'is_multivec', 'effective_inner'))
                        self.assertEqual(field.value['n_pairs'], 12)
                        self.assertEqual(field.value['nc'], 72 if auto_multi else 12)
                        self.assertIs(field.value['is_multivec'], bool(auto_multi))
                        self.assertEqual(field.value['effective_inner'], 4 if auto_multi else 0)
                    self.assertEqual(set(field.value), keys)
                    self.assertEqual(field.value['route'], route)
                    self.assertEqual(field.value['policy'], issuer._plan_policy(policy))
                with joined.CAS.restore(store, receipt, live._call, expected_result_id=live.result_id) as detached:
                    self.assertEqual(detached.value.result_id, live.result_id)
                    for key in live.array_names:
                        self.assertEqual(detached.value.array(key).tobytes(), live.array(key).tobytes())

                def context(*args, live=live, ref=ref, geo=geo):
                    return None, None, None, live.plan_descriptor(), ref, geo, DT

                expected = cold.B7._expected_bindings
                def fixture(*args, expected=expected, ref=ref):
                    return dict(expected(*args), fixture_status=ref['fixture_status'])

                def restore(live=live, receipt=receipt, context=context, policy=policy):
                    return cold.B7._restore(store, receipt, owner, None, None, None, None, None,
                                            transport, None, {}, execution, target, live.result_id, budget, None,
                                            context_for=context, binding_type=cold.RestoredHeatBinding,
                                            collar_value=None, cold=True, coarse_policy=policy)

                # Opening a saved result doesn't depend on which solver this process would choose.
                with patch.object(cold.B7, '_expected_bindings', fixture), patch.object(
                        core.L2, 'select_coarse_route', side_effect=AssertionError('solver chosen for a saved result')):
                    with restore() as opened:
                        self.assertEqual(opened.value.result_id, live.result_id)
                if auto_multi is not None:
                    return
                del opened, detached, live, context, restore
            # A committed untagged LOW on the default call still enters the legacy geometry stage.
            prior = SAVES.open_saves(default_id)
            prior._path('direct').unlink()
            prior.save('low', dict(low=_low_view()), budget=budget)
            with (patch.object(issuer.F, '_direct', side_effect=AssertionError('ignored LOW')),
                  patch.object(issuer.F.GEOMETRY, 'prepare', side_effect=CancelledError)):
                try:
                    issuer.F._run(fresh(), arrays['enthalpy_j'], arrays['capacity_j_k'], DT,
                                  arrays['source_w'], walls, 1., target, budget, lambda: False,
                                  lambda name: None, None, saves=prior)
                except CancelledError as error:
                    _drop_preserved_workspaces(error)
                else:
                    self.fail('legacy dispatch missed')
            self.assertEqual(prior.taken, ['low'])

    def test_coarse_union_and_reach(self):
        from contextlib import ExitStack
        l2 = core.L2
        budget = WorkBudget(1 << 20)
        a = core.sparse.csr_matrix([[2., -1., 0.], [-2., 4., -1.], [0., -1., 2.]])
        b = a.T.tocsr()
        with ExitStack() as stack:
            keep = stack.enter_context(core._ResizableLease(budget, category='test'))
            asymmetric = core.sparse.csr_matrix([[2., -1., 0.], [0., 4., -1.], [0., 0., 2.]])
            for left, right in ((a, b), (asymmetric, asymmetric.T.tocsr())):
                for symmetric in (True, False):
                    expected = l2._combine(left, right, symmetric, budget, None, keep)
                    with patch.object(l2, '_LIMIT', a.nnz):
                        got = l2._combine(left, right, symmetric, budget, None, keep)
                    for field in ('indptr', 'indices', 'data'):
                        self.assertEqual(getattr(got, field).tobytes(), getattr(expected, field).tobytes())
            expected_sym = l2._combine(a, b, True, budget, None, keep)
            with patch.object(l2, '_LIMIT', 6):
                wide = l2._combine(a, b, True, budget, None, keep)
            np.testing.assert_array_equal(wide.data.view(np.uint64), expected_sym.data.view(np.uint64))
            np.testing.assert_array_equal(wide.indices, expected_sym.indices)
            np.testing.assert_array_equal(wide.indptr, expected_sym.indptr)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_coarse_product(self):
        l2 = core.L2
        csr = core.sparse.csr_matrix

        def product(a, b, cancel=None, limit=1 << 20):
            budget = WorkBudget(limit)
            try:
                with core._ResizableLease(budget, category='test') as lease:
                    out = l2._product(a, b, budget, cancel, lease)
                    self.assertEqual(lease.count, l2._storage(out))
            except (core.Refused, CancelledError, MemoryLimitError) as exc:
                _drop_preserved_workspaces(exc)
                raise
            finally:
                self.assertEqual(budget.reserved_bytes, 0)
            expected = a.astype(float) @ b.astype(float)
            expected.sort_indices()
            self.assertEqual(out.shape, expected.shape)
            for field in ('indptr', 'indices', 'data'):
                self.assertEqual(getattr(out, field).tobytes(), getattr(expected, field).tobytes())
            return out

        # Two paths to the same column per row. The second chunk starts at offset two.
        a = csr([[1., 1.], [1., 2.]])
        b = csr([[1., 0.], [2., 0.]])
        self.assertEqual(l2._reach(2, 2, a.indptr, a.indices, b.indptr, b.indices,
                                   WorkBudget(1 << 20), None), 2)
        with patch.object(l2, '_REACH_CHUNK', 1):
            with patch.object(l2, '_LIMIT', 2):
                product(a, b)
            with patch.object(l2, '_LIMIT', 1):
                product(a, b)
            for after in (1, 2):
                calls = []
                count = l2._sparsetools.csr_matmat_maxnnz

                def counted(*args):
                    calls.append(None)
                    return count(*args)

                with patch.object(l2._sparsetools, 'csr_matmat_maxnnz', counted):
                    with self.assertRaises(CancelledError):
                        product(a, b, lambda: len(calls) >= after)
                self.assertEqual(len(calls), after)

        out = product(a, csr([[1., 3.], [-1., 4.]]))
        self.assertEqual(out.nnz, 3)
        self.assertEqual(l2._storage(out), l2._bytes(2, 4))
        product(csr((0, 2)), b)
        product(a, csr((2, 0)))
        product(csr((2, 2)), b)
        product(csr([[0., 1.]]), csr([[1.], [0.]]))
        with self.assertRaises(ValueError):
            product(a, csr((3, 2)))
        left = csr([[1., 0., 0.]])
        with patch.object(l2, '_LIMIT', 2):
            product(left, left.T.tocsr())

        # Widen indices and use a non-contiguous float32 view. Conversion
        # alone must exceed the cap even when the product is a single scalar.
        left = csr(np.ones((1, 128)))
        right = left.T.tocsr()
        left.indices = left.indices.astype(np.int64)
        right.data = np.ones(256, np.float32)[::2]
        with self.assertRaises(MemoryLimitError):
            product(left, right, limit=1535)
        product(left, right)

    def test_coarse_aggregation(self):
        dense = np.full((16, 16), -.03)
        np.fill_diagonal(dense, 1.)
        t, _ = core.L2._tentative(core.sparse.csr_matrix(dense), range(17), np.ones(16), None)
        self.assertEqual(t.shape, (16, 1))

        # Seeds 0 and 2 claim 1 and 3. Node 4 ties, then 5 must ignore 4.
        graph = np.eye(7)
        for i, j, weight in ((0, 1, .8), (2, 3, .8), (1, 4, .1), (2, 4, .1),
                             (4, 5, .2), (3, 5, .1), (3, 6, 1e-12)):
            graph[i, j] = graph[j, i] = -weight
        c = core.sparse.csr_matrix(graph)
        for reverse in (False, True):
            if reverse:
                row = slice(c.indptr[4], c.indptr[5])
                c.indices[row] = c.indices[row][::-1]
                c.data[row] = c.data[row][::-1]
            t, norms = core.L2._tentative(c, range(8), np.ones(7), None)
            np.testing.assert_array_equal(t.indices, [0, 0, 1, 1, 0, 1, 2])
            np.testing.assert_allclose(t @ norms, np.ones(7), rtol=1e-14)

    def test_coarse_hierarchy(self):
        from contextlib import ExitStack
        from weakref import ref
        l2 = core.L2
        budget = WorkBudget(1 << 24)
        c = core.sparse.diags(([-1.]*7, [3.]*8, [-1.]*7), (-1, 0, 1), format='csc')
        candidate = np.arange(1., 9.)
        t, norms = l2._tentative(c.tocsr(), range(9), candidate, None)
        np.testing.assert_allclose(t @ norms, candidate, rtol=1e-14)
        for inner in (0, 8):
            with ExitStack() as stack:
                matrix = stack.enter_context(core._ResizableLease(budget, category='input'))
                null = stack.enter_context(core._ResizableLease(budget, category='candidate'))
                null.resize(candidate.nbytes)
                policy = l2.direct_coarse_policy(force_l2=True, leaf_cap=2, inner_maxiter=inner)
                h = l2.build([candidate, c], range(9), policy, budget, stack, None, matrix, null)
                self.assertGreater(len(h.levels), 1)
                x = l2.correction(h, candidate, None)
                self.assertLess(np.linalg.norm(candidate-c@x), np.linalg.norm(candidate))
                matrix_ref = ref(h.levels[0].c)
                del h
                self.assertIsNone(matrix_ref())
        self.assertEqual(budget.reserved_bytes, 0)

    def test_smoothing_stops_for_good_once_a_coarse_matrix_grows(self):
        from contextlib import ExitStack
        l2 = core.L2
        # A ring of 600 unknowns, each joined to its neighbours 1 and 23 places away: three coarse levels.
        at = np.arange(600)
        joins = core.sparse.coo_matrix((np.ones(2400), (np.tile(at, 4), np.concatenate(
            [(at+step) % 600 for step in (1, -1, 23, -23)]))), shape=(600, 600))
        c = (4.1*core.sparse.identity(600) - joins).tocsc()
        candidate = np.ones(600)
        real = l2._next

        def run(grow):
            seen = []

            def watched(*args):
                seen.append(args[-1])
                p, r, child, *rest = real(*args)
                if grow and len(seen) == 1:
                    # Stored zeros: the same matrix with more entries than its parent, as a filled-in level has.
                    size = child.shape[0]
                    child = core.sparse.csr_matrix((child.toarray().ravel(), np.tile(np.arange(size), size),
                                                    np.arange(0, size*size+1, size)), shape=child.shape)
                    self.assertGreater(child.nnz, args[0].nnz)
                return p, r, child, *rest
            budget = WorkBudget(1 << 26)
            with ExitStack() as stack, patch.object(l2, '_next', watched):
                matrix = stack.enter_context(core._ResizableLease(budget, category='input'))
                null = stack.enter_context(core._ResizableLease(budget, category='candidate'))
                null.resize(candidate.nbytes)
                h = l2.build([candidate, c.copy()], range(601), l2.direct_coarse_policy(force_l2=True, leaf_cap=2),
                             budget, stack, None, matrix, null)
                x = l2.correction(h, candidate, None)
                flags = [level.smooth for level in h.levels[:-1]]
                entries = [level.p.nnz for level in h.levels[:-1]]
                rows = [level.c.shape[0] for level in h.levels[:-1]]
                del h
            return seen, flags, entries, rows, x

        seen, flags, entries, rows, x = run(False)
        self.assertEqual((seen, flags), ([True]*3, [True]*3))
        self.assertGreater(entries[1], rows[1])                      # smoothed: more than one entry a row
        grown, flags, entries, rows, y = run(True)
        self.assertEqual((grown, flags), ([True, False, False], [True, False, False]))
        self.assertEqual(entries[1:], rows[1:])                      # tentative: exactly one entry a row
        self.assertLess(np.linalg.norm(candidate-c@y), np.linalg.norm(candidate))

    def test_multivector_basis(self):
        l2 = core.L2
        budget = WorkBudget(1 << 20)
        c = core.sparse.block_diag([.1*np.eye(n) + .9 for n in (4, 3)], format='csr')
        candidate = np.arange(1., 8.)

        def tentative(values, cancel=None, limit=budget):
            with core._workspace(limit, 0, 'test') as stack:
                null = stack.enter_context(core._ResizableLease(limit, category='candidate'))
                packed = stack.enter_context(core._ResizableLease(limit, category='tentative'))
                return l2._tentative_multi(c, c.diagonal(), [0, 4, 5, 6, 7], values, cancel,
                                           True, limit, stack, null, packed)

        t, following, offsets = tentative(candidate)
        self.assertEqual(sorted(np.diff(offsets)), [1, 3])
        np.testing.assert_allclose(t @ following, candidate, atol=1e-14, rtol=0)
        np.testing.assert_allclose((t.T @ t).toarray(), np.eye(4), atol=1e-14, rtol=0)
        self.assertEqual(budget.reserved_bytes, 0)
        tiny = WorkBudget(4096)
        for error, values, cancel, limit in (
                (core.Refused, candidate * [1, 1, 1, 1, 1e-18, 1e-18, 1e-18], None, budget),
                (CancelledError, candidate, lambda: True, budget),
                (MemoryLimitError, candidate, None, tiny)):
            with self.assertRaises(error) as caught:
                tentative(values, cancel, limit)
            _drop_preserved_workspaces(caught.exception)
            self.assertEqual(limit.reserved_bytes, 0)
        with patch.object(l2, 'eigh', side_effect=np.linalg.LinAlgError):
            with self.assertRaisesRegex(core.Refused, 'coarse_spectral') as caught:
                tentative(candidate)
            _drop_preserved_workspaces(caught.exception)
        with patch.object(l2, 'eigh', return_value=(np.zeros(3), np.eye(3))), patch.object(
                l2.np.linalg, 'qr', side_effect=[(np.eye(4), None), (np.full((4, 3), np.nan), None)]):
            with self.assertRaisesRegex(core.Refused, 'coarse_basis') as caught:
                tentative(candidate)
            _drop_preserved_workspaces(caught.exception)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_multivector_ring_and_sweeps(self):
        l2 = core.L2
        rhs = np.array([1., 2.])
        np.testing.assert_allclose(l2._ring_solve(np.diag([2., -1.]), rhs, 0), [.5, -2.])
        with patch.object(l2, 'lu_factor', side_effect=np.linalg.LinAlgError):
            with self.assertRaisesRegex(core.Refused, 'coarse_schur'):
                l2._ring_solve(-np.eye(2), rhs, 0)
        sweep, route = l2._sgs_route()
        if sweep is None:
            self.assertTrue(route.startswith('reference:'))
        else:
            self.assertEqual(len(sweep.signatures), 2)
            for dtype in (np.int32, np.int64):
                args = (2, np.array([0, 2, 4], dtype), np.array([0, 1, 0, 1], dtype),
                        np.array([2., -.25, -.25, 3.]), np.array([2., 3.]), rhs)
                a, b = np.zeros(2), np.zeros(2)
                for forward in (True, False):
                    sweep(*args, a, forward)
                    l2._sgs_sweep(*args, b, forward)
                    np.testing.assert_array_equal(a.view(np.uint64), b.view(np.uint64))

    def test_multivector_dispatch(self):
        from weakref import ref
        l2 = core.L2
        budget = WorkBudget(1 << 20)
        c = core.sparse.csc_matrix([[3., -.25, 0.], [-.5, 3., -.5], [0., -.5, 3.]])
        v = np.arange(1., 4.)
        combine = l2._combine
        for cap, inner in ((3, 4), (3, 0), (2, 0), (2, 4)):
            with core._workspace(budget, 0, 'test') as stack:
                matrix = stack.enter_context(core._ResizableLease(budget, category='input'))
                null = stack.enter_context(core._ResizableLease(budget, category='candidate'))
                policy = l2.direct_coarse_policy(force_l2=True, leaf_cap=cap, inner_maxiter=inner)
                matrix.resize(l2._bytes(3, c.nnz))
                discard = cap < 3 or not inner

                def check_release(*args, matrix=matrix, discard=discard):
                    self.assertEqual(matrix.count, 0 if discard else l2._bytes(3, c.nnz))
                    return combine(*args)

                with patch.object(l2, '_combine', check_release), patch.object(
                        matrix, 'resize', wraps=matrix.resize) as resize:
                    h = l2.build([v, c], [0, 3], policy, budget, stack, None, matrix, null)
                if discard:
                    resize.assert_called_once_with(0)
                else:
                    resize.assert_not_called()
                self.assertEqual(h.is_multivec, cap < 3)
                self.assertIs(h.matrix, None if discard else c)
                x = l2.correction(h, v, None)
                self.assertLess(np.linalg.norm(v-c@x), np.linalg.norm(v))
                if not inner and h.is_multivec:
                    with patch.object(l2, '_sgs_route', return_value=(None, 'reference:disabled')):
                        np.testing.assert_array_equal(x, l2._kcycle(h.levels, 0, v))
                matrix_ref = ref(h.levels[0].c)
                del h
                self.assertIsNone(matrix_ref())
            self.assertEqual(budget.reserved_bytes, 0)

    def test_coarse_refusals(self):
        l2 = core.L2
        budget = WorkBudget(1 << 24)
        policy = l2.direct_coarse_policy(force_l2=True, leaf_cap=2)
        for values, message in (([[0.]], 'diagonal'), ([[1., 1.], [1., 1.]], 'factor'),
                                (np.eye(3), 'non-shrink')):
            c = core.sparse.csc_matrix(values)
            with self.assertRaisesRegex(core.Refused, message) as caught:
                with core._workspace(budget, 0, 'test') as stack:
                    matrix = stack.enter_context(core._ResizableLease(budget, category='input'))
                    null = stack.enter_context(core._ResizableLease(budget, category='candidate'))
                    l2.build([np.ones(c.shape[0]), c], range(c.shape[0]+1), policy, budget,
                             stack, None, matrix, null)
            _drop_preserved_workspaces(caught.exception)
            self.assertEqual(budget.reserved_bytes, 0)
        with self.assertRaisesRegex(core.Refused, 'nullspace'):
            l2._tentative(core.sparse.csr_matrix([[2., -1.], [-1., 2.]]), range(3), np.zeros(2), None)

    def test_direct_policy_finish(self):
        _, geo, cap, walls, budget = heat_fixture(2, Q(1, 4))
        with forward_kernel.advance(
                geo, [v*300. for v in cap], cap, DT, [0.]*len(cap), walls,
                conductivity=1., absolute_residual_target=heat_interval_spec.TARGET,
                budget=budget, coarse_policy=dict(force_l2=True)) as output:
            _, diagnostics = output.value
            self.assertEqual(diagnostics['direct_coarse_solver']['route'], 'l2-sa-fgmres')

    def test_forced_flexible_heat(self):
        _, geo, cap, _, budget = heat_fixture(2, Q(1, 4))
        entry = budget.reserved_bytes
        old = np.arange(len(cap), dtype=float)
        with patch.object(core, '_MAP_BYTES', 1), patch.object(core, '_K_THRESHOLD', 1):
            with core.assemble(geo, 1., budget=budget) as a:
                for inner in (0, 8):
                    with core.prepare(a, cap, DT, {}, coarse_policy=dict(force_l2=True, inner_maxiter=inner)) as p:
                        self.assertIsInstance(p.S, core._WindowedCSC)
                        self.assertFalse(a.K_store.is_ram)
                        with (np.errstate(under='ignore', invalid='raise', over='raise'),
                              patch.object(core, '_compiled_schur_acc', return_value=1) as replay,
                              core.solve(p, old, np.zeros_like(old), {}) as result):
                            self.assertTrue(replay.called)
                            replay.reset_mock()
                            self.assertEqual(result.direct_coarse_solver['route'], 'l2-sa-fgmres')
                            self.assertIsNone(result.actual_lu_nnz)
                            self.assertLessEqual(result.schur_back, core.TOL)
        self.assertEqual(budget.reserved_bytes, entry)

    def test_compiled_preconditioner_passes(self):
        if core._compiled_precondition is None:
            self.skipTest('requires the compiled preconditioner passes')
        from scipy.linalg import lu_factor, lu_solve
        restrict, prolong = core._compiled_precondition
        rng = np.random.default_rng(7)
        # Groups of one to three faces with one to seven coarse modes, as the block tables store them.
        sizes, modes = rng.integers(1, 4, 9), rng.integers(1, 8, 9)
        group_ptr = np.concatenate(([0], np.cumsum(sizes)))
        dof_ptr, sq_ptr = 6*group_ptr, np.concatenate(([0], np.cumsum((6*sizes)**2)))
        offsets = np.concatenate(([0], np.cumsum(modes)))
        p_ptr = np.concatenate(([0], np.cumsum(6*sizes*modes)))
        order = rng.permutation(int(group_ptr[-1]))
        lu_data, piv_data, P_data = np.empty(sq_ptr[-1]), np.empty(dof_ptr[-1], np.int32), rng.normal(size=p_ptr[-1])
        factors = []
        for j, size in enumerate(6*sizes):
            factors.append(lu_factor(rng.normal(size=(size, size))))
            lu_data[sq_ptr[j]:sq_ptr[j+1]] = factors[-1][0].ravel(order='F')
            piv_data[dof_ptr[j]:dof_ptr[j+1]] = factors[-1][1]
        v, c = rng.normal(size=dof_ptr[-1]), rng.normal(size=offsets[-1])
        v.flags.writeable = False
        for width in (np.int32, np.int64):
            faces = order.astype(width)
            q, z = np.empty(offsets[-1]), np.empty(len(v))
            restrict(0, 9, faces, dof_ptr, offsets, p_ptr, P_data, v, q)
            self.assertEqual(prolong(0, 9, faces, dof_ptr, sq_ptr, offsets, p_ptr, lu_data, piv_data, P_data, v, c, z,
                                     np.empty(18)), 0)
            for j in range(9):
                rows = core.modes(faces[group_ptr[j]:group_ptr[j+1]])
                P = P_data[p_ptr[j]:p_ptr[j+1]].reshape(-1, modes[j])
                coarse = slice(offsets[j], offsets[j+1])
                np.testing.assert_allclose(q[coarse], P.T@v[rows], rtol=1e-13, atol=1e-13)
                np.testing.assert_allclose(z[rows], lu_solve(factors[j], v[rows])+P@c[coarse], rtol=1e-11, atol=1e-11)
        # A solve through the compiled passes issues what the per-pair loops issue, with six modes per face too.
        _, geo, cap, _, budget = heat_fixture(2, Q(1, 4))
        old = np.arange(len(cap), dtype=float)
        with core.assemble(geo, 1., budget=budget) as a:
            for tau, policy in ((core._TAU, None), (math.inf, None), (math.inf, dict(force_l2=True))):
                with patch.object(core, '_TAU', tau), core.prepare(a, cap, DT, {}, coarse_policy=policy) as p:
                    self.assertEqual(int(p.factors.offsets[-1]) > len(p.factors.blocks), tau == math.inf)
                    issued = []
                    # The compiled passes, the per-pair loops, and the loops replayed after a pass reports a zero pivot.
                    for second in (Mock(wraps=prolong), None, Mock(return_value=1)):
                        with (patch.object(core, '_compiled_precondition', second and (restrict, second)),
                              core.solve(p, old, np.zeros_like(old), {}) as result):
                            self.assertTrue(second is None or second.called)
                            issued.append((result.F, result.linear_T))
                    for other in issued[1:]:
                        for mine, theirs in zip(issued[0], other, strict=True):
                            np.testing.assert_allclose(mine, theirs, rtol=1e-12, atol=1e-12)

    def test_stored_krylov_windows_and_unwind(self):
        from atlas_shared.execution import temp_arrays

        _, geo, cap, _, budget = heat_fixture(2, Q(1, 4))
        old = np.arange(len(cap), dtype=float)
        files = []
        temporary = temp_arrays.TemporaryFile

        def opened(*args, **kwargs):
            files.append(temporary(*args, **kwargs))
            return files[-1]

        with (core.assemble(geo, 1., budget=budget) as a,
              core.prepare(a, cap, DT, {}, coarse_policy=dict(force_l2=True)) as p):
            entry = budget.reserved_bytes
            with core.solve(p, old, np.zeros_like(old), {}) as reference:
                flux, temperature = reference.F.copy(), reference.linear_T.copy()
            n = p.top.n
            self.assertGreater(n, 1)
            with (patch.object(core, '_Z_THRESHOLD', 1), patch.object(core, '_Z_WINDOW', 8*(n-1)),
                  patch.object(temp_arrays, 'TemporaryFile', opened)):
                with core.solve(p, old, np.zeros_like(old), {}) as actual:
                    np.testing.assert_allclose(actual.F, flux, rtol=1e-12, atol=1e-14)
                    np.testing.assert_allclose(actual.linear_T, temperature, rtol=1e-12, atol=1e-14)
                self.assertTrue(files and all(f.closed for f in files))
                self.assertEqual(budget.reserved_bytes, entry)

                replay = core._ZStore.copy_into

                def stop(store, start, dest):
                    store.cancel = lambda: True
                    replay(store, start, dest)

                def refused(error, cancel=None):
                    files.clear()
                    before = budget.reserved_bytes
                    with self.assertRaises(error) as caught:
                        core._solve_schur(p, np.ones(n), cancel)
                    _drop_preserved_workspaces(caught.exception)
                    self.assertTrue(files and all(f.closed for f in files))
                    self.assertEqual(budget.reserved_bytes, before)

                refused(CancelledError, lambda: True)
                with patch.object(core._ZStore, 'copy_into', stop):
                    refused(CancelledError)
                with budget.reserve(budget.available_bytes-8*81*n):
                    refused(MemoryLimitError)
            self.assertEqual(budget.reserved_bytes, entry)

    def test_krylov_chunk_cancellation(self):
        from contextlib import ExitStack

        budget = WorkBudget(64 << 20)
        with ExitStack() as stack:
            n = (16 << 20)+1
            store = core._ZStore(stack, (1, n), np.uint8, budget=budget, threshold_bytes=1)
            store.cancel = iter((False, True)).__next__
            with self.assertRaises(CancelledError):
                store.write_slice(0, np.ones((1, n), np.uint8))
            self.assertEqual(store._handle.tell(), 16 << 20)
            store.cancel = lambda: True
            with self.assertRaises(CancelledError):
                store.open_window(0, 1)
        self.assertTrue(store._handle.closed)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_panel_target_identity(self):
        H = core.closure
        g = H.g
        zero = H._target_bytes(g.mpfr(0,H.BITS))
        self.assertEqual(zero,H._target_bytes(g.mpfr(0,H.BITS)))
        self.assertNotEqual(zero,H._target_bytes(g.mpfr('-0',H.BITS)))
        I = H._Directed()
        z = I.down.div(I.zero,-1),I.up.div(I.zero,-1)
        self.assertEqual(math.copysign(1,I.pinch(z)),1.)
        self.assertEqual(math.copysign(1,I.pinch(I.point(g.mpq(-1,1<<1076)))),-1.)
        with self.assertRaises(H._Ambiguous):
            I.pinch((-I.one,I.one))

    def test_last_owner_exact_panel(self):
        H = core.closure
        grid,geo,_,_,_ = heat_fixture(2,Q(1,4))
        j = next(j for j,row in enumerate(geo._incidence)
                 if len(row)==2 and H._point(grid['faces'][j]['area_vector_m2'])[2])
        raw = grid['faces'][j]
        I = H._Directed()
        ref = H._face(raw,j,geo._incidence[j],I,None)
        with patch.object(H,'_small',return_value=False):
            f = H._face(raw,j,geo._incidence[j],I,None)
        f.remaining = ref.remaining = 2
        for hp in (False,True):
            with H.g.context(precision=H.BITS if hp else 53):
                f.remaining -= 1
                ref.remaining -= 1
                if hp:
                    self.assertFalse(hasattr(f,'C'))
                    # The second owner needs a different precision after the raw borrow ended.
                    f.ic = (*f.ic[:-1],(I.zero,I.one))
                p = H._Basis(hp,None,I).quadrature(f)
                q = H._Basis(hp,None,I).quadrature(ref)
                for field in ('n','y','w','M','W','project'):
                    self.assertEqual(H._target_bytes(tuple(getattr(p,field).flat)),
                                     H._target_bytes(tuple(getattr(q,field).flat)))
        self.assertEqual(f.remaining,0)
        np.testing.assert_array_equal(f.C,H.F.face_second_moment(raw))

    def test_triangle_with_an_aligned_edge_needs_no_exact_chart(self):
        H = core.closure
        mpq = H.g.mpq
        I = H._Directed()
        for gap in (mpq(0), mpq(1, 2**300)):    # a near miss must still take the exact route
            corners = [(x, y, x/7+y/5) for x, y in ((mpq(0), mpq(0)), (gap, mpq(1, 3)), (mpq(3), mpq(1, 7)))]
            centre = tuple(sum(c)/3 for c in zip(*corners, strict=True))
            edges = [H.F.sub(c, corners[0]) for c in corners[1:]]
            area = tuple(x/2 for x in H.F.cross(*edges))
            for turn in range(3):
                ring = tuple(corners[turn:]+corners[:turn])
                f, ref = (H._face((centre, area, ring, 1, ('test', 'wall'), None), 0, ((0, 1),), I, None) for _ in range(2))
                for hp in (False, True):
                    with self.subTest(gap=bool(gap), turn=turn, hp=hp):
                        self.assertTrue(hasattr(f, 'ic'))    # the interval chart is there to start from
                        got = H._panel(f, hp, I)
                        self.assertEqual(H._target_bytes(got), H._target_bytes(H._panel_data(ref, hp, None)))
                        residuals = got[-1][0][1]
                        self.assertEqual(sum(q == 0 for q in residuals), 0 if gap else 1)
                        self.assertEqual(hasattr(f, 'C'), bool(gap))

    def test_dyadic_box_and_forced_recovery(self):
        H = core.closure
        _,geo,_,_,budget = heat_fixture(2,Q(0))
        def collect():
            with core.assemble(geo,1.,budget=budget) as a:
                return [(b.hp,*(v.tobytes() for v in (b.K,b.m,b.c,b.lo,b.mu))) for b in a.cells]
        entry = budget.reserved_bytes
        with patch.object(H,'_recover',side_effect=AssertionError), \
             patch.object(H,'_interval_face',side_effect=AssertionError), \
             patch.object(H,'_interval_cell',side_effect=AssertionError):
            expected = collect()
        with patch.object(H,'_small',return_value=False), \
             patch.object(H._Directed,'pinch',side_effect=H._Ambiguous) as pinch:
            self.assertEqual(collect(),expected)
            self.assertTrue(pinch.called)
        self.assertEqual(budget.reserved_bytes,entry)

    def test_region_order_disconnected(self):
        # A chain, a separate pair with two faces and an isolated wall cell.
        mesh = core.NS(cells=range(6), first=np.array([0, 3, 1, 5, 3]),
                       last=np.array([1, 4, 2, 5, 4]))
        order = core.region_order(mesh, [0, 1, 2, 4], None)
        np.testing.assert_array_equal(np.sort(order), np.arange(4))
        np.testing.assert_array_equal(core.region_order(mesh, [0, 1, 2, 4], None), order)
        np.testing.assert_array_equal(order[-2:], [1, 3])

    def test_region_order_cancels_inside_pair(self):
        from atlas_tectonics._private.integration.heat import hho_k2_order as ordering
        mesh = core.NS(cells=range(2), first=[0]*2049, last=[1]*2049)
        dissect = ordering.dissect_edge_order
        polls = None
        def cancel():
            nonlocal polls
            if polls is not None:
                polls += 1
            return polls == 2
        def ordered(*args, **kwargs):
            nonlocal polls
            pairs = dissect(*args, **kwargs)
            polls = 0
            return pairs
        with patch.object(ordering, 'dissect_edge_order', ordered):
            with self.assertRaises(CancelledError):
                core.region_order(mesh, range(2049), cancel)

    def test_recovery_scalar_term_keeps_the_numpy_bits_and_errors(self):
        edge = (0., -0., 5e-324, 2.**-600, 1e-160, 1., 1/3, 2.**511, 1.3e300, 1.7e308, np.inf, np.nan)
        for under in ('ignore', 'raise'):
            for cd in edge:
                for high in edge:
                    for off in (0., -1/3, 1.7e308):
                        mean = np.array([[high, high * 2.**-53 if np.isfinite(high) else 0.]])
                        outcomes = []
                        for form in (lambda: core.dd_rows(*core.prod(-np.float64(cd), mean), np.array([off]))[0],
                                     lambda: core._scalar_term(np.float64(cd), mean, np.float64(off))):
                            try:
                                with np.errstate(under=under, over='raise', invalid='raise'):
                                    outcomes.append(np.array(form()).tobytes())
                            except (FloatingPointError, OverflowError, ValueError) as error:
                                outcomes.append((type(error), error.args))
                        self.assertEqual(*outcomes, (under, cd, high, off))

    def test_action_rounding_and_exception_order(self):
        K = np.ones((1, 2))
        u = np.array([[1., 0.], [2.**-53, 0.]])
        with np.errstate(under='ignore', over='raise', invalid='raise'):
            expected = core.dd_rows(*core.prod(K, u))
            counts = dict(compiled_calls=0, fallback_calls=0, status_fallbacks=0)
            np.testing.assert_array_equal(core.action(K, u, _counts=counts).view(np.uint64),
                                          expected.view(np.uint64))
            if core._compiled_action is not None:
                self.assertEqual(counts['compiled_calls'], 1)

            # The high products overflow before the low products cancel them.
            v = 2.**511
            for name, matrix, words, under, error in (
                ('ordered overflow', K * 2.**512, np.array([[v, -v], [v, -v]]),
                 'ignore', OverflowError),
                ('underflow', np.array([[2.**-600]]), np.array([[2.**-600, 0.]]),
                 'raise', FloatingPointError),
                ('empty split', np.empty((0, 1)), np.array([[1.35e300, 0.]]),
                 'ignore', FloatingPointError),
            ):
                with self.subTest(name=name), np.errstate(under=under):
                    with self.assertRaises(error) as reference:
                        core.dd_rows(*core.prod(matrix, words))
                    counts = dict.fromkeys(counts, 0)
                    with self.assertRaises(error) as actual:
                        core.action(matrix, words, _counts=counts)
                    self.assertEqual(actual.exception.args, reference.exception.args)
                    if core._compiled_action is not None:
                        self.assertEqual(counts['fallback_calls'], 1)
                        self.assertEqual(counts['status_fallbacks'], int(under == 'ignore'))

    def test_action_keeps_the_exact_words_of_hard_rows(self):
        rng = np.random.default_rng(19)
        counts = dict(compiled_calls=0, fallback_calls=0, status_fallbacks=0)
        with np.errstate(under='ignore'):
            for trial in range(60):
                rows, cols = rng.integers(5, 9), rng.integers(4, 60)
                K = rng.normal(size=(rows, cols))*np.exp(rng.uniform(-30, 30, (rows, cols)))
                u = rng.normal(size=(cols, 2))*np.exp(rng.uniform(-30, 30, (cols, 1)))
                u[:, 1] *= 2.**-53
                # A tie decided by a later low word, exact cancellation, signed zeros and a subnormal.
                K[0], K[0, :3], K[1, [0, 3]] = 0., 1., (2.**300, -2.**300)
                u[:4] = (1., 0.), (2.**-53, (-1)**trial*2.**-106), (-0., 5e-324), (1., 0.)
                # The third row sums to exactly zero, later rows partly cancel and the last leaves a tiny remainder.
                back = rng.integers(0, 2, (rows, cols))
                back[:2], back[2] = 0, 1
                back[-1] = 1
                K = np.c_[K, -K*back]
                K[-1, 0] *= 1+2.**-52
                order = rng.permutation(2*cols)
                K, u = np.ascontiguousarray(K[:, order]), np.r_[u, u][order]
                np.testing.assert_array_equal(core.action(K, u, _counts=counts).view(np.uint64),
                                              core.dd_rows(*core.prod(K, u)).view(np.uint64))
        # The reference answers only when no compiled action was built.
        self.assertEqual(counts['compiled_calls'], 60 if core._compiled_action else 0)

    def test_schur_back_chunks(self):
        from contextlib import ExitStack
        from scipy import sparse

        rng = np.random.default_rng(7)
        n = 1536
        # Revisit rows across an empty middle chunk and leave rows 3..n untouched.
        cols = np.r_[0:512, 1024:n]
        matrix = sparse.csc_matrix((rng.normal(size=len(cols)), (cols % 3, cols)), shape=(n,n))
        matrix.data[1] = -0.
        x = rng.normal(size=n)*np.exp(rng.uniform(-30,30,n))
        b = rng.normal(size=n)
        b[5:7] = (0., -0.)
        den = abs(b)
        for j in range(0,n,512):
            den += abs(matrix[:,j:j+512]) @ abs(x[j:j+512])
        with patch.object(core, '_compiled_schur_acc', None):
            bw, residual = core.schur_back(matrix,x,b)
        kernel = core._compiled_schur_acc
        if kernel is None:
            self.assertEqual(core.schur_back(matrix,x,b)[0], bw)
            return

        for index in (np.int32,np.int64):
            for mapped in (False,True):
                with self.subTest(index=index, mapped=mapped), ExitStack() as stack:
                    S = matrix.copy()
                    # Assign after construction so SciPy cannot downcast the int64 fixture.
                    for name in ('data','indices','indptr'):
                        src = getattr(matrix,name)
                        dest = temp_array(stack, len(src), np.float64 if name == 'data' else index,
                                          threshold_bytes=1 if mapped else 1 << 24)
                        dest[:] = src
                        setattr(S,name,dest)
                        self.assertEqual(isinstance(dest,np.memmap),mapped)
                        self.assertTrue(dest.flags.writeable)
                    self.assertEqual(S.indptr.dtype,index)
                    self.assertEqual(S.indices.dtype,index)
                    def capture(*args):
                        status = kernel(*args)
                        self.assertEqual(status,0)
                        np.testing.assert_array_equal(args[-1].view(np.uint64),den.view(np.uint64))
                        return status
                    with patch.object(core,'_compiled_schur_acc',side_effect=capture) as call, \
                            patch.object(type(S),'__abs__',side_effect=AssertionError):
                        got, vector = core.schur_back(S,x,b)
                        call.assert_called_once()
                    self.assertEqual(got.hex(),bw.hex())
                    np.testing.assert_array_equal(vector.view(np.uint64),residual.view(np.uint64))
                    del S, dest, call

    def test_windowed_schur(self):
        from contextlib import ExitStack
        from scipy import sparse

        rng = np.random.default_rng(37)
        n = 1031
        cols = np.repeat(np.arange(n),3)
        rows = (cols+np.tile([0,3,11],n))%n
        # The first column spans three physical windows.
        cols = np.r_[cols,np.zeros(n,dtype=int)]
        rows = np.r_[rows,np.arange(n)]
        S = sparse.csc_matrix((rng.normal(size=len(rows)),(rows,cols)),shape=(n,n))
        x,b = rng.normal(size=(2,n))
        with patch.object(core,'_compiled_schur_acc',None):
            bw,residual = core.schur_back(S,x,b)
        for index in (np.int32,np.int64):
            for ram in ('rows','values','neither'):
                with self.subTest(index=index,ram=ram), ExitStack() as stack:
                    def store(array,name):
                        owner = core.BoundedMappedArray(stack,len(array),array.dtype,window_bytes=4096,
                                                        threshold_bytes=array.nbytes if name==ram else 1)
                        owner.write_slice(0,array)
                        return owner
                    T = core._WindowedCSC(S.indptr.astype(index),store(S.indices.astype(index),'rows'),
                                          store(S.data,'values'))
                    self.assertEqual((T@x).tobytes(),(S@x).tobytes())
                    for kernel in (None,core._compiled_schur_acc):
                        with patch.object(core,'_compiled_schur_acc',kernel):
                            got,vector = core.schur_back(T,x,b)
                        self.assertEqual((got.hex(),vector.tobytes()),(bw.hex(),residual.tobytes()))
                    self.assertIsNone(T.idx._active)
                    self.assertIsNone(T.values._active)

    def test_schur_back_reference_replay(self):
        from scipy import sparse

        duplicate = sparse.csc_matrix(([1.,-1.,2.],[0,0,1],[0,2,3]),shape=(2,2))
        x, b = np.array([3.,1.]), np.ones(2)
        with patch.object(core,'_compiled_schur_acc',side_effect=AssertionError):
            self.assertEqual(core.schur_back(duplicate,x,b)[0],1/3)
            core.schur_back(duplicate.tocsr(),x,b)
            eye = sparse.eye(2,format='csc')
            core.schur_back(eye,x[:,None],b[:,None])
            with np.errstate(under='raise'):
                core.schur_back(eye,x,b)

        # Row 1 has already flushed when column 700 fails.
        S = sparse.csc_matrix(([1.,1.,1.,1.e308],([0,1,1,0],[0,1,600,700])),shape=(1024,1024))
        x, b = np.ones(1024), np.ones(1024)
        def outcome(kernel,matrix):
            with warnings.catch_warnings(record=True) as seen, patch.object(core,'_compiled_schur_acc',kernel):
                warnings.simplefilter('always')
                with self.assertRaises((core.Refused,FloatingPointError)) as caught:
                    core.schur_back(matrix,x,b)
                return type(caught.exception),caught.exception.args,[(w.category,str(w.message)) for w in seen]
        for value, factor in ((1.e308,10.), (0.,np.inf)):
            S.data[-1], x[700] = value, factor
            for mode in ('raise','warn','ignore'):
                with self.subTest(value=value,mode=mode), np.errstate(over=mode,invalid=mode,under='ignore'):
                    from contextlib import ExitStack
                    expected = outcome(None,S)
                    self.assertEqual(outcome(core._compiled_schur_acc,S),expected)
                    with ExitStack() as stack:
                        idx = core.BoundedMappedArray(stack,S.nnz,S.indices.dtype,threshold_bytes=1,window_bytes=16)
                        data = core.BoundedMappedArray(stack,S.nnz,threshold_bytes=1,window_bytes=16)
                        idx.write_slice(0,S.indices)
                        data.write_slice(0,S.data)
                        T = core._WindowedCSC(S.indptr,idx,data)
                        self.assertEqual(outcome(core._compiled_schur_acc,T),expected)
                        self.assertEqual(outcome(None,T),expected)

    def check_result(self,r,geo,old,cap,source,dt):
        self.assertLessEqual(r.local_dd_bw,1e-30)
        self.assertLessEqual(r.max_pair_J,1e-14)
        self.assertLessEqual(max(r.schur_back,r.original_bw,r.g2_bw),1e-11)
        self.assertIn(r.k_used,range(5))
        load = np.asarray(old)+dt*np.asarray(source)
        np.testing.assert_allclose((load-_net(geo,r.F))/cap,r.linear_T,rtol=0,atol=1e-12)

    def test_sheared_reuse_and_oriented_transfers(self):
        shear = Q(1,4)
        for n in (2,4):
            grid,compact,cap,walls,budget = heat_fixture(n,shear)
            grid['faces'][0]['vertices_m'].reverse()
            initial,end,faces,_ = _reference(grid,n,shear,DT)
            wall = {fid:value for fid,(_,value) in walls.items()}
            source = np.zeros(len(cap))
            gradient = np.asarray(initial,float)-300.
            flux = np.array([float(f['energy']) for f in faces.values()])
            area = np.array([f['area'] for f in faces.values()])
            for geo in (compact,MH.MimeticGeometry(grid,budget=budget)):
                entry = budget.reserved_bytes
                with core.assemble(geo,1.,budget=budget) as a:
                    if n == 4:
                        # Two translated interior boxes with different temperatures.
                        at = [np.ravel_multi_index((1,j,1),(n,n,n)) for j in (1,2)]
                        left,right = (a.cells[i] for i in at)
                        self.assertEqual(*a.cells.k_off[at])
                        self.assertFalse(left.K.flags.writeable)
                        self.assertFalse(np.array_equal(left.c,right.c))
                        self.assertFalse(np.array_equal(left.ids,right.ids))
                    def run(p,slope):
                        state = (300.+slope*gradient)*cap
                        boundary = {key:300.+slope*(v-300.) for key,v in wall.items()}
                        with core.solve(p,state,source,boundary) as r:
                            self.check_result(r,geo,state,cap,source,DT)
                            truth = 300.+slope*(np.array(end,float)-300.)
                            np.testing.assert_allclose(r.linear_T,truth,rtol=0,atol=1e-12)
                            self.assertLessEqual(max(abs(r.F-slope*flux)/area/DT),1e-12)
                            return r.F.tobytes(),r.linear_T.tobytes()
                    with core.prepare(a,cap,DT,_kinds(wall)) as p:
                        same = {s:run(p,s) for s in (1,-1)}
                    for s in same:
                        with core.prepare(a,cap,DT,_kinds(wall)) as fresh:
                            self.assertEqual(run(fresh,s),same[s])
                self.assertEqual(budget.reserved_bytes,entry)

    def test_split_shell(self):
        budget = WorkBudget(2<<30)
        cells,faces,compact,_ = _shell_geometry(_shell_fixture(4,True,budget),Q(25),budget)
        _shell_polynomials(cells,faces)
        _shell_radial_cells(cells,faces)
        cap = np.array([float(_decode(c['volume_m3'])) for c in cells])
        area = np.array([f['area'] for f in faces.values()])
        zero = np.zeros(len(cap))
        refs = {name:_shell_radial_reference(cells,faces,name,DT) for name in ('steady','mode')}
        native = MH.MimeticGeometry(compact.legacy_record().value,budget=budget)
        for geo in (compact,native):
            with core.assemble(geo,1.,budget=budget) as a:
                exposed = [k for k,f in faces.items() if f['second'] is None]
                with core.prepare(a,cap,DT,_kinds(exposed)) as p:
                    for field in ('affine','quadratic'):
                        truth = np.array([float(c[field]) for c in cells])
                        wall = {k:float(300+faces[k][field]) for k in exposed}
                        q = np.array([float(f[field+'_power']) for f in faces.values()])/area
                        with core.solve(p,truth*cap,zero,wall) as r:
                            self.check_result(r,geo,truth*cap,cap,zero,DT)
                            t_max = max(abs(r.linear_T-truth))
                            q_max = max(abs(r.F/DT/area-q))
                            with self.subTest(field=field,compact=geo is compact):
                                self.assertLessEqual(t_max,1e-12)
                                self.assertLessEqual(q_max,1e-12 if field=='affine' else 1e-9*max(abs(q)))
                wall = {k:float(faces[k]['physical']) for k in exposed if faces[k]['role']!='symmetry'}
                insulated = [j for j,f in enumerate(faces.values()) if f['role']=='symmetry']
                with core.prepare(a,cap,DT,_kinds(wall)) as p:
                    for name,(start,end,energy,_) in refs.items():
                        initial = np.array(list(map(float,map(_shell_mid,start))))
                        old = initial*cap
                        with core.solve(p,old,zero,wall) as r:
                            self.check_result(r,geo,old,cap,zero,DT)
                            self.assertTrue(insulated)
                            self.assertTrue(np.all(r.F[insulated]==0.))
                            groups = self.physical(name,r,initial,end,energy,faces,area,cap)
                            self.assertLessEqual(groups['temperature'],.001)

    def physical(self,name,r,initial,end,energy,faces,area,cap):
        # A single coarse mesh cannot certify convergence. Include reference
        # widths and report any group outside the physical target explicitly.
        def interval(pair):
            return float(_shell_mid(pair)),float((pair[1]-pair[0])/2)
        T,U = np.array(list(map(interval,end))).T
        F,W = np.array([interval(energy[k]) for k in faces]).T
        ref = F/(DT*area)
        err = (abs(r.F-F)+W)/(DT*area)
        roles = np.array([f['role'] for f in faces.values()])
        groups = {'temperature':_rms(abs(r.linear_T-T)+U,cap)/np.ptp(initial)}
        for key in ('interior','wall','inner','outer'):
            take = roles==key if key!='wall' else roles!='interior'
            lower = np.maximum(0.,abs(ref[take])-W[take]/(DT*area[take]))
            groups[key] = _rms(err[take],area[take])/_rms(lower,area[take])
        self.assertTrue(all(math.isfinite(v) for v in groups.values()))
        print(name,'n=4 coarse flux diagnostic, relative RMS including uncertainty',groups,
              'outside 0.1%',[k for k,v in groups.items() if v>.001],
              'peak density error',float(err.max()),flush=True)
        return groups

    def check_face_counts(self,geo):
        counts = core._face_counts(len(geo._incidence),sum(len(c[2]) for c in geo._cells))
        self.assertEqual(counts,tuple(sum(len(row)==n for row in geo._incidence) for n in (2,1)))

    def check_local_bytes(self,p):
        blocks = p.top.blocks
        self.assertEqual(sum(8*len(b.L)**2 for b in blocks),sum(b.ff[0].nbytes for b in blocks))
        self.assertEqual(sum(12*len(b.L) for b in blocks),
                         sum(b.d.nbytes+b.ff[1].nbytes for b in blocks))

    def test_frontier_release(self):
        budget = WorkBudget(1<<20)
        with core._ResizableLease(budget,category='heat-hho-quadrature') as lease:
            frontier = core.closure._FrontierLease(lease)
            frontier.reserve_at_least(700000)
            high = budget.reserved_bytes
            self.assertGreaterEqual(high,700000)
            frontier.trim(600000)
            self.assertEqual(budget.reserved_bytes,high)
            with self.assertRaises(MemoryLimitError):
                frontier.reserve_at_least((1<<20)+1)
            self.assertEqual(budget.reserved_bytes,high)
            frontier.trim(12000)
            self.assertEqual(budget.reserved_bytes,12000)
            frontier.trim(0)
            self.assertEqual(budget.reserved_bytes,0)

    def test_flat_interleaved_pairs(self):
        from contextlib import ExitStack

        # Two disjoint components. The first has three forward faces and one reversed.
        first = np.array([0,2,0,1,0])
        last = np.array([1,3,1,0,1])
        order = np.array([2,4,1,0,3])
        budget = WorkBudget(256 << 20)
        owned = [np.flatnonzero((first == i) | (last == i)) for i in range(4)]
        cells = core.closure._CellTable(4, sum(map(len, owned)), max(map(len, owned)))
        data = np.concatenate([part.ravel() for ids in owned for part in core.closure._half(np.eye(10+6*len(ids)))])
        for i, ids in enumerate(owned):
            start = cells.ids_ptr[i]
            cells.ids_ptr[i+1] = start+len(ids)
            cells.ids_data[start:start+len(ids)] = ids
            cells.k_off[i] = sum(core.closure._half_size(10+6*len(v)) for v in owned[:i])
        cells.m[:] = np.eye(10)[0]
        data.flags.writeable = False
        cells.bind(core.NS(is_ram=True, shape=data.shape, ram_view=lambda lo, hi: data[lo:hi]))
        a = core.NS(cells=cells, first=first, last=last, open_faces=np.arange(5), walls={}, budget=budget)
        cap = np.array([16.-len(ids) for ids in owned])
        groups = [set(pair) for pair in zip(first[order], last[order], strict=True)]
        supports = [core.modes(np.array([k for k,g in enumerate(groups) if g & pair]))
                    for pair in groups]
        fill = core._fill

        def check_fill(top, *args):
            rows = top.idx.ram_view(0, int(top.ptr[-1]))
            for col, position in enumerate(top.diagonal):
                np.testing.assert_array_equal(rows[top.ptr[col]:top.ptr[col+1]], supports[col//6])
                self.assertEqual(rows[position], col)
            return fill(top, *args)

        with ExitStack() as stack:
            with ExitStack() as hot:
                hot.enter_context(patch.object(core, 'region_order', return_value=order))
                hot.enter_context(patch.object(core, '_fill', check_fill))
                for cls, name in ((core._BlockView, '__init__'), (core.closure._CellView, '__init__'),
                                  (core._OverlapTable, '__getitem__'),
                                  (core._FactorBlocks, '__getitem__')):
                    hot.enter_context(patch.object(cls, name, side_effect=AssertionError('hot view')))
                p = stack.enter_context(core.prepare(a, cap, 1., {}))
                # Each owner eliminates one mean with diagonal 16 and coupling -1.
                expected = 2.*np.eye(30)
                for j, support in enumerate(supports):
                    expected[support[::6], 6*j] -= 2./16
                np.testing.assert_array_equal(p.S.toarray(), expected)
                with core.solve(p, 300.*cap, np.zeros(4), {}) as result:
                    np.testing.assert_array_equal(result.F, np.zeros(5))
                    np.testing.assert_array_equal(result.linear_T, np.full(4, 300.))
            np.testing.assert_array_equal(p.top.overlap[0][2], core.modes(np.array([3,0,1])))
            for table in (p.top.blocks, p.top.overlap, p.factors.blocks):
                with self.assertRaises(IndexError):
                    table[len(table)]
                with self.assertRaises(IndexError):
                    table[-len(table)-1]
                self.assertEqual(len(list(table)), len(table))
                self.assertEqual(len(table[::-1]), len(table))
            np.testing.assert_array_equal(p.top.blocks[-1].ids, cells[-1].ids)
            self.assertFalse(cells[-1].K.flags.writeable)
            self.assertEqual(len(cells[1:3]), 2)
            with self.assertRaises(IndexError):
                cells[len(cells)]
            np.testing.assert_array_equal(p.factors.blocks[-1][0], p.top.overlap[-1][2])
        self.assertEqual(budget.reserved_bytes, 0)

        # Force seven columns in the wide group and exercise the reverse gather.
        charges = {}
        resize = core._ResizableLease.resize

        def track(lease, count):
            resize(lease, count)
            if lease.category in ('heat-hho-twolevel-pairs', 'heat-hho-coarse-work'):
                charges.setdefault(lease, []).append(count)

        def spectrum(a, b):
            return (np.arange(len(a)) >= 7).astype(float), np.eye(len(a))

        with (patch.object(core, 'eigh', spectrum), patch.object(core._ResizableLease, 'resize', track),
              patch.object(core, 'region_order', return_value=order), core.prepare(a, cap, 1., {}) as p):
            packed = p.factors.blocks
            self.assertEqual(max(np.diff(packed.k_offsets)), 7)
            retained, = (v for lease, v in charges.items() if lease.category == 'heat-hho-twolevel-pairs')
            self.assertLess(retained[0], retained[1])
            self.assertEqual(retained[1], packed.lu_data.nbytes + packed.piv_data.nbytes
                             + packed.P_data.nbytes + 16*len(packed) + 65536)
            m = len(packed)
            self.assertIn([8*m+4096, 8*len(cells)+48*m+4096, 16*m+4096, 0], charges.values())
        self.assertEqual(budget.reserved_bytes, 0)

    def test_mixed_solve_workspace(self):
        # Ten isolated insulated cubes and two neighbours sharing one face.
        blocks = core.NS(total_l=12*46-12, faces_data=range(2))
        p = core.NS(mask=range(71), cap=range(12), width=46, stencils={},
                    top=core.NS(n=6, blocks=blocks))
        common = 96*71 + 128 + 8*12
        loads = 8*12*46 + 128*12 + 64
        self.assertEqual(core._solve_bytes(p), common + loads + 48*6 + 128*46**2 + 65536)

    def test_solve_workspace_unwind(self):
        from atlas_tectonics.regional import multigrid3d
        _, geo, cap, walls, budget = heat_fixture(2, Q(1, 4))
        wall = {k: v for k, (_, v) in walls.items()}
        entry = budget.reserved_bytes
        with (core.assemble(geo, 1., budget=budget) as a,
              core.prepare(a, cap, DT, _kinds(walls), coarse_policy=dict(force_l2=True)) as p):
            before = budget.reserved_bytes
            for module, name in ((core.closure, 'wall_modes'), (core, '_original'),
                                 (core, '_sweep'), (multigrid3d, 'fgmres_dr')):
                for error in (MemoryLimitError, CancelledError):
                    with self.subTest(stage=name, error=error), patch.object(module, name, side_effect=error):
                        with self.assertRaises(error) as caught:
                            with core.solve(p, np.arange(len(cap), dtype=float), np.zeros(len(cap)), wall):
                                self.fail('missing solve failure')
                        _drop_preserved_workspaces(caught.exception)
                        self.assertEqual(budget.reserved_bytes, before)
        self.assertEqual(budget.reserved_bytes, entry)

    def test_staged_workspace_unwind(self):
        _,geo,cap,walls,budget = heat_fixture(2,Q(1,4))
        entry = budget.reserved_bytes
        for module,name in ((core.closure,'_cell'),(core,'_topology'),
                            (core,'_fill'),(core,'_pair_modes'),(core,'_coarse_matrix'),
                            (core.L2,'_combine'),(core.closure,'stencils')):
            for error in (MemoryLimitError,CancelledError):
                with self.subTest(stage=name,error=error), patch.object(module,name,side_effect=error):
                    try:
                        with core.assemble(geo,1.,budget=budget) as a:
                            with core.prepare(a,cap,DT,_kinds(walls),coarse_policy=dict(force_l2=True)):
                                self.fail('missing stage failure')
                    except error as exc:
                        self.assertGreater(budget.reserved_bytes,entry)
                        _drop_preserved_workspaces(exc)
                    self.assertEqual(budget.reserved_bytes,entry)

        # Cancel at the first pack checkpoint, after admitting the packed copy.
        resize = core._ResizableLease.resize
        charges = []

        def track(lease, count):
            resize(lease, count)
            if lease.category == 'heat-hho-twolevel-pairs':
                charges.append((lease, count))

        def interrupt():
            return len(charges) == 2

        with patch.object(core._ResizableLease, 'resize', track):
            try:
                with core.assemble(geo, 1., budget=budget) as a:
                    with core.prepare(a, cap, DT, _kinds(walls), cancel=interrupt, coarse_policy=dict(force_l2=True)):
                        self.fail('missing pack cancellation')
            except CancelledError as exc:
                (lease, before), (grown, after) = charges
                self.assertIs(lease, grown)
                self.assertGreater(after, before)
                self.assertEqual(lease.count, after)
                self.assertGreater(budget.reserved_bytes, entry)
                _drop_preserved_workspaces(exc)
                # The enclosing preparation owns both the base and the growth.
                self.assertTrue(lease.closed)
                self.assertEqual(lease.count, 0)
                self.assertEqual(budget.reserved_bytes, entry)

    def test_thin_cell_and_closed_source(self):
        grid = _sheared_grid(1,Q(0),indexed=True)
        cell = grid['cells'][0]
        thin = Q(1,4096)
        def compress(point):
            point[2] = MH._enc(thin*MH._q(point[2]))
        compress(cell['centroid_m'])
        cell['volume_m3'] = MH._enc(thin)
        for f in grid['faces']:
            compress(f['centroid_m'])
            for v in f['vertices_m']:
                compress(v)
            for axis in (0,1):
                f['area_vector_m2'][axis] = MH._enc(thin*MH._q(f['area_vector_m2'][axis]))
        budget = WorkBudget(1<<28)
        geo = MH.MimeticGeometry(grid,budget=budget)
        self.check_face_counts(geo)
        with core.assemble(geo,1.,budget=budget) as a:
            self.assertTrue(a.cells[0].hp)
            with core.prepare(a,[1.],.5,{}) as p:
                self.check_local_bytes(p)
                with core.solve(p,[300.],[2.],{}) as r:
                    self.check_result(r,geo,[300.],np.ones(1),[2.],.5)
                    self.assertEqual((r.k_used, r.direct_coarse_solver['route']), (0, 'empty'))
                    self.assertTrue(np.all(r.F==0.))
                    self.assertAlmostEqual(r.linear_T[0],301.,places=12)

    def test_bent_cell_weights_faces_from_its_metric_point(self):
        # An L-shaped prism. Its centroid (1.1, 1.1) lies behind the two faces that meet at the inner corner.
        H = core.closure
        corners = [(0, 0), (3, 0), (3, 1), (1, 1), (1, 3), (0, 3)]
        rows = [([(*p, z) for p in corners], (Q(11, 10), Q(11, 10), z), (0, 0, 5*(2*z-1))) for z in (0, 1)]
        for (x, y), (u, v) in zip(corners, corners[1:]+corners[:1], strict=True):
            rows.append(([(x, y, 0), (u, v, 0), (u, v, 1), (x, y, 1)], (Q(x+u, 2), Q(y+v, 2), Q(1, 2)), (v-y, x-u, 0)))

        def geometry(point, budget):
            enc = lambda p: [MH._enc(Q(x)) for x in p]
            faces = [dict(face_id=str(j), centroid_m=enc(centre), area_vector_m2=enc(area), owners=['L'],
                          vertices_m=list(map(enc, ring))) for j, (ring, centre, area) in enumerate(rows)]
            cell = dict(cell_id='L', volume_m3=MH._enc(Q(5)), centroid_m=enc(point), faces=[[f['face_id'], 1] for f in faces])
            return MH.MimeticGeometry(dict(schema='test.mimetic-metric.v1', cells=[cell], faces=faces), budget=budget)

        budget, seen, cell = WorkBudget(1 << 28), [], H._cell
        with patch.object(H, '_cell', lambda *a: seen.append(cell(*a)) or seen[-1]), \
                core.assemble(geometry([Q(1, 2)]*3, budget), 1., budget=budget) as a:
            K = np.array(a.cells[0].K)
        _, _, _, links, frame, _ = seen[0]
        cones, heights = (np.array([float(link[k]) for link in links]) for k in (3, 4))
        np.testing.assert_allclose(cones, [2.5, 2.5, 3.3, 1.9, -.2, -.2, 1.9, 3.3], rtol=1e-15)
        np.testing.assert_array_equal(heights, [2.5, 2.5, 1.5, 2.5, 1, 1, 2.5, 1.5])
        spectrum = np.linalg.eigvalsh(K)
        self.assertGreater(spectrum[1], 1e6*abs(spectrum[0]))      # only a constant carries no heat

        # Exact flux of 7 + g.(x - centroid), in the cell's and the faces' own bases.
        g = np.array([2., -3., 5.])
        value, flux = [np.concatenate(([7.], np.linalg.solve(frame.T, g), np.zeros(6)))], [np.zeros(10)]
        with H.g.context(precision=H.BITS):
            arm = H._Basis(True, None, H._Directed())
            for f, sign, off, *_ in links:
                p = arm.quadrature(f)
                y = (p.y+np.array(off, object)).astype(float)
                value.append(p.project.astype(float)@(7+y@g))
                flux.append(sign*float(p.A)*(p.n.astype(float)@g)*p.M[0].astype(float))
        np.testing.assert_allclose(K@np.concatenate(value), np.concatenate(flux), rtol=0, atol=1e-11*abs(K).max())

        with self.assertRaisesRegex(H.Refused, 'nonpositive star height'):
            with core.assemble(geometry([Q(11, 10), Q(11, 10), Q(1, 2)], budget), 1., budget=budget):
                pass

    def test_certified_bent_cell_matches_the_exact_route(self):
        # The L-shaped prism again, tilted and stretched by thirds and sevenths so that no result is a round number.
        H = core.closure
        mpq, I = H.g.mpq, H._Directed()
        ring = [(0, 0), (3, 0), (3, 1), (1, 1), (1, 3), (0, 3)]
        flat = [([(*p, z) for p in ring[::2*z-1]], (mpq(11, 10), mpq(11, 10), z)) for z in (0, 1)]
        for (x, y), (u, v) in zip(ring, ring[1:]+ring[:1], strict=True):
            flat.append(([(x, y, 0), (u, v, 0), (u, v, 1), (x, y, 1)], (mpq(x+u, 2), mpq(y+v, 2), mpq(1, 2))))
        for turn in (1, -1):
            rows = [[mpq(8*turn, 7), mpq(1, 3), mpq(1, 5)], [mpq(1, 11), mpq(9, 7), mpq(1, 13)], [mpq(1, 17), mpq(1, 19), mpq(10, 9)]]
            shift = mpq(1, 23), mpq(2, 29), mpq(3, 31)
            move = lambda p: tuple(H.F.dot(row, p)+s for row, s in zip(rows, shift, strict=True))
            faces, star, point = [], [], move((mpq(1, 2),)*3)
            for corners, centre in flat:
                points, centre = list(map(move, corners)), move(centre)
                edges = [H.F.sub(p, points[0]) for p in points[1:]]
                area = tuple(turn*sum(x)/2 for x in zip(*(H.F.cross(*e) for e in pairwise(edges)), strict=True))
                star.append(H.F.dot(area, H.F.sub(centre, point)))
                raw = centre, area, tuple(points), 1, ('test', 'wall'), None
                faces.append(H._face(raw, len(faces), ((0, 1),), I, None))
            cell = [sum(star)/3, point, list(range(8)), [1]*8]
            with self.subTest(turn=turn):
                with patch.object(H, '_recover', side_effect=AssertionError):
                    got = H._cell(cell, faces, I, None)
                self.assertFalse(any(hasattr(f, 'C') for f in faces))
                with patch.object(H, '_interval_cell', side_effect=H._Ambiguous):
                    ref = H._cell(cell, faces, I, None)
                self.assertEqual(sum(link[3] < 0 for link in got[3]), 2)
                self.assertTrue(got[-1])
                for k in (0, 1, 2, 4):
                    self.assertEqual(got[k].tobytes(), ref[k].tobytes())
                for a, b in zip(got[3], ref[3], strict=True):
                    self.assertEqual((a[0], a[1], H._target_bytes((*a[2], *a[3:]))), (b[0], b[1], H._target_bytes((*b[2], *b[3:]))))

    def test_lone_cell_cartesian_wall(self):
        # The owner is the only donor, so the fallback finds no stencil.
        grid = _sheared_grid(1,indexed=True)
        grid['faces'][0].update(geometry_kind='cartesian',boundary_role='separate')
        budget = WorkBudget(1<<28)
        geo = MH.MimeticGeometry(grid,budget=budget)
        entry = budget.reserved_bytes
        with core.assemble(geo,1.,budget=budget) as a:
            wall = {a.face_ids[j]:300. for j in a.walls}
            with core.prepare(a,[1.],DT,_kinds(wall)) as p:
                self.assertIsNone(p.stencils[0])
                with core.solve(p,[300.],[0.],wall) as result:
                    self.assertEqual(result.routes[0],'mean')
        self.assertEqual(budget.reserved_bytes,entry)

    def test_stencil_funding(self):
        # Sixty-four walls on one vertex: the neighbour sets are admitted before they grow.
        H,d = core.closure,64
        wall = NS(ring=(0,),role='hub',c=np.zeros(3),lo=np.zeros(3),mu=np.zeros(6))
        ends = np.zeros(d,int)
        assembly = NS(first=ends,last=ends,cells=H._CellTable(1,1,1),walls=[wall]*d)
        for size,error,cancel in ((1<<19,MemoryLimitError,None),(1<<21,CancelledError,lambda:True),
                                  (1<<21,None,None)):
            budget = WorkBudget(size)
            with (core._ResizableLease(budget,category='heat-hho-condense') as scratch,
                  core._ResizableLease(budget,category='heat-hho-operator') as kept,
                  patch.object(H,'_stencil',return_value=None) as fit):
                if error:
                    with self.assertRaises(error):
                        H.stencils(assembly,np.arange(d),cancel,scratch,kept)
                    fit.assert_not_called()
                    if cancel:
                        # Polled at the first wall, with the neighbour sets already charged.
                        self.assertGreaterEqual(scratch.count,96*(d+1))
                else:
                    found = H.stencils(assembly,np.arange(d),None,scratch,kept)
                    self.assertEqual(list(found),list(range(d)))
                    # Scratch stays charged for the caller to close; unfitted walls add nothing.
                    self.assertGreaterEqual(scratch.count,96*(d+1))
                    self.assertEqual(kept.count,512+128*d)
                    self.assertGreaterEqual(kept.count,sys.getsizeof(found))
            self.assertEqual(budget.reserved_bytes,0)

    def test_stencil_retained_refusal(self):
        # A kept stencil is admitted before it is built; a refusal part-way unwinds both leases.
        H,budget,small = core.closure,WorkBudget(1<<30),WorkBudget(256<<10)
        geo = MH.MimeticGeometry(_sheared_grid(4,indexed=True),budget=budget)
        with core.assemble(geo,1.,budget=budget) as a:
            entry = budget.reserved_bytes
            with (core._ResizableLease(budget,category='heat-hho-condense') as scratch,
                  core._ResizableLease(small,category='heat-hho-operator') as kept,
                  patch.object(H,'_stencil',wraps=H._stencil) as fit):
                with self.assertRaises(MemoryLimitError):
                    H.stencils(a,np.fromiter(a.walls,int),None,scratch,kept)
                self.assertTrue(0<fit.call_count<len(a.walls))
            self.assertEqual((budget.reserved_bytes,small.reserved_bytes),(entry,0))

    def test_role_isolation_and_load_jump(self):
        grid = _sheared_grid(4,indexed=True)
        # One distinct planar face has no same-role wall neighbours.
        grid['faces'][0].update(geometry_kind='cartesian',boundary_role='separate')
        budget = WorkBudget(1<<30)
        geo = MH.MimeticGeometry(grid,budget=budget)
        with core.assemble(geo,1.,budget=budget) as a:
            wall = {a.face_ids[j]:300. for j in a.walls}
            with core.prepare(a,np.ones(len(a.cells)),DT,_kinds(wall)) as p:
                v = p.stencils[0]
                self.assertEqual(v.route,'fcell2')
                self.assertTrue(np.all(v.ids>=len(a.first)))
                # Donors are the owner and every cell within two faces of it.
                self.assertFalse(hasattr(a,'neighbours'))
                across = [set() for _ in a.cells]
                for left,right in zip(a.first.tolist(),a.last.tolist(),strict=True):
                    across[left].add(right)
                    across[right].add(left)
                donors = {int(a.first[0])}
                for _ in range(2):
                    donors |= set().union(*(across[i] for i in donors))
                self.assertGreater(len(donors),len(across[int(a.first[0])])+1)
                np.testing.assert_array_equal(v.ids-len(a.first),sorted(donors))
                self.assertFalse(any(0 in s.ids for j,s in p.stencils.items() if j and s))
                old = np.full(len(a.cells),300.)
                with core.solve(p,old,np.zeros_like(old),wall) as result:
                    self.assertEqual(result.routes[0],'fcell2')
                # Force a resolvable jump by perturbing one donor, outside the
                # span of the fitted columns, without changing the geometry.
                for route,threshold in (('fcell2',.05),('p2',.25)):
                    for key,s in p.stencils.items():
                        if not s or s.route!=route or s.detector is None:
                            continue
                        residual = np.eye(len(s.support))-s.detector.X@s.detector.A
                        if abs(residual).max()>threshold:
                            j = key
                            donor = s.support[np.unravel_index(abs(residual).argmax(),residual.shape)[1]]
                            break
                    else:
                        self.fail('missing jump control '+route)
                    data = np.full(len(a.first)+len(old),300.)
                    data[donor] += 100.
                    jumped = {a.face_ids[t]:data[t] for t in a.walls}
                    with core.solve(p,data[len(a.first):],np.zeros_like(old),jumped) as result:
                        self.assertEqual(result.routes[j],'mean')

    def test_planar_fallback_and_overshoot(self):
        grid,geo,cap,_,budget = heat_fixture(2,Q(1,4))
        # Three untagged faces on the lower z plane give a determined
        # tangential slope with no extra faces to use for a residual test.
        keys = [c['faces'][4][0] for c in grid['cells'] if c['index'][2]==0][:3]
        old = np.asarray(cap)*300.
        source = np.arange(len(cap),dtype=float)
        with core.assemble(geo,1.,budget=budget) as a:
            j = a.face_ids.index(keys[0])
            with core.prepare(a,cap,DT,_kinds(keys)) as p:
                self.assertEqual(p.stencils[j].route,'p1')
                self.assertIsNone(p.stencils[j].detector)
                with self.assertRaisesRegex(core.Refused,'missing temperature') as caught:
                    with core.solve(p,old,source,{}):
                        self.fail('missing temperature accepted')
                _drop_preserved_workspaces(caught.exception)
                wall = dict.fromkeys(keys,300.)
                with core.solve(p,old,source,wall) as r:
                    self.check_result(r,geo,old,cap,source,DT)
                    self.assertEqual(r.routes[j],'p1')
                # The two unit rises extrapolate below the central face by
                # more than half the observed span at its far corner.
                wall[keys[1]] = wall[keys[2]] = 301.
                with core.solve(p,old,source,wall) as r:
                    self.check_result(r,geo,old,cap,source,DT)
                    self.assertEqual(r.routes[j],'mean')

    def test_mapped_assembly_escape(self):
        _,geo,cap,_,budget = heat_fixture(2,Q(1,4))
        entry = budget.reserved_bytes
        files = []
        temporary = core.TemporaryFile
        def opened():
            files.append(temporary())
            return files[-1]
        with patch.object(core,'TemporaryFile',opened), patch.object(core,'_K_THRESHOLD',1):
            try:
                with core.assemble(geo,1.,budget=budget,cancel=lambda:bool(files)):
                    self.fail('cancelled assembly yielded')
            except CancelledError as error:
                self.assertGreater(budget.reserved_bytes,entry)
                self.assertFalse(files[0].closed)
                _drop_preserved_workspaces(error)
            self.assertTrue(files[0].closed)
            try:
                with core.assemble(geo,1.,budget=budget) as a:
                    store = a.K_store
                    with core.prepare(a,cap,DT,{},cancel=lambda:store._active is not None):
                        self.fail('cancelled preparation yielded')
            except CancelledError as error:
                mm = store._active._mapping
                self.assertFalse(files[1].closed or mm.closed)
                _drop_preserved_workspaces(error)
            self.assertTrue(files[1].closed and mm.closed)
        self.assertEqual(budget.reserved_bytes,entry)

    def test_block_store_is_allocated_once(self):
        # A store past the meter's margin: a buffer that grew to it would be refused at a reading.
        from atlas_shared.execution import process_meter as METER
        from atlas_tectonics._private.integration.heat.meter_policy import HEAT

        def geometry(nc, degree):
            cells = [(None, None, list(range(i*degree, (i+1)*degree))) for i in range(nc)]
            return NS(_cells=cells, _incidence=[[(j//degree,)] for j in range(nc*degree)], _encoded=None,
                      _face_ids=list(range(nc*degree)))

        def build(reuse):
            def run(geo, k, append, *rest):
                table, start = rest[-1], None
                for i, cell in enumerate(geo._cells):
                    n = 10+6*len(cell[2])
                    if start is None or not reuse:
                        start = append(np.full((n, n), float(i)))
                    table.k_off[i], table.ids_ptr[i+1] = start, table.ids_ptr[i]+len(cell[2])
                    meter.read()
                return {}
            return run

        budget = WorkBudget(16 << 30)
        meter = METER.open(budget, HEAT)
        if meter is None:
            self.skipTest('requires a supported heat process meter')
        try:
            for nc, reuse in ((90, False), (90, True)):
                geo = geometry(nc, 150)
                size = core.closure._half_size(910)
                self.assertGreater(8*nc*size, METER.MARGIN)
                with patch.object(core.closure, 'build', build(reuse)), core.assemble(geo, 1., budget=budget) as a:
                    self.assertTrue(a.K_store.is_ram and a.K_store.readonly)
                    self.assertFalse(a.K_store.ram_view(0, 1).base.flags.writeable)
                    self.assertEqual(a.K_store.shape[0], size if reuse else nc*size)
                    for i in (0, nc-1):
                        self.assertTrue((a.cells.K_view(i) == (0. if reuse else i)).all())
                self.assertEqual(meter.bursts, [])
        finally:
            METER.finish(meter)
        self.assertEqual(budget.reserved_bytes, 0)

    def _accumulate(self, S, groups):
        faces = np.arange(len(S) // 6, dtype=np.int32)
        count = len(groups)
        ov = core._OverlapTable(np.zeros(count, np.int32), np.arange(1, count + 1),
                                np.cumsum([0] + list(map(len, groups))),
                                np.concatenate(groups).astype(np.int32))
        ov.allocate_correction()
        acc = NS(top=NS(overlap=ov), inc_ptr=[0, count], inc_pairs=np.arange(count),
                 inverse=np.empty(len(S), np.int32), raw_data=np.zeros_like(ov.corr_data),
                 neumann_data=np.zeros_like(ov.corr_data))
        block = S + 1.
        before = S.tobytes(), block.tobytes()
        core._accumulate_pairs(acc, 0, core.modes(faces), S, block, None)
        self.assertEqual(before, (S.tobytes(), block.tobytes()))
        return acc, block, faces

    def _pairs(self, S, groups):
        acc, block, faces = self._accumulate(S, groups)
        ov = acc.top.overlap
        sym = .5 * (S + S.T)
        for j, group in enumerate(groups):
            p = core.modes(np.array(group))
            other = core.modes(np.setdiff1d(faces, group))
            pp = np.ix_(p, p)
            expected = sym[pp]
            if other.size:
                oo, op = sym[np.ix_(other, other)], sym[np.ix_(other, p)]
                try:
                    X = core.cho_solve(core.cho_factor(oo), op)
                except np.linalg.LinAlgError:
                    X = core.lu_solve(core.lu_factor(oo), op)
                expected -= op.T @ X
            slot = slice(*ov.sq_ptr[j:j+2])
            self.assertEqual(ov.corr_data[slot].tobytes(), block[pp].tobytes())
            self.assertEqual(acc.raw_data[slot].tobytes(), S[pp].tobytes(order='F'))
            self.assertEqual(acc.neumann_data[slot].tobytes(), expected.tobytes())

    def test_pair_complement_recovery(self):
        for group in ([0], [0, 2]):
            S = np.eye(18)
            S[6:9, 6:9] = [[4, 2, 0], [2, 0, 1], [0, 1, 2]]
            S[6:9, :3] = S[:3, 6:9] = np.eye(3)
            self._pairs(S, [group])

    def test_pair_complement_refusals(self):
        S = np.eye(12)
        S[6, 6] = 0.
        with warnings.catch_warnings(), self.assertRaises(core.Refused) as caught:
            warnings.simplefilter('ignore', LinAlgWarning)
            self._accumulate(S, [[0]])
        self.assertEqual(caught.exception.args, (('singular complement', 0, 0),))
        for index, value in (((6, 6), np.nan), ((6, 0), np.inf)):
            S = np.eye(12)
            S[index] = value
            with self.assertRaises(core.Refused) as caught:
                self._accumulate(S, [[0]])
            self.assertEqual(caught.exception.args, (('local complement', 0, 0),))
            self.assertIsInstance(caught.exception.__cause__, ValueError)

    def test_pair_nonfinite_selected_block(self):
        S = np.eye(12)
        S[0, 0] = np.nan
        S[6, 6] = 2.
        S[6, 1] = S[1, 6] = 1.
        self._pairs(S, [[0]])
        self._pairs(S[:6, :6], [[0]])

    def test_half_of_each_stiffness_block(self):
        rng = np.random.default_rng(1)
        for n in (10, 16, 17, 46, 910):
            K = rng.random((n, n))
            K += K.T
            K[-1, 0] = np.nextafter(K[0, -1], 9.)       # the two halves of an ordinary block round apart
            kept = np.concatenate([part.ravel() for part in core.closure._half(K)])
            self.assertEqual(len(kept), core.closure._half_size(n))
            self.assertLessEqual(2*len(kept), n*(n+core.closure._BLOCK))
            whole = core.closure._whole(kept, n)
            np.testing.assert_array_equal(np.triu(whole), np.triu(K))
            if n > core.closure._BLOCK:
                self.assertEqual(whole[-1, 0], K[0, -1])

    def test_split_stiffness_blocks(self):
        _,geo,cap,_,budget = heat_fixture(2,Q(1,4))
        entry = budget.reserved_bytes
        def solve(limit,window,stage=512):
            from contextlib import ExitStack
            with ExitStack() as stack:
                for key,value in (('_K_THRESHOLD',limit),('_MAP_BYTES',limit),('_K_WINDOW',window),
                                  ('_S_WINDOW',window),('_FILL_STAGE_BYTES',stage)):
                    stack.enter_context(patch.object(core,key,value))
                a = stack.enter_context(core.assemble(geo,1.,budget=budget))
                self.assertEqual(a.K_store.is_ram,limit>1)
                cells = [cell.K.tobytes() for cell in a.cells]
                gather = stack.enter_context(patch.object(a.K_store,'copy_into',wraps=a.K_store.copy_into))
                factor = stack.enter_context(patch.object(core,'splu',wraps=core.splu))
                burst = stack.enter_context(patch.object(core.METER,'burst',wraps=core.METER.burst))
                p = stack.enter_context(core.prepare(a,cap,DT,{}))
                self.assertIsNone(a.K_store._active)
                C,blocks,ptr,sizes = factor.call_args.args[0],p.factors.blocks,p.S.indptr,[0]
                for j in range(len(blocks) if limit == 1 else 0):
                    (g,k),mode = blocks.basis(j).shape,blocks.overlap.eg_view(j)[0]
                    n = int(ptr[mode+1]-ptr[mode])
                    sizes.append(n*ptr.itemsize+8*(n*g+n*k+g*k))
                # Only a matrix on disk is copied into owned arrays, and the meter is told their size.
                self.assertEqual(burst.call_args_list.count(((budget,752*C.nnz+1024*C.shape[0]+max(sizes)),)),1)
                if window == 4096:
                    self.assertEqual(gather.call_count,len(cap))
                gather.reset_mock()
                if limit == 1:
                    self.assertIsInstance(p.S,core._WindowedCSC)
                    data = p.S.values.read_slice(0,p.S.nnz,max_copy_bytes=8*p.S.nnz)
                else:
                    data = p.S.data
                old = np.arange(len(cap),dtype=float)
                with core.solve(p,old,np.zeros_like(old),{}) as result:
                    self.assertIsNone(a.K_store._active)
                    if limit == 1:
                        self.assertIsNone(p.S.idx._active)
                        self.assertIsNone(p.S.values._active)
                    if window == 4096:
                        # The overlap correction reuses the preparation pass.
                        self.assertEqual(gather.call_count,(3+result.k_used)*len(cap))
                    return (cells,data.tobytes(),p.d.tobytes(),C.data.tobytes(),C.indices.tobytes(),
                            C.indptr.tobytes(),result.F.tobytes(),result.linear_T.tobytes(),result.k_used)
        baseline = solve(1<<25,1<<20)
        for window in (4096, 1<<16):
            self.assertEqual(solve(1,window),baseline)
        try:
            solve(1,4096,1)
        except core.Refused as error:
            self.assertIn('staging',str(error))
            _drop_preserved_workspaces(error)
        else:
            self.fail('oversize stage accepted')
        self.assertEqual(budget.reserved_bytes,entry)

    def test_coarse_factor_reservation_covers_superlu(self):
        import psutil
        # A cube of cells whose pairs are numbered at random, with two modes a pair.
        side, k = 12, 2
        cells = np.arange(side**3).reshape((side,)*3)
        ends = [np.stack((a[:-1].ravel(),a[1:].ravel()),1) for a in (np.moveaxis(cells,x,0) for x in range(3))]
        left,right = np.random.default_rng(1).permutation(np.concatenate(ends)).T
        pairs = core.region_order(core.NS(cells=range(side**3),first=left,last=right),range(len(left)),None)
        m = len(left)
        offsets = k*np.arange(m+1)
        at = core.sparse.csr_matrix((np.ones(2*m),(np.tile(np.arange(m),2),np.concatenate((left,right)))))
        C = -core.sparse.kron(at@at.T,np.ones((k,k)),format='csc')
        C = (C+core.sparse.diags(1.-2*np.asarray(C.sum(axis=1)).ravel())).tocsc()
        expected = core.factor_entries(side**3,left,right,np.diff(offsets),pairs,lambda: None)
        process,factors = psutil.Process(),[]
        for _ in range(2):              # the first also takes the libraries' own one-off memory
            before = process.memory_info().vms
            factors.append(core._coarse_factor(C.copy(),pairs,offsets))
            taken = process.memory_info().vms-before
        self.assertEqual(factors[1].nnz,expected)
        self.assertGreater(expected,8*C.nnz)
        self.assertLessEqual(taken,core._native_factor_bytes(C.shape[0],C.nnz,expected))
        rhs = np.arange(1.,C.shape[0]+1)
        np.testing.assert_allclose(C@factors[1].solve(rhs),rhs,rtol=1e-9)
        # Rows of very different size would be swapped by pivoting, which fills more than was counted.
        scale = core.sparse.diags(np.where(np.arange(C.shape[0])%2,1e-5,1.))
        C = (scale@C@scale).tocsc()
        uneven = core._coarse_factor(C,pairs,offsets)
        self.assertEqual(uneven.nnz,factors[1].nnz)
        x = uneven.solve(rhs)
        self.assertLess(np.abs(C@x-rhs).max(),1e-14*np.abs(x).max()*abs(C).sum(axis=1).max())

    def test_factor_entries_counts_what_elimination_fills(self):
        rng = np.random.default_rng(3)
        for cells in range(2,14):
            left,right = np.nonzero(rng.random((cells,cells)) < .3)
            left,right = left[left != right],right[left != right]
            widths,order = rng.integers(1,5,len(left)),rng.permutation(len(left))
            touch = [{int(a),int(b)} for a,b in zip(left[order],right[order],strict=True)]
            filled = np.array([[bool(a & b) for b in touch] for a in touch],bool).reshape((len(touch),)*2)
            total = 0
            for j,w in enumerate(widths[order].tolist()):
                later = j+1+np.flatnonzero(filled[j,j+1:])
                filled[np.ix_(later,later)] = True
                total += w*(w+1+2*int(widths[order][later].sum()))
            self.assertEqual(core.factor_entries(cells,left,right,widths,order,lambda: None),total)

    def test_leases_masks_and_refusals(self):
        _,geo,cap,walls,budget = heat_fixture(2,Q(1,4))
        self.check_face_counts(geo)
        entry = budget.reserved_bytes
        with core.assemble(geo,1.,budget=budget) as a:
            charged = budget.reserved_bytes
            self.assertGreater(charged,entry)
            with patch.object(core,'splu',wraps=core.splu) as factor:
                for dt,c,kinds in ((DT,cap,{}),(DT,cap,_kinds(walls)),(2*DT,cap,{}),
                                   (DT,np.asarray(cap)*2,{})):
                    with core.prepare(a,c,dt,kinds) as p:
                        self.assertGreater(budget.reserved_bytes,charged)
                        self.check_local_bytes(p)
                        # Only the projected matrix is factored. Its columns use
                        # the common sorted support of all modes of each pair.
                        size = p.factors.offsets[-1]
                        self.assertLess(size,p.top.n)
                        self.assertEqual(factor.call_args.args[0].shape,(size,size))
                        covered = np.concatenate([eg for eg,*_ in p.factors.blocks])
                        np.testing.assert_array_equal(np.sort(covered),np.arange(p.top.n))
                        for eg,_,_,_ in p.factors.blocks:
                            rows = p.S.indices[p.S.indptr[eg[0]]:p.S.indptr[eg[0]+1]]
                            self.assertTrue(np.all(np.diff(rows)>0))
                            for col in eg[1:]:
                                np.testing.assert_array_equal(
                                    p.S.indices[p.S.indptr[col]:p.S.indptr[col+1]],rows)
                self.assertEqual(factor.call_count,4)
            self.assertEqual(budget.reserved_bytes,charged)
            with budget.reserve(budget.max_bytes-charged):
                with self.assertRaises(MemoryLimitError):
                    with core.prepare(a,cap,DT,{}):
                        self.fail('over-budget preparation')
            with core.prepare(a,cap,DT,{}) as p:
                before = budget.reserved_bytes
                with budget.reserve(budget.max_bytes-before):
                    with self.assertRaises(MemoryLimitError):
                        with core.solve(p,np.zeros(len(cap)),np.zeros(len(cap)),{}):
                            self.fail('over-budget solve')
                self.assertEqual(budget.reserved_bytes,before)
                def refuse(kind,prepared=p,wall=None,**kw):
                    try:
                        with core.solve(prepared,np.arange(len(cap),dtype=float),np.zeros(len(cap)),
                                        wall or {},**kw):
                            self.fail('expected refusal')
                    except kind as exc:
                        _drop_preserved_workspaces(exc)
                    self.assertEqual(budget.reserved_bytes,before)
                refuse(core.Refused,wall={next(iter(walls)):1.})
                polls = iter((False,True))
                refuse(CancelledError,cancel=lambda:next(polls,True))
                with patch.object(core,'_local',side_effect=lambda d,ff,r:np.zeros_like(r)):
                    # Exercise the actual DD refusal apart from the initial Schur solve.
                    block = p.top.blocks[0]
                    job = core.NS(off=np.ones(len(cap)))
                    with self.assertRaisesRegex(core.Refused,'local_dd_bw'):
                        core.local_recover(block,np.zeros((len(block.E),2)),job,0,None)
        self.assertEqual(budget.reserved_bytes,entry)
        small = WorkBudget(1)
        with self.assertRaises(MemoryLimitError):
            with core.assemble(geo,1.,budget=small):
                self.fail('unexpected admission')
        self.assertEqual(small.reserved_bytes,0)
        del geo,a,p,factor,block
        gc.collect()
        self.assertEqual(budget.reserved_bytes,0)

    def test_high_precision_basis_chunks_match_and_cancel(self):
        H = core.closure
        grid = _sheared_grid(2, indexed=True)
        budget = WorkBudget(1 << 28)
        geo = MH.MimeticGeometry(grid, budget=budget)
        entry = budget.reserved_bytes
        orig_frame = H._frame
        orig_build = H._Basis.build
        orig_solve = H._Basis.solve

        def forced_hp_frame(S):
            return orig_frame(S)[0], True

        def assemble_all(geometry, block_size=None, abort_after=None):
            in_tail = False
            tail_polls = 0
            cancelled_in_tail = False

            def tracked_solve(basis, A, B):
                nonlocal in_tail
                out = orig_solve(basis, A, B)
                if basis.dtype is object and len(A) == 19:
                    in_tail = True
                return out

            def tracked_build(basis, links, frame, kappa, walls):
                nonlocal in_tail
                in_tail = False
                try:
                    return orig_build(basis, links, frame, kappa, walls)
                finally:
                    in_tail = False

            def cancel():
                nonlocal tail_polls, cancelled_in_tail
                if in_tail:
                    tail_polls += 1
                    if abort_after is not None and tail_polls >= abort_after:
                        cancelled_in_tail = True
                        return True
                return False

            block = H._BLOCK if block_size is None else block_size
            with (patch.object(H, '_frame', forced_hp_frame),
                  patch.object(H, '_BLOCK', block),
                  patch.object(H._Basis, 'build', tracked_build),
                  patch.object(H._Basis, 'solve', tracked_solve)):
                if abort_after is not None:
                    try:
                        with core.assemble(geometry, 1., budget=budget, cancel=cancel):
                            self.fail('cancelled post-solve tail yielded')
                    except CancelledError as error:
                        self.assertTrue(cancelled_in_tail)
                        self.assertGreater(budget.reserved_bytes, entry)
                        _drop_preserved_workspaces(error)
                    self.assertEqual(budget.reserved_bytes, entry)
                    return tail_polls
                with core.assemble(geometry, 1., budget=budget, cancel=cancel) as a:
                    cells = [(b.hp, b.K.shape, b.K.tobytes(), b.m.tobytes()) for b in a.cells]
                self.assertEqual(budget.reserved_bytes, entry)
                return cells, tail_polls

        unchunked, unchunked_polls = assemble_all(geo, 1 << 20)
        chunked, chunked_polls = assemble_all(geo)
        single_row, single_polls = assemble_all(geo, 1)
        self.assertGreater(len(chunked), 0)
        for hp, shape, _, _ in chunked:
            self.assertTrue(hp)
            self.assertEqual(shape, (46, 46))
            self.assertGreater(shape[0], H._BLOCK)
        self.assertEqual(chunked, unchunked)
        self.assertEqual(single_row, unchunked)
        self.assertGreater(chunked_polls, unchunked_polls)
        self.assertGreater(single_polls, chunked_polls)
        self.assertGreaterEqual(chunked_polls, 15)
        target = max(2, chunked_polls // 2)
        self.assertEqual(assemble_all(geo, abort_after=target), target)
        with core.assemble(geo, 1., budget=budget) as reference:
            cell = reference.cells[0]
            self.assertFalse(cell.hp)
            K64 = cell.K
            Khp = np.frombuffer(chunked[0][2], dtype=np.float64).reshape(chunked[0][1])
            np.testing.assert_allclose(Khp, K64, rtol=1e-9, atol=1e-9 * abs(K64).max())
            del K64, cell
        del reference
        geo = None
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)

    def test_compiled_stiffness_is_the_python_result_and_declines_a_flag(self):
        H = core.closure
        if H.F.K._h3_module() is None:
            self.skipTest('the reviewed MPFR library is not here')
        from atlas_tectonics._private.integration.heat import compiled_stiffness
        rng = np.random.default_rng(9)

        def values(*shape):
            drawn = np.ldexp(rng.uniform(-1, 1, shape), rng.integers(-60, 60, shape))
            drawn[rng.random(shape) < .1] = 0.
            drawn[rng.random(shape) < .1] = -0.
            made = np.empty(shape, object)
            made.flat = [gmpy2.mpfr(float(v))/3 for v in drawn.flat]
            return made

        polls = []

        def stiffness(*operands, scale):
            return compiled_stiffness.stiffness(*operands, scale, H.BITS, H._BLOCK, lambda: polls.append(1))

        with gmpy2.context(precision=H.BITS):
            faces, nl = 5, 40
            R, GR, M, WD, W = operands = [values(*shape) for shape in
                                          ((19, nl), (19, nl), (20, nl), (6*faces, 20), (faces, 6, 6))]
            GR[:, 20] = gmpy2.mpfr('-0.0')      # with R[:, 3] positive, K[3, 20] is a sum of -0 terms and stays -0
            R[:, 3], M[3, 20] = gmpy2.mpfr(1)/7, gmpy2.mpfr('-0.0')
            scale = gmpy2.mpfr(1)/7
            K = R.T@GR
            K[:10] += M[:10]
            Y = WD[:, 10:]@R[9:]
            Y[:, :10] += WD[:, :10]
            K[10:] -= Y
            for face in range(faces):
                at = slice(10+6*face, 16+6*face)
                K[at, at] += W[face]
            expected = _upper_twice((K*scale).astype(float))
            self.assertEqual(expected[3, 20], 0.)
            self.assertTrue(np.signbit(expected[3, 20]))
            self.assertEqual(stiffness(*operands, scale=scale).tobytes(), expected.tobytes())
            self.assertEqual(len(polls), 3)     # cancellation is asked before each block of 16 rows
            self.assertIsNone(stiffness(*operands, scale=gmpy2.inf()))      # 0*inf: the Python expressions decide

        # A real assembly takes the compiled step, and where the library is missing gives the same bytes without it.
        budget = WorkBudget(1 << 28)
        geometry = MH.MimeticGeometry(_sheared_grid(2, indexed=True), budget=budget)
        frame, made = H._frame, []
        solve, finish, solved = H._Basis.solve, compiled_stiffness.stiffness, []

        def solving(basis, A, B):
            solved[:] = [A]
            return solve(basis, A, B)

        def finishing(R, GR, M, *rest, **options):
            # The solve's right-hand side is used for G@R. A plain Python 0 in it could end the process.
            self.assertTrue(all(type(v) is gmpy2.mpfr and v.precision == H.BITS for v in GR.flat))
            product = solved[0]@R
            product[9:] += M[10:]
            done = finish(R, GR, M, *rest, **options)
            product = finish(R, product, M, *rest, **options)
            np.testing.assert_allclose(done, product, rtol=0, atol=2.**-150*abs(product).max())
            return done

        with patch.object(H, '_frame', lambda S: (frame(S)[0], True)), patch.object(H._Basis, 'solve', solving):
            for module in (H.F.K._h3_module(), None):
                with (patch.object(H.F.K, '_h3_module', lambda module=module: module),
                      patch.object(compiled_stiffness, 'stiffness', side_effect=finishing) as step,
                      core.assemble(geometry, 1.7, budget=budget) as assembly):
                    made.append([(cell.hp, cell.K.tobytes(), cell.m.tobytes()) for cell in assembly.cells])
                    self.assertTrue(all(cell.K.tobytes() == cell.K.T.tobytes() for cell in assembly.cells))
                self.assertEqual(step.call_count, len(made[0]) if module else 0)
        self.assertTrue(all(hp for hp, *_ in made[0]))
        self.assertEqual(*made)

    def test_compiled_stiffness_threaded_strips_flags_and_drain(self):
        H = core.closure
        if H.F.K._h3_module() is None:
            self.skipTest('the reviewed MPFR library is not here')
        from concurrent.futures import ThreadPoolExecutor
        import os
        import threading
        from atlas_shared.exact.exact_arithmetic import mpfr_key
        from atlas_shared.machine import resources_monitor
        from atlas_tectonics._private.integration.heat import compiled_stiffness as CS
        rng = np.random.default_rng(17)

        def make_operands(faces):
            nl = 10+6*faces
            def values(*shape):
                drawn = np.ldexp(rng.uniform(-1, 1, shape), rng.integers(-60, 60, shape))
                drawn[rng.random(shape) < .1] = 0.
                drawn[rng.random(shape) < .1] = -0.
                made = np.empty(shape, object)
                made.flat = [gmpy2.mpfr(float(v))/3 for v in drawn.flat]
                return made
            operands = [values(*shape) for shape in ((19, nl), (19, nl), (20, nl), (6*faces, 20), (faces, 6, 6))]
            R, GR, M, WD, W = operands
            GR[:, 20] = gmpy2.mpfr('-0.0')
            R[:, 3], M[3, 20] = gmpy2.mpfr(1)/7, gmpy2.mpfr('-0.0')
            R[:, 4], GR[:, 4] = gmpy2.mpfr(0), gmpy2.mpfr(0)
            R[0, 4], GR[0, 4] = gmpy2.mpfr(math.ldexp(1., -1074)), gmpy2.mpfr(1)
            M[4, 4] = gmpy2.mpfr(0)
            R[0, 5], GR[0, 5] = gmpy2.mpfr(math.ldexp(1., -1075)), gmpy2.mpfr(1)
            R[1:19, 5], M[5, 5] = gmpy2.mpfr(0), gmpy2.mpfr(0)
            R[0, 6], GR[0, 6] = gmpy2.mpfr(1)+gmpy2.mpfr(math.ldexp(1., -53)), gmpy2.mpfr(1)
            R[1:19, 6], M[6, 6] = gmpy2.mpfr(0), gmpy2.mpfr(0)
            if nl > 40:
                R[0, 22], GR[0, 22] = gmpy2.mpfr(1)+gmpy2.mpfr(math.ldexp(3., -53)), gmpy2.mpfr(1)
                R[1:19, 22] = gmpy2.mpfr(0)
            return nl, operands, gmpy2.mpfr(1)/7

        def python_ref(faces, operands, scale):
            R, GR, M, WD, W = operands
            K = R.T@GR
            K[:10] += M[:10]
            Y = WD[:, 10:]@R[9:]
            Y[:, :10] += WD[:, :10]
            K[10:] -= Y
            for face in range(faces):
                at = slice(10+6*face, 16+6*face)
                K[at, at] += W[face]
            return _upper_twice((K*scale).astype(float))

        def snapshot(operands, scale):
            return tuple(tuple(mpfr_key(x, include_rc=True) for x in arr.flat) for arr in operands) + (
                mpfr_key(scale, include_rc=True),)

        # 1. TLS_SAFE=False fails closed even when pool is supplied.
        with patch.object(CS, 'TLS_SAFE', False):
            self.assertEqual(CS.thread_plan(), (1, 'manual', 1))
            forbidden = Mock()
            forbidden.submit.side_effect = AssertionError('TLS_SAFE=False must stay serial')
            with gmpy2.context(precision=H.BITS):
                nl, operands, scale = make_operands(6)
                CS.stiffness(*operands, scale, H.BITS, H._BLOCK, lambda: None, pool=forbidden)
            forbidden.submit.assert_not_called()

        # 2. Portable thread_plan() delegates directly to launch_width(..., stage='heat') without baking in low_beside.
        from atlas_shared.execution import run_logging
        from atlas_tectonics._private.integration.heat import functionals_parallel as FP
        fake_machine = dict(physical_cores=8, logical_cpus=8, load_percent=0.0, busy_cores=0.0,
                            available_bytes=12 << 30, total_bytes=16 << 30)
        with (patch.object(CS, 'TLS_SAFE', True),
              patch.object(resources_monitor, 'reading', return_value=fake_machine)):
            with patch.dict(os.environ, {'ATLAS_RESOURCES': 'manual,cores=7,memory_gib=8'}):
                self.assertEqual(CS.thread_plan(), (6, 'manual', 7))
            with patch.dict(os.environ, {'ATLAS_RESOURCES': 'manual,cores=7,memory_gib=8,heat=3'}):
                self.assertEqual(CS.thread_plan(), (3, 'manual', 7))
            with patch.dict(os.environ, {'ATLAS_RESOURCES': 'manual,cores=7,memory_gib=8,heat=7'}):
                self.assertEqual(CS.thread_plan(), (7, 'manual', 7))

        # 3. Work-vs-overhead gate scales linearly with n_strips via overhead_per_submit_ns.
        dispatcher = CS.Dispatcher()
        try:
            dispatcher.width = 4
            dispatcher.pool = Mock()
            dispatcher.ns_per_entry = 1000.0
            dispatcher.overhead_per_submit_ns = 1e7
            self.assertFalse(dispatcher.worth_threading(46, 16))
            dispatcher.overhead_per_submit_ns = 1e4
            self.assertTrue(dispatcher.worth_threading(46, 16))
            self.assertFalse(dispatcher.worth_threading(16, 16))
        finally:
            dispatcher.pool = None

        # 4. Adaptive periodic re-sampling recovers, re-measures when open or resized; manual handles dynamic low_beside.
        clock = [0.0]
        plans = iter([(1, 'adaptive', 8), (4, 'adaptive', 8), (4, 'adaptive', 8), (2, 'adaptive', 8)])
        latencies = iter([100.0, 200.0, 300.0])
        tracked = []

        class _TrackedPool(ThreadPoolExecutor):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.shutdown_calls = 0
                tracked.append(self)

            def shutdown(self, wait=True, *, cancel_futures=False):
                self.shutdown_calls += 1
                super().shutdown(wait=wait, cancel_futures=cancel_futures)

        with (patch.object(CS, 'perf_counter', side_effect=lambda: clock[0]),
              patch.object(CS, 'thread_plan', side_effect=lambda: next(plans)) as tp,
              patch.object(CS, '_measure_dispatch', side_effect=lambda pool, width: next(latencies)) as md,
              patch.object(CS, 'ThreadPoolExecutor', _TrackedPool)):
            d = CS.Dispatcher()
            try:
                d._refresh()
                self.assertEqual((d.width, d.pool, md.call_count), (1, None, 0))
                clock[0] = 5.0
                d._refresh()                                  # within RECHECK_SECONDS (10.0): no re-sample
                self.assertEqual((tp.call_count, md.call_count), (1, 0))
                clock[0] = 10.5
                d._refresh()                                  # recovers to 4 threads and measures dispatch
                self.assertEqual((d.width, len(tracked), d.overhead_per_submit_ns), (4, 1, 100.0))
                clock[0] = 21.0
                d._refresh()                                  # width unchanged: keeps pool, re-measures overhead
                self.assertEqual((d.width, len(tracked), md.call_count, d.overhead_per_submit_ns), (4, 1, 2, 200.0))
                clock[0] = 31.5
                d._refresh()                                  # shrinks to 2 threads, closes old, re-measures
                self.assertEqual((d.width, len(tracked), tracked[0].shutdown_calls, d.overhead_per_submit_ns),
                                 (2, 2, 1, 300.0))
            finally:
                d.close()
            self.assertEqual(tracked[1].shutdown_calls, 1)

        # Manual mode (cores=7, heat=7): inline LOW has 0 debit; launched child counts from launch until safe release.
        inline_side = FP._LowBeside()
        self.assertEqual(FP.low_beside_workers(), 0)
        side = FP._LowBeside()
        seen_during_stop = []
        stop_pool = Mock()
        stop_pool.stop.side_effect = lambda wait=0., quiet=False: seen_during_stop.append(FP.low_beside_workers())
        side.pool, side.worker = stop_pool, object()
        self.assertFalse(side.record['admitted'])
        live = FP._state.setdefault('low_beside', __import__('weakref').WeakSet())
        live.add(side)
        emitted = []
        try:
            with (patch.object(CS, 'TLS_SAFE', True),
                  patch.object(resources_monitor, 'reading', return_value=fake_machine) as rd,
                  patch.dict(os.environ, {'ATLAS_RESOURCES': 'manual,cores=7,memory_gib=8,heat=7'}),
                  patch.object(run_logging, 'emit', side_effect=lambda lvl, msg: emitted.append((lvl, msg))),
                  patch.object(CS, '_measure_dispatch', side_effect=[100.0, 150.0]) as md,
                  patch.object(CS, 'ThreadPoolExecutor', _TrackedPool)):
                tracked.clear()
                d = CS.Dispatcher()
                try:
                    d._refresh()
                    self.assertEqual((d.width, d.base_width, rd.call_count, md.call_count), (6, 7, 1, 1))
                    self.assertEqual(len(emitted), 1)
                    self.assertEqual(emitted[0][0], 'WARNING')
                    self.assertIn('6 of 7', emitted[0][1])
                    d._refresh()                              # still active: no re-sample, no duplicate warning
                    self.assertEqual((d.width, rd.call_count, md.call_count, len(emitted)), (6, 1, 1, 1))
                    side._stop()                              # safe release: counted until pool.stop() finishes
                    self.assertEqual(seen_during_stop, [1])
                    self.assertEqual(FP.low_beside_workers(), 0)
                    d._refresh()                              # LOW released: restores 7 with zero load re-sample
                    self.assertEqual((d.width, rd.call_count, md.call_count, len(tracked),
                                      tracked[0].shutdown_calls, d.overhead_per_submit_ns), (7, 1, 2, 2, 1, 150.0))
                finally:
                    d.close()
                self.assertEqual(tracked[1].shutdown_calls, 1)
        finally:
            live.discard(side)
            del inline_side

        if not CS.TLS_SAFE:
            self.skipTest('MPFR in this runtime is not TLS-safe')

        # 5. Pre-submit cancellation check queues 0 futures.
        with gmpy2.context(precision=H.BITS):
            nl, operands, scale = make_operands(26)
            forbidden = Mock()
            forbidden.submit.side_effect = AssertionError('already-cancelled call must queue 0 futures')
            def cancelled():
                raise CancelledError()
            with self.assertRaises(CancelledError):
                CS.stiffness(*operands, scale, H.BITS, 16, cancelled, pool=forbidden)
            forbidden.submit.assert_not_called()

        # 6. Bit-identical parity across 1/2/4/6 threads, nl=46/166/304, _BLOCK=1 and 16.
        with gmpy2.context(precision=H.BITS):
            for faces, blocks in ((6, (1, 16)), (26, (1, 16)), (49, (16,))):
                nl, operands, scale = make_operands(faces)
                expected = python_ref(faces, operands, scale).tobytes()
                for block in blocks:
                    got = CS.stiffness(*operands, scale, H.BITS, block, lambda: None)
                    self.assertEqual(got.tobytes(), expected, (nl, block, 1))
                    for threads in (2, 4, 6):
                        with ThreadPoolExecutor(max_workers=threads) as pool:
                            got = CS.stiffness(*operands, scale, H.BITS, block, lambda: None, pool=pool)
                        self.assertEqual(got.tobytes(), expected, (nl, block, threads))

        # 7. End-to-end Dispatcher.run() calibrates ns_per_entry and empty-dispatch overhead without manual injection.
        with (gmpy2.context(precision=H.BITS),
              patch.object(CS, 'thread_plan', return_value=(2, 'manual', 8)),
              patch.object(CS, 'ThreadPoolExecutor', _TrackedPool)):
            tracked.clear()
            nl, operands, scale = make_operands(6)
            expected = python_ref(6, operands, scale).tobytes()
            d = CS.Dispatcher()
            try:
                out0 = d.run(*operands, scale, H.BITS, 16, lambda: None)
                self.assertEqual(out0.tobytes(), expected)
                self.assertGreater(d.ns_per_entry, 0.0)
                self.assertIsNone(d.overhead_per_submit_ns)
                out1 = d.run(*operands, scale, H.BITS, 16, lambda: None)
                self.assertEqual(out1.tobytes(), expected)
                self.assertGreater(d.overhead_per_submit_ns, 0.0)
                self.assertEqual(len(tracked), 1)
            finally:
                d.close()
            self.assertEqual(tracked[0].shutdown_calls, 1)

        # 8. Per-thread TLS MPFR flag fallback drains running strips and preserves parent flags and operands.
        with gmpy2.context(precision=H.BITS):
            nl, operands, scale = make_operands(26)
            # Row 20 is in strip 1 [16, 32) and GR[0, 20] is -0: 0*inf triggers FLAGS_BAD only on that strip's thread.
            operands[0][0, 20] = gmpy2.inf()
            before = snapshot(operands, scale)
            parent_tid = threading.get_ident()
            lock = threading.Lock()
            active = 0
            worker_seen = []
            orig_rows = CS._rows

            def tracked_rows(first, last, *args):
                nonlocal active
                with lock:
                    active += 1
                try:
                    bad = orig_rows(first, last, *args)
                    with lock:
                        worker_seen.append((first, threading.get_ident(), bad))
                    return bad
                finally:
                    with lock:
                        active -= 1

            CS.mpfr_flags_restore(8, CS.FLAGS_ALL)
            with (patch.object(CS, '_rows', tracked_rows),
                  ThreadPoolExecutor(max_workers=4) as pool):
                got = CS.stiffness(*operands, scale, H.BITS, 16, lambda: None, pool=pool)
            self.assertIsNone(got)
            self.assertEqual(active, 0)
            self.assertEqual(CS.mpfr_flags_save(), 8)
            CS.mpfr_flags_clear(CS.FLAGS_ALL)
            self.assertEqual(snapshot(operands, scale), before)
            bad_hits = [(tid, flags) for first, tid, flags in worker_seen if first == 16 and flags]
            self.assertEqual(len(bad_hits), 1)
            self.assertNotEqual(bad_hits[0][0], parent_tid)
            self.assertTrue(bad_hits[0][1] & CS.FLAGS_BAD)

        # 9. Cancellation polls on parent thread, cancels unstarted strips, and wait()-drains running strip.
        with gmpy2.context(precision=H.BITS):
            nl, operands, scale = make_operands(26)
            before = snapshot(operands, scale)
            strip1_started = threading.Event()
            strip1_release = threading.Event()
            finished_strips = []
            poll_threads = []
            lock = threading.Lock()
            orig_rows = CS._rows

            def slow_rows(first, last, *args):
                if first == 16:
                    strip1_started.set()
                    strip1_release.wait(timeout=5)
                elif first == 32:
                    strip1_release.wait(timeout=5)
                res = orig_rows(first, last, *args)
                with lock:
                    finished_strips.append(first)
                return res

            raised = []
            drained_at_except = []
            polls = 0

            def cancel_on_second():
                nonlocal polls
                poll_threads.append(threading.get_ident())
                polls += 1
                if polls == 2:
                    strip1_started.wait(timeout=5)
                    raise CancelledError()

            def invoke():
                with ThreadPoolExecutor(max_workers=2) as pool:
                    try:
                        CS.stiffness(*operands, scale, H.BITS, 16, cancel_on_second, pool=pool)
                    except BaseException as exc:
                        drained_at_except.append(16 in finished_strips)
                        raised.append(exc)

            with patch.object(CS, '_rows', slow_rows):
                caller = threading.Thread(target=invoke)
                caller.start()
                self.assertTrue(strip1_started.wait(timeout=5))
                caller.join(timeout=0.05)
                self.assertTrue(caller.is_alive())
                strip1_release.set()
                caller.join(timeout=5)
                self.assertFalse(caller.is_alive())
            self.assertEqual(len(raised), 1)
            self.assertIsInstance(raised[0], CancelledError)
            self.assertEqual(drained_at_except, [True])
            self.assertEqual(len(set(poll_threads)), 1)
            self.assertIn(16, finished_strips)
            self.assertNotIn(48, finished_strips)
            self.assertEqual(snapshot(operands, scale), before)

        # 10. submit() failure after enqueue shuts down and drains the pool before unwinding.
        with gmpy2.context(precision=H.BITS):
            nl, operands, scale = make_operands(26)
            enqueued_started = threading.Event()
            enqueued_release = threading.Event()
            enqueued_done = []
            orig_rows = CS._rows

            def slow_enqueued(first, last, *args):
                if first == 16:
                    enqueued_started.set()
                    enqueued_release.wait(timeout=5)
                res = orig_rows(first, last, *args)
                if first == 16:
                    enqueued_done.append(True)
                return res

            class _FailingPool(ThreadPoolExecutor):
                def __init__(self, *args, **kwargs):
                    super().__init__(*args, **kwargs)
                    self.shutdown_calls = 0

                def submit(self, fn, *args, **kwargs):
                    fut = super().submit(fn, *args, **kwargs)
                    if args and args[0] == 16:
                        enqueued_started.wait(timeout=5)
                        raise RuntimeError('thread start failed')
                    return fut

                def shutdown(self, wait=True, *, cancel_futures=False):
                    self.shutdown_calls += 1
                    super().shutdown(wait=wait, cancel_futures=cancel_futures)

            raised_submit = []
            drained_submit = []
            pool_box = []

            def invoke_submit_fail():
                pool = _FailingPool(max_workers=2)
                pool_box.append(pool)
                try:
                    CS.stiffness(*operands, scale, H.BITS, 16, lambda: None, pool=pool)
                except BaseException as exc:
                    drained_submit.append(list(enqueued_done))
                    raised_submit.append(exc)

            with patch.object(CS, '_rows', slow_enqueued):
                caller = threading.Thread(target=invoke_submit_fail)
                caller.start()
                self.assertTrue(enqueued_started.wait(timeout=5))
                caller.join(timeout=0.05)
                self.assertTrue(caller.is_alive())
                enqueued_release.set()
                caller.join(timeout=5)
                self.assertFalse(caller.is_alive())
            self.assertEqual(len(raised_submit), 1)
            self.assertIsInstance(raised_submit[0], RuntimeError)
            self.assertEqual(drained_submit, [[True]])
            self.assertEqual(pool_box[0].shutdown_calls, 1)

        # 11. Real forced-hp assembly reuses and closes one pool with zero WorkBudget delta on return and cancel.
        budget = WorkBudget(1 << 28)
        geometry = MH.MimeticGeometry(_sheared_grid(2, indexed=True), budget=budget)
        entry = budget.reserved_bytes
        frame = H._frame
        with (patch.object(H, '_frame', lambda S: (frame(S)[0], True)),
              patch.object(CS, 'thread_plan', return_value=(1, 'manual', 8))):
            with core.assemble(geometry, 1.7, budget=budget) as asm_serial:
                serial_cells = [(c.K.tobytes(), c.m.tobytes()) for c in asm_serial.cells]
            self.assertEqual(budget.reserved_bytes, entry)

        tracked.clear()
        with (patch.object(H, '_frame', lambda S: (frame(S)[0], True)),
              patch.object(CS, 'thread_plan', return_value=(2, 'manual', 8)) as tp,
              patch.object(CS, 'ThreadPoolExecutor', _TrackedPool)):
            with core.assemble(geometry, 1.7, budget=budget) as asm_thr:
                thr_cells = [(c.K.tobytes(), c.m.tobytes()) for c in asm_thr.cells]
            self.assertEqual(tp.call_count, 1)
            self.assertEqual(len(tracked), 1)
            self.assertEqual(tracked[0].shutdown_calls, 1)
            self.assertEqual(thr_cells, serial_cells)
            self.assertEqual(budget.reserved_bytes, entry)

        tracked.clear()
        with (patch.object(H, '_frame', lambda S: (frame(S)[0], True)),
              patch.object(CS, 'thread_plan', return_value=(2, 'manual', 8)),
              patch.object(CS, 'ThreadPoolExecutor', _TrackedPool)):
            try:
                with core.assemble(geometry, 1.7, budget=budget, cancel=lambda: bool(tracked)):
                    self.fail('expected cancellation')
            except CancelledError as err:
                _drop_preserved_workspaces(err)
            self.assertEqual(len(tracked), 1)
            self.assertEqual(tracked[0].shutdown_calls, 1)
            self.assertEqual(budget.reserved_bytes, entry)
        del geometry
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)

    def test_the_direct_factor_is_chosen_only_when_the_whole_solve_fits(self):
        _, geo, cap, _, budget = heat_fixture(10, Q(1, 4))
        old = np.linspace(290., 310., len(cap))*cap

        def run(limit, real=None):
            child = WorkBudget(limit, parent=budget)
            with patch.object(core.L2, 'select_coarse_route', wraps=core.L2.select_coarse_route) as choose:
                with (core.assemble(geo, 1., budget=child) as asm, patch.object(core, 'real_room_bytes', return_value=real),
                      core.prepare(asm, cap, DT, {}) as p):
                    need, room = choose.call_args.args[3:5]
                    record, ov = p.factors.record, p.factors.blocks.overlap
                    windowed = isinstance(p.S, core._WindowedCSC)
                    # All the memory a direct solve holds, whatever the ledger has already set aside.
                    price = (core._native_factor_bytes(record['nc'], record['nz'], record['pred_nnz'])+max(32*record['nz'], p.solve_bytes
                             +core._direct_krylov_bytes(p.S.shape[0], p.S, ov)+(p.S.window_bytes if windowed else 0)
                             +(0 if p.top.cursor is None else min(asm.K_store.window_bytes, 8*asm.K_store.shape[0]))))
                    with core.solve(p, old, np.zeros_like(old), {}) as result:
                        return record, need, room, result.linear_T[0].copy(), price

        limit = budget.available_bytes
        for on_disk in (False, True):
            with self.subTest(on_disk=on_disk), patch.object(core, '_MAP_BYTES', 1 if on_disk else core._MAP_BYTES):
                _, need, room, expected, price = run(limit)
                # With just enough room the direct factor is chosen and finishes. With one byte less the other solver finishes.
                for less, route in ((room-need, 'splu'), (room-need+1, 'l2-sa-fgmres')):
                    record, _, _, temperature, _ = run(limit-less)
                    self.assertEqual(record['route'], route)
                    np.testing.assert_allclose(temperature, expected, rtol=1e-12)
                # Real memory must hold all of it. Only the nc numbers written to the mode workspace are given back.
                for real, route in ((price-8*record['nc'], 'splu'), (price-8*record['nc']-1, 'l2-sa-fgmres')):
                    self.assertEqual(run(limit, real)[0]['route'], route)

    def test_opt_h1_int64_routes_and_promotion(self):
        from contextlib import ExitStack
        l2 = core.L2
        self.assertEqual(l2._bytes(10, 20), 284)
        self.assertEqual(l2._bytes(10, 20, 8), 408)
        for counts in ((l2._LIMIT+1, 1, 1), (10, l2._LIMIT+1, 1), (10, 20, l2._LIMIT+1)):
            self.assertEqual(l2.select_coarse_route(*counts, 1, 1, None), 'l2-sa-fgmres')
        self.assertEqual(l2.select_coarse_route(10, 20, 1, 1, 1, None), 'splu')
        self.assertEqual(l2.select_coarse_route(10, 20, 1, 2, 1, None), 'l2-sa-fgmres')

        # Wide _combine (bound > lowered _LIMIT, narrowing back to int32) with exact parity & downcast charge.
        budget = WorkBudget(1 << 26)
        a = core.sparse.csr_matrix([[3., -1., 0.], [-1., 3., -1.], [0., -1., 3.]])
        b = core.sparse.csr_matrix([[2., 0., -0.5], [0., 2., -0.5], [-0.5, -0.5, 2.]])
        with ExitStack() as stack:
            keep = stack.enter_context(core._ResizableLease(budget, category='keep'))
            prod_lease = stack.enter_context(core._ResizableLease(budget, category='prod'))
            bursts = []
            real_burst = l2.METER.burst
            with patch.object(l2.METER, 'burst', side_effect=lambda bdg, amt: (bursts.append(amt), real_burst(bdg, amt))[1]):
                with patch.object(l2, '_LIMIT', 2):
                    got_sym = l2._combine(a.copy(), b.copy(), True, budget, None, keep)
                    np.testing.assert_allclose(got_sym.toarray(), 0.5*(a+b).toarray(), rtol=0, atol=0)
                    got_diff = l2._combine(a.copy(), b.copy(), False, budget, None, keep)
                    np.testing.assert_allclose(got_diff.toarray(), (a-b).toarray(), rtol=0, atol=0)
                    # Verify downcast bytes were included in the wide _combine charge.
                    self.assertIn(l2._bytes(3, got_sym.nnz, 8) + 4*(3+1+got_sym.nnz), bursts)

                # 3x1 * 1x3 with _LIMIT=4: both inputs fit in int32 (nnz=3 <= 4), output has 9 entries -> promotion!
                left = core.sparse.csr_matrix(np.array([[1.0], [2.0], [3.0]]))
                right = core.sparse.csr_matrix(np.array([[4.0, 5.0, 6.0]]))
                seen_dtypes = []
                real_matmat = l2._sparsetools.csr_matmat
                def spy_matmat(rows, cols, ap, ai, ad, bp, bi, bd, ptr, indices, data):
                    seen_dtypes.append((ap.dtype, ai.dtype, bp.dtype, bi.dtype, ptr.dtype, indices.dtype))
                    return real_matmat(rows, cols, ap, ai, ad, bp, bi, bd, ptr, indices, data)
                bursts.clear()
                with (patch.object(l2, '_LIMIT', 4),
                      patch.object(l2._sparsetools, 'csr_matmat', side_effect=spy_matmat)):
                    got_prod = l2._product(left, right, budget, None, prod_lease)
                self.assertEqual(seen_dtypes, [(np.int64,)*6])
                np.testing.assert_array_equal(got_prod.toarray().view(np.uint64),
                                              (left @ right).toarray().view(np.uint64))
                self.assertIn(4*(3+1+9), bursts)  # downcast copy burst charged
                # Cancellation at poll 4 reaches the pre-fill check after lease.resize(before + amount).
                before_cancel = budget.reserved_bytes
                with (core._ResizableLease(budget, category='prod_cancel') as cancel_lease,
                      patch.object(l2, '_LIMIT', 4),
                      patch.object(l2._sparsetools, 'csr_matmat', side_effect=AssertionError('must not fill'))):
                    calls = iter((False, False, False, True))
                    with self.assertRaises(CancelledError) as caught:
                        l2._product(left, right, budget, lambda: next(calls, True), cancel_lease)
                    _drop_preserved_workspaces(caught.exception)
                self.assertEqual(budget.reserved_bytes, before_cancel)
                self.assertEqual(prod_lease.count, l2._storage(got_prod))

            # _pack_groups int64 path.
            with patch.object(l2, '_LIMIT', 2):
                ptr, items = l2._pack_groups(np.array([0, 2, 1, 0], dtype=np.int32), 3)
                self.assertEqual(ptr.dtype, np.int64)
                self.assertEqual(items.dtype, np.int64)
                np.testing.assert_array_equal(ptr, [0, 2, 3, 4])
                np.testing.assert_array_equal(items, [0, 3, 2, 1])
                # Leaf splu index guard when leaf_cap exceeds lowered _LIMIT.
                matrix = stack.enter_context(core._ResizableLease(budget, category='input'))
                null = stack.enter_context(core._ResizableLease(budget, category='candidate'))
                with self.assertRaisesRegex(core.Refused, 'coarse leaf index range'):
                    l2.build([np.ones(3), a.tocsc()], [0, 1, 2, 3],
                             l2.direct_coarse_policy(force_l2=True, leaf_cap=10),
                             budget, stack, None, matrix, null)
        self.assertEqual(budget.reserved_bytes, 0)

        # Genuine nc <= limit < nz with unrestricted root, no forced route, and feasible leaf cap.
        _, geo, cap, _, budget2 = heat_fixture(2, Q(1, 4))
        entry2 = budget2.reserved_bytes
        with core.assemble(geo, 1., budget=budget2) as asm:
            with (patch.object(l2, '_LIMIT', 30),
                  patch.object(core, '_INDEX32_MAX', 30),
                  patch.object(l2, '_LEAF_CAP', 6)):
                with core.prepare(asm, cap, DT, {}, coarse_policy=None) as p:
                    self.assertEqual(p.factors.record['route'], 'l2-sa-fgmres')
                    self.assertLessEqual(p.factors.record['nc'], 30)
                    self.assertGreater(p.factors.record['nz'], 30)
                    old = np.full(len(cap), 300.0)
                    with core.solve(p, old, np.zeros_like(old), {}) as result:
                        self.assertLessEqual(result.schur_back, core.TOL)
        self.assertEqual(budget2.reserved_bytes, entry2)

    def test_opt_h2_compiled_kernels_and_lazy_dtypes(self):
        l2 = core.L2
        l2._merge_route.cache_clear()
        l2._pack_route.cache_clear()
        l2._vmb_groups_route.cache_clear()
        try:
            import numba
            jit_enabled = not numba.config.DISABLE_JIT
        except Exception:
            jit_enabled = False

        rng = np.random.default_rng(11)
        a = core.sparse.random(400, 400, density=0.05, format='csr', random_state=rng)
        b = core.sparse.random(400, 400, density=0.05, format='csr', random_state=rng)
        a.sort_indices()
        b.sort_indices()
        for expected_cache, idx_dt in ((1, np.int32), (2, np.int64)):
            for sym in (True, False):
                aa, bb = a.copy(), b.copy()
                aa.indptr = aa.indptr.astype(idx_dt)
                aa.indices = aa.indices.astype(idx_dt)
                bb.indptr = bb.indptr.astype(idx_dt)
                bb.indices = bb.indices.astype(idx_dt)
                with patch.object(l2, '_merge_route', return_value=(None, 'reference:disabled')):
                    ref_n = l2._merge(aa, bb, sym, None)
                    ref_out = (np.empty(ref_n), np.empty(ref_n, idx_dt), np.zeros(401, idx_dt))
                    l2._merge(aa, bb, sym, None, ref_out)
                if jit_enabled:
                    k, status = l2._merge_route(idx_dt.__name__, idx_dt.__name__, idx_dt.__name__)
                    self.assertIsNotNone(k, status)
                    self.assertEqual(status, 'compiled:numba')
                got_n = l2._merge(aa, bb, sym, None)
                got_out = (np.empty(got_n), np.empty(got_n, idx_dt), np.zeros(401, idx_dt))
                l2._merge(aa, bb, sym, None, got_out)
                self.assertEqual(got_n, ref_n)
                for x, y in zip(got_out, ref_out, strict=True):
                    np.testing.assert_array_equal(x.view(np.uint64) if x.dtype == np.float64 else x,
                                                  y.view(np.uint64) if y.dtype == np.float64 else y)
            self.assertEqual(l2._merge_route.cache_info().currsize, expected_cache)

        # Mixed int32 input -> int64 output buffer in _merge.
        a32, b32 = a.copy(), b.copy()
        a32.indptr = a32.indptr.astype(np.int32)
        a32.indices = a32.indices.astype(np.int32)
        b32.indptr = b32.indptr.astype(np.int32)
        b32.indices = b32.indices.astype(np.int32)
        n_mix = l2._merge(a32, b32, True, None)
        out64 = (np.empty(n_mix), np.empty(n_mix, np.int64), np.zeros(401, np.int64))
        if jit_enabled:
            km, status = l2._merge_route('int32', 'int32', 'int64')
            self.assertIsNotNone(km, status)
        self.assertEqual(l2._merge(a32, b32, True, None, out64), n_mix)
        self.assertEqual(out64[2][-1], n_mix)

        # Mixed-width (int32, int64) inputs mirroring _next:624-629 (t + scaled).
        b64 = b.copy()
        b64.indptr = b64.indptr.astype(np.int64)
        b64.indices = b64.indices.astype(np.int64)
        with patch.object(l2, '_merge_route', return_value=(None, 'reference:disabled')):
            ref_mn = l2._merge(a32, b64, False, None)
            ref_mout = (np.empty(ref_mn), np.empty(ref_mn, np.int64), np.zeros(401, np.int64))
            l2._merge(a32, b64, False, None, ref_mout)
        if jit_enabled:
            kmx, status = l2._merge_route('int32', 'int64', 'int64')
            self.assertIsNotNone(kmx, status)
        got_mn = l2._merge(a32, b64, False, None)
        got_mout = (np.empty(got_mn), np.empty(got_mn, np.int64), np.zeros(401, np.int64))
        l2._merge(a32, b64, False, None, got_mout)
        self.assertEqual(got_mn, ref_mn)
        for x, y in zip(got_mout, ref_mout, strict=True):
            np.testing.assert_array_equal(x.view(np.uint64) if x.dtype == np.float64 else x,
                                          y.view(np.uint64) if y.dtype == np.float64 else y)

        # _pack_groups compiled vs reference exact parity across int32 and int64.
        asgn = rng.integers(0, 37, size=500, dtype=np.int32)
        p_got, i_got = l2._pack_groups(asgn, 37)
        if jit_enabled:
            kp, status = l2._pack_route('int32', 'int32')
            self.assertIsNotNone(kp, status)
        with patch.object(l2, '_pack_route', return_value=(None, 'reference:disabled')):
            p_ref, i_ref = l2._pack_groups(asgn, 37)
        np.testing.assert_array_equal(p_got, p_ref)
        np.testing.assert_array_equal(i_got, i_ref)
        self.assertEqual(l2._pack_route.cache_info().currsize, 1)
        p64, i64 = l2._pack_groups(asgn.astype(np.int64), 37)
        if jit_enabled:
            kp64, status = l2._pack_route('int64', 'int64')
            self.assertIsNotNone(kp64, status)
        np.testing.assert_array_equal(p64, p_ref)
        np.testing.assert_array_equal(i64, i_ref)

        # _vmb_groups compiled vs reference exact parity on multivector blocks with unequal
        # nonzero contributions and a near tie (exercising _scaled_hypot accumulation and tie-breaks).
        offsets = np.array([0, 2, 5, 7, 10, 12, 15, 17, 20, 22, 24], dtype=np.int32)
        n_v = int(offsets[-1])
        dense = 10.0 * np.eye(n_v)
        # Equalise node 1 and node 2 diagonal Frobenius norms (6^2+8^2+10^2 = 200 = 10^2+10^2)
        # so node 4's attachment is decided solely by the 1e-13 off-diagonal near-tie.
        dense[2:5, 2:5] = np.diag([6.0, 8.0, 10.0])
        # Strong pair seeds (0,1) and (2,3); node 4 slightly favours node 2 over node 1.
        for s0, s1, blk in (
            (slice(0, 2), slice(2, 5), -np.array([[1.2, 0.3, 1.7], [0.4, 2.1, 0.1]])),
            (slice(5, 7), slice(7, 10), -np.array([[1.1, 0.5, 1.6], [0.6, 3.0, 0.2]])),
            (slice(10, 12), slice(2, 5), -np.array([[0.3, 0.4, 0.0], [0.5, 0.0, 0.1]])),
            (slice(10, 12), slice(5, 7), -np.array([[0.3, 0.4], [0.5, 0.1 + 1e-13]])),
            (slice(12, 15), slice(15, 17), -np.array([[1.5, 0.2], [0.3, 1.4], [0.7, 0.8]])),
            (slice(17, 20), slice(20, 22), -np.array([[1.3, 0.6], [0.1, 1.9], [0.5, 0.4]])),
            (slice(22, 24), slice(20, 22), -np.array([[0.8, 0.3], [0.2, 0.7]])),
        ):
            dense[s0, s1] = blk
            dense[s1, s0] = blk.T
        c = core.sparse.csr_matrix(dense)
        c.sort_indices()
        for idx_dt in (np.int32, np.int64):
            cc = c.copy()
            cc.indptr = cc.indptr.astype(idx_dt)
            cc.indices = cc.indices.astype(idx_dt)
            got = l2._vmb_groups(cc, offsets, None)
            if jit_enabled:
                kv, status = l2._vmb_groups_route(idx_dt.__name__, 'int32', 'int32')
                self.assertIsNotNone(kv, status)
            with patch.object(l2, '_vmb_groups_route', return_value=(None, 'reference:disabled')):
                ref = l2._vmb_groups(cc, offsets, None)
            self.assertEqual(got[1], ref[1])
            np.testing.assert_array_equal(got[0], ref[0])
            np.testing.assert_array_equal(got[2], ref[2])
            self.assertNotEqual(got[0][1], got[0][2])
            self.assertEqual(got[0][4], got[0][2])
        with self.assertRaises(CancelledError):
            l2._vmb_groups(c, offsets, lambda: True)

    def test_opt_h3_deep_hierarchy_and_kcycle_branch_gate(self):
        l2 = core.L2
        # Build an 18-level synthetic hierarchy shrinking 0.8x per level (above the old 15-level limit).
        sizes = [int(round(1000 * (0.8 ** k))) for k in range(18)]
        sizes = [max(2, s) for s in sizes]
        sizes[-1] = 2
        self.assertGreater(len(sizes), 15)
        leaf_calls = 0

        class CountingLeaf:
            def solve(self, rhs):
                nonlocal leaf_calls
                leaf_calls += 1
                return 0.5 * rhs

        levels = []
        for idx, sz in enumerate(sizes):
            c_mat = core.sparse.diags([np.full(sz - 1, -0.5), np.full(sz, 2.5), np.full(sz - 1, -0.5)], (-1, 0, 1), format='csr')
            diag = np.full(sz, 2.5)
            if idx == len(sizes) - 1:
                levels.append(core.NS(c=c_mat, inv=0.5*np.ones(sz), leaf=CountingLeaf()))
            else:
                nxt = sizes[idx + 1]
                r_mat = core.sparse.eye(nxt, sz, format='csr')
                p_mat = r_mat.T.tocsr()
                levels.append(core.NS(c=c_mat, inv=0.5*np.ones(sz), diag=diag, p=p_mat, r=r_mat))

        # Force k_tol=-1 so every allowed K-cycle branch always takes the 2nd recursive call.
        rhs = np.linspace(1.0, 3.0, sizes[0])
        out = l2._kcycle(levels, 0, rhs, k_tol=-1.0)
        self.assertTrue(np.isfinite(out).all())
        # Without gating, 17 interior levels would invoke 2^16 = 65,536 leaf solves.
        self.assertLessEqual(leaf_calls, 16)
        self.assertGreater(leaf_calls, 1)

        # Verify build() allows > 15 levels when shrinking < 0.85x per level.
        budget = WorkBudget(1 << 28)
        n = 128
        tri = core.sparse.diags(([-1.]*(n-1), [2.5]*n, [-1.]*(n-1)), (-1, 0, 1), format='csc')
        def slow_next(c, _offsets, _candidate, _inv, _omega, *_rest):
            m = c.shape[0]
            nxt = max(1, int(math.floor(0.8 * m)))
            if nxt == m:
                nxt = m - 1
            p = core.sparse.eye(m, nxt, format='csr')
            r = p.T.tocsr()
            child = (r @ c @ p).tocsr()
            return p, r, child, np.ones(nxt), range(nxt + 1)
        with core._workspace(budget, 0, 'test') as stack, patch.object(l2, '_next', side_effect=slow_next):
            matrix = stack.enter_context(core._ResizableLease(budget, category='input'))
            null = stack.enter_context(core._ResizableLease(budget, category='candidate'))
            null.resize(8 * n)
            h = l2.build([np.ones(n), tri], range(n + 1),
                         l2.direct_coarse_policy(force_l2=True, leaf_cap=2),
                         budget, stack, None, matrix, null)
            self.assertGreater(len(h.levels), 15)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_mpfr_columns_pivots_and_fill(self):
        import gmpy2 as G
        from atlas_shared.exact.exact_arithmetic import mpfr_key
        from atlas_tectonics._private.integration.heat import mpfr_lu

        # The first swap drops column 1 and inserts column 2 after column 3.
        rows = [[(0, 2), (1, 1), (3, 1)], [(0, 4), (1, 2), (2, 1)],
                [(1, 4), (2, 2), (3, 1)], [(3, 3)]]
        with G.context(precision=288, round=G.RoundDown):
            lu = mpfr_lu.factor(rows, precision=288)
            cols = [[1, G.mpfr(1) / 3, 2, 5], [0, G.mpfr('-0'), 0, 0]]
            ref = [mpfr_lu.solve(lu, col) for col in cols]
            got = mpfr_lu.solve_many(lu, cols)
            self.assertEqual(np.shape(got), (2, 4))
            for left, right in zip(got, ref, strict=True):
                self.assertEqual([mpfr_key(x, include_rc=True) for x in left],
                                 [mpfr_key(x, include_rc=True) for x in right])

    def test_compiled_solve_is_the_python_solve(self):
        H = core.closure
        if H.F.K._h3_module() is None:
            self.skipTest('the reviewed MPFR library is not here')
        from atlas_shared.exact.exact_arithmetic import mpfr_key
        from atlas_tectonics._private.integration.heat import compiled_stiffness, mpfr_lu

        def numbers(rows):
            rows = np.asarray(rows, object)
            made = np.empty(rows.shape, object)
            made.flat = [gmpy2.mpfr(v) for v in rows.flat]
            return made

        def keys(X):
            return [mpfr_key(v, include_rc=True) for v in np.ravel(X)]

        rng = np.random.default_rng(12)
        with gmpy2.context(precision=H.BITS):
            third = gmpy2.mpfr(1)/3
            # Column 2 of the second row cancels at the first pivot and is filled in again, after column 3, at the second.
            cases = [numbers([[4, 0, 4, 1, 2], [1, 1, 1, 3, 1], [2, 3, 1, 1, third], [0, 2, 0, 5, 1], [0, 0, 2, 1, 7]])]
            cases[0][4, 4] = third
            for n in (6, 10, 19):
                drawn = rng.integers(-3, 4, (n, n)).astype(float)     # ties, zeros and cancellation
                cases += [numbers(drawn), numbers(np.where(drawn == 0, 0, drawn+rng.uniform(-1, 1, (n, n))))*third]
            for A in cases:
                B = numbers(rng.uniform(-1, 1, (len(A), 5)))*third
                B[:, 1], B[0, 2] = gmpy2.mpfr('-0.0'), gmpy2.mpfr(0)
                before = keys(A)+keys(B)
                expected = np.array(mpfr_lu.solve_many(mpfr_lu.factor([list(enumerate(row)) for row in A], precision=H.BITS), B.T), object).T
                got = compiled_stiffness.solve(A, B, H.BITS, lambda: None)
                self.assertEqual(keys(got), keys(expected))
                self.assertTrue(all(v.precision == H.BITS for v in got.flat))
                self.assertEqual(keys(A)+keys(B), before)
            singular = numbers([[1, 2], [2, 4]])
            self.assertIsNone(compiled_stiffness.solve(singular, singular, H.BITS, lambda: None))
            with self.assertRaisesRegex(ValueError, 'zero represented MPFR pivot'):
                H._Basis(True, None, None).solve(singular, singular)
            huge = numbers([[gmpy2.exp2(gmpy2.get_context().emin), 1], [0, 1]])
            self.assertIsNone(compiled_stiffness.solve(huge, numbers([[1], [0]]), H.BITS, lambda: None))     # overflows
        for stop in (1, 2):
            polls = []

            def cancel():
                polls.append(1)
                return len(polls) == stop

            with self.assertRaises(CancelledError):
                H._Basis(True, cancel, None).solve(cases[0], cases[0])
            self.assertEqual(len(polls), stop)

    def test_compiled_product_is_the_python_product(self):
        H = core.closure
        if H.F.K._h3_module() is None:
            self.skipTest('the reviewed MPFR library is not here')
        from atlas_shared.exact.exact_arithmetic import mpfr_key
        from atlas_tectonics._private.integration.heat.compiled_stiffness import matmul

        def numbers(rows):
            rows = np.asarray(rows, object)
            made = np.empty(rows.shape, object)
            made.flat = [gmpy2.mpfr(v) for v in rows.flat]
            return made

        def keys(X):
            return [mpfr_key(v, include_rc=True) for v in X.flat]

        rng = np.random.default_rng(13)
        with gmpy2.context(precision=H.BITS):
            def drawn(*shape):
                return numbers(rng.uniform(-1, 1, shape))/3

            point, modes = drawn(32, 56), drawn(48, 20)
            tiny = gmpy2.exp2(-100)
            pairs = [(drawn(1, 32), point), (drawn(6, 32), point[:, :20]), (drawn(6, 10), drawn(10, 10)),
                     (modes.T[:16], drawn(48, 20)), (modes[::3, 10:], drawn(19, 58)[9:]), (modes[:6, :1], modes[:1]),
                     (numbers([['-0.0', '-0.0'], ['-0.0', 1]]), numbers([[0, 1, 1], [1, 0, 1]])),
                     (numbers([[-1, 1+tiny]]), numbers([[1], [1-tiny]]))]       # a fused multiply-add keeps -2**-200
            for A, B in pairs:
                before = keys(A)+keys(B)
                got = matmul(A, B, H.BITS)
                self.assertEqual(got.shape, (len(A), B.shape[1]))
                self.assertEqual(keys(got), keys(A@B))
                self.assertEqual(keys(A)+keys(B), before)
            huge = numbers([[gmpy2.exp2(gmpy2.get_context().emax-1)]])
            self.assertIsNone(matmul(huge, numbers([[2]]), H.BITS))
            self.assertEqual(keys(H._Basis(True, None, None).matmul(huge, numbers([[2]]))), keys(huge@numbers([[2]])))

    def test_link_moments_and_T_matches_values_and_matmul(self):
        H = core.closure
        if H.F.K._h3_module() is None:
            self.skipTest('the reviewed MPFR library is not here')
        from atlas_shared.exact.exact_arithmetic import mpfr_key
        from atlas_tectonics._private.integration.heat import compiled_stiffness as CS

        def numbers(rows):
            rows = np.asarray(rows, object)
            made = np.empty(rows.shape, object)
            made.flat = [gmpy2.mpfr(v) for v in rows.flat]
            return made

        def keys(X):
            return [mpfr_key(v, include_rc=True) for v in X.flat]

        rng = np.random.default_rng(29)
        with gmpy2.context(precision=H.BITS, round=gmpy2.RoundToNearest):
            for nq in (1, 2, 32):
                x = numbers(rng.uniform(-1, 1, (nq, 3)))/3
                w = numbers(rng.uniform(-1, 1, (nq,)))/3
                project = numbers(rng.uniform(-1, 1, (6, nq)))/3
                x[0, 0] = gmpy2.mpfr('-0.0')
                project[2, :] = gmpy2.mpfr('-0.0')
                if nq >= 2:
                    w[nq-1] = gmpy2.mpfr(0)
                    x[nq-1, 1] = gmpy2.mpfr('-0.0')
                if nq == 32:
                    x[rng.random(x.shape) < .15] = gmpy2.mpfr('-0.0')
                    w[rng.random(w.shape) < .15] = gmpy2.mpfr(0)
                    project[rng.random(project.shape) < .15] = gmpy2.mpfr('-0.0')
                before = keys(x)+keys(w)+keys(project)
                mon = H.values(x, len(H.powers))
                exp_mom = (w[None]@mon)[0]
                exp_T = project@mon[:, :20]
                got = CS.link_moments_and_T(x, w, project, H._PARENTS_PREV, H._PARENTS_AXIS, 20, H.BITS)
                self.assertIsNotNone(got)
                got_mom, got_T = got
                self.assertEqual(got_mom.shape, (len(H.powers),))
                self.assertEqual(got_T.shape, (6, 20))
                self.assertTrue(all(v.precision == H.BITS for v in got_mom))
                self.assertTrue(all(v.precision == H.BITS for v in got_T.flat))
                self.assertEqual(keys(got_mom), keys(exp_mom))
                self.assertEqual(keys(got_T), keys(exp_T))
                self.assertEqual(keys(x)+keys(w)+keys(project), before)
            self.assertTrue(CS._link_moments_and_T.nopython_signatures)
            huge = gmpy2.exp2(gmpy2.get_context().emax-1)
            tiny = gmpy2.exp2(gmpy2.get_context().emin)
            zeros_w = numbers([0])
            zeros_p = numbers(np.zeros((6, 1)))
            self.assertIsNone(CS.link_moments_and_T(
                numbers([[2, 3, 5]]), numbers([huge]), zeros_p,
                H._PARENTS_PREV, H._PARENTS_AXIS, 20, H.BITS,
            ))
            self.assertIsNone(CS.link_moments_and_T(
                numbers([[huge, huge, 1]]), zeros_w, zeros_p,
                H._PARENTS_PREV, H._PARENTS_AXIS, 20, H.BITS,
            ))
            self.assertIsNone(CS.link_moments_and_T(
                numbers([[tiny, tiny, 1]]), zeros_w, zeros_p,
                H._PARENTS_PREV, H._PARENTS_AXIS, 20, H.BITS,
            ))

    def test_mpfr_columns_restore_context(self):
        import gmpy2 as G
        from atlas_shared.exact.exact_arithmetic import mpfr_key
        from atlas_tectonics._private.integration.heat import mpfr_lu

        lu = mpfr_lu.factor([[(0, 3)]], precision=288)
        with G.context(precision=53) as outer:
            outer.clear_flags()
            got = mpfr_lu.solve_many(lu, [[1], [2]])
            self.assertEqual(G.get_context().precision, 53)
            self.assertFalse(G.get_context().inexact)
            self.assertEqual([mpfr_key(x, include_rc=True) for x, in got],
                             [mpfr_key(mpfr_lu.solve(lu, [x])[0], include_rc=True) for x in (1, 2)])

    def test_mpfr_columns_cancel(self):
        from atlas_tectonics._private.integration.heat import mpfr_lu

        lu = mpfr_lu.factor([[(0, 2)], [(0, 1), (1, 3)]])
        cols = [[1, 2], [3, 4], [5, 6]]
        for stop in (1, 3, 6, 8):
            for batch in (False, True):
                polls = 0

                def cancel():
                    nonlocal polls
                    polls += 1
                    return polls == stop

                source = (col for col in cols)
                with self.assertRaises(CancelledError):
                    if batch:
                        mpfr_lu.solve_many(lu, source, cancel=cancel)
                    else:
                        for col in source:
                            mpfr_lu.solve(lu, col, cancel=cancel)
                self.assertEqual(polls, stop)
                self.assertEqual(list(source), cols[1 + (stop - 1) // 4:])

    def test_functionals_mq_parity_and_guards(self):
        from atlas_tectonics._private.integration.heat import functionals_kernel as FK

        if FK.G is None:
            return

        class UnreducedFraction(Q):
            numerator = 6
            denominator = 4

        wide = Q((1 << 16384) + 3, (1 << 16384) + 5)
        backed = Q(FK.G.mpz(-9), FK.G.mpz(6))
        for value in (Q(-7, 3), Q(0, 1), wide, 1, backed, UnreducedFraction(5, 7)):
            want = FK.G.mpq(value.numerator, value.denominator)
            got = FK.mq(value)
            self.assertIs(type(got), type(want))
            self.assertEqual((got.numerator, got.denominator), (want.numerator, want.denominator))

    def test_functionals_mq_refuses_python_backend(self):
        import os
        import subprocess

        code = """
from fractions import Fraction
from atlas_tectonics._private.integration.heat import functionals_kernel as FK
assert FK.G is None
try:
    FK.mq(Fraction(3, 4))
except RuntimeError as error:
    assert 'selected sealed GMP backend' in str(error)
else:
    raise AssertionError('Expected GMP refusal')
"""
        proc = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True,
                              env=dict(os.environ, ATLAS_EXACT_ARITHMETIC='python'))
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_compact_face_build(self):
        H = core.closure
        cell = H._cell
        for shear in (Q(1, 4), Q(1, 3)):
            grid, compact, _, _, budget = heat_fixture(2, shear)
            reference = {}
            for geo in (MH.MimeticGeometry(grid, budget=budget), compact):
                seen = set()

                def compare(row, faces, intervals, cancel):
                    for j in row[2]:
                        if j in seen:
                            continue
                        seen.add(j)
                        f = faces[j]
                        self.assertTrue(all(type(x) is H.g.mpq for x in (*f.a, *f.p)))
                        # Snapshot at first use, before quadrature changes panels and exact recovery drops fan.
                        fields = {k: v.tolist() if isinstance(v, np.ndarray) else v
                                  for k, v in vars(f).items() if k not in ('panels', 'cancel')}
                        self.assertEqual(f.panels, {})
                        if geo is compact:
                            self.assertEqual(fields, reference[j])
                        else:
                            reference[j] = fields
                    return cell(row, faces, intervals, cancel)

                with patch.object(H, '_cell', compare), core.assemble(geo, 1., budget=budget):
                    self.assertEqual(len(seen), len(grid['faces']))
            self.assertEqual({r['wall'] for r in reference.values()}, {True, False})
            self.assertTrue(any(('fan' in r) == (shear == Q(1, 3)) for r in reference.values()))

    def test_fan_vertex_reuse_matches_uncached(self):
        from struct import pack
        from atlas_shared.exact.exact_arithmetic import mpfr_key

        H = core.closure
        mpq = H.g.mpq

        def pt(coords):
            return tuple(mpq(c.numerator, c.denominator) for c in coords)

        def keys(values, hp):
            if isinstance(values, tuple):
                return tuple(keys(x, hp) for x in values)
            if isinstance(values, np.ndarray):
                return tuple(mpfr_key(x, include_rc=True) if hp else pack('<d', float(x)) for x in values.flat)
            if isinstance(values, H.g.mpfr):
                return mpfr_key(values, include_rc=True)
            return values if type(values) is int else pack('<d', float(values))

        # Hexagon with collinear middle fan ray dropped: T=3, U=6 (covers dropped middle and consecutive reuse).
        raw = (pt((Q(112, 33), Q(21, 11), Q(91, 495))),
               pt((Q(-11, 3), Q(22, 5), Q(22))),
               tuple(map(pt, ((Q(0), Q(0), Q(0)), (Q(6), Q(0), Q(1)), (Q(4), Q(1), Q(7, 15)),
                              (Q(8), Q(2), Q(14, 15)), (Q(6), Q(4), Q(1, 5)), (Q(0), Q(3), Q(-3, 5))))),
               1, ('test', 'wall'), None)
        for hp in (False, True):
            for use_interval in (True, False):
                with self.subTest(hp=hp, interval=use_interval):
                    I = H._Directed()
                    active_I = I if use_interval else None
                    f = H._face(raw, 0, ((0, 1),), I, None)
                    self.assertEqual(len(f.tri), 3)
                    self.assertTrue(hasattr(f, 'ic'))
                    self.assertIsNot(f.tri[0][0][2], f.tri[1][0][1])
                    self.assertIs(f.tri[1][0][2], f.tri[2][0][1])
                    # Snapshot exact/interval operands before _panel_data runs.
                    if use_interval:
                        ii, bi, ki, rr, rc0, rc1 = f.ic
                        rsq = f.square
                    else:
                        ref_f = H._face(raw, 0, ((0, 1),), I, None)
                        ref_f._ensure_exact()
                        ii, bi, ki, rr, rc0, rc1 = ref_f.chart
                        rsq = H.F.dot(ref_f.a, ref_f.a)
                    convert = H.g.mpfr if hp else float
                    cast = (lambda q: active_I.pinch(q, hp)) if active_I else convert
                    with H.g.context(precision=H.BITS if hp else 53, round=H.g.RoundToNearest):
                        basis = H._Basis(hp, None, active_I)
                        panel = H._panel_data(f, hp, active_I)
                        self.assertEqual(len({id(t) for xyz, _, _ in panel[-1] for t in xyz}), 6)
                        self.assertLess(6, 3 * len(f.tri))
                        f.panels[hp] = panel
                        got = basis.quadrature(f)

                        ref_c0, ref_c1, ref_sq = map(cast, (rc0, rc1, rsq))
                        ref_tris = tuple(
                            (tuple(tuple(map(convert, t)) for t in tri),
                             tuple(cast(active_I.sub(active_I.point(t[bi]), active_I.mul(rr, active_I.point(t[ii]))))
                                   if active_I else convert(t[bi] - rr * t[ii]) for t in tri),
                             convert(frac))
                            for tri, frac in f.tri
                        )
                        ref_panel = (ii, bi, ki, ref_c0, ref_c1, ref_sq, tuple(map(convert, f.a)), ref_tris)
                        r0, r1, area = basis.sqrt(ref_c0), basis.sqrt(ref_c1), basis.sqrt(ref_sq)
                        ry, ruv, rw = [], [], []
                        for xyz, res, frac in ref_tris:
                            ry.append(basis.bary @ np.array(xyz, dtype=basis.dtype))
                            ruv.append(basis.bary @ np.array(
                                [[t[ii] / r0, v / r1] for t, v in zip(xyz, res, strict=True)], dtype=basis.dtype))
                            rw.append(basis.w * frac)
                        ry, rw = np.vstack(ry), np.concatenate(rw)
                        ru, rv = np.vstack(ruv).T
                        chi = np.column_stack((np.full(len(ru), basis.cast(1), basis.dtype),
                                               ru, rv, ru * ru, ru * rv, rv * rv))
                        w_mat = chi.T * rw
                        m_mat = basis.matmul(w_mat, chi)
                        ref_p = NS(A=area, n=np.asarray(ref_panel[6], dtype=basis.dtype) / area,
                                   w=rw, y=ry, M=m_mat, W=w_mat, project=basis.solve(m_mat, w_mat))

                    self.assertEqual(keys(panel, hp), keys(ref_panel, hp))
                    for field in ('A', 'n', 'w', 'y', 'M', 'W', 'project'):
                        self.assertEqual(keys(getattr(got, field), hp), keys(getattr(ref_p, field), hp))


class ScaleAwareHeatGates(unittest.TestCase):
    def test_matched_row_pair_gate_and_opposite_scale_negative_control(self):
        from atlas_tectonics._private.integration.heat import hho_k2_solver as S

        def eval_gate(r_vals, scale_vals, dt=1.0):
            r = np.zeros((len(r_vals), 2), dtype=float)
            r[:, 0] = r_vals
            _, pair_ok, _, local_g2_bw = S._pair_gate(r, np.asarray(scale_vals, dtype=float), dt)
            return pair_ok, local_g2_bw

        # 1. Small-world scale (row_J <= 1e11 J) keeps the exact 1e-14 J cutoff.
        self.assertEqual(eval_gate([1e-14, 0, 0, 0, 0, 0], [1e6] * 6)[0], True)
        self.assertEqual(eval_gate([1.01e-14, 0, 0, 0, 0, 0], [1e6] * 6)[0], False)
        # 2. Zero-exchange equilibrium passes cleanly; nonzero residual on zero-scale row is refused.
        self.assertEqual(eval_gate([0.0] * 6, [0.0] * 6), (True, 0.0))
        self.assertEqual(eval_gate([1e-30, 0, 0, 0, 0, 0], [0.0] * 6)[1], math.inf)
        # 3. Earth-scale matched row (row_J = 1e26 J, pair = 0.058 J -> ratio 5.8e-28 <= 1e-25) passes.
        ok, bw = eval_gate([0.058, 0, 0, 0, 0, 0], [1e26] * 6)
        self.assertTrue(ok)
        self.assertLessEqual(bw, S.TOL)
        # 4. Opposite-scale negative control: 1 J mismatch on a 100 J face beside a healthy 1e20 J face is REFUSED.
        ok_neg, bw_neg = eval_gate([1.0, 0, 0, 0, 0, 0, 0.0, 0, 0, 0, 0, 0],
                                   [100.0] * 6 + [1e20] * 6)
        self.assertFalse(ok_neg)
        self.assertAlmostEqual(bw_neg, 0.01)

    def test_finish_per_cell_rounding_allowance_preserves_small_worlds_and_global_bounds(self):
        from atlas_tectonics._private.integration.heat import hho_k2_finish as inward
        from atlas_tectonics._private.integration.heat import heat_interval_spec as HIS

        # Small world (T in [1.25, 1.75] K): per-cell eps_i equals EPS identically.
        budget = WorkBudget(1 << 30)
        with inward.gmp_resources.OwnedWorkspace(budget, 65536, category='test-finish-small') as work:
            ar = inward.finish_entry_arithmetic.Arithmetic(work, inward.g, inward.gmp_resources, 2, 1, 1075, lambda: False)
            old = [inward.Q(125, 100), inward.Q(175, 100)]
            cap = [inward.Q(1), inward.Q(1)]
            src = [inward.Q(0), inward.Q(0)]
            low_faces = [(0, 1, inward.Q(0))]
            step = inward._Finish(ar, old, cap, src, {}, low_faces, np.array([1.25, 1.75]),
                                  np.array([0.01]), [inward.Q(0), inward.Q(0)])
            self.assertEqual(step.eps, [inward.EPS, inward.EPS])

        # Earth-scale (T in [1473, 1573] K, large face transfer 1e17 J): eps_i widens to cell rounding,
        # while global convex-hull limits remain strictly exact and TARGET = 4.9171...E-40 J passes.
        c_small, c_big = 1.5e13, 5.0e22
        old_e = [c_small * 1523.0, c_big * 1573.0]
        cap_e = [c_small, c_big]
        with inward.gmp_resources.OwnedWorkspace(budget, 65536, category='test-finish-earth') as work:
            ar = inward.finish_entry_arithmetic.Arithmetic(work, inward.g, inward.gmp_resources, 2, 1, 1075, lambda: False)
            step = inward._Finish(ar, [inward.Q(v) for v in old_e], [inward.Q(v) for v in cap_e],
                                  [inward.Q(0), inward.Q(0)], {}, [(0, 1, inward.Q(0))],
                                  np.array([1523.0, 1573.0]), np.array([1e17]), [inward.Q(0), inward.Q(0)])
            self.assertGreater(step.eps[0], inward.EPS)
            self.assertLess(float(step.eps[0]), 1e-11)
            # Global hull [old_e[0]/c_small, old_e[1]/c_big]: limits stay strictly clamped to global hull.
            self.assertEqual(step.limits[0][0], inward.Q(old_e[0]))
            self.assertEqual(step.limits[1][1], inward.Q(old_e[1]))
        owner, info = inward.finish(
            old_e, cap_e, 94672800000.0, [0.0, 0.0], {},
            [inward.Q(v) for v in old_e], [(0, 1, inward.Q(0))], [1.0],
            np.array([1523.0, 1573.0]), np.array([0.0]), ['f0'],
            low_residual=[inward.Q(0), inward.Q(0)], target=HIS.TARGET, budget=budget)
        with owner:
            rec = owner.value.record()
            self.assertTrue(rec['exact_bounds_pass'])
            self.assertTrue(rec['exact_cell_residual_target_pass'])
            self.assertEqual(info['arm'], 'passthrough')
        self.assertEqual(budget.reserved_bytes, 0)
