"""A moving partition computed with workers equals the serial one, through a resume, a declined row and a lost worker."""
from contextlib import nullcontext
from fractions import Fraction as Q
from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys
import tracemalloc
import unittest

from atlas_tectonics.integration.parallel.worker_bootstrap import clean_child_env

ROOTS = [str(Path(find_spec(name).origin).parents[1]) for name in ('atlas_tectonics', 'atlas_shared')]


class OpeningWorkers(unittest.TestCase):
    """When the rows read ahead are enough to start the workers."""
    def test_parent_leaves_first_batches_for_admitted_workers(self):
        from unittest.mock import Mock
        from atlas_tectonics._private.integration.geometry.partition_parallel import LookAhead

        for misses, workers, prefix in ((320, 1, 256), (320, 6, 64), (512, 6, 128), (768, 8, 256), (768, 9, 192)):
            ahead = LookAhead(None, None, Mock(), (None, None, None), {})
            ahead.unsent.extend(range(misses))
            ahead._session = Mock(return_value=Mock(workers=workers))
            ahead._refill = Mock()
            ahead._open()
            self.assertEqual(list(ahead.unsent), list(range(prefix, misses)), (misses, workers))

    def opened(self, *runs, fault=False):
        """Queue and missing rows at the opening, if any, of a walk made of (count, missing) runs of entries."""
        from types import SimpleNamespace
        from unittest import mock
        from atlas_tectonics._private.integration.geometry import partition_parallel as PP
        voxel, seen = SimpleNamespace(fans={'p': ()}), []
        walk = ['row' if missing else 'native' for count, missing in runs for _ in range(count)]

        def rows():
            yield from ((step, voxel, 0) for step in walk)
            if fault:
                raise RuntimeError('the walk failed')

        ahead = PP.LookAhead(rows(), lambda *_: True, None, (None, None, None), dict(regions=[dict(plate_id='p')]))

        def opening():
            seen.append((len(ahead.queue), len(ahead.unsent)))
            ahead._stop_looking()

        count = 0
        with mock.patch.object(ahead, '_open', opening), self.assertRaises(RuntimeError) if fault else nullcontext():
            for step, *row in ahead:
                count += 1
                if step == 'missed':
                    self.assertIsNone(ahead.claim(*row, (), None, None))
        self.assertEqual(count, len(walk))
        return seen

    def test_workers_open_on_enough_missing_rows_or_a_full_queue(self):
        self.assertEqual(self.opened((3000, True)), [(768, 768)])
        self.assertEqual(self.opened(*[(1, True), (3, False)]*1500), [(2048, 512)])     # native cells leave no room for 768
        self.assertEqual(self.opened((319, True), (3000, False)), [])
        self.assertEqual(self.opened((320, True), (3000, False)), [(2048, 320)])
        self.assertEqual(self.opened((3000, False), (400, True)), [(2048, 320)])        # the queue moves on to them

    def test_a_walk_that_has_ended_opens_no_workers(self):
        for fault in (False, True):
            self.assertEqual(self.opened((320, True), (1727, False), fault=fault), [])  # its end is the 2,048th entry


class SupportOrder(unittest.TestCase):
    """One voxel's rows keep the order their full exact keys give, inside what the ordering books."""
    def setUp(self):
        from atlas_shared.execution.budgets import WorkBudget
        from atlas_tectonics._private.integration.geometry.live_partition_patch import _object_storage, owned_support
        from atlas_tectonics._private.codecs.partition_tables import _Arena
        from atlas_tectonics.integration.geometry import differential_geometry as G
        from atlas_tectonics.integration.parallel.results import decoded_capacity
        self.G, self.budget = G, WorkBudget(1 << 32)
        self.owned, self.capacity = owned_support, decoded_capacity
        self.storage = lambda value: _object_storage(value, _Arena(self.budget))[0]
        self.addCleanup(G._reset_history)

    def rows(self, steps):
        """Rows as the assembly computes them: edges of one fan share their ray records, and rows repeat edges."""
        vec, text = lambda *v: self.G._store_vec(map(Q, v)), lambda v: self.G._qtext(Q(v))
        history = [dict(angular_velocity_rad_s=vec('1/7', 0, f'-{i+2}/9'), duration_s=text(f'{i+1}/3')) for i in range(steps)]
        rays = [dict(direction=vec(f'{i}/11', '2/5', 1), angular_velocity_rad_s=vec(0, f'1/{i+3}', 0), prior_rotations=history)
                for i in range(6)]
        edges = [dict(kind='moving-ray-edge', rays=[rays[i], rays[(i+1) % 6]]) for i in range(6)]
        turned = dict(kind='snapshot-rotated', snapshot_offset_s=text('1/2'), angular_velocity_rad_s=vec(0, 0, '1/8'),
                      constraint=edges[0])
        layer = dict(convention='depth', radius_m=text(6000), top_depth_m=text(0), bottom_depth_m=text(10))
        made = []
        for i in range(14):
            # The same name can mean another constraint in another row, and the last two rows tie with the first two.
            pick = i % 12
            constraints = dict(a=edges[pick % 6], b=edges[(pick+2) % 6], c=turned if pick % 4 else edges[3],
                               d=dict(kind='fixed-plane', normal=vec(0, 0, 1), offset=text(pick//5)))
            parts = [dict(constraints=[['a', 1], ['b', -1]]), dict(constraints=[['d', 1 if pick % 2 else -1], ['c', 1]])]
            made.append(dict(number=i, radial_layer=layer, kind='inherited', material_angular_velocity_rad_s=vec(0, 0, '1/5'),
                             duration_s=text(9), constraints=constraints, components=parts[::1 if pick % 3 else -1]))
        return made

    def expected(self, rows):
        """The full key of every row, written out: no ranks and no shared work."""
        G = self.G

        def key(row):
            exact = {name: G._constraint_key(value) for name, value in row['constraints'].items()}
            return (G._layer_order_key(row['radial_layer']), row['kind'], G._load_vec(row['material_angular_velocity_rad_s']),
                    G.W._decode(row['duration_s']),
                    tuple(sorted(tuple(sorted((exact[n], sign) for n, sign in part['constraints'])) for part in row['components'])))
        return [row['number'] for row in sorted(rows, key=key, reverse=True)]

    def pending(self, rows, saved):
        """(owned row, region or None) as the assembly holds them: a saved row is a decoded tree, a computed one shares its rays."""
        made = []
        for i, row in enumerate(rows):
            text = self.G.canonical_json(row)
            made.append((self.owned(json.loads(text), self.budget, decoded=self.capacity(text)), i) if saved(i) else
                        (self.owned(row, self.budget), None))
        return made

    def test_computed_saved_and_mixed_rows_keep_the_exact_order_within_the_booking(self):
        for steps in (0, 1, 40):
            rows = self.rows(steps)
            expected = self.expected(rows)
            for name, saved in (('computed', lambda i: False), ('saved', lambda i: True), ('mixed', lambda i: i % 3 == 0)):
                with self.subTest(steps=steps, rows=name):
                    pending = self.pending(rows, saved)
                    self.G._reset_history()
                    tracemalloc.start()
                    try:
                        lease = self.G._order_supports(pending, self.budget)
                        peak = tracemalloc.get_traced_memory()[1]
                    finally:
                        tracemalloc.stop()
                    self.assertEqual([row.value['number'] for row, _ in pending], expected)
                    self.assertLess(peak, lease.size)

    def test_a_computed_row_is_booked_for_every_repeat_of_a_ray_its_edges_share(self):
        row = self.rows(200)[0]
        shared = row['constraints']['a']['rays'][0]
        row['constraints'] = {str(i): dict(kind='moving-ray-edge', rays=[shared, dict(
            shared, prior_rotations=[], direction=self.G._store_vec((Q(i), Q(1), Q(1))))]) for i in range(120)}
        row['components'] = [dict(constraints=[[str(i), 1] for i in range(120)])]
        pending = [(self.owned(row, self.budget), None)]
        tracemalloc.start()
        try:
            lease = self.G._order_supports(pending, self.budget)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertGreater(peak, pending[0][0]._owner.size)     # the row's own booking counts that ray once
        self.assertLess(peak, lease.size)

    def test_a_saved_row_is_booked_for_the_fields_the_assembly_adds(self):
        for steps in (0, 40):
            text = self.G.canonical_json(self.rows(steps)[0])
            owned = self.owned(json.loads(text), self.budget, decoded=self.capacity(text))
            row = owned.value
            row.update((name, f'{name:<64}') for name in ('grid_id', 'radial_band', 'chart', 'source_chart_id', 'finite_stock_id',
                                                         'stock_lineage', 'birth_boundary_id', 'birth_side'))
            for i, part in enumerate(row['components']):
                part.update(logical_cell_id=f'{i:064x}', parent_cell_id=f'{i+9:064x}', start_identity=f'{i:<120}')
            self.assertLess(self.storage(row), owned._owner.size-65536)


class PartitionWorkerParity(unittest.TestCase):
    def test_partition_and_saves_match_serial(self):
        # launch() requires -s -P and PYTHONHASHSEED=0; run every arm in one clean child.
        child = f"""
import sys
sys.path[:0] = {ROOTS!r}
""" + '''
from fractions import Fraction as Q
import hashlib, json, os, tempfile
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
import numpy as np
import psutil
from atlas_shared.execution.budgets import WorkBudget
from atlas_shared.machine import resources_monitor as MON
from atlas_tectonics._fixtures.tests.i04_differential_modes import ORIGINAL_CONTROL
from atlas_tectonics._private.integration.geometry import partition_parallel as PP
from atlas_tectonics._private.integration.heat import runtime_radial_fixture as RF
from atlas_tectonics.integration import endpoint_checkpoints as EC
from atlas_tectonics.integration.geometry import differential_coupling as DC, differential_geometry as G, volume as V
from atlas_tectonics.integration.parallel import selection as SEL
from atlas_tectonics.integration.reuse import ExecutionContext

RESUMED = 90        # rows the worker arms still have to compute
PP.OPEN_MISSES, PP.START_ROWS, PP.BATCH_ROWS = 24, 8, 8
budget = WorkBudget(1 << 34, max_predicate_work_units=1 << 40)
reading, request, launch = MON.reading, PP._request, PP.PartitionSupportSession.launch
sessions = []


def kept_launch(self, jobs, timeout):
    if self not in sessions:
        sessions.append(self)
    return launch(self, jobs, timeout)


def lost_worker(self, jobs, timeout):
    batch = kept_launch(self, jobs, timeout)
    if self.stats['started'] == 3:
        for process in psutil.Process().children(recursive=True):
            process.kill()
    return batch


def declined(voxel, ordinal, fans):
    return request(voxel, ordinal, ['no fan'] if (voxel.at[2]+ordinal) % 5 == 0 else fans)


with RF.radial_differential_fixture(budget=budget, pressure_space='q1-p0', material_quadrature=True) as case, \\
        ExecutionContext('reference') as context, \\
        mock.patch.object(MON, 'reading', side_effect=lambda load=None, seconds=0.05:
                          dict(reading(load, 0.0), load_percent=0.0, busy_cores=0.0)):
    sphere, collar, funding = case['source'][0], case['collar'], case['funding']
    network = sphere.network
    current = G.prepare_current_geometry(network, budget=budget)
    cells = collar.cell_geometries()
    boxes = (*cells, *(V.CartesianCell.from_record(row, budget=budget)
                       for row in funding.descriptor()['excluded_static_cells']))
    radius, base = Q(network.sphere.radius_m), cells[0]
    lines = []
    for j in range(3):
        at = -sum(base.basis[k][j]*base.origin_m[k] for k in range(3))
        lines.append(tuple(sorted({at-radius, at, at+radius, *(q for c in boxes for q in (c.lower_m[j], c.upper_m[j]))})))
    parent = G.prepare_differential_partition(funding, sphere, current, collar, grid_lines=tuple(lines),
                                              max_components=1 << 20, budget=budget)
    rates = np.array([[0., 0., 1e-3 if i == 0 else 0.] for i in range(len(network.plate_ids))])
    duration = ORIGINAL_CONTROL.duration(case)
    motion = DC._motion_from_rates(network, 1, duration, rates, case['supplies'], case['sinks'])
    interval = G.prepare_differential_interval(network, motion, end_time_s=network.time_s+duration,
        angular_velocity_by_plate_rad_s={p: tuple(r) for p, r in zip(network.plate_ids, rates)}, max_leaves=64, budget=budget)
    finite = NS(state_id='s', _owner=NS(owner_id='o'),
                record=lambda: dict(stocks=case['finite_rows'], registry_id=case['registry'].registry_id))
    # The launch gave the interface stage one worker, and the setting gives this pass two. Two cores can't show that.
    stage = 'ale' if MON.machine_cores() > 2 else None
    if stage:
        os.environ['ATLAS_RESOURCES'] = 'adaptive,cores=3'
    policy = SEL.InterfaceParallelPolicy(workers=1 if stage else 2, child_bytes=320 << 20, stage=stage)
    before = budget.reserved_bytes

    def arm(rows, parallel):
        """One assembly from a save that already holds these rows; what it issued and the rows it saved."""
        saved, put = list(rows), EC._FamilyLog.put

        def noted(log, saved_request, payload, **named):
            saved.append((saved_request, payload, named['work_units']))
            return put(log, saved_request, payload, **named)

        with tempfile.TemporaryDirectory() as folder, EC.EndpointCheckpoints(Path(folder), budget=budget,
                context=NS(identity='a'*64, backend='serial', _runtime=dict(versions={}, binaries={}))) as saves:
            prepare = lambda: G.prepare_interval_partition(parent, interval, funding, sphere, collar, budget=budget,
                finite_stock_state=finite, max_components=1 << 20, endpoint_checkpoints=saves,
                _parallel=(policy, context, None) if parallel else None)
            if rows:
                log = saves.family_log(*FAMILY[0], **FAMILY[1])
                for saved_request, payload, units in rows:
                    log.put(saved_request, payload, work_units=units, budget=budget)
            with mock.patch.object(EC._FamilyLog, 'put', noted):
                made = prepare()
            return (made.partition_id, hashlib.sha256(made._json).hexdigest(), list(made._stream_query_counts)), saved

    FAMILY, family_log = [], EC.EndpointCheckpoints.family_log

    def opened(self, *names, **named):
        FAMILY[:] = [names, named]
        return family_log(self, *names, **named)

    with mock.patch.object(EC.EndpointCheckpoints, 'family_log', opened):
        serial, rows = arm([], False)
    out = dict(rows=len(rows), one=PP.LookAhead.start(None, None, None, (SEL.InterfaceParallelPolicy(workers=1),), fans=0),
               asked=SEL.requested_workers(policy)[0])
    look, looked = PP.LookAhead._session, []

    def session(self):
        looked.append(1)
        return look(self)

    PP.LookAhead._session = session
    for name, target, attribute, value in (('workers', PP.PartitionSupportSession, 'launch', kept_launch),
                                           ('declined', PP, '_request', declined),
                                           ('lost', PP.PartitionSupportSession, 'launch', lost_worker)):
        sessions.clear()
        with mock.patch.object(PP.PartitionSupportSession, 'launch', kept_launch), mock.patch.object(target, attribute, value):
            issued, saved = arm(rows[:-RESUMED], True)
        stats = sessions[0].stats if sessions else {}
        out[name] = dict(same=issued == serial and saved == rows, adopted=stats.get('adopted'), declined=stats.get('declined'))
    out['looked'] = len(looked)
    # A full restore computes no row, so only the assembly can drop its rows' histories; the interval's own stay.
    held, order = [], G._order_supports

    def ordering(pending, budget):
        held.append(len(G._history_rows))
        return order(pending, budget)

    with mock.patch.object(G, '_order_supports', ordering):
        issued, saved = arm(rows, False)
    out['restored'] = dict(same=issued == serial and saved == rows, voxels=len(held), held=sorted(set(held[1:])))
    out['reserved'] = budget.reserved_bytes-before
print(json.dumps(out))
'''
        run = subprocess.run([sys.executable, '-B', '-s', '-P', '-c', child],
                             env=clean_child_env(), capture_output=True, text=True, timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr[-3000:])
        out = json.loads(run.stdout.strip().splitlines()[-1])
        self.assertGreater(out['rows'], 1000)
        self.assertIsNone(out['one'])       # one worker asked for outright stays serial
        self.assertEqual((out['asked'], out['looked']), (2, 3))
        for name in ('workers', 'declined', 'lost'):
            self.assertTrue(out[name]['same'], (name, out))
        self.assertTrue(out['restored']['same'], out)
        self.assertEqual(len(out['restored']['held']), 1, out)
        self.assertEqual(out['reserved'], 0)
        if out['workers']['adopted'] is None:
            self.skipTest('this host has no room for partition workers')
        self.assertGreater(out['workers']['adopted'], 0)
        self.assertGreater(out['declined']['adopted'], 0)
        self.assertGreater(out['declined']['declined'], 0)
        self.assertLess(out['lost']['adopted'], out['workers']['adopted'])


if __name__ == '__main__':
    unittest.main()
