"""#91 Slice 1 part A: the END mesh's certified measures save to, and resume from, the completed-query store."""
from fractions import Fraction as Q
import os
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from atlas_shared.execution import budgets as R
from atlas_tectonics.integration import endpoint_checkpoints as EC
from atlas_tectonics.integration.geometry import differential_mesh as H
from tectonics.tests.integration import test_pose_rounding_width as POSE

SEEDED = os.environ.get('PYTHONHASHSEED') == '0' and sys.flags.hash_randomization == 0


class _Stop(Exception):
    pass


def _build(directory, counts, *, width=Q(9, 25), stop=False):
    """One octant mesh on the witness route, with a query store counting hits and saves."""
    budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
    # Wide bounds: the measure is computed (and saved), not taken from the bounds row.
    funding, bounds, support = POSE.PoseRoundingWidthTests._octant(None, budget, (Q(0), Q(1)))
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
        mesh = H.build_differential_mesh(funding, bounds, (support,), endpoint='start',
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
        call = J._DERIVED_TEXT.index('mesh = H.build_differential_mesh(')
        self.assertIn('_endpoint_checkpoints=endpoint_checkpoints,', J._DERIVED_TEXT[call:call+1200])

    @unittest.skipIf(SEEDED, 'already seeded')
    def test_seeded_run(self):
        done = subprocess.run([sys.executable, '-B', '-m', 'unittest', '-q', f'{__name__}.EndMeshQuerySaves'],
                              env=dict(os.environ, PYTHONHASHSEED='0'), capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertIn('Ran 2 tests', done.stderr)


if __name__ == '__main__':
    unittest.main()
