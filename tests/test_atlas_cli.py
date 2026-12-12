"""tools/atlas.py dispatches to the existing tools unchanged (#104)."""
import contextlib
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import atlas  # noqa: E402


class AtlasCli(unittest.TestCase):
    def test_settings_apply_only_before_runtime_target(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(atlas.subprocess, "run") as run:
            path = Path(directory) / "settings.json"
            path.write_text('{"schema":"atlas.run-settings.v1","diagnostic_captures":true}', encoding="utf-8")
            run.return_value.returncode = 0
            with mock.patch.dict("os.environ", {}, clear=True):
                self.assertEqual(atlas.main(["run", "--settings", str(path), "runtime", "fresh"]), 0)
            self.assertEqual(run.call_args.args[0][-2:], ["fresh", "--diagnostic-captures"])
            self.assertEqual(run.call_args.kwargs["env"],
                             {"ATLAS_RUN_SETTINGS_SHA256": hashlib.sha256(path.read_bytes()).hexdigest()})
            self.assertEqual(atlas.main(["run", "runtime", "--settings", "target-owned"]), 0)
            self.assertIsNone(run.call_args.kwargs["env"])
            self.assertEqual(run.call_args.args[0][-2:], ["--settings", "target-owned"])
            with mock.patch.dict("os.environ", {"ATLAS_RUN_SETTINGS_SHA256": "stale", "PYTHONUTF8": "1"}, clear=True):
                self.assertEqual(atlas.main(["run", "runtime", "fresh"]), 0)      # no file applied: the digest is not inherited
            self.assertEqual(run.call_args.kwargs["env"], {"PYTHONUTF8": "1"})
            with contextlib.redirect_stderr(io.StringIO()):
                for target in (["run", "chain"], ["prepare-run"], ["develop"]):
                    self.assertEqual(atlas.main(["--settings=" + str(path), *target]), 2)
                self.assertEqual(atlas.main(["--settings-sha256=abc", "run", "runtime"]), 2)
                for options in (["--settings", str(path), "--settings", str(path)], ["--settings"],
                                ["--settings", str(path), "--settings-sha256", "abc"]):
                    with self.subTest(options=options):
                        self.assertEqual(atlas.main(["run", *options, "runtime", "fresh"]), 2)
            data = b'{"schema":"atlas.run-settings.v1","mi_native":"off"}'
            path.write_bytes(data)
            with mock.patch.dict("os.environ", {"ATLAS_POOL_WIDTHS": "ambient", "PYTHONUTF8": "1"}, clear=True):
                pin = hashlib.sha256(data).hexdigest()
                self.assertEqual(atlas.main(["run", "--settings", str(path), "--settings-sha256", pin, "runtime", "fresh"]), 0)
            self.assertEqual(run.call_args.kwargs["env"],
                             {"PYTHONUTF8": "1", "ATLAS_MI_NATIVE": "off", "ATLAS_RUN_SETTINGS_SHA256": pin})

    def test_settings_the_os_refuses_exit_2(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text('{"schema":"atlas.run-settings.v1","resources":"a\\u0000b"}', encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(atlas.main(["run", "--settings", str(path), "runtime", "fresh"]), 2)
            self.assertIn("atlas.py:", err.getvalue())

    def test_every_script_target_exists(self):
        for group, targets in atlas.SCRIPTS.items():
            for target, (script, _) in targets.items():
                with self.subTest(command=f"{group} {target}"):
                    self.assertTrue((ROOT / script).is_file(), script)

    def test_target_arguments_and_exit_code_pass_through(self):
        with mock.patch.object(atlas.subprocess, "run", return_value=subprocess.CompletedProcess([], 3)) as run:
            self.assertEqual(atlas.main(["check", "tests", "--help", "-j", "2"]), 3)
            self.assertEqual(run.call_args.args[0],
                             [sys.executable, "-B", str(ROOT / "tools/run_tests_parallel.py"), "--help", "-j", "2"])
            atlas.main(["develop", "doctor"])
            self.assertEqual(run.call_args.args[0],
                             [sys.executable, "-I", "-B", str(ROOT / "tools/develop.py"), "doctor"])

    def test_target_help_is_the_targets_own(self):
        done = subprocess.run([sys.executable, "-B", str(ROOT / "tools/atlas.py"), "check", "public-paths", "--help"],
                              capture_output=True, text=True, check=False)
        direct = subprocess.run([sys.executable, "-B", str(ROOT / "tools/check_public_paths.py"), "--help"],
                                capture_output=True, text=True, check=False)
        self.assertEqual((done.returncode, done.stdout), (direct.returncode, direct.stdout))

    def test_unknown_command_and_aliases(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(atlas.main(["check", "nothing"]), 2)
            self.assertEqual(atlas.main(["run"]), 2)
        for alias, command in (("prepare-run", ["run", "prepare"]), ("profile", ["report", "profile"])):
            with self.subTest(alias=alias), contextlib.redirect_stderr(io.StringIO()):
                codes = []
                for argv in ([alias], command):
                    with self.assertRaises(SystemExit) as stop:
                        atlas.main(argv)    # missing required arguments
                    codes.append(stop.exception.code)
                self.assertEqual(codes, [2, 2])

    def test_group_help_and_a_run_from_elsewhere(self):
        for group in ("run", "check", "report"):
            with self.subTest(group=group), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(atlas.main([group, "--help"]), 0)
                self.assertIn("public-paths", out.getvalue())
        with tempfile.TemporaryDirectory() as elsewhere:
            done = subprocess.run([sys.executable, "-B", str(ROOT / "tools/atlas.py"), "check", "public-paths", "--help"],
                                  cwd=elsewhere, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_in_process_targets_get_their_arguments(self):
        import check_tectonics_environment
        import verify_candidate
        for module, command in ((check_tectonics_environment, "environment"), (verify_candidate, "candidate")):
            with self.subTest(command=command), mock.patch.object(module, "main", return_value=5) as main:
                self.assertEqual(atlas.main(["check", command, "--all"]), 5)
                main.assert_called_once_with(["--all"])

    def test_retired_entry_points_fail_loudly(self):
        for script, target in (("check_tectonics_environment.py", "environment"), ("verify_candidate.py", "candidate")):
            with self.subTest(script=script):
                done = subprocess.run([sys.executable, "-B", str(ROOT / "tools" / script)],
                                      capture_output=True, text=True, check=False)
                self.assertEqual(done.returncode, 2)
                self.assertIn(f"tools/atlas.py check {target}", done.stderr)


if __name__ == "__main__":
    unittest.main()
