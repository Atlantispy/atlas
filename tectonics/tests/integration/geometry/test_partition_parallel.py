"""A moving partition computed with workers equals the serial one, through a resume, a declined row and a lost worker."""
from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys
import unittest

from atlas_tectonics.integration.parallel.worker_bootstrap import clean_child_env

ROOTS = [str(Path(find_spec(name).origin).parents[1]) for name in ('atlas_tectonics', 'atlas_shared')]


class PartitionWorkerParity(unittest.TestCase):
    def test_partition_and_saves_match_serial(self):
        # launch() requires -s -P and PYTHONHASHSEED=0; run every arm in one clean child.
        child = f"""
import sys
sys.path[:0] = {ROOTS!r}
""" + '''
from fractions import Fraction as Q
import hashlib, json, tempfile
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
    policy, before = SEL.InterfaceParallelPolicy(workers=2, child_bytes=320 << 20), budget.reserved_bytes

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
    out = dict(rows=len(rows))
    for name, target, attribute, value in (('workers', PP.PartitionSupportSession, 'launch', kept_launch),
                                           ('declined', PP, '_request', declined),
                                           ('lost', PP.PartitionSupportSession, 'launch', lost_worker)):
        sessions.clear()
        with mock.patch.object(PP.PartitionSupportSession, 'launch', kept_launch), mock.patch.object(target, attribute, value):
            issued, saved = arm(rows[:-RESUMED], True)
        stats = sessions[0].stats if sessions else {}
        out[name] = dict(same=issued == serial and saved == rows, adopted=stats.get('adopted'), declined=stats.get('declined'))
    out['reserved'] = budget.reserved_bytes-before
print(json.dumps(out))
'''
        run = subprocess.run([sys.executable, '-B', '-s', '-P', '-c', child],
                             env=clean_child_env(), capture_output=True, text=True, timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr[-3000:])
        out = json.loads(run.stdout.strip().splitlines()[-1])
        self.assertGreater(out['rows'], 1000)
        for name in ('workers', 'declined', 'lost'):
            self.assertTrue(out[name]['same'], (name, out))
        self.assertEqual(out['reserved'], 0)
        if out['workers']['adopted'] is None:
            self.skipTest('this host has no room for partition workers')
        self.assertGreater(out['workers']['adopted'], 0)
        self.assertGreater(out['declined']['adopted'], 0)
        self.assertGreater(out['declined']['declined'], 0)
        self.assertLess(out['lost']['adopted'], out['workers']['adopted'])


if __name__ == '__main__':
    unittest.main()
