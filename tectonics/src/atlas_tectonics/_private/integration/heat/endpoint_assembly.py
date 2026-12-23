"""Private endpoint assembly, independent of experiment/control imports.

Given CALLER-PROVED rational enclosures, accumulate exact GMP endpoints across
all physical faces BEFORE Decimal-80 HALF_EVEN operator/wall rounding. Face
weights are separately rounded in their original order. Only singleton exact
zero is deleted. Ambiguous rounding/ties/non-singleton zero explicitly refuse.
This is the frozen assembler's arithmetic, not midpoint or per-face-rounded
assembly. Unknown terminating Decimal quantum is not certified by an interval.

Imports are stdlib/private-stdlib only; selected GMP is gated at invocation.
The required diagnostic inventory reserves caller-declared bytes, NOT a proved
bound for dynamic GMP denominators, gcd scratch, Decimal/JSON conversion or
retained objects. No production entry point or complete admission is claimed.
Those workset bounds remain an explicit integration seam. Imports/allocator
baseline and already allocated inputs need separate caller headroom/admission.
"""
from concurrent.futures import CancelledError
from dataclasses import dataclass
from decimal import Decimal as D, ROUND_HALF_EVEN, getcontext, localcontext
from fractions import Fraction as Q
import json
import sys

from atlas_shared.errors import AtlasError
from atlas_tectonics._private.integration.heat.finish_arithmetic import Arithmetic, tree_sum
from atlas_tectonics._private.integration.heat.rational_decimal_kernel import dec
from atlas_tectonics._private.integration.heat.decimal_sparse_core import CallerInventory, OwnedSolve, RoundedFace, RoundedSystem


# Directed sums of at most a few hundred terms: 54 bits past the 266 that 80 digits hold.
SUM_BITS = 320


class UnresolvedRounding(ValueError, AtlasError):
    """The interval does not prove the required exact Decimal rounding."""


@dataclass(frozen=True)
class CertifiedFace:
    face_id: str
    owners: tuple
    weights: tuple


@dataclass(frozen=True)
class CertifiedAssembly:
    cells: int
    operator: tuple
    wall: tuple
    rows: tuple
    exact_operator_nnz: int
    context_signature: tuple
    boundary_signature: tuple
    witness_json: str
    interval_validity: str = 'CALLER_WITNESSED_NOT_REPROVED_BY_ASSEMBLER'
    inventory_coverage_certified: bool = False
    native_workbudget_admitted: bool = False


@dataclass(frozen=True)
class DiagnosticInventory:
    """Explicit private allowance; no inference that its sizes are sufficient.

    input_bytes covers all retained source rows/endpoints/metadata and boundary.
    work_bytes covers simultaneous exact accumulators/operands/intermediates,
    native scratch, Python/Decimal conversion and witness JSON generations.
    result_bytes covers certificate AND any rounded-system view simultaneously.
    Full prospective derivation is intentionally NOT asserted by these fields.
    """
    input_bytes: int
    work_bytes: int
    result_bytes: int
    justification: str

    _count_refusal = 'Explicit positive input, exact/Decimal work and result allowances required'
    _justification_refusal = 'Explicit diagnostic inventory justification required'
    _overflow_refusal = 'Diagnostic inventory exceeds addressable storage'
    total = CallerInventory.total


class OwnedAssembly(OwnedSolve):
    """Certificate owner using the existing private result/traceback lease.

    Borrowed certificate and rounded-system view must not outlive this owner.
    Its full declared allowance remains charged until all such values are
    dropped/transferred and the owner is closed; no transient-release estimate.
    """

    def rounded_system(self, boundary, *, cancel=None):
        """Bind exact observations BEFORE exposing the numerical-only view.

        Unlike the sparse core's binary64 signature, this checks exact rational
        boundary identity too. Caller inventory must include the view's new
        face/tuple containers. Keep this owner alive while the view is borrowed.
        """
        _check(cancel)
        value = self.value
        self._workspace.checkpoint()
        _library()
        rows = []
        for row in value.rows:
            _check(cancel)
            rows.append(RoundedFace(row.face_id, row.owners, row.weights))
        numerical_signature = tuple((key, kind, public)
                                    for key, kind, _, public in value.boundary_signature)
        return RoundedSystem(value.cells, value.operator, value.wall, tuple(rows),
            value.exact_operator_nnz, value.context_signature, numerical_signature,
            value.witness_json)


def _library():
    from atlas_tectonics._exact_runtime import selected
    result = selected.library()
    return result


def _q(value, gmp):
    kind = type(value)
    if kind is gmp.mpq:
        return value
    if kind is D:
        try:
            return gmp.mpq(*value.as_integer_ratio())
        except (TypeError, ValueError, OverflowError, ZeroDivisionError) as error:
            raise ValueError('Finite exact rational endpoint/value required') from error
    if kind is Q:
        return gmp.mpq(value.numerator, value.denominator)
    if kind is int:
        return gmp.mpq(value)
    if isinstance(value, gmp.mpq):
        return value
    try:
        value = Q(value)
    except (TypeError, ValueError, OverflowError, ZeroDivisionError) as error:
        raise ValueError('Finite exact rational endpoint/value required') from error
    return gmp.mpq(value.numerator, value.denominator)


def _check(cancel):
    if cancel is not None and cancel():
        raise CancelledError('Certified interval assembly cancelled')


def context_signature(context):
    return (context.prec, context.rounding, context.Emin, context.Emax, context.clamp)


def _boundary_signature(boundary, gmp, cancel):
    result = []
    for key, (kind, value) in boundary.items():
        _check(cancel)
        public = D.from_float(float(value))
        result.append((key, kind, _q(value, gmp), public))
    return tuple(sorted(result))


def _clear_of_ties(lower, neighbours, lo, hi):
    """Whether [lo, hi], whose ends both round to ``lower``, is proved to touch no rounding tie without building one.

    W5-7 part 4. Rounding to nearest is monotone, so a tie the interval touches is one of its ends. A tie is half
    the sum of ``lower`` and a neighbour, so in lowest terms its denominator is at most 2*10**places; an end whose
    reduced denominator is larger is no tie. False decides nothing: the caller then builds the two midpoints."""
    if getcontext().rounding != ROUND_HALF_EVEN or not (neighbours[0].is_finite() and neighbours[1].is_finite()):
        return False
    places = -min(lower.as_tuple().exponent, neighbours[0].as_tuple().exponent, neighbours[1].as_tuple().exponent)
    widest = 2*10**max(0, places)
    return lo.denominator > widest and hi.denominator > widest


def _rounded(bounds, label, gmp, cancel=None, *, poll_neighbours=False):
    # dec: the same Decimal, tuple and flags as Decimal(n)/Decimal(d) in the current context.
    lo, hi = bounds
    lower = dec(lo, cancelled=cancel, _gmp=gmp)
    equal = lo is hi or lo == hi
    upper = lower if equal else dec(hi, cancelled=cancel, _gmp=gmp)    # an equal pair is decoded once
    if not lower.is_finite() or not upper.is_finite() or lower != upper:
        raise UnresolvedRounding(label+': endpoint Decimal-80 rounding differs or is nonfinite')
    if equal:
        return lower
    if not lower:
        raise UnresolvedRounding(label+': non-singleton zero is not an exact-zero proof')
    neighbours = lower.next_minus(), lower.next_plus()
    if _clear_of_ties(lower, neighbours, lo, hi):
        if poll_neighbours:
            _check(cancel)
            _check(cancel)            # match the two polls of the neighbour loop below
        return lower
    centre = _q(lower, gmp)
    for neighbour in neighbours:
        if poll_neighbours:
            _check(cancel)
        if neighbour.is_finite():
            midpoint = (centre+_q(neighbour, gmp))/2
            if lo <= midpoint <= hi:
                raise UnresolvedRounding(label+': non-singleton interval touches a rounding tie')
    return lower


def _scale(bounds, value):
    lo, hi = bounds
    return (lo*value, hi*value) if value >= 0 else (hi*value, lo*value)


def _add(left, right):
    return (left[0]+right[0], left[1]+right[1])


def _defer(terms, bounds):
    # Exact terms are summed once, at the end. The upper list exists only once a term is a proper interval.
    lo, hi = bounds
    if terms[1] is None and lo != hi:
        terms[1] = terms[0][:]
    terms[0].append(lo)
    if terms[1] is not None:
        terms[1].append(hi)


def _fold_terms(items, zero, check):
    count = len(items)
    if count == 0:
        return zero
    if count == 1:
        return items[0]
    if count == 2:
        left, right = items[0], items[1]
        if check is not None:
            check()
        return left+right
    return tree_sum(count, items.__getitem__, zero, check)


def _fold(terms, zero, cancel):
    check = None if cancel is None else (lambda: _check(cancel))
    lower = _fold_terms(terms[0], zero, check)
    return lower, lower if terms[1] is None else _fold_terms(terms[1], zero, check)


def _rounded_sum(terms, arithmetic, gmp, cancel):
    """The Decimal ``_rounded(_fold(terms))`` gives, from an outward enclosure of the sum, or None: the enclosure
    does not settle it. A sum the enclosure cannot tell from zero, from a tie or from its own Decimal stays exact."""
    lower, upper = terms[0], terms[0] if terms[1] is None else terms[1]
    if len(lower) < 2:
        return None
    total = arithmetic.zero, arithmetic.zero
    for term in zip(lower, upper, strict=True):
        total = arithmetic.add(total, term)
    bounds = lo, hi = gmp.mpq(total[0]), gmp.mpq(total[1])
    try:
        word = _rounded(bounds, '', gmp, cancel)
    except UnresolvedRounding:
        return None
    # A sum that is a Decimal, zero too, keeps the exact route's shorter coefficient.
    return None if lo <= _q(word, gmp) <= hi else word


def assemble(rows, cell_count, boundary, *, witness, budget,
             inventory, cancel=None):
    """Return OwnedAssembly, not an unowned production-issued certificate.

    Row schema and arithmetic match the frozen assembler: face_id, one/two
    opposite owners, ordered_keys, and complete exact lower/upper bounds.
    Wall/power keys must match their declared temperature/power observation;
    observations use the globally oriented solver convention. Public outward-
    power conversion is still caller responsibility.
    Witness/source metadata are required but their truth is NOT inferred.
    All metadata serialisation and coefficient arithmetic occur after reserving
    the explicit diagnostic allowance; it is not a derived arithmetic ceiling.
    """
    _check(cancel)
    amount = inventory.total()
    gmp = _library()
    # Only after selected-backend gate; no probe/test dependency path.
    from atlas_tectonics._private.integration.heat import gmp_resources as resources
    workspace = resources.OwnedWorkspace(budget, amount,
        category='heat-interval-assembly-private', cancelled=cancel)
    workspace.__enter__()
    try:
        result = _assemble(rows, cell_count, boundary, witness=witness,
                           cancel=cancel, gmp=gmp)
        return OwnedAssembly(result, workspace)
    except BaseException:
        workspace.__exit__(*sys.exc_info())
        raise


def _assemble(rows, cell_count, boundary, *, witness, cancel, gmp):
    witness_json = json.dumps(witness, sort_keys=True, separators=(',', ':'), allow_nan=False)
    boundary_identity = _boundary_signature(boundary, gmp, cancel)
    with localcontext() as context:
        context.prec, context.rounding = 80, ROUND_HALF_EVEN
        zero = (gmp.mpq(0), gmp.mpq(0))
        exact_boundary = {key: value for key, _, value, _ in boundary_identity}
        op = [{} for _ in range(cell_count)]
        wall = [[[], None] for _ in range(cell_count)]
        certified_rows = []
        for row in rows:
            _check(cancel)
            fid = row['face_id']
            owners = tuple(tuple(owner) for owner in row['owners'])
            keys = tuple(tuple(key) for key in row['ordered_keys'])
            row_bounds = row['bounds']
            weights = []
            for key in keys:
                _check(cancel)
                kind, index = key
                p0, p1 = row_bounds[key]
                q0 = _q(p0, gmp)
                bounds = (q0, q0 if p0 is p1 else _q(p1, gmp))
                try:
                    word = _rounded(bounds, '', gmp, cancel)
                except UnresolvedRounding as error:
                    error.args = ('face '+fid+error.args[0],)
                    raise
                weights.append((key, word))
                for owner, sign in owners:
                    _check(cancel)
                    if kind == 'cell':
                        terms = op[owner].get(index)
                        if terms is None:
                            terms = op[owner][index] = [[], None]
                        scaled = bounds if sign == 1 else ((-bounds[1], -bounds[0]) if sign == -1 else _scale(bounds, sign))
                        _defer(terms, scaled)
                    else:
                        bval = exact_boundary[index]
                        if bval:
                            factor = bval if sign == 1 else (-bval if sign == -1 else sign*bval)
                            _defer(wall[owner], _scale(bounds, factor))
            certified_rows.append(CertifiedFace(fid, owners, tuple(weights)))
        arithmetic = Arithmetic(SUM_BITS, cancel)
        rounded_op = []
        for i, row in enumerate(op):
            entries = []
            for j in sorted(row):
                _check(cancel)
                terms = row.pop(j)
                word = _rounded_sum(terms, arithmetic, gmp, cancel)
                if word is None:
                    bounds = _fold(terms, zero[0], cancel)
                    if bounds == zero:
                        continue
                    try:
                        word = _rounded(bounds, '', gmp, cancel)
                    except UnresolvedRounding as error:
                        error.args = ('operator '+str((i, j))+error.args[0],)
                        raise
                entries.append((j, word))
            rounded_op.append(tuple(entries))
        rounded_wall = []
        for i, terms in enumerate(wall):
            _check(cancel)
            word = _rounded_sum(terms, arithmetic, gmp, cancel)
            if word is None:
                bounds = _fold(terms, zero[0], cancel)
                try:
                    word = _rounded(bounds, '', gmp, cancel)
                except UnresolvedRounding as error:
                    error.args = ('wall '+str(i)+error.args[0],)
                    raise
            terms.clear()
            rounded_wall.append(word)
        return CertifiedAssembly(cell_count, tuple(rounded_op), tuple(rounded_wall), tuple(certified_rows),
            sum(map(len, rounded_op)), context_signature(context), boundary_identity,
            witness_json)
