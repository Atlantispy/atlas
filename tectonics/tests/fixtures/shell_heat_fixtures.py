"""Synthetic shell enclosures and directed cut-cell heat references."""
from fractions import Fraction as Q
from functools import lru_cache
from itertools import pairwise, product
import math
from types import SimpleNamespace

import gmpy2 as gmp

from atlas_tectonics._private.codecs import mesh_tables, partition_tables
from atlas_tectonics.integration.coupling.exterior_mesh import _face_normal
from atlas_tectonics.integration.geometry import differential_geometry as D
from atlas_tectonics.integration.geometry import differential_mesh as M
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import wall_measures as W
from atlas_tectonics.integration.geometry.wall_measures import _decode
from atlas_tectonics.integration.heat import mimetic_heat as MH
from atlas_tectonics.mechanics.pressure_midpoint_values import _add, _divide, _dyadic_outward, _mul, _scale, _sqrt


def bracket(fn):
    bounds = []
    for mode in (gmp.RoundDown, gmp.RoundUp):
        with gmp.context(precision=200, round=mode):
            bounds.append(Q(*map(int, fn().as_integer_ratio())))
    return tuple(bounds)


PI = bracket(gmp.const_pi)


def support(box, layer, constraints, signs, budget, *, duration=0, spin=0, index=(0, 0, 0)):
    """One synthetic component per support, without an interval store."""
    key = W._hash([list(index), list(signs)])
    component = dict(logical_cell_id=key, constraints=list(zip(constraints, signs, strict=True)),
                     partition_path=['inherited', 0, list(signs)], owner_ray_ids=[],
                     parent_cell_id=None, start_identity='same')
    row = dict(schema=partition_tables.SUPPORT, interval_id=None, kind='inherited',
               plate_id='fixture:'+str(signs), source_key=['patch', list(signs)], radial_layer=layer.record(),
               voxel=box.record(), voxel_index=list(index), exclusion_ids=[], exclusion_cells=[],
               material_angular_velocity_rad_s=D._store_vec((0, 0, spin)), constraints=constraints,
               components=[component], max_components=1, work_units=1, start_time_s=V._encoded(0),
               end_time_s=V._encoded(duration), duration_s=V._encoded(duration),
               coverage='synthetic', grid_id=W._hash('grid'), radial_band=0,
               chart=W._hash('chart'), source_chart_id=W._hash('chart'))
    if duration:
        row['interval_id'] = W._hash(row)
    else:
        row['current_geometry_id'] = W._hash('static')
    return D._issue(D.DifferentialSupport, row, budget), key


def plane(normal, spin=0):
    if spin:
        return dict(kind='rotated-normal', normal=D._store_vec(normal),
                    angular_velocity_rad_s=D._store_vec((0, 0, spin)))
    return dict(kind='fixed-plane', normal=D._store_vec(normal), offset=V._encoded(0))


def shell(lines, radii, normals, budget, *, spin=0, snapshot=False):
    layer = V.RadialLayer(*radii, budget=budget)
    constraints = {str(i): plane(normal, spin) for i, normal in enumerate(normals)}
    if snapshot:
        # The same turned planes, met at the start of a later interval.
        constraints = {name: dict(kind='snapshot-rotated', constraint=item, snapshot_offset_s=V._encoded(1),
                                  angular_velocity_rad_s=D._store_vec((0, 0, spin)))
                       for name, item in constraints.items()}
        spin = 0
    groups = list(product((-1, 1), repeat=len(normals)))
    supports, keys = [], {}
    for index in product(range(len(lines)-1), repeat=3):
        box = V.CartesianCell(tuple(lines[i] for i in index), tuple(lines[i+1] for i in index), budget=budget)
        for group in groups:
            record, key = support(box, layer, constraints, group, budget, index=index,
                                       duration=int(bool(spin)), spin=spin)
            supports.append(record)
            keys[key] = group, index
    return supports, keys


def initial(lines, supports, keys, width, budget, *, relative=None, leaves=256):
    # As in test_pose_rounding_width, supply only synthetic geometry, with no collar.
    header = dict(native_cells=[], funding_id=W._hash('fund'), collar_plan_id=None,
                  source={'fixture_only': True}, current_geometry_id=W._hash('static'),
                  network_id=W._hash('network'), start_time_s=V._encoded(0), grid_id=W._hash('grid'),
                  grid_lines=[D._store_vec(lines)]*3, grid_origin_m=D._store_vec((0, 0, 0)),
                  grid_basis=[D._store_vec(axis) for axis in V._IDENTITY],
                  support_ids=[s.support_id for s in supports], component_keys=list(keys),
                  component_registry={}, excluded_static_cells=[],
                  source_regions=[dict(radial_layer=s.record()['radial_layer']) for s in supports])
    partition = SimpleNamespace(supports=supports, record=lambda: header, partition_id=W._hash(header))
    bounds = D.enclose_initial_partition(partition, max_volume_error_m3=width, max_leaves=leaves,
                                         relative_error=relative, budget=budget)
    funding = SimpleNamespace(funding_id=header['funding_id'], _snapshot=SimpleNamespace(nbytes=64),
                              descriptor=lambda: dict(source=header['source'], cell_geometries=[]))
    return funding, bounds, supports


def mesh(inputs, width, span, budget):
    return M.build_differential_mesh(*inputs, endpoint='start', max_geometry_volume_error_m3=width,
                                     max_leaves=256, max_witness_refinements=1,
                                     max_thermal_span_m=span, budget=budget).record()


# SI. k and volumetric heat capacity are both one. Choose the mode and scales
# before solving. The mode contributes 1 K at the middle of the shell initially.
A, B, MODE = Q(893, 3), Q(700, 3), 85
DECAY = _scale(_mul(PI, PI), Q(1, 900))
ZERO = (Q(0), Q(0))
PHASE_SINE = _scale(_sqrt(Q(3), 200), Q(-1, 2))


def point(row):
    return tuple(map(_decode, row))


def mid(pair):
    return (pair[0]+pair[1])/2


def interval(fn, pair):
    # Monotone functions only. Convert the rational endpoint in the same direction.
    result = []
    for x, mode in zip(pair, (gmp.RoundDown, gmp.RoundUp), strict=True):
        with gmp.context(precision=200, round=mode):
            result.append(Q(*map(int, fn(gmp.mpfr(gmp.mpq(x))).as_integer_ratio())))
    return tuple(result)


def shell_fixture(n, split, budget):
    lines = [Q(i*100, n) for i in range(n+1)]
    supports, keys = shell(lines, (100, 0, 30), [(3, -4, 0)] if split else [], budget)
    return initial(lines, supports, keys, Q(10**6), budget)


def shell_geometry(inputs, span, budget):
    grid = mesh(inputs, Q(2*10**6), span, budget)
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
        vector = point(face['area_vector_m2'])
        centre = point(face['centroid_m'])
        ring = list(map(point, face['vertices_m']))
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


def affine(p):
    x, y, z = p
    return (x+2*y-z)/100


def quadratic(p):
    x, y, z = p
    return (2*(x*x-y*y)+x*y+y*z-2*x*z)/20000


def polynomials(cells, faces):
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
            moment += twice*(quadratic(total)+sum(map(quadratic, (a, b, c))))
        f['quadratic'] = moment/(24*norm2)
        f['affine'] = affine(f['centre'])
        f['plane'] = V._dot(vector, f['centre'])
        f['affine_power'] = -f['sign']*affine(vector)
        gradient = (4*x+y-2*z, -4*y+x+z, y-2*x)
        f['quadratic_power'] = -f['sign']*V._dot(gradient, vector)/20000
    for c in cells:
        centre = point(c.get('volume_centroid_m', c['centroid_m']))
        c['affine'] = 300+affine(centre)
        c['quadratic'] = 300+sum(s*faces[k]['plane']*faces[k]['quadratic']
                                   for k, s in c['faces'])/(5*_decode(c['volume_m3']))


def angular_triangle(a, b, c, radii):
    # Van Oosterom–Strackee. In this octant all scalar products are nonnegative.
    det = V._dot(a, V._cross(b, c))
    if not det:
        return ZERO
    denominator = _mul(_mul(radii[a], radii[b]), radii[c])
    for x, y, z in ((a, b, c), (b, c, a), (c, a, b)):
        denominator = _add(denominator, _scale(radii[x], V._dot(y, z)))
    return _scale(interval(gmp.atan, _divide(det, denominator)), 2)


def coefficients():
    # sin(10πs/3 − 7π/3)/s, s=r/100. Divide the negative derivative by s.
    # The n=1 term vanishes. n=0 is the solid angle term handled separately.
    c = _scale(PI, Q(10, 3))
    phase = PHASE_SINE, (Q(1, 2),)*2
    factor = (Q(1),)*2
    for n in range(1, 65):
        factor = _scale(_mul(factor, c), Q(1, n))
        if n > 1:
            yield _scale(_mul(factor, phase[n % 2]), (1-n)*(-1)**(n//2))


def edge_moments(a, b, ra, rb):
    # Mean s^p along a straight edge. Integrate the derivative of (t-u)s^p,
    # where u is the foot of the perpendicular in the unit edge parameter.
    diff = tuple(y-x for x, y in zip(a, b, strict=True))
    length2 = V._dot(diff, diff)
    length = _sqrt(length2, 200)
    u = -V._dot(a, diff)/length2
    d2 = V._dot(a, a)-u*u*length2
    ratio = _mul(length, _divide(Q(1), _add(ra, rb)))
    inv = _mul(interval(gmp.atanh, ratio), _divide(Q(2), length))
    values = [inv, (Q(1),)*2]
    pa = pb = (Q(1),)*2
    for p in range(1, 62):
        pa = _dyadic_outward(_mul(pa, ra), 1 << 200)
        pb = _dyadic_outward(_mul(pb, rb), 1 << 200)
        boundary = _add(_scale(pa, u), _scale(pb, 1-u))
        moment = _scale(_add(boundary, _scale(values[-2], p*d2)), Q(1, p+1))
        values.append(_dyadic_outward(moment, 1 << 200))
    return values


def radial_faces(faces):
    @lru_cache(maxsize=None)
    def radius(p):
        return _sqrt(V._dot(p, p), 200)

    @lru_cache(maxsize=256)
    def edge(a, b):
        return edge_moments(a, b, radius(a), radius(b))

    coeff = tuple(_dyadic_outward(pair, 1 << 200) for pair in coefficients())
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
            angle = _add(angle, angular_triangle(ring[0], b, c, radii))
        area = tuple(q/10000 for q in f['vector'])
        scaled_plane = f['plane']/10**6
        norm2 = V._dot(area, area)
        # Integrate the planar divergence of the projected position times s^p.
        # (p+2) mean(s^p) = edge sum + p d² mean(s^(p−2)).
        # At p=-1 the last term is −scaled_plane × solid angle / squared area.
        sums = [ZERO]*len(coeff)
        for a, b in pairwise(ring+[ring[0]]):
            weight = V._dot(V._cross(a, b), area)/norm2
            if weight:
                moments = edge(*sorted((a, b)))
                sums = [_add(t, _scale(m, weight)) for t, m in zip(sums, moments, strict=True)]
        means = [_add(sums[0], _scale(angle, -scaled_plane/norm2)), (Q(1),)*2]
        d2 = scaled_plane*scaled_plane/norm2
        for p, term in enumerate(sums[2:], 1):
            moment = _scale(_add(term, _scale(means[-2], p*d2)), Q(1, p+2))
            means.append(_dyadic_outward(moment, 1 << 200))
        value = (-tail, tail)
        for factor, moment in zip(coeff, means, strict=True):
            value = _add(value, _mul(factor, moment))
        transient = _add(_scale(value, scaled_plane), _mul(angle, PHASE_SINE))
        f.update(angle=angle, inverse=_scale(means[0], Q(1, 100)), transient=transient)
        if f['role'] in ('outer', 'inner'):
            f['physical'] = Q(300 if f['role'] == 'outer' else 301)
            f['facet'] = A+B*mid(f['inverse'])
            f['centroid'] = A+mid(_divide(B, _sqrt(V._dot(f['centre'], f['centre']), 200)))


def radial_cells(cells, faces):
    # div(x/r)=2/r. The mode solves −ΔT=λT, so its face powers
    # integrate to λ times its volume integral, including on cut cells.
    radial_faces(faces)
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


def radial_reference(cells, faces, field, horizon):
    t = Q(horizon)
    active = field == 'mode'
    decay = interval(gmp.exp, _scale(DECAY, -t)) if active else ZERO
    integral = _mul(_add((1, 1), _scale(decay, -1)), _divide(Q(MODE), DECAY)) if active else ZERO
    start_values = [_add(c['steady'], c['mode']) if active else c['steady'] for c in cells]
    end = [_add(c['steady'], _mul(c['mode'], decay)) for c in cells] if active else start_values
    energies = {fid: _scale(_add(_scale(f['angle'], B*t), _mul(f['transient'], integral)), f['sign'])
                for fid, f in faces.items()}
    # Physical inner normal is −r. The cosine also changes sign at the outer sphere.
    totals = {role: _mul(_scale(PI, Q(1, 2)),
                         _add((sign*B*t,)*2, _mul(_scale(PI, Q(r, 30)), integral)))
              for role, sign, r in (('outer', 1, 100), ('inner', -1, 70))}
    return start_values, end, energies, totals
