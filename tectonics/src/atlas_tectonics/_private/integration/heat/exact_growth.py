"""Adaptive owned GMP expression growth, not an allocator/RSS guarantee.

The caller inventories a complete live scalar/container count for one reviewed
algorithm. Actual operand bit lengths bound each unreduced operation before it
runs. A high-water reservation covers every slot at the largest reached width,
plus native workspace and scalar intermediates. No old-generation release is
claimed. This is not a generic whole-solve admission or arbitrary callback API.
"""
from concurrent.futures import CancelledError

from atlas_tectonics._private.integration.heat import endpoint_assembly_inventory as I


class Arithmetic:
    # H1a r3: (peak, slots, containers, total, R) of the last envelope computed and
    # checked by reserve(); exact ints only, compared by identity. None: nothing cached.
    _envelope = None

    def __init__(self, workspace, gmp, *, scalar_slots, container_bytes, initial_bits, cancelled=None):
        from atlas_tectonics._private.integration.heat import gmp_resources as R
        self.workspace, self.G, self.R = workspace, gmp, R
        self.slots, self.containers, self.cancelled = scalar_slots, container_bytes, cancelled
        self.peak_bits = 1
        self.operations = 0
        self.reserve(initial_bits)

    def reserve(self, bits):
        R = self.R
        if self.cancelled is not None and self.cancelled():
            raise CancelledError('Exact scalar growth admission cancelled')
        bits = 1 if bits < 1 else bits
        peak = self.peak_bits if self.peak_bits >= bits else bits
        envelope = self._envelope
        if envelope is not None and envelope[0] is peak and envelope[4] is R:
            # This peak was fully computed and checked with this R: its slot allowance cannot
            # raise. containers, then slots, are read in the original's order.
            containers = self.containers
            slots = self.slots
            if envelope[1] is slots and envelope[2] is containers:
                total = envelope[3]
            else:
                slot = R.native_slot_allowance(R.RationalShape(peak, peak))
                total = containers+(slots+64)*slot+R.native_workspace_allowance(8*peak, slots+64)
                self._envelope = ((peak, slots, containers, total, R)
                                  if type(peak) is int and type(slots) is int and type(containers) is int else None)
        else:
            slot = R.native_slot_allowance(R.RationalShape(peak, peak))
            # Each slot is charged as a full rational even for integer-only rows.
            # All unreduced scalar products, division parts and getter copies have
            # 64 additional slots; the workspace policy separately funds scratch.
            containers = self.containers
            slots = self.slots
            total = containers+(slots+64)*slot+R.native_workspace_allowance(8*peak, slots+64)
            self._envelope = ((peak, slots, containers, total, R)
                              if type(peak) is int and type(slots) is int and type(containers) is int else None)
        if total > self.workspace.lease.count:
            self.workspace.resize_before_allocation_or_after_drop(total)
        self.peak_bits = peak

    def _integer(self, value):
        return max(1, value.bit_length())

    def _shape(self, value):
        if type(value) in (int, self.G.mpz):
            return I.Shape(self._integer(value), 1, True)
        # Getter copies are already covered by the currently live high-water
        # scalar slots, before inspecting these parts for the NEXT operation.
        n, d = value.numerator, value.denominator
        return I.Shape(max(1, n.bit_length()), d.bit_length(), d.bit_count() == 1)

    def q(self, value):
        width = None
        cls = type(self)
        inst = self.__dict__
        R = self.R
        G = self.G
        if cls._shape is _BASE_SHAPE and '_shape' not in inst and G is R.G:
            # H1c: max(shape.numerator, shape.denominator) of _shape, without building the shape.
            kind = type(value)
            if kind is int or kind is G.mpz:
                if cls._integer is _BASE_INTEGER and '_integer' not in inst:
                    width = value.bit_length() or 1
            elif kind is G.mpq:
                nb = value.numerator.bit_length() or 1
                db = value.denominator.bit_length()
                width = nb if nb >= db else db
            else:
                raise TypeError('Already owned exact GMP rational required')
        if width is None:
            shape = self._shape(value)
            width = shape.numerator if shape.numerator >= shape.denominator else shape.denominator
        env = self._envelope
        if (self.cancelled is None and width <= self.peak_bits
                and cls.reserve is _BASE_RESERVE and 'reserve' not in inst
                and env is not None and env[0] is self.peak_bits and env[4] is R
                and env[1] is self.slots and env[2] is self.containers
                and env[3] <= self.workspace.lease.count):
            self.operations += 1
            return value if type(value) is G.mpq else G.mpq(value)
        self.reserve(width)
        self.operations += 1
        return G.mpq(value)

    def lcm(self, a, b):
        self.reserve(self._integer(a)+self._integer(b))
        self.operations += 1
        return self.G.lcm(a, b)

    def gcd(self, a, b):
        self.reserve(max(self._integer(a), self._integer(b)))
        self.operations += 1
        return self.G.gcd(a, b)

    def imul(self, a, b):
        self.reserve(self._integer(a)+self._integer(b))
        self.operations += 1
        return a*b

    def isub(self, a, b):
        self.reserve(max(self._integer(a), self._integer(b))+1)
        self.operations += 1
        return a-b

    def idiv(self, a, b):
        self.reserve(max(self._integer(a), self._integer(b)))
        self.operations += 1
        return a//b

    def divmod(self, a, b):
        self.reserve(max(self._integer(a), self._integer(b)))
        self.operations += 1
        return divmod(a, b)

    def rational(self, operation, a, b):
        R = self.R
        G = self.G
        cls = type(self)
        inst = self.__dict__
        width = None
        if cls._shape is _BASE_SHAPE and '_shape' not in inst and G is R.G:
            # H1c: R.operation_growth's reserved width from the operand widths (all >= 1).
            p = s = None
            kind = type(a)
            if kind is G.mpq:
                p = a.numerator.bit_length() or 1
                r = a.denominator.bit_length()
            elif kind is int or kind is G.mpz:
                if cls._integer is _BASE_INTEGER and '_integer' not in inst:
                    p, r = a.bit_length() or 1, 1
            else:
                raise TypeError('Already owned exact GMP rational required')
            if p is not None:
                kind = type(b)
                if kind is G.mpq:
                    s = b.numerator.bit_length() or 1
                    t = b.denominator.bit_length()
                elif kind is int or kind is G.mpz:
                    if cls._integer is _BASE_INTEGER and '_integer' not in inst:
                        s, t = b.bit_length() or 1, 1
                else:
                    raise TypeError('Already owned exact GMP rational required')
            if s is not None:
                if operation == 'multiply':
                    w1, w2 = p+s, r+t
                    width = w1 if w1 >= w2 else w2
                elif operation == 'add' or operation == 'subtract':
                    a1, a2 = p+t, s+r
                    w1 = (a1 if a1 >= a2 else a2)+1
                    w2 = r+t
                    width = w1 if w1 >= w2 else w2
                elif operation == 'divide':
                    w1, w2 = p+t, r+s
                    width = w1 if w1 >= w2 else w2
                else:
                    raise ValueError('operation must be add, subtract, multiply or divide')
        if width is None:
            left, right = self._shape(a), self._shape(b)
            growth = R.operation_growth(operation,
                R.RationalShape(left.numerator, left.denominator),
                R.RationalShape(right.numerator, right.denominator), divisor_is_nonzero=True)
            width = max(growth.expression_integer_bits+(growth.result.numerator_bits, growth.result.denominator_bits))
        env = self._envelope
        if (self.cancelled is None and width <= self.peak_bits
                and cls.reserve is _BASE_RESERVE and 'reserve' not in inst
                and env is not None and env[0] is self.peak_bits and env[4] is R
                and env[1] is self.slots and env[2] is self.containers
                and env[3] <= self.workspace.lease.count):
            self.operations += 1
        else:
            self.reserve(width)
            self.operations += 1
        if operation == 'add':
            return a+b
        if operation == 'subtract':
            return a-b
        if operation == 'multiply':
            return a*b
        return a/b


# The base methods whose results q() and rational() inline without MethodType allocation
# when the class/instance did not override or shadow _shape, _integer or reserve.
_BASE_INTEGER, _BASE_SHAPE, _BASE_RESERVE = Arithmetic._integer, Arithmetic._shape, Arithmetic.reserve
