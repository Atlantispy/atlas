"""Multi-arm numerical torque parity for pressure_walls.wall_results."""
from fractions import Fraction as Q
from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys
import unittest

from atlas_tectonics.integration.parallel.worker_bootstrap import clean_child_env

SRC = Path(find_spec('atlas_tectonics').origin).parents[1]
SHARED = Path(find_spec('atlas_shared').origin).parents[1]
CAPACITY_REASONS = frozenset({'cpu', 'memory'})


def _dec_exact(value):
    if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
        return Q(int(value[0], 16), int(value[1], 16))
    return [_dec_exact(item) for item in value]


def _nonzero(value):
    return any(_nonzero(item) for item in value) if isinstance(value, list) else value != 0


class PressureWallParityTests(unittest.TestCase):
    def test_wall_results_match_across_serial_auto_decline_and_crash(self):
        # launch() requires -s -P and PYTHONHASHSEED=0; run all arms in one clean child.
        child = f"""
import json, sys, unittest.mock
sys.path[:0] = [{str(SRC)!r}, {str(SHARED)!r}]
from fractions import Fraction as Q
from atlas_shared.machine import resources_monitor as MON
from atlas_tectonics.integration.coupling import pressure_walls as PW
from atlas_tectonics.integration.geometry import differential_pressure as DP, volume as V
from atlas_tectonics.integration.parallel import selection as SEL
from atlas_tectonics.integration.resources import WorkBudget
from atlas_tectonics.integration.reuse import ExecutionContext

enc = V._encoded
I3 = tuple(tuple(Q(int(i == j)) for j in range(3)) for i in range(3))
A, B = (Q(0), Q(0), Q(1)), (Q(1), Q(0), Q(1))
A2, B2 = (Q(0), Q(1), Q(1)), (Q(1), Q(1), Q(2))
B3 = (Q(1), Q(1, 2), Q(1))
OMEGA = (Q(0), Q(0), Q(1, 10**10))
vec = lambda v: [enc(Q(x)) for x in v]
ray = lambda d: dict(direction=vec(d), angular_velocity_rad_s=vec(OMEGA), prior_rotations=[])
edge = dict(kind='moving-ray-edge', rays=[ray(A), ray(B)])
fixed = dict(kind='fixed-plane', normal=vec((1, 0, 0)), offset=enc(Q(9)))
snap = dict(kind='snapshot-rotated', constraint=edge, snapshot_offset_s=enc(Q(1, 2)), angular_velocity_rad_s=vec(OMEGA))

budget = WorkBudget(4 << 30, max_predicate_work_units=1 << 32)
cells = [V.CartesianCell((1, 0, 1), (2, 1, 2), budget=budget),
         V.CartesianCell((1, -1, 2), (2, 1, 3), budget=budget),
         V.CartesianCell((Q(4, 3), 0, 1), (2, Q(1, 2), Q(5, 2)), budget=budget)]
regions = [
    dict(cell=cells[0], cone=(), radial=(Q(1), Q(5)), density=Q(3, 2), plate_id=None),
    dict(cell=cells[1], cone=(), world_planes=((Q(1), Q(0), Q(0), Q(9)), (Q(0), Q(-1), Q(0), Q(0), Q(1, 1000))),
         _physical_planes=((fixed, Q(1)), (edge, Q(1))), radial=(Q(1), Q(5)), density=Q(2), plate_id='plate:A'),
    dict(cell=cells[1], cone=(), world_planes=((Q(0), Q(0), Q(1), Q(0)),), _physical_planes=((snap, Q(1)),),
         radial=(Q(2), Q(4)), density=Q(5, 2), plate_id='plate:B'),
    dict(cell=cells[2], cone=((Q(1), Q(0), Q(0)), (Q(0), Q(1), Q(0)), (Q(0), Q(0), Q(1))),
         radial=(Q(1), Q(5)), density=Q(1), plate_id='plate:B'),
    dict(cell=cells[2], cone=(), radial=(Q(3, 2), Q(9, 2)), density=Q(7, 4), plate_id='plate:C'),
]
exact = DP._KernelPose(I3, Q(0))
uncertain = DP._KernelPose(I3, Q(1, 10**8), history=((OMEGA, Q(1)),))
tilted = DP._KernelPose(I3, Q(1, 10**6), history=(((Q(1), Q(0), Q(0)), Q(1, 3)), (OMEGA, Q(2))))
walls = (
    ('plate:A', 'plate:B', (A, B), exact, 'c0'),
    ('plate:A', 'plate:B', (A, B), uncertain, 'c1'),
    ('plate:B', 'plate:C', (A2, B2), uncertain, 'c2'),
    ('plate:C', 'plate:A', (B, A2), tilted, 'c3'),
    ('plate:A', 'plate:C', (A, B3), exact, 'c4'),
    ('plate:B', 'plate:A', (B, A), uncertain, 'c5'),
)
native_box = V.CartesianCell((1, -1, 1), (2, 1, 3), budget=budget)
reservoirs = (V.CartesianCell((1, 0, 1), (2, 1, 2), budget=budget),
              V.CartesianCell((1, -1, 2), (2, 1, 3), budget=budget))
profile = ((Q(1), Q(5), Q(1), Q(0)),)
args = dict(gravity=Q(1), support_radius=Q(1), radius=Q(5), width=Q(64), max_leaves=256, budget=budget)

def enc_exact(x):
    if isinstance(x, (int, Q)) and not isinstance(x, bool):
        q = Q(x)
        return [hex(q.numerator), hex(q.denominator)]
    if isinstance(x, (tuple, list)):
        return [enc_exact(v) for v in x]
    raise TypeError(type(x).__name__)

def run_arm(mode, test=None):
    if mode == 'serial':
        rows = [(f, r, [cut for cut, _ in cuts])
                for f, r, _, cuts in PW.wall_results(walls, regions, (profile, profile), native_box, reservoirs, args)]
        return dict(rows=enc_exact(rows), report=PW.reports()[-1])
    policy = SEL.InterfaceParallelPolicy(mode='auto', workers=2, child_bytes=64 << 20, predicate_units=1 << 24, ram_reserve_bytes=0)
    with ExecutionContext('reference') as ctx, PW.parallel(policy, ctx, test=test):
        rows = [(f, r, [cut for cut, _ in cuts])
                for f, r, _, cuts in PW.wall_results(walls, regions, (profile, profile), native_box, reservoirs, args)]
    return dict(rows=enc_exact(rows), report=PW.reports()[-1])

orig_reading = MON.reading
with unittest.mock.patch.object(
    MON, 'reading',
    side_effect=lambda load=None, seconds=0.05: dict(orig_reading(load, 0.0), load_percent=0.0, busy_cores=0.0),
):
    serial = run_arm('serial')
    arms = {{'auto': run_arm('auto2')}}
    if arms['auto']['report']['route'] == 'parallel':
        arms['decline'] = run_arm('auto2', test={{4: 'decline'}})
        arms['crash'] = run_arm('auto2', test={{4: 'crash'}})
print(json.dumps(dict(serial=serial, arms=arms)))
"""
        run = subprocess.run([sys.executable, '-B', '-s', '-P', '-c', child],
                             env=clean_child_env(), capture_output=True, text=True, timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        data = json.loads(run.stdout.strip().splitlines()[-1])
        serial = data['serial']
        self.assertEqual(serial['report']['route'], 'serial')
        serial_rows = _dec_exact(serial['rows'])
        for idx, (f, r, cuts) in enumerate(serial_rows):
            self.assertTrue(_nonzero(f) and _nonzero(r) and _nonzero(cuts), idx)

        arms = data['arms']
        for name in ('auto', 'decline', 'crash'):
            if name not in arms:
                break
            arm = arms[name]
            self.assertEqual(_dec_exact(arm['rows']), serial_rows, name)
            report = arm['report']
            if report['route'] == 'serial' and report.get('reason') in CAPACITY_REASONS:
                self.skipTest(f"host capacity prevented parallel pressure worker dispatch ({name}: {report['reason']}: {report['detail']})")
            self.assertEqual(report['route'], 'parallel', (name, report))
            self.assertGreaterEqual(report['workers'], 1, name)
        self.assertGreater(arms['auto']['report']['adopted'], 0)
        self.assertGreater(arms['decline']['report']['adopted'], 0)
        self.assertIn(4, arms['decline']['report']['recomputed'])
        self.assertIn(4, arms['crash']['report']['recomputed'])


if __name__ == '__main__':
    unittest.main()
