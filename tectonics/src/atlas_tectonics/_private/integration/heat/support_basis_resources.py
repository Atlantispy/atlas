"""Owned unchanged complete-shell support and incrementally owned cubic basis.

Inputs are already owned exact physical coordinates/moments. Support admits
all possible cached distances and full-ranking generations before the original
screen, including its deferred rank-expansion path. Basis storage grows before
each returned vector and every exact scalar operation. Borrowed support/basis
values must not outlive their owners. This is an accounted policy, not an
allocator/RSS bound or admission of decoded geometry, CERT or complete rows.
"""

from array import array
from fractions import Fraction
from hashlib import sha256
import os
import sys

from atlas_tectonics._private.integration.heat import functionals_kernel as F
from atlas_tectonics._private.integration.heat import certification_resources as I
from atlas_tectonics._private.integration.heat import decimal_sparse_core as P
from atlas_tectonics._private.integration.heat import exact_growth as E
from atlas_tectonics._private.integration.heat import low_ledger_inventory as L

G = F.G
# compiled_heat_support.plan_and_lower once installed; loaded on a worker's first support call, after it is ready.
_compiled_plan = None
LOWER_BYTES = 8    # per observation: the compiled lower bound, a binary64 array, before it becomes the screen's list
_route_tried = False
_route_failure = None    # why a worker kept the Python plan, for diagnosis


def _route_wanted():
    """The parent handed this process a warmed compiled-plan cache and nothing opts out. Reads only the environment."""
    return (os.environ.get('ATLAS_HEAT_SUPPORT_CACHE', '').strip().lower() not in ('', 'off', '0', 'disabled')
            and os.environ.get('NUMBA_DISABLE_JIT') != '1')


def clear_compiled_plan():
    """An interval that opts out after an earlier one installed the compiled plan keeps the Python plan."""
    global _compiled_plan
    _compiled_plan = None


def _plan_route():
    global _route_tried, _route_failure
    if not _route_tried:
        _route_tried = True
        if _route_wanted():
            try:
                from atlas_tectonics._private import compiled_heat_support
                compiled_heat_support.install()
            except Exception as exc:  # noqa: BLE001 - optional acceleration: the Python plan stays
                _route_failure = getattr(exc, 'reason_code', type(exc).__name__)
    return _compiled_plan


def _verify(cancelled):
    pass


def _coordinate(value):
    return max(sys.getsizeof(value), sys.getsizeof(value.numerator),
               sys.getsizeof(value.denominator)) if type(value) is Fraction else sys.getsizeof(value)


def _observations(observations, cancelled):
    """Validate the observations; return the largest coordinate size and the tie-text allowance."""
    largest, text = 1, 0
    for key, point in observations:
        I.check(cancelled)
        # str(tuple) uses repr: string escapes can expand one character to ten.
        text += 64+40*(len(key[1]) if type(key[1]) is str else max(1, key[1].bit_length()))
        for value in point:
            largest = max(largest, _coordinate(value))
    return largest, text


def _add(a, b, ay, c, d, cy):
    """RationalGrowth.op('add' or 'subtract') on (numerator, denominator, dyadic) widths; adds its expression bits."""
    ad = 0 if a == 0 or d == 0 else a+d
    cb = 0 if c == 0 or b == 0 else c+b
    numerator = max(ad, cb)+(1 if ad and cb else 0)
    total = (a+b)+(c+d)+(ad+cb+numerator+b+d)+(numerator+b+d)
    if ay and cy:    # I.add_shape
        e = max(b, d)
        return max(a+e-b, c+e-d)+1, e, True, total
    return max(a+d, c+b)+1, b+d, False, total


def _multiply(a, b, ay, c, d, cy):
    """RationalGrowth.op('multiply') on widths; the shape is I.multiply_shape."""
    numerator = 0 if a == 0 or c == 0 else a+c
    total = (a+b)+(c+d)+2*(numerator+b+d)
    dyadic = ay and cy
    return a+c, b+d-int(dyadic), dyadic, total


def _pooled_plan(pool, c, bits, R):
    """support's pooled, uncancellable plan: RationalGrowth's subtract, multiply, total, slot and choice for every
    observation, on plain widths. Returns (cached bytes, expression bits), equal to the RationalGrowth route's."""
    centre = tuple((s.numerator, s.denominator, s.dyadic) for s in c)
    policy, python_int, cached, slot_base = R._installed_policy, L._py_int, 0, L._FRACTION_ZERO_SIZE+160
    # ar.choice's inputs, gathered in the same pass: every width here is at least 1 (RationalGrowth.q gives >=1).
    top = numerator = wide = total = 0
    difference, dyadic = None, True    # n-d can be negative: no neutral start
    for coordinates in pool.shapes:
        n, d, y = 1, 1, True    # L.ZERO, where ar.total starts
        for shape, (cn, cd, cy) in zip(coordinates, centre, strict=True):
            sn, sd, sy, t = _add(shape.numerator, shape.denominator, shape.dyadic, cn, cd, cy)
            bits = max(bits, t)
            mn, md, my, t = _multiply(sn, sd, sy, sn, sd, sy)
            bits = max(bits, t)
            n, d, y, t = _add(n, d, y, mn, md, my)
            bits = max(bits, t)
        policy()    # ar.slot's policy read, once per observation as before
        cached += (slot_base+python_int(n)+python_int(d)+8*(max(64, (n+63)//64+2)+max(64, (d+63)//64+2)))
        top, numerator = max(top, d), max(numerator, n)
        difference = n-d if difference is None else max(difference, n-d)
        wide, total, dyadic = max(wide, n+3*d), max(total, n+d), dyadic and y
    # ar.choice selects (N, D), then compares it with every distance (n, d). With all widths >= 1 that subtract's
    # expression width is 2*max(2N+2D+1+n+3d, N+3D+1+2(n+d)), so only the two maxima over the distances matter.
    if difference is None:    # ar.choice([]) refuses an empty pool the same way
        raise ValueError('max() iterable argument is empty')
    chosen = difference+top if dyadic else numerator
    return cached, max(bits, 2*(2*chosen+2*top+1+wide), 2*(chosen+3*top+1+2*total))


def _fast_rows(shapes, intervals):
    """The compiled plan's pool inputs, built with the pool: (int64 widths, 9 per observation; binary64
    enclosures, 6 per observation; the widest width), in stdlib arrays so no numpy loads before a worker is
    ready. None when a width reaches 2**50, past the compiled plan's int64 bound."""
    widths, bounds, widest = array('q'), array('d'), 0
    for row in shapes:
        for shape in row:
            widest = max(widest, shape.numerator, shape.denominator)
            if widest >= 1 << 50:
                return None
            widths.extend((shape.numerator, shape.denominator, shape.dyadic))
    for row in intervals:
        for bound in row:
            bounds.extend(bound)
    return widths, bounds, widest


class ObservationPool:
    """Centre-independent support inputs of one observation pool. Never changed after it is built.
    It holds no lease: its holder keeps it exactly as long as the observations it was built from.
    A heat worker builds it before reporting ready, so all of it, the compiled plan's rows included,
    is inside the start-up footprint the worker reports."""
    __slots__ = ('screen', 'largest', 'text', 'shapes', 'binary64_bits', '_fast')


def observation_pool(observations, *, cancelled=None):
    """Validate, shape and screen-prepare the observations once, for every face of one worker."""
    F.K._require_gmp()
    I.check(cancelled)
    if type(observations) not in (list, tuple) or not observations:
        raise ValueError('Owned explicit observation pool and 3D centre required')
    pool = ObservationPool()
    pool.largest, pool.text = _observations(observations, cancelled)
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    _verify(cancelled)
    ar, shapes = L.RationalGrowth(G, R, cancelled), []
    for _, point in observations:
        row = tuple(ar.q(value) for value in point)
        # Adjacent binary64 enclosure comparisons use <=1075-bit parts.
        for shape in row:
            ar.op('subtract', shape, L.PUBLIC_BINARY64)
        shapes.append(row)
    pool.shapes, pool.binary64_bits = tuple(shapes), ar.expression_bits
    pool.screen = F.screen_inputs(observations, cancelled)
    pool._fast = _fast_rows(pool.shapes, pool.screen[1]) if _route_wanted() else None
    return pool


def support(observations, centre, *, budget, minimum=40, cancelled=None, resource_evidence=None):
    """Owner of original ScreenedSupport; .full_ranking() is already funded.
    An ObservationPool in place of the observations reuses its prepared inputs; every figure is the same."""
    F.K._require_gmp()
    I.check(cancelled)
    pool = observations if type(observations) is ObservationPool else None
    if pool is not None:
        if type(centre) not in (list, tuple) or len(centre) != 3:
            raise ValueError('Owned explicit observation pool and 3D centre required')
        observations, largest, text = pool.screen[0], pool.largest, pool.text
    else:
        largest, text = _observations(observations, cancelled)
    for value in centre:
        largest = max(largest, _coordinate(value))
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    m = len(observations)
    metadata = (262144+L.CONTAINER_UNIT*(24*m+128)+text+R.native_workspace_allowance(8*largest, 32))
    work = R.OwnedWorkspace(budget, metadata, category='heat-complete-support', cancelled=cancelled)
    work.__enter__()
    try:
        ar = L.RationalGrowth(G, R, cancelled)
        c = [ar.q(value) for value in centre]
        cached, shapes = 0, []
        fused, lower = False, None
        if pool is not None and cancelled is None:    # a callback keeps RationalGrowth's per-operation checks
            fused = True
            bits, plan = max(ar.expression_bits, pool.binary64_bits), _plan_route()
            compiled = None
            if plan is not None and pool._fast is not None:    # admit its lower-bound array before it is built
                work.resize_before_allocation_or_after_drop(metadata+LOWER_BYTES*m+4096)
                compiled = plan(pool, c, bits, centre)
            if compiled is None:
                cached, ar.expression_bits = _pooled_plan(pool, c, bits, R)
            else:
                cached, ar.expression_bits, lower = compiled
        elif pool is not None:
            for coordinates in pool.shapes:
                difference = [ar.op('subtract', a, b) for a, b in zip(coordinates, c, strict=True)]
                distance = ar.total(ar.op('multiply', d, d) for d in difference)
                cached += ar.slot(distance)
                shapes.append(distance)
            ar.expression_bits = max(ar.expression_bits, pool.binary64_bits)
        else:
            for _, point in observations:
                difference = [ar.op('subtract', ar.q(a), b) for a, b in zip(point, c, strict=True)]
                distance = ar.total(ar.op('multiply', d, d) for d in difference)
                cached += ar.slot(distance)
                shapes.append(distance)
                # Adjacent binary64 enclosure comparisons use <=1075-bit parts.
                for value in point:
                    ar.op('subtract', ar.q(value), L.PUBLIC_BINARY64)
        for value in c:
            ar.op('subtract', value, L.PUBLIC_BINARY64)
        if not fused:
            ar.choice(shapes)  # bound all exact distance comparison products
        # Original points/ties/cache/full+shell/ordered/seed/retained/lower,
        # list and tuple generations, sort keys/scratch all counted together.
        containers = L.CONTAINER_UNIT*(48*m+128)+text+(0 if lower is None else LOWER_BYTES*m+4096)
        total = (metadata+cached+containers+ar.scalar_work(rational_slots=48))
        work.resize_before_allocation_or_after_drop(total)
        if lower is not None:    # the screen's list, admitted in containers just above
            lower = lower.tolist()
        result = F.nearest_complete_shell(observations, centre, minimum=minimum, cancelled=cancelled,
                                          inputs=None if pool is None else pool.screen, lower=lower)
        if resource_evidence is not None:
            resource_evidence.update(observations=m, admitted_bytes=total,
                maximum_expression_bits=ar.expression_bits, deferred_full_ranking_admitted=True,
                support_selection_unchanged=True, prospective_accounted_policy=True,
                allocator_or_rss_bound=False, whole_reconstruction_admission=False)
        return P.OwnedSolve(result, work)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise


class _BasisBase:
    """Borrowed owned builder. Every output remains charged until owner closes."""
    def __init__(self, arena, centre, points):
        self.arena = arena
        self.vectors = 0
        self.origin = tuple(self.q(F.G.mpq(float(value))) for value in centre)
        extent = G.mpq(0)
        for point in points:
            for a, b in zip(point, self.origin, strict=True):
                candidate = abs(self.op('subtract', self.q(a), b))
                if candidate > extent:
                    extent = candidate
        exponent = extent.numerator.bit_length()-extent.denominator.bit_length()
        arena.reserve(abs(exponent)+2)
        self.scale = G.mpq(2)**exponent
        if self.scale < extent:
            self.scale = self.op('multiply', self.scale, 2)
        self._scale_sq = self.op('multiply', self.scale, self.scale)

    def q(self, value):
        if type(value) is Fraction:
            self.arena.reserve(max(1, value.numerator.bit_length(), value.denominator.bit_length()))
            self.arena.operations += 1
            return G.mpq(value.numerator, value.denominator)
        return self.arena.q(value)

    def op(self, operation, a, b):
        return self.arena.rational(operation, a, b)

    def total(self, values):
        result = self.q(0)
        for value in values:
            result = self.op('add', result, value)
        return result

    def _vector(self):
        # Three normalised coordinates, powers/averages and arithmetic locals
        # live in the fixed128 scratch slots; each retained vector has20 values.
        self.arena.slots += 20
        self.arena.containers += 24*L.CONTAINER_UNIT
        self.arena.reserve(self.arena.peak_bits)
        self.vectors += 1

    def point(self, point):
        self._vector()
        coordinate = [self.op('divide', self.op('subtract', self.q(a), b), self.scale)
                      for a, b in zip(point, self.origin, strict=True)]
        # Each power from the one before: the same multiplications at the same widths, once each.
        powers = []
        for value in coordinate:
            row = [self.q(1)]
            for _ in range(3):
                row.append(self.op('multiply', row[-1], value))
            powers.append(row)
        p0, p1, p2 = powers
        result = []
        for e0, e1, e2 in F.EXPONENTS:
            product = None
            if e0:
                product = p0[e0]
            if e1:
                v1 = p1[e1]
                product = v1 if product is None else self.op('multiply', product, v1)
            if e2:
                v2 = p2[e2]
                product = v2 if product is None else self.op('multiply', product, v2)
            result.append(self.q(1) if product is None else product)
        return result

    def flux(self, face_point, normal, moment, conductivity):
        self._vector()
        mean = [self.op('divide', self.op('subtract', self.q(a), b), self.scale)
                for a, b in zip(face_point, self.origin, strict=True)]
        square = self._scale_sq
        neg_k = -self.q(conductivity)
        normals = tuple(self.q(v) for v in normal)
        powers_q = (None, self.q(1), self.q(2), self.q(3))
        moments = {(i, j): self.op('divide', self.q(moment[i][j]), square)
                   for i in range(3) for j in range(i, 3)}
        m0, m1, m2 = mean
        averages = {
            (0, 0, 0): powers_q[1],
            (1, 0, 0): m0,
            (0, 1, 0): m1,
            (0, 0, 1): m2,
            (2, 0, 0): self.op('add', self.op('multiply', m0, m0), moments[(0, 0)]),
            (1, 1, 0): self.op('add', self.op('multiply', m0, m1), moments[(0, 1)]),
            (1, 0, 1): self.op('add', self.op('multiply', m0, m2), moments[(0, 2)]),
            (0, 2, 0): self.op('add', self.op('multiply', m1, m1), moments[(1, 1)]),
            (0, 1, 1): self.op('add', self.op('multiply', m1, m2), moments[(1, 2)]),
            (0, 0, 2): self.op('add', self.op('multiply', m2, m2), moments[(2, 2)]),
        }
        scale = self.scale
        result = []
        for e0, e1, e2 in F.EXPONENTS:
            total = self.q(0)
            if e0:
                term = self.op('divide', self.op('multiply', self.op('multiply', normals[0], powers_q[e0]), averages[(e0-1, e1, e2)]), scale)
                total = self.op('add', total, term)
            if e1:
                term = self.op('divide', self.op('multiply', self.op('multiply', normals[1], powers_q[e1]), averages[(e0, e1-1, e2)]), scale)
                total = self.op('add', total, term)
            if e2:
                term = self.op('divide', self.op('multiply', self.op('multiply', normals[2], powers_q[e2]), averages[(e0, e1, e2-1)]), scale)
                total = self.op('add', total, term)
            result.append(self.op('multiply', neg_k, total))
        return result

    def multiply(self, values, factor):
        self._vector()
        return [self.op('multiply', self.q(factor), value) for value in values]

    def target(self, gradient, left, right, signed_tau):
        self._vector()
        return [self.op('subtract', g, self.op('multiply', signed_tau, self.op('subtract', a, b)))
                for g, a, b in zip(gradient, left, right, strict=True)]


class Basis(_BasisBase):
    """Funds a newly borrowed wide GMP getter before its scalar inspection.

    A later face moment, normal or conductivity may have more limbs than the initial
    point/frame inputs. The already-owned object's footprint bounds its bits before its
    numerator/denominator are copied into the arena's inspected expression.
    """
    def q(self, value):
        if type(value) in (int, G.mpq):
            self.arena.reserve(max(1, 8*sys.getsizeof(value)))
        return super().q(value)


def basis(centre, sample_points, *, budget, cancelled=None):
    """Owner of a growing Basis; only source-identical frame and exact actions."""
    F.K._require_gmp()
    I.check(cancelled)
    largest = 1
    for point in (centre, *sample_points):
        for value in point:
            largest = max(largest, _coordinate(value))
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    metadata = 262144+L.CONTAINER_UNIT*(8*len(sample_points)+256)
    work = R.OwnedWorkspace(budget, metadata, category='heat-cubic-basis-growth', cancelled=cancelled)
    work.__enter__()
    try:
        ar = E.Arithmetic(work, G, scalar_slots=128, container_bytes=metadata,
                          initial_bits=max(2200, 8*largest), cancelled=cancelled)
        result = Basis(ar, centre, sample_points)
        return P.OwnedSolve(result, work)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise
