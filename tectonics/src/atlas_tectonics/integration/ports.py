"""The I04/I05 port record: P1 columns and P5 plate motion as owned, immutable values (I04 Part A).

The record is tectonics/docs/I04_I05_PORTS.md. Every port value carries one header (parent state, interval, common
endpoint, I03 network and support identities, datum, model/parameter identity, frame, owner, producer); a missing
required value refuses and is never read as zero. P1 carries an explicit unknown mask per point; P5 has none, because
every plate of its balance has a value. Ports carry values, not transfers: every debit and credit still goes through
the I02 ledger once. Only P1 and P5 are issued; the old line-belt route that issued P2, P3, P6, P7 and P9 is retired
(docs/RETIRED.md).

P1 support is the plate-boundary trace: one point at the midpoint of every boundary edge, on each side. The GPE
torque on a rigid plate is a boundary integral (integration_driving), so these are the only columns it needs.

SPDX-License-Identifier: AGPL-3.0-only
"""
from dataclasses import dataclass, field
import math
from numbers import Real

import numpy as np

from atlas_tectonics.integration.geometry import sphere as S
from . import state as _state
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics._validation import frozen_contiguous as _frozen
from atlas_tectonics.integration.resources import json_sha256
from atlas_tectonics.materials.materials import _json


SCHEMA = 'atlas.i04-port.v1'
TRACE_SUPPORT = 'atlas.i04-trace-support.v1'
PLATE_SUPPORT = 'atlas.i04-plate-support.v1'
# Water depths are admitted only from a labelled test input ('test:' prefix) or a declared D5 producer. No D5
# producer exists yet (I08), so the producer list is empty.
MAX_LAYERS = 32          # the retained I01 GPE column bound (cases/i01_gpe_v1.json max_layers)

MISSING_VALUE = 'missing value'
STALE_IDENTITY = 'stale identity'
INCOMPATIBLE_SUPPORT = 'incompatible support'
UNIT_MISMATCH = 'unit mismatch'
UNRESOLVED_COLUMN = 'unresolved column'
UNSUPPORTED = 'unsupported'
CODES = (MISSING_VALUE, STALE_IDENTITY, INCOMPATIBLE_SUPPORT, UNIT_MISMATCH, UNRESOLVED_COLUMN, UNSUPPORTED)

LEFT, RIGHT = 'left', 'right'
COLUMN_UNITS = dict(thickness_m='m', reference_density_kg_m3='kg/m3', alpha_per_k='1/K',
                    bottom_temperature_k='K', top_temperature_k='K', water_depth_m='m')
MOTION_UNITS = dict(omega_rad_s='rad/s')


class PortRefused(TectonicsError):
    """A port value that cannot be issued or consumed; ``code`` is one of CODES.

    ``detail`` carries the underlying I01 REFUSED_* code or kernel message when a port refusal wraps one.
    """

    def __init__(self, message, code, detail=None):
        super().__init__(message)
        self.code = code
        self.detail = detail


def _name(value, label):
    """A nonblank name of at most 256 characters, refused as a port value (missing value) otherwise."""
    if type(value) is not str or not value.strip() or len(value) > 256:
        raise PortRefused(label+' must be nonblank text of at most 256 characters', MISSING_VALUE, detail=label)
    return value


def plate_support_id(network_id, plate_ids):
    """P5 support: the network's plates, in order, as a versioned record bound to network_id."""
    return json_sha256(dict(schema=PLATE_SUPPORT, network_id=network_id, plate_ids=list(plate_ids)), _json)


def _seconds(value, label):
    """Finite seconds: a Python or NumPy real scalar (not bool), stored as float."""
    try:
        valid = not isinstance(value, bool) and isinstance(value, Real) and math.isfinite(float(value))
    except (TypeError, OverflowError):
        valid = False
    if not valid:
        raise PortRefused(label+' must be finite seconds', MISSING_VALUE, detail=label)
    return float(value)


@dataclass(frozen=True, slots=True)
class Header:
    """The common header of every port value. ``endpoint_s`` is the one time both sides evaluate at.

    network_id is the I03 network; support_id the digest of the versioned support record on it; datum_id the
    shared datum's digest, or None for a value whose producer used no datum (P1 requires one); parameter_id the
    producer's model/parameter identity; frame_id the network's frame (the axes every vector is expressed in).
    P4 is reserved and refuses.
    """
    port: str
    parent_state_id: str
    interval: tuple
    endpoint_s: float
    network_id: str
    support_id: str
    datum_id: str | None
    parameter_id: str
    frame_id: str
    owner: str
    producer: str

    def __post_init__(self):
        _name(self.frame_id, 'frame')
        _name(self.owner, 'port owner')
        _name(self.producer, 'port producer')
        start, end = self.interval[:2]
        start_s, end_s = (_seconds(v, 'interval') for v in self.interval[2:])
        endpoint = _seconds(self.endpoint_s, 'endpoint_s')
        object.__setattr__(self, 'interval', (start, end, start_s, end_s))
        object.__setattr__(self, 'endpoint_s', endpoint)

    def record(self):
        return dict(schema=SCHEMA, port=self.port, parent_state_id=self.parent_state_id,
                    interval=list(self.interval), endpoint_s=self.endpoint_s, network_id=self.network_id,
                    support_id=self.support_id, datum_id=self.datum_id, parameter_id=self.parameter_id,
                    frame_id=self.frame_id, owner=self.owner, producer=self.producer)


@dataclass(frozen=True, init=False, eq=False, slots=True)
class TraceSupport(_state._Immutable):
    """P1 support on one network: every plate-boundary edge's endpoints and midpoint, in the sphere's axes.

    Edge e runs a -> b along its boundary record (closing edge included for a closed record); the left plate lies
    toward a x b (I03's convention). ``nu_left`` is the left plate's outward conormal, constant on the edge's great
    circle. Points are ordered edge-major, left then right, so point 2e+s belongs to edge e and side s. The
    support_id is the digest of this versioned record, bound to network_id.
    """
    network_id: str
    support_id: str
    radius_m: float
    boundary_ids: tuple
    edge_boundary: np.ndarray = field(repr=False)
    start: np.ndarray = field(repr=False)
    end: np.ndarray = field(repr=False)
    midpoint: np.ndarray = field(repr=False)
    nu_left: np.ndarray = field(repr=False)
    plates: tuple = field(repr=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('TraceSupport is issued by trace_support()')

    @property
    def edges(self):
        return len(self.edge_boundary)

    def point_plate(self, point):
        edge, side = divmod(int(point), 2)
        return self.plates[edge][side]

    def directions(self):
        """Point directions in sphere axes: each edge midpoint twice (left, right)."""
        return np.repeat(self.midpoint, 2, axis=0)


def trace_support(network):
    """The P1 trace support of an issued network: no snapping, the stored shared vertex directions only."""
    index = {vertex: i for i, vertex in enumerate(network.vertex_ids)}
    directions = np.asarray(network.vertex_direction, dtype=float)
    rows, starts, ends, owners = [], [], [], []
    for b, boundary in enumerate(network.boundaries):
        chain = list(boundary.vertex_ids)
        pairs = list(zip(chain, chain[1:]))+([(chain[-1], chain[0])] if boundary.closed else [])
        for first, second in pairs:
            rows.append(b)
            starts.append(directions[index[first]])
            ends.append(directions[index[second]])
            owners.append((boundary.left_plate_id, boundary.right_plate_id))
    if not rows:
        raise PortRefused('a network needs at least one boundary edge', INCOMPATIBLE_SUPPORT)
    a, b = np.array(starts), np.array(ends)
    total = a+b
    middle = total/np.linalg.norm(total, axis=1)[:, None]
    pole = np.cross(b, a)
    nu = pole/np.linalg.norm(pole, axis=1)[:, None]
    arrays = (('edge_boundary', _frozen(rows, np.int64)), ('start', _frozen(a, float)), ('end', _frozen(b, float)),
              ('midpoint', _frozen(middle, float)), ('nu_left', _frozen(nu, float)))
    ids = tuple(boundary.boundary_id for boundary in network.boundaries)
    record = dict(schema=TRACE_SUPPORT, network_id=network.network_id, radius_m=network.sphere.radius_m,
                  boundary_ids=list(ids), plates=[list(pair) for pair in owners],
                  point_order='edge-major; left then right', sides=[LEFT, RIGHT])
    return _state._issue(TraceSupport, network_id=network.network_id, support_id=S._identity(_json(record), arrays),
                         radius_m=float(network.sphere.radius_m), boundary_ids=ids, plates=tuple(owners),
                         **dict(arrays))


@dataclass(frozen=True, init=False, eq=False, slots=True)
class Columns(_state._Immutable):
    """P1: one bottom-to-top layered column per support point, with explicit unknowns.

    Layers of point i are rows offsets[i]:offsets[i+1] (the I01_GPE representation: thickness, reference density,
    expansivity, absolute bottom and top temperature). ``unknown[i]`` marks a point whose material the producer
    could not resolve; consumers refuse it. Water depth is present only from a 'test:'-labelled test input or a
    declared D5 producer (none exists yet).
    """
    header: Header
    offsets: np.ndarray = field(repr=False)
    thickness_m: np.ndarray = field(repr=False)
    reference_density_kg_m3: np.ndarray = field(repr=False)
    alpha_per_k: np.ndarray = field(repr=False)
    bottom_temperature_k: np.ndarray = field(repr=False)
    top_temperature_k: np.ndarray = field(repr=False)
    unknown: np.ndarray = field(repr=False)
    water_depth_m: object = field(repr=False)
    water_source: object
    sources: tuple
    port_id: str

    def __init__(self, *args, **kwargs):
        raise TypeError('Columns are issued by columns_port()')

    @property
    def points(self):
        return len(self.offsets)-1

    def layers(self, point):
        if self.unknown[point]:
            raise PortRefused('the column at point %d is unknown' % point, UNRESOLVED_COLUMN)
        lo, hi = int(self.offsets[point]), int(self.offsets[point+1])
        return tuple(array[lo:hi] for array in (self.thickness_m, self.reference_density_kg_m3, self.alpha_per_k,
                                                self.bottom_temperature_k, self.top_temperature_k))


def columns_port(header, offsets, thickness_m, reference_density_kg_m3, alpha_per_k, bottom_temperature_k,
                 top_temperature_k, *, unknown=None, sources, water_depth_m=None, water_source=None):
    """Issue one P1 value. Every known column needs 1..32 layers; values are copied and frozen.

    ``sources`` names, per point, the declared material or provenance (a nonblank name). Water depth requires a
    ``water_source`` that is a 'test:'-prefixed label (with a nonblank label after the prefix) or a declared D5
    producer (none exists yet); any other source is refused.
    """
    offsets = np.asarray(offsets)
    counts = np.diff(offsets)
    points = len(counts)
    unknown = np.zeros(points, bool) if unknown is None else np.asarray(unknown)
    values = []
    for name, value in (('thickness_m', thickness_m), ('reference_density_kg_m3', reference_density_kg_m3),
                        ('alpha_per_k', alpha_per_k), ('bottom_temperature_k', bottom_temperature_k),
                        ('top_temperature_k', top_temperature_k)):
        a = np.asarray(value)
        values.append((name, _frozen(a, float)))
    for source in sources:
        _name(source, 'column source')
    water = None
    if water_depth_m is not None:
        _name(water_source, 'water_source')
        w = np.asarray(water_depth_m)
        water = _frozen(w, float)
    elif water_source is not None:
        raise PortRefused('a water source without water depths', MISSING_VALUE, detail='water_depth_m')
    arrays = [('offsets', _frozen(offsets, np.int64))]+values+[('unknown', _frozen(unknown, bool))]
    if water is not None:
        arrays.append(('water_depth_m', water))
    record = dict(header=header.record(), units=COLUMN_UNITS, sources=list(sources), water_source=water_source)
    return _state._issue(Columns, header=header, water_depth_m=water, water_source=water_source, sources=sources,
                         port_id=S._identity(_json(record), arrays),
                         **{name: array for name, array in arrays if name != 'water_depth_m'})


@dataclass(frozen=True, init=False, eq=False, slots=True)
class PlateMotion(_state._Immutable):
    """P5: each plate's rigid angular velocity in the network's axes, from one D1 balance (integration_driving).

    Issued only by integration_driving.motion_port from a Balance. It holds rigid rotations only: deforming-region
    velocities have no field here, so they cannot be sent (structurally unsupported in Part A). ``evaluation``
    carries the D-P3 label of the explicit Part A evaluation.
    """
    header: Header
    plate_ids: tuple
    omega_rad_s: np.ndarray = field(repr=False)
    frame_id: str
    balance_id: str
    evaluation: str
    port_id: str

    def __init__(self, *args, **kwargs):
        raise TypeError('PlateMotion is issued by integration_driving.motion_port()')

    @property
    def duration_s(self):
        return self.header.interval[3]-self.header.interval[2]

    def omega(self, plate_id):
        return self.omega_rad_s[self.plate_ids.index(plate_id)].copy()


def _plate_motion(header, plate_ids, omega_rad_s, *, frame_id, balance_id, evaluation):
    """Private: P5 is issued only through integration_driving.motion_port, from a Balance."""
    omega = np.asarray(omega_rad_s)
    _name(frame_id, 'frame')
    _name(evaluation, 'evaluation')
    omega = _frozen(omega, float)
    record: dict[str, object] = dict(header=header.record(), units=MOTION_UNITS, plate_ids=list(plate_ids), frame_id=frame_id,
                  balance_id=balance_id, evaluation=evaluation)
    return _state._issue(PlateMotion, header=header, plate_ids=plate_ids, omega_rad_s=omega, frame_id=frame_id,
                         balance_id=balance_id, evaluation=evaluation,
                         port_id=S._identity(_json(record), (('omega_rad_s', omega),)))
