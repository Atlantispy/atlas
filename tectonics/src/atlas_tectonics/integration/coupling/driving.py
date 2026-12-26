"""D1 plate torque balance on the I03 spherical network, driven by GPE from P1 columns (I04.2, Part A).

The selected law is atlas.plate-torque-resistance.v1 (docs/I01_PHYSICAL_CONTRACT.md section 3): for each plate i,
M_i omega_i + interface reactions = b_i, with M_i = int D (|r|^2 I - r r^T) dA. This module evaluates it on the
faces and boundary edges of one issued I03 network, with no quadrature:

- Basal moments are closed form. For a region of the unit sphere bounded by great-circle arcs a -> b shorter
  than pi, with the region on the left, int n n^T dA = (2 A I - sum (c s^T + s c^T))/6, where s = a + b and
  c = ((b - a) x a)/(1 + a.b) (= tan(theta/2) times the outward conormal, evaluated without cancellation). It
  follows from Laplacian_s(n_i n_j) = 2 delta_ij - 6 n_i n_j and the divergence theorem; A is I03's own measured
  face area, so trace(int n n^T) = A. Each ring's orientation is checked (outer counter-clockwise, holes
  clockwise), because neither the trace nor the diagonal detects a reversed ring.
- GPE drives a rigid plate only through its boundary: e_k x r is divergence-free on the sphere, so
  int_P r x grad_s U dA = oint U (r x nu) ds, and on a great-circle edge int (r x nu_left) ds = R^2 (b - a). The
  traction -(L0/L) grad_s U therefore gives -(L0/L) R^2 sum_e U_e (b - a) on the edge's left plate and the
  opposite on its right. U_e is the column anomaly at the edge midpoint (P1). At a plate boundary the trace is
  single-valued, the mean of the two sides' columns, so internal GPE torques cancel; the torque that would move
  between the plates if that partition changed is reported per boundary, with the motion it would cause.
- Slab pull f = C g S n (N/m) on a trench's subducting plate gives C g S R^2 (b - a) per edge, toward the trench.
- The optional linear interface k_ij (a verification option) and a rigid mantle rotation omega_m are closed form.

Every force term is either supplied or explicitly declared omitted; a missing one refuses. Net rotation is a
diagnostic and never subtracted. The column and solve kernels reproduce the retained I01 tools
(tools/check/check_i01_gpe.py columns/Datum, tools/check/check_i01_closures.py solve_torque) without importing them; tests
check the equivalence. This is a reduced balance with authored, labelled forcing, not a generated world.

SPDX-License-Identifier: AGPL-3.0-only
"""
from dataclasses import dataclass, field
import hashlib
import math
from numbers import Real
from types import MappingProxyType
from typing import cast

import numpy as np

from atlas_shared.formulas import sphere
from atlas_tectonics.integration import ports as P
from atlas_tectonics.integration.geometry import sphere as S
from atlas_tectonics.integration import state as _state
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics._validation import finite_array
from atlas_tectonics._validation import frozen_contiguous, named_array_record_id
from atlas_tectonics.integration.geometry.junction_paths import exponential
from atlas_tectonics.materials.materials import _json, _name

SCHEMA = 'atlas.i04-driving-balance.v1'
METHOD = 'atlas.plate-torque-resistance.v1'
ROUTE = 'd1_reduced_known_forcing_v1'
PREPARED = 'atlas.i04-driving-operator.v1'
# Retained I01 policy values, unchanged: tools/check/check_i01_gpe.py POLICY and tools/check/check_i01_closures.py.
POLICY = dict(max_columns=32768, max_density_anomaly=.1, algebra_relative=1e-11)
MAX_CONDITION = 1e12           # check_i01_closures.solve_torque, literal
TRACE_PARTITION = .5           # declared single-valued plate-boundary trace: the mean of the two sides
MAX_PLATES = 4096
TERMS = ('gpe', 'slab_pull', 'mantle_traction', 'authored_torque', 'interface')

NULLSPACE = 'unresolved frame or nullspace'
DOUBLE_OWNERSHIP = 'double ownership'
MISSING_FORCE = 'missing force'
UNSUPPORTED = 'unsupported'
INVALID = 'invalid input'
RESIDUAL = 'torque residual'
STALE = 'stale identity'
CODES = (NULLSPACE, DOUBLE_OWNERSHIP, MISSING_FORCE, UNSUPPORTED, INVALID, RESIDUAL, STALE)
EVALUATION = 'explicit, single evaluation at the start of the interval; no temporal-accuracy or convergence claim'

class DrivingRefused(TectonicsError):
    """A D1 balance that cannot be formed or solved as declared; ``code`` is one of CODES. Nothing was issued."""

    def __init__(self, message, code, detail=None):
        super().__init__(message)
        self.code, self.detail = code, detail


# ---------------------------------------------------------------------------------------------------------------
# Retained I01 column kernel (tools/check/check_i01_gpe.py), reproduced: same equations, arithmetic order and refusals.

def number(value, name, *, positive=False):
    try:
        value = float(value)
    except (TypeError, OverflowError) as exc:
        raise DrivingRefused(name+" must be a real scalar", INVALID) from exc
    if not math.isfinite(value) or (positive and value <= 0):
        raise DrivingRefused(name+" outside finite support", INVALID)
    return value


def real_array(value):
    a = np.asarray(value)
    return np.asarray(a, dtype=float)


@dataclass(frozen=True)
class Datum:
    """Common basal pressure, vertical origin, gravity and reference mantle (the D5 datum; IN-07)."""
    pressure_pa: float
    compensation_elevation_m: float
    mantle_density_kg_m3: float = 3300.
    gravity_m_s2: float = 9.81
    reference_temperature_k: float = 293.15

    def __post_init__(self):
        for name in self.__dataclass_fields__:
            object.__setattr__(self, name, number(getattr(self, name), name,
                positive=name != "compensation_elevation_m"))

    def record(self):
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


def _moments(h, rb, rt):
    """Exact moments for linear density, layer order bottom to top."""
    load = h*(rb+rt)/2
    local_moment = h*h*(rb+2*rt)/6
    base = np.cumsum(h, axis=1)-h
    return load.sum(axis=1), (base*load+local_moment).sum(axis=1)


def columns(datum, thickness_m, reference_density_kg_m3, alpha_per_k,
            bottom_temperature_k, top_temperature_k):
    """Static dry support and GPE from the SAME prescribed material columns (I01_GPE.md, unchanged equations).

    h is (columns,layers); other inputs must broadcast to that exact shape. Temperature is linear within each
    layer. The anomaly g(q - m^2/(2 rm)) is evaluated without subtracting two large absolute energies. One
    deviation from the tool: a floating-point overflow is refused as DrivingRefused, not FloatingPointError.
    """
    h = real_array(thickness_m)
    try:
        rho, alpha, tb, tt = [np.broadcast_to(real_array(v), h.shape) for v in
            (reference_density_kg_m3, alpha_per_k, bottom_temperature_k, top_temperature_k)]
    except ValueError as exc:
        if isinstance(exc, DrivingRefused):
            raise
        raise DrivingRefused("column inputs must broadcast to the thickness shape", INVALID) from exc
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            db = alpha*(tb-datum.reference_temperature_k)
            dt = alpha*(tt-datum.reference_temperature_k)
            if max(float(np.max(np.abs(db))), float(np.max(np.abs(dt)))) > POLICY["max_density_anomaly"]:
                raise DrivingRefused("thermal density anomaly exceeds Boussinesq control support", INVALID)
            load, moment = _moments(h, rho*(1-db), rho*(1-dt))
            rm, g = datum.mantle_density_kg_m3, datum.gravity_m_s2
            fill = (datum.pressure_pa/g-load)/rm
            if np.any(fill < 0):
                raise DrivingRefused("column extends below supported compensation pressure", INVALID)
            anomaly = g*(moment-load*load/(2*rm))
            result = dict(surface_elevation_m=datum.compensation_elevation_m+fill+h.sum(axis=1),
                mantle_fill_m=fill, gpe_anomaly_j_m2=anomaly,
                effective_rock_load_kg_m2=load,
                reference_rock_mass_kg_m2=(rho*h).sum(axis=1),
                pressure_residual_pa=g*(rm*fill+load)-datum.pressure_pa)
    except FloatingPointError as exc:
        raise DrivingRefused("column result not representable", INVALID) from exc
    return result


# ---------------------------------------------------------------------------------------------------------------
# Retained I01 torque solve (tools/check/check_i01_closures.py solve_torque), reproduced; the residual is returned.

def datum_id(datum):
    """The shared datum's identity, for port headers."""
    if not isinstance(datum, Datum):
        return datum.datum_id
    return hashlib.sha256(_json(datum.record())).hexdigest()


def _relative(actual, expected):
    actual, expected = np.asarray(actual), np.asarray(expected)
    return float(np.linalg.norm(actual - expected) /
                 max(float(np.linalg.norm(expected)), np.finfo(float).tiny))


def _nonfinite_driving_input(message):
    return DrivingRefused(message, INVALID)


def _fsum0(terms):
    """A-36 (rule S-1): each entry the correctly rounded sum of its terms along axis 0, whatever their order."""
    terms = np.asarray(terms, dtype=float)
    out = np.empty(terms.shape[1:])
    for index in np.ndindex(out.shape):
        out[index] = math.fsum(terms[(slice(None),)+index].tolist())
    return out


def plate_order_key(network):
    """A-36 (geometric order): the plates' indices in order of a geometric key made without arithmetic. A face's key is the
    sorted tuple of its vertices' stored directions (outer ring and holes), each as stored; a plate's key is the least
    of its faces' keys. Only physical coordinates enter the key."""
    index = {vertex: i for i, vertex in enumerate(network.vertex_ids)}
    directions = network.vertex_direction
    keys = {}
    for face in network.faces:
        ring = face.vertex_ids+tuple(v for hole in face.holes for v in hole)
        key = tuple(sorted(tuple(float(x) for x in directions[index[v]]) for v in ring))
        if face.plate_id not in keys or key < keys[face.plate_id]:
            keys[face.plate_id] = key
    plates = network.plate_ids
    return tuple(sorted(range(len(plates)), key=lambda i: keys[plates[i]]))


def _rows(order):
    """The 3n row indices of the plates in ``order``."""
    return np.array([3*p+j for p in order for j in range(3)], dtype=np.int64)


def solve_torque(matrix, torque, *, rows=None, with_operator=False):
    """omega and its relative residual: symmetric, positive definite, conditioned at most 1e12, residual 1e-11.

    ``with_operator`` also returns the physical matrix already used by the solve, for local sensitivities.
    """
    matrix, torque = finite_array(np.asarray(matrix, dtype=float), "matrix", _nonfinite_driving_input, ' must be finite'), finite_array(np.asarray(torque, dtype=float), "torque", _nonfinite_driving_input, ' must be finite')
    if rows is not None:
        matrix, torque = matrix[np.ix_(rows, rows)], torque[rows]
    eigenvalues = np.linalg.eigvalsh(matrix)
    if eigenvalues[0] <= 0 or eigenvalues[-1] / eigenvalues[0] > MAX_CONDITION:
        raise DrivingRefused("unresolved frame/nullspace or ill-conditioned resistance", NULLSPACE)
    omega = np.linalg.solve(matrix, torque)
    residual = _relative(matrix @ omega, torque) if np.any(torque) else float(np.linalg.norm(omega))
    if not residual <= POLICY["algebra_relative"]:
        raise DrivingRefused("torque residual", RESIDUAL)
    if rows is not None:
        network_omega = np.empty_like(omega)
        network_omega[rows] = omega
        omega = network_omega
    return (omega, residual, matrix) if with_operator else (omega, residual)


# ---------------------------------------------------------------------------------------------------------------
# Closed-form spherical geometry.

def _edges(rings):
    for ring in rings:
        ring = np.asarray(ring, dtype=float)
        yield ring, np.roll(ring, -1, axis=0)


def edge_sum(rings):
    """sum over every ring's arcs of c s^T + s c^T, with c = ((b - a) x a)/(1 + a.b) and s = a + b.

    Every arc must be shorter than pi. Rings already carry the network's canonical orientation
    (outer ring counter-clockwise, holes clockwise).
    """
    products = []
    for a, b in _edges(rings):
        d = b-a
        x = np.cross(d, a)
        q = 1+np.einsum('ij,ij->i', a, b)
        s = a+b
        c = x/q[:, None]
        products.append(c[:, :, None]*s[:, None, :])       # A-36: gathered; one fsum per entry below
    total = _fsum0(np.concatenate(products))
    return total+total.T


def polygon_moment(rings, area_sr):
    """int n n^T dA (sr) over one region of the unit sphere: outer ring counter-clockwise, holes clockwise.

    ``area_sr`` is the region's measured area (I03 ``_measure``), so that trace(result) equals it identically.
    """
    return (2*area_sr*np.eye(3)-edge_sum(rings))/6


def arc_moment(a, b):
    """int n n^T ds along the minor great-circle arc a -> b of the unit sphere, and its angle."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    cross = np.cross(a, b)
    theta = sphere.angle_driving_cross(a, b, cross)
    t = np.cross(cross, a)
    t /= np.linalg.norm(t)
    m = (np.outer(a, a)*(theta/2+math.sin(2*theta)/4) + np.outer(t, t)*(theta/2-math.sin(2*theta)/4)
         + (np.outer(a, t)+np.outer(t, a))*math.sin(theta)**2/2)
    return m, theta


def face_moments(network):
    """Per face: (measured area sr, int n n^T dA in the sphere's axes), consistent with ``face_area_m2``.

    Rings are taken in the face's plate-local coordinates (as I03 measures them) and rotated by the plate frame.
    """
    frames = {plate: rotation.matrix for plate, rotation in network.frames.items()}
    areas, moments = [], []
    for index, face in enumerate(network.faces):
        rings = network.face_coordinates(index)
        area = S._measure(rings)
        local = polygon_moment(rings, area)
        f = np.asarray(frames[face.plate_id])
        areas.append(area)
        moments.append(f @ local @ f.T)
    return np.array(areas), np.array(moments)


# ---------------------------------------------------------------------------------------------------------------
# Declared inputs.

def _vector(value, name):
    v = np.asarray(value)
    if v.shape != (3,) or v.dtype.kind not in 'fiu' or not np.all(np.isfinite(v)):
        raise DrivingRefused(name+": three finite components required", INVALID)
    return tuple(float(x) for x in v)


def _positive(value, name):
    try:
        number_ = None if isinstance(value, bool) or not isinstance(value, Real) else float(value)
    except (TypeError, OverflowError):
        number_ = None
    if number_ is None or not math.isfinite(number_) or number_ <= 0:
        raise DrivingRefused(name+" must be positive and finite", INVALID)
    return number_


@dataclass(frozen=True, slots=True)
class Slab:
    """A declared attached slab on one trench: section mass anomaly S = int (rho_slab - rho_m) dA (kg/m) and the
    transmission factor C (IN-02/IN-03). Pull f = C g S along the subducting plate's outward conormal."""
    section_mass_anomaly_kg_m: float
    transmission: float
    source: str

    def __post_init__(self):
        _positive(self.section_mass_anomaly_kg_m, 'slab section mass anomaly')
        object.__setattr__(self, 'section_mass_anomaly_kg_m', float(self.section_mass_anomaly_kg_m))
        object.__setattr__(self, 'transmission', float(self.transmission))
        _name(self.source, 'slab source')


@dataclass(frozen=True, slots=True)
class Forcing:
    """Every D1 input with its provenance. Each term in TERMS is either supplied or named in ``omitted``.

    basal_drag_pa_s_m: plate -> D = eta_a/H_a > 0 (Pa s/m), required for every plate (it anchors the frame).
    gamma: the common L0/L for GPE; mantle_omega_rad_s: a rigid mantle rotation (the only mantle forcing admitted
    in Part A); slabs: trench boundary -> Slab, with slab_omitted naming trenches whose slab pull is the declared
    reduced omission; authored_torque_n_m: plate -> labelled known external torque; interface_k_pa_s: boundary ->
    linear k (verification option); regional_reactions: boundary -> (torque on left, torque on right), owned by a
    regional replacement. A boundary has at most one of k and a regional reaction. frame_id, when given, must be the
    network's frame: every vector here is in the network's axes, and the mantle frame is those axes
    (``mantle_label`` is only a kinematic description). Boundaries without k or a regional reaction, trenches with
    a declared omission and plates without an authored torque are recorded per item in the Balance.
    basal_drag_radius_m optionally declares the actual concentric drag surface; None preserves the original
    reference-R convention and old records.
    """
    basal_drag_pa_s_m: tuple
    provenance: str
    gamma: object = None
    mantle_omega_rad_s: object = None
    slabs: tuple = ()
    slab_omitted: tuple = ()
    authored_torque_n_m: tuple = ()
    interface_k_pa_s: tuple = ()
    regional_reactions: tuple = ()
    omitted: tuple = ()
    frame_id: object = None
    mantle_label: str = 'declared mantle reference: the network axes'
    basal_drag_radius_m: object = None

    def __post_init__(self):
        _name(self.provenance, 'forcing provenance')
        _name(self.mantle_label, 'mantle label')
        if self.frame_id is not None:
            _name(self.frame_id, 'frame')
        if type(self.omitted) is not tuple or len(set(self.omitted)) != len(self.omitted) or not set(
                self.omitted) <= set(TERMS):
            raise DrivingRefused('omitted must name distinct terms of %s' % (TERMS,), INVALID)
        drag = _pairs(self.basal_drag_pa_s_m, 'basal drag')
        object.__setattr__(self, 'basal_drag_pa_s_m', tuple((k, _positive(v, 'basal drag D')) for k, v in drag))
        if self.gamma is not None:
            object.__setattr__(self, 'gamma', _positive(self.gamma, 'L0/L'))
        if self.basal_drag_radius_m is not None:
            object.__setattr__(self, 'basal_drag_radius_m', _positive(self.basal_drag_radius_m, 'basal drag radius'))
        if self.mantle_omega_rad_s is not None:
            object.__setattr__(self, 'mantle_omega_rad_s', _vector(self.mantle_omega_rad_s, 'mantle omega'))
        slabs = _pairs(self.slabs, 'slabs')
        object.__setattr__(self, 'slabs', slabs)
        omitted = tuple(sorted(self.slab_omitted))
        object.__setattr__(self, 'slab_omitted', omitted)
        object.__setattr__(self, 'authored_torque_n_m', tuple(
            (k, _vector(v, 'authored torque')) for k, v in _pairs(self.authored_torque_n_m, 'authored torque')))
        object.__setattr__(self, 'interface_k_pa_s', tuple(
            (k, _positive(v, 'interface k')) for k, v in _pairs(self.interface_k_pa_s, 'interface k')))
        reactions = []
        for k, v in _pairs(self.regional_reactions, 'regional reactions'):
            reactions.append((k, (_vector(v[0], 'regional reaction'), _vector(v[1], 'regional reaction'))))
        object.__setattr__(self, 'regional_reactions', tuple(reactions))

    def record(self):
        record = dict(basal_drag_pa_s_m=[list(p) for p in self.basal_drag_pa_s_m], provenance=self.provenance,
                      gamma=self.gamma, mantle_omega_rad_s=self.mantle_omega_rad_s,
                      slabs=[[k, v.section_mass_anomaly_kg_m, v.transmission, v.source] for k, v in self.slabs],
                      slab_omitted=list(self.slab_omitted),
                      authored_torque_n_m=[[k, list(v)] for k, v in self.authored_torque_n_m],
                      interface_k_pa_s=[list(p) for p in self.interface_k_pa_s],
                      regional_reactions=[[k, [list(v[0]), list(v[1])]] for k, v in self.regional_reactions],
                      omitted=sorted(self.omitted), frame_id=self.frame_id, mantle_label=self.mantle_label)
        if self.basal_drag_radius_m is not None:
            record['basal_drag_radius_m'] = self.basal_drag_radius_m
        return record

    @property
    def forcing_id(self):
        return hashlib.sha256(_json(self.record())).hexdigest()


def _pairs(value, label):
    items = sorted(value.items()) if isinstance(value, dict) else list(value)
    return tuple(sorted(items))


# ---------------------------------------------------------------------------------------------------------------
# Prepared operator: geometry and drag only, reused under its complete determining identity.

@dataclass(frozen=True, init=False, eq=False, slots=True)
class Prepared(_state._Immutable):
    """The assembled resistance for one network and one drag/interface declaration (3P unknowns)."""
    network_id: str
    plate_ids: tuple
    prepared_id: str
    radius_m: float
    basal_drag_radius_m: float
    matrix: np.ndarray = field(repr=False)
    basal: np.ndarray = field(repr=False)
    geometry: np.ndarray = field(repr=False)
    face_plate: np.ndarray = field(repr=False)
    face_drag: np.ndarray = field(repr=False)
    face_tensor: np.ndarray = field(repr=False)
    interfaces: tuple = field(repr=False)
    solve_rows: np.ndarray = field(repr=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('Prepared operators are issued by prepare()')


def prepare(network, forcing):
    """Assemble M (+ B) for the network's plates. Any change of geometry, drag or interface k gives a new ID."""
    if len(network.plate_ids) > MAX_PLATES:
        raise DrivingRefused('too many plates for one dense D1 solve', UNSUPPORTED)
    plates = network.plate_ids
    drag = dict(forcing.basal_drag_pa_s_m)
    radius = float(network.sphere.radius_m)
    areas, moments = face_moments(network)
    order = {plate: i for i, plate in enumerate(plates)}
    face_plate = np.array([order[face.plate_id] for face in network.faces], dtype=np.int64)
    # Per face: K_f = A_f I - S_f (unit sphere); D_f R^4 K_f is that face's basal resistance (N m s).
    tensor = areas[:, None, None]*np.eye(3)-moments
    face_drag = np.array([drag[face.plate_id] for face in network.faces])
    drag_radius = radius if forcing.basal_drag_radius_m is None else forcing.basal_drag_radius_m
    scale = drag_radius**4
    n = len(plates)
    basal = np.zeros((n, 3, 3))
    geometry = np.zeros((n, 3, 3))
    for i in range(n):
        mask = face_plate == i
        geometry[i] = scale*_fsum0(tensor[mask])
        basal[i] = scale*_fsum0(face_drag[mask][:, None, None]*tensor[mask])
    blocks = {(i, i): [basal[i]] for i in range(n)}         # A-36: every block's terms, summed once below
    interfaces = []
    k_of = dict(forcing.interface_k_pa_s)
    known = {boundary.boundary_id: boundary for boundary in network.boundaries}
    index = {vertex: i for i, vertex in enumerate(network.vertex_ids)}
    directions = np.asarray(network.vertex_direction, dtype=float)
    for name in sorted(k_of):
        boundary = known[name]
        chain = list(boundary.vertex_ids)
        pairs = list(zip(chain, chain[1:]))+([(chain[-1], chain[0])] if boundary.closed else [])
        edges = []
        for first, second in pairs:
            m, theta = arc_moment(directions[index[first]], directions[index[second]])
            edges.append(theta*np.eye(3)-m)
        block = _fsum0(edges)
        block *= k_of[name]*radius**3
        i, j = order[boundary.left_plate_id], order[boundary.right_plate_id]
        for key, value in (((i, i), block), ((j, j), block), ((i, j), -block), ((j, i), -block)):
            blocks.setdefault(key, []).append(value)
        interfaces.append((name, i, j, frozen_contiguous(block, float)))
    matrix = np.zeros((3*n, 3*n))
    for (i, j), terms in blocks.items():
        matrix[3*i:3*i+3, 3*j:3*j+3] = _fsum0(terms)
    record = dict(schema=PREPARED, network_id=network.network_id, plates=list(plates),
                  basal_drag_pa_s_m=[list(p) for p in forcing.basal_drag_pa_s_m],
                  interface_k_pa_s=[list(p) for p in forcing.interface_k_pa_s])
    if forcing.basal_drag_radius_m is not None:
        record['basal_drag_radius_m'] = forcing.basal_drag_radius_m
    solve_rows = _rows(plate_order_key(network))
    return _state._issue(Prepared, network_id=network.network_id, plate_ids=plates, radius_m=radius,
                          solve_rows=frozen_contiguous(solve_rows, np.int64),
                         basal_drag_radius_m=drag_radius,
                         prepared_id=hashlib.sha256(_json(record)).hexdigest(), matrix=frozen_contiguous(matrix, float),
                         basal=frozen_contiguous(basal, float), geometry=frozen_contiguous(geometry, float), face_plate=frozen_contiguous(face_plate, np.int64),
                         face_drag=frozen_contiguous(face_drag, float), face_tensor=frozen_contiguous(tensor, float), interfaces=tuple(interfaces))


def _expected_prepared_id(network, forcing):
    record = dict(schema=PREPARED, network_id=network.network_id, plates=list(network.plate_ids),
                  basal_drag_pa_s_m=[list(p) for p in forcing.basal_drag_pa_s_m],
                  interface_k_pa_s=[list(p) for p in forcing.interface_k_pa_s])
    if forcing.basal_drag_radius_m is not None:
        record['basal_drag_radius_m'] = forcing.basal_drag_radius_m
    return hashlib.sha256(_json(record)).hexdigest()


# ---------------------------------------------------------------------------------------------------------------
# GPE traces from P1 columns.

def trace_anomaly(datum, port, *, water_regime=None, water_density_kg_m3=None):
    """The GPE anomaly (J/m2) at every P1 point, from the reproduced I01 column kernel.

    Water depths are accepted only in the declared zero-rigidity (Airy) regime, as a top water layer (rho_w,
    alpha 0, T_ref): I01_WATER_GPE's structural limit. Finite rigidity is refused: with no declared elastic core
    by MC-07, and with one because no spherical flexure producer exists yet (I08).
    """
    if water_regime not in (None, 'airy', 'finite'):
        raise DrivingRefused('water regime is None (dry), airy or finite', INVALID)
    if water_regime == 'finite':
        raise P.PortRefused('finite-rigidity water loading needs a declared elastic core and a spherical flexure '
                            'producer, neither available in Part A', P.UNSUPPORTED,
                            detail='REFUSED_CORE_PLACEMENT_ABSENT')
    water = port.water_depth_m
    if water_regime == 'airy':
        rho_w = number(water_density_kg_m3, 'water density', positive=True)
    points = port.points
    result = np.empty(points)
    groups = {}
    for i in range(points):
        h, rho, alpha, tb, tt = port.layers(i)
        if water_regime == 'airy':
            if water[i] > 0:
                t = datum.reference_temperature_k
                h, rho, alpha, tb, tt = (np.r_[h, water[i]], np.r_[rho, rho_w], np.r_[alpha, 0.],
                                         np.r_[tb, t], np.r_[tt, t])
        groups.setdefault(len(h), []).append((i, h, rho, alpha, tb, tt))
    for count, rows in sorted(groups.items()):
        for start in range(0, len(rows), POLICY['max_columns']):
            chunk = rows[start:start+POLICY['max_columns']]
            stacked = [np.array([row[k] for row in chunk]) for k in range(1, 6)]
            try:
                out = columns(datum, *stacked)['gpe_anomaly_j_m2']
            except DrivingRefused as exc:
                raise P.PortRefused('a trace column is outside the I01 column kernel support', P.UNSUPPORTED,
                                    detail=str(exc)) from exc
            result[[row[0] for row in chunk]] = out
    return result


# ---------------------------------------------------------------------------------------------------------------
# The balance.

@dataclass(frozen=True, init=False, eq=False, slots=True)
class Balance(_state._Immutable):
    """One solved D1 balance: angular velocities with every term, residual and power account kept separate.

    Its mappings are read-only, so record() always matches balance_id.
    """
    network_id: str
    network_time_s: float
    parent_state_id: object
    interval: object
    prepared_id: str
    forcing_id: str
    columns_id: object
    datum: object
    water_regime: object
    water_density_kg_m3: object
    plate_ids: tuple
    frame_id: str
    mantle_label: str
    omitted_slabs: tuple
    omitted_interfaces: tuple
    unauthored_plates: tuple
    omega_rad_s: np.ndarray = field(repr=False)
    terms: dict = field(repr=False)
    jump_sensitivity: tuple = field(repr=False)
    partition_motion: tuple = field(repr=False)
    net_rotation_rad_s: np.ndarray = field(repr=False)
    residual: float
    power: dict
    omitted: tuple
    trace_partition: float
    evaluation: str
    balance_id: str

    def __init__(self, *args, **kwargs):
        raise TypeError('a Balance is issued by balance()')

    def omega(self, plate_id):
        return self.omega_rad_s[self.plate_ids.index(plate_id)].copy()

    def record(self):
        return dict(schema=SCHEMA, method=METHOD, route=ROUTE, network_id=self.network_id,
                    parent_state_id=self.parent_state_id,
                    interval=None if self.interval is None else list(self.interval),
                    prepared_id=self.prepared_id, forcing_id=self.forcing_id, columns_id=self.columns_id,
                    datum=None if self.datum is None else dict(self.datum), water_regime=self.water_regime,
                    water_density_kg_m3=self.water_density_kg_m3, plate_ids=list(self.plate_ids),
                    frame_id=self.frame_id, mantle_label=self.mantle_label, network_time_s=self.network_time_s,
                    omitted_slabs=list(self.omitted_slabs), omitted_interfaces=list(self.omitted_interfaces),
                    unauthored_plates=list(self.unauthored_plates),
                    omega_rad_s=self.omega_rad_s.tolist(), residual=self.residual, power=dict(self.power),
                    omitted=list(self.omitted), trace_partition=self.trace_partition, evaluation=self.evaluation,
                    partition_motion=[[name, peak] for name, _, peak in self.partition_motion],
                    net_rotation_rad_s=self.net_rotation_rad_s.tolist(),
                    terms={k: v.tolist() for k, v in sorted(self.terms.items())},
                    jump_sensitivity=[[name, list(v)] for name, v in self.jump_sensitivity])


def _support_matches(support, network):
    if type(support) is not P.TraceSupport:
        raise P.PortRefused('a P1 trace support is required', P.INCOMPATIBLE_SUPPORT, detail='support')
    if support.network_id != network.network_id:
        raise P.PortRefused('the trace support belongs to another network', P.STALE_IDENTITY, detail='network_id')


def _interval(value, network):
    start, end, start_s, end_s = value[0], value[1], float(value[2]), float(value[3])
    return (start, end, start_s, end_s)


def balance(network, forcing, *, support=None, columns_port=None, datum=None, water_regime=None,
            water_density_kg_m3=None, prepared=None, parent_state_id=None, interval=None):
    """Solve M omega = b for one network and one declared Forcing; returns an issued Balance.

    GPE needs the network's TraceSupport, P1 columns on it and the shared Datum. ``prepared`` is reused only when
    its identity matches this network and drag/interface declaration exactly; otherwise it is refused. The parent
    state and interval come from the P1 header when GPE is used, and may be given explicitly (they must then agree);
    P5 can be issued only for a Balance that has both.
    """
    if water_regime not in (None, 'airy', 'finite'):
        raise DrivingRefused('water regime is None (dry), airy or finite', INVALID)
    if water_regime == 'airy':
        if water_density_kg_m3 is not None:
            water_density_kg_m3 = number(water_density_kg_m3, 'water density', positive=True)
    elif water_density_kg_m3 is not None:
        raise DrivingRefused('a water density without the declared Airy regime', INVALID)
    if interval is not None:
        interval = _interval(interval, network)
    if prepared is None:
        prepared = prepare(network, forcing)
    elif type(prepared) is not Prepared or prepared.prepared_id != _expected_prepared_id(network, forcing):
        raise DrivingRefused('the prepared operator does not match this network and resistance', STALE)
    plates = network.plate_ids
    order = {plate: i for i, plate in enumerate(plates)}
    n, radius = len(plates), prepared.radius_m
    terms = {}
    known = {boundary.boundary_id: boundary for boundary in network.boundaries}
    jumps = []
    if forcing.gamma is not None:
        _support_matches(support, network)
        support, columns_port = cast(P.TraceSupport, support), cast(P.Columns, columns_port)
        header = columns_port.header
        parent_state_id = header.parent_state_id
        interval = header.interval
        u = trace_anomaly(datum, columns_port, water_regime=water_regime,
                          water_density_kg_m3=water_density_kg_m3).reshape(-1, 2)
        trace = u[:, 0]+TRACE_PARTITION*(u[:, 1]-u[:, 0])
        chord = support.end-support.start
        gpe = [[np.zeros(3)] for _ in range(n)]                # A-36: gathered, one fsum per entry
        jump = {}
        scale = -forcing.gamma*radius*radius
        for e in range(support.edges):
            left, right = support.plates[e]
            contribution = scale*trace[e]*chord[e]
            gpe[order[left]].append(contribution)
            gpe[order[right]].append(-contribution)
            name = support.boundary_ids[int(support.edge_boundary[e])]
            if name not in jump:
                jump[name] = [np.zeros(3)]
            jump[name].append(scale*(u[e, 1]-u[e, 0])*chord[e])
        terms['gpe'] = np.array([_fsum0(values) for values in gpe])
        jumps = [(name, tuple(float(x) for x in _fsum0(value))) for name, value in sorted(jump.items())]
    if forcing.slabs or forcing.slab_omitted:
        slabs = dict(forcing.slabs)
        index = {vertex: i for i, vertex in enumerate(network.vertex_ids)}
        directions = np.asarray(network.vertex_direction, dtype=float)
        slab = [[np.zeros(3)] for _ in range(n)]             # A-36: gathered
        for name, record in sorted(slabs.items()):
            boundary = known[name]
            chain = list(boundary.vertex_ids)
            pairs = list(zip(chain, chain[1:]))+([(chain[-1], chain[0])] if boundary.closed else [])
            chord = _fsum0([directions[index[b]]-directions[index[a]] for a, b in pairs])
            # int r x f ds = C g S R^2 (b - a) for the left plate's outward conormal; opposite for the right.
            sign = 1. if boundary.subducting_side == 'left' else -1.
            pull = record.transmission*datum.gravity_m_s2*record.section_mass_anomaly_kg_m*radius*radius
            plate = boundary.left_plate_id if sign > 0 else boundary.right_plate_id
            slab[order[plate]].append(sign*pull*chord)
        if slabs:
            terms['slab_pull'] = np.array([_fsum0(values) for values in slab])
    if forcing.authored_torque_n_m:
        authored = np.zeros((n, 3))
        for plate, value in forcing.authored_torque_n_m:
            authored[order[plate]] = value
        terms['authored_torque'] = authored
    if forcing.regional_reactions:
        regional = [[np.zeros(3)] for _ in range(n)]          # A-36: gathered
        for name, (left, right) in forcing.regional_reactions:
            regional[order[known[name].left_plate_id]].append(left)
            regional[order[known[name].right_plate_id]].append(right)
        terms['regional_reaction'] = np.array([_fsum0(values) for values in regional])
    if forcing.mantle_omega_rad_s is not None:
        terms['mantle_traction'] = np.einsum('pij,j->pi', prepared.basal, np.asarray(forcing.mantle_omega_rad_s))
    # Missing forces stay visible per item (rulings: driving-slab-omission, driving-partial-interface).
    omitted_slabs = tuple(sorted(forcing.slab_omitted))
    owned = set(dict(forcing.interface_k_pa_s)) | set(dict(forcing.regional_reactions))
    omitted_interfaces = tuple(sorted(name for name in known if name not in owned))
    authored_plates = set(dict(forcing.authored_torque_n_m))
    unauthored = tuple(plate for plate in plates if plate not in authored_plates) if authored_plates else ()
    torque = np.zeros((n, 3))
    for value in terms.values():
        torque += value
    rows = prepared.solve_rows
    omega_flat, residual, partition_operator = solve_torque(
        prepared.matrix, torque.reshape(-1), rows=rows, with_operator=True)
    omega = omega_flat.reshape(n, 3)
    power = _power(prepared, terms, omega, forcing)
    # A half-unit trace-partition perturbation moves J_b/2 between the two plates; the response is exactly linear.
    motion = []
    for name, value in jumps:
        boundary = known[name]
        rhs = np.zeros((n, 3))
        rhs[order[boundary.left_plate_id]] += np.asarray(value)/2
        rhs[order[boundary.right_plate_id]] -= np.asarray(value)/2
        delta = np.empty(3*n)
        delta[rows] = np.linalg.solve(partition_operator, rhs.reshape(-1)[rows])
        delta = delta.reshape(n, 3)
        motion.append((name, frozen_contiguous(delta, float), float(np.max(np.linalg.norm(delta, axis=1)))*radius))
    geometry = _fsum0(prepared.geometry)
    net = np.linalg.solve(geometry, _fsum0(np.einsum('pij,pj->pi', prepared.geometry, omega)))
    record = cast(dict, dict(network_id=network.network_id, prepared_id=prepared.prepared_id, forcing_id=forcing.forcing_id,
                  columns_id=None if columns_port is None or forcing.gamma is None else columns_port.port_id,
                  datum=None if datum is None else datum.record(), omitted=sorted(forcing.omitted),
                  water_regime=water_regime, water_density_kg_m3=water_density_kg_m3,
                  parent_state_id=parent_state_id, interval=None if interval is None else list(interval),
                  frame_id=network.sphere.frame_id, omitted_slabs=list(omitted_slabs),
                  omitted_interfaces=list(omitted_interfaces), unauthored_plates=list(unauthored)))
    arrays = [('omega', frozen_contiguous(omega, float))]+[('term.'+k, frozen_contiguous(v, float)) for k, v in sorted(terms.items())]
    balance_id = named_array_record_id(_json(dict(record, schema=SCHEMA, method=METHOD, route=ROUTE)), arrays, _json)
    return _state._issue(Balance, network_id=network.network_id, network_time_s=float(network.time_s),
                         parent_state_id=parent_state_id, interval=interval,
                         prepared_id=prepared.prepared_id, forcing_id=forcing.forcing_id,
                         columns_id=record['columns_id'],
                         datum=None if record['datum'] is None else MappingProxyType(dict(record['datum'])),
                         water_regime=water_regime, water_density_kg_m3=water_density_kg_m3,
                         plate_ids=plates, frame_id=network.sphere.frame_id, mantle_label=forcing.mantle_label,
                         omitted_slabs=omitted_slabs, omitted_interfaces=omitted_interfaces,
                         unauthored_plates=unauthored, omega_rad_s=frozen_contiguous(omega, float),
                         terms=MappingProxyType({k: frozen_contiguous(v, float) for k, v in terms.items()}),
                         jump_sensitivity=tuple(jumps),
                         net_rotation_rad_s=frozen_contiguous(net, float), residual=residual, power=MappingProxyType(power),
                         partition_motion=tuple(motion), evaluation=EVALUATION,
                         omitted=tuple(sorted(forcing.omitted)), trace_partition=TRACE_PARTITION,
                         balance_id=balance_id)


def _power(prepared, terms, omega, forcing):
    """Power account (W), evaluated per face and per interface edge block, independent of the block matrix.

    The exact identity used (rulings A5.3, form ii): omega . tau_known = sum_f D_f int |v - v_m|^2 dA
    + sum_e k int |dv|^2 ds + sum_f D_f int (v - v_m) . v_m dA, the last term being the power delivered into the
    mantle. tau_known is every applied torque except the mantle traction M omega_m; velocities are in the sphere
    frame.
    """
    mantle = np.zeros(3) if forcing.mantle_omega_rad_s is None else np.asarray(forcing.mantle_omega_rad_s)
    driving = math.fsum(float(np.dot(omega[i], value[i])) for name, value in sorted(terms.items())
                        if name not in ('mantle_traction', 'regional_reaction') for i in range(len(omega)))
    regional = terms.get('regional_reaction')
    regional_w = None if regional is None else math.fsum(float(np.dot(omega[i], regional[i]))
                                                         for i in range(len(omega)))
    if regional_w is not None:            # booked on its own line (ruling P3), not inside driving_w
        driving_known = driving+regional_w
    else:
        driving_known = driving
    scale = prepared.basal_drag_radius_m**4
    relative = omega[prepared.face_plate]-mantle
    basal = scale*math.fsum(float(x) for x in prepared.face_drag*np.einsum(
        'fi,fij,fj->f', relative, prepared.face_tensor, relative))
    interface = math.fsum(float((omega[i]-omega[j]) @ block @ (omega[i]-omega[j]))
                          for _, i, j, block in prepared.interfaces)
    to_mantle = scale*math.fsum(float(x) for x in prepared.face_drag*np.einsum(
        'i,fij,fj->f', mantle, prepared.face_tensor, relative))
    supplied = basal+interface+to_mantle
    # Rounding is measured at the scale of every evaluated term's magnitude (rounds 1 and 2): the dissipation, the
    # power delivered to the mantle and the mantle-traction power |omega . M omega_m|, so that an exact balance whose
    # driving power is small next to them does not appear to fail.
    traction = terms.get('mantle_traction')
    mantle_power = 0. if traction is None else math.fsum(float(np.dot(omega[i], traction[i]))
                                                          for i in range(len(omega)))
    scale = max(abs(driving_known), basal+interface+abs(to_mantle)+abs(mantle_power))
    closure = abs(driving_known-supplied)/scale if scale else 0.
    out = dict(driving_w=driving, basal_dissipation_w=basal, interface_dissipation_w=interface,
               to_mantle_w=to_mantle, closure_relative=closure)
    if regional_w is not None:
        out['regional_reaction_w'] = regional_w
    return out


def _general_solve(matrix, rhs):
    """General solve with the retained conditioning gate."""
    step, largest, smallest = _solve_conditioned_block(matrix, rhs)
    return step, largest/smallest


def _check_condition(largest, smallest):
    if smallest <= 0 or largest/smallest > MAX_CONDITION:
        error = DrivingRefused('the matrix is singular or ill-conditioned', NULLSPACE)
        error.add_note('largest and smallest singular values: %r, %r' % (float(largest), float(smallest)))
        raise error


def _solve_conditioned_block(matrix, rhs):
    matrix, rhs = finite_array(np.asarray(matrix, dtype=float), 'tangent', _nonfinite_driving_input, ' must be finite'), finite_array(np.asarray(rhs, dtype=float), 'residual', _nonfinite_driving_input, ' must be finite')
    singular = np.linalg.svd(matrix, compute_uv=False)
    _check_condition(singular[0], singular[-1])
    return np.linalg.solve(matrix, rhs), float(singular[0]), float(singular[-1])


def stage_rotations(motion):
    """Finite stage rotations exp(omega dt) for I03 Motion.rotations from one P5 value, omega held constant over
    its own interval (declared, explicit), so the duration is the P5 interval's: dt = end_s - start_s.

    A zero angular velocity gives the exact identity. A turn of pi or more in one interval is refused: it must be
    divided into shorter intervals.
    """
    dt = _positive(motion.duration_s, 'interval duration')
    rotations = {}
    for plate, omega in zip(motion.plate_ids, motion.omega_rad_s):
        vector = omega*dt
        if not float(np.linalg.norm(vector)) < math.pi:
            raise DrivingRefused('a plate turns by pi or more in one interval: divide it', UNSUPPORTED)
        rotations[plate] = exponential(vector)
    return rotations


def motion_port(result, header):
    """P5, issued only here from a solved Balance.

    The header must name the balance's parent state, interval, network, per-plate support, frame, forcing and
    datum (None exactly when the balance used none), with the endpoint at the start of the interval at the network
    time (Part A explicit evaluation). The value carries the D-P3 evaluation label.
    """
    return P._plate_motion(header, result.plate_ids, result.omega_rad_s, frame_id=result.frame_id,
                           balance_id=result.balance_id, evaluation=result.evaluation)
