"""Settings-file intake and the environment handed to a runtime child."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/src"))
from atlas_shared.execution.run_settings import (DIGEST, RunSettingsError, load_settings, read_settings,  # noqa: E402
                                                   resolve_run_settings, settings_differences, settings_receipt,
                                                   validate_settings)

SCHEMA = {"schema": "atlas.run-settings.v1"}


class RunSettings(unittest.TestCase):
    def test_input_bytes_and_pin_precede_parsing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            data = b'{ "schema": "atlas.run-settings.v1" }'
            path.write_bytes(data)
            pin = hashlib.sha256(data).hexdigest()
            self.assertEqual(load_settings(str(path), pin), SCHEMA)
            self.assertEqual(read_settings(str(path)), (SCHEMA, pin))
            for data in (b'{"caches":{"a":0,"a":0}}', b'[]', b'\xff', b'{', b' ' * (2**20 + 1)):
                with self.subTest(size=len(data)), self.assertRaises(RunSettingsError):
                    path.write_bytes(data)
                    load_settings(str(path))
            path.write_bytes(b'!')
            with self.assertRaisesRegex(RunSettingsError, "digest mismatch"):
                load_settings(str(path), pin)
            for malformed in ("nothex", pin.upper(), pin[:-1]):
                with self.subTest(pin=malformed), self.assertRaisesRegex(RunSettingsError, "invalid settings digest"):
                    load_settings(str(path), malformed)

    def test_closed_fields_and_paths(self):
        invalid = ({"schema": "other"}, {"unknown": 1}, {"exact_arithmetic": []}, {"closed_graph_interval": True},
                   {"diagnostic_captures": 1}, {"resources": " "}, {"interface_profile": "x"},
                   {"caches": {"j3": "disabled"}}, {"caches": {"unknown": None}}, {"caches": False},
                   {"plan15_assembly_contract": {}}, {"real_input_qualification": "missing"})
        for fields in invalid:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                validate_settings(SCHEMA | fields)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for fields in ({"real_input_qualification": str(root / "missing")}, {"interface_profile": str(root / ".." / "x")},
                           {"caches": {"j3": str(root / "__pycache__" / "j3")}},
                           {"caches": {"numba_cache_dir": "auto"}},
                           {"caches": {"numba_disable_jit": 1}}, {"record_spill_dir": ["not", "text"]}):
                with self.subTest(fields=fields), self.assertRaises(RunSettingsError):
                    validate_settings(SCHEMA | fields)
            contract = root / "contract"
            contract.write_bytes(b"input")
            values = SCHEMA | {"plan15_assembly_contract": {"path": str(contract),
                               "sha256": hashlib.sha256(b"input").hexdigest()}, "record_spill_dir": str(root / "new")}
            env = resolve_run_settings(validate_settings(values), environ={})["env"]
            self.assertEqual(env["ATLAS_PLAN15_ASSEMBLY_CONTRACT"], str(contract))
            self.assertFalse((root / "new").exists())
            contract.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "digest"):
                validate_settings(values)

    def test_linked_ancestor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            link = root / "link"
            target = root / "target"
            target.mkdir()
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(target), str(link))
            else:
                link.symlink_to(target, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "linked"):
                validate_settings(SCHEMA | {"focused_artifact_dir": str(link / "future")})

    def test_ticket_owns_resources(self):
        manual = "manual,cores=2,memory_gib=4"
        parent = {"RUNQ_TICKET_GIB": "2", "ATLAS_RESOURCES": manual, "ATLAS_UNUSED": "old"}
        self.assertEqual(resolve_run_settings(SCHEMA, environ=parent)["env"], {"RUNQ_TICKET_GIB": "2", "ATLAS_RESOURCES": manual})
        with self.assertRaisesRegex(ValueError, "ticket"):
            resolve_run_settings(SCHEMA | {"resources": "adaptive"}, environ=parent)
        with self.assertRaisesRegex(ValueError, "small|heavy"):
            resolve_run_settings(SCHEMA, environ=parent | {"RUNQ_SMALL_CORES": "1"})

    def test_effective_environment_and_diagnostic_argument(self):
        parent = {"ATLAS_RESOURCES": "old", "ATLAS_DIAGNOSTIC_CAPTURES": "1", "PYTHONUTF8": "1",
                  "NUMBA_CACHE_DIR": "ambient", "NUMBA_DISABLE_JIT": "1"}
        args = ["prepared"]
        values = SCHEMA | {"resources": "adaptive,cores=2", "mi_native": "off", "diagnostic_captures": True,
                           "caches": {"record_codec": "off", "heat_support": "auto"}}
        result = resolve_run_settings(validate_settings(values), argv=args, environ=parent)
        self.assertEqual(result["env"], {"ATLAS_RESOURCES": "adaptive,cores=2", "PYTHONUTF8": "1",
                         "NUMBA_CACHE_DIR": "ambient", "ATLAS_MI_NATIVE": "off", "ATLAS_RECORD_CODEC_CACHE": "off"})
        self.assertEqual(result["argv"], ["prepared", "--diagnostic-captures"])
        child = resolve_run_settings(validate_settings(values), environ=parent | {DIGEST: "ambient"}, sha256="ab" * 32)["env"]
        self.assertEqual(settings_receipt(child), {"sha256": "ab" * 32, "environment": {
            "ATLAS_MI_NATIVE": "off", "ATLAS_RECORD_CODEC_CACHE": "off", "ATLAS_RESOURCES": "adaptive,cores=2",
            "NUMBA_CACHE_DIR": "ambient"}})
        self.assertEqual(settings_receipt(result["env"])["sha256"], None)      # no digest passed: an ambient one is cleared
        mine = settings_receipt(child)
        self.assertEqual(settings_differences(mine, mine), [])
        self.assertEqual(settings_differences(mine, {"sha256": None, "environment": {"ATLAS_MI_NATIVE": "on"}}),
                         ["ATLAS_MI_NATIVE", "ATLAS_RECORD_CODEC_CACHE", "ATLAS_RESOURCES", "NUMBA_CACHE_DIR", "sha256"])
        self.assertIsNone(settings_differences(None, mine))                    # an older record has no entry: not compared

    def test_defaults_clear_ambient_values_and_the_sentinel_isolates_target_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            numba = str(Path(directory) / "numba")
            parent = {"ATLAS_J3_COMPILED_CACHE": "ambient", "ATLAS_RESOURCES": "old", "NUMBA_CACHE_DIR": "ambient"}
            values = validate_settings(SCHEMA | {"resources": " adaptive ", "caches": {"j3": "auto",
                                       "numba_cache_dir": numba, "numba_disable_jit": True}})
            self.assertEqual(resolve_run_settings(values, environ=parent)["env"],
                             {"NUMBA_CACHE_DIR": numba, "NUMBA_DISABLE_JIT": "1"})
        argv = resolve_run_settings(SCHEMA | {"diagnostic_captures": True}, argv=["fresh", "--", "x"], environ={})["argv"]
        self.assertEqual(argv, ["fresh", "--diagnostic-captures", "--", "x"])
