"""Staged exact heat certificates, no experiment/control imports.

Numerical extraction of the already-tested exact rank, fraction-free functional,
directed interval and singleton-moment kernels. Same original constraints,
canonical witness, declared precision ladder and conservative refusals.
This file is outside the native package and is NOT native resource admission.
The caller still owes prospective limb/MPFR/container and retained-result funding.
Selected GMP is required only for method calls; Python-backend import is safe.
"""
from concurrent.futures import CancelledError
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from functools import lru_cache
from operator import index
import sys
from time import perf_counter

from atlas_tectonics._exact_runtime import selected
from atlas_tectonics._private.integration.heat import certification_resources as INVENTORY
from atlas_tectonics._private.integration.heat import decimal_sparse_core as P
from atlas_tectonics._private.integration.heat import rational_decimal_kernel as DECIMAL
from atlas_tectonics._private.integration.heat import low_ledger_inventory as L

G = selected.library()  # Process-constant selected library; never imports a new backend.
PRIME = (1 << 61)-1
PRECISIONS = (320, 640, 1280, 2560)


def _require_gmp():
    if G is None:
        raise RuntimeError('Certified composed heat requires the selected sealed GMP backend')


def qhex(q):
    _require_gmp()
    q = G.mpq(q)
    return [q.numerator.digits(16), q.denominator.digits(16)]


def _rank_q(value):
    if isinstance(value, G.mpq):
        return value
    return G.mpq(index(value.numerator), index(value.denominator))


def _reduce_reference(matrix, target, *, cancelled=None, evidence=None):
    """Return exact reduced matrix/target or a verified incompatibility witness.

    Compatible output includes `independent_columns`, `matrix`, `target` and
    `column_coordinates` (C, shaped rank x original-column-count). Rank zero
    has empty reduced rows/target; callers must use the exact zero correction,
    not call a nonsingular interval solver. Evidence contains JSON-safe counts.
    Original observation row order is preserved in the reduced matrix.
    """
    _require_gmp()
    began = perf_counter()
    audit = {} if evidence is None else evidence
    audit.update(status='RUNNING', algorithm='primitive-rectangular-Bareiss-plus-integer-original-column-certificate',
        gram_constructed=False, row_lcm_max_bits=0, initial_integer_max_bits=0,
        peak_integer_bits=0, integer_updates=0, exact_divisions=0,
        verified_dependent_columns=0, native_workbudget_admitted=False,
        certificate_integer_products=0, certificate_scale_max_bits=0,
        target_scale_bits=0, certificate_rational_accumulator_operations=0)

    def check(phase, row=None, column=None):
        audit.update(phase=phase, row=row, column=column)
        if cancelled is not None and cancelled():
            raise CancelledError('Observation rank reduction cancelled at '+phase)

    def bits(value):
        return abs(value).bit_length()

    try:
        check('input')
        m, n = len(matrix), len(target)
        original, rows, original_primitive = [], [], []
        right = [_rank_q(value) for value in target]
        for i, row in enumerate(matrix):
            check('denominator-row', i)
            values, denominator = [], G.mpz(1)
            for j, value in enumerate(row):
                check('denominator-element', i, j)
                value = _rank_q(value)
                values.append(value)
                denominator = G.lcm(denominator, value.denominator)
            original.append(values)
            audit['row_lcm_max_bits'] = max(audit['row_lcm_max_bits'], bits(denominator))
            integers, content = [], G.mpz(0)
            for j, value in enumerate(values):
                check('integer-element', i, j)
                integer = value.numerator*(denominator//value.denominator)
                integers.append(integer)
                content = G.gcd(content, integer)
            if content > 1:
                for j, value in enumerate(integers):
                    check('primitive-element', i, j)
                    integers[j] = value//content
            original_primitive.append(tuple(integers))
            rows.append(integers)
            audit['initial_integer_max_bits'] = max(audit['initial_integer_max_bits'], max(map(bits, integers)))
        audit['peak_integer_bits'] = audit['initial_integer_max_bits']
        pivots, previous = [], G.mpz(1)
        for column in range(n):
            rank = len(pivots)
            check('pivot', rank, column)
            found = next((i for i in range(rank, m) if rows[i][column]), None)
            if found is None:
                continue
            rows[rank], rows[found] = rows[found], rows[rank]
            pivot = rows[rank][column]
            for i in range(rank+1, m):
                check('elimination-row', i, column)
                coefficient = rows[i][column]
                for j in range(column+1, n):
                    check('elimination-element', i, j)
                    numerator = pivot*rows[i][j]-coefficient*rows[rank][j]
                    audit['peak_integer_bits'] = max(audit['peak_integer_bits'], bits(numerator))
                    if previous != 1:
                        quotient, remainder = divmod(numerator, previous)
                        audit['exact_divisions'] += 1
                    else:
                        quotient = numerator
                    rows[i][j] = quotient
                    audit['integer_updates'] += 1
                rows[i][column] = G.mpz(0)
            pivots.append(column)
            previous = pivot
            if len(pivots) == m:
                break
        rank = len(pivots)
        audit.update(rank=rank, observations=m, polynomial_columns=n, independent_columns=pivots[:])
        coordinates = [[G.mpq(int(column == pivot)) for column in range(n)] for pivot in pivots]
        independent = set(pivots)
        target_denominator, target_integer = G.mpz(1), []
        if rank < n:
            for j, value in enumerate(right):
                check('target-denominator', column=j)
                target_denominator = G.lcm(target_denominator, value.denominator)
            audit['target_scale_bits'] = bits(target_denominator)
            for j, value in enumerate(right):
                check('target-integer', column=j)
                target_integer.append(value.numerator*(target_denominator//value.denominator))
        for column in range(n):
            if column in independent:
                continue
            check('dependency-back-substitution', column=column)
            weights = [G.mpq(0)]*rank
            for i in range(rank-1, -1, -1):
                check('dependency-row', i, column)
                value = G.mpq(rows[i][column])
                for j in range(i+1, rank):
                    check('dependency-element', i, column)
                    value -= rows[i][pivots[j]]*weights[j]
                weights[i] = value/rows[i][pivots[i]]
            coefficient_denominator = G.mpz(1)
            for j, value in enumerate(weights):
                check('coefficient-denominator', j, column)
                coefficient_denominator = G.lcm(coefficient_denominator, value.denominator)
            integer_weights = []
            for j, value in enumerate(weights):
                check('coefficient-integer', j, column)
                integer_weights.append(value.numerator*(coefficient_denominator//value.denominator))
            audit['certificate_scale_max_bits'] = max(audit['certificate_scale_max_bits'],
                                                       bits(coefficient_denominator))
            for i, row in enumerate(original_primitive):
                check('original-integer-column-certificate', i, column)
                value = G.mpz(0)
                for j, pivot in enumerate(pivots):
                    check('original-integer-column-element', i, column)
                    value += row[pivot]*integer_weights[j]
                    audit['certificate_integer_products'] += 1
            audit['verified_dependent_columns'] += 1
            residual_integer = target_integer[column]*coefficient_denominator
            for j, pivot in enumerate(pivots):
                check('target-integer-certificate', j, column)
                residual_integer -= target_integer[pivot]*integer_weights[j]
                audit['certificate_integer_products'] += 1
            residual = G.mpq(residual_integer, target_denominator*coefficient_denominator)
            if residual:
                witness = [G.mpq(0)]*n
                witness[column] = G.mpq(1)
                for pivot, value in zip(pivots, weights, strict=True):
                    witness[pivot] = -value
                audit.update(status='EXACT_INCOMPATIBLE', incompatible_column=column,
                    null_witness_verified=True, target_witness_numerator_bits=bits(residual.numerator),
                    target_witness_denominator_bits=bits(residual.denominator))
                return dict(compatible=False, rank=rank, independent_columns=pivots,
                            null_witness=witness, target_witness=residual, evidence=audit)
            for i, value in enumerate(weights):
                coordinates[i][column] = value
        check('complete')
        audit.update(status='EXACT_COMPATIBLE', original_column_identities_exact=True,
                     all_target_dependencies_exact=True, minimum_norm_weights_unchanged=True)
        return dict(compatible=True, rank=rank, independent_columns=pivots,
                    matrix=[[row[j] for j in pivots] for row in original],
                    target=[right[j] for j in pivots], column_coordinates=coordinates, evidence=audit)
    except CancelledError:
        audit['status'] = 'CANCELLED'
        raise
    finally:
        audit['seconds'] = perf_counter()-began


def reduce_observations(matrix, target, *, cancelled=None, evidence=None):
    _require_gmp()
    began = perf_counter()
    audit = {} if evidence is None else evidence
    audit.update(status='RUNNING', algorithm='modular-minor-square-Bareiss-integer-backsub',
                 gram_constructed=False, native_workbudget_admitted=False,
                 modular_prime=PRIME, modular_rank_is_only_lower_bound=True,
                 exact_divisions=0, integer_updates=0, peak_integer_bits=0,
                 certificate_integer_products=0, fallback_used=False)

    def check(phase, row=None, column=None):
        audit.update(phase=phase, row=row, column=column)
        if cancelled is not None and cancelled():
            raise CancelledError('Modular observation reduction cancelled at '+phase)

    def exact_divide(numerator, denominator):
        quotient, remainder = divmod(numerator, denominator)
        audit['exact_divisions'] += 1
        return quotient

    def fallback(reason):
        audit.update(fallback_used=True, fallback_reason=reason)
        details = {}
        result = _reduce_reference(matrix, target, cancelled=cancelled, evidence=details)
        audit.update(status=details['status'], fallback_evidence=details, rank=result['rank'],
                     independent_columns=result['independent_columns'])
        result['evidence'] = audit
        return result

    try:
        check('input')
        m, n = len(matrix), len(target)
        original, primitive = [], []
        right = list(map(_rank_q, target))
        for i, row in enumerate(matrix):
            check('denominator-row', i)
            values, denominator = list(map(_rank_q, row)), G.mpz(1)
            for j, value in enumerate(values):
                check('denominator-element', i, j)
                denominator = G.lcm(denominator, value.denominator)
            integers, content = [], G.mpz(0)
            for j, value in enumerate(values):
                check('primitive-element', i, j)
                integer = value.numerator*(denominator//value.denominator)
                integers.append(integer)
                content = G.gcd(content, integer)
            if content > 1:
                integers = [value//content for value in integers]
            original.append(values)
            primitive.append(integers)
            audit['peak_integer_bits'] = max(audit['peak_integer_bits'],
                                             max(value.bit_length() for value in integers))
        modular = []
        for i, row in enumerate(primitive):
            check('modular-conversion', i)
            modular.append([int(value % PRIME) for value in row])
        row_ids, pivots = list(range(m)), []
        for column in range(n):
            rank = len(pivots)
            check('modular-pivot', rank, column)
            found = next((i for i in range(rank, m) if modular[i][column]), None)
            if found is None:
                continue
            modular[rank], modular[found] = modular[found], modular[rank]
            row_ids[rank], row_ids[found] = row_ids[found], row_ids[rank]
            inverse = pow(modular[rank][column], -1, PRIME)
            for i in range(rank+1, m):
                coefficient = modular[i][column]*inverse % PRIME
                if coefficient:
                    for j in range(column+1, n):
                        check('modular-element', i, j)
                        modular[i][j] = (modular[i][j]-coefficient*modular[rank][j]) % PRIME
                modular[i][column] = 0
            pivots.append(column)
            if len(pivots) == m:
                break
        rank = len(pivots)
        selected = row_ids[:rank]
        dependent = [j for j in range(n) if j not in pivots]
        audit.update(rank=rank, observations=m, polynomial_columns=n,
                     independent_columns=pivots[:], selected_rows=selected,
                     modular_minor_nonzero=True, exact_elimination_rows=rank)
        coordinates = [[G.mpq(int(j == pivot)) for j in range(n)] for pivot in pivots]
        # At full column rank no compatibility constraints remain. Nonzero
        # modular determinant already proves exact rank, with no huge solve.
        if dependent:
            order = pivots+dependent
            rows = [[primitive[i][j] for j in order] for i in selected]
            previous = G.mpz(1)
            for k in range(max(0, rank-1)):
                check('square-pivot', k, k)
                pivot = rows[k][k]
                if not pivot:
                    return fallback('unexpected zero pivot in modularly nonsingular minor')
                for i in range(k+1, rank):
                    coefficient = rows[i][k]
                    for j in range(k+1, n):
                        check('elimination-element', i, j)
                        value = pivot*rows[i][j]-coefficient*rows[k][j]
                        audit['peak_integer_bits'] = max(audit['peak_integer_bits'], value.bit_length())
                        rows[i][j] = value if previous == 1 else exact_divide(value, previous)
                        audit['integer_updates'] += 1
                    rows[i][k] = G.mpz(0)
                previous = pivot
            determinant = rows[-1][rank-1] if rank else G.mpz(1)
            if not determinant:
                return fallback('unexpected singular selected minor')
            target_denominator = G.mpz(1)
            for j, value in enumerate(right):
                check('target-denominator', column=j)
                target_denominator = G.lcm(target_denominator, value.denominator)
            target_integer = [value.numerator*(target_denominator//value.denominator) for value in right]
            residuals = []
            for dependent_index, column in enumerate(dependent):
                numerators = [G.mpz(0)]*rank
                for i in range(rank-1, -1, -1):
                    check('integer-backsub-row', i, column)
                    value = determinant*rows[i][rank+dependent_index]
                    for j in range(i+1, rank):
                        check('integer-backsub-element', i, column)
                        value -= rows[i][j]*numerators[j]
                    numerators[i] = exact_divide(value, rows[i][i])
                # Remove a common factor once, not a rational gcd at every sum.
                common = determinant
                for i, value in enumerate(numerators):
                    check('dependency-content', i, column)
                    common = G.gcd(common, value)
                denominator = determinant//common
                numerators = [value//common for value in numerators]
                for i, row in enumerate(primitive):
                    value = G.mpz(0)
                    for j, pivot in enumerate(pivots):
                        check('original-integer-column-element', i, column)
                        value += row[pivot]*numerators[j]
                        audit['certificate_integer_products'] += 1
                    if value != row[column]*denominator:
                        return fallback('modular lower rank failed all-original-row column certificate')
                if any(value and pivot > column for value, pivot in zip(numerators, pivots, strict=True)):
                    return fallback('unlucky prime changed canonical independent-column order')
                residual_integer = target_integer[column]*denominator
                for j, pivot in enumerate(pivots):
                    check('target-integer-certificate', j, column)
                    residual_integer -= target_integer[pivot]*numerators[j]
                weights = [G.mpq(value, denominator) for value in numerators]
                residual = G.mpq(residual_integer, target_denominator*denominator)
                residuals.append(residual)
                for i, value in enumerate(weights):
                    coordinates[i][column] = value
            # Every original column is now certified. Examine target relations
            # in r2 order so its normalised incompatibility witness is preserved.
            for column, residual in zip(dependent, residuals, strict=True):
                check('target-final-certificate', column=column)
                if residual:
                    witness = [G.mpq(0)]*n
                    witness[column] = G.mpq(1)
                    for i, pivot in enumerate(pivots):
                        witness[pivot] = -coordinates[i][column]
                    audit.update(status='EXACT_INCOMPATIBLE', incompatible_column=column,
                                 null_witness_verified=True, original_column_identities_exact=True)
                    return dict(compatible=False, rank=rank, independent_columns=pivots,
                                null_witness=witness, target_witness=residual, evidence=audit)
        check('complete')
        audit.update(status='EXACT_COMPATIBLE', original_column_identities_exact=True,
                     all_target_dependencies_exact=True, minimum_norm_weights_unchanged=True)
        return dict(compatible=True, rank=rank, independent_columns=pivots,
                    matrix=[[row[j] for j in pivots] for row in original],
                    target=[right[j] for j in pivots], column_coordinates=coordinates, evidence=audit)
    except CancelledError:
        audit['status'] = 'CANCELLED'
        raise
    finally:
        audit['seconds'] = perf_counter()-began


def _functional_q(value):
    if isinstance(value, G.mpq):
        return value
    if hasattr(value, 'numerator') and hasattr(value, 'denominator'):
        return G.mpq(int(value.numerator), int(value.denominator))
    return G.mpq(value)


def functional_solve(matrix, rhs, *, cancelled=None, evidence=None):
    """Return exact GMP rationals, retaining the original free-variables-zero rule.

    ``cancelled()`` may raise or return true. A supplied evidence dict reports
    the current scalar phase, rank and measured integer-bit maxima; it is also
    populated on cancellation/incompatibility. The supplied evidence retains the rank; no unbounded global rank log is kept.
    """
    _require_gmp()
    began = perf_counter()
    audit = {} if evidence is None else evidence
    audit.update(status='RUNNING', algorithm='row-primitive-pivoted-Bareiss',
                 row_lcm_max_bits=0, initial_integer_max_bits=0,
                 peak_integer_bits=0, integer_updates=0, exact_divisions=0,
                 native_workbudget_admitted=False)

    def check(phase, row=None, column=None):
        audit.update(phase=phase, row=row, column=column)
        if cancelled is not None and cancelled():
            raise CancelledError('Exact face-functional solve cancelled at '+phase)

    def bits(value):
        return abs(value).bit_length()

    try:
        check('input')
        size = len(rhs)
        original, right, rows = [], [], []
        for i, (row, value) in enumerate(zip(matrix, rhs, strict=True)):
            check('denominator-row', i)
            rationals = []
            denominator = G.mpz(1)
            for j, element in enumerate([*row, value]):
                check('denominator-element', i, j)
                q = _functional_q(element)
                rationals.append(q)
                denominator = G.lcm(denominator, q.denominator)
            original.append(rationals[:-1])
            right.append(rationals[-1])
            audit['row_lcm_max_bits'] = max(audit['row_lcm_max_bits'], bits(denominator))
            integers, content = [], G.mpz(0)
            for j, q in enumerate(rationals):
                check('integer-element', i, j)
                integer = q.numerator*(denominator//q.denominator)
                integers.append(integer)
                content = G.gcd(content, integer)
            if content > 1:
                for j, integer in enumerate(integers):
                    check('primitive-row-element', i, j)
                    integers[j] = integer//content
            rows.append(integers)
            maximum = max(map(bits, integers), default=0)
            audit['initial_integer_max_bits'] = max(audit['initial_integer_max_bits'], maximum)
        audit['peak_integer_bits'] = audit['initial_integer_max_bits']
        pivots, previous = [], G.mpz(1)
        for column in range(size):
            rank = len(pivots)
            check('pivot', rank, column)
            found = None
            for i in range(rank, size):
                check('pivot-search-row', i, column)
                if rows[i][column]:
                    found = i
                    break
            if found is None:
                continue
            rows[rank], rows[found] = rows[found], rows[rank]
            pivot = rows[rank][column]
            for i in range(rank+1, size):
                check('elimination-row', i, column)
                coefficient = rows[i][column]
                # Even when coefficient is zero, the remaining row must be
                # scaled by pivot/previous. Skipping that row breaks Bareiss.
                for j in range(column+1, size+1):
                    check('elimination-element', i, j)
                    numerator = pivot*rows[i][j]-coefficient*rows[rank][j]
                    audit['peak_integer_bits'] = max(audit['peak_integer_bits'], bits(numerator))
                    if previous != 1:
                        check('exact-division-element', i, j)
                        quotient, remainder = divmod(numerator, previous)
                        audit['exact_divisions'] += 1
                    else:
                        quotient = numerator
                    rows[i][j] = quotient
                    audit['integer_updates'] += 1
                rows[i][column] = G.mpz(0)
            pivots.append(column)
            previous = pivot
        rank = len(pivots)
        inconsistent = False
        for i in range(rank, size):
            check('compatibility-row', i)
            if rows[i][-1]:
                inconsistent = True
        audit.update(dimension=size, rank=rank, pivot_columns=pivots[:], consistent=not inconsistent)
        if inconsistent:
            audit['status'] = 'EXACT_INCOMPATIBLE'
            raise ValueError(f'Face functional not representable: rank {rank}/{size}; exact integer-reduced inconsistency is nonzero')
        answer = [G.mpq(0)]*size
        for i, column in reversed(list(enumerate(pivots))):
            check('back-substitution-row', i, column)
            value = G.mpq(rows[i][-1])
            for j in range(column+1, size):
                check('back-substitution-element', i, j)
                value -= rows[i][j]*answer[j]
            answer[column] = value/rows[i][column]
        for i, (row, target) in enumerate(zip(original, right, strict=True)):
            check('original-residual-row', i)
            value = G.mpq(0)
            for j, (a, b) in enumerate(zip(row, answer, strict=True)):
                check('original-residual-element', i, j)
                value += a*b
            if value != target:
                raise ArithmeticError('Exact answer failed the original rational system')
        check('complete')
        audit.update(status='EXACT_COMPATIBLE', original_residual_exact_zero=True,
            free_variables_exact_zero=all(not answer[j] for j in range(size) if j not in pivots),
            answer_max_numerator_bits=max((bits(q.numerator) for q in answer), default=0),
            answer_max_denominator_bits=max((bits(q.denominator) for q in answer), default=0))
        return answer
    except CancelledError:
        audit['status'] = 'CANCELLED'
        raise
    finally:
        audit['seconds'] = perf_counter()-began


class InconsistentConstraints(ValueError):
    """A literal exact moment constraint contradicts feasibility."""


def _moment_q(value):
    try:
        return G.mpq(value)
    except (TypeError, ValueError, OverflowError, ZeroDivisionError) as error:
        raise ValueError('Finite exact-rational observation/target values required') from error


def forced_coefficients(matrix, target, *, cancelled=None, evidence=None, _support=None):
    """Return {observation row index: exact GMP rational} from singleton columns.

    This is a necessary-constraint screen, not a rank or feasibility proof.
    Multiple supported rows in a column yield no inference, even for t[j]=0.
    Evidence retains exact witnesses; its caller owns persistent encoding.
    """
    def check():
        if cancelled is not None and cancelled():
            raise CancelledError('Structural moment screen cancelled')

    _require_gmp()
    check()
    n = len(target)
    rhs = []
    for value in target:
        check()
        rhs.append(_moment_q(value))
    support, coefficients = ([None]*n if _support is None else _support), [G.mpq(0)]*n
    for i, row in enumerate(matrix):
        check()
        for j, value in enumerate(row):
            check()
            if _support is None:
                value = _moment_q(value)
                if value:
                    if support[j] is None:
                        support[j], coefficients[j] = i, value
                    else:
                        support[j] = -1  # Two or more nonzero rows; no inference.
            elif support[j] == i:
                coefficients[j] = _moment_q(value)
    audit = {} if evidence is None else evidence
    audit.update(method='exact-singleton-column-necessary-constraints', observation_rows=len(matrix),
                 polynomial_columns=n, rank_or_feasibility_certified=False,
                 coefficient_scope='observation coefficient before base jump and conversion',
                 zero_columns=[], witnesses=[], status='CHECKING')
    forced = {}
    for j, i in enumerate(support):
        check()
        if i is None:
            audit['zero_columns'].append(j)
            if rhs[j]:
                audit.update(status='INCONSISTENT_ZERO_COLUMN', conflicting_column=j)
                raise InconsistentConstraints('Zero observation column '+str(j)+' has a nonzero target')
        elif i >= 0:
            value = rhs[j]/coefficients[j]
            audit['witnesses'].append(dict(column=j, observation_index=i, coefficient=coefficients[j],
                                            target=rhs[j], forced_value=value))
            if i in forced and forced[i] != value:
                audit.update(status='INCONSISTENT_SINGLETON_WITNESSES', conflicting_observation_index=i)
                raise InconsistentConstraints('Singleton columns force conflicting coefficients for observation '+str(i))
            forced[i] = value
    check()
    audit.update(status='NECESSARY_FORCED_COEFFICIENTS_PROVED', forced_observation_count=len(forced))
    return forced




class Unresolved(ArithmeticError):
    """No certificate obtained; this does not establish singularity/error."""


def decimal80(q):
    q = G.mpq(q)
    with localcontext() as context:
        context.prec = 80
        context.rounding = ROUND_HALF_EVEN
        return Decimal(int(q.numerator))/Decimal(int(q.denominator))


def round_bounds(bounds):
    """Correctly round only if EVERY real in the closed enclosure agrees."""
    lo, hi = bounds
    a, b = decimal80(G.mpq(lo)), decimal80(G.mpq(hi))
    # Signed zero is conservatively distinguished; no tiny-value zero rule.
    if a != b or (a.is_zero() and a.is_signed() != b.is_signed()):
        raise Unresolved('Enclosure crosses a Decimal80 rounding boundary')
    return a


# H3: compiled interval dot batches (private_heat_compiled_dot_r1).
_H3_NAME = 'private_heat_compiled_dot_r1'
_h3_route = []  # per-process route choice
_enclosure_route = []  # per-process compiled enclosure helper route


def _h3_module():
    """The compiled module, or None (the original Python route) if it cannot load."""
    if not _h3_route:
        import sys as _sys
        import types as _types
        from pathlib import Path as _Path
        module = _sys.modules.get(_H3_NAME)
        if module is None:
            path = _Path(__file__).resolve().parent/'compiled_dot.py'
            try:
                data = path.read_bytes()
            except OSError as error:
                _h3_route.append((None, 'unavailable: %s' % error))
                return None
            module = _types.ModuleType(_H3_NAME)
            module.__file__ = str(path)
            _sys.modules[_H3_NAME] = module
            try:
                exec(compile(data, str(path), 'exec'), module.__dict__)
            except Exception as error:  # ImportError: not the reviewed build; or it cannot be built
                del _sys.modules[_H3_NAME]
                _h3_route.append((None, 'unavailable: %s: %s' % (type(error).__name__, error)))
                return None
        _h3_route.append((module, 'compiled'))
    return _h3_route[0][0]


def _enclosure_module():
    """Compiled Gram/inverse/enclosure module loaded after H3; None falls back to H3/Python."""
    if _h3_module() is None:
        return None
    if not _enclosure_route:
        try:
            from atlas_tectonics._private.integration.heat import compiled_enclosure as module
        except Exception as error:
            _enclosure_route.append((None, 'unavailable: %s: %s' % (type(error).__name__, error)))
            return None
        _enclosure_route.append((module, 'compiled'))
    return _enclosure_route[0][0]


def h3_status():
    module = _h3_module()
    return dict(route=_h3_route[0][1],
                build=None if module is None else module.build_info())


def _h3_plain(ar):
    """A plain Arithmetic: not a subclass, no instance-level replacement of a method used."""
    return type(ar) is Arithmetic and not any(name in ar.__dict__ for name in ('check', 'point', 'dot', 'mul', 'add'))


def _enclosure_plain(ar):
    """Plain Arithmetic with untouched settings, contexts >= 2 bits and no cancel callback."""
    return (_h3_plain(ar)
            and not any(name in ar.__dict__ for name in ('sub', 'absmax', 'midpoint'))
            and ar.cancelled is None
            and ar.down.precision >= 2
            and _c3_settings(ar) == _c3_expected(ar))


def _h3_batch(ar, x_rows, y_rows, gram=False):
    """[[ar.dot(x, y) for y in y_rows] for x in x_rows] compiled, or None to run the original."""
    if not _h3_plain(ar):
        return None
    if not x_rows or not y_rows or not len(x_rows[0]):
        return None  # r1 makes no check() call for an empty dot
    module = _h3_module()
    if module is None:
        return None
    ar.check('interval-product')
    try:
        return module.pair_dots(x_rows, y_rows, ar.down, ar.up, gram=gram,
                                check=lambda: ar.check('interval-product'))
    except module.Unavailable:
        return None


import types

_C3_SETTINGS = ('precision', 'real_prec', 'imag_prec', 'round', 'real_round', 'imag_round', 'emax', 'emin', 'subnormalize', 'trap_underflow', 'trap_overflow', 'trap_inexact', 'trap_invalid', 'trap_erange', 'trap_divzero', 'allow_complex', 'rational_division')

def _c3_settings(ar):
    return tuple(tuple(getattr(c, f) for f in _C3_SETTINGS) for c in (ar.down, ar.up, ar.near))

@lru_cache(maxsize=64)
def _c3_expected_settings(precision):
    """Settings values only (no context objects), so caching keeps live mutation detection (#68)."""
    options = dict(precision=precision, trap_underflow=True, trap_overflow=True, trap_invalid=True, trap_divzero=True, trap_erange=True)
    return _c3_settings(types.SimpleNamespace(**{k: G.context(**options, round=r) for k, r in (('down', G.RoundDown), ('up', G.RoundUp), ('near', G.RoundToNearest))}))

def _c3_expected(ar):
    return _c3_expected_settings(ar.down.precision)

class Arithmetic:
    """Explicit contexts prevent dependence on or changes to global precision."""
    def __init__(self, precision, cancelled=None, evidence=None):
        _require_gmp()
        options = dict(precision=precision, trap_underflow=True, trap_overflow=True,
                       trap_invalid=True, trap_divzero=True, trap_erange=True)
        self.down = G.context(**options, round=G.RoundDown)
        self.up = G.context(**options, round=G.RoundUp)
        self.near = G.context(**options, round=G.RoundToNearest)
        self.cancelled, self.evidence = cancelled, evidence
        with self.near:
            self.zero, self.one = G.mpfr(0), G.mpfr(1)

    def check(self, phase):
        if self.evidence is not None:
            self.evidence['phase'] = phase
        if self.cancelled is not None and self.cancelled():
            raise CancelledError('Interval functional cancelled at '+phase)

    def point(self, q):
        self.check('directed-input')
        down, up = self.down, self.up
        return G.mpfr(q, down.precision, down), G.mpfr(q, up.precision, up)

    def add(self, a, b):
        self.check('interval-add')
        return self.down.add(a[0], b[0]), self.up.add(a[1], b[1])

    def sub(self, a, b):
        self.check('interval-subtract')
        return self.down.sub(a[0], b[1]), self.up.sub(a[1], b[0])

    def mul(self, a, b):
        self.check('interval-product')
        return (min(self.down.mul(x, y) for x in a for y in b),
                max(self.up.mul(x, y) for x in a for y in b))

    def _c3_reference_dot(self, a, b):
        if type(self) is not Arithmetic or 'mul' in self.__dict__ or 'add' in self.__dict__:
            value = (self.zero, self.zero)
            for x, y in zip(a, b, strict=True):
                value = self.add(value, self.mul(x, y))
            return value
        # H2: mul() then add() of each pair fused, with the same checks, contexts,
        # products, comparisons and accumulation order (min/max written out).
        check, dmul, umul, dadd, uadd = self.check, self.down.mul, self.up.mul, self.down.add, self.up.add
        lo = hi = self.zero
        for x, y in zip(a, b, strict=True):
            if type(x) is not tuple or type(y) is not tuple or len(x) != 2 or len(y) != 2:
                lo, hi = self.add((lo, hi), self.mul(x, y))
                continue
            x0, x1 = x
            y0, y1 = y
            check('interval-product')
            plo = dmul(x0, y0)
            t = dmul(x0, y1)
            if t < plo:
                plo = t
            t = dmul(x1, y0)
            if t < plo:
                plo = t
            t = dmul(x1, y1)
            if t < plo:
                plo = t
            phi = umul(x0, y0)
            t = umul(x0, y1)
            if t > phi:
                phi = t
            t = umul(x1, y0)
            if t > phi:
                phi = t
            t = umul(x1, y1)
            if t > phi:
                phi = t
            check('interval-add')
            lo, hi = dadd(lo, plo), uadd(hi, phi)
        return lo, hi

    def dot(self, a, b):
        if (type(self) is not Arithmetic or any(k in self.__dict__ for k in ('mul', 'add'))
                or _c3_settings(self) != _c3_expected(self)):
            return Arithmetic._c3_reference_dot(self, a, b)
        lo = hi = self.zero
        for x, y in zip(a, b, strict=True):
            eligible = (type(x) is tuple and type(y) is tuple and len(x) == len(y) == 2
                        and all(type(v) is G.mpfr and G.is_finite(v) for v in (*x, *y))
                        and (all(G.is_zero(v) for v in x) or all(G.is_zero(v) for v in y)))
            if eligible:
                self.check('interval-product')
                product = G.mpfr('-0.0' if x[0].is_signed() != y[0].is_signed() else '0.0', self.down.precision)
                lower = upper = product
            else:
                lower, upper = self.mul(x, y)
            self.check('interval-add')
            lo, hi = self.down.add(lo, lower), self.up.add(hi, upper)
        return lo, hi

    def absmax(self, value):
        return max(self.up.abs(value[0]), self.up.abs(value[1]))

    def midpoint(self, bounds):
        return self.near.div(self.near.add(*bounds), 2)


def approximate_inverse(a, arithmetic):
    """Untrusted point proposal; only the subsequent interval proof admits it."""
    ar, n = arithmetic, len(a)
    if n and _enclosure_plain(ar):
        enc = _enclosure_module()
        if enc is not None:
            ar.check('approximate-inverse-pivot')
            try:
                status, result = enc.approximate_inverse_batch(a, ar.down.precision)
            except enc.Unavailable:
                pass
            else:
                if status == -2:
                    raise Unresolved('Rounded proposal has zero pivot; no rank conclusion')
                ar.check('approximate-inverse-row')
                return result
    rows = [[ar.midpoint(v) for v in row]+[ar.one if i == j else ar.zero for j in range(n)]
            for i, row in enumerate(a)]
    for j in range(n):
        ar.check('approximate-inverse-pivot')
        index = max(range(j, n), key=lambda i: ar.near.abs(rows[i][j]))
        if not rows[index][j]:
            raise Unresolved('Rounded proposal has zero pivot; no rank conclusion')
        rows[j], rows[index] = rows[index], rows[j]
        pivot = rows[j][j]
        rows[j][j+1:] = [ar.near.div(v, pivot) for v in rows[j][j+1:]]   # the pivot column and left: never read again
        for i in range(n):
            ar.check('approximate-inverse-row')
            if i != j:
                value = rows[i][j]
                rows[i][j+1:] = [ar.near.sub(x, ar.near.mul(value, y))
                                 for x, y in zip(rows[i][j+1:], rows[j][j+1:], strict=True)]
    return [row[n:] for row in rows]


def solve_enclosure(matrix, rhs, *, precision, cancelled=None, evidence=None):
    """Return bounds on the exact full-rank Gram dual; no exact Gram created."""
    ar = Arithmetic(precision, cancelled, evidence)
    n = len(rhs)
    if type(ar) is Arithmetic and ar.cancelled is None:
        if ar.evidence is not None and (any(matrix) or rhs):
            ar.evidence['phase'] = 'directed-input'
        down, up, mpfr = ar.down, ar.up, G.mpfr
        dp, upp = down.precision, up.precision
        m = [[(mpfr(q, dp, down), mpfr(q, upp, up)) for q in row] for row in matrix]
        b = [(mpfr(q, dp, down), mpfr(q, upp, up)) for q in rhs]
    else:
        m = [[ar.point(q) for q in row] for row in matrix]
        b = [ar.point(q) for q in rhs]
    ar.converted = matrix, m   # for physical_bounds of this attempt (CK3:95-97)
    if n and matrix and _enclosure_plain(ar):
        enc = _enclosure_module()
        if enc is not None:
            ar.check('interval-product')
            try:
                status, bounds, rho, radius, m_addrs = enc.solve_enclosure_batch(m, b, precision, check=ar.check)
            except enc.Unavailable:
                pass
            else:
                if status == -2:
                    ar.check('approximate-inverse-pivot')
                    raise Unresolved('Rounded proposal has zero pivot; no rank conclusion')
                if status == -3:
                    ar.check('interval-subtract')
                    raise Unresolved('Inverse defect norm is not certified below one')
                if status == -4:
                    ar.check('interval-add')
                    raise Unresolved('Nonfinite proved error radius')
                ar._m_addrs = matrix, m, *m_addrs
                ar.check('dual-certified')
                return bounds, ar, dict(precision_bits=precision, rank=n,
                                        inverse_defect_upper=rho, dual_radius_upper=radius)
    columns = list(zip(*m, strict=True))
    a = _h3_batch(ar, columns, columns, gram=True)
    if a is None:
        a = [[ar.dot(x, y) for y in columns] for x in columns]
    else:
        ar.check('interval-add')
    r = approximate_inverse(a, ar)
    ri = [[(v, v) for v in row] for row in r]
    xhat, mids = [], [ar.midpoint(bound) for bound in b]    # one midpoint per bound, not per row
    for row in r:
        value = ar.zero
        for v, mid in zip(row, mids, strict=True):
            value = ar.near.add(value, ar.near.mul(v, mid))
        xhat.append(value)
    a_columns = list(zip(*a, strict=True))
    rho = ar.zero
    all_dots = _h3_batch(ar, ri, a_columns)    # one native crossing for every row (#68)
    for i, row in enumerate(ri):
        total = ar.zero
        dots = None if all_dots is None else all_dots[i]
        for j, column in enumerate(a_columns):
            eye = ar.one if i == j else ar.zero
            item = ar.sub((eye, eye), ar.dot(row, column) if dots is None else dots[j])
            total = ar.up.add(total, ar.absmax(item))
        rho = max(rho, total)
    all_dots = None
    if not G.is_finite(rho) or rho >= ar.one:
        raise Unresolved('Inverse defect norm is not certified below one')
    dots = _h3_batch(ar, a, [[(x, x) for x in xhat]])
    if dots is None:
        residual = [ar.sub(v, ar.dot(row, [(x, x) for x in xhat]))
                    for row, v in zip(a, b, strict=True)]
    else:
        residual = [ar.sub(v, dot[0]) for dot, v in zip(dots, b, strict=True)]
    dots = _h3_batch(ar, ri, [residual])
    if dots is None:
        eta = max(ar.absmax(ar.dot(row, residual)) for row in ri)
    else:
        ar.check('interval-add')
        eta = max(ar.absmax(dot[0]) for dot in dots)
    radius = ar.up.div(eta, ar.down.sub(ar.one, rho))
    if not G.is_finite(radius):
        raise Unresolved('Nonfinite proved error radius')
    bounds = [(ar.down.sub(x, radius), ar.up.add(x, radius)) for x in xhat]
    ar.check('dual-certified')
    return bounds, ar, dict(precision_bits=precision, rank=n,
                            inverse_defect_upper=rho, dual_radius_upper=radius)


def physical_bounds(matrix, dual, keys, base_keys, signed_tau, conversion, ar, *, _keys_unique=False):
    rows = dots = None
    addrs = ar.__dict__.pop('_m_addrs', None)
    if _h3_plain(ar) and _h3_module() is not None:
        try:
            held = ar.__dict__.pop('converted', None)
            rows = held[1] if held is not None and held[0] is matrix else [[ar.point(q) for q in row] for row in matrix]
        except CancelledError:
            raise  # observed at a conversion, as r1's first check is one
        except Exception:
            # r1 interleaves these conversions with its dots: any other exception reruns
            # r1's own interleaved expression below, so the first exception is r1's.
            rows = None
    if rows is not None:
        if (addrs is not None and addrs[0] is matrix and addrs[1] is rows
                and _enclosure_plain(ar)):
            enc = _enclosure_module()
            if enc is not None:
                ar.check('interval-product')
                try:
                    mv = enc.matvec_dots(rows, addrs[2], addrs[3], addrs[4], dual, ar.down.precision)
                    dots = [(v,) for v in mv]
                except enc.Unavailable:
                    dots = None
        if dots is None:
            dots = _h3_batch(ar, rows, [dual])
    if dots is None:
        result = {key: ar.dot([ar.point(q) for q in row], dual)
                  for key, row in zip(keys, matrix, strict=True)}
    else:
        ar.check('interval-add')
        result = {key: dot[0] for key, dot in zip(keys, dots, strict=True)}
    tau = ar.point(signed_tau)
    zero = (ar.zero, ar.zero)
    result[base_keys[0]] = ar.add(result.get(base_keys[0], zero), tau)
    result[base_keys[1]] = ar.sub(result.get(base_keys[1], zero), tau)
    factors = dict(zip(keys, conversion, strict=True))
    for key in base_keys:
        factors.setdefault(key, G.mpq(1))
    return {key: ar.mul(bound, ar.point(factors[key])) for key, bound in result.items()}




class ExactIncompatibility(ArithmeticError):
    """An exact necessary moment constraint proves infeasibility."""


def nought_column(matrix):
    """First column of M that is an exact nought in every row, else None (proves or abstains).

    Such a column makes the Gram matrix singular, so no precision rung can certify it
    (ladder-unresolved.md section 2). Only exact int/mpz/mpq noughts count, compared as handed in;
    a ragged matrix or an entry of any other type is not claimed.
    """
    exact = (int, type(G.mpz(0)), type(G.mpq(0)))
    if not matrix or len({len(row) for row in matrix}) != 1:
        return None
    for column in range(len(matrix[0])):
        if all(type(row[column]) in exact and row[column] == 0 for row in matrix):
            return column
    return None


def certified_weights(matrix, rhs, keys, base_keys, signed_tau, conversion, *,
                      precisions=PRECISIONS, cancelled=None, evidence=None):
    """Enclose unchanged exact weights, refining only algebraically fixed ones."""
    _require_gmp()
    audit = {} if evidence is None else evidence
    audit['attempts'] = []
    audit['singleton_moments'] = {}
    try:
        forced = forced_coefficients(matrix, rhs, cancelled=cancelled,
                                       evidence=audit['singleton_moments'])
    except InconsistentConstraints as error:
        raise ExactIncompatibility(str(error)) from error
    finally:
        for witness in audit['singleton_moments'].get('witnesses', []):
            for name in ('coefficient', 'target', 'forced_value'):
                witness[name] = qhex(witness[name])
        audit['singleton_moments']['scalar_encoding'] = 'canonical signed-hex rational pairs'
    signed_tau = G.mpq(signed_tau)
    conversion = [G.mpq(value) for value in conversion]
    physical = {}
    for index, value in forced.items():
        key = keys[index]
        jump = signed_tau if key == base_keys[0] else -signed_tau if key == base_keys[1] else G.mpq(0)
        physical[key] = (value+jump)*conversion[index]
    column = nought_column(matrix)
    if column is not None:
        audit['attempts'].append(dict(status='UNRESOLVED', proof='nought-column', column=column))
        precisions = ()    # every rung would be unresolved: the end of the ladder, as today
    for precision in precisions:
        attempt = dict(precision_bits=precision)
        began = perf_counter()
        audit['attempts'].append(attempt)
        try:
            dual, ar, proof = solve_enclosure(matrix, rhs, precision=precision,
                                                cancelled=cancelled, evidence=audit)
            bounds = physical_bounds(matrix, dual, keys, base_keys, signed_tau, conversion, ar)
            for key, value in physical.items():
                ar.check('exact-singleton-moment-refinement')
                bounds[key] = value, value
            rounded = {key: round_bounds(value) for key, value in bounds.items()}
            attempt.update(status='CERTIFIED', seconds=perf_counter()-began)
            proof['exact_singleton_observation_coefficients'] = len(forced)
            return dict(keys=list(bounds), bounds={key: tuple(map(G.mpq, bound))
                                                   for key, bound in bounds.items()},
                        decimal80=rounded, precision_bits=precision, proof=proof,
                        dual_bounds=[tuple(map(G.mpq, bound)) for bound in dual])
        except Unresolved as error:
            attempt.update(status='UNRESOLVED', reason=str(error), seconds=perf_counter()-began)
    raise Unresolved('All declared certification precisions exhausted; exact route/refusal required')


# Owned structured interval assessment with exact fast Decimal80 conversion.
#
# Same certificate, screen and declared precision ladder. Expected exhaustion
# or exact incompatibility returns an owned status rather than leaking traceback
# lifetimes into rank fallback. Successful result is numerically identical.
# Conversion scratch is derived before MPFR endpoint export; no giant Decimal
# integer is needed under clamp=0. Other contexts retain the original route.
# Not a complete reconstruction, native method or allocator/RSS proof.

def _round_bounds(bounds, cancelled, *, _return_exact=False, _context=None):
    if _context is None:
        with localcontext() as context:
            context.prec = 80
            context.rounding = ROUND_HALF_EVEN
            return _round_bounds(bounds, cancelled, _return_exact=_return_exact, _context=context)
    lo, hi = bounds
    exact_lo = lo if type(lo) is G.mpq else G.mpq(lo)
    a = DECIMAL.dec(exact_lo, context=_context, cancelled=cancelled, _gmp=G)
    if hi is lo and cancelled is None:
        exact_hi, b = exact_lo, a
    else:
        exact_hi = exact_lo if hi is lo else (hi if type(hi) is G.mpq else G.mpq(hi))
        b = DECIMAL.dec(exact_hi, context=_context, cancelled=cancelled, _gmp=G)
    if a != b or (a.is_zero() and a.is_signed() != b.is_signed()):
        raise Unresolved('Enclosure crosses a Decimal80 rounding boundary')
    return (a, (exact_lo, exact_hi)) if _return_exact else a


def _export_plan(bounds, dual, proof, R, cancelled, *, retain_decimal=True):
    with localcontext() as context:
        context.prec = 80
        context.rounding = ROUND_HALF_EVEN
        if context.clamp:
            return INVENTORY.export_plan(bounds, dual, proof, G, R, cancelled, retain_decimal=retain_decimal)
        # |adjusted exponent| <= max(numerator bits, denominator bits)+1.
        # quantum=max(exponent-79,Etiny): a negative Etiny cannot increase
        # the magnitude beyond that bound; positive Etiny can and is included.
        positive_tiny = max(0, context.Etiny())
    ar = L.RationalGrowth(G, R, cancelled)
    retained = scratch = largest_bits = count = 1
    for pair in (*bounds.values(), *dual):
        for value in pair:
            INVENTORY.check(cancelled)
            shape = INVENTORY.endpoint_shape(value, G, ar)
            slot = ar.slot(shape)
            retained += slot
            scratch += 8*slot
            largest_bits = max(largest_bits, shape.numerator, shape.denominator)
            count += 1
    for value in proof.values():
        if type(value) is G.mpfr:
            shape = INVENTORY.endpoint_shape(value, G, ar)
            retained += ar.slot(shape)
            largest_bits = max(largest_bits, shape.numerator, shape.denominator)
    converter_bits = (5*largest_bits+4*positive_tiny+512)
    # pow10, product, quotient/remainder, num_digits and comparison temporaries
    # plus endpoint getters are sequential; reserve their simultaneous slots.
    scratch += 48*R.native_slot_allowance(R.RationalShape(converter_bits, converter_bits))
    retained += INVENTORY.D.CONTAINER_UNIT*(8*len(bounds)+4*len(dual)+64)
    if retain_decimal:
        retained += len(bounds)*INVENTORY.D.decimal_slot(80)
    elif bounds:
        scratch += 2*INVENTORY.D.decimal_slot(80)
    return INVENTORY.Plan('exact-dyadic-export-and-fast-rounding', (
        ('retained_values_and_output_containers', retained),
        ('simultaneous_export_decimal_copies', scratch),
        ('scalar_export_workspace', R.native_workspace_allowance(converter_bits, 64))),
        (('endpoint_values', count), ('largest_export_bits', largest_bits),
         ('converter_scalar_bits', converter_bits)))

def _attempt(matrix, rhs, keys, base_keys, signed_tau, conversion, physical, *,
             precision, largest_owned_bytes, budget, cancelled, audit, resource_evidence, keys_unique=False,
             private_output=False, retain_decimal=True, rank_refusal=None):
    """One isolated frame; normal refusal cannot retain prior numerical locals."""
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    plan = INVENTORY.interval_plan(len(matrix), len(rhs), precision, largest_owned_bytes, R)
    work = R.OwnedWorkspace(budget, plan.total, category='heat-functional-interval-'+str(precision),
                            cancelled=cancelled)
    work.__enter__()
    dual = ar = proof = bounds = rounded = result = export = exact_bounds = None
    reason = None
    try:
        try:
            if rank_refusal is not None:
                # Keep the rung's admission and release even when its arithmetic is redundant.
                raise Unresolved(rank_refusal)
            dual, ar, proof = solve_enclosure(matrix, rhs, precision=precision,
                                                cancelled=cancelled, evidence=audit)
            bounds = physical_bounds(matrix, dual, keys, base_keys, signed_tau, conversion, ar,
                                       _keys_unique=keys_unique)
            for key, value in physical.items():
                ar.check('exact-singleton-moment-refinement')
                bounds[key] = value, value
            export = _export_plan(bounds, () if private_output else dual, proof, R, cancelled,
                                  retain_decimal=retain_decimal)
            if private_output and cancelled is not None:
                # The private fit exports no dual endpoints. Preserve their
                # existing cancellation opportunities without sizing copies.
                for _ in range(2*len(dual)):
                    INVENTORY.check(cancelled)
            # All prior MPFR values remain live. Exact export, int/Decimal
            # scratch and retained values are an ADDITION, not a replacement.
            work.resize_before_allocation_or_after_drop(plan.total+export.total)
            def exact_pair(value):
                INVENTORY.check(cancelled)
                return tuple(map(G.mpq, value))
            rounded = {} if retain_decimal else None
            # A standalone caller's callback can observe the original two export stages.
            exact_bounds = None if not private_output and cancelled is not None else {}
            with localcontext() as round_context:
                round_context.prec = 80
                round_context.rounding = ROUND_HALF_EVEN
                for key, value in bounds.items():
                    INVENTORY.check(cancelled)
                    if exact_bounds is None:
                        rounded[key] = _round_bounds(value, cancelled, _context=round_context)
                    elif rounded is None:
                        exact_bounds[key] = _round_bounds(value, cancelled, _return_exact=True, _context=round_context)[1]
                    else:
                        rounded[key], exact_bounds[key] = _round_bounds(value, cancelled, _return_exact=True, _context=round_context)
            proof['exact_singleton_observation_coefficients'] = len(physical)
            if exact_bounds is None:
                exact_bounds = {key: exact_pair(bound) for key, bound in bounds.items()}
            elif cancelled is not None:
                export_checks = len(bounds) + (len(dual) if private_output else 0)
                for _ in range(export_checks):
                    INVENTORY.check(cancelled)
            result = dict(keys=list(bounds), bounds=exact_bounds)
            if retain_decimal:
                result['decimal80'] = rounded
            result.update(precision_bits=precision, proof=proof)
            if not private_output:
                result['dual_bounds'] = [exact_pair(bound) for bound in dual]
        except Unresolved as error:
            reason = str(error)
        # The loop target otherwise keeps the last MPFR enclosure through
        # an ordinary precision retry or the successful reservation shrink.
        value = None
        if reason is not None:
            # Expected refusal is NOT exposed as an exception object. The except
            # suite has cleared error/traceback, and all surviving return locals
            # are dropped before a successful close releases their reservation.
            dual = ar = proof = bounds = rounded = result = export = exact_bounds = None
            work.__exit__(None, None, None)
            resource_evidence.append(dict(precision_bits=precision, admitted_bytes=plan.total,
                status='REFUSED_AND_DROPPED_BEFORE_NEXT_ATTEMPT'))
            return None, reason
        # Result retains only exact endpoints, Decimal values, proof scalars and
        # small containers. Drop MPFR dual/physical arrays and Arithmetic contexts
        # before shrinking. result still owns proof/rounded and is funded below.
        dual = ar = proof = bounds = rounded = exact_bounds = None
        retained = dict(export.components)['retained_values_and_output_containers']
        work.resize_before_allocation_or_after_drop(retained)
        resource_evidence.append(dict(precision_bits=precision, admitted_bytes=plan.total+export.total,
            retained_bytes=retained, export_largest_bits=dict(export.counts)['largest_export_bits'],
            status='CERTIFIED'))
        return P.OwnedSolve(result, work), None
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise


def assess_weights(matrix, rhs, keys, base_keys, signed_tau, conversion, *, budget,
                      precisions=PRECISIONS, cancelled=None, evidence=None, resource_evidence=None,
                      _sizing=None, _keys_unique=False, _private_output=False, _rank_upper_bound=None):
    """Owned same-weight interval certificate; borrow result only while live.

    Inputs must be immutable during the call and already owned exact GMP/int
    operands. Default precision ladder is unchanged; explicitly supplied ladders
    retain the original API semantics, not an implicit precision relaxation.
    Source-bound metadata sizes precede exact screen, interval and export work.
    """
    _require_gmp()
    INVENTORY.check(cancelled)
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    metadata, largest = (_sizing if _sizing is not None else
        INVENTORY.metadata_bytes(matrix, rhs, conversion, signed_tau, G, cancelled))
    work = R.OwnedWorkspace(budget, metadata, category='heat-functional-screen-and-metadata', cancelled=cancelled)
    work.__enter__()
    try:
        # No copied key set, source audit or exact coefficient until admitted.
        rank_limited = _rank_upper_bound is not None and _rank_upper_bound < len(rhs) and cancelled is None
        screen, support = INVENTORY.screen_plan(matrix, rhs, conversion, signed_tau, G, R, cancelled,
                                                _with_support=True, _shell_rank_limited=rank_limited)
        # Explicit caller ladders may contain more entries than the default;
        # audit storage is proportional to that declared finite count.
        work.resize_before_allocation_or_after_drop(metadata+screen.total+INVENTORY.D.CONTAINER_UNIT*8*len(precisions))
        audit = {} if evidence is None else evidence
        resources = {} if resource_evidence is None else resource_evidence
        resources.update(metadata_bytes=metadata, exact_screen_bytes=screen.total, attempts=[],
            prospective_accounted_policy=True, allocator_or_rss_bound=False,
            exact_rank_or_fallback_admitted=False, whole_method_admission=False,
            previous_attempt_released_before_next=True)
        audit['attempts'] = []
        audit['singleton_moments'] = {}
        incompatibility = None
        forced = {}
        try:
            forced = forced_coefficients(matrix, rhs, cancelled=cancelled, evidence=audit['singleton_moments'],
                                           _support=support)
        except InconsistentConstraints as error:
            incompatibility = str(error)
        finally:
            for witness in audit['singleton_moments'].get('witnesses', []):
                for name in ('coefficient', 'target', 'forced_value'):
                    witness[name] = qhex(witness[name])
            audit['singleton_moments']['scalar_encoding'] = 'canonical signed-hex rational pairs'
        if incompatibility is not None:
            return P.OwnedSolve(dict(status='EXACT_INCOMPATIBLE', reason=incompatibility, result=None), work)
        signed_tau = G.mpq(signed_tau)
        conversion = [G.mpq(value) for value in conversion]
        physical = {}
        for index, value in forced.items():
            key = keys[index]
            jump = signed_tau if key == base_keys[0] else -signed_tau if key == base_keys[1] else G.mpq(0)
            physical[key] = (value+jump)*conversion[index]
        # Generated exact singleton values can be wider than the input. Getter
        # and conversion scratch for them is already in the screen envelope.
        largest = max(largest, *(sys.getsizeof(value) for value in physical.values())) if physical else largest
        INVENTORY.check(cancelled)
        column = nought_column(matrix)
        if column is not None:
            # A nought column of M: singular at every precision, so all rungs go (ladder-unresolved.md :37).
            audit['attempts'].append(dict(status='UNRESOLVED', proof='nought-column', column=column))
            precisions = ()
        rank_refusal = None
        rank_precision_limit = 0
        if rank_limited and column is None:
            rank_precision_limit = dict(screen.counts).get('shell_rank_precision_limit', 0)
            rank_refusal = f'Shell rank at most {_rank_upper_bound} for {len(rhs)} columns'
        for precision in precisions:
            INVENTORY.check(cancelled)
            attempt = dict(precision_bits=precision)
            began = perf_counter()
            audit['attempts'].append(attempt)
            owner, reason = _attempt(matrix, rhs, keys, base_keys, signed_tau, conversion, physical,
                precision=precision, largest_owned_bytes=largest, budget=budget,
                cancelled=cancelled, audit=audit, resource_evidence=resources['attempts'], keys_unique=True,
                private_output=_private_output, retain_decimal=not _private_output,
                rank_refusal=(rank_refusal if rank_refusal is not None and type(precision) is int
                              and precision in PRECISIONS and precision <= rank_precision_limit else None))
            if owner is not None:
                work.stack.enter_context(owner)
                attempt.update(status='CERTIFIED', seconds=perf_counter()-began)
                # Retain exact screen/audit ownership with the exported result;
                # this intentionally does not credit it as released early.
                return P.OwnedSolve(dict(status='CERTIFIED', result=owner.value, reason=None), work)
            attempt.update(status='UNRESOLVED', reason=reason, seconds=perf_counter()-began)
        return P.OwnedSolve(dict(status='UNRESOLVED', result=None,
            reason='All declared certification precisions exhausted; exact route/refusal required'), work)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise
