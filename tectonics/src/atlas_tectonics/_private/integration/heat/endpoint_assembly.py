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
from decimal import Decimal as D, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as Q
import json
import sys

from atlas_shared.errors import AtlasError
from atlas_tectonics._private.integration.heat.finish_arithmetic import tree_sum
from atlas_tectonics._private.integration.heat.rational_decimal_kernel import dec
from atlas_tectonics._private.integration.heat.decimal_sparse_core import CallerInventory, OwnedSolve, RoundedFace, RoundedSystem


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


def _rounded(bounds, label, gmp, cancel=None):
    # dec: the same Decimal, tuple and flags as Decimal(n)/Decimal(d) in the current context.
    lo, hi = bounds
    lower = dec(lo, cancelled=cancel)
    upper = lower if lo == hi else dec(hi, cancelled=cancel)    # an equal pair is decoded once
    if not lower.is_finite() or not upper.is_finite() or lower != upper:
        raise UnresolvedRounding(label+': endpoint Decimal-80 rounding differs or is nonfinite')
    if lo == hi:
        return lower
    if not lower:
        raise UnresolvedRounding(label+': non-singleton zero is not an exact-zero proof')
    centre = _q(lower, gmp)
    for neighbour in (lower.next_minus(), lower.next_plus()):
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


def _fold(terms, zero, cancel):
    check = lambda: _check(cancel)
    lower = tree_sum(len(terms[0]), terms[0].__getitem__, zero, check)
    return lower, lower if terms[1] is None else tree_sum(len(terms[1]), terms[1].__getitem__, zero, check)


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
        certified_rows, face_ids = [], set()
        for row in rows:
            _check(cancel)
            fid = row['face_id']
            owners = tuple(tuple(owner) for owner in row['owners'])
            keys = tuple(tuple(key) for key in row['ordered_keys'])
            face_ids.add(fid)
            weights = []
            for key in keys:
                _check(cancel)
                kind, index = key
                bounds = tuple(_q(value, gmp) for value in row['bounds'][key])
                weights.append((key, _rounded(bounds, 'face '+fid, gmp, cancel)))
                for owner, sign in owners:
                    _check(cancel)
                    if kind == 'cell':
                        terms = op[owner].get(index)
                        if terms is None:
                            terms = op[owner][index] = [[], None]
                        _defer(terms, _scale(bounds, sign))
                    else:
                        _defer(wall[owner], _scale(bounds, sign*exact_boundary[index]))
            certified_rows.append(CertifiedFace(fid, owners, tuple(weights)))
        rounded_op = []
        for i, row in enumerate(op):
            entries = []
            for j in sorted(row):
                _check(cancel)
                bounds = _fold(row.pop(j), zero[0], cancel)
                if bounds == zero:
                    continue
                entries.append((j, _rounded(bounds, 'operator '+str((i, j)), gmp, cancel)))
            rounded_op.append(tuple(entries))
        rounded_wall = []
        for i, terms in enumerate(wall):
            _check(cancel)
            bounds = _fold(terms, zero[0], cancel)
            terms.clear()
            rounded_wall.append(_rounded(bounds, 'wall '+str(i), gmp, cancel))
        return CertifiedAssembly(cell_count, tuple(rounded_op), tuple(rounded_wall), tuple(certified_rows),
            sum(map(len, rounded_op)), context_signature(context), boundary_identity,
            witness_json)
