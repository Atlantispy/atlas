"""One fixed external historical-input contract; importing reads no input data.

This contract supplies names and pins, never historical admission or a replacement
review. Runtime profiles explicitly bind its ordinary workspace-contained file, or a moved save its own.
The descriptor itself is private data and is never installed in the package.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path

from atlas_shared.errors import AtlasError
from atlas_shared.execution.save_points import SavePointRefused, plain_path
from atlas_tectonics.integration.resources import is_sha256


MAX_CATALOGUE_BYTES = 64 << 10
ROLES = ('producer', 'producer_guard', 'reader', 'reader_guard', 'preparation')
_SEAL = object()


class HistoricalInputsRefused(ValueError, AtlasError):
    pass


def _require(condition, message):
    if not condition:
        raise HistoricalInputsRefused(message)


def _ordinary(value, *, directory=False):
    path = Path(value)
    try:
        plain_path(path, directory=directory)
        # Keep ordinary resolved spelling (no Windows extended-length prefix) for historical_root equality.
        return path.resolve(strict=True)
    except (OSError, SavePointRefused) as error:
        raise HistoricalInputsRefused('Ordinary input is unavailable') from error


def _read_fixed(path):
    try:
        with path.open('rb') as stream:
            raw = stream.read(MAX_CATALOGUE_BYTES+1)
    except OSError as error:
        raise HistoricalInputsRefused('Historical input catalogue could not be read') from error
    _require(len(raw) <= MAX_CATALOGUE_BYTES, 'Historical input catalogue exceeds byte limit')
    return raw


def _pairs(rows):
    result = {}
    for key, value in rows:
        _require(key not in result, 'Duplicate key in historical input catalogue')
        result[key] = value
    return result


def _invalid_number(_value):
    raise HistoricalInputsRefused('Nonfinite historical input number')


def _parse(raw):
    try:
        row = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_invalid_number)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise HistoricalInputsRefused('Malformed historical input catalogue') from error
    _require(type(row) is dict, 'Historical input catalogue must be a JSON object')
    historical = row['historical_relative']
    native = row['historical_native_relative']
    _require(type(historical) is str and historical and type(native) is str and native,
             'Historical relative paths must be nonempty strings')
    review = row['reviewed_original']
    _require(type(review) is dict, 'reviewed_original must be an object')

    def pair_table(value, count, *, modules=False):
        _require(type(value) is list and len(value) == count, 'Invalid historical pin table length')
        result, seen = [], set()
        for pair in value:
            _require(type(pair) is list and len(pair) == 2, 'Invalid historical pin entry')
            name, pin = pair
            _require(type(name) is str and name and name not in seen and is_sha256(pin),
                     'Invalid or duplicate historical pin entry')
            if modules:
                _require(name.isidentifier(), 'Invalid historical metadata module name')
            seen.add(name)
            result.append((name, pin))
        return tuple(result)

    metadata = pair_table(review['metadata_sources'], 3, modules=True)
    evidence = pair_table(review['evidence'], len(ROLES))
    database = review['database_name']
    database_pin = review['database_sha256']
    _require(type(database) is str and database and is_sha256(database_pin), 'Invalid historical database binding')
    cache = row['initial_cache']
    _require(type(cache) is dict, 'initial_cache must be an object')
    cache_name = cache['relative_to_original_source_directory']
    cache_pin = cache['sha256']
    _require(type(cache_name) is str and cache_name and is_sha256(cache_pin), 'Invalid initial cache binding')
    return (historical, native, metadata, evidence, database, database_pin, cache_name, cache_pin)


@dataclass(frozen=True, slots=True, init=False)
class HistoricalInputs:
    """Immutable authenticated data, scoped to one explicit workspace and file."""
    workspace: Path
    path: Path
    path_as_given: str
    _values: tuple
    _seal: object

    def verify(self):
        return self

    @property
    def historical_relative(self):
        return self._values[0]

    @property
    def historical_native_relative(self):
        return self._values[1]

    def reviewed_original(self):
        """Reconstruct exactly the original four fields and tuple-valued tables."""
        return dict(metadata_sources=self._values[2], evidence=self._values[3],
                    database_name=self._values[4], database_sha256=self._values[5])

    def evidence_name(self, role):
        return self._values[3][ROLES.index(role)][0]

    @property
    def initial_cache_relative(self):
        return self._values[6]

    @property
    def initial_cache_sha256(self):
        return self._values[7]

    def expected_root(self):
        """The spelling only: fresh callers never need this directory to exist."""
        return self.workspace/self.historical_relative

    def historical_root(self, explicit):
        """Current-workspace anchor and original suffix; never discover a root."""
        root = _ordinary(explicit, directory=True)
        return root

    def contains_historical_tree(self, value):
        """Preserve the copied-tree refusal wherever its component sequence occurs."""
        parts = tuple(p.casefold() for p in Path(value).parts)
        suffix = tuple(p.casefold() for p in self.historical_relative.split('/'))
        return any(parts[i:i+len(suffix)] == suffix for i in range(len(parts)-len(suffix)+1))

    def historical_import_path(self, entry):
        """The original import-path test, using only the verified root spelling."""
        root = self.expected_root()
        path = Path(entry or '.').resolve()
        if not path.is_relative_to(root):
            return False
        relative = path.relative_to(root).parts
        native = tuple(self.historical_native_relative.split('/'))
        # Retain the original native-source sibling and composed-generation rule.
        source_native = ('source', 'tectonics', 'src')
        prefix = native[0].rsplit('-r', 1)[0]+'-r'
        return not relative or relative == source_native or relative[0].startswith(prefix)


def verified(value):
    return value.verify()


def load(workspace, binding, save_root=None):
    """Read one explicitly pinned data-only descriptor; no alternate review SHA.

    A moved save on another package names the file by its full path (save_points.relocate_profile), which must lie in
    the save (``save_root``). Any other name is relative to the workspace and stays inside it."""
    workspace = _ordinary(workspace, directory=True)
    _require(type(binding) is dict, 'Historical input binding must be an object')
    relative = binding['path']
    pin = binding['sha256']
    _require(type(relative) is str and relative, 'Invalid historical input catalogue path')
    rel = Path(relative)
    root = workspace
    if save_root is not None and rel.is_absolute():
        _require(':' not in relative[len(rel.drive):] and '..' not in rel.parts,
                 'Invalid historical input catalogue path')
        _require(rel.is_relative_to(Path(os.path.abspath(save_root)))
                 or rel.is_relative_to(Path(save_root).resolve()),
                 'Historical input catalogue escapes its folder')
        root = _ordinary(save_root, directory=True)
    else:
        _require('\\' not in relative and ':' not in relative and not rel.anchor
                 and '..' not in rel.parts,
                 'Invalid historical input catalogue path')
    path = _ordinary(root/rel, directory=False)
    _require(path.is_relative_to(root), 'Historical input catalogue escapes its folder')
    raw = _read_fixed(path)
    _require(sha256(raw).hexdigest() == pin, 'Historical input catalogue SHA-256 mismatch')
    values = _parse(raw)
    result = object.__new__(HistoricalInputs)
    for name, value in dict(workspace=workspace, path=path, path_as_given=relative, _values=values, _seal=_SEAL).items():
        object.__setattr__(result, name, value)
    return result
