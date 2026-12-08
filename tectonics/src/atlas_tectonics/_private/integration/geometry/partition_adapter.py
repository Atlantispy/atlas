"""Partition domain adapter over bounded generic DAG/segment records.

The physical record is the exact native descriptor, including its support list.
The native partition identity still hashes the body only. No scientific issue,
whole-record decode, parent-pool seeding or locality permutation is implied.
"""
from hashlib import sha256
import json
import math
from types import MappingProxyType

from atlas_tectonics._private.codecs.compact_contracts import ContractError, LogicalIdentity
from atlas_tectonics._private.codecs.content_cache import ChargeSpec, Owned, OwnedStream, OWNER_BYTES
from atlas_tectonics._private.codecs import record_tables as T
from atlas_tectonics._private.codecs.record_views import RecordRef, _OptionalScratch, _Overflow, _owned

DESCRIPTOR = 'atlas.differential-partition-descriptor.v1'
PROFILE = 'atlas.compact-partition.v2'
MAX_HEADER_BYTES = 16 << 20
MAX_NATIVE_SUPPORT_BYTES = 128 << 20
_SCALAR_KINDS = frozenset((T.NULL, T.BOOL, T.INTEGER, T.FLOAT, T.TEXT, T.IDENT, T.HEX))


def _require(ok, message):
    if not ok:
        raise ContractError(message)


def _fields(ref, allowed, required=()):
    """Known-field validation needs no unbounded object-key materialisation."""
    present = []
    for name in sorted(allowed):
        try:
            child = ref.field(name)
        except KeyError:
            continue
        child.close()
        present.append(name)
    return tuple(present)


def _scalar(ref):
    try:
        with ref.scalar(max_owned_bytes=1 << 20) as owned:
            return owned.value
    finally:
        ref.close()


def _children(ref):
    """Yield one owning child from an authenticated object shape at a time."""
    view = ref._view
    start, stop = view._range('node', ref.index)
    for edge in range(start, stop):
        yield RecordRef(view, view._v('edge.child', edge), parent_owner=ref._owner)


def _rational(ref):
    held = None
    try:
        for i in range(2):
            child = ref.at(i)
            try:
                # The native individual binary-magnitude ceiling remains 1 MiB.
                # Keep the owned decoded string and parse scratch charged while
                # validating; a large exact rational is not a small header scalar.
                with child.scalar(max_owned_bytes=64 << 20) as owned:
                    value = owned.value
                    try:
                        integer = int(value, 16)
                    except ValueError as error:
                        raise ContractError('invalid exact rational string') from error
                    size = (abs(integer).bit_length()+7)//8
                    _require(size <= T.MAX_INTEGER_BYTES, 'individual binary magnitude exceeds 1 MiB')
                    del value
                    if i == 0:
                        held = T.Scratch(ref.scope.run_budget, 4096+4*(size+8))
                    del integer
            finally:
                child.close()
    finally:
        del held
        ref.close()


def _vector(ref):
    try:
        for i in range(3):
            _rational(ref.at(i))
    finally:
        ref.close()


def _schema_gate(body, supports, *, _support_nodes=None, _check=None):
    # Imports are lazy: partition_tables re-exports this module after v1 loads.
    from atlas_tectonics._private.codecs import partition_tables as P
    body._live()
    record = body._view
    budget = body.scope.run_budget
    SCALAR_LIMIT = (1 << 20) - OWNER_BYTES
    RATIONAL_LIMIT = (64 << 20) - OWNER_BYTES
    with record._read_batch():
        access = record._access()
        column = access.column
        kinds, payloads, shapes = column('node.kind'), column('node.payload'), column('node.shape')
        node_offsets, edges = column('node.offset'), column('edge.child')
        shape_offsets, shape_keys, token_offsets = column('shape.offset'), column('shape.key'), column('token.offset')
        charges = column('node.charge')
        numerators, denominators = column('q.numerator'), column('q.denominator')
        int_modes, int_offsets, int_exponents = column('int.mode'), column('int.offset'), column('int.exponent')
        arena = T._Arena(budget)
        tokens_decoded, shape_maps, checked_shapes, checked = {}, {}, {}, set()

        def tick():
            record._check()
            if _check is not None and _check is not record._check:
                _check()

        def token_str(tok):
            text = tokens_decoded.get(tok)
            if text is None:
                a, b = token_offsets[tok], token_offsets[tok + 1]
                arena.hold(64 + 4 * (b - a))
                text = tokens_decoded[tok] = json.loads(access.get('token.bytes', a, b))
            return text

        def shape_map(shape_id):
            smap = shape_maps.get(shape_id)
            if smap is None:
                sa, sb = shape_offsets[shape_id], shape_offsets[shape_id + 1]
                arena.hold(256 + 64 * (sb - sa))
                smap = shape_maps[shape_id] = {token_str(shape_keys[k]): k - sa for k in range(sa, sb)}
            return smap

        def fields(node, allowed, required=(), restrict=None):
            if kinds[node] == T.OBJECT:
                key = (shapes[node], restrict, frozenset(allowed), frozenset(required))
                cached = checked_shapes.get(key)
                if cached is not None:
                    return cached
                arena.hold(4096 + 128 * len(allowed))
                smap = shape_map(shapes[node])
                present = tuple(name for name in sorted(allowed)
                                if (restrict is None or name in restrict) and name in smap)
                checked_shapes[key] = present
                return present
            ref = RecordRef(record, node, fields=restrict, parent_owner=body._owner)
            try:
                return _fields(ref, allowed, required)
            finally:
                ref.close()

        def field_node(node, name, restrict=None):
            if kinds[node] == T.OBJECT and (restrict is None or name in restrict):
                pos = shape_map(shapes[node]).get(name)
                if pos is None:
                    raise KeyError(name)
                return edges[node_offsets[node] + pos]
            ref = RecordRef(record, node, fields=restrict, parent_owner=body._owner)
            try:
                child = ref.field(name)
                try:
                    return child.index
                finally:
                    child.close()
            finally:
                ref.close()

        def scalar_str(node):
            kind = kinds[node]
            if (kind in (T.TEXT, T.IDENT) and charges[node] <= SCALAR_LIMIT
                    and budget.max_bytes - budget.reserved_bytes >= (2 << 20)):
                p = payloads[node]
                if kind == T.TEXT:
                    return token_str(p)
                return access.get('id.bytes', 32 * p, 32 * (p + 1)).hex()
            return _scalar(RecordRef(record, node, parent_owner=body._owner))

        def hex_bytes(c):
            ip = payloads[c]
            return (int_exponents[ip] // 8 + 1) if int_modes[ip] else (int_offsets[ip + 1] - int_offsets[ip])

        def check_rational(node):
            if kinds[node] == T.RATIONAL:
                p = payloads[node]
                c0, c1 = numerators[p], denominators[p]
                if (kinds[c0] == T.HEX and kinds[c1] == T.HEX
                        and charges[c0] <= RATIONAL_LIMIT and charges[c1] <= RATIONAL_LIMIT):
                    s0, s1 = hex_bytes(c0), hex_bytes(c1)
                    if budget.max_bytes - budget.reserved_bytes >= 4096 + 4 * (s0 + 8) + (2 << 20):
                        _require(s0 <= T.MAX_INTEGER_BYTES and s1 <= T.MAX_INTEGER_BYTES,
                                 'individual binary magnitude exceeds 1 MiB')
                        return
            _rational(RecordRef(record, node, parent_owner=body._owner))

        def check_vector(node):
            if kinds[node] == T.ARRAY:
                a, b = node_offsets[node], node_offsets[node + 1]
                if b - a >= 3:
                    check_rational(edges[a])
                    check_rational(edges[a + 1])
                    check_rational(edges[a + 2])
                    return
            _vector(RecordRef(record, node, parent_owner=body._owner))

        def check_ray_step(step):
            fields(step, {'angular_velocity_rad_s', 'duration_s'},
                   {'angular_velocity_rad_s', 'duration_s'})
            check_vector(field_node(step, 'angular_velocity_rad_s'))
            check_rational(field_node(step, 'duration_s'))

        def check_ray(ray):
            names = fields(ray, {'direction', 'angular_velocity_rad_s', 'prior_rotations'},
                           {'direction', 'angular_velocity_rad_s'})
            check_vector(field_node(ray, 'direction'))
            check_vector(field_node(ray, 'angular_velocity_rad_s'))
            if 'prior_rotations' in names:
                history = field_node(ray, 'prior_rotations')
                if kinds[history] == T.ARRAY:
                    for step_at, k in enumerate(range(node_offsets[history], node_offsets[history + 1])):
                        if step_at & 31 == 0:
                            tick()
                        check_ray_step(edges[k])
                else:
                    history_ref = RecordRef(record, history, parent_owner=body._owner)
                    try:
                        for j in range(history_ref.size):
                            if j & 31 == 0:
                                tick()
                            step = history_ref.at(j)
                            try:
                                check_ray_step(step.index)
                            finally:
                                step.close()
                    finally:
                        history_ref.close()

        # Pass recursion explicitly: a self-capturing closure would keep the charged
        # arena alive until cyclic GC. Error tracebacks still retain their owners.
        def check_constraint(node, recurse):
            if node in checked:
                return
            tick()
            kind = scalar_str(field_node(node, 'kind'))
            fields(node, P.CONSTRAINT_FIELDS[kind], P.CONSTRAINT_FIELDS[kind])
            if kind == 'snapshot-rotated':
                check_rational(field_node(node, 'snapshot_offset_s'))
                recurse(field_node(node, 'constraint'), recurse)
            if kind in ('snapshot-rotated', 'rotated-normal'):
                check_vector(field_node(node, 'angular_velocity_rad_s'))
            if kind in ('fixed-plane', 'rotated-normal'):
                check_vector(field_node(node, 'normal'))
            if kind == 'fixed-plane':
                check_rational(field_node(node, 'offset'))
            if kind == 'moving-ray-edge':
                rays = field_node(node, 'rays')
                if kinds[rays] == T.ARRAY and node_offsets[rays + 1] - node_offsets[rays] >= 2:
                    ra = node_offsets[rays]
                    check_ray(edges[ra])
                    check_ray(edges[ra + 1])
                else:
                    rays_ref = RecordRef(record, rays, parent_owner=body._owner)
                    try:
                        for i in range(2):
                            ray = rays_ref.at(i)
                            try:
                                check_ray(ray.index)
                            finally:
                                ray.close()
                    finally:
                        rays_ref.close()
            arena.hold(128)
            checked.add(node)

        def check_constraints(node):
            for edge_at, k in enumerate(range(node_offsets[node], node_offsets[node + 1])):
                if edge_at & 31 == 0:
                    tick()
                check_constraint(edges[k], check_constraint)

        def check_literals(lit_node, names_node):
            if kinds[lit_node] == T.ARRAY and kinds[names_node] == T.OBJECT:
                nsmap = shape_map(shapes[names_node])
                for pair_at, k in enumerate(range(node_offsets[lit_node], node_offsets[lit_node + 1])):
                    if pair_at & 31 == 0:
                        tick()
                    pair = edges[k]
                    if kinds[pair] == T.ARRAY:
                        pa, pb = node_offsets[pair], node_offsets[pair + 1]
                        if pb - pa >= 2:
                            c0, c1 = edges[pa], edges[pa + 1]
                            if (kinds[c0] == T.TEXT and charges[c0] <= SCALAR_LIMIT
                                    and kinds[c1] in _SCALAR_KINDS and charges[c1] <= SCALAR_LIMIT
                                    and budget.max_bytes - budget.reserved_bytes >= (2 << 20)):
                                name = token_str(payloads[c0])
                                if name not in nsmap:
                                    raise KeyError(name)
                                continue
                    pair_ref = RecordRef(record, pair, parent_owner=body._owner)
                    try:
                        _scalar(pair_ref.at(1))
                        key_name = _scalar(pair_ref.at(0))
                    finally:
                        pair_ref.close()
                    names_ref = RecordRef(record, names_node, parent_owner=body._owner)
                    try:
                        names_ref.field(key_name).close()
                    finally:
                        names_ref.close()
                return
            lit_ref = RecordRef(record, lit_node, parent_owner=body._owner)
            names_ref = RecordRef(record, names_node, parent_owner=body._owner)
            try:
                for i in range(lit_ref.size):
                    if i & 31 == 0:
                        tick()
                    pair = lit_ref.at(i)
                    try:
                        _scalar(pair.at(1))
                        names_ref.field(_scalar(pair.at(0))).close()
                    finally:
                        pair.close()
            finally:
                names_ref.close()
                lit_ref.close()

        def check_component(comp, names_node):
            fields(comp, P.COMPONENT_FIELDS,
                   {'logical_cell_id', 'partition_path', 'owner_ray_ids', 'constraints'})
            cell = scalar_str(field_node(comp, 'logical_cell_id'))
            P.M._sha(cell)
            check_literals(field_node(comp, 'constraints'), names_node)

        def check_support(sup):
            fields(sup, P.SUPPORT_FIELDS, P.SUPPORT_REQUIRED)
            check_vector(field_node(sup, 'material_angular_velocity_rad_s'))
            names_node = field_node(sup, 'constraints')
            components = field_node(sup, 'components')
            check_constraints(names_node)
            if kinds[components] == T.ARRAY:
                for comp_at, k in enumerate(range(node_offsets[components], node_offsets[components + 1])):
                    if comp_at & 15 == 0:
                        tick()
                    check_component(edges[k], names_node)
            else:
                comps_ref = RecordRef(record, components, parent_owner=body._owner)
                try:
                    for j in range(comps_ref.size):
                        if j & 15 == 0:
                            tick()
                        comp_ref = comps_ref.at(j)
                        try:
                            check_component(comp_ref.index, names_node)
                        finally:
                            comp_ref.close()
                finally:
                    comps_ref.close()

        def check_region(region_node):
            names = fields(region_node, P.REGION_FIELDS,
                           {'source_key', 'plate_id', 'radial_band', 'chart', 'radial_layer', 'source_chart_id'})
            if 'source_constraint_chart' in names:
                chart = field_node(region_node, 'source_constraint_chart')
                fields(chart, {'constraints', 'literals'}, {'constraints', 'literals'})
                table = field_node(chart, 'constraints')
                check_constraints(table)
                check_literals(field_node(chart, 'literals'), table)

        body_restrict = getattr(body, '_fields', None)
        fields(body.index, P.PARTITION_FIELDS, P.PARTITION_REQUIRED, restrict=body_restrict)
        if _support_nodes is not None:
            for sup in _support_nodes:
                tick()
                check_support(sup)
        else:
            for support in supports:
                try:
                    tick()
                    check_support(support.index)
                finally:
                    support.close()
        regions = field_node(body.index, 'source_regions', restrict=body_restrict)
        if kinds[regions] == T.ARRAY:
            for reg_at, k in enumerate(range(node_offsets[regions], node_offsets[regions + 1])):
                if reg_at & 15 == 0:
                    tick()
                check_region(edges[k])
        else:
            regions_ref = body.field('source_regions')
            try:
                for i in range(regions_ref.size):
                    if i & 15 == 0:
                        tick()
                    region = regions_ref.at(i)
                    try:
                        check_region(region.index)
                    finally:
                        region.close()
            finally:
                regions_ref.close()


class PartitionBodyRef(RecordRef):
    """Exact body projection; normal field access stays a generic owned ref."""
    def iter_json(self, *, max_chunk_bytes=T.CHUNK):
        self._live()
        anchor = self._owner.retain()
        def pieces():
            yield b'{'
            for i, name in enumerate(self._fields):
                if i:
                    yield b','
                yield T.canonical(name)+b':'
                child = self.field(name)
                try:
                    with child.iter_json(max_chunk_bytes=max_chunk_bytes) as stream:
                        for part in stream:
                            with part:
                                yield part.value
                finally:
                    child.close()
            yield b'}'
        def generate():
            scratch = T.Scratch(self.scope.run_budget, 3*T.CHUNK+65536)
            buffer = bytearray()
            for part in pieces():
                for start in range(0, len(part), max_chunk_bytes):
                    chunk = part[start:start+max_chunk_bytes]
                    if len(buffer)+len(chunk) > max_chunk_bytes:
                        yield _owned(self.scope, len(buffer)+128, lambda: bytes(buffer))
                        buffer.clear()
                    buffer.extend(chunk)
            if buffer:
                yield _owned(self.scope, len(buffer)+128, lambda: bytes(buffer))
            del scratch
        return OwnedStream(generate(), owners=(anchor,), scope=self.scope)

    def identity(self):
        digest, count = sha256(), 0
        with self.iter_json() as stream:
            for part in stream:
                with part:
                    digest.update(part.value); count += len(part.value)
        from atlas_tectonics._private.codecs import partition_tables as P
        return LogicalIdentity(P.PARTITION, digest.hexdigest(), count)

    def export(self, *, max_logical_bytes, max_owned_bytes):
        self._live()
        length = getattr(self, '_sealed_body_length', None)
        if length is None:
            length = self.identity().canonical_bytes
        charge = 65536+192*length
        def decode():
            chunks = []
            with self.iter_json() as stream:
                for part in stream:
                    with part:
                        chunks.append(part.value)
            return json.loads(b''.join(chunks))
        return _owned(self.scope, charge, decode, 'partition-body-export')


class PartitionV2:
    """Sealed descriptor with a separately verified body and support inventory."""
    __slots__ = ('_record', '_index', '_body_fields', '_body_length', '_partition_id', '_segment_ref', '_sealed',
                 '_carrier_pool', '_proven')

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)

    def __init__(self, record, *, expected_partition_id, segment_ref=None, check=lambda: None,
                 _trusted_supports=None):
        from atlas_tectonics._private.codecs import partition_tables as P
        P.M._sha(expected_partition_id)
        self._record, self._segment_ref, self._sealed = record, segment_ref, False
        with record._read_batch():
            self._validate_domain(expected_partition_id, check, _trusted_supports=_trusted_supports)
        self._carrier_pool = record.scope.partition_carrier_pool(record.identity(), self.support_count)
        # 1 where this process has rebuilt a support from this view and proved its hash.
        self._proven = bytearray(self.support_count)
        self._sealed = True

    def _validate_domain(self, expected_partition_id, check, *, _trusted_supports=None):
        from atlas_tectonics._private.codecs import partition_tables as P
        record = self._record
        root = record.root()
        try:
            self._body_fields = tuple(name for name in _fields(root,
                P.PARTITION_FIELDS | {'partition_id', 'supports'},
                P.PARTITION_REQUIRED | {'partition_id', 'supports'})
                if name not in ('partition_id', 'supports'))
            self._partition_id = _scalar(root.field('partition_id'))
            body = self.root()
            try:
                body_identity = body.identity()
                self._body_length = body_identity.canonical_bytes
                ids, supports = root.field('support_ids'), root.field('supports')
                try:
                    access = record._access()
                    column = access.column
                    kinds, payloads = column('node.kind'), column('node.payload')
                    lengths, charges = column('node.length'), column('node.charge')
                    node_offsets, edges = column('node.offset'), column('edge.child')
                    budget = record.scope.run_budget
                    SCALAR_LIMIT = (1 << 20) - OWNER_BYTES
                    supports_is_array = kinds[supports.index] == T.ARRAY
                    sup_a, sup_b = ((node_offsets[supports.index], node_offsets[supports.index + 1])
                                    if supports_is_array else (0, 0))
                    ids_count = ids.size
                    with record.scope.reserve(ChargeSpec('partition-support-index',
                            65536 + 1024 * ids_count)) as reservation:
                        ordered, lookup, identities, nodes = [], {}, [], []
                        emit = None
                        buf = None
                        render_scratch = None
                        render_declined = False
                        try:
                            if kinds[ids.index] == T.ARRAY and supports_is_array and (sup_b - sup_a) >= ids_count:
                                id_a = node_offsets[ids.index]
                                for i in range(ids_count):
                                    check()
                                    id_node = edges[id_a + i]
                                    if (kinds[id_node] == T.IDENT and charges[id_node] <= SCALAR_LIMIT
                                            and budget.max_bytes - budget.reserved_bytes >= (2 << 20)):
                                        p = payloads[id_node]
                                        identity = access.get('id.bytes', 32 * p, 32 * (p + 1)).hex()
                                    else:
                                        identity = _scalar(ids.at(i))
                                    P.M._sha(identity)
                                    sup_node = int(edges[sup_a + i])
                                    actual = None
                                    entry = _trusted_supports.get(sup_node) if _trusted_supports is not None else None
                                    if entry is not None:
                                        actual = LogicalIdentity(P.SUPPORT, *entry)
                                    elif 0 < lengths[sup_node] <= 4 * T.CHUNK and not render_declined:
                                        if render_scratch is None:
                                            candidate_scratch = _OptionalScratch(
                                                budget, 5 * T.CHUNK + 65536, 'partition-support-render')
                                            if candidate_scratch.admitted:
                                                render_scratch = candidate_scratch
                                                del candidate_scratch
                                                if emit is None:
                                                    emit = record._renderer(access)
                                                buf = bytearray()
                                            else:
                                                del candidate_scratch
                                                render_declined = True
                                        if render_scratch is not None:
                                            buf.clear()
                                            try:
                                                record._check()
                                                emit(sup_node, 0, buf, 4 * T.CHUNK)
                                                if len(buf) <= 4 * T.CHUNK:
                                                    actual = LogicalIdentity(
                                                        P.SUPPORT, sha256(buf).hexdigest(), len(buf))
                                            except _Overflow:
                                                pass
                                    if actual is None:
                                        if buf is not None:
                                            buf.clear()
                                            buf = None
                                        if render_scratch is not None:
                                            del render_scratch
                                            render_scratch = None
                                        support = supports.at(i)
                                        try:
                                            got = support.identity()
                                            actual = LogicalIdentity(P.SUPPORT, got.sha256, got.canonical_bytes)
                                        finally:
                                            support.close()
                                    identities.append(actual)
                                    nodes.append(sup_node)
                                    lookup[identity] = i
                                    ordered.append(identity)
                            else:
                                for i in range(ids_count):
                                    check()
                                    identity = _scalar(ids.at(i))
                                    P.M._sha(identity)
                                    support = supports.at(i)
                                    try:
                                        got = support.identity()
                                        identities.append(LogicalIdentity(P.SUPPORT, got.sha256, got.canonical_bytes))
                                        nodes.append(support.index)
                                    finally:
                                        support.close()
                                    lookup[identity] = i
                                    ordered.append(identity)
                        finally:
                            if buf is not None:
                                buf.clear()
                            del buf, render_scratch, emit
                        self._index = reservation.commit((tuple(ordered), MappingProxyType(lookup),
                                                          tuple(identities), tuple(nodes)))
                    schema_scratch = T.Scratch(budget, 2 << 20)
                    if supports_is_array and (sup_b - sup_a) == len(nodes) == supports.size:
                        _schema_gate(body, (), _support_nodes=nodes, _check=check)
                    else:
                        _schema_gate(body, (supports.at(i) for i in range(supports.size)),
                                     _support_nodes=None, _check=check)
                    del schema_scratch
                finally:
                    supports.close(); ids.close()
            finally:
                body.close()
        finally:
            root.close()
        check()

    @property
    def record(self):
        return self._record

    @property
    def scope(self):
        return self._record.scope

    @property
    def budget(self):
        return self.scope.run_budget

    @property
    def partition_id(self):
        return self._partition_id

    @property
    def segment_ref(self):
        return self._segment_ref

    @property
    def support_count(self):
        return len(self._index.value[0])

    def bind_segment(self, ref):
        object.__setattr__(self, '_segment_ref', ref)

    def root(self):
        result = PartitionBodyRef(self._record, self._record._root, fields=self._body_fields)
        if self._sealed:
            result._sealed_body_length = self._body_length
        return result

    def support_id(self, index):
        return self._index.value[0][index]

    def support(self, index):
        self.support_id(index)
        self._record._live()
        from atlas_tectonics._private.codecs.record_views import RecordRef
        result = RecordRef(self._record, self._index.value[3][index])
        # Domain provenance for native routing consumers. Direct construction
        # keeps one retained record share per support handle instead of three.
        result._partition = self
        return result

    def support_by_id(self, identity):
        return self.support(self._index.value[1][identity])

    def support_identity(self, support_id):
        """Reuse the sealed body verification only while its file is unchanged."""
        self.identity()
        return self._index.value[2][self._index.value[1][support_id]]

    def support_entry(self, support_id):
        """(node, identity) of one support under one freshness check."""
        self.identity()
        index = self._index.value[1][support_id]
        return self._index.value[3][index], self._index.value[2][index]

    def support_node(self, support_id):
        self.identity()
        return self._index.value[3][self._index.value[1][support_id]]

    def identity(self):
        segment = getattr(self._record._columns, 'segment', None)
        if segment is not None:
            segment.check_unchanged()
        return self._record.identity()

    def iter_json(self, *, max_chunk_bytes=T.CHUNK):
        return self._record.iter_json(max_chunk_bytes=max_chunk_bytes)

    def legacy_record(self, ref=None, *, max_logical_bytes=MAX_HEADER_BYTES,
                      max_owned_bytes=256 << 20):
        """Explicit, bounded native compatibility export; never a normal read."""
        target = self.root() if ref is None else ref
        try:
            return target.export(max_logical_bytes=max_logical_bytes,
                                 max_owned_bytes=max_owned_bytes)
        finally:
            if ref is None:
                target.close()

    def close(self):
        self._index.assert_unborrowed()
        self._index.close()
        self._record.close()
        object.__setattr__(self, '_carrier_pool', None)
        object.__setattr__(self, '_sealed', False)


def pack_partition_v2(body, supports, *, expected_partition_id, scope, check=lambda: None,
                      parent_pool=None, locality_permutation=None, support_cache=False):
    record = pack_partition_v2_record(body, supports, expected_partition_id=expected_partition_id,
        scope=scope, check=check, parent_pool=parent_pool, locality_permutation=locality_permutation,
        support_cache=support_cache)
    return PartitionV2(record, expected_partition_id=expected_partition_id, check=check)


def pack_partition_v2_record(body, supports, *, expected_partition_id, scope, check=lambda: None,
                             parent_pool=None, locality_permutation=None, support_cache=False):
    """The packing half of pack_partition_v2 (Step 8): a caller that decoded
    its own body can release it before PartitionV2 validates the record."""
    from atlas_tectonics._private.codecs import partition_tables as P
    def rows():
        for row in supports:
            check()
            if isinstance(row, Owned):
                yield row.retain()
            else:
                with scope.reserve(ChargeSpec('partition-input-support',
                        65536+192*P.M._width(row))) as reservation:
                    yield reservation.commit(row)
    descriptor = dict(body, partition_id=expected_partition_id,
                      supports=T.StreamingRows(len(body['support_ids']), rows))
    return T.RecordCodec().pack_record(descriptor, record_schema=DESCRIPTOR, scope=scope, check=check)


class PartitionV2Builder:
    """Fresh supports enter the final descriptor DAG once, as they are issued."""
    def __init__(self, *, scope, check=lambda: None):
        self.scope, self.check = scope, check
        self._builder = T.RecordBuilder(scope=scope, check=check, pure_json=True)
        self._supports, self._owners = [], []

    def add_support(self, row):
        from atlas_tectonics._private.codecs import partition_tables as P
        if len(self._supports) % 128 == 0:
            self._owners.append(T.Scratch(self.scope.run_budget, 65536))
        ref = self._builder.append(row, record_schema=P.SUPPORT)
        self._supports.append(ref)
        return ref.identity

    def finish(self, body, *, expected_partition_id):
        descriptor = dict(body, partition_id=expected_partition_id, supports=self._supports)
        record = self._builder.finish(descriptor, record_schema=DESCRIPTOR)
        try:
            with self.scope.run_budget.try_reserve(
                4096 + 256 * len(self._supports),
                category='partition-trusted-supports',
            ) as admitted:
                trusted: dict[int, tuple[str, int]] | None = None
                try:
                    if admitted:
                        trusted = {
                            ref.index: (ref.identity.sha256, ref.identity.canonical_bytes)
                            for ref in self._supports
                        }
                    result = PartitionV2(
                        record,
                        expected_partition_id=expected_partition_id,
                        check=self.check,
                        _trusted_supports=trusted,
                    )
                finally:
                    if trusted is not None:
                        trusted.clear()
                        trusted = None
        except BaseException:
            record.close()
            raise
        self.close()
        return result

    def close(self):
        self._builder.close()
        self._supports.clear()
        self._owners.clear()
