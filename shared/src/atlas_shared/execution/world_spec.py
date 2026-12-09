"""The settings check for a run profile's optional ``world`` block.

Pure and standard-library only: run preparation calls it before it creates a save, and the fresh-interval
profile reader calls it again on the pinned profile. Generating the world and checking its geometry happen later,
inside the tectonics source, before any mechanics run.
"""
from fractions import Fraction
from math import isfinite

from atlas_shared.errors import AtlasError

FIXTURE = {'kind': 'fixture', 'name': 'radial-differential-v1'}
SEEDED = 'seeded-planetary-partition'
# Each supported plate count has one boundary rule, named in the profile so its pin binds it.
RULES = {2: 'coaxial-hemisphere-carrier-left-transform-v1',
         3: 'coaxial-west-ridge-active-trench-east-idle-transform-v1'}
_REQUIRED = {'kind', 'radius_m', 'seed', 'plate_count', 'collar_cells', 'boundary_classification_rule'}
_OPTIONAL = {'lengths_m', 'depth_range_m', 'outer_grid_divisions'}


class WorldSpecError(ValueError, AtlasError):
    """A world block outside the supported settings."""


def _require(condition, message):
    if not condition:
        raise WorldSpecError(message)


def _number(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:  # a JSON integer beyond binary64
        return False


def validate_world_spec(raw):
    """Return the world a profile selects, with omitted lengths and depths filled in.

    ``None`` (no block) and the explicit fixture block both select the regression fixture and return ``FIXTURE``.
    A seeded block returns a new dict with every field present. ``outer_grid_divisions`` (default 1) splits each
    octant-wide span of the exterior heat grid; whether the resulting partition fits the run is checked by
    ``world_preflight`` and the producer, not here.
    """
    if raw is None or raw == FIXTURE:
        return dict(FIXTURE)
    _require(type(raw) is dict, 'the world block must be an object')
    kind = raw.get('kind')
    _require(kind != 'fixture', f"the only fixture world is {FIXTURE}")
    _require(kind != 'seeded-plate-layout', 'seeded-plate-layout worlds are not supported yet')
    _require(kind == SEEDED, f"world kind must be 'fixture' or '{SEEDED}'")
    keys = set(raw)
    _require(_REQUIRED <= keys <= _REQUIRED | _OPTIONAL,
             f'a seeded world needs exactly {sorted(_REQUIRED)} and may add {sorted(_OPTIONAL)}')
    radius, seed, plates, cells = raw['radius_m'], raw['seed'], raw['plate_count'], raw['collar_cells']
    _require(_number(radius) and radius > 0, 'radius_m must be a finite number above zero')
    _require(type(seed) is int and 0 <= seed < 2**128, 'seed must be an integer from 0 to 2**128 - 1')
    _require(type(plates) is int, 'plate_count must be an integer')
    _require(plates in RULES, 'plate_count must be 2 or 3; other plate counts are not supported yet')
    _require(raw['boundary_classification_rule'] == RULES[plates],
             f'a {plates}-plate world needs boundary_classification_rule {RULES[plates]!r}')
    _require(type(cells) is list and len(cells) == 3 and all(type(n) is int and n > 0 for n in cells),
             'collar_cells must be three positive integers')
    # Defaults are each rounded once from the exact fraction of the radius, so they stay plain JSON numbers.
    lengths = raw.get('lengths_m', [float(Fraction(radius) / 10)] * 3)
    _require(type(lengths) is list and len(lengths) == 3 and all(_number(n) and n > 0 for n in lengths),
             'lengths_m must be three finite numbers above zero')
    depths = raw.get('depth_range_m', [0.0, float(Fraction(radius) * 3 / 10)])
    _require(type(depths) is list and len(depths) == 2 and all(_number(n) for n in depths)
             and 0 <= depths[0] < depths[1] < radius, 'depth_range_m must be [top, bottom] with 0 <= top < bottom < radius_m')
    divisions = raw.get('outer_grid_divisions', 1)
    _require(type(divisions) is int and 1 <= divisions <= 16, 'outer_grid_divisions must be an integer from 1 to 16')
    return {**raw, 'collar_cells': list(cells), 'lengths_m': list(lengths), 'depth_range_m': list(depths),
            'outer_grid_divisions': divisions}


def is_seeded(world):
    """True for a world ``validate_world_spec`` returned for a seeded block."""
    return world['kind'] == SEEDED
