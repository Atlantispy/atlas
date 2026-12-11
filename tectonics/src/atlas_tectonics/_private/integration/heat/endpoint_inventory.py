"""Fast-rounding, zero-aware shape successor; executable assembly is unchanged.

The supplied rows already exist under their caller's lease. This streaming
metadata pass bounds the exact sum/product sizes separately for every assembled
coefficient, exploiting only proved power-of-two denominators. It changes no
arithmetic or rounding. GMP/Decimal scratch uses the installed native accounting
policy, not a guarantee about an allocator, caches, imports or reconstruction.
"""
from concurrent.futures import CancelledError
from dataclasses import dataclass
from fractions import Fraction
from itertools import chain
import sys

from atlas_tectonics._private.integration.heat import endpoint_assembly as A
from atlas_tectonics._private.integration.heat import endpoint_assembly_inventory as EAI
from atlas_tectonics._private.integration.heat import rounding_inventory as ROUND


@dataclass(frozen=True)
class Shape:
    numerator: int
    denominator: int
    dyadic: bool


def add_shape(a, b):
    return Shape(*EAI.add_shape_raw(a.numerator, a.denominator, a.dyadic,
                                     b.numerator, b.denominator, b.dyadic))


def multiply_shape(a, b):
    return Shape(*EAI.multiply_shape_raw(a.numerator, a.denominator, a.dyadic,
                                          b.numerator, b.denominator, b.dyadic))


@dataclass(frozen=True)
class InventoryPlan:
    inventory: A.DiagnosticInventory
    components: tuple
    coefficients: int
    maximum_accumulator_bits: int
    conversion: ROUND.ConversionGrowth
    prospective_accounted_policy: bool = True
    allocator_or_rss_bound: bool = False
    whole_method_admission: bool = False
    contribution_count: int = 0
    shallow_maximum: int = 2048
    refinement_original_maximum: int = 1
    refinement_original_eligible: bool = True
    owned_retained_count: int = 0    # summed on the owned route only
    owned_endpoint_storage: int = 0


def derive(rows, cells, boundary, *, witness, budget, cancel=None):
    return _derive(rows, cells, boundary, witness=witness,
                   budget=budget, cancel=cancel, owned=False)


def _derive_owned(rows, cells, boundary, *, witness, budget, cancel=None):
    return _derive(rows, cells, boundary, witness=witness,
                   budget=budget, cancel=cancel, owned=True)


def _derive(rows, cells, boundary, *, witness, budget, cancel, owned):
    """Inspect typed owned rows; return inventory for unchanged A.assemble.

    No rows/coefficients/Decimal digit arrays are copied. Temporary shape maps
    have an admitted contribution-count bound. Admitted metadata work survives
    escaped failures using the native workspace rule. Caller must not mutate
    input objects between this inspection and the immediately following solve.
    """
    def check():
        if cancel is not None and cancel():
            raise CancelledError('Endpoint inventory cancelled')

    check()
    gmp = A._library()
    mpq_type = gmp.mpq
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    from atlas_tectonics.integration.coupling.spatial_transport import _json_encoding_capacity

    def owned_bytes(value):
        if type(value) is Fraction:
            shallow = sys.getsizeof(value)
            return shallow+sys.getsizeof(value.numerator)+sys.getsizeof(value.denominator), shallow
        size = sys.getsizeof(value)
        return size, size

    # Counts and scalar sizes only before any per-coefficient map is created.
    weights = owners = input_bytes = 0
    largest = 2048
    refinement_original_maximum, refinement_original_eligible = 1, True
    for row in rows:
        if cancel is not None:
            check()
        row_bounds = row['bounds']
        n_row_owners = len(row['owners'])
        n_row_bounds = len(row_bounds)
        weights += n_row_bounds
        owners += n_row_owners*n_row_bounds
        input_bytes += 2048+4*len(row['face_id'])+1024*len(row['ordered_keys'])
        for key, pair in row_bounds.items():
            input_bytes += 512+sum(sys.getsizeof(item) for item in key)
            p0, p1 = pair
            size0, shallow0 = owned_bytes(p0)
            refinement_original_maximum = max(refinement_original_maximum, shallow0)
            refinement_original_eligible = refinement_original_eligible and type(p0) in (mpq_type, int)
            input_bytes += size0
            largest = max(largest, size0)
            if p1 is p0:
                input_bytes += size0
            else:
                size1, shallow1 = owned_bytes(p1)
                refinement_original_maximum = max(refinement_original_maximum, shallow1)
                refinement_original_eligible = refinement_original_eligible and type(p1) in (mpq_type, int)
                input_bytes += size1
                largest = max(largest, size1)
    shallow_maximum = max(2048, refinement_original_maximum)
    for key, entry in boundary.items():
        size, shallow = owned_bytes(entry[1])
        shallow_maximum = max(shallow_maximum, shallow)
        input_bytes += 1024+4*len(key)+size
        largest = max(largest, size)
    scan_bytes = (1 << 20)+2048*(owners+cells+len(boundary))+16*largest
    with R.OwnedWorkspace(budget, scan_bytes, category='heat-endpoint-inventory-metadata', cancelled=cancel):
        witness_bytes, witness_codec = _json_encoding_capacity(witness, budget)
        input_bytes += witness_codec+sys.getsizeof(rows)+sys.getsizeof(boundary)

        shape_tuple, add_shape_raw, multiply_shape_raw = EAI.shape_tuple, EAI.add_shape_raw, EAI.multiply_shape_raw
        native_slot_bytes = R.native_slot_bytes
        zero = (1, 1, True)
        wall = [[zero, zero] for _ in range(cells)]
        op = {}
        max_bits = conversion_bits = conversion_part = 1
        tie_bits = tie_part = 0
        retained_endpoint_bytes = 0
        owned_retained = owned_endpoint_storage = 0
        if cancel is None:
            R._installed_policy()
            policy_checked = True
            bshape = {key: shape_tuple(entry[1], mpq_type) for key, entry in boundary.items()}
        else:
            policy_checked = False
            bshape = {}
            for key, entry in boundary.items():
                check()
                bshape[key] = shape_tuple(entry[1], mpq_type)
        for row in rows:
            row_owners = row['owners']
            for key, pair in row['bounds'].items():
                if cancel is not None:
                    check()
                kind, index = key
                p0, p1 = pair
                if cancel is not None:
                    check()
                    s0 = shape_tuple(p0, mpq_type)
                    check()
                    s1 = shape_tuple(p1, mpq_type)
                else:
                    s0 = shape_tuple(p0, mpq_type)
                    s1 = s0 if p0 is p1 else shape_tuple(p1, mpq_type)
                n0, d0, y0 = s0
                n1, d1, y1 = s1
                ez0 = p0 == 0
                ez1 = p1 == 0
                unequal = False if p0 is p1 else p0 != p1
                sum0 = n0+d0
                sum1 = n1+d1
                if sum0 > conversion_bits:
                    conversion_bits = sum0
                if sum1 > conversion_bits:
                    conversion_bits = sum1
                if n0 > conversion_part:
                    conversion_part = n0
                if d0 > conversion_part:
                    conversion_part = d0
                if n1 > conversion_part:
                    conversion_part = n1
                if d1 > conversion_part:
                    conversion_part = d1
                if unequal:
                    if sum0 > tie_bits:
                        tie_bits = sum0
                    if sum1 > tie_bits:
                        tie_bits = sum1
                    if n0 > tie_part:
                        tie_part = n0
                    if d0 > tie_part:
                        tie_part = d0
                    if n1 > tie_part:
                        tie_part = n1
                    if d1 > tie_part:
                        tie_part = d1
                source0, source1 = s0, s1
                for owner, sign in row_owners:
                    if kind == 'cell':
                        op_key = (owner, index)
                        target = op.get(op_key)
                        if target is None:
                            target = op[op_key] = [zero, zero]
                        c0, c1 = s0, s1
                        z0, z1 = ez0, ez1
                    elif kind in ('wall', 'power') and index in bshape:
                        if cancel is not None:
                            if owned:
                                # Keep both original cancellation opportunities.
                                check()
                                check()
                            else:
                                check()
                                source0 = shape_tuple(p0, mpq_type)
                                check()
                                source1 = shape_tuple(p1, mpq_type)
                        fn, fd, fy = bshape[index]
                        bval = boundary[index][1]
                        factor_zero = bval == 0
                        z0 = factor_zero or ez0
                        z1 = factor_zero or ez1
                        sn0, sd0, sy0 = source0
                        sn1, sd1, sy1 = source1
                        # Multiplication still executes in the unchanged assembler.
                        # Fund all original operand/product scratch BEFORE crediting
                        # the proved zero RESULT as canonical 0/1. Per-face rounding
                        # still covers every original (possibly giant) endpoint.
                        if z0:
                            mb = 4*(sn0+sd0+fn+fd)
                            if mb > max_bits:
                                max_bits = mb
                            c0 = zero
                        else:
                            c0 = multiply_shape_raw(sn0, sd0, sy0, fn, fd, fy)
                        if z1:
                            mb = 4*(sn1+sd1+fn+fd)
                            if mb > max_bits:
                                max_bits = mb
                            c1 = zero
                        else:
                            c1 = multiply_shape_raw(sn1, sd1, sy1, fn, fd, fy)
                        if bval < 0:
                            c0, c1 = c1, c0
                            z0, z1 = z1, z0
                        target = wall[owner]
                    else:
                        raise ValueError('Complete declared physical observations required')
                    # Negative scale swaps endpoints. Both widths are covered.
                    if sign == 1:
                        inc0, inc1 = c0, c1
                        kz0, kz1 = z0, z1
                    else:
                        inc0, inc1 = c1, c0
                        kz0, kz1 = z1, z0
                    if not kz0:
                        an, ad, ay = target[0]
                        bn, bd, by = inc0
                        mb = 4*(an+ad+bn+bd)
                        if mb > max_bits:
                            max_bits = mb
                        rn, rd, ry = add_shape_raw(an, ad, ay, bn, bd, by)
                        target[0] = (rn, rd, ry)
                        rsum = rn+rd
                        if rsum > conversion_bits:
                            conversion_bits = rsum
                        if rn > conversion_part:
                            conversion_part = rn
                        if rd > conversion_part:
                            conversion_part = rd
                    if not kz1:
                        an, ad, ay = target[1]
                        bn, bd, by = inc1
                        mb = 4*(an+ad+bn+bd)
                        if mb > max_bits:
                            max_bits = mb
                        rn, rd, ry = add_shape_raw(an, ad, ay, bn, bd, by)
                        target[1] = (rn, rd, ry)
                        rsum = rn+rd
                        if rsum > conversion_bits:
                            conversion_bits = rsum
                        if rn > conversion_part:
                            conversion_part = rn
                        if rd > conversion_part:
                            conversion_part = rd
                if owned and not (ez0 and ez1 or kind != 'cell' and boundary[index][1] == 0):
                    # the interval inventory's retained endpoint storage, from this pass's shapes
                    # (plan40b_c8 inventory, exact-zero pairs skipped as there).
                    if not policy_checked:
                        R._installed_policy()
                        policy_checked = True
                    n_owners = len(row_owners)
                    owned_retained += n_owners
                    if kind == 'cell':
                        un0, ud0, _ = source0
                        un1, ud1, _ = source1
                    else:
                        fn, fd, fy = bshape[index]
                        if ez0:
                            un0, ud0 = 1, 1
                        else:
                            un0, ud0, _ = multiply_shape_raw(source0[0], source0[1], source0[2], fn, fd, fy)
                        if ez1:
                            un1, ud1 = 1, 1
                        else:
                            un1, ud1, _ = multiply_shape_raw(source1[0], source1[1], source1[2], fn, fd, fy)
                    slot0 = native_slot_bytes(un0, ud0)
                    slot1 = native_slot_bytes(un1, ud1)
                    owned_endpoint_storage += n_owners*(max(slot0, sys.getsizeof(p0))+max(slot1, sys.getsizeof(p1)))
        if not policy_checked:
            R._installed_policy()
            policy_checked = True
        for (an, ad, _), (bn, bd, _) in chain(op.values(), wall):
            retained_endpoint_bytes += native_slot_bytes(an, ad)+native_slot_bytes(bn, bd)
            # Aggregate equality/cancellation is unknown to the shape pass.
            # Fund its complete neighbouring-Decimal branch conservatively.
            asum = an+ad
            bsum = bn+bd
            if asum > tie_bits:
                tie_bits = asum
            if bsum > tie_bits:
                tie_bits = bsum
            if an > tie_part:
                tie_part = an
            if ad > tie_part:
                tie_part = ad
            if bn > tie_part:
                tie_part = bn
            if bd > tie_part:
                tie_part = bd
        growth = ROUND._derived_conversion_growth(conversion_bits, conversion_part,
            tie_part_bits=tie_bits, tie_maximum_part_bits=tie_part)
        scalar = R.native_workspace_allowance(max(max_bits, growth.exact_scalar_expression_bits), 64)
        decimal = growth.python_conversion_bytes
        containers = 2048*(weights+owners+cells+len(rows)+len(boundary)+1)
        codec = 2*witness_codec+4*witness_bytes
        # CertifiedFace and RoundedFace generations, Decimal values/slots,
        # immutable operator/wall tuples, signatures, witness and plan records.
        result = (4096+2048*(2*len(rows)+cells+len(boundary))
                  +1024*(weights+len(op)+cells)+2*witness_bytes)
        work = scalar+decimal+containers+retained_endpoint_bytes+codec+scan_bytes
        inventory = A.DiagnosticInventory(max(1, input_bytes), work, result,
            'Derived per-coefficient exact growth with proved-zero results after operand scratch; '
            'fast converter and adjacent-tie scalar widths derived, no arithmetic changed; not allocator/RSS or whole-method admission.')
        inventory.total()
        check()
        return InventoryPlan(inventory, (('exact_accumulators', retained_endpoint_bytes),
            ('native_scalar_work', scalar), ('decimal_conversion', decimal), ('containers', containers),
            ('metadata_scan', scan_bytes), ('codec', codec)), len(op)+cells, conversion_bits, growth,
            contribution_count=owners, shallow_maximum=shallow_maximum,
            refinement_original_maximum=refinement_original_maximum,
            refinement_original_eligible=refinement_original_eligible,
            owned_retained_count=owned_retained, owned_endpoint_storage=owned_endpoint_storage)
