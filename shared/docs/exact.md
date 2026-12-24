# `atlas_shared.exact`

Exact rational arithmetic and its memory accounting. Geometry predicates, cuts and volumes in
Atlas are exact rational numbers; this subpackage chooses how they are computed, encloses the
few irrational steps in rigorous intervals and sizes the scratch memory a calculation needs.

## Public names

[`exact_arithmetic.py`](../src/atlas_shared/exact/exact_arithmetic.py)

- `mpfr_key(value, *, include_rc=False)` compares precision and exact numerical fields, including the sign of zero, infinity and NaN. Include the rounding code when comparing directed arithmetic. The helper does not load GMP.
- `select(refusal_type)`: choose the process's exact backend (Python or gmpy2) from `ATLAS_EXACT_ARITHMETIC`.
- `reduced_fraction(value)`: a `Fraction` from a value already in lowest terms, without a second gcd.
- `tree_sum(count, item, zero, check=None, combine=None)`: a balanced pairwise sum of `item(0..count-1)`; `check` runs before each combine.
- `CarrySum(zero, check=None, combine=None)`: the same sum for terms that arrive one at a time (`add`, then `total`), holding at most log2(n)+1 partials.
- `ENVIRONMENT`, `CHOICES`, `TESTED_GMPY2`: the setting's name, its values (`auto`, `python`, `gmpy2`) and the gmpy2/GMP builds with measured parity.

[`decimal_intervals.py`](../src/atlas_shared/exact/decimal_intervals.py)

- `DecimalIntervals(prec=80, branch_error=AtlasError)`: outward-rounded `Decimal` intervals with
  `point`, `outer` (the enclosure of an exact interval), `add`, `neg`, `sub`, `mul`, `div` and `sqrt`.

[`accounting.py`](../src/atlas_shared/exact/accounting.py)

- `rational_bits(value)`: bit width of a finite int, float or `Fraction`, else `None`.
- `work_bytes(...)`: workspace for exact operands of a summed bit width, with optional pair work.
- `keep_bytes(...)`: conservative retained-scratch estimate for exact rational sequences.
- `keep_bytes_from_payload(...)`: the same estimate from a count and its summed payload bytes.

[`filtered_predicates.py`](../src/atlas_shared/exact/filtered_predicates.py)

- `orientation2d(p, q, r)`, `plane_side(coefficients, point)`: `1` or `-1` when a binary64 interval filter proves the sign, else `None` (zero is never decided here).
- `plane_bounds(coefficients)`, `plane_side_from_bounds(coefficients, point)`: the same plane test with the coefficient enclosures built once.
- `ratio_bounds(numerator, denominator)`, `rational_bounds(value)`: binary64 `(lower, upper)` bounds of an exact ratio, or `None` when the bounds would overflow binary64 or the float environment is unsupported.
- `FILTER_BYTES`: the constant workspace a caller reserves before entry.

[`counted_blocks.py`](../src/atlas_shared/exact/counted_blocks.py)

- `own_bytes(value, G)`: an upper limit for the blocks one existing object owns (None, bool, int, float, str, bytes, tuple, list, dict, set, frozenset, `Decimal`, `Fraction`, gmpy2 `mpz`/`mpq`), with `G` the loaded gmpy2 module. A `Fraction`'s two integers are not included,
  shared singletons count 0, and for an `int` the limit holds only for the construction histories the
  module docstring lists: a sum, product, quotient, shift, negation, copy or unpadded parse. It does not
  hold for an int left in a wide block (a remainder, a bitwise result or gcd of wide operands, a
  cancelling difference, a zero-padded parse), and that list is not proved complete.
- `supported(G)`: whether the runtime is the one the figures were measured on; `refused_bytes(value, G, padding)`, `refused_block(size, padding)` and `refused_array(reported, data, padding)` count an object, a block or an array where it is not, under `padding()`.
- `block(size)`, `kept(size)`, `array_bytes(reported, data)`, `record_instance(kind, given)`, `record_class(kind, seen)`: the block rules and per-record allowances behind those figures; `RECORD_CLASS` and `RECORD_INSTANCE` their constants.

## Callers

- Heat panel template keys use `mpfr_key` without the rounding code. The compiled dot and enclosure self-tests include it.
- [`_exact_runtime.py`](../../tectonics/src/atlas_tectonics/_exact_runtime.py) makes the tectonics package's one backend selection.
- [`q2_directed.py`](../../tectonics/src/atlas_tectonics/integration/coupling/q2_directed.py) uses `DecimalIntervals`;
  [`gmp_resources.py`](../../tectonics/src/atlas_tectonics/_private/integration/heat/gmp_resources.py) uses the accounting.
- The heat stages ([`stage_lifetime.py`](../../tectonics/src/atlas_tectonics/_private/integration/heat/stage_lifetime.py),
  [`retained_record_blocks.py`](../../tectonics/src/atlas_tectonics/_private/integration/heat/retained_record_blocks.py) and four others) charge completed results with `counted_blocks`.
- [`exact_gmp.py`](../../tectonics/src/atlas_tectonics/integration/geometry/exact_gmp.py) tries the filtered predicates before its exact clip signs.

## Qualification

[Shared kernel tests](../../tests/test_shared_exact_kernels.py) compare interval arithmetic
with rational values and corner extrema. They cover cancellation, signed zero, exponent
limits and cases where rounding to nearest loses enclosure. The sign tests distinguish
settled signs from uncertain turns and plane sides. They exercise the fallback signal
even on machines that support gradual underflow.

[Directed face tests](../../tectonics/tests/integration/test_q2_directed_accuracy.py)
use the interval arithmetic through the order-32 Python jets. They check the series for
`1/(1+x)` and `sqrt(1+x)` through degree 32 and bound six known negative-part integrals
on the unit square to width at most `10^-25` within 16 leaves. The two shifted linear
examples distinguish a successful Lipschitz correction from a return to integration of
the shifted flux. This is a conditional path in the native projection. The order-12
moving-face and interface jets have separate tests.

## Invariants and limits

- Python `int` and `Fraction` are the reference representation and the only one stored, hashed,
  encoded or passed through a public interface. Both backends give equal results, not close ones;
  there is no tolerance.
- The backend is chosen once per process and never changes within a calculation. A native failure
  is not retried in Python; with `gmpy2` requested, an unavailable, untested or failing library is
  an error, never a silent fallback. A child process inherits the setting and must reproduce the
  parent's runtime record.
- `DecimalIntervals.div` refuses a divisor interval containing zero and `sqrt` refuses a lower
  bound at or below zero, raising the configured branch error.
- A filtered predicate returns a sign only when its enclosure proves it, and never returns or stores
  a rounded coordinate; `None` means the caller computes the exact sign. It needs IEEE binary64
  with gradual underflow and declines otherwise.
- `counted_blocks` figures hold only on CPython 3.12, 64-bit Windows, the default allocator untraced,
  and gmpy2 2.3.2 on GMP 6.3.0; `supported(G)` refuses any other runtime and callers then use `refused_bytes`.
- `accounting.py`, `counted_blocks.py` and `filtered_predicates.py` use the standard library only; `decimal_intervals.py`
  adds only `atlas_shared.errors`.
