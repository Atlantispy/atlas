"""#91 Slice 1 part A: the END mesh's certified measures save to, and resume from, the completed-query store."""
from fractions import Fraction as Q
import json
import os
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from atlas_shared.execution import budgets as R
from atlas_tectonics.integration import endpoint_checkpoints as EC
from atlas_tectonics.integration.geometry import differential_geometry as D
from atlas_tectonics.integration.geometry import differential_mesh as H
from . import test_pose_rounding_width as POSE

SEEDED = os.environ.get('PYTHONHASHSEED') == '0' and sys.flags.hash_randomization == 0


class _Stop(Exception):
    pass


def _end_octant(budget):
    """The octant support as one interval's END: interval-bound support and ALE-shaped END bounds."""
    funding, initial, support = POSE.PoseRoundingWidthTests._octant(None, budget)
    interval_id = POSE._ident('interval')
    row = dict(support.record(), interval_id=interval_id, current_geometry_id=None)
    support = D._issue(D.DifferentialSupport, row, budget)
    start = initial.record()
    record = dict(interval_id=interval_id, end_time_s=row['end_time_s'], end_support_id=support.support_id,
                  grid_id=start['grid_id'], grid_lines=start['grid_lines'], trajectory_id=start['trajectory_id'],
                  partition_id=start['partition_id'], parent_partition_id=POSE._ident('parent-part'),
                  cells=[cell for cell in start['cells'] if cell['kind'] == 'collar'] +
                        [dict(kind='exterior', cell_id=POSE._ident('ext0'))])
    encoded = json.dumps(record, sort_keys=True).encode()
    bounds = SimpleNamespace(_json=encoded, bounds_id=POSE._ident('ale-bounds'), record=lambda: json.loads(encoded))
    return funding, bounds, support


def _build(directory, counts, *, width=Q(9, 25), stop=False):
    """One octant END mesh on the witness route, with a query store counting hits and saves."""
    budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
    funding, bounds, support = _end_octant(budget)
    context = SimpleNamespace(identity='a'*64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
    saves = EC.EndpointCheckpoints(directory, context=context, budget=budget)
    before = saves.before
    def counted(*args, **kwargs):
        found = before(*args, **kwargs)
        counts['hit' if found is not None else 'miss'] += 1
        return found
    saves.before = counted
    def observer(*_):
        if stop:
            # A stop after the measures' batch committed, before the mesh is finished. A failure exit publishes
            # nothing it still holds (EndpointCheckpoints.__exit__), so only committed batches resume.
            saves.flush()
            raise _Stop
    with saves:
        mesh = H.build_differential_mesh(funding, bounds, (support,), endpoint='end',
            max_geometry_volume_error_m3=width, max_leaves=128, budget=budget, max_witness_refinements=1,
            witness_observer=observer, _endpoint_checkpoints=saves)
        return mesh._json


@unittest.skipUnless(SEEDED, 'the query store needs PYTHONHASHSEED=0 from interpreter start; run by the test below')
class EndMeshQuerySaves(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.directory = held.name

    def test_stopped_mesh_resumes_from_its_saved_measure(self):
        stopped = dict(hit=0, miss=0)
        with self.assertRaises(_Stop):
            _build(self.directory, stopped, stop=True)
        resumed = dict(hit=0, miss=0)
        mesh = _build(self.directory, resumed)
        with tempfile.TemporaryDirectory() as fresh:
            unbroken = _build(fresh, dict(hit=0, miss=0))
        self.assertEqual(stopped, dict(hit=0, miss=1))
        self.assertEqual(resumed, dict(hit=1, miss=0))
        self.assertEqual(mesh, unbroken)

    def test_a_different_width_is_a_different_query(self):
        _build(self.directory, dict(hit=0, miss=0))
        other = dict(hit=0, miss=0)
        _build(self.directory, other, width=Q(1, 2))
        self.assertEqual(other, dict(hit=0, miss=1))


class SelectedRouteForwardsTheStore(unittest.TestCase):
    def test_fresh_joined_control_passes_its_store_to_the_end_mesh(self):
        from atlas_tectonics._private.integration.heat import fresh_joined_control as J
        from .heat_control_calls import control_calls
        calls = control_calls(J._advance_current_interval)
        self.assertIn('endpoint_checkpoints', [kw.get('_endpoint_checkpoints') for name, _, kw in calls
                                                if name == 'H.build_differential_mesh'])

    @unittest.skipIf(SEEDED, 'already seeded')
    def test_seeded_run(self):
        env = dict(os.environ, PYTHONHASHSEED='0',
                   PYTHONPATH=os.pathsep.join(dict.fromkeys(p or os.getcwd() for p in sys.path)))
        done = subprocess.run([sys.executable, '-B', '-m', 'unittest', '-q', f'{__name__}.EndMeshQuerySaves'],
                              env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertIn('Ran 2 tests', done.stderr)


if __name__ == '__main__':
    unittest.main()
