"""Pinned R2 coverage with the canonical shape helper, not a facade assumption.

The production resource facade deliberately exports only a subset of BASE.
R2 incorrectly asked it for pair_shape. This exact one-call derivative imports
that pure prospective shape function from its already pinned canonical module.
All checks, work inventories, ownership scopes and diagnostic contracts remain
unchanged. No resource API or scientific implementation is monkeypatched.
"""
from hashlib import sha256 as _repair_sha256
from pathlib import Path as _RepairPath

_REPAIR_ROOT = _RepairPath(__file__).resolve().parent
_REPAIR_SOURCE = _REPAIR_ROOT / 'private_heat_original_coverage_r2.py'
_REPAIR_BYTES = _REPAIR_SOURCE.read_bytes()
_REPAIR_BEFORE = 'shape = resources.pair_shape(pair, hexadecimal=True)'
_REPAIR_AFTER = 'shape = _CANONICAL_SHAPES.pair_shape(pair, hexadecimal=True)'
_REPAIR_TEXT = _REPAIR_BYTES.decode('utf8')
if _REPAIR_TEXT.count(_REPAIR_BEFORE) != 1:
    raise ValueError('source-text anchor missing or ambiguous: canonical-shape-r3')
_REPAIR_DERIVED = _REPAIR_TEXT.replace(_REPAIR_BEFORE, _REPAIR_AFTER, 1)
exec(compile(_REPAIR_DERIVED, str(_REPAIR_SOURCE) + '[canonical-shape-r3]', 'exec'), globals())

# Read from globals() by the exec'd R2 text above (lint cannot see it).
from atlas_tectonics._private.integration.heat import issuer_resources as _CANONICAL_SHAPES  # noqa: E402

def derivation():
    """Inspectable single-call delta; old sources and resource APIs are intact."""
    return dict(schema='atlas.private.original-coverage-canonical-shape.r3',
        derived_text_sha256=_repair_sha256(_REPAIR_DERIVED.encode('utf8')).hexdigest(),
        changes=[dict(before=_REPAIR_BEFORE, after=_REPAIR_AFTER)],
        scientific_changes=False,
        resource_api_monkeypatches=False, ownership_and_inventory_changes=False)
