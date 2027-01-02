"""Certified pieces for rigid-material flux through fixed Cartesian walls.

The represented trajectory is exp(t*skew(omega)), not endpoint interpolation.
Rational Taylor remainder bounds enclose its rotating halfspaces; the clip and
the linear integral over a polygon are exact. differential_geometry encloses
the wall and volume measures from them.
SPDX-License-Identifier: AGPL-3.0-only
"""
from fractions import Fraction as Q
import hashlib
from itertools import islice
import json
from pathlib import Path
import math
import threading

from atlas_shared.exact.accounting import rational_bits as _rational_bits, work_bytes as _work_bytes
from atlas_shared.exact.exact_arithmetic import reduced_fraction as _reduced_fraction
from atlas_shared.execution import save_points
from atlas_tectonics._exact_runtime import selected as _exact_backend

from . import volume as V
from . import volume_overlap as O
from . import volume_bounds as B


METHOD = 'exact-rational-enclosed-rigid-space-time-wall-v1'


def _text(record):
    return json.dumps(record, sort_keys=True, separators=(',', ':'))


def _hash(record):
    return hashlib.sha256(_text(record).encode()).hexdigest()


class TrajectoryHash:
    """Running `_hash(prefix-wrapped list)`: one appended item costs one item rendering.

    The compact JSON of a list is `[`, the item texts joined by commas, `]`, so the
    id of the list so far is a copy of the running state fed the closing bytes.
    """

    def __init__(self, prefix='', suffix=''):
        self._state = hashlib.sha256((prefix+'[').encode())
        self._suffix = (']'+suffix).encode()
        self._count = 0

    def append(self, item):
        self._state.update(((',' if self._count else '')+_text(item)).encode())
        self._count += 1

    def extend(self, items):
        for item in items:
            self.append(item)

    def copy(self):
        other = object.__new__(TrajectoryHash)
        other._state, other._suffix, other._count = self._state.copy(), self._suffix, self._count
        return other

    def id(self):
        state = self._state.copy()
        state.update(self._suffix)
        return state.hexdigest()


def _q(value):
    return Q(value)


def _decode(pair):
    return Q(int(pair[0], 16), int(pair[1], 16))


def _decode_mpq(pair, mpq):
    return mpq(int(pair[0], 16), int(pair[1], 16))


def _cleared(values, gmp=None):
    """The same exact rationals as integers over one positive denominator (native integers for gmp)."""
    if gmp is not None:
        if len(values) == 3:
            v0, v1, v2 = values
            denom, numer = gmp.denom, gmp.numer
            d0, d1, d2 = denom(v0), denom(v1), denom(v2)
            scale = gmp.lcm(d0, d1, d2)
            return (numer(v0)*(scale//d0), numer(v1)*(scale//d1), numer(v2)*(scale//d2)), scale
        denominators = tuple(map(gmp.denom, values))
        scale = gmp.lcm(*denominators)
        return tuple(gmp.numer(q)*(scale//d) for q, d in zip(values, denominators, strict=True)), scale
    scale = math.lcm(*(q.denominator for q in values))
    return tuple(q.numerator*(scale//q.denominator) for q in values), scale


def _quantum(width, max_leaves):
    """Outward precision allocation: total added width <= requested width/2."""
    if not width:
        return Q(0)
    target = width/(4*max_leaves)
    exponent = target.numerator.bit_length()-target.denominator.bit_length()
    value = Q(2**exponent) if exponent >= 0 else Q(1, 2**(-exponent))
    return value/2 if value > target else value


def _outward(pair, quantum):
    if not quantum:
        return pair
    a, b = (q/quantum for q in pair)
    return Q(a.numerator//a.denominator)*quantum, Q(-((-b.numerator)//b.denominator))*quantum


# Certified ranges are chosen from, and the choices start the next interval. Unrounded, both got
# much longer with every interval.
OWN_GAP_BITS = 128


def _own_step(low, high):
    """A power of two at most 2**-OWN_GAP_BITS of this range's own width."""
    return Q(2)**(_floor_log2(high-low)-OWN_GAP_BITS)


def _outward_own(pair, width=None):
    """The range rounded outwards to its own step. Exact ranges, and any this would push past ``width``, are kept.

    An end that isn't zero never becomes zero or changes sign."""
    low, high = pair
    if low == high:
        return pair
    a, b = _outward(pair, _own_step(low, high))
    short = low if low > 0 >= a else a, high if high < 0 <= b else b
    return pair if width is not None and short[1]-short[0] > width >= high-low else short


def _rotated_normal(normal, omega, t0, t1, level, arena):
    """Midpoint vector and componentwise rigorous common error radius.

    Taylor's matrix tail is bounded in the induced infinity norm by the first
    omitted majorant term divided by 1-x/(N+2). For the time interval itself,
    |d(R n)/dt|_2=|omega cross n|_2 <= its L1 norm. This bound uses exact
    orthogonality of the MATHEMATICAL exponential, not a rounded pose matrix.
    Increasing arithmetic precision is an algorithm policy, never acceptance.
    """
    middle, half = (t0+t1)/2, (t1-t0)/2
    exact_scale = (type(middle) is Q and type(normal) is tuple and len(normal) == 3
                   and type(omega) is tuple and len(omega) == 3
                   and all(type(q) in (int, Q) for q in (*normal, *omega)))
    library = _exact_backend.library()
    if library is not None and exact_scale and type(half) is Q and type(level) is int and level >= 0:
        mpq, numer, denom = library.mpq, library.numer, library.denom
        wq = tuple(mpq(q) for q in omega)
        nq = tuple(mpq(q) for q in normal)
        deriv = O._cross(wq, nq)
        if not any(deriv):
            return normal, Q(0)
        norm_a = max(abs(wq[1])+abs(wq[2]), abs(wq[0])+abs(wq[2]), abs(wq[0])+abs(wq[1]))
        norm_n = max(map(abs, normal))
        mq, hq, major = mpq(middle), mpq(half), mpq(norm_n)
        x = abs(mq)*norm_a
        target = major/mpq(1 << (32+2*level))
        fixed_bits = sum(_rational_bits(v) for v in (*omega, middle))
        bits = fixed_bits+sum(_rational_bits(v) for v in (*normal, norm_n))
        total, term, order = nq, nq, 0
        budget = V.select_budget(arena.resource)
        while True:
            next_major = major*x/(order+1)
            ratio = x/(order+2)
            if ratio < 1:
                tail = next_major/(1-ratio)
                if tail <= target:
                    break
            arena.work(64)
            with budget.reserve(_work_bytes(bits, 8), category='i03-physical-volume'):
                scale = mq/(order+1)
                d = O._cross(wq, term)
                term = (scale*d[0], scale*d[1], scale*d[2])
                total = (total[0]+term[0], total[1]+term[1], total[2]+term[2])
                major = next_major
                bits = fixed_bits+sum(max(1, numer(v).bit_length()+denom(v).bit_length()) for v in (*term, major))
            order += 1
        error = _reduced_fraction(3*tail+hq*(abs(deriv[0])+abs(deriv[1])+abs(deriv[2])))
        if order == 0:
            return tuple(normal), error
        return (_reduced_fraction(total[0]), _reduced_fraction(total[1]), _reduced_fraction(total[2])), error
    derivative = O._cross(omega, normal)
    if not any(derivative):
        return normal, Q(0)
    norm_a = max(abs(omega[1])+abs(omega[2]), abs(omega[0])+abs(omega[2]),
                 abs(omega[0])+abs(omega[1]))
    norm_n = max(map(abs, normal))
    x = abs(middle)*norm_a
    target = norm_n/Q(2**(32+2*level))
    total, term, major, order = list(normal), normal, norm_n, 0
    while True:
        next_major = major*x/(order+1)
        ratio = x/(order+2)
        if ratio < 1 and next_major/(1-ratio) <= target:
            tail = next_major/(1-ratio)
            break
        arena.work(64)
        with V._work((*term, *omega, middle, major), arena.resource, convert_values=False):
            if exact_scale:
                scale = None
                try:
                    scale = middle/(order+1)
                    term = tuple(scale*v for v in O._cross(omega, term))
                finally:
                    scale = None
            else:
                term = tuple(middle*v/(order+1) for v in O._cross(omega, term))
            total = [a+b for a, b in zip(total, term)]
            major = next_major
        order += 1
    # 3*tail bounds the Euclidean norm of three componentwise Taylor tails.
    # Rotation preserves that norm, so composition ADDS errors rather than
    # repeatedly inflating a component box under every accepted rotation.
    return tuple(total), 3*tail+half*sum(map(abs, derivative))


# Pose width (b-ray): a posed vector is rounded after every step with a nonzero
# radius to a dyadic quantum <= 2**-POSE_ROUND_GUARD_RAY of that step's own radius
# and of its Taylor target; the radius is raised outward by at least the quantum.
POSE_ROUND_GUARD_RAY = 12


def _floor_log2(x):
    """floor(log2 x) for a positive int or Fraction, exactly."""
    x = Q(x)
    e = x.numerator.bit_length()-x.denominator.bit_length()
    return e-1 if Q(2)**e > x else e


def _ceil_log2(x):
    """ceil(log2 x) for a positive int or Fraction, exactly."""
    e = _floor_log2(x)
    return e if Q(2)**e == x else e+1


def _round_to(values, quantum):
    """Each value to the nearest multiple of quantum (ties to even): a tuple of Fractions."""
    return tuple(round(v/quantum)*quantum for v in values)


def _round_up(value, quantum):
    """The least multiple of quantum not below value."""
    return -((-value)//quantum)*quantum


# Decoded histories issued by differential_geometry._history in the current query:
# id(tuple) -> [tuple, record rows, lazy (digest, digest without the last row)]. The held
# tuple keeps its id unique.
_history_digests = {}
# Forward pose after a history's steps, by (vector, vector types, level, history digest):
# (vector, error, singleton total work tuple or () for zero work). Shared by all queries of the process.
_pose_memo = {}
_pose_version = 0
_pose_lock = threading.Lock()
# shortcut: unmeasured figure; set from the entry count in the first Debug profile.
pose_memo_limit = 4096


def _register_history(history, rows):
    _history_digests[id(history)] = [history, rows, None]


def _history_digest(history):
    entry = _history_digests.get(id(history))
    if entry is None or entry[0] is not history:
        return None
    if entry[2] is None:
        # One rendering gives both ids: the list so far equals _text(rows[:-1]), then _text(rows).
        running = TrajectoryHash()
        running.extend(entry[1][:-1])
        before = running.id()
        running.extend(entry[1][-1:])
        entry[2] = running.id(), before
    return entry[2]


class _Charges:
    # Forwards a pose step's arena work and records it for replay on a memo hit.
    def __init__(self, arena):
        self.arena, self.resource, self.counts = arena, arena.resource, []

    def work(self, count):
        self.counts.append(count)
        return self.arena.work(count)


def _replay(arena, charges):
    # A memory hit charges the work the call would have done (decisions 863, 868), in one admission.
    if charges:
        arena.work(sum(charges))


def _remember(key, value):
    """Put a pose at the newest end, under _pose_lock. The oldest go first at the cap."""
    global _pose_version
    _pose_memo.pop(key, None)                # assigning to a held key would leave it in its old place
    while len(_pose_memo) >= pose_memo_limit:
        del _pose_memo[next(iter(_pose_memo))]
    _pose_memo[key] = value
    _pose_version += 1                       # one per placement: the last k entries cover the last k placements


def _pose_vector(vector, omega, t0, t1, level, arena, prior=(), *, inverse=False):
    digests = None if inverse or not prior else _history_digest(prior)
    if digests is None:
        steps = tuple((w, duration, duration) for w, duration in prior)+((omega, t0, t1),)
        if inverse:
            steps = tuple((tuple(-q for q in w), a, b) for w, a, b in reversed(steps))
        return _pose_steps(vector, steps, level, arena, Q(0))
    head = (tuple(vector), tuple(map(type, vector)), level)
    with _pose_lock:
        hit = _pose_memo.get(head+digests[:1])
        start = None if hit is not None or len(prior) < 2 else _pose_memo.get(head+digests[1:])
    if hit is None:
        # Each step's rounding reads only the level and the incoming vector and error, so the
        # pose after n-1 steps plus step n equals the full fold.
        charges = _Charges(arena)
        if start is None:
            posed, error = _pose_steps(vector, tuple((w, d, d) for w, d in prior), level, charges, Q(0))
        else:
            _replay(charges, start[2])
            w, d = prior[-1]
            posed, error = _pose_steps(start[0], ((w, d, d),), level, charges, start[1])
        units = sum(charges.counts)
        hit = posed, error, (units,) if units else ()
        with _pose_lock:
            _remember(head+digests[:1], hit)
    else:
        # Same work units as the skipped steps; their temporary reservations are not re-taken.
        _replay(arena, hit[2])
    return _pose_steps(hit[0], ((omega, t0, t1),), level, arena, hit[1])


# The pose-memo file carries entries between the processes of one run (CARRIER-r1 section 1). It is
# no input to any result: with or without it every value, record byte and work unit is equal.
def pose_memo_name(stem):
    # D-2: the method is in the name; a file written under another method is simply not found.
    return stem+'.pose-memo.'+METHOD+'.json'


pose_memo_file, pose_memo_added_file = pose_memo_name('pool'), pose_memo_name('added')


def _memo_number(value):
    return [type(value) is Q, str(value)]


from atlas_shared.execution.memo import (
    BoundedLRUMemo,
    ENTRY_OVERHEAD_BYTES as _ENTRY_OVERHEAD_BYTES,
    memo_bytes as _memo_bytes,
)


def save_pose_memo(path, since=0):
    """Write a suffix covering surviving poses placed after version ``since`` (older rows may be included).

    Writes no file when there are none. Returns the version covered."""
    with _pose_lock:
        version = _pose_version
        entries = list(islice(reversed(_pose_memo.items()), version-since))
    if entries:
        entries.reverse()                                       # oldest first, as the store keeps them
        rows = [[[_memo_number(x) for x in vector], level, digest, [_memo_number(x) for x in posed],
                 _memo_number(error), list(counts)] for (vector, _, level, digest), (posed, error, counts) in entries]
        # Whole file, then rename: a killed process leaves the old file or none.
        save_points.atomic_write(path, json.dumps(rows, separators=(',', ':')), fsync=False)
    return version


def load_pose_memo(path, *, refresh=True):
    """Merge a pose file this run wrote; an absent, OS-unreadable, invalid UTF-8 or unparseable JSON file is a miss.

    Returns the version held afterwards. ``refresh`` moves poses already held to the newest end, so later ones in
    the same file don't push them out. When ``refresh`` is False, keys already held skip decoding their posed,
    error and counts payloads."""
    number = lambda pair: (Q if pair[0] else int)(pair[1])
    try:
        rows = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        rows = ()
    keyed = []
    for vector, level, digest, *value in rows:
        vector = tuple(map(number, vector))
        keyed.append(((vector, tuple(map(type, vector)), level, digest), value))
    with _pose_lock:
        for key, (posed, error, counts) in keyed:
            if refresh or key not in _pose_memo:
                _remember(key, (tuple(map(number, posed)), number(error), tuple(counts)))
        return _pose_version


def _pose_steps(vector, steps, level, arena, error):
    for w, a, b in steps:
        # Prior segments are endpoint rotations; only the current segment's
        # interval is time-dependent, even when applying the inverse product.
        before = vector
        vector, delta = _rotated_normal(vector, w, a, b, level, arena)
        error += delta
        if delta:
            # Round to nearest moves the vector by <= sqrt(3)/2*quantum in the
            # 2-norm and round_up adds >= quantum: the radius still encloses the
            # true pose, and both stay on a short dyadic grid. delta == 0 is an
            # exact step and is never rounded.
            target = max(map(abs, before))/Q(2**(32+2*level))
            quantum = Q(2)**(_floor_log2(min(delta, target))-POSE_ROUND_GUARD_RAY)
            vector = _round_to(vector, quantum)
            error = _round_up(error+quantum, quantum)
    return vector, error


_compiled_clip = None   # set only by _private/integration/geometry/compiled_clip.install(), in an interval producer


def _clip2(poly, line, arena=None):
    """Counterclockwise convex polygon clipped by a*u+b*v+c >= 0."""
    if arena is not None:
        kernel = B
        if type(line[0]) not in (int, Q):
            # Only the selected library's own rationals take the GMP lease, with its ceiling;
            # anything else keeps the reference lease and its refusals.
            from . import exact_gmp
            if exact_gmp._library is not None and type(line[0]) is exact_gmp.mpq:
                kernel = exact_gmp
        with kernel._arithmetic((*line, *(q for p in poly for q in p)), arena.resource):
            return _clip2(poly, line)
    if _compiled_clip is not None:
        result = _compiled_clip(poly, line)
        if result is not None:
            return result
    if not poly:
        return ()
    a, b, c = line
    signs = tuple(a*p[0]+b*p[1]+c for p in poly)
    if min(signs) >= 0:
        return poly
    if max(signs) <= 0:
        return ()
    out = []
    for p, q, sp, sq in zip(poly, poly[1:]+poly[:1], signs, signs[1:]+signs[:1]):
        if sp >= 0:
            out.append(p)
        if sp*sq < 0:
            f = sp/(sp-sq)
            out.append(tuple(p[j]+f*(q[j]-p[j]) for j in range(2)))
    return tuple(p for j, p in enumerate(out) if p != out[j-1]) if len(out) >= 3 else ()


def _integral(poly, linear, arena=None):
    """Exact integral of an affine nonnegative function over a planar polygon."""
    if arena is not None:
        with V._work((*linear, *(q for p in poly for q in p)), arena.resource, convert_values=False):
            return _integral(poly, linear)
    if not poly:
        return Q(0)
    total, a = Q(0), poly[0]
    values = lambda p: linear[0]*p[0]+linear[1]*p[1]+linear[2]
    exact = (type(poly) is tuple and type(linear) is tuple and len(linear) == 3
             and all(type(q) in (int, Q) for q in linear)
             and all(type(p) is tuple and len(p) == 2
                     and all(type(q) in (int, Q) for q in p) for p in poly))
    for b, c in zip(poly[1:-1], poly[2:]):
        twice = (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
        if exact:
            # Affine linearity: f(a)+f(b)+f(c) uses each coefficient once.
            # No new retained rational local or polygon/point cache is created.
            total += twice*(linear[0]*(a[0]+b[0]+c[0])
                            +linear[1]*(a[1]+b[1]+c[1])+3*linear[2])/6
        else:
            total += twice*(values(a)+values(b)+values(c))/6
    return total


class _Chain:
    """One leaf's clip chain on the reference route: the three functions, unchanged, behind one object.

    integration_exact_gmp._Chain2 is its GMP-resident twin (_chain chooses, once per leaf).
    """
    def __init__(self, arena):
        self.arena = arena

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def clip(self, poly, line, *, width_cache=None):
        return _clip2(poly, line, self.arena)

    def integral(self, poly, linear):
        return _integral(poly, linear, self.arena)

    def exact(self, poly):
        return poly


def _face(cell, axis, end):
    transverse = tuple(j for j in range(3) if j != axis)
    fixed = cell.lower_m[axis] if end == 0 else cell.upper_m[axis]
    origin = tuple(cell.origin_m[j]+cell.basis[j][axis]*fixed for j in range(3))
    eu, ev = (tuple(cell.basis[j][k] for j in range(3)) for k in transverse)
    normal = tuple((1 if end else -1)*cell.basis[j][axis] for j in range(3))
    bounds = tuple((cell.lower_m[k], cell.upper_m[k]) for k in transverse)
    return origin, eu, ev, normal, bounds


def _rectangle(bounds):
    (u0, u1), (v0, v1) = bounds
    return ((u0, v0), (u1, v0), (u1, v1), (u0, v1))


def _point(face, uv):
    origin, eu, ev = face[:3]
    return tuple(origin[j]+eu[j]*uv[0]+ev[j]*uv[1] for j in range(3))


def _line(face, normal, offset=0):
    return O._dot(normal, face[1]), O._dot(normal, face[2]), O._dot(normal, face[0])-offset


_CHAIN_REFERENCE = (_clip2, _line, _integral)


def _chain(arena):
    """The chain for ONE leaf, fixed at its entry by B._resident's rule.

    A wrapped or replaced _clip2, _line or _integral keeps the reference route, so instrumentation still sees
    every call.
    """
    K = B._resident()
    if K is B or (_clip2, _line, _integral) != _CHAIN_REFERENCE:
        return _Chain(arena)
    return K._Chain2(arena)


def _radial_clip_pair(face, centre, residual, lo2, hi2, padding=Q(0)):
    """Project the two shell cuts once. Both outer offsets relax by the same amount."""
    squared = O._dot(centre, centre)
    u, v, g0 = _line(face, tuple(2*q for q in centre))
    c1 = g0-(lo2+squared+padding)
    c2 = -g0+(hi2+squared-residual-padding)
    inner = ((u, v, c1), (-u, -v, c2))
    shift = residual+2*padding
    return inner, ((u, v, c1+shift), (-u, -v, c2+shift)) if shift else inner


def _face_dots(face):
    d1, d2 = O._dot(face[0], face[1]), O._dot(face[0], face[2])
    return d1, d2, O._dot(face[0], face[0])-d1*d1-d2*d2


def _radial_planes_pair(face, bounds, layer, face_dots=None, radius_squares=None, *, _inner=None):
    """Rigorous shell halfplane bounds on the actual two-dimensional face."""
    lo2, hi2 = ((layer.bottom_radius_m**2, layer.top_radius_m**2)
                if radius_squares is None else radius_squares)
    d1, d2, constant = _face_dots(face) if face_dots is None else face_dots
    (u0, u1), (v0, v1) = bounds
    a1, b1, a2, b2 = u0+d1, u1+d1, v0+d2, v1+d2
    a12, b12, a22, b22 = a1*a1, b1*b1, a2*a2, b2*b2
    minimum = constant+(0 if a1 <= 0 <= b1 else min(a12, b12))+(0 if a2 <= 0 <= b2 else min(a22, b22))
    maximum = constant+max(a12, b12)+max(a22, b22)
    if minimum >= lo2 and maximum <= hi2:
        return ((), ()) if _inner is None else ()
    if minimum >= hi2 or maximum <= lo2:
        outside = ((Q(0), Q(0), Q(-1)),)
        return (outside, outside) if _inner is None else outside
    midpoint = ((u0+u1)/2, (v0+v1)/2)
    centre = _point(face, midpoint)
    residual = ((u1-u0)/2)**2+((v1-v0)/2)**2
    if _inner is None or _line is _CHAIN_REFERENCE[1]:
        pair = _radial_clip_pair(face, centre, residual, lo2, hi2)
        return pair if _inner is None else pair[0 if _inner else 1]
    # A wrapped projection must see the original two offsets on every side.
    squared, gradient = O._dot(centre, centre), tuple(2*q for q in centre)
    lower = lo2+squared-(0 if _inner else residual)
    upper = hi2+squared-(residual if _inner else 0)
    return (_line(face, gradient, lower), _line(face, tuple(-v for v in gradient), -upper))


def _radial_planes(face, bounds, layer, inner):
    """Rigorous shell halfplane bounds on the actual two-dimensional face."""
    return _radial_planes_pair(face, bounds, layer, _inner=inner)




def _wall_velocities(face, omega):
    # Exact cyclic product: n · (omega × p) = (n × omega) · p.
    return _line(face, O._cross(face[3], omega))


def _one_way(linear, bounds):
    """For a*u+b*v+c on a rectangle: by flow sign, whether nothing flows that way anywhere on it.

    With nothing flowing one way, that side's measure is exactly zero and the other side needs no velocity clip.
    """
    a, b, c = linear
    (u0, u1), (v0, v1) = bounds
    ends = (a*u0, a*u1), (b*v0, b*v1)
    return {-1: min(ends[0])+min(ends[1])+c >= 0, 1: max(ends[0])+max(ends[1])+c <= 0}
