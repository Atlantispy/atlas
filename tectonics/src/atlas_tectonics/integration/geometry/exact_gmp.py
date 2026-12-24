"""GMP-resident twins of exact geometry kernels.

Complete operations: convex clipping and volume (the algorithms of
integration_volume_bounds._box/_clip/_volume) and the Rodrigues projection
enclosure (integration_cone_zero.projection_bounds with its alternating
series), exterior-mesh cell closure, and mimetic first moments. Each is the
reference algorithms with equivalent exact predicates, on gmpy2
mpq/mpz values in place of Fraction/int. Every constructed coordinate remains the same canonical rational;
classification uses a certified strict sign or the original exact integer
numerators. Faces, caps, vertex order and series terms retain the same
mathematical decisions and exact constructions. Certified outward binary64 sign filters may avoid exact intermediates;
ambiguous signs and every constructed coordinate remain exact. No new
physical tolerance or reduced-precision geometry is introduced. An operation converts its inputs (_box, _native), keeps its
intermediates native, and converts only what leaves it (_exact, _barycentre).
A native value is never stored, hashed into an identity, encoded or returned
through a public interface.

Admission for clipping, volume and projection. Predicate work is counted from the same vertex and face counts, and
every byte reservation of the reference route is made here for the same
amount, in the same category and order: for one operation, work units and
those original reservations do not depend on the route. Filters add a
separately funded bounded workspace and can therefore refuse earlier at a
tight memory limit; they do not remove any original admission. Each step's arithmetic lease is
taken before that step's native intermediates are built; a plane's integer row
is built inside it and dropped with it. The retained-scratch formula was
written for Python objects, and gmpy2 can hold a small rational on a large
recycled block, so each retained native coordinate is first brought onto a
bounded block (_settle) and the difference between that bound and the
reference allowance is reserved as well, in its own category (grouped as
'other' on a ledger that already names 63). That surcharge only adds: the GMP
route never admits what the Python route refuses. A failed
GMP allocation ends the process and cannot be unwound, which is why nothing
here relies on catching one (docs/EXACT_ARITHMETIC_BACKEND.md).

Cell closure and mimetic moments add advance arithmetic and native working-set leases;
the Python oracle had no inner lease. No new native operation starts before
both admit. Successful closure clears its native values before returning the
leases; a failed operation keeps them charged while its exception or traceback
retains its frames, using the existing escaping-workspace owner.

This module always imports. Without the selected library its functions are
unreachable: integration_volume_bounds._resident never returns it, and
integration_cone_zero asks that same rule.
SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

from contextlib import ExitStack
from fractions import Fraction
from atlas_shared.exact.accounting import keep_bytes_from_payload, work_bytes
from atlas_shared.exact.exact_arithmetic import reduced_fraction
from itertools import product
import sys

from atlas_tectonics._exact_runtime import selected
from atlas_shared.execution.budgets import WorkBudget
from . import volume as V
from . import volume_overlap as O
from .volume import _BOX_RINGS, NATIVE_RETAINED, _ScalarSum, _keep_bytes

# This wheel counts bits in 32 bits: a value crossing 2**32 bits reports a wrong
# bit length or ends the process. One admitted step's operands are refused long
# before its results could reach that; the Python route has no such limit.
CEILING_BITS = 1 << 27
# Measured for gmpy2 2.3.2: a freed object is reused with its limb blocks when
# each holds at most 64 allocated limbs, and a result keeps the block its own
# intermediates needed. _settle therefore bounds the two blocks of a retained
# coordinate TOGETHER by the sum, over numerator and denominator, of
# max(RECYCLED_LIMBS, limbs needed + 2) limbs (cap). OBJECT_BYTES is the
# allowance for everything that is not limbs (the object, two block headers and
# allocator rounding) while the surcharge is positive, which requires blocks of
# about 1 KB or less; the most measured there was about 115 bytes. A wider
# value is covered by the reference allowance, which grows with its payload.
RECYCLED_LIMBS = 64
OBJECT_BYTES = 160
HEADER_BYTES = 72

_library = selected.library()
if _library is not None:
    mpq, mpz = _library.mpq, _library.mpz
    _numer, _denom, _lcm, _gcd = _library.numer, _library.denom, _library.lcm, _library.gcd
    _zero, _one = mpq(0), mpq(1)
_sizeof = sys.getsizeof


class _Poly(tuple):
    """Outward faces of native points, alive only inside one operation.

    points  the sorted distinct vertices (the Python route's _points);
    info    per vertex: summed rational bit length, summed payload bytes and
            native surcharge of its three coordinates;
    bits, quarters, extra  their totals over points;
    unpaid  surcharge of a box not yet charged to an owning arena (_own).
    """


class _Plane:
    """normal.x <= limit, held as the caller's exact entries.

    bits is their admission width, so an integer plane is charged exactly as
    the Python route charges it. The integer row is native and is built only
    inside an admitted step (_row).
    """
    __slots__ = ('source', 'bits', 'cuts', 'admits_all')



# Certified sign filters never construct or return rounded geometry.
from atlas_shared.exact import filtered_predicates as _filtered
from atlas_shared.execution.budgets import _workspace as _filter_workspace

# Performance routing only: every declined/unsupported case stays exact.
FILTER_PLANE_BITS = 1024

# Report only: how often each filter was attempted and what it said, and how often the exact
# routines below were entered. Counted where the decision is already in hand; nothing is evaluated
# for the count and no decision reads it. One process's totals: a worker reports its own.
COUNT_NAMES = (
    'plane_side_relation.invoked', 'plane_side_relation.settled', 'plane_side_relation.fallback',
    # straddle: certified signs on both sides, which asks for the cut and says nothing of degeneracy.
    'plane_side_clip.invoked', 'plane_side_clip.settled', 'plane_side_clip.straddle', 'plane_side_clip.fallback',
    'orientation2d_cap.invoked', 'orientation2d_cap.settled', 'orientation2d_cap.fallback',
    'exact.cut', 'exact.volume', 'exact.projection_bounds')
COUNTED_CALLERS = ('_all_beyond', '_all_within', '_cut', '_cap_face', '_volume', '_projection_bounds')
(_REL, _REL_SETTLED, _REL_FALLBACK, _CLIP, _CLIP_SETTLED, _CLIP_STRADDLE, _CLIP_FALLBACK,
 _CAP, _CAP_SETTLED, _CAP_FALLBACK, _CUT, _VOLUME, _PROJECTION) = range(len(COUNT_NAMES))
_counts = [0]*len(COUNT_NAMES)


def counts():
    """This process's totals so far, in COUNT_NAMES order; a delta of two calls is one stage's."""
    return list(_counts)


def _filtered_relation(plane, points, resource, desired, poly):
    if resource is None or plane.bits < FILTER_PLANE_BITS or not points:
        return None
    if type(poly) is not _Poly or points is not poly.points:
        return None
    # Native numerator extraction and negative-magnitude copies are bounded
    # by input widths. No products of large integers occur in the filter.
    bits = plane.bits+poly.bits
    allowance = _filtered.FILTER_BYTES+8*((bits+7)//8)
    with _filter_workspace(resource, allowance, 'filtered-exact-sign'):
        _counts[_REL] += 1
        bounded = _filtered.plane_bounds(plane.source)
        if bounded is None:
            _counts[_REL_FALLBACK] += 1
            return None
        for point in points:
            side = _filtered.plane_side_from_bounds(bounded, point)
            if side is None:
                _counts[_REL_FALLBACK] += 1
                return None
            if side != desired:
                _counts[_REL_SETTLED] += 1
                return False
        _counts[_REL_SETTLED] += 1
        return True


def _filtered_poly_side(plane, poly, resource):
    points = poly.points
    if plane.bits < FILTER_PLANE_BITS or not points:
        return None
    bits = plane.bits+poly.bits
    allowance = _filtered.FILTER_BYTES+8*((bits+7)//8)
    with _filter_workspace(resource, allowance, 'filtered-exact-sign'):
        _counts[_CLIP] += 1
        bounded = _filtered.plane_bounds(plane.source)
        if bounded is None:
            _counts[_CLIP_FALLBACK] += 1
            return None
        first = None
        for point in points:
            side = _filtered.plane_side_from_bounds(bounded, point)
            if side is None:
                _counts[_CLIP_FALLBACK] += 1
                return None
            if first is None:
                first = side
            elif side != first:
                _counts[_CLIP_STRADDLE] += 1
                return None
        _counts[_CLIP_SETTLED] += 1
        return first


def _native(value):
    if type(value) is Fraction:
        return mpq(value.numerator, value.denominator)
    if type(value) is int:
        return mpq(value)
    raise V.VolumeError('exact int or Fraction required at the native boundary')


def _exact(value):
    """A Fraction holding Python ints; never a Fraction wrapped around mpz."""
    if type(value) is Fraction:
        if type(value.numerator) is int and type(value.denominator) is int:
            return value
        return Fraction(int(value.numerator), int(value.denominator))
    return reduced_fraction(value)


def _bits(value):
    return max(1, _numer(value).bit_length()+_denom(value).bit_length())


def _total(values):
    return sum(values, _zero)


def _plane(plane):
    result = object.__new__(_Plane)
    result.source = tuple(plane)
    result.bits = sum(V._bits(v) for v in plane)
    result.cuts = any(plane[:3])
    result.admits_all = plane[3] >= 0
    return result


def _row(plane):
    """The plane over one positive common denominator, as native integers.

    Called only inside a lease that has admitted the plane's entries.
    """
    s0, s1, s2, s3 = plane.source
    d0, d1, d2, d3 = s0.denominator, s1.denominator, s2.denominator, s3.denominator
    common = _lcm(d0, d1, d2, d3)
    return (mpz(s0.numerator)*(common//d0), mpz(s1.numerator)*(common//d1),
            mpz(s2.numerator)*(common//d2), mpz(s3.numerator)*(common//d3)), common


def _settle(point):
    """One retained point on bounded blocks, with its admission row.

    Returns the point (the same value) and (bits, payload bytes, surcharge).
    A coordinate whose two blocks together exceed the bound is rebuilt from
    its integers; the surcharge is what that bound exceeds the reference
    allowance of 128 bytes plus four payload copies per value.
    """
    bits = quarters = extra = 0
    settled = None
    for index, q in enumerate(point):
        n, d = _numer(q), _denom(q)
        nb, db = n.bit_length(), d.bit_length()
        cap = 8*(max(RECYCLED_LIMBS, (nb+63)//64+2)+max(RECYCLED_LIMBS, (db+63)//64+2))
        if _sizeof(q) > HEADER_BYTES+cap:
            q = mpq(int(n), int(d))
            cap = max(cap, _sizeof(q)-HEADER_BYTES)
            if settled is None:
                settled = list(point)
            settled[index] = q
        width = max(1, nb+db)
        payload = (width+7)//8
        bits += width
        quarters += payload
        extra += max(0, OBJECT_BYTES+cap-128-4*payload)
    return (point if settled is None else tuple(settled)), (bits, quarters, extra)


def _poly(faces, known, fresh):
    points = tuple(sorted({p for face in faces for p in face}))
    info, bits, quarters, extra = {}, 0, 0, 0
    for point in points:
        row = known.get(point)
        if row is None:
            row = fresh[point]
        info[point] = row
        bits += row[0]
        quarters += row[1]
        extra += row[2]
    poly = _Poly(faces)
    poly.points, poly.info, poly.bits, poly.quarters = points, info, bits, quarters
    poly.extra, poly.unpaid = extra, 0
    return poly


def _points(poly):
    return poly.points if poly else ()


def _retained_extra(polys):
    """Native surcharge of polyhedra a caller keeps alive beyond their arena."""
    return sum(poly.extra for poly in polys if poly)


def _box(cell, *, _det=False):
    """integration_volume_bounds._box on the same exact cell geometry.

    Low-level constructor: the caller holds an arithmetic lease for the cell
    (_owned_box, or _bound_leaf's existing outer lease). Its native surcharge
    is transferred to that caller's arena before the lease is released.
    """
    origin = tuple(map(_native, cell.origin_m))
    basis = tuple(tuple(map(_native, row)) for row in cell.basis)
    lower, upper = tuple(map(_native, cell.lower_m)), tuple(map(_native, cell.upper_m))
    points, fresh = [], {}
    for local in product(*zip(lower, upper)):
        point, row = _settle(tuple(o+sum((b*q for b, q in zip(row, local)), _zero)
                                   for o, row in zip(origin, basis)))
        fresh[point] = row
        points.append(point)
    det = O._dot(cell.basis[0], O._cross(cell.basis[1], cell.basis[2]))
    reflected = det < 0
    faces = []
    for indices in _BOX_RINGS:
        if reflected:
            indices = indices[::-1]
        ring = tuple(points[i] for i in indices)
        start = min(range(4), key=ring.__getitem__)
        faces.append(ring[start:]+ring[:start])
    poly = _poly(tuple(faces), {}, fresh)
    poly.unpaid = poly.extra
    poly.clean = bool(det) and all(a < b for a, b in zip(lower, upper, strict=True))
    return (poly, bool(det)) if _det else poly


def _own(poly, arena):
    """Charge a box's native surcharge to the arena that will hold it."""
    if poly and poly.unpaid:
        arena._retain(poly.unpaid, NATIVE_RETAINED)
        poly.unpaid = 0


def _arithmetic(values, resource):
    return _work(sum(V._bits(v) if type(v) in (int, Fraction) else _bits(v)
                     for v in values), len(values), resource)


def _owned_box(cell, arena, *, _det=False):
    with _arithmetic(cell._geometry(), arena.resource):
        poly, det = _box(cell, _det=True)
        size = 1024+384*len(poly.points)+128*sum(map(len, poly))+4*poly.quarters
        with ExitStack() as pending:
            pending.enter_context(arena.resource.reserve(size, category='curved-volume-scratch'))
            _own(poly, arena)
            arena.stack.enter_context(pending.pop_all())
        return (poly, det) if _det else poly


def _scalar_memory(value):
    (value,), (_, payload, extra) = _settle((value,))
    return value, keep_bytes_from_payload(1, payload, base=0), extra


def _total_volumes(polys, arena):
    with _ScalarSum(sys.modules[__name__], arena) as total:
        for poly in polys:
            # Consume the result before _volume releases its arithmetic lease.
            _volume(poly, arena, _consume=total.add)
        return total.exact()


def _volume_exact(poly, arena):
    return _volume(poly, arena, _consume=_exact)


class _Work:
    """Lightweight workspace guard preserving _work(bits, pairs) traceback locals."""
    __slots__ = ('bits', 'count', 'budget', 'pairs', '_guard')

    def __init__(self, bits, count, budget, pairs=0):
        self.bits = bits
        self.count = count
        self.budget = budget
        self.pairs = pairs
        self._guard = None

    def _work(self):
        bits, pairs = self.bits, self.pairs
        guard = self.budget.reserve(work_bytes(bits, self.count, pairs=pairs),
                                    category='i03-physical-volume')
        guard.__enter__()
        if bits > CEILING_BITS:
            try:
                raise V.VolumeError(
                    'exact operands exceed the GMP route ceiling of 2**27 bits in one step; '
                    'use ATLAS_EXACT_ARITHMETIC=python')
            except BaseException as exc:
                guard.__exit__(type(exc), exc, exc.__traceback__)
                raise
        self._guard = guard

    __enter__ = _work

    def __exit__(self, kind, error, traceback):
        guard = self._guard
        if guard is not None:
            self._guard = None
            return guard.__exit__(kind, error, traceback)
        return False


def _work(bits, count, budget, *, pairs=0):
    # integration_volume._work's allowance for the same operands. Its name and
    # the bits/pairs locals are what a failure report reads from the traceback.
    return _Work(bits, count, budget, pairs)


class _Res(tuple):
    """A wall polygon held native inside one _Chain2 (one leaf); never returned by a leaf.

    exacts  per vertex, the caller's exact pair when it was converted in, else None (computed);
    bits    per vertex, integration_volume._bits summed over its two coordinates, as the reference counts;
    ints    per vertex, whether a converted-in coordinate is an int;
    held    exact()'s result, built once.
    """


class _NativeRetained:
    """Native values retained in one scope: their NATIVE_RETAINED surcharge is released on return.

    On failure, the charge follows the escaping error and traceback.
    """

    def __init__(self, arena):
        self.arena, self.stack = arena, ExitStack()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        if error is None:
            self.stack.close()
            return False
        from atlas_shared.execution.budgets import _preserve_workspace

        # Keep the lease in this frame when only the traceback survives.
        _failure_owner = _preserve_workspace(error, self.stack)
        try:
            raise error.with_traceback(traceback)
        finally:
            # Avoid a reference cycle when neither error nor traceback is retained.
            del error, traceback

    def _retain(self, extra):
        if extra:
            self.stack.enter_context(self.arena.resource.reserve(extra, category=NATIVE_RETAINED))

    def retain_values(self, values, objects=0):
        """Settle native values; charge the reference scratch allowance and the surcharge."""
        settled, (_, payload, extra) = _settle(values)
        del values  # a refusal's traceback must not keep the converted inputs either
        try:
            self.arena._retain(keep_bytes_from_payload(len(settled), payload, objects))
            self._retain(extra)
        except BaseException:
            # The refused replacements go before the traceback is read (as _Chain2.clip).
            del settled
            raise
        return settled

    def keep(self, values, objects=0):
        """The reference scratch allowance alone, for values already settled in this scope (aliases)."""
        self.arena._retain(_keep_bytes(values, objects, bits=_bits))

    def settle_retained(self, values):
        """Settle native values held only in this scope; charge their surcharge."""
        settled, (_, _, extra) = _settle(values)
        del values
        try:
            self._retain(extra)
        except BaseException:
            del settled
            raise
        return settled

    def adopt(self, values):
        """Reference (int/Fraction) values as native ones held in this scope."""
        return self.settle_retained(tuple(map(_native, values)))


class _Chain2(_NativeRetained):
    """GMP twin of integration_wall_measures._Chain for one wall leaf (opt-prep-gmp-chain-r1 s3).

    Each clip and integral takes the reference lease (the bits and count integration_volume._work computes)
    before any native value is built, then gives the reference body's values. Converted-in
    vertices keep their exact objects, so exact() gives back what the reference would hold. The native
    surcharge of settled vertices is reserved under NATIVE_RETAINED on this chain's stack.
    On failure, the charge follows the escaping error and traceback.
    A polygon with a value that is not int/Fraction, a line that is not three Fractions, and an integral the
    reference could evaluate by int/int division run the reference body on exact() (R-1, R-3).
    """

    def __init__(self, arena):
        from . import wall_measures as W
        super().__init__(arena)
        self.W = W

    def _new(self, entries):
        poly = _Res(e[0] for e in entries)
        poly.exacts = tuple(e[1] for e in entries)
        poly.bits = tuple(e[2] for e in entries)
        poly.ints = tuple(e[3] for e in entries)
        poly.held = None
        return poly

    def clip(self, poly, line, *, width_cache=None):
        resident = type(poly) is _Res
        cached = width_cache if width_cache and width_cache[0] is poly else None
        if (not poly or not resident and cached is None and not _exact_pairs(poly)
                or type(line) is not tuple or len(line) != 3
                or any(type(q) is not Fraction for q in line)):
            return self.W._clip2(self.exact(poly), line, self.arena)
        if cached is None:
            bits = poly.bits if resident else tuple(V._bits(p[0])+V._bits(p[1]) for p in poly)
            vertex_bits = sum(bits)
            if not resident and width_cache is not None:
                width_cache[:] = (poly, bits, vertex_bits)
        else:
            bits, vertex_bits = cached[1], cached[2]
        with _work(sum(V._bits(q) for q in line)+vertex_bits, 3+2*len(poly), V.select_budget(self.arena.resource)):
            if not resident:
                entries = []
                for p, width in zip(poly, bits):
                    point, row = _settle((_native(p[0]), _native(p[1])))
                    try:
                        self._retain(row[2])
                    except BaseException:
                        # The temporary lease unwinds before the traceback is read.
                        del point
                        raise
                    entries.append((point, p, width, type(p[0]) is int or type(p[1]) is int))
                poly = self._new(entries)
            l0, l1, l2 = line
            d0, d1, d2 = l0.denominator, l1.denominator, l2.denominator
            common = _lcm(d0, d1, d2)
            a = mpz(l0.numerator)*(common//d0)
            b = mpz(l1.numerator)*(common//d1)
            c = mpz(l2.numerator)*(common//d2)
            nums, dens, has_neg, has_pos = [], [], False, False
            for x, y in poly:
                dx, dy = _denom(x), _denom(y)
                den = _lcm(dx, dy)
                num = a*_numer(x)*(den//dx)+b*_numer(y)*(den//dy)+c*den
                nums.append(num)
                dens.append(den)
                if num < 0:
                    has_neg = True
                elif num > 0:
                    has_pos = True
            if not has_neg:
                return poly
            if not has_pos:
                return ()
            out, count = [], len(poly)
            for i in range(count):
                j = (i+1) % count
                na, da = nums[i], dens[i]
                nb, db = nums[j], dens[j]
                if na >= 0:
                    out.append((poly[i], poly.exacts[i], poly.bits[i], poly.ints[i]))
                if (na < 0 < nb) or (nb < 0 < na):
                    px, py = poly[i]
                    qx, qy = poly[j]
                    numerator = na*db
                    f = mpq(numerator, numerator-nb*da)
                    point, row = _settle((px+f*(qx-px), py+f*(qy-py)))
                    try:
                        self._retain(row[2])
                    except BaseException:
                        # Drop the rejected vertex and scratch funded by _work.
                        del point, a, b, c, common, nums, dens, num, den, dx, dy, na, da, nb, db, numerator, f
                        raise
                    out.append((point, None, row[0], False))
            if len(out) < 3:
                return ()
            return self._new([e for k, e in enumerate(out) if e[0] != out[k-1][0]])

    def integral(self, poly, linear):
        if (type(poly) is not _Res or not poly or type(linear) is not tuple or len(linear) != 3
                or any(type(q) not in (int, Fraction) for q in linear)
                or any(poly.ints) and all(type(q) is int for q in linear)):
            return self.W._integral(self.exact(poly), linear, self.arena)
        with _work(sum(V._bits(q) for q in linear)+sum(poly.bits), 3+2*len(poly),
                   V.select_budget(self.arena.resource)):
            l0, l1, l2 = (_native(q) for q in linear)
            total, (ax, ay) = _zero, poly[0]
            for (bx, by), (cx, cy) in zip(poly[1:-1], poly[2:]):
                twice = (bx-ax)*(cy-ay)-(by-ay)*(cx-ax)
                total += twice*(l0*(ax+bx+cx)+l1*(ay+by+cy)+3*l2)
            return _exact(total/6)

    def exact(self, poly):
        if type(poly) is not _Res:
            return poly
        if poly.held is None:
            poly.held = tuple(e if e is not None else (_exact(p[0]), _exact(p[1]))
                              for p, e in zip(poly, poly.exacts))
        return poly.held


def _exact_pairs(poly):
    return type(poly) is tuple and all(type(p) is tuple and len(p) == 2 and type(p[0]) in (int, Fraction)
                                       and type(p[1]) in (int, Fraction) for p in poly)


def _face(vertices, indices, normal, *, _coplanar_cap=False, _turn=None):
    """integration_volume_overlap._face; normal may be any positive multiple.

    _turn may settle an orientation from the three projected points; None leaves it to the exact product."""
    omitted = max(range(3), key=lambda j: abs(normal[j]))
    x, y = (j for j in range(3) if j != omitted)
    ordered = sorted(indices, key=lambda i: (vertices[i][x], vertices[i][y]))

    def turn(i, j, k):
        p, q, r = vertices[i], vertices[j], vertices[k]
        if _turn is not None:
            decision = _turn((p[x], p[y]), (q[x], q[y]), (r[x], r[y]))
            if decision is not None:
                return decision
        return (q[x]-p[x])*(r[y]-p[y])-(q[y]-p[y])*(r[x]-p[x])

    lower, upper = O._monotone_half(ordered, turn), O._monotone_half(ordered[::-1], turn)
    ring = lower[:-1]+upper[:-1]
    if len(ring) < 3:
        return None
    if _coplanar_cap:
        # Only _clip sets this: cap points are exact intersections with this
        # nonzero plane (or already have exactly zero plane numerator).
        # Dropping its largest normal coordinate is injective on the plane.
        # The strict projected hull above is counterclockwise, so its signed
        # 3-D normal component is positive except when coordinate 1 is dropped.
        # Its cross is parallel to normal, hence their dot has this same sign.
        orientation = -normal[omitted] if omitted == 1 else normal[omitted]
    else:
        cross = O._cross(O._minus(vertices[ring[1]], vertices[ring[0]]),
                         O._minus(vertices[ring[2]], vertices[ring[0]]))
        orientation = normal[0]*cross[0]+normal[1]*cross[1]+normal[2]*cross[2]
    if orientation < 0:
        ring.reverse()
    start = ring.index(min(ring))
    return tuple(ring[start:]+ring[:start])


# Performance routing from already-owned native point metadata, not a tolerance.
FILTER_CAP_POINT_BITS = 12288


def _cap_face(vertices, indices, normal, poly, fresh, resource):
    # Existing exact callers may use supported WorkBudget subclasses. Do not
    # impose a new resource-type refusal merely to enable this optional path.
    if type(resource) is not WorkBudget:
        return _face(vertices, indices, normal, _coplanar_cap=True)
    widest = 0
    for point in vertices:
        row = fresh.get(point)
        if row is None:
            row = poly.info[point]
        widest = max(widest, row[0])
    if widest < FILTER_CAP_POINT_BITS:
        return _face(vertices, indices, normal, _coplanar_cap=True)
    # One turn borrows three points. Limb extraction and negation may copy
    # their numerator/denominator payloads; admission precedes every filter.
    allowance = _filtered.FILTER_BYTES+8*((3*widest+7)//8)

    def filtered(a, b, c):
        decision = _filtered.orientation2d(a, b, c)
        _counts[_CAP] += 1
        if decision is None:
            _counts[_CAP_FALLBACK] += 1
        else:
            _counts[_CAP_SETTLED] += 1
        return decision

    with _filter_workspace(resource, allowance, 'filtered-cap-orientation'):
        return _face(vertices, indices, normal, _coplanar_cap=True, _turn=filtered)


def _noncollinear(p, q, r):
    """Exact nonzero-cross predicate, stopping at the first unequal product."""
    ax, ay, az = q[0]-p[0], q[1]-p[1], q[2]-p[2]
    bx, by, bz = r[0]-p[0], r[1]-p[1], r[2]-p[2]
    return ay*bz != az*by or az*bx != ax*bz or ax*by != ay*bx


def _numerators(points, coeff):
    """Sign-deciding numerators of integration_volume_bounds._plane_integer_rows."""
    c0, c1, c2, c3 = coeff
    for x, y, z in points:
        dx, dy, dz = _denom(x), _denom(y), _denom(z)
        den = _lcm(dx, dy, dz)
        yield c0*_numer(x)*(den//dx)+c1*_numer(y)*(den//dy)+c2*_numer(z)*(den//dz)-c3*den, den


def _clip(poly, plane, arena):
    """Exact convex-polyhedron clipping; only EXACT zero-volume faces vanish."""
    return _cut(poly, plane, arena, False)[1]


def _split(poly, plane, arena):
    """(poly clipped to the opposite halfspace, poly clipped to plane) from one pass.

    Equals the two _clip calls it replaces (results, work units, charges, peak): negating a plane negates every row
    numerator and keeps its denominator, bit lengths and every edge's crossing point.
    """
    return _cut(poly, plane, arena, True)


def _clean_face(ring):
    if len(ring) < 3:
        return None
    prev = ring[-1]
    unique = []
    for p in ring:
        if p != prev:
            unique.append(p)
            prev = p
    if len(unique) >= 3:
        u0 = unique[0]
        for i in range(1, len(unique)-1):
            if _noncollinear(u0, unique[i], unique[i+1]):
                return tuple(unique)
    return None


def _cut(poly, plane, arena, split):
    """(outside, inside); outside is meaningful only when split."""
    if not poly:
        return (), ()
    if not plane.cuts:
        return (poly if plane.source[3] <= 0 else ()), (poly if plane.admits_all else ())
    _own(poly, arena)
    points = poly.points
    arena.work((1+split)*(16+8*len(points)))
    with _work(poly.bits+plane.bits, 3*len(points)+4, arena.resource):
        side = _filtered_poly_side(plane, poly, arena.resource)
        if side == -1:
            return (), poly
        if side == 1:
            return poly, ()
        _counts[_CUT] += 1
        coeff, common = _row(plane)
        # Every plane entry is an exact int/Fraction with positive denominator,
        # so common is positive. It cancels from both edge-plane distances in
        # t = na*db/(na*db-nb*da). Keep the OLD scaled-width guard below.
        c0, c1, c2, c3 = coeff
        nums, dens, high, low = [], [], 0, 0
        for x, y, z in points:
            dx, dy, dz = _denom(x), _denom(y), _denom(z)
            den = _lcm(dx, dy, dz)
            num = c0*_numer(x)*(den//dx)+c1*_numer(y)*(den//dy)+c2*_numer(z)*(den//dz)-c3*den
            nums.append(num)
            dens.append(den)
            if num > high:
                high = num
            elif num < low:
                low = num
        if high <= 0:
            return (), poly
        if low >= 0:
            return poly, ()
        row_bits = 0
        for n, d in zip(nums, dens, strict=True):
            row_bits += (n.bit_length()+(common*d).bit_length()+7)//8
        row_bytes = 256*len(points)+4*row_bits
        cache_bytes = 1024+768*sum(map(len, poly))+row_bytes
        with arena.resource.reserve(cache_bytes, category='curved-clip-edge-cache'):
            rows = {point: (n, d) for point, n, d in zip(points, nums, dens, strict=True)}
            intersections, fresh = {}, {}
            try:
                faces, outer, cap = [], [], set()
                poly_clean = getattr(poly, 'clean', False)
                for face in poly:
                    n_verts = len(face)
                    if not n_verts:
                        continue
                    out = []
                    rest = [] if split else None
                    all_in = poly_clean
                    all_out = poly_clean and split
                    a0 = a = face[0]
                    na0, da0 = na, da = rows[a]
                    for idx in range(1, n_verts+1):
                        if idx < n_verts:
                            b = face[idx]
                            nb, db = rows[b]
                        else:
                            b, nb, db = a0, na0, da0
                        if na <= 0:
                            out.append(a)
                            if na == 0:
                                cap.add(a)
                            elif all_out:
                                all_out = False
                        else:
                            all_in = False
                        if split and na >= 0:
                            rest.append(a)
                        if (na < 0 < nb) or (nb < 0 < na):
                            point = intersections.get((a, b))
                            if point is None:
                                numerator = na*db
                                t = mpq(numerator, numerator-nb*da)
                                point, row = _settle((a[0]+t*(b[0]-a[0]), a[1]+t*(b[1]-a[1]), a[2]+t*(b[2]-a[2])))
                                fresh[point] = row
                                intersections[a, b] = point
                                intersections[b, a] = point
                            out.append(point)
                            if split:
                                rest.append(point)
                            cap.add(point)
                        a, na, da = b, nb, db
                    if all_in:
                        faces.append(face)
                    else:
                        cleaned = _clean_face(out)
                        if cleaned is not None:
                            faces.append(cleaned)
                    if split:
                        if all_out:
                            outer.append(face)
                        else:
                            cleaned = _clean_face(rest)
                            if cleaned is not None:
                                outer.append(cleaned)
                cap = tuple(sorted(cap)) if len(cap) >= 3 else ()
                if split:
                    normals = ((outer, (-c0, -c1, -c2, -c3)), (faces, coeff))
                else:
                    normals = ((faces, coeff),)
                results = []
                for kept, normal in normals:
                    if cap:
                        ring = _cap_face(cap, tuple(range(len(cap))), normal, poly, fresh, arena.resource)
                        if ring is not None:
                            kept.append(tuple(cap[i] for i in ring))
                    result = _poly(tuple(kept), poly.info, fresh)
                    if result:
                        result.clean = True
                    arena._retain(1024+384*len(result.points)+128*sum(map(len, result))
                                  +4*result.quarters)
                    if result.extra:
                        arena._retain(result.extra, NATIVE_RETAINED)
                    results.append(result or ())
                return tuple(results) if split else ((), results[0])
            finally:
                intersections.clear()


def _repeat_volume_exact(poly, arena, known):
    """Replay admissions for a second volume of the SAME immutable polyhedron.

    Private leaf-only contract: known is the completed _volume_exact(poly)
    result still in that leaf's values list. The angular polyhedron is already
    retained by the original leaf; no additional graph or cache is created.
    Its first volume checked every face orientation, and clipping only returns
    this same object when it makes no change. Repeat all original work and
    byte admissions, in order, before reusing that already exact Fraction.
    """
    if not poly:
        return known
    _own(poly, arena)
    points = poly.points
    arena.work(8+4*sum(map(len, poly)))
    with _work(poly.bits, 3*len(points), arena.resource):
        origin = points[0]
        bits = poly.bits+len(points)*poly.info[origin][0]
        storage = 1024+512*len(points)+4*((4*bits+8*len(points)+7)//8)
        with arena.resource.reserve(storage, category='curved-volume-integer-vectors'):
            return known


def _volume_lease(poly, arena):
    """integration_volume_bounds._volume_lease: _volume's ownership, charge and admission from the stored width."""
    _own(poly, arena)
    arena.work(8+4*sum(map(len, poly)))
    return _work(poly.bits, 3*len(poly.points), arena.resource)


def _volume(poly, arena, *, _consume=None):
    if not poly:
        return _zero if _consume is None else _consume(_zero)
    _own(poly, arena)
    points = poly.points
    arena.work(8+4*sum(map(len, poly)))
    with _work(poly.bits, 3*len(points), arena.resource):
        _counts[_VOLUME] += 1
        origin, six_volume = points[0], _zero
        bits = poly.bits+len(points)*poly.info[origin][0]
        storage = 1024+512*len(points)+4*((4*bits+8*len(points)+7)//8)
        with arena.resource.reserve(storage, category='curved-volume-integer-vectors'):
            ox, oy, oz = origin
            vectors = {}
            for point in points:
                if point == origin:
                    continue
                x, y, z = point[0]-ox, point[1]-oy, point[2]-oz
                dx, dy, dz = _denom(x), _denom(y), _denom(z)
                den = _lcm(dx, dy, dz)
                vectors[point] = (_numer(x)*(den//dx), _numer(y)*(den//dy), _numer(z)*(den//dz)), den
            for face in poly:
                f0 = face[0]
                if f0 == origin:
                    continue
                n_face = len(face)
                if n_face < 3:
                    continue
                a, da = vectors[f0]
                hoist = n_face > 3 and da != 1
                face_sum = _zero
                a0, a1, a2 = a
                b_pt = face[1]
                b_row = None if b_pt == origin else vectors[b_pt]
                for i in range(2, n_face):
                    c_pt = face[i]
                    if c_pt == origin:
                        b_row = None
                        continue
                    c_row = vectors[c_pt]
                    if b_row is not None:
                        (b0, b1, b2), db = b_row
                        (c0, c1, c2), dc = c_row
                        determinant = (a0*(b1*c2-b2*c1)
                                       +a1*(b2*c0-b0*c2)
                                       +a2*(b0*c1-b1*c0))
                        if determinant:
                            if hoist:
                                face_sum += mpq(determinant, db*dc)
                            else:
                                six_volume += mpq(determinant, da*db*dc)
                    b_row = c_row
                if face_sum:
                    six_volume += face_sum/da
            result = six_volume/6
            return result if _consume is None else _consume(result)


def _barycentre(poly):
    """Exact vertex mean of a non-empty polyhedron, as Fractions."""
    vertices = poly.points
    return tuple(_exact(sum((v[j] for v in vertices), _zero)/len(vertices)) for j in range(3))


def _barycentre_admitted(poly, arena):
    with _work(poly.bits+V._bits(len(poly.points)), 3*len(poly.points)+1, arena.resource):
        return _barycentre(poly)


def _tight_local_bounds(poly, cell, arena):
    """integration_volume_bounds._tight_local_bounds on native points; the same ends, work and reservations."""
    points = poly.points
    arena.work(8+8*len(points))
    with _work(poly.bits+sum(map(V._bits, cell._geometry())), 3*len(points)+18, arena.resource):
        tight = V._tight_box(points, cell, tuple(map(_native, cell.origin_m)),
                             tuple(tuple(map(_native, row)) for row in cell.basis))
        if tight:
            arena.keep((*tight[0], *tight[1]), 8)
        return tight


def _all_side(plane, points, resource, poly, desired):
    decision = _filtered_relation(plane, points, resource, desired, poly)
    if decision is not None:
        return decision
    (c0, c1, c2, c3), _ = _row(plane)
    if desired < 0:
        c0, c1, c2, c3 = -c0, -c1, -c2, -c3
    for x, y, z in points:
        dx, dy, dz = _denom(x), _denom(y), _denom(z)
        den = _lcm(dx, dy, dz)
        if c0*_numer(x)*(den//dx)+c1*_numer(y)*(den//dy)+c2*_numer(z)*(den//dz)-c3*den < 0:
            return False
    return True


def _all_beyond(plane, points, *, resource=None, poly=None):
    """Every vertex has normal.x >= limit: exact halfspace broad phase.

    Called under the leaf's outer lease, which admits the plane. The vertices
    are those of the already retained polyhedron, as on the reference route.
    """
    return _all_side(plane, points, resource, poly, 1)


def _all_within(plane, points, *, resource=None, poly=None):
    return _all_side(plane, points, resource, poly, -1)


def _series(s, width, order, shift, arena, carry=None):
    """integration_cone_zero._series: consecutive alternating partial sums, same carry."""
    start, previous, total, term = 0, None, _one, _one
    if carry is not None and carry.get(shift, (order+2,))[0] <= order+1:
        start, previous, total, term = carry[shift]
    arena.work(32*(order+1))    # 32 a term, carried or not
    for k in range(start+1, order+2):
        with _work(width+_bits(total)+_bits(term), 3, arena.resource):
            term = -term*s/((2*k-1+shift)*(2*k+shift))
            previous, total = total, total+term
    if carry is not None:
        carry[shift] = (order+1, previous, total, term)
    return min(previous, total), max(previous, total)


def _projection_bounds(u, theta, g, arena, order, carry=None):
    """integration_cone_zero.projection_bounds for validated int/Fraction vectors.

    Same admissions in the same order: the nine inputs at their int/Fraction
    widths, then (s, A, B, D), every series term, and the final products.
    Nothing is retained, so no surcharge arises. A carry skips the same
    repeated work and admissions as there.
    """
    with _work(sum(V._bits(x) for v in (u, theta, g) for x in v), 9, arena.resource):
        arena.work(96)
        _counts[_PROJECTION] += 1
        if carry is not None and 'sABD' in carry:
            s, A, B, D = carry['sABD']
        else:
            u, theta, g = (tuple(map(_native, v)) for v in (u, theta, g))
            s = theta[0]*theta[0]+theta[1]*theta[1]+theta[2]*theta[2]
            value = u[0]*g[0]+u[1]*g[1]+u[2]*g[2]
            if not s:
                value = _exact(value)
                return value, value
            if s > 1:
                return None
            A = (u[0]*theta[0]+u[1]*theta[1]+u[2]*theta[2])*(theta[0]*g[0]+theta[1]*g[1]+theta[2]*g[2])/s
            cross = O._cross(theta, g)
            B, D = value-A, u[0]*cross[0]+u[1]*cross[1]+u[2]*cross[2]
            if carry is not None:
                carry['sABD'] = s, A, B, D
    width = _bits(s)
    with _work(width+_bits(A)+_bits(B)+_bits(D), 4, arena.resource):
        if B == D == 0:
            A = _exact(A)
            return A, A
        cosine, sinc = _series(s, width, order, 0, arena, carry), _series(s, width, order, 1, arena, carry)
        with _work(sum(map(_bits, (A, B, D, *cosine, *sinc))), 7, arena.resource):
            arena.work(32)
            bc = sorted(B*x for x in cosine)
            ds = sorted(D*x for x in sinc)
            return _exact(A+bc[0]+ds[0]), _exact(A+bc[1]+ds[1])


def _triple_generators(normals):
    """Exact (delta, generators) for three all-Fraction normals, matching cone_zero.certificate.

    Caller holds G.V._work admitting all nine scalars. Returns (Fraction(0), None) when coplanar.
    """
    if sum(x.numerator.bit_length()+x.denominator.bit_length() for row in normals for x in row) > CEILING_BITS:
        raise V.VolumeError(
            'exact operands exceed the GMP route ceiling of 2**27 bits in one step; '
            'use ATLAS_EXACT_ARITHMETIC=python')
    cleared, scales = [], []
    for x, y, z in normals:
        dx, dy, dz = x.denominator, y.denominator, z.denominator
        den = _lcm(dx, dy, dz)
        if den == 1:
            cleared.append((mpz(x.numerator), mpz(y.numerator), mpz(z.numerator)))
        else:
            cleared.append((mpz(x.numerator)*(den//dx), mpz(y.numerator)*(den//dy), mpz(z.numerator)*(den//dz)))
        scales.append(den)
    (a0, a1, a2), (b0, b1, b2), (c0, c1, c2) = cleared
    d0, d1, d2 = scales
    g0 = (b1*c2-b2*c1, b2*c0-b0*c2, b0*c1-b1*c0)
    det = a0*g0[0]+a1*g0[1]+a2*g0[2]
    if not det:
        return Fraction(0), None
    neg = det < 0
    raw = (g0, (c1*a2-c2*a1, c2*a0-c0*a2, c0*a1-c1*a0), (a1*b2-a2*b1, a2*b0-a0*b2, a0*b1-a1*b0))
    dens = (d1*d2, d2*d0, d0*d1)
    generators = tuple(tuple(_exact(mpq(-x if neg else x, den)) for x in vec) for vec, den in zip(raw, dens, strict=True))
    return _exact(mpq(det, d0*dens[0])), generators


def _mesh_closure_allowance(terms, volume):
    """Advance bounds for one cell's integer closure, without native allocation.

    Each row has twelve integer numerators and a positive common denominator.
    D bounds every denominator product. A group's numerator is bounded by its
    largest input numerator, the group's denominator bits and its sum count.
    Four full generations cover input/merged rows plus lingering last-pair
    references. Integer storage also allows the tested 64-limb recycled block
    and two spare limbs; the arithmetic lease separately covers GMP work space.
    """
    numerator_bits = denominator_bits = widest = 0
    for row, denominator in terms:
        denominator_bits += denominator.bit_length()
        for value in row:
            width = max(1, value.bit_length())
            numerator_bits += width
            widest = max(widest, width)
    count = len(terms)
    growth = max(1, count.bit_length())+1
    volume_bits = max(1, volume.numerator.bit_length())+volume.denominator.bit_length()
    # The extra denominator product covers unreduced multiplication temporaries;
    # final comparisons also multiply by a volume numerator or denominator.
    product_bits = widest+2*denominator_bits+growth+volume_bits+8
    bits = numerator_bits+denominator_bits+volume_bits+product_bits
    generation_bits = numerator_bits+13*denominator_bits+12*count*growth
    slots = 4*(13*count+2)+32
    native_bytes = (1024+512*(count+1)+(4*generation_bits+volume_bits+7)//8
                    +slots*(OBJECT_BYTES+8*(RECYCLED_LIMBS+2)))
    return bits, 13*count+2, native_bytes


def _mesh_closure_fails(terms, volume, budget):
    """Complete admitted twin of exterior_mesh._closure_fails; only bool leaves.

    Python face-distance checks have already run. Both admissions precede all
    mpz conversion; a native refusal propagates, never selecting another route.
    The native working set is temporary; an escaping failure retains its charge.
    """
    from atlas_shared.execution.budgets import _preserve_workspace

    bits, count, native_bytes = _mesh_closure_allowance(terms, volume)
    with ExitStack() as admitted:
        admitted.enter_context(_work(bits, count, budget))
        admitted.enter_context(budget.reserve(native_bytes, category='exact-native-mesh-closure'))
        merged = a = b = da = db = shared = wa = wb = None
        try:
            native = [([mpz(value) for value in row], mpz(denominator)) for row, denominator in terms]
            native.sort(key=lambda term: term[1])
            while len(native) > 1:
                merged = []
                for at in range(0, len(native)-1, 2):
                    (a, da), (b, db) = native[at], native[at+1]
                    shared = _gcd(da, db)
                    wa, wb = db//shared, da//shared
                    merged.append(([a[k]*wa+b[k]*wb for k in range(12)], da*wa))
                native = merged+native[2*len(merged):]
            totals, scale = native[0] if native else ([0]*12, 1)
            failed = bool(any(totals[:3]) or any(
                totals[3+3*i+j]*volume.denominator != (volume.numerator*scale if i == j else 0)
                for i in range(3) for j in range(3)))
            del native, merged, a, b, da, db, shared, wa, wb, totals, scale
            return failed
        except BaseException as error:
            # This local also owns the leases when only the traceback survives,
            # including native arguments retained by an instrumented callback.
            _failure_owner = _preserve_workspace(error, admitted)
            raise


def _mimetic_moment_allowance(vectors, centres, indexes, volume):
    """Bound one cell's native centroid moments before converting any value.

    Summed denominator widths bound every product denominator and partial sum;
    twice that bound also covers unreduced cross-products during addition.
    Native inputs retain two blocks per rational, including recycled limbs.
    Eight product payloads and sixteen extra rational slots cover the current
    product, sum and comparison temporaries; _work admits GMP workspace too.
    """
    width = denominators = widest = 0
    def measure(value):
        nonlocal width, denominators, widest
        numerator, denominator = max(1, value.numerator.bit_length()), value.denominator.bit_length()
        width += numerator+denominator
        denominators += denominator
        widest = max(widest, numerator)
    measure(volume)
    for vector, index in zip(vectors, indexes, strict=True):
        centre = centres[index]
        for value in (*vector, *centre):
            measure(value)
    count = len(vectors)
    product = 2*widest+2*denominators+max(1, count.bit_length())+8
    slots = 6*count+17
    native_bytes = (1024+512*count+(width+8*product+7)//8+
                    slots*(OBJECT_BYTES+16*(RECYCLED_LIMBS+2)))
    return width+product, 6*count+1, native_bytes


def _mimetic_moment_fails(vectors, centres, indexes, volume, budget):
    """Nine exact centroid sums in reference order; no native value escapes.

    The caller retains both preceding Python face-distance and area-closure
    checks. Failure leases survive any escaping callback traceback.
    """
    from atlas_shared.execution.budgets import _preserve_workspace

    bits, count, native_bytes = _mimetic_moment_allowance(vectors, centres, indexes, volume)
    with ExitStack() as admitted:
        admitted.enter_context(_work(bits, count, budget))
        admitted.enter_context(budget.reserve(native_bytes, category='exact-native-mimetic-moments'))
        try:
            normals = [tuple(map(_native, vector)) for vector in vectors]
            points = [tuple(map(_native, centres[index])) for index in indexes]
            target = _native(volume)
            failed = bool(any(_total(n[i]*x[j] for n, x in zip(normals, points, strict=True)) !=
                              (target if i == j else 0) for i in range(3) for j in range(3)))
            del normals, points, target
            return failed
        except BaseException as error:
            _failure_owner = _preserve_workspace(error, admitted)
            raise
