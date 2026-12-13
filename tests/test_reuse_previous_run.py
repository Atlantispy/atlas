"""#76: an identity override still requires two diagnostic profiles."""
import sys
import unittest
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name / 'src') for name in ('tectonics', 'shared')]
from atlas_tectonics._private.integration import reuse_previous_run, run_fresh_interval as fresh  # noqa: E402


class PreviousRunTests(unittest.TestCase):
    def test_override_requires_two_diagnostic_profiles(self):
        def profile(name, status):
            # Only the fields consumed after profile loading enter this test.
            data = fresh.canonical(dict(workspace='work', historical_inputs={}, native_root='native',
                                        completed_query_store='files', output_directory=name,
                                        qualification_status=status))
            return fresh.FreshProfile(Path(name), sha256(data).hexdigest(), data)

        def plan(current, prior):
            previous = profile('previous', prior)
            return reuse_previous_run.plan(profile('current', current), None, previous.path,
                                           previous.sha256, override=True, previous=previous)

        diagnostic = fresh.DIAGNOSTIC
        for current, prior in (('REVIEWED', diagnostic), (diagnostic, 'REVIEWED')):
            with self.subTest(current=current, prior=prior):
                with self.assertRaisesRegex(fresh.FreshRefused, 'diagnostic trees only'):
                    plan(current, prior)
        self.assertIs(plan(diagnostic, diagnostic)['record']['adoptable'], False)
