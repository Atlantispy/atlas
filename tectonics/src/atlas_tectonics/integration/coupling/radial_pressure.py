"""The declared radial-pressure datum: support radii, gravity, mantle density and surface load.

Constant gravity and prescribed radii are explicit. The pressure itself is integrated by ``differential_pressure``.
SPDX-License-Identifier: AGPL-3.0-only
"""
from dataclasses import dataclass
import hashlib
import math

import numpy as np

from atlas_tectonics.integration import ports as P
from atlas_tectonics.materials.materials import _json


DATUM_SCHEMA = 'atlas.radial-pressure-datum.v1'
MODEL = 'prescribed-radii-constant-g-hydrostatic-pressure'


class RadialPressureRefused(P.PortRefused):
    """Unsupported source, geometry or pressure declaration; no partial port."""


def _refuse(message, detail, code=P.UNSUPPORTED):
    raise RadialPressureRefused(message, code, detail=detail)


def _number(value, name, *, zero=False):
    if isinstance(value, (bool, str, bytes)) or not isinstance(value, (int, float, np.integer, np.floating)):
        _refuse(name+' requires an explicit finite real scalar', name, P.MISSING_VALUE)
    try:
        value = float(value)
    except (ValueError, OverflowError):
        _refuse(name+' is not representable', name)
    if not math.isfinite(value) or (value < 0 if zero else value <= 0):
        _refuse(name+' must be finite and '+('nonnegative' if zero else 'positive'), name)
    return value


@dataclass(frozen=True, slots=True)
class RadialDatum:
    """Fixed spherical source/support radii; the base supplies a normal reaction.

    ``provenance`` declares the surface load (including an explicit zero) and
    radial constraint. The mantle extension is support only, never new stock.
    """
    reference_radius_m: float
    gravity_m_s2: float
    reference_temperature_k: float
    support_radius_m: float
    mantle_density_kg_m3: float
    surface_pressure_pa: float
    provenance: str
    basal_support: str = 'radial_constraint'

    def __post_init__(self):
        for name in ('reference_radius_m', 'gravity_m_s2', 'reference_temperature_k',
                     'support_radius_m', 'mantle_density_kg_m3', 'surface_pressure_pa'):
            object.__setattr__(self, name, _number(getattr(self, name), name, zero=name == 'surface_pressure_pa'))
        if not self.support_radius_m < self.reference_radius_m:
            _refuse('support sphere must lie strictly inside the reference sphere', 'support_radius_m')
        if type(self.provenance) is not str or not self.provenance.strip():
            _refuse('surface load and radial support require explicit provenance', 'provenance', P.MISSING_VALUE)
        if type(self.basal_support) is not str or self.basal_support != 'radial_constraint':
            _refuse('only the explicitly prescribed radial normal constraint is implemented', 'basal_support')

    def record(self):
        return dict(schema=DATUM_SCHEMA, model=MODEL,
                    **{name: getattr(self, name) for name in self.__dataclass_fields__})

    @property
    def datum_id(self):
        return hashlib.sha256(_json(self.record())).hexdigest()
