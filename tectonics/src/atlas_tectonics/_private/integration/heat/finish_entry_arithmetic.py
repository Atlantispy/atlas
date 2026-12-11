"""Getter-safe fixed arithmetic with exact canonical-component equality.

GMP mpq values from the supported constructors and arithmetic are canonical:
coprime numerator/denominator, positive denominator and unique zero0/1.
Two such values are equal exactly when both integer components are equal.
No rational cross products are computed by this override. Getter copies are
funded before extraction, and the existing64 scalar slots and128*bits native
policy cover the four simultaneous mpz parts. No tolerance or ambient MPFR
precision participates; ordering comparisons retain their previous policy.

Inspect one part at a time under the getter envelope and drop each copy
before admitting the arithmetic workspace for the measured widths.

The proof is the GMP canonical-rational contract; no projection decoder,
saved-output acceptance or backend selection is imported here.
"""
import sys

from atlas_tectonics._private.integration.heat import correction_owned as C



def getter_envelope(resources, reported_bytes):
    """Installed-backend copy/work policy; no rational arithmetic occurs here.

    Each sequential mpz copy is at most the original mpq's combined allocated
    payload. Headers and recycled blocks are separately covered by two native
    slots. Retain the original 128*bits policy for the getters' combined width,
    without incorrectly multiplying it by the arithmetic eight-expression
    envelope. The original mpq remains owned by the caller throughout.
    """
    bits = 8*reported_bytes+64
    return (resources.native_workspace_allowance(bits, 2)
            + 2*resources.native_slot_allowance(resources.RationalShape(bits, 1)))


def _part_bits(value):
    # Separate statements and explicit drops ensure at most one large getter
    # copy survives at once. This frame is gone before the lease shrinks.
    part = value.numerator
    numerator = max(1, part.bit_length())
    del part
    part = value.denominator
    denominator = part.bit_length()
    del part
    return numerator, denominator


def _parts(value, resources):
    return resources.RationalShape(*_part_bits(value))


class Arithmetic(C._Arithmetic):
    """Same fixed operations; part getters use a monotonic transient envelope."""
    def __init__(self, workspace, gmp, resources, n, f, initial_bits, check, *, extra_fixed_bytes=0):
        self.getter_operations = self.getter_peak_bytes = self.inspected_peak_bits = 0
        self._last_getter_size = -1
        self._last_getter_envelope = 0
        super().__init__(workspace, gmp, resources, n, f, 1, check,
                         extra_fixed_bytes=extra_fixed_bytes)

    def _shape_bits(self, value):
        if type(value) is int:
            return max(1, value.bit_length()), 1
        self.check()
        reported = sys.getsizeof(value)
        if reported == self._last_getter_size:
            extra = self._last_getter_envelope
        else:
            extra = getter_envelope(self.R, reported)
            self._last_getter_size = reported
            self._last_getter_envelope = extra
        if extra > self._getter_reserved:
            # Reserve the higher getter envelope monotonically; do not shrink
            # per lookup so repeated inspections avoid WorkBudget resize churn.
            # Settle releases _getter_reserved once all getter frames are gone.
            self.workspace.resize_before_allocation_or_after_drop(
                self.workspace.lease.count+(extra-self._getter_reserved))
            self._getter_reserved = extra
        numerator, denominator = _part_bits(value)
        self.getter_operations += 1
        if extra > self.getter_peak_bytes:
            self.getter_peak_bytes = extra
        peak = numerator if numerator > denominator else denominator
        if peak > self.inspected_peak_bits:
            self.inspected_peak_bits = peak
        return numerator, denominator

    def equal(self, left, right):
        # _shape_bits admits getter copies monotonically before extracting parts.
        # Renew a full scalar envelope for the actual component widths before
        # the following four getter copies can coexist. Do not add opposite
        # denominator widths: no such products are executed here.
        an, ad = self._shape_bits(left)
        bn, bd = self._shape_bits(right)
        parts = (an, ad, bn, bd)
        required_part_bits = max(parts)
        self.reserve(required_part_bits)
        self.equality_evidence = dict(part_bits=parts, required_part_bits=required_part_bits,
            unused_cross_product_bits=max(an+bd, bn+ad))
        ln, ld = (left, 1) if type(left) is int else (left.numerator, left.denominator)
        rn, rd = (right, 1) if type(right) is int else (right.numerator, right.denominator)
        self.operations += 1
        return ln == rn and ld == rd
