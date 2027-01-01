"""Owned plate traces projected onto the actual regional Q2 boundary space.

This is an explicitly nonconforming boundary discretisation.  It does not
change a native velocity after solving, treat its FE error as FV round-off,
or impose zero net flux on an open basal boundary.  Endpoint force geometry
and time-integrated prescribed-interval geometry are distinct issued inputs.
SPDX-License-Identifier: AGPL-3.0-only
"""
from fractions import Fraction as Q
from dataclasses import dataclass, field
import hashlib
import json
import math
import weakref
from contextlib import ExitStack
from typing import Any, cast

import numpy as np

from . import differential_geometry as G
from atlas_tectonics.integration.coupling import regional_driving as D
from . import volume as V
from . import wall_measures as W
from atlas_tectonics._validation import TectonicsError, frozen
from atlas_tectonics._validation import shaped_finite_array
from atlas_tectonics.regional.execution3d import SIDES, _digest_array
from atlas_tectonics.integration.resources import _retain_failure, canonical_json
from atlas_shared.exact.exact_arithmetic import CarrySum
from atlas_shared.execution.budgets import _workspace


# What every production trace passes: its error is recorded, never refused by size (#125).
REPORT_ONLY_TRACE_LIMITS = dict(max_l2_error_squared=None, max_work_error=None)


def _encoded_limit(value):
    return None if value is None else V._encoded(W._q(value))


def _add_pair(left, right):
    return left[0]+right[0], left[1]+right[1]


POWERS = tuple((i, j) for i in range(4) for j in range(4) if (i, j) != (3, 3))
SCHEMA = 'atlas.differential-q2-trace.v1'


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class IntervalTraceAudit:
    """Final-rate physical trace evidence, explicitly NOT a GCL certificate."""
    _json: bytes = field(repr=False)
    _resource: object = field(repr=False, compare=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('IntervalTraceAudit is issued by audit_interval_solution')

    @property
    def audit_id(self):
        return hashlib.sha256(self._json).hexdigest()

    def record(self):
        return json.loads(self._json)


def _add(a, b):
    result = dict(a)
    for key, value in b.items():
        result[key] = result.get(key, Q(0))+value
    return {k: v for k, v in result.items() if v}


def _scale(a, q):
    return {k: v*q for k, v in a.items() if v*q}


def _mul(a, b):
    result = {}
    for (i, j), p in a.items():
        for (k, l), q in b.items():
            key = i+k, j+l
            result[key] = result.get(key, Q(0))+p*q
    return {k: v for k, v in result.items() if v}


def _power(a, n):
    result = {(0, 0): Q(1)}
    for _ in range(n):
        result = _mul(result, a)
    return result


def _normalised_queries(bounds):
    u, v = ({(0, 0): -a/(b-a), (int(j == 0), int(j == 1)): 1/(b-a)}
            for j, (a, b) in enumerate(bounds))
    return _queries(u, v)


def _queries(u, v):
    powers = []
    for coordinate in (u, v):
        ladder = [{(0, 0): Q(1)}]
        for _ in range(3):
            ladder.append(_mul(ladder[-1], coordinate))
        powers.append(ladder)
    return tuple(tuple((i, j, q) for (i, j), q in sorted(_mul(powers[0][p], powers[1][r]).items()))
                 for p, r in POWERS)


def _contact_queries(native_face, exterior_face):
    """Native normalised monomials in an exactly coincident exterior chart.

    A neighbouring material voxel may have a different origin or tangent
    orientation. Comparing its raw u/v monomials would silently change the
    constraint. Only a coplanar, opposite-facing rectangle contained in the
    native face is admitted; no Cartesian AABB or coordinate snapping is used.
    """
    dot = lambda a, b: sum((x*y for x, y in zip(a, b)), Q(0))
    origin, eu, ev, normal, bounds = native_face
    other, tu, tv, outward, rectangle = exterior_face
    delta = tuple(a-b for a, b in zip(other, origin))
    coordinates = []
    for tangent, (low, high) in zip((eu, ev), bounds):
        constant = dot(tangent, delta)
        first, second = dot(tangent, tu), dot(tangent, tv)
        coordinates.append({power: value/(high-low) for power, value in
            (((0, 0), constant-low), ((1, 0), first), ((0, 1), second)) if value})
    return _queries(*coordinates)


def _shape():
    one = ({0: Q(1), 1: Q(-3), 2: Q(2)}, {1: Q(4), 2: Q(-4)}, {1: Q(-1), 2: Q(2)})
    return tuple({(i, j): a*b for i, a in u.items() for j, b in v.items()}
                 for u in one for v in one)


SHAPE = _shape()


def _integral(poly, area, duration):
    return area*duration*sum((v/Q((i+1)*(j+1)) for (i, j), v in poly.items()), Q(0))


_BOUNDARY_WIDTH_PROFILES = ('linear-ramp',)
_BOUNDARY_WIDTH_SIDES = ('both', 'left', 'right')


def _restrict_axis(poly, axis, r0, jac):
    """Reparameterise a unit-square polynomial onto [r0, r0 + jac] along one axis."""
    if r0 == 0 and jac == 1:
        return poly
    affine = {(0, 0): r0, (int(axis == 0), int(axis == 1)): jac}
    ladder = [{(0, 0): Q(1)}]
    for _ in range(max((key[axis] for key in poly), default=0)):
        ladder.append(_mul(ladder[-1], affine))
    out = {}
    for (i, j), coeff in poly.items():
        fixed = (0, j) if axis == 0 else (i, 0)
        for (di, dj), term in ladder[i if axis == 0 else j].items():
            key = fixed[0]+di, fixed[1]+dj
            out[key] = out.get(key, Q(0))+coeff*term
    return {k: v for k, v in out.items() if v}


def _finite_real(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float, Q)):
        raise TectonicsError(f'boundary_width_profile {label} must be a finite real number, got {value!r}')
    if isinstance(value, float) and not math.isfinite(value):
        raise TectonicsError(f'boundary_width_profile {label} must be finite, got {value!r}')
    return W._q(value)


def _parse_boundary_width_profile(spec, plate_ids, plan, *, static, endpoint,
                                  component_partition, endpoint_checkpoints):
    """Validate a declared Stage 1 boundary-width profile.

    The caller must supply seam axis/coordinate and plate order from the plate
    network; Stage 1 does not infer them or validate them against plate
    polygons. Network validation/derivation must be settled before connecting
    production callers.
    """
    if not isinstance(spec, dict):
        raise TectonicsError('boundary_width_profile must be a dict')
    profile = spec.get('profile')
    if profile not in _BOUNDARY_WIDTH_PROFILES:
        raise TectonicsError(f'unsupported boundary_width_profile profile: {profile!r}')
    width = _finite_real(spec.get('width_m'), 'width_m')
    if width <= 0:
        raise TectonicsError(f'boundary_width_profile width_m must be positive, got {spec.get("width_m")!r}')
    side = spec.get('side')
    if side not in _BOUNDARY_WIDTH_SIDES:
        raise TectonicsError(f'boundary_width_profile side must be one of {_BOUNDARY_WIDTH_SIDES}, got {side!r}')
    width_source = spec.get('width_source')
    if not isinstance(width_source, str) or not width_source.strip():
        raise TectonicsError('boundary_width_profile width_source must be a non-empty string')
    geom = spec.get('geometry')
    if not isinstance(geom, dict):
        raise TectonicsError('boundary_width_profile geometry must be a dict')
    seam_normal = geom.get('seam_normal')
    if seam_normal not in ('x', 'y', 'z'):
        raise TectonicsError(f'boundary_width_profile geometry seam_normal must be x, y, or z, got {seam_normal!r}')
    seam_axis = 'xyz'.index(seam_normal)
    seam_origin = _finite_real(geom.get('seam_origin_m'), 'geometry.seam_origin_m')
    plate_minus, plate_plus = geom.get('plate_minus'), geom.get('plate_plus')
    if len(plate_ids) != 2 or plate_minus == plate_plus or {plate_minus, plate_plus} != set(plate_ids):
        raise TectonicsError('boundary_width_profile geometry plates must match the two trace plate_ids')
    label = geom.get('label')
    if label is not None and (not isinstance(label, str) or not label.strip()):
        raise TectonicsError('boundary_width_profile geometry label must be a non-empty string when given')
    if side == 'both':
        xi_0, xi_1 = seam_origin-width/2, seam_origin+width/2
    elif side == 'right':
        xi_0, xi_1 = seam_origin, seam_origin+width
    else:
        xi_0, xi_1 = seam_origin-width, seam_origin
    box_length = W._q(plan['lengths_m'][seam_axis])
    if xi_0 < 0 or xi_1 > box_length:
        raise TectonicsError(
            f'boundary_width_profile strip [{float(xi_0)}, {float(xi_1)}] exceeds box extent '
            f'[0, {float(box_length)}] along {seam_normal}')
    if not static or endpoint is None:
        raise TectonicsError('boundary_width_profile supports stationary CurrentGeometry endpoint traces only in Stage 1')
    if component_partition is not None:
        raise TectonicsError('boundary_width_profile does not support component_partition in Stage 1')
    if endpoint_checkpoints is not None:
        raise TectonicsError('boundary_width_profile does not support endpoint_checkpoints in Stage 1')
    geom_record = dict(seam_origin_m=V._encoded(seam_origin), seam_normal=seam_normal,
                       plate_minus=plate_minus, plate_plus=plate_plus)
    if side != 'both':
        geom_record['placement'] = 'ONE_SIDED'
    if label is not None:
        geom_record['label'] = label
    record = dict(profile=profile, width_m=V._encoded(width), side=side,
                  width_source=width_source, geometry=geom_record)
    return dict(seam_axis=seam_axis, xi_0=xi_0, xi_1=xi_1, width=width,
                owner_minus=plate_ids.index(plate_minus), owner_plus=plate_ids.index(plate_plus),
                record=record)


def _accumulate_linear_strip(strip, axis, end, other, bounds, fixed_coord, area, duration, modes, nodes, index,
                             exact_target, exact_load, exact_energy):
    """Exact split-rectangle moments for linear s(t) = t on an aligned stationary strip."""
    seam_axis, xi_0, xi_1, width = strip['seam_axis'], strip['xi_0'], strip['xi_1'], strip['width']
    owner_minus, owner_plus = strip['owner_minus'], strip['owner_plus']
    one = {(0, 0): Q(1)}
    if axis == seam_axis:
        if fixed_coord <= xi_0:
            s_poly = {}
        elif fixed_coord >= xi_1:
            s_poly = one
        else:
            s_poly = {(0, 0): (fixed_coord-xi_0)/width}
        pieces = ((None, Q(0), Q(1), s_poly),)
    else:
        pos = other.index(seam_axis)
        a, b = bounds[pos]
        span = b-a
        cuts = [c for c in (xi_0, xi_1) if a < c < b]
        edges = [a, *cuts, b]
        key = int(pos == 0), int(pos == 1)
        pieces = []
        for lo, hi in zip(edges[:-1], edges[1:], strict=True):
            r0, jac = (lo-a)/span, (hi-lo)/span
            if hi <= xi_0:
                s_poly = {}
            elif lo >= xi_1:
                s_poly = one
            else:
                s_poly = {k: v for k, v in (((0, 0), (lo-xi_0)/width), (key, (hi-lo)/width)) if v}
            pieces.append((pos, r0, jac, s_poly))
    for pos, r0, jac, s_poly in pieces:
        piece_area = area*jac
        if pos is None or (r0 == 0 and jac == 1):
            local_shape, local_modes = SHAPE, modes
        else:
            local_shape = tuple(_restrict_axis(poly, pos, r0, jac) for poly in SHAPE)
            local_modes = tuple(tuple(_restrict_axis(poly, pos, r0, jac) for poly in mode) for mode in modes)
        w_minus = _add(one, _scale(s_poly, Q(-1)))
        owner_weights = tuple((owner, w) for owner, w in ((owner_minus, w_minus), (owner_plus, s_poly)) if w)
        mode_dots = {}
        for k in range(3):
            for l in range(k, 3):
                poly = {}
                for component in range(3):
                    poly = _add(poly, _mul(local_modes[k][component], local_modes[l][component]))
                if poly:
                    mode_dots[k, l] = poly
                    if k != l:
                        mode_dots[l, k] = poly
        for owner, w_poly in owner_weights:
            for k in range(3):
                mode = 3*owner+k
                for component in range(3):
                    wm = _mul(w_poly, local_modes[k][component])
                    if not wm:
                        continue
                    if component == axis:
                        val = (2*end-1)*_integral(wm, piece_area, duration)
                        if val:
                            exact_target[mode] = exact_target[mode][0]+val, exact_target[mode][1]+val
                    for a_idx, node in enumerate(nodes):
                        val = _integral(_mul(local_shape[a_idx], wm), piece_area, duration)
                        if not val:
                            continue
                        load_key = index[3*node+component], mode
                        previous = exact_load.get(load_key, (Q(0), Q(0)))
                        exact_load[load_key] = previous[0]+val, previous[1]+val
        for owner_p, wp in owner_weights:
            for owner_q, wq in owner_weights:
                wpq = _mul(wp, wq)
                for (k, l), poly in mode_dots.items():
                    val = _integral(_mul(wpq, poly), piece_area, duration)
                    if not val:
                        continue
                    energy_key = 3*owner_p+k, 3*owner_q+l
                    carry = exact_energy.get(energy_key)
                    if carry is None:
                        carry = exact_energy[energy_key] = CarrySum((Q(0), Q(0)), combine=_add_pair)
                    carry.add((val, val))


def _enclosed(poly, moments):
    lower = upper = Q(0)
    for key, coefficient in poly.items():
        lo, hi = moments[key]
        lower += coefficient*(lo if coefficient >= 0 else hi)
        upper += coefficient*(hi if coefficient >= 0 else lo)
    return lower, upper


def _point_modes(cell, axis, end):
    """Six? No: three physical global angular modes, in native components."""
    origin, eu, ev, _, bounds = W._face(cell, axis, end)
    x0 = W._point((origin, eu, ev), (bounds[0][0], bounds[1][0]))
    du = tuple(q*(bounds[0][1]-bounds[0][0]) for q in eu)
    dv = tuple(q*(bounds[1][1]-bounds[1][0]) for q in ev)
    vectors = []
    for k in range(3):
        unit = tuple(Q(int(i == k)) for i in range(3))
        cross = lambda x, unit=unit: tuple(unit[(i+1) % 3]*x[(i+2) % 3]-unit[(i+2) % 3]*x[(i+1) % 3] for i in range(3))
        coefficients = [cross(x) for x in (x0, du, dv)]
        vectors.append(tuple({power: sum(cell.basis[i][j]*c[i] for i in range(3))
                              for power, c in zip(((0, 0), (1, 0), (0, 1)), coefficients)
                              if sum(cell.basis[i][j]*c[i] for i in range(3))}
                             for j in range(3)))
    return tuple(vectors)


def _mass_blocks(nodes, exact_scalar_mass, symmetric):
    blocks = []
    for active in nodes[:1] if symmetric else nodes:
        pos = {int(node): i for i, node in enumerate(active)}
        mass = np.zeros((len(pos), len(pos)))
        for (a, b), value in exact_scalar_mass.items():
            if a in pos and b in pos:
                mass[pos[a], pos[b]] = float(value)
        mass.flags.writeable = False
        blocks.append(mass)
    return tuple(blocks)*3 if symmetric else tuple(blocks)


def _project_blocks(indices, masses, rows, load_lo, load_hi, physical_rows, partitioned, budget):
    projected = np.empty_like(load_lo)
    largest, smallest = 0., math.inf
    # Mass entries grow with face area and duration while normalised constraint rows stay near one. One power of two
    # for all axes restates the mass equations, and so their multipliers, in units near one. The velocities keep theirs.
    scale = 1.
    if partitioned:
        scale = math.ldexp(1., -math.frexp(max((float(mass.max()) for mass in masses if mass.size), default=0.))[1])
    for axis, (idx, mass, equations) in enumerate(zip(indices, masses, rows, strict=True)):
        n = len(idx)
        if not n:
            continue
        size = n+len(equations)
        with _workspace(budget, 65536+64*size**2, 'differential-q2-trace-dense-kkt'):
            block = np.zeros((size, size))
            np.multiply(mass, scale, out=block[:n, :n])
            rhs = np.empty((size, 6))
            rhs[:n] = (load_lo[idx]+load_hi[idx])/2*scale
            pos = {int(col): j for j, col in enumerate(idx)}
            for k, (row, targets) in enumerate(equations, n):
                for col, value in row.items():
                    block[k, pos[col]] = float(value)
                # Raw face targets round each endpoint before averaging.
                rhs[k] = ([float((a+b)/2) for a, b in targets] if partitioned else
                          [(float(a)+float(b))/2 for a, b in targets])
            block[:n, n:] = block[n:, :n].T
            try:
                solution, high, low = D.D._solve_conditioned_block(block, rhs)
            except TectonicsError as exc:
                info = dict(axis=axis, boundary_dofs=n, physical_rows=physical_rows,
                            exact_independent_rows=len(equations))
                if equations:
                    reduced = block[n:, :n]
                    magnitudes = np.max(np.abs(reduced), axis=1)
                    info.update(constraint_max_abs_range=(float(min(magnitudes)), float(max(magnitudes))),
                                constraint_condition=float(np.linalg.cond(reduced)))
                exc.add_note('physical trace KKT: '+repr(info))
                raise
            projected[idx] = solution[:n]
            largest, smallest = max(largest, high), min(smallest, low)
            del block, rhs, solution
    # Independent well-conditioned directions can still disagree in scale.
    try:
        D.D._check_condition(largest, smallest)
    except TectonicsError as exc:
        exc.add_note('physical trace KKT: all components together')
        raise
    return projected


def _dual_solve(indices, mass_s, masses, reaction):
    dual = np.empty_like(reaction)
    if mass_s is not None:
        values = _linear_solve(mass_s, np.column_stack([reaction[idx] for idx in indices]))
        for axis, idx in enumerate(indices):
            dual[idx] = values[:, axis]
    else:
        largest, smallest = 0., math.inf
        for idx, mass in zip(indices, masses, strict=True):
            if len(idx):
                dual[idx], high, low = D.D._solve_conditioned_block(mass, reaction[idx])
                largest, smallest = max(largest, high), min(smallest, low)
        D.D._check_condition(largest, smallest)
    return dual


def _mass_entries(exact_scalar_mass, index):
    for (a, b), value in exact_scalar_mass.items():
        for axis in range(3):
            i, j = index.get(3*a+axis), index.get(3*b+axis)
            if i is not None and j is not None:
                yield i, j, value


def _linear_solve(matrix, rhs):
    # Exact physical trace/flux and dual-norm enclosures are checked separately.
    result, _ = D.D._general_solve(matrix, rhs)
    return result


def _dual_bound(exact_scalar_mass, index, reaction, dual, lower_eigenvalue):
    """Certify r'M^-1r using exact residuals, not a fitted solver allowance.

    For any computed t, r'M^-1r = 2r't-t'Mt + e'M^-1e, e=r-Mt.
    Q2's one-dimensional reference mass has Gershgorin lower bound 1/30;
    its tensor product has lower bound 1/900. Assembly adds the incident
    face area*time weights, giving the supplied strictly positive bound.
    """
    r, t = tuple(Q(float(v)) for v in reaction), tuple(Q(float(v)) for v in dual)
    residual = list(r)
    energy = Q(0)
    for i, j, value in _mass_entries(exact_scalar_mass, index):
        residual[i] -= value*t[j]
        energy += value*t[i]*t[j]
    upper = 2*sum((a*b for a, b in zip(r, t)), Q(0))-energy
    upper += sum((v*v for v in residual), Q(0))/lower_eigenvalue
    return upper


def _rational_reservation(values, objects=0):
    """Integer-width storage plus rational/object bookkeeping, not a bit cap."""
    return 4096+256*objects+128*len(values)+8*sum((V._bits(v)+7)//8 for v in values)


def _radius_up(value):
    """A 24-bit dyadic upper bound of one nonnegative rational radius."""
    if value <= 0:
        return Q(0)
    n, d = value.numerator, value.denominator
    shift = 24-(n.bit_length()-d.bit_length())
    if shift >= 0:
        return Q(-((-n << shift)//d), 1 << shift)
    return Q(-((-n)//(d << -shift)) << -shift)


def _independent_constraints(rows, targets, budget, *, retained_basis=None, radii=None, resolution=Q(0),
                            enclosed=None):
    """Exact dependence or an unresolved enclosure only; all rows stay audited.

    Midpoints define the numerical KKT matrix, not a new physical support.
    Dependent target intervals must contain the exact zero equation. The
    final represented flux is still tested on ALL original physical rows.
    No SVD threshold, normal-velocity tolerance or area pruning is applied
    to an exact row.

    ``radii`` are the certified half-widths of ENCLOSED row coefficients (a
    time-integrated moving mask is known only as an interval about its
    midpoint). They are carried through the elimination as in interval
    Gaussian elimination: subtracting ``a_p b`` from a row adds
    ``(|a_p|+r_p) e_j + r_p |b_j|`` to its radius at j, where ``r_p`` is the
    row's own radius at the pivot and ``e`` the pivot row's; dividing a new
    pivot row by its pivot ``a_p`` gives ``(r_j+|b_j| r_p)/(|a_p|-r_p)``.
    A basis pivot is passed over only where the row has neither a midpoint
    nor a radius. With ``a_p = 0`` and ``r_p > 0`` the true multiplier is
    anywhere within ``r_p``: midpoints and target stay as they are and the
    radius takes ``r_p (e_j+|b_j|)``. The true row, eliminated at every
    earlier pivot, then lies within that radius of the midpoint remainder.

    When no remaining coefficient exceeds the radius in max norm, an empty
    remainder included, the true rows may be exactly dependent (a face's
    component masks sum to its plate mask) and the remainder is enclosure
    arithmetic, not a physical equation. Scaling it to unit size would put a
    noise row with a noise target in the KKT system, so it is left out of the
    numerical equations. It is NOT called dependent, its target is not tested
    against zero, and it stays in the final audit. Only a row left with no
    remainder and no radius is exactly dependent.

    ``resolution`` is the caller's declared resolution of an enclosed
    remainder ``rho`` in 1-norm. ``|rho . v| <= |rho|_1 max|v_i|`` whatever
    the support, so when it is a declared stream width over a bound of the
    nodal normal speeds, a remainder not above it cannot change a represented
    stream by that width at speeds within the bound. Without it a row far
    below every declared width enters at unit weight whenever its enclosure
    happens to be narrow and is left out whenever it is not, so the
    constraint set would follow the integrator's accuracy and not the
    geometry. It is a declared selection threshold of the numerical equations
    and certifies no stream; the final audit of every row does.

    ``enclosed`` receives (row number, remaining max norm, radius max norm,
    remaining 1-norm) for every enclosed row that reaches this decision. The
    row is kept only if its max norm exceeds the radius and its 1-norm
    exceeds ``resolution``; it is unresolved when either does not.
    With exact rows (no radii) every decision and reservation is the exact
    rule, and ``resolution`` is not consulted.
    """
    selected, basis = [], []
    with ExitStack() as temporary:
        retained = temporary if retained_basis is None else retained_basis
        for number, (original, bounds) in enumerate(zip(rows, targets)):
            row, rhs = dict(original), list(bounds)
            radius = {} if radii is None else {i: _radius_up(q) for i, q in radii[number].items() if q}
            for pivot, known, right, known_radius in basis:
                factor = row.get(pivot, Q(0))
                if not factor and pivot not in radius:
                    continue
                # A zero midpoint multiplier with a radius changes no midpoint
                # or target: only the radii below are computed and reserved.
                operands = tuple(known.values())
                if factor:
                    operands += (*row.values(), factor, *(q for pair in (*rhs, *right) for q in pair))
                with budget.reserve(32768+64*sum((V._bits(q)+7)//8 for q in operands)+
                                    1024*(len(known)+(len(row)+len(rhs) if factor else 0))+
                                    256*(len(radius)+len(known_radius)),
                                    category='differential-trace-exact-rank-work'):
                    if factor:
                        row = _add(row, _scale(known, -factor))
                        rhs = [(a-factor*(d if factor >= 0 else c),
                                b-factor*(c if factor >= 0 else d))
                               for (a, b), (c, d) in zip(rhs, right)]
                    own = radius.pop(pivot, Q(0))
                    if known_radius or own:
                        size = _radius_up(abs(factor)+own)
                        for i, q in known_radius.items():
                            radius[i] = _radius_up(radius.get(i, Q(0))+size*q)
                        if own:
                            for i, q in known.items():
                                if i != pivot:
                                    radius[i] = _radius_up(radius.get(i, Q(0))+own*abs(q))
            if not row and not radius:
                if any(not a <= 0 <= b for a, b in rhs):
                    raise TectonicsError('dependent physical component constraints have incompatible normal targets')
                continue
            if radius:
                uncertain = max(radius.values())
                operands = (*row.values(), uncertain, resolution)
                with budget.reserve(32768+64*sum((V._bits(q)+7)//8 for q in operands)+1024*len(row),
                                    category='differential-trace-exact-rank-work'):
                    remaining = max(map(abs, row.values()), default=Q(0))
                    total = sum(map(abs, row.values()), Q(0))
                    unresolved = remaining <= uncertain or total <= resolution
                if enclosed is not None:
                    values = remaining, uncertain, total
                    retained.enter_context(budget.reserve(_rational_reservation(values, len(values)),
                        category='differential-trace-exact-rank-retained'))
                    enclosed.append((number, *values))
                if unresolved:
                    continue
            # Choose equation coordinates before binary64 conversion. A tiny
            # first column can make exact RREF rows almost parallel after
            # scaling, although a different pivot gives the same well-scaled
            # constraints. No nonzero entry or independent row is discarded.
            pivot = max(row, key=lambda i: (abs(row[i]), -i)); factor = row[pivot]
            row = {j: q/factor for j, q in row.items()}
            rhs = [(a/factor, b/factor) if factor > 0 else (b/factor, a/factor) for a, b in rhs]
            # The kept pivot exceeds every radius, so the divisor is positive.
            own = radius.pop(pivot, Q(0))
            if radius or own:
                radius = {i: _radius_up((radius.get(i, Q(0))+abs(row.get(i, Q(0)))*own)/(abs(factor)-own))
                          for i in sorted(set(radius) | (set(row) if own else set())) if i != pivot}
            values = (*row.values(), *(q for pair in rhs for q in pair), *radius.values())
            retained.enter_context(budget.reserve(_rational_reservation(values, len(values)),
                category='differential-trace-exact-rank-retained'))
            selected.append(number); basis.append((pivot, row, rhs, radius))
        if retained_basis is not None:
            # Exact backwards elimination is a change of equation coordinates,
            # not removal of nearly dependent physical rows. Their tiny exact
            # differences must not be rounded away before numerical solving.
            basis = [entry[:3] for entry in basis]
            for at in range(len(basis)-1, -1, -1):
                pivot, known, right = basis[at]
                for j in range(at):
                    old_pivot, row, rhs = basis[j]
                    factor = row.get(pivot, Q(0))
                    if not factor:
                        continue
                    operands = (*row.values(), *known.values(), factor,
                                *(q for pair in (*rhs, *right) for q in pair))
                    with budget.reserve(32768+64*sum((V._bits(q)+7)//8 for q in operands)+
                                        1024*(len(row)+len(known)+len(rhs)),
                                        category='differential-trace-exact-rank-work'):
                        row = _add(row, _scale(known, -factor))
                        rhs = [(a-factor*(d if factor >= 0 else c),
                                b-factor*(c if factor >= 0 else d))
                               for (a, b), (c, d) in zip(rhs, right)]
                    values = (*row.values(), *(q for pair in rhs for q in pair))
                    retained.enter_context(budget.reserve(_rational_reservation(values, len(values)),
                        category='differential-trace-exact-rank-retained'))
                    basis[j] = old_pivot, row, rhs
            normalised = []
            for _, row, rhs in basis:
                scale = max(map(abs, row.values()))
                normalised.append(({i: q/scale for i, q in row.items()},
                                   tuple((a/scale, b/scale) for a, b in rhs)))
            values = tuple(q for row, rhs in normalised for q in
                           (*row.values(), *(q for pair in rhs for q in pair)))
            retained.enter_context(budget.reserve(_rational_reservation(values, len(values)),
                category='differential-trace-exact-rank-retained'))
            return selected, normalised
    return selected


def _coefficient_resolution(width, sphere_radius, rates):
    """Declared 1-norm resolution of an interval trace's enclosed remainders.

    ``|rho . v| <= |rho|_1 max|v_i|`` for a remainder rho of any support. No
    rigid speed of the candidate plate ``rates`` exceeds ``R |omega|_1``
    within the sphere radius R, so a remainder whose 1-norm is not above
    ``width/(R |omega|_1)`` moves no stream by the declared stream ``width``
    at nodal normal speeds within that bound. A predictor trace is solved
    with rates that may differ from the candidate rates, so this is a
    declared selection threshold: the final actual-rate audit of every row is
    what certifies the streams. Plates at rest declare no resolution.
    """
    speed = sphere_radius*max(sum(map(abs, rate)) for rate in rates)
    return width/speed if speed else Q(0)


def _unresolved_record(enclosed, resolution, budget):
    """What the enclosure rule adds to a component-partition record.

    ``enclosed`` and ``resolution`` are those of ``_independent_constraints``.
    Nothing is added when every enclosed row was kept, so such a trace keeps
    its identity. Otherwise the partition rule names the unresolved rows as
    left out beside the exact dependent ones, and they are listed with the
    two margins that condition the decision. A row's margin is the smaller of
    its remaining max norm over the radius and, with a positive resolution,
    its remaining 1-norm over that: above one for a kept row, at most one for
    an unresolved row.
    """
    if not enclosed:
        return {}
    values = tuple(q for _, *entry in enclosed for q in entry)
    with budget.reserve(32768+64*sum((V._bits(q)+7)//8 for q in (*values, resolution))+1024*len(values),
                        category='differential-trace-exact-rank-work'):
        margins = [(number, a > b and one > resolution, min(a/b, one/resolution) if resolution else a/b)
                   for number, a, b, one in enclosed]
        unresolved = [(number, margin) for number, kept, margin in margins if not kept]
        if not unresolved:
            return {}
        resolved = [margin for _, kept, margin in margins if kept]
        return dict(
            rule='all actual component-mask rows retained; exact dependent equations and the listed '
                 'enclosure-unresolved rows only removed from numerical KKT; unresolved rows still audited',
            enclosure_unresolved_rows=dict(rows=[number for number, _ in unresolved],
                declared_coefficient_resolution=V._encoded(resolution),
                largest_unresolved_remaining_over_limit=float(max(margin for _, margin in unresolved)),
                smallest_resolved_remaining_over_limit=float(min(resolved)) if resolved else None,
                rule='remaining max-norm coefficient not above the propagated certified enclosure radius, or '
                     'remaining 1-norm not above the declared coefficient resolution; margins are the smaller '
                     'of max norm over radius and 1-norm over a positive resolution; the resolution of an '
                     'interval trace is the declared stream width over the rigid plate speed bound R*|omega|_1 '
                     'of its candidate rates, zero otherwise; it is a declared selection threshold, since a '
                     'predictor trace may be solved at other rates, and the final actual-rate audit of every '
                     'row certifies the streams; left out of the numerical KKT only, never called dependent '
                     'and still audited'))


def _partition_endpoint(partition, geometry, *, static, endpoint, network_id):
    """Which endpoint of an already typed partition is the physical pose?

    A current pose after an accepted interval is its retained END, not a new
    initial partition and never the original start. The caller performs the
    source/native-cell/resource checks before consuming any returned endpoint.
    """
    continued = static and partition['scope'] == 'physical-interval'
    if continued:
        matches = (geometry.get('accepted_interval_id') == partition.get('interval_id') and
            geometry.get('accepted_support_id') == partition.get('end_support_id') and
            geometry.get('accepted_trajectory_id') == partition.get('trajectory_id') and
            geometry.get('trajectory') == partition.get('trajectory') and
            partition.get('endpoint_network_id') == network_id and
            partition['end_time_s'] == geometry['time_s'])
        evaluation = 'end'
    else:
        matches = (partition['scope'] == 'initial-current' and
            partition.get('current_geometry_id') == geometry.get('geometry_id') if static else
            partition['scope'] == 'physical-interval' and partition.get('interval_id') == geometry.get('interval_id'))
        matches = (matches and partition['network_id'] == (network_id if endpoint != 'end' else geometry['parent_network_id']) and
            partition['start_time_s'] == geometry['start_time_s'] and partition['end_time_s'] == geometry['end_time_s'])
        evaluation = 'start' if static else endpoint
    return evaluation


class _TraceConstructionScratchOwner:
    """Keep only release callbacks alive with an escaping construction error."""
    __init__ = _retain_failure


class PreparedDifferentialTrace:
    """Finite, source-bound Q2 L2 projection with physical face-flux moments.

    The current implementation uses a declared dense boundary KKT solve, not
    an unbounded factor cache. Its full storage/factor scratch is admitted
    before allocation. Basal ``open_side`` is natural in all three components;
    all other faces are prescribed. The pressure/reservoir law is supplied to
    the actual mechanics independently, never invented by this projector.
    When ``boundary_width_profile`` is supplied, the caller must take the seam
    axis/coordinate and plate order from the plate network; Stage 1 does not
    validate them against plate polygons.
    """
    def __init__(self, native, volume_map, interval, layer, *, network, plate_ids, endpoint,
                 open_side, max_moment_width, max_volume_width, max_leaves, budget,
                 component_partition=None, interval_predictor=False, force_geometry=None,
                 endpoint_checkpoints=None, boundary_width_profile=None):
        scratch = ExitStack()
        owner = _TraceConstructionScratchOwner(scratch)
        try:
            self._construct(native, volume_map, interval, layer, network=network,
                plate_ids=plate_ids, endpoint=endpoint, open_side=open_side,
                max_moment_width=max_moment_width, max_volume_width=max_volume_width,
                max_leaves=max_leaves, budget=budget, component_partition=component_partition,
                interval_predictor=interval_predictor, force_geometry=force_geometry,
                endpoint_checkpoints=endpoint_checkpoints, boundary_width_profile=boundary_width_profile,
                _construction_scratch=scratch)
        except BaseException as error:
            # The traceback still owns construction locals. Keep their scratch
            # charged until that escaping error and traceback become unreachable.
            owners = getattr(error, '_trace_construction_scratch_owners', ())
            error._trace_construction_scratch_owners = (*owners, owner)
            raise
        else:
            # The helper's transient locals die before this release. Dense KKT
            # capacity, retained fields/receipts and predictor owners stay live.
            owner.release()

    def _construct(self, native, volume_map, interval, layer, *, network, plate_ids, endpoint,
                   open_side, max_moment_width, max_volume_width, max_leaves, budget,
                   component_partition=None, interval_predictor=False, force_geometry=None,
                   endpoint_checkpoints=None, boundary_width_profile=None, _construction_scratch):
        self._guard = None
        self._retained = ExitStack()
        data, plan, mapped = interval.record(), native.descriptor(), volume_map.record()
        volume_map.native_binding(native)
        static = type(interval) is G.CurrentGeometry
        current_force = None
        if interval_predictor:
            current_force = cast(G.CurrentGeometry, force_geometry).record()
        elif force_geometry is not None:
            raise TectonicsError('separate force geometry belongs only to an explicit interval predictor')
        owners = data['plate_ids'] if static else tuple(data['plate_angular_velocity_rad_s'])
        if layer.radius_m != W._decode(data['radius_m']):
            raise TectonicsError('radial trace support differs from the actual sphere')
        strip = (None if boundary_width_profile is None else
                 _parse_boundary_width_profile(boundary_width_profile, plate_ids, plan,
                                               static=static, endpoint=endpoint,
                                               component_partition=component_partition,
                                               endpoint_checkpoints=endpoint_checkpoints))
        width, volume_width = W._q(max_moment_width), W._q(max_volume_width)
        counts = tuple(plan['cells']); shape = tuple(2*n+1 for n in counts)
        nv = math.prod(shape)
        mask = native.velocity_mask().ravel()
        fixed = np.flatnonzero(mask)
        # Five boundary surfaces, one normal constraint per physical cell face.
        nc = sum(math.prod(counts[j] for j in range(3) if j != 'xyz'.index(s[0])) for s in SIDES if s != open_side)
        partition = None
        component_endpoint = 'start' if static else endpoint
        contact_groups, supports = {}, {}
        if component_partition is not None:
            if getattr(component_partition, '_compact', None) is None:
                partition = component_partition.record()
            else:
                # Only the fields this trace reads, owned while borrowed.
                from atlas_tectonics._private.integration.geometry.partition_native_patch import partition_fields as _partition_fields
                partition_owner = _partition_fields(component_partition, ('scope', 'interval_id', 'end_support_id', 'trajectory_id', 'trajectory', 'endpoint_network_id', 'end_time_s', 'current_geometry_id', 'network_id', 'start_time_s', 'source', 'volume_map_id', 'native_cells', 'support_ids', 'native_contacts', 'funding_id', 'grid_id'))
                partition = partition_owner.value
            identified = dict(data, **({'geometry_id': interval.geometry_id} if static else {'interval_id': interval.interval_id}))
            component_endpoint = _partition_endpoint(partition, identified, static=static, endpoint=endpoint,
                                                     network_id=network.network_id)
            contact_counts = {}
            for group in partition['native_contacts']:
                key = group['native_index'], group['axis'], group['end']
                contact_groups[key] = group
                if group['side'] != open_side:
                    contacts = group['contacts']
                    nc += len(contacts)
                    for contact in contacts:
                        sid = contact['support_id']
                        contact_counts[sid] = contact_counts.get(sid, 0) + 1
            compact_view = component_partition.compact_view() if hasattr(component_partition, 'compact_view') else None
            if compact_view is not None:
                from atlas_tectonics._private.integration.geometry.partition_routing_patch import retain_compact_by_id as _retain_compact_by_id
                supports = {}
                for sid in contact_counts:
                    try:
                        supports[sid] = _retain_compact_by_id(compact_view, sid)
                    except KeyError:
                        pass
            else:
                supports = {support.support_id: _retain_support(support)
                            for support in component_partition.supports if support.support_id in contact_counts}
        components = fixed % 3
        indices = tuple(np.flatnonzero(components == axis) for axis in range(3))
        active = tuple(fixed[idx]//3 for idx in indices)
        symmetric = all(np.array_equal(active[0], nodes) for nodes in active[1:])
        entries = len(active[0])**2 if symmetric else sum(len(nodes)**2 for nodes in active)
        size = 65536+8*entries+4096*(nv+nc)+16*len(volume_map._record)
        self._guard = budget.reserve(size, category='differential-q2-trace')
        self._guard.__enter__()
        try:
            self._budget, self._native, self._interval = budget, native, interval
            self._endpoint, self._plate_ids, self._fixed = endpoint, plate_ids, fixed
            self._interval_predictor = interval_predictor
            duration = Q(1) if endpoint is not None else W._decode(data['duration_s'])
            nd = len(fixed); index = {int(d): i for i, d in enumerate(fixed)}
            load_lo = np.zeros((nd, 6)); load_hi = np.zeros_like(load_lo)
            axes, receipts = [], []
            exact_scalar_mass, exact_load, exact_energy = {}, {}, {}
            # Exact outputs live beside the binary64 KKT system. Charge
            # retained rational fields by their actual integer widths; the
            # following lifetime stack also bounds cumulative assembly work.
            def retain(values, objects=0):
                self._retained.enter_context(budget.reserve(_rational_reservation(values, objects),
                    category='differential-trace-exact-assembly'))
            incident = [Q(0)]*nd
            exact_constraints, exact_flux, constraint_bounds = [], [], []
            face_records = []
            cells = [V.CartesianCell.from_record(r['cell'], budget=budget) for r in mapped['cell_sources']]
            reference_single = reference_mass = None
            materialised = {}
            trace_inputs = None if endpoint_checkpoints is None else (
                dict(geometry_id=interval.geometry_id) if static else dict(interval_id=interval.interval_id))
            layer_rec = None if endpoint_checkpoints is None else layer.record()
            width_text = None if endpoint_checkpoints is None else G._qtext(width)
            vol_width_text = None if endpoint_checkpoints is None else G._qtext(volume_width)
            strides = (counts[1]*counts[2], counts[2], 1)
            for side in SIDES:
                if side == open_side:
                    continue
                axis, end = 'xyz'.index(side[0]), int(side[1]); other = [j for j in range(3) if j != axis]
                a0, a1 = other; fixed_index = counts[axis]-1 if end else 0
                base = fixed_index*strides[axis]
                for i0 in range(counts[a0]):
                    for i1 in range(counts[a1]):
                        ijk = [0, 0, 0]; ijk[axis], ijk[a0], ijk[a1] = fixed_index, i0, i1
                        flat = base + i0*strides[a0] + i1*strides[a1]
                        cell = cells[flat]
                        cell_rec = None if endpoint_checkpoints is None else cell.record()
                        low_r2, high_r2 = cell.radial_bounds_squared_m2
                        face = W._face(cell, axis, end); bounds = face[4]
                        area = math.prod(b-a for a, b in bounds)
                        if reference_mass is None:
                            reference_single = tuple(_integral(shape, Q(1), Q(1)) for shape in SHAPE)
                            reference_mass = {(a, b): _integral(_mul(SHAPE[a], SHAPE[b]), Q(1), Q(1))
                                              for a in range(9) for b in range(a, 9)}
                        face_measure = area*duration
                        modes = _point_modes(cell, axis, end)
                        nodes = []
                        for i in range(3):
                            for j in range(3):
                                at = [2*v for v in ijk]; at[axis] += 2*end; at[other[0]] += i; at[other[1]] += j
                                nodes.append(int(np.ravel_multi_index(tuple(at), shape)))
                        exact_normal = {}
                        for a, node in enumerate(nodes):
                            entry = (2*end-1)*face_measure*cast(tuple, reference_single)[a]
                            exact_normal[index[3*node+axis]] = entry
                            for component in range(3):
                                incident[index[3*node+component]] += face_measure
                            for b, second in enumerate(nodes):
                                m = face_measure*reference_mass[min(a, b), max(a, b)]
                                key = node, second
                                exact_scalar_mass[key] = exact_scalar_mass.get(key, Q(0))+m
                        exact_target = [(Q(0), Q(0))]*6
                        if strip is not None:
                            arithmetic = (*cell._geometry(), strip['xi_0'], strip['xi_1'], strip['width'])
                            _construction_scratch.enter_context(budget.reserve(
                                32768+32*sum(V._bits(q) for q in arithmetic),
                                category='differential-trace-rational-work'))
                            fixed_coord = cell.lower_m[axis] if end == 0 else cell.upper_m[axis]
                            _accumulate_linear_strip(strip, axis, end, other, bounds, fixed_coord, area, duration,
                                                     modes, nodes, index, exact_target, exact_load, exact_energy)
                        else:
                            queries = _normalised_queries(bounds)
                            coverage = [Q(0), Q(0)]
                            selected_polys_key = G._canonical_polys(queries) if endpoint_checkpoints is not None else None
                            unselected_polys_key = G._canonical_polys((queries[0],)) if endpoint_checkpoints is not None else None
                        for plate in owners if strip is None else ():
                            selected = plate in plate_ids
                            polynomials = queries if selected else (queries[0],)
                            arguments = dict(moment_polynomials=polynomials,
                                max_moment_widths=(width,)*len(polynomials) if selected else (Q(0),),
                                max_leaves=max_leaves, budget=budget)
                            if endpoint_checkpoints is None:
                                if static:
                                    measure = G.enclose_current_face(interval, plate, layer, cell, axis, end, **arguments)
                                elif endpoint is None:
                                    measure = G.enclose_differential_wall(interval, plate, layer, cell, axis, end,
                                        max_width_m3=volume_width, **arguments)
                                else:
                                    measure = G.enclose_differential_face_at(interval, plate, layer, cell, axis, end,
                                        endpoint=endpoint, max_rate_width_m3_s=volume_width, **arguments)
                            else:
                                poly_key = selected_polys_key if selected else unselected_polys_key
                                widths_key = [width_text]*len(polynomials) if selected else ['0']
                                if static:
                                    req = dict(kind='current-face', plate_id=plate, radial_layer=layer_rec, cell=cell_rec,
                                               axis=axis, end=end, moment_polynomials=poly_key,
                                               max_moment_widths=widths_key, max_leaves=max_leaves)
                                    compute = lambda plate=plate, arguments=arguments: G.enclose_current_face(
                                        interval, plate, layer, cell, axis, end, **arguments)
                                elif endpoint is None:
                                    req = dict(kind='differential-wall', plate_id=plate, radial_layer=layer_rec,
                                               cell=cell_rec, axis=axis, end=end, moment_polynomials=poly_key,
                                               max_moment_widths=widths_key, max_width_m3=vol_width_text,
                                               max_leaves=max_leaves)
                                    compute = lambda plate=plate, arguments=arguments: G.enclose_differential_wall(
                                        interval, plate, layer, cell, axis, end, max_width_m3=volume_width, **arguments)
                                else:
                                    req = dict(kind='differential-face-at', plate_id=plate, endpoint=endpoint,
                                               radial_layer=layer_rec, cell=cell_rec, axis=axis, end=end,
                                               moment_polynomials=poly_key, max_moment_widths=widths_key,
                                               max_rate_width_m3_s=vol_width_text, max_leaves=max_leaves)
                                    compute = lambda plate=plate, arguments=arguments: G.enclose_differential_face_at(
                                        interval, plate, layer, cell, axis, end, endpoint=endpoint,
                                        max_rate_width_m3_s=volume_width, **arguments)
                                measure = G._saved_trace_measure(endpoint_checkpoints, req, trace_inputs, budget, compute)
                            # The issued measure charges its own encoded bytes.
                            # This separate retained copy, final definition and
                            # JSON encoding belong to this projector's lifetime.
                            self._retained.enter_context(budget.reserve(8192+12*len(measure._json),
                                category='differential-trace-moment-record'))
                            record = measure.record()
                            if not record['met']:
                                error = TectonicsError('physical trace moments did not meet caller-declared bounds')
                                error.physical_measure_failure = dict(measure=record,
                                    query=dict(plate_id=plate, cell=cell.record(), axis=axis, end=end,
                                        endpoint=endpoint, moment_polynomials=record['moment_polynomials'],
                                        max_moment_widths=[V._encoded(width)]*len(polynomials),
                                        max_width_m3=V._encoded(volume_width), max_leaves=max_leaves),
                                    geometry=interval.descriptor())
                                raise error
                            moments = {key: tuple(map(W._decode, values)) for key, values in zip(POWERS, record['moment_bounds'])}
                            # Reserve products, denominator combinations and the
                            # small polynomial sums BEFORE producing the load.
                            arithmetic = tuple(q for pair in moments.values() for q in pair)+cell._geometry()
                            _construction_scratch.enter_context(budget.reserve(
                                32768+32*sum(V._bits(q) for q in arithmetic),
                                category='differential-trace-rational-work'))
                            coverage[0] += moments[(0, 0)][0]
                            coverage[1] += moments[(0, 0)][1]
                            if not selected:
                                continue
                            receipts.append(record)
                            owner = plate_ids.index(plate)
                            for k in range(3):
                                mode = 3*owner+k
                                target = _enclosed(_scale(modes[k][axis], 2*end-1), moments)
                                exact_target[mode] = target
                                for a, node in enumerate(nodes):
                                    for component in range(3):
                                        key = index[3*node+component], mode
                                        entry = _enclosed(_mul(SHAPE[a], modes[k][component]), moments)
                                        previous = exact_load.get(key, (Q(0), Q(0)))
                                        exact_load[key] = previous[0]+entry[0], previous[1]+entry[1]
                                for l in range(3):
                                    poly = {}
                                    for component in range(3):
                                        poly = _add(poly, _mul(modes[k][component], modes[l][component]))
                                    key = mode, 3*owner+l; value = _enclosed(poly, moments)
                                    carry = exact_energy.get(key)
                                    if carry is None:   # summed across faces: distinct denominators (#114)
                                        carry = exact_energy[key] = CarrySum((Q(0), Q(0)), combine=_add_pair)
                                    carry.add(value)
                        if strip is None and not coverage[0] <= area*duration <= coverage[1]:
                            raise TectonicsError('owned physical faces do not enclose the complete prescribed face')
                        axes.append(axis)
                        exact_constraints.append(exact_normal); exact_flux.append(tuple(exact_target))
                        constraint_bounds.append({i: (q, q) for i, q in exact_normal.items()})
                        retain(tuple(exact_normal.values())+tuple(q for pair in exact_target for q in pair), len(exact_normal)+6)
                        face_records.append(dict(side=side, native_cell_index=list(map(int, ijk)), physical_cell_id=cell.cell_id))
                        if partition is not None:
                            group = contact_groups.get((flat, axis, end))
                            for contact in cast(dict, group)['contacts']:
                                sid = contact['support_id']
                                support = source_owner = source = voxel = cached = None
                                try:
                                    cached = materialised.get(sid)
                                    if cached is None:
                                        raw_support = cast(Any, supports.get(sid))
                                        if type(raw_support) is _CompactSupport:
                                            # One owned decode; a held failure payload keeps its charge.
                                            support, source_owner = _as_native_with_record(raw_support)
                                            source = _OwnedPayload(source_owner.value, source_owner)
                                        else:
                                            support, source_owner = raw_support, None
                                            source = support.record()
                                        voxel = V.CartesianCell.from_record(source['voxel'], budget=budget)
                                        cached = (support, source_owner, source, voxel)
                                        if contact_counts.get(sid, 0) > 1:
                                            materialised[sid] = cached
                                    else:
                                        support, source_owner, source, voxel = cached
                                    subface = W._face(voxel, contact['axis'], contact['end'])
                                    component_queries = _contact_queries(face, subface)
                                    try:
                                        if endpoint_checkpoints is None:
                                            measure = G.enclose_component_wall(support, contact['logical_cell_id'],
                                                contact['axis'], contact['end'], endpoint=component_endpoint,
                                                moment_polynomials=component_queries, max_moment_widths=(width,)*len(component_queries),
                                                max_width_m3=volume_width, max_leaves=max_leaves, budget=budget,
                                                moments_only=static)
                                        else:
                                            comp_req = dict(kind='component-wall', logical_cell_id=contact['logical_cell_id'],
                                                axis=contact['axis'], end=contact['end'], endpoint=component_endpoint,
                                                moment_polynomials=G._canonical_polys(component_queries),
                                                max_moment_widths=[width_text]*len(component_queries),
                                                max_width_m3=vol_width_text, max_leaves=max_leaves, moments_only=static)
                                            measure = G._saved_trace_measure(
                                                endpoint_checkpoints, comp_req, {'support_id': sid}, budget,
                                                lambda: G.enclose_component_wall(support, contact['logical_cell_id'],
                                                    contact['axis'], contact['end'], endpoint=component_endpoint,
                                                    moment_polynomials=component_queries,
                                                    max_moment_widths=(width,)*len(component_queries),
                                                    max_width_m3=volume_width, max_leaves=max_leaves, budget=budget,
                                                    moments_only=static))
                                    except Exception as error:
                                        # Preserve the exact failed query even when resource
                                        # admission stops before a geometric receipt exists.
                                        # This is diagnostic evidence, never an issued measure.
                                        requests, tb = [], error.__traceback__
                                        while tb is not None:
                                            frame = tb.tb_frame
                                            if frame.f_code.co_name == '_admit_budgets':
                                                requests.append(dict(requested_bytes=frame.f_locals.get('count'),
                                                                     category=frame.f_locals.get('category')))
                                            tb = tb.tb_next
                                        error.component_moment_failure = dict(support=source, measure=None,
                                            exception_type=type(error).__name__, requested_reservations=requests,
                                            budget_after_unwind=budget.statistics(),
                                            query=dict(logical_cell_id=contact['logical_cell_id'], axis=contact['axis'],
                                                end=contact['end'], endpoint=component_endpoint,
                                                moment_polynomials=[[[i, j, V._encoded(q)] for i, j, q in terms]
                                                                    for terms in component_queries],
                                                max_moment_widths=[V._encoded(width)]*len(component_queries),
                                                max_width_m3=V._encoded(volume_width), max_leaves=max_leaves,
                                                moments_only=static))
                                        raise
                                    self._retained.enter_context(budget.reserve(8192+12*len(measure._json),
                                        category='differential-component-trace-record'))
                                    record = measure.record()
                                    if not record['met']:
                                        error = TectonicsError('physical component moments exceed the caller-declared widths')
                                        error.component_moment_failure = dict(support=source, measure=record,
                                            query=dict(logical_cell_id=contact['logical_cell_id'], axis=contact['axis'],
                                                end=contact['end'], endpoint=component_endpoint,
                                                moment_polynomials=[[[i, j, V._encoded(q)] for i, j, q in terms]
                                                                    for terms in component_queries],
                                                max_moment_widths=[V._encoded(width)]*len(component_queries),
                                                max_width_m3=V._encoded(volume_width), max_leaves=max_leaves,
                                                moments_only=static))
                                        actual = [W._decode(pair[1])-W._decode(pair[0]) for pair in record['moment_bounds']]
                                        summaries = []
                                        for value in actual:
                                            try:
                                                approximate = float(value)
                                            except OverflowError:
                                                approximate = None
                                            summaries.append(dict(
                                                approximate=approximate if approximate is not None and math.isfinite(approximate) else None,
                                                status='finite' if approximate is not None and math.isfinite(approximate) else 'outside-binary64-range',
                                                numerator_bits=value.numerator.bit_length(), denominator_bits=value.denominator.bit_length()))
                                        error.add_note('COMPONENT_MOMENT_FAILURE '+json.dumps(dict(
                                            support_id=contact['support_id'], logical_cell_id=contact['logical_cell_id'],
                                            axis=contact['axis'], end=contact['end'], requested_width=V._encoded(width),
                                            achieved_width_summaries=summaries, max_leaves=max_leaves,
                                            leaves=record.get('leaves', record.get('work'))),
                                            sort_keys=True, separators=(',', ':')))
                                        raise error
                                    moments = {key: tuple(map(W._decode, values))
                                               for key, values in zip(POWERS, record['moment_bounds'])}
                                    if source['plate_id'] not in plate_ids:
                                        continue
                                    owner = plate_ids.index(source['plate_id'])
                                    row_bounds = {index[3*node+axis]: _enclosed(_scale(SHAPE[a], 2*end-1), moments)
                                                  for a, node in enumerate(nodes)}
                                    midpoint = {i: (lo+hi)/2 for i, (lo, hi) in row_bounds.items() if lo+hi}
                                    targets = [(Q(0), Q(0))]*6
                                    for k in range(3):
                                        targets[3*owner+k] = _enclosed(_scale(modes[k][axis], 2*end-1), moments)
                                    axes.append(axis)
                                    exact_constraints.append(midpoint); constraint_bounds.append(row_bounds)
                                    exact_flux.append(tuple(targets)); receipts.append(record)
                                    retain(tuple(q for pair in (*row_bounds.values(), *targets) for q in pair), len(row_bounds)+6)
                                    face_records.append(dict(side=side, native_cell_index=list(map(int, ijk)),
                                        physical_cell_id=cell.cell_id, support_id=support.support_id,
                                        logical_cell_id=contact['logical_cell_id'], source_key=source['source_key']))
                                finally:
                                    remaining = contact_counts.get(sid, 0) - 1
                                    contact_counts[sid] = remaining
                                    if remaining <= 0:
                                        materialised.pop(sid, None)
                                        supports.pop(sid, None)
                                    support = source_owner = source = voxel = cached = None
            if endpoint_checkpoints is not None:
                endpoint_checkpoints.flush()    # #115: the held trace measures, once the sides are done
            exact_energy = {key: carry.total() for key, carry in exact_energy.items()}
            for (i, j), (lo, hi) in exact_load.items():
                load_lo[i, j], load_hi[i, j] = float(lo), float(hi)
            rows = [[], [], []]
            enclosed, resolution = [], Q(0)
            if partition is not None:
                if endpoint is None:
                    # The declared stream width over the largest rigid speed
                    # of this interval's candidate rates: a selection
                    # threshold of the numerical rows, also where a predictor
                    # trace is solved with other rates. The final actual-rate
                    # audit of every row is what certifies the streams.
                    resolution = _coefficient_resolution(volume_width, layer.radius_m, [
                        tuple(map(W._decode, rate)) for rate in data['plate_angular_velocity_rad_s'].values()])
                selected, equations = _independent_constraints(exact_constraints, exact_flux, budget,
                    retained_basis=_construction_scratch, enclosed=enclosed, resolution=resolution,
                    radii=[{i: (hi-lo)/2 for i, (lo, hi) in bounds.items() if hi != lo} for bounds in constraint_bounds])
                for row, targets in equations:
                    rows[components[next(iter(row))]].append((row, targets))
            else:
                for axis, row, targets in zip(axes, exact_constraints, exact_flux, strict=True):
                    rows[axis].append((row, targets))
            masses = _mass_blocks(active, exact_scalar_mass, symmetric)
            projected = _project_blocks(indices, masses, rows, load_lo, load_hi, len(exact_constraints),
                                        partition is not None, budget)
            full = np.zeros((6, nv, 3)); full.reshape(6, -1)[:, fixed] = projected.T
            self._full = frozen(full)
            self._index, self._indices = index, indices
            self._mass_s, self._masses = (masses[0], ()) if symmetric else (None, masses)
            self._exact_scalar_mass, self._exact_load, self._exact_energy = exact_scalar_mass, exact_load, exact_energy
            values = tuple(exact_scalar_mass.values())+tuple(q for table in (exact_load, exact_energy)
                for pair in table.values() for q in pair)
            bits_total = rounded_total = 0
            for value in values:
                bits = V._bits(value)
                bits_total += bits
                rounded_total += (bits+7)//8
            self._exact_value_count, self._exact_value_bits = len(values), bits_total
            objects = len(exact_scalar_mass)+len(exact_load)+len(exact_energy)
            self._retained.enter_context(budget.reserve(
                4096+256*objects+128*len(values)+8*rounded_total,
                category='differential-trace-exact-assembly'))
            del values
            self._exact_constraints, self._exact_flux = exact_constraints, exact_flux
            self._constraint_bounds = constraint_bounds
            self._lower_eigenvalue = min(incident)/900
            self._duration = duration
            definition = dict(schema=SCHEMA,
                **({'current_geometry_id': interval.geometry_id} if static else {'interval_id': interval.interval_id}),
                native_plan_id=native.plan_id, material_source=plan['material_source'], volume_map_id=volume_map.volume_map_id,
                network_id=network.network_id, sphere_frame=network.sphere.descriptor(),
                geometry={k: plan[k] for k in D.GEOMETRY_KEYS}, plate_ids=list(plate_ids), endpoint=endpoint,
                open_side=open_side, duration_weight=V._encoded(duration), physical_moment_receipts=receipts,
                boundary_cell_faces=face_records, modes_sha256=_digest_array(full),
                method='constrained physical Q2 L2 projection; per-boundary-cell normal moments',
                algebra_policy='retained D1 general solve: normwise1e-11, condition1e12; exact error/flux accounted separately',
                units='spatial m2/m3/m4' if endpoint is not None else 'time-integrated m2s/m3s/m4s',
                time_rule='endpoint force lift' if endpoint is not None else 'prescribed prior rate; explicit first-order interval geometry',
                scope='FE trace discretisation, not numerical FV flux repair or a basal reservoir law')
            if strip is not None:
                definition['boundary_width_profile'] = strip['record']
            if partition is not None:
                definition['component_partition'] = dict(partition_id=component_partition.partition_id,
                    funding_id=partition['funding_id'], grid_id=partition['grid_id'],
                    source=partition['source'], independent_constraint_rows=selected,
                    actual_constraint_count=len(exact_constraints),
                    rule='all actual component-mask rows retained; exact dependent equations only removed from numerical KKT',
                    numerical_equations='exact maximum-magnitude column pivots; exact reduced-row basis; positive row max-norm scaling before binary64 conversion',
                    scope='trace predictor; actual final-rate directed streams and GCL remain required')
                definition['component_partition'].update(_unresolved_record(enclosed, resolution, budget))
                if static and partition['scope'] == 'physical-interval':
                    definition['component_partition']['evaluation_endpoint'] = 'end'
                    definition['component_partition']['accepted_current_geometry_id'] = interval.geometry_id
            if interval_predictor:
                definition['interval_predictor'] = dict(force_geometry_id=force_geometry.geometry_id,
                    force_network_id=cast(dict, current_force)['network_id'], force_time_s=cast(dict, current_force)['time_s'],
                    candidate_interval_id=interval.interval_id,
                    candidate_plate_angular_velocity_rad_s=data['plate_angular_velocity_rad_s'],
                    rule='frozen time-integrated masks; same-parent mechanics only; final actual-rate geometry audit required',
                    time_rule='explicit first-order accepted-start pressure and state; provisional interval trace operator')
            # Proposals need only these identities. Keep the receipts in the bytes we hash.
            self._partition_id = definition.get('component_partition', {}).get('partition_id')
            self._force_geometry_id = definition.get('interval_predictor', {}).get('force_geometry_id')
            self._interval_id = definition.get('interval_id')
            self._definition = canonical_json(definition)
            self.trace_id = hashlib.sha256(self._definition).hexdigest()
        except BaseException:
            self.close()
            raise

    def _live(self):
        self._native.descriptor()

    def descriptor(self):
        self._live()
        return dict(trace_id=self.trace_id, **json.loads(self._definition))

    def modes(self):
        self._live()
        return self._full

    def velocity(self, angular_rates_rad_s):
        self._live()
        rates = np.asarray(angular_rates_rad_s, dtype=float)
        if self._endpoint is None and not self._interval_predictor:
            self._interval.record()['plate_angular_velocity_rad_s']
        return frozen(np.einsum('a,aij->ij', rates.ravel(), self._full))

    def error_and_work(self, rates, reaction, *, max_l2_error_squared, max_work_error,
                       actual_velocity_m_s=None):
        """Bound the actual FE trace error and dual FE-reaction work error.

        The reaction norm is the L2 Riesz representative of the *discrete*
        nodal reaction. It is not a bound on an uncomputed continuum traction.
        Squared error has units m4/s2 (endpoint) or m4/s (interval); work is W
        or J respectively. All physical moment intervals remain exact here.
        ``rigid_l2_energy_bounds`` is the squared rigid plate velocity over the
        same faces and in the same units, so it gives the error a scale. It
        changes with the reference frame. A lower bound of zero gives no scale.
        A limit of None is not applied.
        """
        self._live()
        # The exact residual/energy sums need new numerators and denominators;
        # admission includes the binary64 inputs before their conversion.
        amount = 65536+512*self._exact_value_count+16*(self._exact_value_bits+2150*(2*len(self._fixed)+6))
        amount += 64*max(map(len, self._indices))**2
        with self._budget.reserve(amount, category='differential-trace-error-work'):
            return self._error_and_work(rates, reaction, max_l2_error_squared, max_work_error,
                                       actual_velocity_m_s)

    def _error_and_work(self, rates, reaction, max_l2_error_squared, max_work_error, actual_velocity_m_s=None):
        # Validate actual rates even when an issued native velocity is supplied.
        # Final interval audits must use that actual solved field, not replace
        # it with this rebuilt projector's different numerical minimiser.
        projected_velocity = self.velocity(rates)
        field = projected_velocity if actual_velocity_m_s is None else shaped_finite_array(
            actual_velocity_m_s, projected_velocity.shape, 'actual native boundary velocity', '', ' has an incompatible shape or nonfinite value')
        velocity = field.ravel()[self._fixed]
        omega = tuple(Q(float(v)) for v in np.asarray(rates).ravel())
        d = tuple(Q(float(v)) for v in velocity)
        # The mass terms share the fixed grid's denominator; the load and energy terms do not (#114).
        entries = _mass_entries(self._exact_scalar_mass, self._index)
        lo = hi = sum((value*d[i]*d[j] for i, j, value in entries), Q(0))
        totals = []
        for values, coefficients in ((self._exact_load, lambda i, j: -2*d[i]*omega[j]),
                                     (self._exact_energy, lambda i, j: omega[i]*omega[j])):
            terms = CarrySum((Q(0), Q(0)), combine=_add_pair)
            for (i, j), (a, b) in values.items():
                coefficient = coefficients(i, j)
                terms.add((coefficient*(a if coefficient >= 0 else b), coefficient*(b if coefficient >= 0 else a)))
            totals.append(terms.total())
        load, energy = totals
        lo, hi = lo+load[0]+energy[0], hi+load[1]+energy[1]
        r = shaped_finite_array(reaction, self._full.shape[1:], 'actual native reaction', '', ' has an incompatible shape or nonfinite value').ravel()[self._fixed]
        dual = _dual_solve(self._indices, self._mass_s, self._masses, r)
        norm2 = _dual_bound(self._exact_scalar_mass, self._index, r, dual, self._lower_eigenvalue)*self._duration**2
        work2 = hi*norm2
        limit, work_limit = (None if v is None else W._q(v) for v in (max_l2_error_squared, max_work_error))
        if ((limit is not None and (limit < 0 or hi > limit)) or
                (work_limit is not None and (work_limit < 0 or work2 > work_limit**2))):
            raise TectonicsError('actual differential FE trace/work error exceeds caller-declared bounds')
        torque, contraction_error = D._fsum_contract(self._full, np.asarray(reaction))
        flux = []
        for normal, intervals, targets in zip(self._exact_constraints, self._constraint_bounds, self._exact_flux):
            actual = sum((v*d[i] for i, v in normal.items()), Q(0))
            represented = _enclosed({(i, 0): d[i] for i in intervals},
                                   {(i, 0): pair for i, pair in intervals.items()})
            bounds = _enclosed({(i, 0): q for i, q in enumerate(omega)},
                               {(i, 0): pair for i, pair in enumerate(targets)})
            flux.append(dict(represented=V._encoded(actual), physical_bounds=list(map(V._encoded, bounds)),
                outside_enclosure=V._encoded(max(Q(0), bounds[0]-actual, actual-bounds[1]))))
            if intervals != {i: (q, q) for i, q in normal.items()}:
                flux[-1]['represented_bounds'] = list(map(V._encoded, represented))
                flux[-1]['outside_enclosure'] = V._encoded(max(Q(0), bounds[0]-represented[1], represented[0]-bounds[1]))
        result = dict(trace_id=self.trace_id, l2_error_squared_bounds=[V._encoded(max(Q(0), lo)), V._encoded(hi)],
            rigid_l2_energy_bounds=[V._encoded(max(Q(0), energy[0])), V._encoded(energy[1])],
            discrete_traction_l2_squared_upper=V._encoded(norm2), work_error_squared_upper=V._encoded(work2),
            boundary_cell_normal_integrals=flux,
            projected_plate_torque_n_m=torque.reshape(2, 3).tolist(),
            torque_contraction_roundoff_n_m=contraction_error.reshape(2, 3).tolist(),
            scope='discrete FE trace/reaction work; not continuum traction-error certification')
        if actual_velocity_m_s is not None:
            result['actual_velocity_sha256'] = _digest_array(field)
            result['evaluation'] = 'actual solved native field on final physical masks; no velocity replacement'
        return result

    def close(self):
        self._retained.close()
        if self._guard is not None:
            self._guard.__exit__(None, None, None)
            self._guard = None

    def __enter__(self):
        self._live()
        return self

    def __exit__(self, *_):
        self.close()


class DifferentialPlateBoundaryLift(D.PlateBoundaryLift):
    """Typed work-adjoint lift from the issued current physical trace.

    Unlike the legacy nodal-owner lift, this declares its FE interface error.
    All six angular rates remain available with the natural basal boundary;
    a smaller rate subspace must be an explicit physical constraint.
    """
    def __init__(self, network, native, volume_map, trace, boundary_id, *,
                 angular_rate_basis, map_source, constraint_source,
                 max_l2_error_squared, max_work_error, budget):
        self._guard = None
        record = trace.descriptor(); plan = native.descriptor()
        basis = np.asarray(angular_rate_basis, dtype=float)
        D.D.solve_torque(basis.T@basis, np.zeros(basis.shape[1]))
        if basis.shape[1] < 6:
            D._name(constraint_source)
        elif constraint_source is not None:
            raise TectonicsError('six independent rates have no kinematic constraint source')
        D._name(map_source)
        nv = trace._full.shape[1]
        self._guard = budget.reserve(65536+4096*nv+16*len(volume_map._record),
                                     category='differential-plate-lift')
        self._guard.__enter__()
        try:
            physical = volume_map.native_binding(native)
            mapped = volume_map.record()
            embedding = mapped['embedding']
            orientation = np.asarray([[float(Q(*map(int, v))) for v in row] for row in embedding['basis']])
            origin = np.asarray([float(Q(*map(int, v))) for v in embedding['origin_global_m']])
            points = origin+native.coordinates('velocity')@orientation.T
            points_digest = _digest_array(points)
            self._budget, self._trace = budget, trace
            self._trace_limits = max_l2_error_squared, max_work_error
            self.plate_ids = trace._plate_ids
            self._full, self._basis = trace._full, frozen(basis)
            self._modes = frozen(np.einsum('ak,aij->kij', basis, self._full))
            self._mask = native.velocity_mask()
            self._points = frozen(points)
            self._geometry = {k: plan[k] for k in D.GEOMETRY_KEYS}
            self._material_source = plan['material_source']
            self._pressure_reference = plan.get('pressure_reference')
            described = dict(schema='atlas.differential-plate-boundary-lift.v1',
                network_id=network.network_id, sphere_frame=network.sphere.descriptor(),
                boundary_id=boundary_id, plate_ids=list(self.plate_ids), geometry=self._geometry,
                physical_volume_binding=physical, trace=record, angular_rate_basis=basis.tolist(),
                physical_points_sha256=points_digest, modes_sha256=_digest_array(self._modes),
                map_source=map_source, constraint_source=constraint_source,
                max_l2_error_squared=_encoded_limit(max_l2_error_squared), max_work_error=_encoded_limit(max_work_error),
                pressure_reference=self._pressure_reference,
                rule='issued physical owned-face Q2 projection; force transfer is its algebraic adjoint',
                scope='same-time open-base mechanics; actual basal inventory and interval transport remain separately owned')
            self._definition = D._json(described)
            self.lift_id = hashlib.sha256(self._definition).hexdigest()
        except BaseException:
            self.close()
            raise

    def descriptor(self):
        self._trace._live()
        return super().descriptor()

    def trace_account(self, rates, reaction):
        return self._trace.error_and_work(rates, reaction,
            max_l2_error_squared=self._trace_limits[0], max_work_error=self._trace_limits[1])


def audit_interval_solution(trace, native_faces, force_exchange, *,
                            max_l2_error_squared, max_work_error, budget):
    """Audit a same-parent solution on its actual FINAL-rate interval masks.

    The final field is immutable issued native evidence, not the minimiser of
    the newly rebuilt trace. This test may succeed without bitwise equality of
    successive predictors. Publication additionally requires the independent
    physical directed-stream/GCL closure bound to the same native measure and
    final interval. No tolerance on angular rates or material volume is added.
    """
    descriptor, native, force = trace.descriptor(), native_faces.record(), force_exchange.descriptor()
    stage = native_faces._stage
    native_faces.validate_source(native_faces._collar, stage)
    mechanics = stage.source_stage.initial_mechanics
    interval = trace._interval.record()
    driving = force.get('driving', {})
    source_trace = driving.get('lift', {}).get('trace', {})
    if (force.get('schema') != D.SCHEMA+'.result' or force.get('native_result_id') != mechanics.result_id or
            native['mechanical_result_id'] != mechanics.result_id or
            native['volume_map_id'] != descriptor['volume_map_id'] or
            native['start_time_s'] != interval['start_time_s'] or native['end_time_s'] != interval['end_time_s'] or
            Q(force.get('time_s', -1)) != W._decode(interval['start_time_s']) or
            driving.get('network_id') != interval['parent_network_id'] or
            driving.get('material_source') != descriptor['material_source'] or
            source_trace.get('geometry') != descriptor['geometry'] or
            source_trace.get('open_side') != descriptor['open_side'] or
            force.get('algebra_relative_residual', float('inf')) > D.ALGEBRA or
            force.get('virtual_work_relative_residual', float('inf')) > D.WORK):
        raise TectonicsError('final trace and force do not share the actual native proposal, geometry or accepted clock')
    plates = driving['plate_ids']
    omega = shaped_finite_array(force_exchange.array('omega_rad_s'), (len(plates), 3), 'actual solved plate rates', '', ' has an incompatible shape or nonfinite value')
    expected = interval['plate_angular_velocity_rad_s']
    pair = omega[[plates.index(p) for p in trace._plate_ids]]
    with budget.reserve(65536+8*(len(descriptor['physical_moment_receipts'])+
                               mechanics.nbytes), category='differential-final-trace-audit'):
        account = trace.error_and_work(pair, mechanics.array('velocity_constraint_reaction_n'),
            max_l2_error_squared=max_l2_error_squared, max_work_error=max_work_error,
            actual_velocity_m_s=mechanics.array('velocity_m_s'))
        record = dict(schema='atlas.differential-final-trace-audit.v1',
            interval_id=trace._interval.interval_id,
            partition_id=descriptor['component_partition']['partition_id'], trace_id=trace.trace_id,
            native_measure_id=native_faces.measure_id, source_flow_stage_id=stage.result_id,
            native_result_id=mechanics.result_id, force_exchange_id=force_exchange.result_id,
            parent_state_id=native['parent_state_id'], start_time_s=interval['start_time_s'],
            end_time_s=interval['end_time_s'], material_source=descriptor['material_source'],
            angular_velocity_rad_s=expected, trace_account=account,
            max_l2_error_squared=_encoded_limit(max_l2_error_squared),
            max_work_error=_encoded_limit(max_work_error),
            force_algebra_relative_residual=force['algebra_relative_residual'],
            force_virtual_work_relative_residual=force['virtual_work_relative_residual'],
            velocity_replaced=False, source_heat_reapplied=False,
            scope='final actual-rate FE trace/work only; matching exact directed material/GCL closure still mandatory')
        return _hold_audit(D._json(record), budget)


def _hold_audit(encoded, budget):
    """An IntervalTraceAudit of issued bytes, with its retained lease: issue, and a saved solution's restore."""
    guard = budget.reserve(8192+4*len(encoded), category='differential-final-trace-retained')
    guard.__enter__()
    try:
        result = object.__new__(IntervalTraceAudit)
        object.__setattr__(result, '_json', encoded)
        object.__setattr__(result, '_resource', budget)
        weakref.finalize(result, guard.__exit__, None, None, None)
        return result
    except BaseException:
        guard.__exit__(None, None, None)
        raise

from atlas_tectonics._private.integration.geometry.partition_routing_patch import (retain_support as _retain_support,
    CompactSupport as _CompactSupport, as_native_with_record as _as_native_with_record)
from atlas_tectonics.integration.coupling.routing_views import _OwnedPayload
