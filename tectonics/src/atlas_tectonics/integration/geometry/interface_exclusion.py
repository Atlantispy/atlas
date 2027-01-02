"""Exact zero-area certificates for positive-ray moving radial interfaces.

A face point is alpha*a(t)+beta*b(t), alpha,beta>=0. If an ACTUAL retained
homogeneous support halfspace has n(t).a(t)<=0 and n(t).b(t)<=0, with at least
one strict throughout 0<t<=T, its admitted face is at most a line. This proves
zero area, not zero material velocity, approximate incidence or a small sliver.
Two identically zero generator values do not prove exclusion.

After the rigid and joint proofs, coaxial phase shifts and deforming cuts
use rational harmonic bounds. A second-derivative envelope extends endpoint
bounds to the full interval. Unsupported cases retain ordinary enclosure.

The fixed voxel is an actual retained clip of the measured face too. A voxel
wall through the sphere centre is therefore admitted as one more homogeneous
halfspace; a wall with any nonzero offset is not. Two retained halfspaces may
also exclude jointly: if generator a starts EXACTLY in both planes, f1(a)<=0,
f2(b)<=0 and f1(a)f2(b)-f1(b)f2(a)>0 throughout 0<t<=T, then
alpha*f1(a)+beta*f1(b)>=0 and alpha*f2(a)+beta*f2(b)>=0 force alpha*beta=0, so
the admitted face lies on the two generator rays. Writing fi(a)=t*ui(t), the
determinant is t*(u1*f2(b)-f1(b)*u2); its bracket is bounded on the closed
interval with rational sine/cosine remainders, never sampled.

Exactly opposing homogeneous cuts instead force n(t).x=0. If at least one
interface generator has a constant nonzero dot product with that normal,
the interface plane is distinct from the retained plane at every instant.
Their intersection has at most one dimension, so its area and flux vanish.
This is an exact incidence proof, not rounding a small enclosure to zero.
SPDX-License-Identifier: AGPL-3.0-only
"""
from fractions import Fraction as Q

from atlas_shared.exact.accounting import work_bytes as _work_bytes
from . import volume as V, volume_overlap as O
from .cone_intervals import _cone_minus as _minus, _cone_product as _product


def _ray_path(ray, G):
    direction = G._load_vec(ray['direction'])
    omega = G._load_vec(ray['angular_velocity_rad_s'])
    history = G._history(ray.get('prior_rotations', ()))
    theta = tuple(sum((w[j]*dt for w, dt in history), Q(0)) for j in range(3))
    return direction, theta, omega, tuple(w for w, dt in history if dt)


def _generator_form(normal_path, ray_path, sign, duration):
    """Exact f(t)=sign*n(t).r(t) of one retained halfspace along one generator.

    Returns (d, None, rule) for an exactly constant value, (d, (A, N, |k|^2,
    |k|^2 T^2), None) for the Rodrigues form documented in ``_nonpositive``,
    or None where no exact coaxial form exists. The caller owns the work lease.
    """
    normal, theta_n, omega_n = normal_path
    ray, theta_r, omega_r, prior = ray_path
    vectors = (theta_n, omega_n, omega_r, *prior)
    axis = next((v for v in vectors if any(v)), (Q(0),)*3)
    if any(any(O._cross(axis, v)) for v in vectors):
        return None
    n = tuple(sign*q for q in normal)
    d = O._dot(n, ray)
    # An axial normal/ray is invariant under EVERY admitted rotation,
    # including unequal prior phases. Otherwise only identical phases
    # cancel; do not silently evaluate an unrotated starting dot product.
    if not any(axis) or not any(O._cross(axis, n)) or not any(O._cross(axis, ray)):
        return d, None, 'exact-axial-or-stationary-constant'
    if theta_n != theta_r:
        return None
    k = tuple(r-p for r, p in zip(omega_r, omega_n))
    kk = O._dot(k, k)
    if not kk:
        return d, None, 'exact-common-rotation-constant'
    angle_squared = kk*duration*duration
    if angle_squared > 1:
        return None
    return d, (d-O._dot(n, k)*O._dot(ray, k)/kk, O._dot(n, O._cross(k, ray)), kk, angle_squared), None


def _record_text(value):
    """A record of encoded text as nested tuples, one per distinct record, or None if it holds anything else."""
    kind = type(value)
    if kind is str:
        return value
    if kind is dict:
        items = (dict, *value, *map(_record_text, value.values()))
    elif kind is list:
        items = tuple(map(_record_text, value))
    else:
        return None
    return None if None in items else items


def _clone_cert(value):
    """Deep-clone nested certificate dicts and lists without sharing mutable buffers."""
    if type(value) is dict:
        return {k: _clone_cert(v) for k, v in value.items()}
    if type(value) is list:
        return [_clone_cert(v) for v in value]
    return value


def _replay_fixed_walls(wall_traces, arena, *, keep_values=None):
    last = len(wall_traces) - 1
    budget = V.select_budget(arena.resource)

    def replay_ray(entry):
        wb_ops, count, wb_coeffs = entry
        with budget.reserve(wb_ops, category='i03-physical-volume'):
            base, steps = (count, 0) if type(count) is int else count
            arena.work(base)
            if wb_coeffs is not None:
                with budget.reserve(wb_coeffs, category='i03-physical-volume'):
                    if steps:
                        for _ in range(steps):
                            arena.work(32)

    for index, wall in enumerate(wall_traces):
        reserve_size, ray_traces = wall[0], wall[1]
        wb_proof0 = wall[2] if len(wall) == 3 else None
        with arena.resource.reserve(reserve_size, category='interface-exclusion-paths'):
            if wb_proof0 is None:
                for entry in ray_traces:
                    replay_ray(entry)
                if keep_values is not None and index == last:
                    arena.keep(keep_values, 24)
            else:
                replay_ray(ray_traces[0])
                with budget.reserve(wb_proof0, category='i03-physical-volume'):
                    replay_ray(ray_traces[1])
                    if keep_values is not None and index == last:
                        arena.keep(keep_values, 24)


def _replay_radcap(wall_traces, arena, *, keep_values=None):
    last = len(wall_traces) - 1
    for index, (ray_steps, final_values) in enumerate(wall_traces):
        for values, work_count, moving_values in ray_steps:
            with V._work(values, arena.resource, pairs=8, convert_values=False):
                arena.work(work_count)
                if moving_values is not None:
                    with V._work(moving_values, arena.resource, pairs=16, convert_values=False):
                        arena.work(96)
        if final_values is not None:
            with V._work(final_values, arena.resource, pairs=16, convert_values=False):
                arena.work(128)
                if keep_values is not None and index == last:
                    arena.keep(keep_values, 64)


def _nonpositive(normal_path, ray_path, sign, duration, arena, table, *, trace=None):
    """Return ((strict, exact coefficients, rule) or None without a sign certificate, the _generator_form).

    ``table`` holds forms between calls. A stored form sits in a one-item tuple, because the form may be None.

    With k=omega_ray-omega_normal, x=|k|t and equal prior phases, Rodrigues
    gives f(t)=d+A(cos(x)-1)+(N/|k|)sin(x), where
      d=n.r, A=d-(n.k)(r.k)/|k|^2, N=n.(k cross r).
    For 0<x<=1, cos(x)-1<0 and sin(x)>0. No transcendental value or rounded
    endpoint is needed. For an opposing cosine coefficient, sin(x)<=x and
    cos(x)>=1-x^2/2 give a closed strict derivative upper bound. The alternate
    negative value envelope uses only
    1-cos(x)<=x^2/2 and sin(x)<=x. Its strict upper bound is closed in time.
    """
    normal, theta_n, omega_n = normal_path
    ray, theta_r, omega_r, prior = ray_path
    operands = (*normal, *theta_n, *omega_n, *ray, *theta_r, *omega_r,
                *(q for w in prior for q in w), duration)
    work_count = 128+16*len(prior)
    wb_ops = wb_coeffs = None
    budget = V.select_budget(arena.resource)
    try:
        wb_ops = _work_bytes(sum(V._bits(v) for v in operands), len(operands))
        with budget.reserve(wb_ops, category='i03-physical-volume'):
            arena.work(work_count)
            key = normal_path, ray_path, sign, duration
            held = table.get('ie_form', key)
            if held is None:
                held = _generator_form(normal_path, ray_path, sign, duration),
                table.put('ie_form', key, held)
            form, = held
            if form is None:
                return None, form
            d, moving, rule = form
            if moving is None:
                return (d < 0, (d,), rule) if d <= 0 else None, form
            if d > 0:
                return None, form
            A, N, kk, angle_squared = moving
            coefficients = (d, A, N, kk, duration, angle_squared)
            wb_coeffs = _work_bytes(sum(V._bits(q) for q in coefficients), 6)
            with budget.reserve(wb_coeffs, category='i03-physical-volume'):
                if A >= 0 and N <= 0:
                    return (d < 0 or A > 0 or N < 0, coefficients,
                            'exact-Rodrigues-same-sign-departure'), form
                if N <= 0:
                    derivative_upper = max(-A, Q(0))*kk*duration+N*(1-angle_squared/2)
                    if derivative_upper < 0:
                        return (True, (*coefficients, derivative_upper),
                                'strict-negative-Rodrigues-derivative'), form
                upper = d+max(-A, Q(0))*angle_squared/2+max(N, Q(0))*duration
                if upper < 0:
                    return (True, (*coefficients, upper), 'strict-negative-Rodrigues-envelope'), form
        return None, form
    finally:
        if trace is not None and wb_ops is not None:
            trace.append((wb_ops, work_count, wb_coeffs))


def _departure_bounds(d, moving, duration):
    """Closed bounds on 0<=t<=T of f and u, where f(t)=d+t*u(t) exactly.

    f=d-A|k|^2 t^2 g/2+N t s with s=sin(x)/x in [1-x^2/6,1] and
    g=2(1-cos(x))/x^2 in [0,1], x^2=|k|^2 t^2<=|k|^2 T^2<=1, so
    u=N s-A|k|^2 t g/2 and t g ranges within [0,T]. Interval products only
    widen these exact enclosures.
    """
    if moving is None:
        return (d, d), (Q(0), Q(0))
    A, N, kk, angle_squared = moving
    time = Q(0), duration
    sine = _product((N, N), (1-angle_squared/6, Q(1)))
    cosine = _product((A*kk/2,)*2, time)
    u = sine[0]-cosine[1], sine[1]-cosine[0]
    departure = _product(time, u)
    return (d+departure[0], d+departure[1]), u


def _pair_exclusion(first, second, shared, duration, arena):
    """Joint exclusion by two halfspaces sharing one exactly incident generator.

    ``first``/``second`` hold each halfspace's two generator forms. Returns the
    certified (u1 upper, f2(other) upper, bracket lower) or None. A generator
    that starts merely near either plane declines here.
    """
    forms = first[shared], first[1-shared], second[shared], second[1-shared]
    operands = tuple(q for d, moving, _ in forms for q in (d, *(moving or ())))
    with V._work((*operands, duration), arena.resource, pairs=16, convert_values=False):
        arena.work(96)
        if first[shared][0] or second[shared][0]:
            return None
        (_, u1), (f1, _), (_, u2), (f2, _) = (_departure_bounds(d, moving, duration)
                                              for d, moving, _ in forms)
        if u1[1] > 0 or f2[1] > 0:
            return None
        lower = _product(u1, f2)[0]-_product(f1, u2)[1]
        return (u1[1], f2[1], lower) if lower > 0 else None


def _opposite_exclusion(halfspaces, founds, paths, duration, arena):
    """Prove lower-dimensional contact from actual opposing physical cuts.

    Canonical normals identify only exactly proportional cuts with identical
    rigid paths. A negative signed scale makes their inequalities an equality.
    The generator witness must be CONSTANT and nonzero throughout the interval;
    initial non-incidence alone is insufficient. Unsupported paths decline.
    """
    from atlas_tectonics.integration.coupling.regional_inventory import _width
    with arena.resource.reserve(8192+64*_width(halfspaces),
                                category='interface-opposite-paths'):
        seen = {}
        for row, found in zip(halfspaces, founds, strict=True):
            name, sign, plane, wall = row
            normal, theta, omega = plane
            operands = tuple(q for vector in plane for q in vector)
            with V._work(operands, arena.resource, pairs=8, convert_values=False):
                arena.work(64)
                pivot = next(q for q in normal if q)
                key = (tuple(q/pivot for q in normal), theta, omega)
                signed_pivot = sign*pivot
                previous = seen.get(key)
                if previous is None:
                    seen[key] = (row, found, signed_pivot)
                    continue
                first, first_found, first_pivot = previous
                if (signed_pivot > 0) == (first_pivot > 0):
                    continue
                scale = signed_pivot/first_pivot
            for generator, path in enumerate(paths):
                ray, phase, velocity, prior = path
                values = (*(q for vector in first[2] for q in vector),
                          *ray, *phase, *velocity,
                          *(q for vector in prior for q in vector), duration, scale)
                with V._work(values, arena.resource, pairs=8, convert_values=False):
                    arena.work(128+16*len(prior))
                    form = first_found[generator]
                    if form is None or form[1] is not None or not form[0]:
                        continue
                    constant, _, rule = form
                    arena.keep((*values, constant), 32)
                    return dict(method='exact-opposite-halfspaces-transverse-generator',
                        constraint_names=[first[0], name],
                        halfspace_signs=[first[1], sign],
                        fixed_voxel_walls=[first[3], wall],
                        transverse_generator=generator, generator_rule=rule,
                        normal_scale=V._encoded(scale), constant_dot=V._encoded(constant),
                        duration_s=V._encoded(duration),
                        open_interval='0 <= t <= duration',
                        area_rule='opposing actual cuts force a plane distinct from the interface plane; intersection is at most a line')
    return None


def _ratio(x, positive):
    """Outward interval division for a strictly positive denominator."""
    return (x[0] / (positive[0] if x[0] < 0 else positive[1]),
            x[1] / (positive[1] if x[1] < 0 else positive[0]))


def annular_sector_plane_bounds(h, ha, hb, la, lb, c, Ri, Ro):
    """Bound h.x over a positive two-ray cone clipped to radii Ri..Ro.

    ha and hb bound wall projections, la and lb bound invariant ray lengths
    and c bounds the cosine between the generators over the full interval.
    """
    from atlas_tectonics.mechanics.pressure_midpoint_values import _sqrt

    if c[0] <= -1 or min(la[0], lb[0]) <= 0 or not 0 <= Ri <= Ro or Ro <= 0:
        return None
    ya, yb = _ratio(ha, la), _ratio(hb, lb)

    def minimum(a, b):
        low = min(a[0], b[0])
        # An interior negative minimum requires both coefficients of
        # the projected normal in the generator basis to be negative.
        if (low >= 0 or _minus(a, _product(c, b))[0] >= 0
                or _minus(b, _product(c, a))[0] >= 0):
            return low
        # Normalising the chord divides by at least sqrt((1+cos)/2).
        chord = _sqrt((1 + c[0]) / 2)[0]
        return max(-_sqrt(O._dot(h, h))[1], low / chord)

    lo = minimum(ya, yb)
    hi = -minimum((-ya[1], -ya[0]), (-yb[1], -yb[0]))
    return (Ri if lo >= 0 else Ro) * lo, (Ro if hi >= 0 else Ri) * hi


def offset_wall_zero_area(a0, b0, layer, cell, ia, ib, duration, arena, planes):
    """One actual voxel wall can exclude the whole sector, even with further cuts."""
    from atlas_tectonics.integration.coupling.regional_inventory import _width
    from atlas_tectonics.mechanics.pressure_midpoint_values import _sqrt
    from . import differential_geometry as G

    geometry = (*layer._geometry(), *cell._geometry())
    rays = (a0, b0, ia, ib)
    with arena.resource.reserve(4096 + 32 * (_width(geometry) + _width(rays)),
                                category='interface-offset-wall-paths'):
        operands = (*geometry, *a0, *b0, *(q for box in (ia, ib) for pair in box for q in pair))
        with V._work(operands, arena.resource, pairs=16, convert_values=False):
            arena.work(128)
            inner, outer = layer.bottom_radius_m, layer.top_radius_m
            outer2 = outer * outer
            c = None
            for index, plane in enumerate(planes):
                h, d = plane[:3], plane[3]
                if d >= 0 and d*d >= outer2 * O._dot(h, h):
                    continue
                if c is None:
                    arena.work(128)
                    la, lb = _sqrt(O._dot(a0, a0)), _sqrt(O._dot(b0, b0))
                    if not la[0] or not lb[0]:
                        return None
                    ab = _ratio(G._dot_bounds(ia, ib), (la[0]*lb[0], la[1]*lb[1]))
                    c = max(Q(-1), ab[0]), min(Q(1), ab[1])
                    if c[0] <= -1:
                        return None
                arena.work(128)
                wall = tuple((q, q) for q in h)
                ha, hb = G._dot_bounds(wall, ia), G._dot_bounds(wall, ib)
                sector = annular_sector_plane_bounds(h, ha, hb, la, lb, c, inner, outer)
                if sector is not None and sector[0] > d:
                    arena.keep((*h, d, sector[0], *ha, *hb, inner, outer, duration), 48)
                    return dict(method='exact-offset-voxel-wall-annular-exclusion',
                        voxel_plane_index=index, outward_normal=list(map(V._encoded, h)),
                        wall_limit=V._encoded(d), fast_path=False, sector_lower_bound=V._encoded(sector[0]),
                        ray_dot_bounds=[list(map(V._encoded, pair)) for pair in (ha, hb)],
                        inner_radius_m=V._encoded(inner), top_radius_m=V._encoded(outer),
                        duration_s=V._encoded(duration), open_interval='0 <= t <= duration',
                        area_rule='entire annular sector strictly outside an actual voxel wall')
    return None


def radial_cap_zero_area(constraint, layer, cell, duration, arena, *, planes=None):
    """Prove a voxel-capped positive ray cone lies inside the hollow core.

    For an ACTUAL wall h.x<=d, d>=0, require closed positive lower bounds
    0<l_i<=h.r_i(t) for the WHOLE interval. Then alpha*l_0+beta*l_1<=d for
    every clipped x=alpha*r_0+beta*r_1, alpha,beta>=0. It belongs to the
    convex hull of 0, d*r_0/l_0 and d*r_1/l_1 at every instant. Convexity of
    squared norm gives |x|^2<=d^2*max(|r_i|^2/l_i^2). Rotations preserve
    |r_i| exactly. Constant projections are a special case; varying coaxial
    projections use the existing rational Rodrigues remainder bounds.
    A STRICT bound below the shell's inner radius proves empty intersection.
    Tangency, nonpositive lower bounds and unsupported paths retain enclosure.
    """
    from . import differential_geometry as G
    from atlas_tectonics.integration.coupling.regional_inventory import _width
    if constraint.get('kind') != 'moving-ray-edge' or duration <= 0:
        return None
    rays = constraint['rays']
    if len(rays) != 2:
        return None
    layer_geom, cell_geom = layer._geometry(), cell._geometry()
    geometry = (*layer_geom, *cell_geom)
    with arena.resource.reserve(8192+64*(_width(rays)+_width(geometry)),
                                category='interface-radial-cap-paths'):
        paths = tuple(_ray_path(ray, G) for ray in rays)
        zero = (Q(0),)*3
        with V._work(geometry, arena.resource, pairs=16, convert_values=False):
            arena.work(256)
            inner = layer.bottom_radius_m
            if inner <= 0:
                return None
            inner_squared = inner*inner
            if planes is None:
                planes = O._box_planes(cell)
        radcap_key = None
        if type(duration) is Q and all(type(q) is Q for q in geometry):
            radcap_key = ((G._ray_key(rays[0]), G._ray_key(rays[1])), layer_geom, cell_geom, duration)
            hit = G._ROTATION_TABLE.get('ie_radcap', radcap_key)
            if hit is not None:
                if hit[0] == 'cert':
                    _, wall_traces, keep_values, cert = hit
                    _replay_radcap(wall_traces, arena, keep_values=keep_values)
                    return _clone_cert(cert)
                _, wall_traces = hit
                _replay_radcap(wall_traces, arena)
                return None
        wall_traces = []
        for index, wall in enumerate(planes):
            normal, limit = tuple(Q(q) for q in wall[:3]), Q(wall[3])
            if limit < 0:
                continue
            forms = []
            ray_steps = []
            for path in paths:
                ray, phase, velocity, prior = path
                values = (*normal, limit, *ray, *phase, *velocity,
                          *(q for vector in prior for q in vector), duration)
                work_count = 128+16*len(prior)
                moving_values = None
                broke = False
                with V._work(values, arena.resource, pairs=8, convert_values=False):
                    arena.work(work_count)
                    form = _generator_form((normal, zero, zero), path, 1, duration)
                    if form is None:
                        broke = True
                    else:
                        start, moving, _ = form
                        if moving is None:
                            bounds = start, start
                        else:
                            moving_values = (start, *moving, duration)
                            with V._work(moving_values, arena.resource, pairs=16, convert_values=False):
                                arena.work(96)
                                bounds, _ = _departure_bounds(start, moving, duration)
                        if bounds[0] <= 0:
                            broke = True
                        else:
                            forms.append((form, bounds))
                ray_steps.append((values, work_count, moving_values))
                if broke:
                    break
            if len(forms) != 2:
                wall_traces.append((tuple(ray_steps), None))
                continue
            lower_bounds = tuple(bounds[0] for _, bounds in forms)
            coefficients = tuple(q for (start, moving, _), bounds in forms
                                 for q in (start, *(moving or ()), *bounds))
            values = (*normal, limit, inner_squared, *coefficients,
                      *(q for path in paths for q in path[0]))
            wall_traces.append((tuple(ray_steps), values))
            with V._work(values, arena.resource, pairs=16, convert_values=False):
                arena.work(128)
                norms_squared = tuple(O._dot(path[0], path[0]) for path in paths)
                upper = limit*limit*max(norm/(lower*lower)
                    for norm, lower in zip(norms_squared, lower_bounds, strict=True))
                if upper >= inner_squared:
                    continue
                keep_values = (*values, *norms_squared, upper)
                arena.keep(keep_values, 64)
                result = dict(method='exact-voxel-cap-inside-inner-radius',
                    voxel_plane_index=index,
                    outward_normal=list(map(V._encoded, normal)), wall_limit=V._encoded(limit),
                    generator_constants=[V._encoded(start) if moving is None else None
                                         for (start, moving, _), _ in forms],
                    generator_projection_bounds=[list(map(V._encoded, bounds)) for _, bounds in forms],
                    generator_rodrigues=[None if moving is None else list(map(V._encoded, moving))
                                         for (_, moving, _), _ in forms],
                    generator_norms_squared=list(map(V._encoded, norms_squared)),
                    generator_rules=[rule if moving is None else 'exact-Rodrigues-whole-interval-lower-bound'
                                     for (_, moving, rule), _ in forms],
                    radius_upper_squared=V._encoded(upper), inner_radius_squared=V._encoded(inner_squared),
                    duration_s=V._encoded(duration), open_interval='0 <= t <= duration',
                    area_rule='the actual voxel-capped positive ray cone lies strictly inside the shell hollow core')
                if radcap_key is not None:
                    G._ROTATION_TABLE.put('ie_radcap', radcap_key,
                                          ('cert', tuple(wall_traces), keep_values, _clone_cert(result)))
                return result
        if radcap_key is not None:
            G._ROTATION_TABLE.put('ie_radcap', radcap_key, ('miss', tuple(wall_traces)))
    return None


COAXIAL_MAX_TERMS = 64
COAXIAL_MAX_Q = (2*COAXIAL_MAX_TERMS + 1)*(2*COAXIAL_MAX_TERMS + 2)


def _coaxial_axis(vectors, raw=None):
    """Return the first nonzero axis, None for rest, False for a tilt."""
    if raw is None:
        raw = next((v for v in vectors if any(v)), None)
    if raw is not None and any(any(O._cross(raw, v)) for v in vectors):
        return False
    return raw


def _coaxial_cut_from_key(node):
    layers = []
    while node[0] == 2:
        layers.append(node[1:3])
        node = node[3]
    if node[0] != 3 or len(node[1]) != 2:
        return None
    vectors, rays = [], []
    for direction, omega, history in node[1]:
        theta = tuple(sum((w[j]*dt for w, dt in history), Q(0)) for j in range(3))
        vectors.extend(w for w, dt in history if dt)
        vectors.append(omega)
        rays.append((direction, theta, omega))
    for offset, carrier in reversed(layers):
        rays = [(d, tuple(a + offset*b for a, b in zip(th, om, strict=True)), carrier)
                for d, th, om in rays]
        vectors.append(carrier)
    raw = _coaxial_axis(vectors)
    return None if raw is False else (tuple(rays), tuple(vectors), raw)


def _coaxial_k_bound(q):
    if not q:
        return 0
    n, d = q.numerator, q.denominator
    if n*10000 <= d:
        return 5
    if n*100 <= d:
        return 8
    return 14 if n <= d else COAXIAL_MAX_TERMS


def _coaxial_trig_bounds(q, arena):
    """Bracket cos(sqrt(q)) and sinc(sqrt(q)) with the first omitted term."""
    one = Q(1)
    if not q:
        return (one, one), (one, one), 0
    threshold = Q(1, 10**24)
    cosine = sinc = Q(0)
    term = one
    for k in range(COAXIAL_MAX_TERMS + 1):
        arena.work(32)
        odd = 2*k + 1
        divisor = odd*(odd + 1)
        signed = -term if k % 2 else term
        next_cos, next_sinc = cosine + signed, sinc + signed/odd
        if q < divisor and (term <= threshold or k == COAXIAL_MAX_TERMS):
            if k % 2:
                cosine, next_cos = next_cos, cosine
                sinc, next_sinc = next_sinc, sinc
            return (max(-one, cosine), min(one, next_cos)), (max(-one, sinc), min(one, next_sinc)), k+1
        cosine, sinc = next_cos, next_sinc
        term = term*q/divisor


def _coaxial_generator_nonpositive(cut, rigid, sign, path, duration, arena, trace, projections):
    direction, theta, omega, prior = path
    cut_values, raw, operand, cut_bits = cut
    operands = (*direction, *theta, *omega, *(q for w in prior for q in w), duration)
    base = 128 + 16*len(prior) if rigid else 192 + 16*(len(operand[1]) + len(prior))
    wb_ops = _work_bytes(cut_bits + sum(V._bits(v) for v in operands), len(cut_values) + len(operands))
    budget = V.select_budget(arena.resource)
    steps, wb_live = 0, None
    try:
        with budget.reserve(wb_ops, category='i03-physical-volume'):
            arena.work(base)
            axis0 = _coaxial_axis((theta, omega, *prior), raw)
            if not axis0:
                return None
            if projections and (raw is not None or not any(O._cross(projections[1], axis0))):
                pivot, axis, aa, data = projections
            else:
                pivot = max(range(3), key=lambda i: abs(axis0[i]))
                axis = tuple(q/axis0[pivot] for q in axis0)
                aa = O._dot(axis, axis)
                if rigid:
                    n = tuple(sign*q for q in operand[0])
                    data = n, O._dot(n, axis)/aa
                else:
                    data = tuple((v, th[pivot], om[pivot], O._dot(v, axis), O._cross(axis, v))
                                 for v, th, om in operand[0])
                projections[:] = pivot, axis, aa, data
            terms = []
            c0 = Q(0)

            def add(c, s, alpha, beta):
                nonlocal c0
                if not alpha and not beta:
                    c0 += c
                elif c or s:
                    terms.append((c, s, alpha, beta))

            if rigid:
                n, projection = data
                c0 = projection*O._dot(direction, axis)
                add(O._dot(n, direction)-c0, O._dot(n, O._cross(axis, direction)),
                    theta[pivot]-operand[1][pivot], omega[pivot]-operand[2][pivot])
            else:
                # Each cyclic determinant term has exactly one axial component.
                u, v = data
                g = direction, theta[pivot], omega[pivot], O._dot(direction, axis), O._cross(axis, direction)
                for w, x, y in ((u, v, g), (v, g, u), (g, u, v)):
                    if w[3]:
                        factor = sign*w[3]
                        add(factor*O._dot(x[4], y[0])/aa, factor*(O._dot(x[0], y[0])-x[3]*y[3]/aa),
                            y[1]-x[1], y[2]-x[2])
            if not terms:
                return (c0 < 0, (c0,), 'exact-coaxial-constant') if c0 <= 0 else None

            start, moving = [], []
            for c, s, alpha, beta in terms:
                start.append((c, s*alpha, alpha*alpha*aa))
                if beta:
                    end = alpha + beta*duration
                    moving.append((c, s*end, end*end*aa))
            qs = tuple(row[2] for row in (*start, *moving))
            if any(q >= COAXIAL_MAX_Q for q in qs):
                return None
            scalars = (c0, aa, duration, *(x for term in terms for x in term))
            # accounting.rational_bits combines numerator and denominator widths.
            # work_bytes reserves 128 bytes per proxy bit plus base and operand charges.
            peak = sum(_coaxial_k_bound(q)*(V._bits(q)+14) for q in qs)
            wb_live = _work_bytes(sum(V._bits(v) for v in scalars)+peak, len(scalars)+4*len(qs)+8)
            with budget.reserve(wb_live, category='i03-physical-volume'):
                def upper(c, s, q):
                    nonlocal steps
                    cos_iv, sinc_iv, count = _coaxial_trig_bounds(q, arena)
                    steps += count
                    return c*cos_iv[c >= 0] + s*sinc_iv[s >= 0]

                stationary, upper_0 = c0, c0
                for row, term in zip(start, terms, strict=True):
                    value = upper(*row)
                    upper_0 += value
                    if not term[3]:
                        stationary += value
                if upper_0 >= 0:
                    return None
                if moving:
                    upper_t = sum((upper(*row) for row in moving), stationary)
                    norm_upper = (1+aa)/2
                    m2 = sum(beta*beta*(aa*abs(c)+norm_upper*abs(s)) for c, s, _, beta in terms if beta)
                else:
                    upper_t, m2 = upper_0, Q(0)
                top = max(upper_0, upper_t) + duration*duration*m2/8
                if top < 0:
                    return True, (c0, m2, upper_0, upper_t, top), 'strict-negative-coaxial-concavity'
                return None
    finally:
        trace.append((wb_ops, (base, steps), wb_live))


def _coaxial_exclusion(candidate, constraints, paths, duration, arena, G, can_cache_dur):
    name, sign, reserve_size, rigid = candidate
    table = G._ROTATION_TABLE
    record = constraints[name]
    key = _record_text(record)
    coax_key = None
    if key is not None and can_cache_dur and type(sign) is int:
        lit_key = key, sign, paths, duration
        coax_key = ('coaxial', *lit_key)
        hit = table.get('ie_lit', coax_key)
        if hit is not None:
            if hit[0] == 'miss':
                _replay_fixed_walls(hit[1], arena)
                return None
            _replay_fixed_walls(hit[1], arena, keep_values=hit[2])
            result = _clone_cert(hit[3])
            result['constraint_name'] = name
            return result

    with arena.resource.reserve(reserve_size, category='interface-exclusion-paths'):
        literal = None if coax_key is None else table.get('ie_lit', lit_key)
        if rigid:
            operand = literal[2] if literal is not None else G._rigid_plane_path(record)
            raw = next((v for v in operand[1:] if any(v)), None)  # Already coaxial in _rigid_plane_path.
            values = tuple(q for row in operand for q in row)
            method = 'exact-coaxial-phase-shifted-exclusion'
        else:
            operand = literal[2] if literal is not None else _coaxial_cut_from_key(G._constraint_key(record))
            rays, vectors, raw = operand
            values = (*(q for ray in rays for row in ray for q in row), *(q for row in vectors for q in row))
            method = 'exact-coaxial-two-ray-exclusion'
        cut = values, raw, operand, sum(V._bits(v) for v in values)
        traces, projections = [], []
        first = _coaxial_generator_nonpositive(cut, rigid, sign, paths[0], duration, arena, traces, projections)
        wb_proof0 = None
        if first is not None:
            wb_proof0 = V._keep_bytes(first[1], 8)
            with V.select_budget(arena.resource).reserve(wb_proof0, category='i03-physical-volume'):
                second = _coaxial_generator_nonpositive(cut, rigid, sign, paths[1], duration, arena, traces, projections)
                if second is not None and (first[0] or second[0]):
                    values = (*values, *first[1], *second[1])
                    arena.keep(values, 24)
                    result = dict(method=method, constraint_name=name, halfspace_sign=sign,
                        open_interval='0 <= t <= duration', duration_s=V._encoded(duration),
                        generator_proofs=[dict(strict=p[0], rule=p[2], coefficients=list(map(V._encoded, p[1])))
                                          for p in (first, second)],
                        area_rule='nonnegative ray cone meets this actual halfspace in at most a line')
                    if coax_key is not None:
                        table.put('ie_lit', coax_key, ('cert', ((reserve_size, tuple(traces), wb_proof0),),
                                                      values, _clone_cert(result)))
                    return result
                del first, second
        if coax_key is not None:
            table.put('ie_lit', coax_key, ('miss', ((reserve_size, tuple(traces), wb_proof0),)))
        return None


def zero_area(constraint, constraints, literals, duration, arena, *, fixed=()):
    """Certify actual cutting halfspaces; None never authorises zero flux.

    Inputs are the already-issued interface and retained clipping literals.
    ``fixed`` names the measured voxel's walls through the sphere centre as
    (label, inward normal); they clip the same face and move with nothing.
    No material identifier, face name, requested width or measured outcome is
    used to choose a sign. The proof remains valid after any further box,
    radial or neighbour clipping, so no surrogate face area is substituted.
    """
    from . import differential_geometry as G
    from atlas_tectonics.integration.coupling.regional_inventory import _width
    if constraint.get('kind') != 'moving-ray-edge' or duration <= 0:
        return None
    rays = constraint['rays']
    if len(rays) != 2:
        return None
    # Input widths are inspected without serialising/copying the records.
    # This scoped lease covers decoded paths and rational products before
    # actual-operand _work checks. Planes and forms are kept between calls, and every call books in full.
    with arena.resource.reserve(8192+32*_width(rays), category='interface-exclusion-paths'):
        paths = tuple(_ray_path(ray, G) for ray in rays)
        table = G._ROTATION_TABLE
        can_cache_dur = type(duration) is Q
        halfspaces, founds = [], []    # each retained cut, and its forms along both generators
        zero = (Q(0),)*3
        coaxial_candidates = []
        for name, sign in literals:
            cut = constraints[name]
            key = _record_text(cut)
            lit_key = (key, sign, paths, duration) if key is not None and can_cache_dur and type(sign) is int else None
            hit = None if lit_key is None else table.get('ie_lit', lit_key)
            if hit is not None:
                kind, wall_traces = hit[0], hit[1]
                if kind == 'cert':
                    _replay_fixed_walls(wall_traces, arena, keep_values=hit[2])
                    result = _clone_cert(hit[3])
                    result['constraint_name'] = name
                    return result
                _replay_fixed_walls(wall_traces, arena)
                if kind == 'miss':
                    halfspaces.append((name, sign, hit[2], False))
                    founds.append(hit[3])
                    if None in hit[3]:
                        coaxial_candidates.append((name, sign, wall_traces[0][0], True))
                elif hit[2] is not None:
                    coaxial_candidates.append((name, sign, wall_traces[0][0], False))
                del hit
                continue
            held = None if key is None else table.get('ie_plane', key)
            width = _width(cut) if held is None else held[0]
            reserve_size = 8192+32*width
            ray_traces = []
            with arena.resource.reserve(reserve_size, category='interface-exclusion-paths'):
                if held is None:
                    decomp = None
                    if cut.get('kind') in ('moving-ray-edge', 'snapshot-rotated'):
                        decoded = G._constraint_key(cut)
                        plane = G._rigid_plane_path(None, decoded_key=decoded)
                        if plane is None:
                            decomp = _coaxial_cut_from_key(decoded)
                        del decoded
                    else:
                        plane = G._rigid_plane_path(cut)
                    if key is not None:
                        table.put('ie_plane', key, (width, plane, decomp))
                else:
                    _, plane, decomp = held
                    del held
                if plane is None or not any(plane[0]):
                    if lit_key is not None:
                        table.put('ie_lit', lit_key, ('skip', ((reserve_size, ()),), decomp))
                    if decomp is not None:
                        coaxial_candidates.append((name, sign, reserve_size, False))
                    del decomp
                    continue
                proofs, forms = zip(*(_nonpositive(plane, ray, sign, duration, arena, table,
                                                   trace=ray_traces if lit_key is not None else None)
                                      for ray in paths), strict=True)
                wall_traces = ((reserve_size, tuple(ray_traces)),)
                if any(p is None for p in proofs) or not any(p[0] for p in proofs):
                    if lit_key is not None:
                        table.put('ie_lit', lit_key, ('miss', wall_traces, plane, forms))
                    halfspaces.append((name, sign, plane, False))
                    founds.append(forms)
                    if None in forms:
                        coaxial_candidates.append((name, sign, reserve_size, True))
                    continue
                values = (*(q for row in plane for q in row),
                          *(q for p in proofs for q in p[1]))
                arena.keep(values, 24)
                result = dict(method='exact-coaxial-halfspace-generator-exclusion',
                    constraint_name=name, halfspace_sign=sign,
                    open_interval='0 < t <= duration; t=0 has zero time measure',
                    duration_s=V._encoded(duration),
                    generator_proofs=[dict(strict=p[0], rule=p[2],
                        coefficients=list(map(V._encoded, p[1]))) for p in proofs],
                    area_rule='nonnegative ray cone meets this actual halfspace in at most a line')
                if lit_key is not None:
                    table.put('ie_lit', lit_key, ('cert', wall_traces, values, _clone_cert(result)))
                return result
        key = lit_key = None
        fixed = tuple(fixed)
        if fixed:
            ie_key = None
            if (type(duration) is Q and all(
                    type(normal) in (tuple, list) and len(normal) == 3 and all(type(q) is Q for q in normal)
                    for _, normal in fixed)):
                ie_key = ((G._ray_key(rays[0]), G._ray_key(rays[1])),
                          tuple((label, tuple(normal)) for label, normal in fixed),
                          duration)
                hit = G._ROTATION_TABLE.get('ie_fixed', ie_key)
                if hit is not None:
                    if hit[0] == 'cert':
                        _, wall_traces, keep_values, cert = hit
                        _replay_fixed_walls(wall_traces, arena, keep_values=keep_values)
                        return _clone_cert(cert)
                    _, wall_traces, fixed_halfspaces, fixed_founds = hit
                    _replay_fixed_walls(wall_traces, arena)
                    halfspaces.extend(fixed_halfspaces)
                    founds.extend(fixed_founds)
                    fixed = ()
            fixed = tuple(fixed)
        if fixed:
                wall_traces = []
                fixed_halfspaces, fixed_founds = [], []
                for label, normal in fixed:
                    plane = (tuple(normal), zero, zero)
                    reserve_size = 8192+32*_width(plane)
                    ray_traces = []
                    with arena.resource.reserve(reserve_size, category='interface-exclusion-paths'):
                        if not any(plane[0]):
                            wall_traces.append((reserve_size, ()))
                            continue
                        proofs, forms = zip(*(_nonpositive(plane, ray, 1, duration, arena, table, trace=ray_traces)
                                              for ray in paths), strict=True)
                        wall_traces.append((reserve_size, tuple(ray_traces)))
                        if any(p is None for p in proofs) or not any(p[0] for p in proofs):
                            fixed_halfspaces.append((label, 1, plane, True))
                            fixed_founds.append(forms)
                            continue
                        values = (*(q for row in plane for q in row),
                                  *(q for p in proofs for q in p[1]))
                        arena.keep(values, 24)
                        result = dict(method='exact-coaxial-halfspace-generator-exclusion',
                            constraint_name=label, halfspace_sign=1,
                            open_interval='0 < t <= duration; t=0 has zero time measure',
                            duration_s=V._encoded(duration),
                            generator_proofs=[dict(strict=p[0], rule=p[2],
                                coefficients=list(map(V._encoded, p[1]))) for p in proofs],
                            area_rule='nonnegative ray cone meets this actual halfspace in at most a line',
                            halfspace_kind='fixed-voxel-wall-through-sphere-centre',
                            fixed_inward_normal=list(map(V._encoded, plane[0])))
                        if ie_key is not None:
                            G._ROTATION_TABLE.put('ie_fixed', ie_key,
                                                  ('cert', tuple(wall_traces), values, _clone_cert(result)))
                        return result
                if ie_key is not None:
                    G._ROTATION_TABLE.put('ie_fixed', ie_key,
                                          ('miss', tuple(wall_traces), tuple(fixed_halfspaces), tuple(fixed_founds)))
                halfspaces.extend(fixed_halfspaces)
                founds.extend(fixed_founds)
        opposite = _opposite_exclusion(halfspaces, founds, paths, duration, arena)
        if opposite is not None:
            return opposite
        # No single halfspace excludes both generators. Two may do so jointly
        # where one generator starts exactly in both of their planes.
        forms = []
        for (name, sign, plane, wall), found in zip(halfspaces, founds, strict=True):
            operands = tuple(q for row in plane for q in row)
            with V._work((*operands, duration), arena.resource, pairs=8, convert_values=False):
                arena.work(64)
            if all(form is not None for form in found):
                forms.append((name, sign, plane, wall, found))
        for shared in (0, 1):
            incident = [row for row in forms if not row[4][shared][0]]
            for first in incident:
                for second in incident:
                    if first is second:
                        continue
                    bounds = _pair_exclusion(first[4], second[4], shared, duration, arena)
                    if bounds is None:
                        continue
                    values = tuple(q for row in (first, second) for d, moving, _ in row[4]
                                   for q in (d, *(moving or ())))
                    arena.keep((*values, *bounds), 32)
                    return dict(method='exact-coaxial-halfspace-pair-generator-exclusion',
                        constraint_names=[first[0], second[0]], halfspace_signs=[first[1], second[1]],
                        fixed_voxel_walls=[first[3], second[3]], shared_generator=shared,
                        open_interval='0 < t <= duration; t=0 has zero time measure',
                        duration_s=V._encoded(duration),
                        generator_forms=[[dict(start=V._encoded(d), rule=rule,
                            rodrigues=None if moving is None else list(map(V._encoded, moving)))
                            for d, moving, rule in row[4]] for row in (first, second)],
                        shared_rate_upper=V._encoded(bounds[0]), other_value_upper=V._encoded(bounds[1]),
                        determinant_rate_lower=V._encoded(bounds[2]),
                        area_rule='nonnegative ray cone meets these two actual halfspaces only on its generator rays')
        if coaxial_candidates:
            halfspaces.clear()
            founds.clear()
            forms.clear()
            incident.clear()
            # Drop loop variables that can still refer to the earlier proof data.
            plane = found = first = second = proofs = operands = hit = None
            fixed_halfspaces = fixed_founds = None
            for candidate in coaxial_candidates:
                result = _coaxial_exclusion(candidate, constraints, paths, duration, arena, G, can_cache_dur)
                if result is not None:
                    return result
    return None
