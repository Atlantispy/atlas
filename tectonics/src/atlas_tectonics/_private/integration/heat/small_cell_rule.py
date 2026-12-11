"""The heat's small-cell rule with its guard (option B; design heat-small-cell-rule-build-r1).

A cell that holds too little heat for its faces has its faces' high rows replaced by the low stage's own two-point
rows; every other face keeps its certified fitted row, cut back where an owner's capacity cannot hold it. All
arithmetic is exact rational; each changed entry is rounded once to the system's Decimal context.

For a cell i: n_i = its count of fitted faces (every face that is not a prescribed-power face), G_i = the sum of their
low conductances, s_i = capacity_i / (dt x G_i), r_i = 0 at s_i <= RANGE_LOW, 1 at s_i >= RANGE_HIGH, linear between.
A face's range share r_f = min over its owners of r_i. r_f = 0: the low row, exact, and no fit is made. Otherwise, on
the certified rounded system: size_f = sum of |cell and wall entries|, guard_f = min over owners of
capacity_i / (dt x n_i x size_f), fitted share phi_f = min(r_f, guard_f / GUARD); at phi_f < 1 every entry becomes
r80(phi_f x fitted + (1 - phi_f) x low), and each owner's operator row and wall entry are made again as r80 of the
exact sum of sign x its faces' final weights. Every cell's hold is then at least GUARD.
"""
from dataclasses import replace
from decimal import Decimal, localcontext
from fractions import Fraction
from operator import itemgetter
from atlas_shared.exact.exact_arithmetic import CarrySum, reduced_fraction
import json

RANGE_LOW = 100
RANGE_HIGH = 10000
GUARD = 1000
SCHEMA = 'atlas.heat-small-cell-rule.r1'
_ZERO, _ONE = Fraction(0), Fraction(1)
# In GMP mpq, sequential += beats CarrySum up to ~48 terms; past that (and on Python Fraction)
# balanced CarrySum changes the addition sequence to reduce cumulative work on large operands.
_CARRY_THRESHOLD = 48


def _check(cancel):
    if cancel is not None and cancel():
        raise RuntimeError('Small-cell rule cancelled')


def _q(value):
    """Exact rational of an mpq, Fraction, int, float or finite Decimal."""
    if type(value) is Fraction and type(value.numerator) is int and type(value.denominator) is int:
        return value
    if isinstance(value, (float, Decimal, int)):
        return Fraction(value)
    return reduced_fraction(value)


def _mpq_converter(mpq):
    def to_mpq(value):
        kind = type(value)
        if kind is mpq:
            return value
        if kind is int or kind is float:
            return mpq(value)
        if kind is Decimal:
            return mpq(*value.as_integer_ratio())
        if kind is Fraction and type(value.numerator) is int and type(value.denominator) is int:
            return mpq(value)
        return mpq(_q(value))
    return to_mpq


def _exact_ops(gmp):
    if gmp is None:
        return _q, _ZERO, _ONE
    mpq = gmp.mpq
    return _mpq_converter(mpq), mpq(0), mpq(1)


def _resolve_sum(acc):
    return acc.total() if type(acc) is CarrySum else acc


def shares(prepared, capacity, dt, *, cancel=None):
    """From the low stage's prepared rows: each fitted face's range share, each cell's fitted-face count, and the
    exact two-point rows (ordered keys and one-value bounds) of the faces at share 0, in the low row's key order."""
    from atlas_tectonics._exact_runtime import selected
    gmp = selected.library()
    q, zero, one = _exact_ops(gmp)
    poll = None if cancel is None else lambda: _check(cancel)
    dtq = q(dt)
    cells = len(capacity)
    count = [0]*cells
    conductance = [CarrySum(zero, check=poll) for _ in range(cells)] if gmp is None else [zero]*cells
    for row in prepared['rows']:
        _check(cancel)
        if row['kind'] != 'power':
            g = q(row['conductance'])
            for i, _ in row['owners']:
                c = count[i] + 1
                count[i] = c
                if gmp is None or c > _CARRY_THRESHOLD:
                    if gmp is not None and c == _CARRY_THRESHOLD + 1:
                        cs = CarrySum(zero, check=poll)
                        cs.add(conductance[i])
                        conductance[i] = cs
                    conductance[i].add(g)
                else:
                    conductance[i] += g
    cell_share = {}

    def share_of(i):
        entry = cell_share.get(i)
        if entry is None:
            conductance[i] = total_g = _resolve_sum(conductance[i])
            s = q(capacity[i])/(dtq*total_g)
            if s <= RANGE_LOW:
                entry = (zero, _ZERO)
            elif s >= RANGE_HIGH:
                entry = (one, _ONE)
            else:
                r = (s - RANGE_LOW)/(RANGE_HIGH - RANGE_LOW)
                entry = (r, r if gmp is None else reduced_fraction(r))
            cell_share[i] = entry
        return entry

    face_share, low_rows, exact_rows = {}, {}, {}
    for row in prepared['rows']:
        _check(cancel)
        if row['kind'] == 'power':
            continue
        fid = row['face_id']
        owners = row['owners']
        if len(owners) == 2:
            a, b = share_of(owners[0][0]), share_of(owners[1][0])
            r = a[1] if a[0] <= b[0] else b[1]
        elif len(owners) == 1:
            r = share_of(owners[0][0])[1]
        else:
            r = min((share_of(i) for i, _ in owners), key=itemgetter(0))[1]
        face_share[fid] = r
        low_rows[fid] = weights = row['weights']
        if not r:
            exact_rows[fid] = dict(ordered_keys=[key for key, _ in weights],
                                   bounds={key: (w, w) for key, w in weights})
    return dict(face_share=face_share, counts=count, low_rows=low_rows, exact_rows=exact_rows)


SMALL_BITS = 1800      # #68 Wave 2: Decimal division is faster below this size, GMP's dec above it


def apply(system, plan, capacity, dt, boundary, *, cancel=None):
    """A new rounded system with the guard and the range blend applied to the certified one, and the three counts.
    The certified system is not changed; its witness is kept whole inside the new one, marked as derived."""
    from atlas_tectonics._exact_runtime import selected
    from atlas_tectonics._private.integration.heat.rational_decimal_kernel import dec
    gmp = selected.library()
    q, zero, one = _exact_ops(gmp)
    poll = None if cancel is None else lambda: _check(cancel)
    prec, rounding, emin, emax, clamp = system.context_signature
    dtq, counts, face_share, low_rows = q(dt), plan['counts'], plan['face_share'], plan['low_rows']
    rows, changed = list(system.rows), set()
    no_fit = blended = cut = 0
    cap_q, boundary_q = {}, {}

    def cap_of(i):
        val = cap_q.get(i)
        if val is None:
            val = cap_q[i] = q(capacity[i])
        return val

    def boundary_of(key):
        val = boundary_q.get(key)
        if val is None:
            val = boundary_q[key] = q(boundary[key][1])
        return val

    with localcontext() as context:
        context.prec, context.rounding, context.Emin, context.Emax, context.clamp = prec, rounding, emin, emax, clamp

        def r80(val):
            # same value and flags either way; dec pays off past ~1,850-2,000 bits (measured single-core), so
            # Decimal division stays below SMALL_BITS
            if gmp is None:
                return Decimal(val.numerator)/Decimal(val.denominator)
            if max(val.numerator.bit_length(), val.denominator.bit_length()) <= SMALL_BITS:
                return Decimal(int(val.numerator))/Decimal(int(val.denominator))
            return dec(val, context=context, cancelled=poll, _gmp=gmp)

        for f, face in enumerate(rows):
            _check(cancel)
            r = face_share.get(face.face_id)
            if r is None:                                   # a prescribed-power face: exact row, untouched
                continue
            if not r:
                no_fit += 1                                 # its row is already the exact low row
                continue
            rq = q(r)
            blended += rq < one
            size_acc = CarrySum(zero, check=poll) if (gmp is None or len(face.weights) > _CARRY_THRESHOLD) else zero
            for (kind, _), w in face.weights:
                if kind in ('cell', 'wall'):
                    term = abs(q(w))
                    if type(size_acc) is CarrySum:
                        size_acc.add(term)
                    else:
                        size_acc += term
            size = _resolve_sum(size_acc)
            phi = rq
            if size:
                dtq_size = dtq*size
                phi = min(rq, min(cap_of(i)/(counts[i]*dtq_size) for i, _ in face.owners)/GUARD)
            cut += phi < rq
            if phi == one:
                continue
            # shortcut: proved for a prescribed power of nought only, reopen the design before a route prescribes another
            one_minus_phi = one - phi
            mix = {}
            for key, w in low_rows[face.face_id]:
                prev = mix.get(key)
                term = one_minus_phi*q(w)
                mix[key] = term if prev is None else prev + term
            for key, w in face.weights:
                prev = mix.get(key)
                term = phi*q(w)
                mix[key] = term if prev is None else prev + term
            rows[f] = replace(face, weights=tuple((key, r80(v)) for key, v in mix.items()))
            changed.update(i for i, _ in face.owners)
        operator, wall = list(system.operator), list(system.wall)
        if changed:
            incident = {c: [] for c in changed}
            for face in rows:
                for i, sign in face.owners:
                    if i in incident:
                        incident[i].append((sign, face))
            for c in sorted(changed):
                _check(cancel)
                use_carry = gmp is None or len(incident[c]) > _CARRY_THRESHOLD
                entries = {}
                rhs = CarrySum(zero, check=poll) if use_carry else zero
                for sign, face in incident[c]:
                    for (kind, key), w in face.weights:
                        qw = q(w)
                        term = qw if sign == 1 else (-qw if sign == -1 else sign*qw)
                        if kind == 'cell':
                            prev = entries.get(key)
                            if not use_carry:
                                entries[key] = term if prev is None else prev + term
                            elif prev is None:
                                entries[key] = term
                            elif type(prev) is CarrySum:
                                prev.add(term)
                            else:
                                cs = CarrySum(zero, check=poll)
                                cs.add(prev)
                                cs.add(term)
                                entries[key] = cs
                        else:
                            wall_term = term*boundary_of(key)
                            if use_carry:
                                rhs.add(wall_term)
                            else:
                                rhs += wall_term
                resolved = ((j, _resolve_sum(v)) for j, v in sorted(entries.items()))
                operator[c] = tuple((j, r80(v)) for j, v in resolved if v)
                wall[c] = r80(_resolve_sum(rhs))
    result = dict(schema=SCHEMA, range=[RANGE_LOW, RANGE_HIGH], guard=GUARD, faces_no_fit=no_fit,
                  faces_blended_by_range=blended, faces_cut_by_guard=cut)
    witness = '{"certified":' + system.witness_json + ',"small_cell_rule":' + json.dumps(result, sort_keys=True) + '}'
    derived = replace(system, operator=tuple(operator), wall=tuple(wall), rows=tuple(rows),
                      exact_operator_nnz=sum(map(len, operator)), witness_json=witness)
    return derived, dict(faces_no_fit=no_fit, faces_blended_by_range=blended, faces_cut_by_guard=cut)
