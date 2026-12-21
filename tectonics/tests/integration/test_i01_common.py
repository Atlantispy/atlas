"""Focused checks for check_i01_common single-pass binding and decoding.

SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if str(Path(__file__).resolve().parents[3]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import tectonics.tools.check.check_i01_common as common


class BoundCaseAndCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "cases").mkdir()
        (self.root / "tools").mkdir()
        self.tool = self.root / "tools/tool.py"
        self.tool.write_bytes(b"print('ok')\n")
        self.case = self.root / "cases/case.json"
        self.payload = {"value": 3}
        self.raw = json.dumps(self.payload).encode("utf-8")
        self.case.write_bytes(self.raw)

    def _run_cli(self, out_path, bind):
        with (patch.object(sys, "argv", ["tool", "--output", str(out_path)]),
              patch.object(sys, "stdout", new_callable=io.StringIO)):
            code = common.run_control_cli(
                "test", "atlas.test.v1", {"python": "test"}, bind, self.case,
                lambda spec: common.finish({"matches": spec == self.payload}, got=spec["value"]),
            )
        return code, out_path.read_bytes()

    def test_run_control_cli_reads_case_once_and_preserves_digest_prefix(self):
        real_read_bytes = Path.read_bytes
        for prefix in ("", "tectonics/"):
            with self.subTest(prefix=prefix):
                out = self.root / f"receipt_{len(prefix)}.json"
                reads = []

                def tracked(path_self, *, log=reads):
                    log.append(path_self)
                    return real_read_bytes(path_self)

                def bind(pfx=prefix):
                    return common.digest_map(
                        self.root, ("tools/tool.py", "cases/case.json"), prefix=pfx)

                with patch.object(Path, "read_bytes", tracked), patch.object(
                    Path, "read_text", side_effect=AssertionError("unexpected read_text"),
                ):
                    code, receipt_bytes = self._run_cli(out, bind)

                self.assertEqual(code, 0)
                self.assertEqual(reads.count(self.case), 1)
                self.assertEqual(reads.count(self.tool), 1)
                receipt = json.loads(receipt_bytes.decode("utf-8"))
                self.assertEqual(receipt["status"], "PASS_BOUNDED_CONTROLS_ONLY")
                self.assertEqual(
                    list(receipt["source_sha256"]),
                    [prefix + "tools/tool.py", prefix + "cases/case.json"],
                )
                self.assertEqual(
                    receipt["source_sha256"][prefix + "cases/case.json"],
                    hashlib.sha256(self.raw).hexdigest(),
                )
                self.assertIsNone(common._PREHASHED.get())

    def test_invalid_utf8_and_malformed_json_keep_source_sha256_and_fail(self):
        cases = (
            ("invalid_utf8", b"\xff\xfe\xfd", "UnicodeDecodeError"),
            ("bad_json", b"{not json", "JSONDecodeError"),
        )
        for index, (label, data, error_type) in enumerate(cases):
            with self.subTest(label=label):
                self.case.write_bytes(data)
                out = self.root / f"fail_{index}.json"
                code, receipt_bytes = self._run_cli(
                    out, lambda: common.digest_map(self.root, ("tools/tool.py", "cases/case.json")))
                self.assertEqual(code, 1)
                receipt = json.loads(receipt_bytes.decode("utf-8"))
                self.assertEqual(receipt["status"], "FAIL")
                self.assertEqual(receipt["error_type"], error_type)
                self.assertEqual(
                    receipt["source_sha256"]["cases/case.json"], hashlib.sha256(data).hexdigest())
                self.assertIsNone(common._PREHASHED.get())

    def test_missing_case_omits_source_digest(self):
        self.case.unlink()
        code, receipt_bytes = self._run_cli(
            self.root / "missing.json",
            lambda: common.digest_map(self.root, ("tools/tool.py", "cases/case.json")),
        )
        self.assertEqual(code, 1)
        receipt = json.loads(receipt_bytes.decode("utf-8"))
        self.assertEqual((receipt["status"], receipt["error_type"]), ("FAIL", "FileNotFoundError"))
        self.assertNotIn("source_sha256", receipt)

    def test_failed_binding_restores_context(self):
        def broken_bind():
            raise RuntimeError("broken binding")

        report = {}
        with self.assertRaises(RuntimeError):
            common.load_bound_case(report, broken_bind, self.case)
        self.assertIsNone(common._PREHASHED.get())


if __name__ == "__main__":
    unittest.main()
