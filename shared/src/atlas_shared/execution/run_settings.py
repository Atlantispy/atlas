"""Read atlas.run-settings.v1 and prepare a runtime child environment.

The runtime's start gate parses the resource setting against the actual machine.
"""
import hashlib
import json
import os
from pathlib import Path
import stat

from atlas_shared.errors import AtlasError
from atlas_shared.execution.save_points import parse_digest
from atlas_shared.machine.resources_gate import SETTING


class RunSettingsError(ValueError, AtlasError):
    """A settings file or its combination with a launch request is invalid."""


_ENUMS = {"exact_arithmetic": ("auto", "python", "gmpy2"), "mi_native": ("auto", "off", "required"),
          "interface_parallel": ("auto", "serial", "off")}
_PATHS = {"interface_profile": "file", "focused_artifact_dir": "directory",
          "record_spill_dir": "directory", "real_input_qualification": "directory"}
_CACHES = {"j3": "ATLAS_J3_COMPILED_CACHE", "width_scan": "ATLAS_WIDTH_SCAN_CACHE",
           "record_codec": "ATLAS_RECORD_CODEC_CACHE", "record_emitter": "ATLAS_RECORD_EMITTER_CACHE",
           "heat_support": "ATLAS_HEAT_SUPPORT_CACHE"}
_FIELDS = {*_ENUMS, *_PATHS, "schema", "diagnostic_captures", "heat_workers_strict", "resources",
           "closed_graph_interval", "plan15_assembly_contract", "caches"}
_MAX_BYTES = 1 << 20
DIGEST = "ATLAS_RUN_SETTINGS_SHA256"    # the applied file's SHA-256, set by resolve_run_settings; tools/atlas.py clears it otherwise
SUPPORTED_VARIABLES = (
    SETTING, *("ATLAS_" + key.upper() for key in (*_ENUMS, *_PATHS, "closed_graph_interval")),
    "ATLAS_HEAT_WORKERS_STRICT", "ATLAS_DIAGNOSTIC_CAPTURES",
    "ATLAS_PLAN15_ASSEMBLY_CONTRACT", "ATLAS_PLAN15_ASSEMBLY_CONTRACT_SHA256",
    *_CACHES.values(), "ATLAS_J3_CACHE_ROOT", "ATLAS_WIDTH_SCAN_CACHE_ROOT",
    "ATLAS_RECORD_CODEC_CACHE_ROOT", "ATLAS_HEAT_SUPPORT_CACHE_ROOT",
    "NUMBA_DISABLE_JIT", "NUMBA_CACHE_DIR",
)


def _fail(message):
    raise RunSettingsError(message)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _fail(f"duplicate settings key: {key}")
        result[key] = value
    return result


def _path(value, kind, *, required=False, cache=False):
    if type(value) is not str or not value:
        _fail(f"expected a {kind} path")
    path = Path(value)
    if ".." in path.parts or not path.is_absolute():
        _fail(f"invalid {kind} path: {path}")
    if cache and "__pycache__" in (part.lower() for part in path.parts):
        _fail(f"cache path contains __pycache__: {path}")
    path = path.absolute()
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            if required:
                _fail(f"missing {kind}: {item}")
            break
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            _fail(f"linked settings path: {item}")
        is_file = item == path and kind == "file"
        if not (stat.S_ISREG(info.st_mode) if is_file else stat.S_ISDIR(info.st_mode)):
            _fail(f"wrong path type: {item}")
    return path


def _closed(obj, keys, name):
    if type(obj) is not dict or obj.keys() - keys:
        _fail(f"{name} must be an object with only supported fields")


def validate_settings(raw):
    """Validate a decoded settings object at entry and return it."""
    _closed(raw, _FIELDS, "settings")
    if raw.get("schema") != "atlas.run-settings.v1":
        _fail("expected schema atlas.run-settings.v1")
    for key, choices in _ENUMS.items():
        if raw.get(key) is not None and raw[key] not in choices:
            _fail(f"invalid {key}")
    for key, kind in _PATHS.items():
        if raw.get(key) is not None:
            _path(raw[key], kind, required=key == "real_input_qualification")
    caches = raw.get("caches")
    if caches is None:
        caches = {}
    _closed(caches, {*_CACHES, "numba_cache_dir", "numba_disable_jit"}, "caches")
    for key in _CACHES:
        if caches.get(key) not in (None, "auto", "off"):
            _path(caches[key], "directory", cache=True)
    if caches.get("numba_cache_dir") is not None:
        _path(caches["numba_cache_dir"], "directory", cache=True)
    for key, obj in (("heat_workers_strict", raw), ("diagnostic_captures", raw), ("numba_disable_jit", caches)):
        if obj.get(key) is not None and type(obj[key]) is not bool:
            _fail(f"{key} must be boolean")
    number = raw.get("closed_graph_interval")
    if number is not None and (type(number) is not int or number < 1):
        _fail("closed_graph_interval must be a positive integer")
    resources = raw.get("resources")
    if resources is not None:
        if type(resources) is not str or not resources.strip():
            _fail("resources must be a non-empty string")
    contract = raw.get("plan15_assembly_contract")
    if contract is not None:
        _closed(contract, {"path", "sha256"}, "plan15_assembly_contract")
        pin = parse_digest(contract.get("sha256"))
        if pin is None:
            _fail("invalid assembly contract digest")
        with _path(contract.get("path"), "file", required=True).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").digest() != pin:
                _fail("assembly contract digest mismatch")
    return raw


def load_settings(path, expected_sha256=None):
    """Read at most 1 MiB of UTF-8 settings and return the validated values."""
    return read_settings(path, expected_sha256)[0]


def read_settings(path, expected_sha256=None):
    """As load_settings, with the SHA-256 of the bytes that were validated: (values, lowercase hex)."""
    with open(path, "rb") as stream:
        data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        _fail("settings file exceeds 1 MiB")
    digest = hashlib.sha256(data)
    if expected_sha256 is not None:
        pin = parse_digest(expected_sha256)
        if pin is None:
            _fail("invalid settings digest: expected 64 lowercase hex digits")
        if digest.digest() != pin:
            _fail("settings digest mismatch")
    try:
        values = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        _fail(f"settings file is not UTF-8 JSON: {error}")
    return validate_settings(values), digest.hexdigest()


def settings_receipt(environ=None):
    """What a runtime records of its settings: the settings-file digest its environment carries, or None, and every
    settings variable present. The digest is the one the launcher supplied; a runtime started without the launcher
    records whatever it inherited. Observations for the run's record; nothing is validated here."""
    env = os.environ if environ is None else environ
    return {"sha256": env.get(DIGEST),
            "environment": {name: env[name] for name in sorted(SUPPORTED_VARIABLES) if name in env}}


def settings_differences(producer, reader):
    """The names whose recorded value differs between two settings_receipt() records, "sha256" for the file digest;
    None when either record is absent. A report for the reader's final record: nothing is refused here, and a
    reader may properly differ from its producer in resources."""
    if type(producer) is not dict or type(reader) is not dict:
        return None
    ours, theirs = ({**(record.get("environment") or {}), "sha256": record.get("sha256")}
                    for record in (producer, reader))
    return sorted(name for name in {*ours, *theirs} if ours.get(name) != theirs.get(name))


def resolve_run_settings(settings, *, argv=(), environ=None, sha256=None):
    """Resolve validated settings for one child. Leave the caller's environment and argv intact.

    ``sha256``: the settings file's digest from read_settings, passed to the child for its record."""
    parent = os.environ if environ is None else environ
    env = {k: v for k, v in parent.items() if not k.upper().startswith("ATLAS_") and k.upper() != "NUMBA_DISABLE_JIT"}
    if parent.get("RUNQ_SMALL_CORES"):
        _fail("runtime settings require a heavy ticket or an unqueued run")
    resources = settings.get("resources")
    if parent.get("RUNQ_TICKET_GIB"):    # runq books every heavy ticket's memory
        if resources is not None:
            _fail("a queue ticket owns the resource setting")
        if parent.get(SETTING):
            env[SETTING] = parent[SETTING]
    elif resources and resources.strip() != "adaptive":
        env[SETTING] = resources
    for key in (*_ENUMS, *_PATHS, "closed_graph_interval"):
        value = settings.get(key)
        if value not in (None, "auto"):
            env["ATLAS_" + key.upper()] = str(value)
    if settings.get("heat_workers_strict"):
        env["ATLAS_HEAT_WORKERS_STRICT"] = "1"
    contract = settings.get("plan15_assembly_contract")
    if contract:
        env["ATLAS_PLAN15_ASSEMBLY_CONTRACT"] = contract["path"]
        env["ATLAS_PLAN15_ASSEMBLY_CONTRACT_SHA256"] = contract["sha256"]
    caches = settings.get("caches") or {}
    for key, variable in _CACHES.items():
        if caches.get(key) not in (None, "auto"):
            env[variable] = caches[key]
    if caches.get("numba_disable_jit"):
        env["NUMBA_DISABLE_JIT"] = "1"
    if caches.get("numba_cache_dir"):
        env["NUMBA_CACHE_DIR"] = caches["numba_cache_dir"]
    if sha256 is not None:
        env[DIGEST] = sha256
    args = list(argv)
    if settings.get("diagnostic_captures"):
        args.insert(args.index("--") if "--" in args else len(args), "--diagnostic-captures")
    return {"env": env, "argv": args}
