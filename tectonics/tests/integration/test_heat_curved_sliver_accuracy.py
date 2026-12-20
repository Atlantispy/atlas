"""#123. Offline heat comparisons on differential shell meshes, with directed references."""
import argparse
from fractions import Fraction as Q
from itertools import pairwise
import json
import math
from time import perf_counter
import unittest

import gmpy2 as gmp

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.codecs import mesh_tables
from atlas_tectonics._private.integration.heat import forward_kernel, heat_interval_spec
from atlas_tectonics.integration.coupling.exterior_mesh import _face_normal
from atlas_tectonics.integration.coupling.regional_inventory import _q
from atlas_tectonics.integration.geometry.differential_mesh import _radial_interpolation_errors
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry.wall_measures import _decode
from atlas_tectonics.integration.heat import mimetic_heat as MH
from atlas_tectonics.mechanics.pressure_midpoint_values import _add, _divide, _dyadic_outward, _mul, _scale, _sqrt

from .geometry.test_enclosure_known_answers import PI, _initial, _mesh, _shell
if __package__ == 'integration':
    from fixtures.heat_fixtures import (
        add_transfers as _add_transfers, classes as _classes, errors as _errors,
        flags as _flags, outside as _outside, rate as _rate,
    )
else:
    from ..fixtures.heat_fixtures import (
        add_transfers as _add_transfers, classes as _classes, errors as _errors,
        flags as _flags, outside as _outside, rate as _rate,
    )

# SI. k and volumetric heat capacity are both one. Choose the mode and scales
# before solving. The mode contributes 1 K at the middle of the shell initially.
A, B, MODE = Q(893, 3), Q(700, 3), 85
DECAY = _scale(_mul(PI, PI), Q(1, 900))
ZERO = (Q(0), Q(0))
PHASE_SINE = _scale(_sqrt(Q(3), 200), Q(-1, 2))


def _point(row):
    return tuple(map(_decode, row))


def _mid(pair):
    return (pair[0]+pair[1])/2


def _interval(fn, pair):
    # Monotone functions only. Convert the rational endpoint in the same direction.
    result = []
    for x, mode in zip(pair, (gmp.RoundDown, gmp.RoundUp), strict=True):
        with gmp.context(precision=200, round=mode):
            result.append(Q(*map(int, fn(gmp.mpfr(gmp.mpq(x))).as_integer_ratio())))
    return tuple(result)


def _fixture(n, split, budget):
    lines = [Q(i*100, n) for i in range(n+1)]
    supports, keys = _shell(lines, (100, 0, 30), [(3, -4, 0)] if split else [], budget)
    return _initial(lines, supports, keys, Q(10**6), budget)


def _geometry(inputs, span, budget):
    grid = _mesh(inputs, Q(2*10**6), span, budget)
    blobs = {}
    meta, arrays = mesh_tables.pack_mesh(grid, support_writer=blobs.__setitem__, budget=budget)
    view = mesh_tables.CompactMesh(meta, arrays, support_reader=lambda key, size: blobs[key],
                                   expected_geometry_id=meta['geometry_id'], budget=budget)
    geometry = MH.MimeticGeometry.from_compact(view, budget=budget)
    cells = grid['cells']
    faces = {}
    for face, fid, linked in zip(grid['faces'], geometry._face_ids, geometry._incidence, strict=True):
        if face['face_id'] != fid:
            raise ValueError('face IDs changed during packing')
        i, sign = linked[0]
        vector = _point(face['area_vector_m2'])
        centre = _point(face['centroid_m'])
        ring = list(map(_point, face['vertices_m']))
        if V._dot(_face_normal(ring), vector) < 0:
            ring.reverse()
        role = 'interior'
        if len(linked) == 1:
            if face['geometry_kind'] == 'radial-facet':
                role = 'inner' if sign*V._dot(vector, centre) < 0 else 'outer'
            elif any(all(p[j] == 0 for p in ring) for j in range(3)):
                role = 'symmetry'
            else:
                raise ValueError('unexplained shell cut '+fid)
        faces[fid] = dict(first=i, second=None if len(linked) == 1 else linked[1][0],
                          sign=sign, vector=vector, centre=centre, ring=ring, role=role,
                          area=math.hypot(*vector))
    return cells, faces, geometry, grid['thermal_shared_lines']


def _affine(p):
    x, y, z = p
    return (x+2*y-z)/100


def _quadratic(p):
    x, y, z = p
    return (2*(x*x-y*y)+x*y+y*z-2*x*z)/20000


def _polynomials(cells, faces):
    # Homogeneous quadratic mean on a triangle = [P(sum vertices)+sum P(v)]/12.
    # div(x P) = 5 P in 3-D, so signed face means give the volume mean too.
    for f in faces.values():
        x, y, z = f['centre']
        vector = f['vector']
        ring = f['ring']
        a = ring[0]
        moment = Q(0)
        norm2 = V._dot(vector, vector)
        for b, c in pairwise(ring[1:]):
            twice = V._dot(V._cross(tuple(u-v for u, v in zip(b, a, strict=True)),
                                    tuple(u-v for u, v in zip(c, a, strict=True))), vector)
            total = tuple(map(sum, zip(a, b, c, strict=True)))
            moment += twice*(_quadratic(total)+sum(map(_quadratic, (a, b, c))))
        f['quadratic'] = moment/(24*norm2)
        f['affine'] = _affine(f['centre'])
        f['plane'] = V._dot(vector, f['centre'])
        f['affine_power'] = -f['sign']*_affine(vector)
        gradient = (4*x+y-2*z, -4*y+x+z, y-2*x)
        f['quadratic_power'] = -f['sign']*V._dot(gradient, vector)/20000
    for c in cells:
        centre = _point(c.get('volume_centroid_m', c['centroid_m']))
        c['affine'] = 300+_affine(centre)
        c['quadratic'] = 300+sum(s*faces[k]['plane']*faces[k]['quadratic']
                                   for k, s in c['faces'])/(5*_decode(c['volume_m3']))


def _advance(geometry, old, capacity, dt, walls, budget):
    with forward_kernel.advance(geometry, old, capacity, dt, [0.]*len(old), walls,
                                conductivity=1., absolute_residual_target=heat_interval_spec.TARGET,
                                budget=budget) as owner:
        result, info = owner.value
        record = result.record()
        if info.get('route') == 'direct_hho_k2':
            effect = dict(branch=info['arm'], edited_faces=info['edited_faces'],
                          residual_max_j=float(_q(record['exact_cell_residual_max'])))
            return record, _flags(info), effect
        correction = info['correction']
        guard = correction['public_rounding_contraction']
        shifts = [abs(Q(t)-Q(e)/Q(c)) for t, e, c in
                  zip(record['temperature_k'], correction['full_candidate'], capacity, strict=True)]
        effect = dict(branch=correction['branch'], max_combined_shift_k=float(max(shifts)),
                      contraction=None if guard is None else str(guard['theta']),
                      residual_max_j=float(_q(record['exact_cell_residual_max'])))
        return record, _flags(info), effect


def _summary(rows, scale, uncertainty):
    errors = _errors([(key, err/scale, weight) for key, err, weight in rows],
                     None if uncertainty is None else uncertainty/scale)
    if rows:
        for key in ('maximum', 'rms'):
            errors[key] *= scale
    return errors


def _run(data, field, horizon, steps, budget, *, midpoint=False, trace='physical', reference=None):
    cells, faces, geometry, _ = data
    volumes = [_decode(c['volume_m3']) for c in cells]
    capacity = [float(_mid(_point(c['physical_volume_bounds_m3'])) if midpoint else v)
                for c, v in zip(cells, volumes, strict=True)]
    walls = {}
    radial = field in ('steady', 'mode')
    if radial:
        initial, end, energies, totals = reference
        scale_q = float(B/85**2)
    else:
        initial = end = [(c[field],)*2 for c in cells]
        duration = Q(horizon)
        energies = {fid: (f[field+'_power']*duration,)*2 for fid, f in faces.items()}
        scale_q = .01
    for fid, f in faces.items():
        if f['second'] is not None:
            continue
        if radial and f['role'] == 'symmetry':
            walls[fid] = ('power', 0.)
        else:
            wall = f[trace] if radial else 300+f[field]
            walls[fid] = ('temperature', wall)
    boundary_projection = max(float(abs(Q(float(t))-t)) for kind, t in walls.values() if kind == 'temperature')
    old = [float(_mid(t))*c for t, c in zip(initial, capacity, strict=True)]
    projection = max(float(abs(Q(e)/Q(c)-_mid(t))) for e, c, t in zip(old, capacity, initial, strict=True))
    total = dict.fromkeys(faces, Q(0))
    flags, effects = [], []
    for _ in range(steps):
        result, flag, effect = _advance(geometry, old, capacity, horizon/steps, walls, budget)
        flags.append(flag)
        effects.append(effect)
        _add_transfers(total, faces, result)
        old = result['enthalpy_j']
    eligible = len(faces)-sum(kind == 'power' for kind, _ in walls.values())
    label = _classes(flags, eligible, allow_mixed=True)
    errors = [(c['cell_id'], float(abs(Q(t)-_mid(ref))), float(v)) for c, t, ref, v in
              zip(cells, result['temperature_k'], end, volumes, strict=True)]
    fluxes = [(fid, float(abs(total[fid]-_mid(energies[fid])))/(horizon*f['area']), f['area'])
              for fid, f in faces.items()]
    ut = max(float((hi-lo)/2) for lo, hi in end)
    uq = max(float((hi-lo)/2)/(horizon*faces[k]['area']) for k, (lo, hi) in energies.items())
    adjacent = {f['first'] for f in faces.values() if f['second'] is None}
    row = dict(field=field, horizon=horizon, steps=steps, capacity='midpoint' if midpoint else 'flat',
               trace=trace if radial else 'face mean', scale_t=1., scale_q=scale_q,
               absolute_residual_target_j=heat_interval_spec.TARGET,
               projection=projection, boundary_projection=boundary_projection, uncertainty=ut,
               flux_uncertainty=uq, regime=label, flags=flags, combined_effect=effects,
               temperature=_summary(errors, 1., ut),
               boundary_temperature=_summary([errors[i] for i in sorted(adjacent)], 1., ut),
               flux=_summary(fluxes, scale_q, uq),
               boundary_flux=_summary([r for r in fluxes if faces[r[0]]['second'] is None], scale_q, uq),
               interior_flux=_summary([r for r in fluxes if faces[r[0]]['second'] is not None], scale_q, uq))
    if radial:
        row['sphere_totals_j'] = {role: dict(reference=float(_mid(pair)),
              delivered=float(sum(total[k] for k, f in faces.items() if f['role'] == role)))
              for role, pair in totals.items()}
        row['initial_uncertainty'] = max(float((hi-lo)/2) for lo, hi in initial)
    else:
        point = _affine if field == 'affine' else _quadratic
        row['metric_point_vs_mean_k'] = max(float(abs(300+point(_point(c['centroid_m']))-c[field]))
                                             for c in cells)
    row['attribution'] = 'unresolved' if label in ('mixed', 'guarded') else label
    return row


def _angular_triangle(a, b, c, radii):
    # Van Oosterom–Strackee. In this octant all scalar products are nonnegative.
    det = V._dot(a, V._cross(b, c))
    if not det:
        return ZERO
    denominator = _mul(_mul(radii[a], radii[b]), radii[c])
    for x, y, z in ((a, b, c), (b, c, a), (c, a, b)):
        denominator = _add(denominator, _scale(radii[x], V._dot(y, z)))
    return _scale(_interval(gmp.atan, _divide(det, denominator)), 2)


def _coefficients():
    # sin(10πs/3 − 7π/3)/s, s=r/100. Divide the negative derivative by s.
    # The n=1 term vanishes. n=0 is the solid angle term handled separately.
    c = _scale(PI, Q(10, 3))
    phase = PHASE_SINE, (Q(1, 2),)*2
    factor = (Q(1),)*2
    for n in range(1, 65):
        factor = _scale(_mul(factor, c), Q(1, n))
        if n > 1:
            yield _scale(_mul(factor, phase[n % 2]), (1-n)*(-1)**(n//2))


def _edge_moments(a, b, ra, rb):
    # Mean s^p along a straight edge. Integrate the derivative of (t-u)s^p,
    # where u is the foot of the perpendicular in the unit edge parameter.
    diff = tuple(y-x for x, y in zip(a, b, strict=True))
    length2 = V._dot(diff, diff)
    length = _sqrt(length2, 200)
    u = -V._dot(a, diff)/length2
    d2 = V._dot(a, a)-u*u*length2
    ratio = _mul(length, _divide(Q(1), _add(ra, rb)))
    inv = _mul(_interval(gmp.atanh, ratio), _divide(Q(2), length))
    values = [inv, (Q(1),)*2]
    pa = pb = (Q(1),)*2
    for p in range(1, 62):
        pa = _dyadic_outward(_mul(pa, ra), 1 << 200)
        pb = _dyadic_outward(_mul(pb, rb), 1 << 200)
        boundary = _add(_scale(pa, u), _scale(pb, 1-u))
        moment = _scale(_add(boundary, _scale(values[-2], p*d2)), Q(1, p+1))
        values.append(_dyadic_outward(moment, 1 << 200))
    return values


def _radial_faces(faces):
    from functools import lru_cache

    @lru_cache(maxsize=None)
    def radius(p):
        return _sqrt(V._dot(p, p), 200)

    @lru_cache(maxsize=256)
    def edge(a, b):
        return _edge_moments(a, b, radius(a), radius(b))

    coeff = tuple(_dyadic_outward(pair, 1 << 200) for pair in _coefficients())
    # |s| <= 1 by convexity and the inscribed outer facets. From n=65
    # the differentiated tail is bounded by a geometric series of ratio < 1/4.
    tail = Q(2*65*11**65, math.factorial(65))
    for f in faces.values():
        if not f['plane']:
            f.update(angle=ZERO, inverse=ZERO, transient=ZERO)
            continue
        ring = [tuple(q/100 for q in p) for p in f['ring']]
        radii = {p: radius(p) for p in ring}
        if max(hi for _, hi in radii.values()) > 1:
            raise ValueError('outside radial series domain')
        angle = ZERO
        for b, c in pairwise(ring[1:]):
            angle = _add(angle, _angular_triangle(ring[0], b, c, radii))
        area = tuple(q/10000 for q in f['vector'])
        plane = f['plane']/10**6
        norm2 = V._dot(area, area)
        # Integrate the planar divergence of the projected position times s^p.
        # (p+2) mean(s^p) = edge sum + p d² mean(s^(p−2)).
        # At p=-1 the last term is −plane × solid angle / squared area.
        sums = [ZERO]*len(coeff)
        for a, b in pairwise(ring+[ring[0]]):
            weight = V._dot(V._cross(a, b), area)/norm2
            if weight:
                moments = edge(*sorted((a, b)))
                sums = [_add(t, _scale(m, weight)) for t, m in zip(sums, moments, strict=True)]
        means = [_add(sums[0], _scale(angle, -plane/norm2)), (Q(1),)*2]
        d2 = plane*plane/norm2
        for p, term in enumerate(sums[2:], 1):
            moment = _scale(_add(term, _scale(means[-2], p*d2)), Q(1, p+2))
            means.append(_dyadic_outward(moment, 1 << 200))
        value = (-tail, tail)
        for factor, moment in zip(coeff, means, strict=True):
            value = _add(value, _mul(factor, moment))
        transient = _add(_scale(value, plane), _mul(angle, PHASE_SINE))
        f.update(angle=angle, inverse=_scale(means[0], Q(1, 100)), transient=transient)
        if f['role'] in ('outer', 'inner'):
            f['physical'] = Q(300 if f['role'] == 'outer' else 301)
            f['facet'] = A+B*_mid(f['inverse'])
            f['centroid'] = A+_mid(_divide(B, _sqrt(V._dot(f['centre'], f['centre']), 200)))


def _radial_cells(cells, faces):
    # div(x/r)=2/r. The mode solves −ΔT=λT, so its face powers
    # integrate to λ times its volume integral, including on cut cells.
    _radial_faces(faces)
    for cell in cells:
        angle = inverse = mode = ZERO
        for key, sign in cell['faces']:
            f = faces[key]
            angle = _add(angle, _scale(f['angle'], sign))
            inverse = _add(inverse, _scale(f['inverse'], sign*f['plane']/2))
            mode = _add(mode, _scale(f['transient'], sign))
        if not angle[0] <= 0 <= angle[1]:
            raise ValueError('cell solid angles do not close')
        volume = _decode(cell['volume_m3'])
        cell['steady'] = _add((A, A), _scale(inverse, B/volume))
        cell['mode'] = _mul(mode, _divide(Q(MODE)/volume, DECAY))
    for role, direction in (('inner', -1), ('outer', 1)):
        angles = ZERO
        for f in faces.values():
            if f['role'] == role:
                angles = _add(angles, _scale(f['angle'], direction*f['sign']))
        if not angles[0] <= PI[0]/2 <= PI[1]/2 <= angles[1]:
            raise ValueError('incomplete radial coverage: '+role)


def _radial_reference(cells, faces, field, horizon):
    t = Q(horizon)
    active = field == 'mode'
    decay = _interval(gmp.exp, _scale(DECAY, -t)) if active else ZERO
    integral = _mul(_add((1, 1), _scale(decay, -1)), _divide(Q(MODE), DECAY)) if active else ZERO
    initial = [_add(c['steady'], c['mode']) if active else c['steady'] for c in cells]
    end = [_add(c['steady'], _mul(c['mode'], decay)) for c in cells] if active else initial
    energies = {fid: _scale(_add(_scale(f['angle'], B*t), _mul(f['transient'], integral)), f['sign'])
                for fid, f in faces.items()}
    # Physical inner normal is −r. The cosine also changes sign at the outer sphere.
    totals = {role: _mul(_scale(PI, Q(1, 2)),
                         _add((sign*B*t,)*2, _mul(_scale(PI, Q(r, 30)), integral)))
              for role, sign, r in (('outer', 1, 100), ('inner', -1, 70))}
    return initial, end, energies, totals


def _mesh_summary(data):
    cells, faces, _, knots = data
    lines = list(map(_point, knots))
    gaps = {}
    for role, radius in (('inner', 70), ('outer', 100)):
        points = [f['centre'] for f in faces.values() if f['role'] == role]
        gaps[role] = max(float(sum(_radial_interpolation_errors(lines, p)))/(radius+math.hypot(*p))
                         for p in points)
    return dict(cells=len(cells), faces=len(faces), plates=len({c['plate_id'] for c in cells}),
                strict_kernel_points=sum('volume_centroid_m' in c for c in cells),
                min_volume_m3=float(min(_decode(c['volume_m3']) for c in cells)),
                intervals=[len(k)-1 for k in lines], max_radial_gap_at_face_centres_m=gaps)


def measurements(data, budget):
    cells, faces = data[:2]
    _polynomials(cells, faces)
    for field in ('affine', 'quadratic'):
        for dt in (2.**-22, 1/64, 1024.):
            yield _run(data, field, dt, 1, budget)
    _radial_cells(cells, faces)
    steady = _radial_reference(cells, faces, 'steady', 1/64)
    for trace in ('physical', 'facet', 'centroid'):
        yield _run(data, 'steady', 1/64, 1, budget, trace=trace, reference=steady)
    mode = _radial_reference(cells, faces, 'mode', 9.)
    for midpoint in (False, True):
        prev = None
        for steps in (1, 2, 4, 8):
            row = _run(data, 'mode', 9., steps, budget, midpoint=midpoint, reference=mode)
            if prev:
                row['observed_doubling'] = {
                    k: _rate((prev, row), prev[k]['rms'], row[k]['rms'], flux=k == 'flux')
                    for k in ('temperature', 'flux')}
            yield row
            prev = row


class CurvedHeat(unittest.TestCase):
    def test_coarse_affine(self):
        budget = WorkBudget(1 << 30)
        data = _geometry(_fixture(2, False, budget), None, budget)
        row = next(measurements(data, budget))
        self.assertFalse(_outside(row))
        self.assertEqual(row['attribution'], 'direct_hho_k2')

    def test_radial_orientation(self):
        budget = WorkBudget(1 << 30)
        cells, faces, _, _ = _geometry(_fixture(2, True, budget), None, budget)
        _polynomials(cells, faces)
        _radial_cells(cells, faces)
        _, _, actual, reference = _radial_reference(cells, faces, 'steady', 1.)
        for role in ('inner', 'outer'):
            power = ZERO
            for key, f in faces.items():
                if f['role'] == role:
                    power = _add(power, actual[key])
            self.assertLessEqual(power[0], reference[role][0])
            self.assertGreaterEqual(power[1], reference[role][1])


def _main():
    from atlas_tectonics._private.integration.heat import functionals_parallel
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split', action='store_true', help='Split the octant by 3x−4y=0.')
    parser.add_argument('--refine', type=Q, choices=tuple(map(Q, (25, 12.5, 10, 5, 2.5))),
                        help='One separately sized span on the fixed 25 m grid.')
    args = parser.parse_args()
    functionals_parallel.configure(workers=1)
    budget = WorkBudget(1 << 30)
    start = perf_counter()
    inputs = _fixture(4 if args.refine else 2, args.split, budget)
    data = _geometry(inputs, args.refine, budget)
    header = _mesh_summary(data)
    if header['plates'] != 1+int(args.split):
        raise ValueError('missing plate support')
    print(json.dumps(header), flush=True)
    outside = False
    for row in measurements(data, budget):
        print(json.dumps(dict(row, elapsed_s=perf_counter()-start,
                              peak_reserved_bytes=budget.peak_reserved_bytes)), flush=True)
        outside |= _outside(row)
    return int(outside)


if __name__ == '__main__':
    raise SystemExit(_main())
