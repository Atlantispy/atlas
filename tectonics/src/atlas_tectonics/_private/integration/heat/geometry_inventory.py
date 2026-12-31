"""Plan40B explicit new public source binding; historical receipts are unchanged.

Owned startup preparation from an issued metric; no reconstruction admission.

The immutable metric and caller boundary are already owned. A scalar-only JSON
token scan bounds the simultaneous decode text, objects and parser containers;
the LOW inventory follows its actual per-face rational expressions. Admission
precedes record decoding and LOW extraction. Work is deliberately retained with
the output, without credit for aliases or early release.

The 1024-byte container unit and GMP workspace/recycled-slot conventions are
accounting policies, NOT allocator, scratch or RSS proofs. No polygon moment,
support selection, MPFR certificate, exact fallback or retained HIGH row is
admitted here. Imports/runtime and supplied metric ownership remain external.
This is a useful stage, not a whole-method resource certificate or native port.
"""
from concurrent.futures import CancelledError
from dataclasses import dataclass, replace
from fractions import Fraction
import math
import sys

from atlas_tectonics._private.integration.heat import low_geometry_kernel as LOW
from atlas_tectonics._private.integration.heat import heat_payload_indexed_patch as INDEXED_PAYLOAD
from atlas_tectonics._private.integration.heat import low_ledger_inventory as L
from atlas_tectonics._private.integration.heat import decimal_sparse_core as P
from atlas_tectonics._private.integration.heat import issuer_resources as JSON
from atlas_shared.execution import process_meter as METER

UNIT = L.CONTAINER_UNIT


def _check(cancel):
    if cancel is not None and cancel():
        raise CancelledError('Heat startup inventory cancelled')


def _size(count):
    return count


@dataclass(frozen=True)
class PreparationPlan:
    metadata_bytes: int
    components: tuple
    counts: tuple
    conductance_shapes: tuple
    geometry_id: str
    prospective_accounted_policy: bool = True
    allocator_or_rss_bound: bool = False
    reconstruction_admitted: bool = False
    whole_method_admission: bool = False

    @property
    def total_bytes(self):
        return (self.metadata_bytes+sum(value for _, value in self.components))


def json_decode_inventory(encoded, *, cancel=None):
    """Scan native canonical ASCII JSON without decoding/copying any token.

    This is sizing, not a replacement JSON validator. Only call on an issued
    metric's canonical encoding. Escaped string bytes overbound decoded code
    points. Four bytes/code point cover non-BMP Unicode; four bits/number byte
    cover integer payload. Units count values, container entries, parser/memo
    tables and active nesting. json.loads remains the original semantic reader.
    Caller owns the small scalar scan frame before this function is entered.
    """
    strings = atoms = containers = entries = depth = deepest = 0
    string_bytes = number_bytes = 0
    quoted = escaped = atom = False
    for offset, byte in enumerate(encoded):
        if offset % 4096 == 0:
            _check(cancel)
        if quoted:
            if escaped:
                escaped = False
                string_bytes += 1
            elif byte == 92:
                escaped = True
                string_bytes += 1
            elif byte == 34:
                quoted = False
            else:
                string_bytes += 1
        elif byte == 34:
            strings += 1
            quoted, atom = True, False
        elif byte in (91, 123):
            containers += 1
            depth += 1
            deepest = max(deepest, depth)
            atom = False
        elif byte in (93, 125):
            depth -= 1
            atom = False
        elif byte in (44, 58):
            entries += 1
            atom = False
        elif byte in (9, 10, 13, 32):
            atom = False
        else:
            if not atom:
                atoms += 1
                atom = True
            number_bytes += 1  # booleans/null overcharged as integer tokens
    _check(cancel)
    units = strings+atoms+containers+entries+deepest+1
    # Full decode text plus possible parser text copies; string payload, numeric
    # payload, objects/tables. No assumption of key interning or alias reuse.
    return (UNIT*units+8*len(encoded)+4*string_bytes+4*number_bytes), (
        ('json_strings', strings), ('json_atoms', atoms), ('json_containers', containers),
        ('json_entries', entries), ('json_depth', deepest), ('json_bytes', len(encoded)))


def _derive(geometry, conductivity, boundary, metadata_bytes, R, G, cancel):
    ar = L.RationalGrowth(G, R, cancel)
    n, nf = len(geometry._cells), len(geometry._incidence)
    # Same binary64 projection as the existing uniform forward kernel and LOW.
    k = float(conductivity)
    if not math.isfinite(k) or k <= 0:
        raise ValueError('Positive finite uniform conductivity required')
    ks = ar.q(k)
    exposed = 0
    shapes = []
    rational_slots = n*ar.slot(ks)
    boundary_slots = 0
    for fi, (fid, linked) in enumerate(zip(geometry._face_ids, geometry._incidence, strict=True)):
        _check(cancel)
        i, _ = linked[0]
        first = geometry._cells[i]
        slot = first[2].index(fi)
        ns = [ar.q(value) for value in first[5][slot]]
        area = ar.total(ar.op('multiply', value, value) for value in ns)
        ds = [ar.q(geometry._cells[owner][6][geometry._cells[owner][2].index(fi)]) for owner, _ in linked]
        if len(linked) == 2:
            den = ar.total(ar.op('divide', value, ks) for value in ds)
            conductance = ar.op('divide', area, den)
        else:
            exposed += 1
            kind, value = boundary.get(fid, ('power', 0.))
            value = float(value)
            boundary_slots += ar.slot(ar.q(value))
            conductance = (ar.op('divide', ar.op('multiply', ks, area), ds[0])
                           if kind == 'temperature' else L.ZERO)
        shapes.append((conductance.numerator, conductance.denominator))
        # The rows keep the conductance and its negative. The other slots and the
        # distances are room to make them, all charged.
        rational_slots += 5*ar.slot(conductance)+sum(ar.slot(value) for value in ds)
    if INDEXED_PAYLOAD.is_indexed(geometry):
        decode_bytes, json_counts = INDEXED_PAYLOAD.indexed_inventory(geometry, cancel=cancel)
    else:
        decode_bytes, json_counts = json_decode_inventory(geometry._encoded, cancel=cancel)
    components = (('record_decode_text_objects_parser', decode_bytes),
        ('low_containers_and_retained_identifiers', UNIT*(4*n+28*nf+8*exposed+16)),
        ('low_rational_generations', rational_slots+boundary_slots),
        ('low_scalar_expression_workspace', ar.scalar_work()))
    plan = PreparationPlan(metadata_bytes, components,
        (('cells', n), ('faces', nf), ('exterior_faces', exposed), *json_counts),
        tuple(shapes), geometry.geometry_id)
    plan.total_bytes
    return plan


class OwnedPreparation(P.OwnedSolve):
    def __init__(self, value, workspace, geometry):
        super().__init__(value, workspace)
        self._geometry = geometry

    def close(self):
        super().close()
        self._geometry = None


def _base_admit(geometry, conductivity, boundary, *, budget, cancel=None):
    """Return an owned prospective plan; no payload decode/LOW output yet."""
    _check(cancel)
    from atlas_tectonics._exact_runtime import selected
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    G = selected.library()
    # No rational getters/arrays before the metadata lease. Native metric uses
    # Fraction; its integer getters borrow immutable already-owned ints.
    largest = 2048
    def inspect_scalar(value):
        nonlocal largest
        if type(value) is Fraction:
            largest = max(largest, sys.getsizeof(value.numerator), sys.getsizeof(value.denominator))
        else:
            largest = max(largest, sys.getsizeof(value))
    inspect_scalar(conductivity)
    for key, entry in boundary.items():
        _check(cancel)
        inspect_scalar(entry[1])
    for cell in geometry._cells:
        _check(cancel)
        for vector in cell[5]:
            for value in vector:
                largest = max(largest, sys.getsizeof(value.numerator), sys.getsizeof(value.denominator))
        for value in cell[6]:
            largest = max(largest, sys.getsizeof(value.numerator), sys.getsizeof(value.denominator))
    metadata_bytes = (262144+UNIT*(len(geometry._cells)+4*len(geometry._incidence)+1)
        +R.native_workspace_allowance(8*largest, 32))
    work = R.OwnedWorkspace(budget, metadata_bytes, category='heat-startup-inventory', cancelled=cancel)
    work.__enter__()
    try:
        plan = _derive(geometry, conductivity, boundary, metadata_bytes, R, G, cancel)
        return OwnedPreparation(plan, work, geometry)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise


# Owned startup preparation with a derived inventory for its one record decode.
#
# admit and prepare (formerly r3) over _base_admit (formerly r1). Admission, source pins, the LOW
# inventory, extraction order and the returned owner and plan classes are r1's:
# the stage-lifetime helper recognises them unchanged. One component of the
# plan differs, ``record_decode_text_objects_parser``, the inventory for the
# ``geometry.record()`` decode of the issued metric encoding.
#
# r1 charged the installed 1024-byte container unit to every string, number,
# container and separator of that encoding, the policy that sizes exact values,
# and kept that one figure for the life of the stage. This module charges what
# CPython 3.12 json.loads can allocate for those bytes, taken from issuer
# resources r4. While the record is decoded the component is r4's peak figure:
# the text copy, every object the decode can leave, the key memo and the one
# container being resized, sized in advance from the bytes. Once
# ``geometry.record()`` has returned, the decoded record is counted and the
# component falls to what it holds, as for any r4 view. The LOW containers,
# rational generations and scalar workspace keep the r1 figures. Where the r4
# runtime probe does not hold, the r1 figure is kept throughout.
#
# r3 is r2 with one addition. ``geometry.record()`` is one json.loads with no safe
# point inside it. Where the caller's forward call is metered (process meter r1),
# that step keeps the plan's calculated figure for the decode reserved across it
# as a declared single step; without a meter the statement does nothing. Plan,
# admission, order and every figure are r2's.
#
# Accounting policy, NOT an allocator, scratch or RSS proof, as r1 states. This
# is a useful stage, not a whole-method resource certificate or native port.

DECODE = 'record_decode_text_objects_parser'


def _with_decode(plan, count):
    return replace(plan, components=tuple(
        (name, count if name == DECODE else value) for name, value in plan.components))


def admit(geometry, conductivity, boundary, *, budget, cancel=None):
    """_base_admit's owned prospective plan with its record decode re-sized; no decode yet."""
    geometry.fill_distances(cancel)
    owner = _base_admit(geometry, conductivity, boundary, budget=budget, cancel=cancel)
    try:
        plan = owner.value
        if not INDEXED_PAYLOAD.is_indexed(geometry) and JSON.select_policy() == JSON.DERIVED:
            # Still inside r1's metadata lease: a token scan that copies nothing.
            owner._value = _with_decode(plan, JSON.json_cost(geometry._encoded, cancel).decode_peak_bytes)
            owner.value.total_bytes
        return owner
    except BaseException:
        owner.__exit__(*sys.exc_info())
        raise


def prepare_low(geometry, conductivity, boundary, *, budget, closed=frozenset(), cancel=None):
    """Own LOW rows without materialising a second copy of the HHO metric."""
    owner = admit(geometry, conductivity, boundary, budget=budget, cancel=cancel)
    try:
        amount = owner.value.total_bytes - dict(owner.value.components)[DECODE]
        owner._workspace.resize_before_allocation_or_after_drop(amount)
        owner._value = LOW.prepare_geometry(geometry, conductivity, boundary, closed=closed, cancel=cancel)
        return owner
    except BaseException:
        owner.__exit__(*sys.exc_info())
        raise


def prepare(geometry, conductivity, boundary, *, budget, cancel=None, _trusted=False):
    """Return owner of {'prepared', 'payload', 'inventory'}; borrow while live.

    Startup order/numbers are unchanged: LOW extraction then geometry.record().
    No mathematical or numerical reconstruction work is called by this stage.
    """
    owner = admit(geometry, conductivity, boundary, budget=budget, cancel=cancel)
    work = owner._workspace
    try:
        plan = owner.value
        work.resize_before_allocation_or_after_drop(plan.total_bytes)
        _check(cancel)
        prepared = LOW.prepare_geometry(geometry, conductivity, boundary, cancel=cancel)
        _check(cancel)
        if INDEXED_PAYLOAD.is_indexed(geometry):
            payload_owner = work.stack.enter_context(INDEXED_PAYLOAD.materialise(
                geometry, budget=budget, cancel=cancel, _trusted=_trusted))
            payload = payload_owner.value
        else:
            # One json.loads, no safe point inside: a declared single step of a metered call.
            with METER.burst(budget, dict(plan.components)[DECODE]):
                payload = geometry.record()
            _check(cancel)
            if JSON.select_policy() == JSON.DERIVED:
                # geometry.record() is one json.loads of the issued encoding and
                # has returned: its text copy, key memo and growth transients are
                # dropped. The decoded record is counted under the plan's peak
                # figure, and only what it holds stays in the plan.
                cost = JSON.json_cost(geometry._encoded, cancel)
                if dict(plan.components)[DECODE] == cost.decode_peak_bytes:
                    held = min(cost.decode_retained_bytes, JSON.held_bytes(payload, cost, cancel))
                    plan = _with_decode(plan, held)
                    work.resize_before_allocation_or_after_drop(plan.total_bytes)
        owner._value = dict(prepared=prepared, payload=payload, inventory=plan)
        return owner
    except BaseException:
        owner._workspace = None
        owner._value = None
        work.__exit__(*sys.exc_info())
        raise
