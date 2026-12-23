"""Ordered support-cell workers and serial replay at the mesh boundary."""
from fractions import Fraction as Q
import os
import subprocess
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from atlas_shared.execution import budgets as R
from atlas_tectonics.integration.geometry import differential_geometry as G, differential_mesh as M
from atlas_tectonics.integration.geometry import support_cells_parallel as P
from atlas_tectonics.integration.parallel.selection import InterfaceParallelPolicy
if __package__ == 'integration':
    from fixtures.differential_fixtures import ident, octant, qenc
else:
    from ..fixtures.differential_fixtures import ident, octant, qenc


def _inputs(budget):
    funding, initial, support = octant(budget, (Q(38, 100), Q(39, 100)))
    bounds = initial.record()
    bounds['support_id'] = ident('whole mesh')
    bounds['cells'][1]['positive_witness_point_m'] = [qenc(Q(1, 4))]*3
    supports = [support]
    for at in range(1, 67):
        row = support.record()
        key = ident(str(at))
        row['components'][0]['logical_cell_id'] = key
        row['constraints']['px']['offset'] = qenc(2)
        item = G._issue(G.DifferentialSupport, row, budget)
        supports.append(item)
        bounds['cells'].append(dict(kind='exterior', cell_id=key, support_id=item.support_id,
            volume_bounds_m3=[qenc(0)]*2, positive_witness_m3=qenc(0)))
    return funding, G._issue(G.DifferentialInitialBounds, bounds, budget), tuple(supports)


class SupportWorkers(unittest.TestCase):
    def test_mesh(self):
        from atlas_tectonics.integration.parallel.worker_bootstrap import clean_child_env
        paths = [str(Path(p).resolve()) for p in sys.path]
        child = f'import sys; sys.path[:]={paths!r}; from {__name__} import SupportWorkers; SupportWorkers()._mesh()'
        for backend in ('default', 'python'):
            env = clean_child_env()
            if backend == 'python':
                env['ATLAS_EXACT_ARITHMETIC'] = backend
            done = subprocess.run([sys.executable, '-B', '-s', '-P', '-c', child], env=env,
                                  capture_output=True, text=True, timeout=180)
            self.assertEqual(done.returncode, 0, done.stderr)

    def _mesh(self):
        budget = R.WorkBudget(4 << 30, max_predicate_work_units=1 << 36)
        inputs = _inputs(budget)
        native = M.B._resident() is not M.B
        units = []
        assemble = M.E._assemble
        sessions = []
        def checked(candidates, arena, **kwargs):
            if sessions:
                self.assertTrue(sessions[-1].closed)
            result = assemble(candidates, arena, **kwargs)
            units.append(arena.work_units)
            return result
        def build(policy):
            mesh = M.build_differential_mesh(*inputs, endpoint='start', max_geometry_volume_error_m3=Q(2),
                max_leaves=128, budget=budget, max_witness_refinements=1, parallel=policy)
            return mesh.geometry_id, mesh._json
        with patch.object(M.E, '_assemble', checked):
            expected = build(None)
        before = budget.reserved_bytes
        original = P.SupportCellsSession.open
        def opened(session, context):
            sessions.append(session)
            return original(session, context)
        take = M.E._MetricsReply.take
        with patch.dict(os.environ, ATLAS_RESOURCES='manual,cores=2,memory_gib=4'), \
                patch.object(M.E._MetricsReply, 'take', autospec=True, side_effect=take) as adopted, \
                patch.object(P.SupportCellsSession, 'open', opened), patch.object(M.E, '_assemble', checked):
            actual = build(InterfaceParallelPolicy(workers=1, predicate_units=1 << 25, ram_reserve_bytes=0))
            self.assertEqual(bool(adopted.call_count), native)
        self.assertEqual(sessions[0].stats['adopted'], 67, sessions[0].last_error)
        self.assertEqual(actual, expected)
        self.assertEqual(units, [units[0]]*2)
        self.assertEqual(budget.reserved_bytes, before)
        if os.environ.get('ATLAS_EXACT_ARITHMETIC') != 'python':
            self._replay(inputs[2], budget)

    def test_decoded_metrics(self):
        kernel = M.B._resident()
        if kernel is M.B:
            self.skipTest('native metrics only')
        budget = R.WorkBudget(1 << 24)
        q = kernel._library.mpq
        x, y = q(2), q(3)
        plane = (1, 0, 0, 2)
        items = ((plane, 1, ((x, y), (y, x))),)
        piece = x, (x, y, x), items
        with M.B._Arena(budget) as arena, kernel._NativeRetained(arena) as owner:
            with patch.object(kernel, '_sizeof', return_value=1 << 16):
                made = M.E._retain_metrics(*piece, owner)
            self.assertEqual(made, piece)
            self.assertIsNot(made[0], x)
            self.assertIs(made[0], made[1][2])
            self.assertIs(made[0], made[2][0][2][1][1])
        for fault in ('admission', 'settlement'):
            with M.B._Arena(budget) as arena:
                arena._metrics_decode_bytes = 1 << (24 if fault == 'admission' else 12)
                reply = M.E._MetricsReply(P.pickle.dumps([piece], protocol=5))
                arena.stack.callback(reply.clear)
                with patch.object(M.E, '_retain_metrics', side_effect=KeyboardInterrupt):
                    try:
                        M.E._assemble([('key', reply, {})], arena)
                    except R.MemoryLimitError:
                        self.assertEqual(fault, 'admission')
                    except KeyboardInterrupt as error:
                        self.assertEqual(fault, 'settlement')
                        self.assertGreaterEqual(budget.reserved_bytes, 65536+4096)
                        R._drop_preserved_workspaces(error)
                    else:
                        self.fail(fault)
            self.assertEqual(budget.reserved_bytes, 0)
            self.assertIsNone(reply.raw)
            self.assertIsNone(reply.pieces)

    def _replay(self, supports, budget):
        from atlas_tectonics._private.integration.geometry.partition_native_patch import DirectSupport
        from atlas_tectonics.integration.geometry.volume_bounds import _Arena
        policy = InterfaceParallelPolicy(workers=1, predicate_units=1 << 25, ram_reserve_bytes=0)
        measures, booked = {}, {}
        for index, support in enumerate(supports):
            key = support.record()['components'][0]['logical_cell_id']
            booked[key] = Q(1)
            measures[support.support_id, key, 'start'] = dict(leaves=1,
                lower_m3=qenc(0 if index else Q(38, 100)), upper_m3=qenc(0 if index else Q(39, 100)))

        def direct():
            for item in supports:
                proxy = DirectSupport(item.support_id, item.record(), 65536, len(item._json), budget, None, None)
                yield proxy
                proxy._row = None

        def run(selected, *, precompute=False):
            missed = []
            with _Arena(budget) as arena:
                opts = dict(endpoint='start', integration_width=Q(1), max_leaves=128, budget=budget,
                    arena=arena, subdivisions=1, shared_lines=None, measures=measures, booked=booked,
                    unbooked=missed, pose_memo={})
                result = [[(k, p, m, v.record(), r, e) for k, p, m, v, r, e in rows]
                          for rows in P.support_rows(direct(), selected, opts, _precompute=precompute)]
                return result, missed, arena.work_units

        expected = run(None)
        before = budget.reserved_bytes
        receive = P.SupportCellsSession._receive
        adopt = P.SupportCellsSession._adopt
        finish = P.SupportCellsSession._finish
        read = P.SupportLookAhead._read
        faults = ['decline', 'short', 'interrupt', 'lost', 'no_room', 'pause']
        if M.B._resident() is not M.B:
            faults.append('short_metrics')
        for fault in faults:
            seen = []
            def reading(walk):
                if fault == 'pause' and walk.queue and walk.queue[-1].at == 63:
                    with patch.object(P.SlotLease, 'attempt', return_value=None):
                        return read(walk)
                return read(walk)

            def received(session, batch, **kwargs):
                if fault == 'lost':
                    batch['failed'] = True
                    seen.append(session)
                    return
                receive(session, batch, **kwargs)
                seen.append(session)
                if fault == 'short':
                    (Path(batch['path'])/'answers.bin').write_bytes(b'')
                elif fault == 'short_metrics' and len(seen) == 1:
                    meta = P.json.loads(batch['answers'][0])
                    with (Path(batch['path'])/'answers.bin').open('r+b') as stream:
                        stream.truncate(meta['offset'] + meta['length'] + meta['metrics_length'] - 1)
                elif fault == 'decline' and len(seen) == 1:
                    batch['answers'][0] = 'declined'
            def adopted(session, *args):
                if fault == 'no_room':
                    with patch.object(P.SlotLease, 'attempt', return_value=None):
                        return adopt(session, *args)
                return adopt(session, *args)

            def finished(session, batch):
                finish(session, batch)
                if fault == 'interrupt' and session.pending is not None:
                    raise KeyboardInterrupt

            with patch.dict(os.environ, ATLAS_RESOURCES='manual,cores=2,memory_gib=4'), \
                    patch.object(P.SupportLookAhead, '_read', reading), \
                    patch.object(P.SupportCellsSession, '_receive', received), \
                    patch.object(P.SupportCellsSession, '_adopt', adopted), \
                    patch.object(P.SupportCellsSession, '_finish', finished):
                if fault == 'interrupt':
                    with self.assertRaises(KeyboardInterrupt):
                        run(policy)
                else:
                    self.assertEqual(run(policy, precompute=fault == 'short_metrics'), expected)
            self.assertTrue(seen and seen[0].closed)
            if fault == 'decline':
                self.assertEqual(seen[0].stats['adopted'], 66)
            if fault == 'pause':
                self.assertEqual(sum(r['adopted'] for r in seen[0].rows), 66)
            self.assertEqual(budget.reserved_bytes, before)
        self.assertEqual(run(InterfaceParallelPolicy(mode='off')), expected)
        # Preserve the first serial failure even when a later unbooked row
        # fails during read-ahead. No worker starts below the threshold.
        first, second = list(booked)[:2]
        booked.pop(second)
        measures[supports[0].support_id, first, 'start']['lower_m3'] = qenc(0)
        queries = M.ComponentVolumeQueries

        def fail_second(support, **kwargs):
            if support.support_id == supports[1].support_id:
                raise M.V.VolumeError('second')
            return queries(support, **kwargs)

        with patch.object(M, 'ComponentVolumeQueries', fail_second):
            with self.assertRaisesRegex(M.V.VolumeError, 'no certified positive'):
                run(policy)
            booked.pop(first)
            with self.assertRaisesRegex(M.V.VolumeError, 'second'):
                run(policy)
        booked.clear()
        self.assertEqual(run(policy), run(None))
        self.assertEqual(budget.reserved_bytes, before)
