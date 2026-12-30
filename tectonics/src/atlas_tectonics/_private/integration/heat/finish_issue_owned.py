"""Private exact r3 issuance with fixed-operation, actual-width admission.

The frozen numerical checks, record fields and their order are retained.
Method/source identities describe this successor. No native origin, native
production issue, whole-method admission or allocator/RSS bound is conferred.
The caller supplies and keeps its original exact GMP inputs owned. This owner
also charges its retained copies, all audit arrays and the complete record.
Every native arithmetic operation is admitted before execution. The final
codec envelope is derived from actual final entry widths before formatting;
one canonical encoding supplies the identity preimage and the sealed result.

The result graph and sealed bytes remain owned until normal close. Current
scalar/codec workspace settles only after the producer frame has gone.
Failed frames preserve their workspace and arrays. No static
symbolic issue-growth inventory, solver, geometry or FINISH route runs here.

The process meter covers the growing buffer and final immutable copy. The
identity hashes the canonical record with the result_id field omitted.
"""

from concurrent.futures import CancelledError
from contextlib import ExitStack
from dataclasses import dataclass, field
from hashlib import sha256
from json.encoder import encode_basestring_ascii
import math
import sys
from types import MappingProxyType
import weakref

from atlas_shared.exact.exact_arithmetic import CarrySum
from atlas_tectonics._private.integration.heat import correction_owned as O
from atlas_tectonics._private.integration.heat import finish_entry_arithmetic as E
from atlas_tectonics._private.integration.heat import finish_codec_inventory as C
from atlas_tectonics._private.integration.heat import finish_kernel as K
from atlas_shared.execution import process_meter as METER


@dataclass(frozen=True, slots=True, weakref_slot=True)
class _IssuedSealBundle:
    """Immutable sealed forward result and values bound to exact _sealed bytes."""
    seal: bytes
    result_id: str
    method_id: str
    face_ids: tuple
    physical_faces: tuple
    old_energy: tuple
    capacity: tuple
    source_energy: tuple
    corrected_energy_exact: tuple
    enthalpy_j: tuple
    temperature_k: tuple
    boundary_temperature: MappingProxyType
    prescribed_boundary_energy: MappingProxyType
    exact_cell_residual: tuple
    stock_projection_residual: tuple
    public_cell_residual: tuple
    target: object
    source_total: object
    outward: object
    layer_loaded_enthalpy_j: object = None
    layer_split_delta_j: object = None
    layer_rock_bounds_k: object = None
    layer_wall_in_j: object = None
    _workspace: object = field(default=None, repr=False, compare=False)
    _finalizer: object = field(default=None, repr=False, compare=False)

    def close(self):
        finalizer = self._finalizer
        if finalizer is not None:
            object.__setattr__(self, '_finalizer', None)
            finalizer.detach()
        workspace = self._workspace
        if workspace is not None:
            object.__setattr__(self, '_workspace', None)
            workspace.__exit__(None, None, None)


def _close_bundle_workspace(workspace):
    workspace.__exit__(None, None, None)


def _clear_sealed_output(sealed_output):
    if sealed_output is None:
        return
    for entry in sealed_output:
        closer = getattr(entry, 'close', None)
        if closer is not None:
            closer()
    sealed_output.clear()


METHOD = 'private:standalone-conservative-physical-face-finish-r7'


class LoadedRangeError(ValueError):
    """A complete corrected state failed the loaded range check."""


class _IssueArithmetic(E.Arithmetic):
    def absolute(self, value):
        return self.neg(value) if self.less(value, 0) else value

    def maximum(self, values):
        iterator = iter(values)
        result = next(iterator)
        for value in iterator:
            if self.less(result, value):
                result = value
        return result

    def total(self, values):
        carry = CarrySum(0, combine=lambda left, right: self.op('add', left, right))
        for value in values:
            self.check()
            carry.add(value)
        return carry.total()

    def represented(self, value):
        self.reserve(max(self.peak_bits, 1075))
        return self.G.mpq(value)

    def native_float(self, value):
        shape = self.shape(value)
        self.reserve(max(shape.numerator_bits, shape.denominator_bits, 1075))
        return float(value)

    def loaded_residual(self, energy, faces, load):
        plus, minus = [[e] for e in energy], [[b] for b in load]
        for i, j, amount in faces:
            plus[i].append(amount)
            if j is not None:
                minus[j].append(amount)
        return self.cell_sums(plus, minus)[1]


class IssueOwner(O.OwnedSolve):
    @property
    def inventory(self):
        self.value
        ar = self._workspace.arithmetic
        return dict(route='FIXED_ISSUE_ACTUAL_WIDTHS_AND_SEQUENTIAL_CODEC',
            operations=ar.operations, retained_array_bytes=ar.live,
            scalar_peak_bits=ar.peak_bits, scalar_slots=64,
            reserved_bytes=ar.workspace.lease.count,
            codec_chars=ar.codec.json_chars, codec_bytes=ar.codec.total_bytes,
            whole_record_buffers=ar.codec.whole_record_buffers,
            allocator_or_rss_bound=False, native_origin_bound=False)


def _codec_plan(record, ar):
    """Count the complete already-owned record without formatting any value.

    This structural walk covers all actual keys/literals/identifiers,
    avoiding a source-size proxy for fixed metadata. It funds escaped text as
    text, exact rationals by their current bit widths, and public floats by the
    fixed binary64 repr bound. Containers/frames were admitted separately.
    """
    component = text = 0
    mpq_type = ar._mpq_type

    def count(value):
        nonlocal component, text
        ar.check()
        t = type(value)
        if t is str:
            text = max(text, len(value))
            return C.json_text_chars(len(value))
        if t is mpq_type:
            numerator_bits, denominator_bits = ar._bits(value)
            numerator_digits = C.decimal_digit_bound(numerator_bits)
            denominator_digits = C.decimal_digit_bound(denominator_bits)
            component = max(component, numerator_digits+1, denominator_digits)
            return C._rational_chars_from_digits(numerator_digits, denominator_digits)
        if t is bool:
            return 5
        if value is None:
            return 4
        if t is int:
            width = C.decimal_digit_bound(value.bit_length())+int(value < 0)
            component = max(component, width)
            return width
        if t is float:
            return 32
        if t in (list, tuple):
            return 2+max(0, len(value)-1)+sum(count(v) for v in value)
        if t is dict:
            return 2+max(0, len(value)-1)+sum(count(k)+1+count(v) for k, v in value.items())
        raise TypeError('Unexpected fixed issue codec value')

    chars = count(record)+C.RESULT_ID_FIELD_CHARS
    return C.codec_inventory(chars, component, max(text, 64, len('result_id')))


def _loaded_bounds(ar, old, cap, source, faces, fixed, powers, layer_background,
                   *, load=None, non_fixed_exterior=None):
    """Background hull in kelvin, before any cell-local wall transfer or split offset."""
    if layer_background is not None or load is None:
        base = old if layer_background is None else layer_background
        values = ar.array(len(old))
        for i, (e, s) in enumerate(zip(base, source, strict=True)):
            ar.put(values, i, ar.op('add', e, s))
    else:
        values = load
    if non_fixed_exterior is None:
        non_fixed_exterior = [f for f, (_, j, _) in enumerate(faces) if j is None and f not in fixed]
    for f in non_fixed_exterior:
        amount = powers.get(f, 0)
        if amount:
            if values is load:
                values = ar.copy(load[1])
            i = faces[f][0]
            ar.put(values, i, ar.op('subtract', values[1][i], amount))
    low = high = ar.op('divide', values[1][0], cap[0])
    for i in range(1, len(old)):
        t = ar.op('divide', values[1][i], cap[i])
        low = ar.minimum(low, t)
        if ar.less(high, t):
            high = t
    for t in fixed.values():
        low = ar.minimum(low, t)
        if ar.less(high, t):
            high = t
    return low, high


def _cell_bounds(ar, c, bounds, delta, rock_bounds, wall_in):
    """Exact joules. Only the receiving or giving side can move, by at most the booked heat."""
    low, high = bounds
    bottom, top = ar.op('multiply', c, low), ar.op('multiply', c, high)
    if wall_in:
        if ar.less(0, wall_in):
            if ar.less(high, rock_bounds[1]):
                top = ar.minimum(ar.op('multiply', c, rock_bounds[1]), ar.op('add', top, wall_in))
        elif ar.less(rock_bounds[0], low):
            floor = ar.op('multiply', c, rock_bounds[0])
            bottom = ar.op('add', bottom, wall_in)
            if ar.less(bottom, floor):
                bottom = floor
    if delta:
        bottom, top = ar.op('add', bottom, delta), ar.op('add', top, delta)
    return bottom, top


def _issue(ar, old, cap, new, faces, face_ids, source, retained, target, fixed, powers, sealed_output,
           layer_background=None, layer_delta=None, layer_rock_bounds_k=None, layer_wall_in_j=None):
    check = ar.check
    cap_public = [ar.public(c) for c in cap]
    stocks = [ar.public(e) for e in new]
    temperatures = [e/c for e, c in zip(stocks, cap_public, strict=True)]
    exterior = {f for f, (_, j, _) in enumerate(faces) if j is None}
    non_fixed_exterior = exterior-set(fixed)
    for f in non_fixed_exterior:
        if not ar.equal(faces[f][2], powers.get(f, 0)):
            raise ValueError('An exterior prescribed transfer changed or an undeclared face is non-insulated')
    load = ar.array(len(old))
    for i, (e, s) in enumerate(zip(old, source, strict=True)):
        ar.put(load, i, ar.op('add', e, s))
    if (layer_rock_bounds_k is None) != (layer_wall_in_j is None):
        raise ValueError('Rock bounds and collar-wall heat must be supplied together')
    if layer_rock_bounds_k is not None and (
            layer_background is None or layer_delta is None or len(layer_rock_bounds_k) != 2
            or len(layer_wall_in_j) != len(old) or not ar.less(0, layer_rock_bounds_k[0])
            or ar.less(layer_rock_bounds_k[1], layer_rock_bounds_k[0])):
        raise ValueError('Invalid collar-wall heat or rock bounds for the layer split')
    bounds = _loaded_bounds(ar, old, cap, source, faces, fixed, powers, layer_background,
                            load=load, non_fixed_exterior=non_fixed_exterior)
    exact_bounds = True
    for i, (c, e) in enumerate(zip(cap, new, strict=True)):
        bottom, top = _cell_bounds(ar, c, bounds, None if layer_delta is None else layer_delta[i],
                                   layer_rock_bounds_k, None if layer_wall_in_j is None else layer_wall_in_j[i])
        if ar.less(e, bottom) or ar.less(top, e):
            exact_bounds = False
            break
    public_bounds = exact_bounds and all(map(math.isfinite, temperatures))    # implied enclosure: PUBLIC.enclosed
    if not exact_bounds or not public_bounds:
        raise LoadedRangeError('Corrected state leaves its declared loaded/prescribed/Dirichlet convex hull')
    exact_residual = ar.loaded_residual(new, faces, load[1])
    if any(not ar.equal(a, b) for a, b in zip(exact_residual, retained, strict=True)):
        raise ValueError('Corrected result changed the declared exact per-cell ledger residual')
    residual_max = ar.maximum(ar.absolute(r) for r in exact_residual)
    if ar.less(target, residual_max):
        raise ValueError('Retained exact cell residual exceeds the independently supplied absolute residual target')
    public_stocks = ar.array(len(stocks))
    for i, value in enumerate(stocks):
        ar.put(public_stocks, i, ar.represented(value))
    stock_projection = ar.array(len(new))
    for i, (p, e) in enumerate(zip(public_stocks[1], new, strict=True)):
        ar.put(stock_projection, i, ar.op('subtract', p, e))
    # F-2 (step5-6-twice s4 row 8): public - load + faces = (new - load + faces) + (public - new), exactly; the
    # projection step recomputes all three from the record and tests the identity.
    public_residual = ar.array(len(new))
    for i, (r, p) in enumerate(zip(exact_residual, stock_projection[1], strict=True)):
        ar.put(public_residual, i, ar.op('add', r, p))
    public_residual = public_residual[1]
    # Same exact paired-global sequence: stock-load deltas, exterior amounts,
    # then their sum. Interior denominators never enter this global reduction.
    total = ar.total(ar.op('subtract', energy, b)
                     for energy, b in zip(public_stocks[1], load[1], strict=True))
    outward_carry = CarrySum(ar.G.mpq(0), combine=lambda left, right: ar.op('add', left, right))
    for i, j, amount in faces:
        check()
        if j is None:
            outward_carry.add(amount)
    outward = outward_carry.total()
    global_total = ar.op('add', total, outward)
    boundary_energy = outward if exterior else 0
    source_total = ar.total(source)
    scale = ar.maximum((ar.total(ar.absolute(e) for e in old),
                        ar.total(ar.absolute(e) for e in public_stocks[1]),
                        ar.absolute(source_total), ar.absolute(boundary_energy)))
    relative = ar.op('divide', ar.absolute(global_total), scale)
    if ar.less(ar.G.mpq(1, 10**11), relative):
        raise ValueError('Private booked-ledger global residual exceeds the existing 1e-11 energy gate')
    # Record scalars must also remain owned if the external caller settles the
    # transient scalar envelope after this numerical producer frame has gone.
    ar.copy((target, residual_max, source_total, boundary_energy, global_total, relative))
    record = dict(schema=K.SCHEMA, private_only=True, production_acceptance=False,
        production_issue_called=False,
        native_origin_bound=False, production_resource_admitted=False,
        method_id=METHOD, state_semantics='Authoritative extensive enthalpy and represented capacity; public T=stored E/C is a caloric point representative, not an exact continuum cell mean.',
        endpoint_face_trace_status=K.TRACE_STATUS,
        transfer_semantics='One exact step-integrated outward energy per supplied physical face; opposite owner receives its exact negative. Not an endpoint constitutive flux.',
        face_geometry_certified_by_adapter=False, face_ids=list(face_ids), physical_faces=faces,
        old_energy=old, capacity=cap, source_energy=source, corrected_energy_exact=new,
        enthalpy_j=stocks, temperature_k=temperatures,
        boundary_temperature={str(f): t for f, t in fixed.items()},
        prescribed_boundary_energy={str(f): q for f, q in powers.items()}, derived_loaded_bounds=bounds,
        exact_bounds_pass=exact_bounds, projected_public_bounds_pass=public_bounds,
        exact_cell_residual=exact_residual, stock_projection_residual=stock_projection[1],
        independently_supplied_absolute_residual_target=target,
        exact_cell_residual_max=residual_max, exact_cell_residual_target_pass=True,
        public_cell_residual=public_residual, projection_audit_reconciles_exactly=True,
        exact_global_source_energy=source_total, exact_global_outward_energy=boundary_energy,
        public_global_relative=ar.native_float(relative), optional_supply=dict(status='NOT_REQUESTED_NOT_AN_ADMISSION_REQUIREMENT'),
        exact_public_global_residual=global_total,
        global_balance_evaluation='exact stock/source/exterior identity after all per-cell and projection checks')
    if layer_background is not None:
        record['layer_loaded_enthalpy_j'] = layer_background
    if layer_delta is not None:
        record['layer_split_delta_j'] = layer_delta
    if layer_rock_bounds_k is not None:
        record['layer_rock_bounds_k'] = layer_rock_bounds_k
        record['layer_wall_in_j'] = layer_wall_in_j
    ar.retained_record = record
    ar.codec = _codec_plan(record, ar)
    ar.containers += ar.codec.total_bytes
    ar.reserve(ar.peak_bits)
    # A declared single step of a metered call, at the codec inventory's own figure.
    with METER.burst(ar.workspace.lease.budgets[0], ar.codec.total_bytes):
        sealed = _seal_record(record, check)
        return K.PrivateNumericalResult(sealed)


def _bundle_retained_bytes(record, sealed):
    scalars = (
        record['old_energy'], record['capacity'], record['source_energy'],
        record['corrected_energy_exact'], record['exact_cell_residual'],
        record['stock_projection_residual'], record['public_cell_residual'],
    )
    if 'layer_loaded_enthalpy_j' in record:
        scalars += (record['layer_loaded_enthalpy_j'],)
    if 'layer_split_delta_j' in record:
        scalars += (record['layer_split_delta_j'],)
    if 'layer_rock_bounds_k' in record:
        scalars += (record['layer_rock_bounds_k'], record['layer_wall_in_j'])
    phys_faces = record['physical_faces']
    boundary_t = record['boundary_temperature']
    boundary_q = record['prescribed_boundary_energy']
    return (
        8192 + 256 * (len(record['old_energy']) + len(phys_faces))
        + 128 * (len(boundary_t) + len(boundary_q))
        + len(sealed)
        + sum(sys.getsizeof(v) for seq in scalars for v in seq)
        + sum(sys.getsizeof(amount) for _, _, amount in phys_faces)
        + sum(sys.getsizeof(v) for v in boundary_q.values())
        + sum(sys.getsizeof(v) for v in boundary_t.values())
        + sum(sys.getsizeof(record[k]) for k in (
            'independently_supplied_absolute_residual_target',
            'exact_global_source_energy',
            'exact_global_outward_energy',
        ))
    )


def _attach_issued_bundle(sealed_output, record, sealed, budget):
    retained_bytes = _bundle_retained_bytes(record, sealed)
    bundle_stack = ExitStack()
    try:
        admitted = bundle_stack.enter_context(
            budget.try_reserve(retained_bytes, category='heat-issued-seal-bundle')
        )
    except BaseException:
        bundle_stack.close()
        raise
    if not admitted:
        bundle_stack.close()
        return
    try:
        bundle = _IssuedSealBundle(
            seal=sealed,
            result_id=record['result_id'],
            method_id=record['method_id'],
            face_ids=tuple(record['face_ids']),
            physical_faces=tuple((i, j, amount) for i, j, amount in record['physical_faces']),
            old_energy=tuple(record['old_energy']),
            capacity=tuple(record['capacity']),
            source_energy=tuple(record['source_energy']),
            corrected_energy_exact=tuple(record['corrected_energy_exact']),
            enthalpy_j=tuple(record['enthalpy_j']),
            temperature_k=tuple(record['temperature_k']),
            boundary_temperature=MappingProxyType(dict(record['boundary_temperature'])),
            prescribed_boundary_energy=MappingProxyType(dict(record['prescribed_boundary_energy'])),
            exact_cell_residual=tuple(record['exact_cell_residual']),
            stock_projection_residual=tuple(record['stock_projection_residual']),
            public_cell_residual=tuple(record['public_cell_residual']),
            target=record['independently_supplied_absolute_residual_target'],
            source_total=record['exact_global_source_energy'],
            outward=record['exact_global_outward_energy'],
            layer_loaded_enthalpy_j=(tuple(record['layer_loaded_enthalpy_j'])
                                     if 'layer_loaded_enthalpy_j' in record else None),
            layer_split_delta_j=(tuple(record['layer_split_delta_j'])
                                 if 'layer_split_delta_j' in record else None),
            layer_rock_bounds_k=(tuple(record['layer_rock_bounds_k'])
                                 if 'layer_rock_bounds_k' in record else None),
            layer_wall_in_j=(tuple(record['layer_wall_in_j']) if 'layer_wall_in_j' in record else None),
            _workspace=bundle_stack,
        )
        object.__setattr__(bundle, '_finalizer',
                           weakref.finalize(bundle, _close_bundle_workspace, bundle_stack))
    except BaseException:
        bundle_stack.close()
        raise
    sealed_output.append(bundle)


def _seal_record(record, check):
    """Encode a record canonically with result_id omitted from the preimage."""
    G = K.A.exact_library()
    mpq_type = G.mpq if G is not None else None
    encoder = None
    data = bytearray(b'{')

    def emit_key(key):
        t = type(key)
        if t is str or isinstance(key, str):
            data.extend(encode_basestring_ascii(key).encode('ascii'))
            return
        if key is True:
            token = b'"true"'
        elif key is False:
            token = b'"false"'
        elif key is None:
            token = b'"null"'
        elif t is int:
            token = b'"'+str(key).encode('ascii')+b'"'
        elif t is float:
            if not math.isfinite(key):
                raise ValueError('Out of range float values are not JSON compliant: '+repr(key))
            token = b'"'+repr(key).encode('ascii')+b'"'
        else:
            raise TypeError(f'keys must be str, int, float, bool or None, not {t.__name__}')
        data.extend(token)

    def emit(value):
        nonlocal encoder
        t = type(value)
        if t is mpq_type:
            # Matches K._encode_rational -> ["num","den"] without JSONEncoder generator chunks.
            data.extend(b'["')
            data.extend(value.numerator.digits(10).encode('ascii'))
            data.extend(b'","')
            data.extend(value.denominator.digits(10).encode('ascii'))
            data.extend(b'"]')
            return
        if t is str:
            data.extend(encode_basestring_ascii(value).encode('ascii'))
            return
        if t is int:
            data.extend(str(value).encode('ascii'))
            return
        if t is float:
            if not math.isfinite(value):
                raise ValueError('Out of range float values are not JSON compliant: '+repr(value))
            data.extend(repr(value).encode('ascii'))
            return
        if t is bool:
            data.extend(b'true' if value else b'false')
            return
        if value is None:
            data.extend(b'null')
            return
        if t is list or t is tuple:
            data.extend(b'[')
            for index, item in enumerate(value):
                check()
                if index:
                    data.extend(b',')
                emit(item)
            data.extend(b']')
            return
        if t is dict:
            data.extend(b'{')
            for index, key in enumerate(sorted(value)):
                check()
                if index:
                    data.extend(b',')
                emit_key(key)
                data.extend(b':')
                emit(value[key])
            data.extend(b'}')
            return
        if encoder is None:
            encoder = K._encoder()
        for chunk in encoder.iterencode(value):
            check()
            data.extend(chunk.encode('ascii'))

    record['result_id'] = '0'*64
    for index, key in enumerate(sorted(record)):
        check()
        field_start = len(data)
        if index:
            data.extend(b',')
        emit_key(key)
        data.extend(b':')
        emit(record[key])
        if key == 'result_id':
            omitted_start = field_start
            id_end = len(data)
            # Omit the trailing comma when result_id is first so the preimage stays valid canonical JSON.
            omitted_end = id_end+1 if index == 0 and len(record) > 1 else id_end
    data.extend(b'}')
    digest = sha256()
    with memoryview(data) as view:
        for first, last in ((0, omitted_start), (omitted_end, len(data))):
            for offset in range(first, last, 1024*1024):
                check()
                digest.update(view[offset:min(last, offset+1024*1024)])
    check()
    result_id = digest.hexdigest()
    data[id_end-65:id_end-1] = result_id.encode('ascii')
    record['result_id'] = result_id
    return bytes(data)


def issue(old, cap, new, faces, face_ids, source, retained, target, fixed, powers,
          check, *, budget, _sealed_output=None, layer_background=None, layer_delta=None,
          layer_rock_bounds_k=None, layer_wall_in_j=None):
    """Own sealed native-free numerical result; borrowed values expire on close."""
    def checkpoint():
        if check is not None and check():
            raise CancelledError('Fixed incremental heat issue cancelled')
        return False

    checkpoint()
    G = K.A.exact_library()
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    n, nf = len(old), len(faces)
    if not n or any(len(v) != n for v in (cap, new, source, retained)) or len(face_ids) != nf:
        raise ValueError('Complete original issue arrays required')
    for values in (old, cap, new, source, retained, (target,),
                   (q for _, _, q in faces), fixed.values(), powers.values()):
        for value in values:
            checkpoint()
    text = sum(len(fid) for fid in face_ids)
    # Additional issue graphs, copied key arrays and metadata strings.
    # Byte counts NEVER become rational bit-width estimates.
    fixed_bytes = 1024*(192+48*n+24*nf)+32*text
    workspace = R.OwnedWorkspace(budget, 65536, category='heat-fixed-issue-incremental', cancelled=checkpoint)
    workspace.__enter__()
    owned = O._OwnerWorkspace(workspace)
    try:
        ar = _IssueArithmetic(workspace, G, R, n, nf, 1, checkpoint,
                              extra_fixed_bytes=fixed_bytes)
        owned.arithmetic = ar
        old, cap, new, source, retained = [ar.copy(values)[1]
                                         for values in (old, cap, new, source, retained)]
        if layer_background is not None:
            layer_background = ar.copy(layer_background)[1]
        if layer_delta is not None:
            layer_delta = ar.copy(layer_delta)[1]
        if layer_rock_bounds_k is not None:
            layer_rock_bounds_k = ar.copy(layer_rock_bounds_k)[1]
        if layer_wall_in_j is not None:
            layer_wall_in_j = ar.copy(layer_wall_in_j)[1]
        faces = ar.copy(faces)[1]
        fixed, powers = dict(fixed), dict(powers)
        ar.copy(fixed.values())
        ar.copy(powers.values())
        result = _issue(ar, old, cap, new, faces, face_ids, source, retained,
                        target, fixed, powers, _sealed_output,
                        layer_background=layer_background, layer_delta=layer_delta,
                        layer_rock_bounds_k=layer_rock_bounds_k, layer_wall_in_j=layer_wall_in_j)
        # The numerical/encoder producer frame is gone. The complete exact
        # record and sealed immutable bytes stay owned, but bytearray/chunk
        # buffers no longer exist. Exceptions never take this return credit.
        ar.containers -= ar.codec.work_bytes
        ar.settle(ar.retained_record)
        if _sealed_output is not None:
            _attach_issued_bundle(_sealed_output, ar.retained_record, result._sealed, budget)
        return IssueOwner(result, owned)
    except BaseException:
        _clear_sealed_output(_sealed_output)
        owned.__exit__(*sys.exc_info())
        raise
