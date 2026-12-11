"""Prospective owned polygon second moments; unchanged exact numerical helper.

This stage derives rational shape growth from encoded vertex widths before any
vertex int/Fraction decode. Every generated scalar is charged cumulatively,
which overcounts lifetimes deliberately; the maximum expression also funds the
installed GMP/Python exact-work policy. After the numerical helper's transient
frame is gone, admission shrinks to the prospectively bounded 3x3 result/plan.
Polygon validation, expression order and values remain the predecessor's.
No HIGH support/basis/interval/rank/elimination/row admission is implied.
"""

from concurrent.futures import CancelledError
from dataclasses import dataclass
from hashlib import sha256
import sys

from atlas_tectonics._private.integration.heat import low_ledger_inventory as L
from atlas_tectonics._private.integration.heat import endpoint_assembly_inventory as I
from atlas_tectonics._private.integration.heat import decimal_sparse_core as P
from atlas_tectonics._private.integration.heat import retained_record_blocks as RETAIN

ONE = I.Shape(1, 1, True)


def _check(cancel):
    if cancel is not None and cancel():
        raise CancelledError('Polygon moment inventory cancelled')


def _hex_shape(pair):
    return I.Shape(max(1, 4*len(pair[0])), max(1, 4*len(pair[1])), False)


@dataclass(frozen=True)
class MomentPlan:
    metadata_bytes: int
    components: tuple
    vertices: int
    scalar_operations: int
    output_shapes: tuple
    maximum_expression_bits: int
    prospective_accounted_policy: bool = True
    allocator_or_rss_bound: bool = False
    whole_reconstruction_admission: bool = False

    @property
    def total_bytes(self):
        return (self.metadata_bytes+sum(value for _, value in self.components))

    @property
    def retained_bytes(self):
        return dict(self.components)['owned_result_and_plan']


class _Growth(L.RationalGrowth):
    def __init__(self, gmp, resources, cancel):
        super().__init__(gmp, resources, cancel)
        self.generated_bytes = self.operations = 0

    def retain(self, shape):
        self.generated_bytes = (self.generated_bytes+self.slot(shape))
        return shape

    def op(self, operation, left, right, **kwargs):
        shape = super().op(operation, left, right, **kwargs)
        self.operations += 1
        return self.retain(shape)


_UNIT_SHAPE = (1, 1, True)
_SLOT_CONST = L._FRACTION_ZERO_SIZE+2*sys.getsizeof(0)
_INT_DIGIT_BYTES = sys.int_info.sizeof_digit
_INT_DIGIT_BITS = sys.int_info.bits_per_digit


def _slot_bytes(n, d, native_slot_bytes):
    return (
        _SLOT_CONST
        +_INT_DIGIT_BYTES*((n+_INT_DIGIT_BITS-1)//_INT_DIGIT_BITS+(d+_INT_DIGIT_BITS-1)//_INT_DIGIT_BITS)
        +native_slot_bytes(n, d)
    )


def _plan(face, metadata_bytes, ar):
    R = ar.resources
    cancel = ar.cancel
    op_raw = L.op_raw
    native_slot_bytes = R.native_slot_bytes
    bits = ar.expression_bits
    ops = ar.operations
    gen = ar.generated_bytes
    if cancel is None:
        R._installed_policy()

        def slot(n, d):
            return _slot_bytes(n, d, native_slot_bytes)

        def do_op(operation, left, right):
            nonlocal bits, ops, gen
            res, total = op_raw(operation, left, right)
            if total > bits:
                bits = total
            ops += 1
            gen += _slot_bytes(res[0], res[1], native_slot_bytes)
            return res
    else:
        def slot(n, d):
            R._installed_policy()
            return _slot_bytes(n, d, native_slot_bytes)

        def do_op(operation, left, right):
            nonlocal bits, ops, gen
            _check(cancel)
            res, total = op_raw(operation, left, right)
            if total > bits:
                bits = total
            ops += 1
            gen += slot(res[0], res[1])
            return res

    def vector(raw):
        nonlocal gen
        out = []
        for pair in raw:
            shape = (max(1, 4*len(pair[0])), max(1, 4*len(pair[1])), False)
            gen += slot(shape[0], shape[1])
            out.append(shape)
        return tuple(out)

    def sub(a, b):
        return tuple(do_op('subtract', x, y) for x, y in zip(a, b, strict=True))

    def cross(a, b):
        return tuple(do_op('subtract', do_op('multiply', a[i], b[j]),
                           do_op('multiply', a[j], b[i])) for i, j in ((1, 2), (2, 0), (0, 1)))

    def dot(a, b):
        acc = _UNIT_SHAPE
        for x, y in zip(a, b, strict=True):
            acc = do_op('add', acc, do_op('multiply', x, y))
        return acc

    if cancel is not None:
        _check(cancel)
        _check(cancel)
    two, twelve = (2, 1, True), (4, 1, True)
    points = [vector(p) for p in face['vertices_m']]
    centre, normal = vector(face['centroid_m']), vector(face['area_vector_m2'])
    count = len(points)
    square = dot(normal, normal)
    shifted = [sub(p, centre) for p in points]
    fan = [(shifted[0], a, b) for a, b in zip(shifted[1:-1], shifted[2:], strict=True)]
    areas = [tuple(do_op('divide', v, two) for v in cross(sub(b, a), sub(c, a))) for a, b, c in fan]
    for j in range(3):
        acc = _UNIT_SHAPE
        for v in areas:
            acc = do_op('add', acc, v[j])
    # Either orientation is a magnitude-one multiplier: it cannot enlarge value bits.
    weights = [do_op('divide', do_op('multiply', _UNIT_SHAPE, dot(a, normal)), square) for a in areas]
    tri_sums = []
    for tri in fan:
        s_row = []
        for k in range(3):
            before_ops, before_gen = ops, gen
            acc = _UNIT_SHAPE
            for v in tri:
                acc = do_op('add', acc, v[k])
            s_row.append(acc)
            # Original 3x3 loop sums v[i] and v[j] across 9 (i, j) pairs = 6 evaluations per (tri, k).
            ops += 5*(ops-before_ops)
            gen += 5*(gen-before_gen)
        tri_sums.append(tuple(s_row))
    grid = [[None, None, None], [None, None, None], [None, None, None]]
    for i in range(3):
        for j in range(i, 3):
            before_ops, before_gen = ops, gen
            terms = []
            for w, tri, s in zip(weights, fan, tri_sums, strict=True):
                diagonal = _UNIT_SHAPE
                for v in tri:
                    diagonal = do_op('add', diagonal, do_op('multiply', v[i], v[j]))
                product = do_op('multiply', s[i], s[j])
                terms.append(do_op('divide', do_op('multiply', w, do_op('add', diagonal, product)), twelve))
            shape = _UNIT_SHAPE
            for term in terms:
                shape = do_op('add', shape, term)
            pair = (shape[0], shape[1])
            grid[i][j] = pair
            if i != j:
                grid[j][i] = pair
                ops += ops-before_ops
                gen += gen-before_gen
    output = tuple(tuple(row) for row in grid)
    ar.expression_bits = bits
    ar.operations = ops
    ar.generated_bytes = gen
    # Width-derived parsing is funded too: int(base16), Fraction normalisation,
    # comparisons/hash temporaries, and all separately retained output values.
    components = (('all_generated_exact_scalars', gen),
        ('polygon_containers_and_validation', L.CONTAINER_UNIT*(80*count+128)),
        ('maximum_expression_workspace', ar.scalar_work(rational_slots=32)),
        ('owned_result_and_plan', L.CONTAINER_UNIT*128+sum(slot(nb, db)
             for row in output for nb, db in row)))
    plan = MomentPlan(metadata_bytes, components, count, ops, output, bits)
    plan.total_bytes
    return plan


def admit(face, *, budget, cancel=None):
    """An owned shape plan; supplied encoded face remains caller-owned."""
    _check(cancel)
    from atlas_tectonics._exact_runtime import selected
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    G = selected.library()
    metadata = (262144+L.CONTAINER_UNIT*(100*len(face['vertices_m'])+512))
    work = R.OwnedWorkspace(budget, metadata, category='heat-polygon-moment-inventory', cancelled=cancel)
    work.__enter__()
    try:
        # This source is small and its complete bytes fit the fixed admitted
        # source-read buffers. It is not the geometry or any captured operands.
        plan = _plan(face, metadata, _Growth(G, R, cancel))
        return P.OwnedSolve(plan, work)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise


def _planned_second_moment(face, *, budget, cancel=None):
    """Return owner of {'moment', 'inventory'}; no geometry is rounded.

    Cancellation checkpoints surround the frozen numerical helper; its Python
    polygon loops are not yet scalar-cancellable. The metadata pass is checked
    per expression. Caller must keep this owner live with all borrowed moments.
    """
    owner = admit(face, budget=budget, cancel=cancel)
    work = owner._workspace
    try:
        plan = owner.value
        work.resize_before_allocation_or_after_drop(plan.total_bytes)
        _check(cancel)
        from atlas_tectonics._private.integration.heat import functionals_kernel as F
        moment = F.face_second_moment(face)
        _check(cancel)
        owner._value = dict(moment=moment, inventory=plan)
        # The original helper and metadata arithmetic frames have returned, so
        # their points/fans/scalars are no longer live. Only the independently
        # bounded moment/plan is borrowed from this owner on successful return.
        work.resize_before_allocation_or_after_drop(plan.retained_bytes)
        return owner
    except BaseException:
        owner._workspace = None
        owner._value = None
        work.__exit__(*sys.exc_info())
        raise


# Unchanged prospective polygon moment, transferred to actual retained shape.
#
# M1 (_planned_second_moment) already admits every expression before calculation. Once its numerical frame
# returns, retain the exact moment and unchanged immutable plan using complete
# object counts; do not keep M1's generic128KiB result-container allowance perface.
#
# R3 retains through owned value r3: the moment that exists is charged at the
# blocks it occupies. M1 and its plan are unchanged.
#
# R4 retains through retained_record_blocks (formerly owned value r4), which counts by counted blocks r2 and adds
# that module's allowance for the early instances of the plan's class.

def second_moment(face, *, budget, cancel=None):
    if 'vertices_m' not in face and '_indexed_view' in face:
        from atlas_tectonics._private.integration.heat import heat_payload_indexed_patch as _INDEXED_PAYLOAD
        face = _INDEXED_PAYLOAD.moment_face(face)
    owner = _planned_second_moment(face, budget=budget, cancel=cancel)
    try:
        return RETAIN.transfer(owner, budget=budget, cancelled=cancel,
            category='heat-retained-polygon-moment', record_types=(MomentPlan,))
    except BaseException:
        owner.__exit__(*sys.exc_info())
        raise
