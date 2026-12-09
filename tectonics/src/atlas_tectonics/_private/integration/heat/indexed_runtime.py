"""Source-bound indexed heat adapters; exact arithmetic and checks are retained.

This is an additive source transformer, not a running-module patch. The actual
issuer still authenticates the owner, transport, execution and fixed numerical
producer. A compact metric is hashed once through bounded canonical streaming,
when its view is sealed, and that process-local seal is reused afterwards;
there is no whole legacy record decode in the numerical/projection route.
"""
from hashlib import sha256


def metric_identity(geometry, *, cancel=None):
    """Return the logical identity: hashed here from an encoding, read from the seal of an indexed view."""
    from atlas_tectonics._private.integration.heat import issuer_resources as R
    R.check(cancel)
    view = getattr(geometry, '_indexed', None)
    if view is None:
        return sha256(geometry._encoded).hexdigest()
    if view.scope is None:
        import numpy as np
        # Unscoped views come only from CompactMesh.__init__, whose tables are views of immutable bytes.
        if any(type(a) is not np.ndarray or a.flags.writeable for a in view._arrays.values()):
            raise ValueError('unscoped indexed geometry tables are not read-only')
    # Every seal site streamed exactly one full logical identity first (mesh_tables CompactMesh.__init__,
    # mesh_from_segment, bind_published). Reuse only that process-local seal, after file/cancel checks.
    identity = view.identity()
    R.check(cancel)
    return identity.sha256


def ordered_cell_ids(geometry, *, cancel=None):
    """One cell identity at a time, retaining the decoded row while borrowed."""
    from atlas_tectonics._private.integration.heat import issuer_resources as R
    view = getattr(geometry, '_indexed', None)
    if view is None:
        with R.decoded(geometry._encoded, budget=geometry._budget, cancel=cancel) as owned:
            for row in owned.value['cells']:
                R.check(cancel)
                yield row['cell_id']
    else:
        for index in range(view.cell_count):
            R.check(cancel)
            yield view.cell_id(index)


class _Cell:
    __slots__ = ('_view', '_index', '_owner')

    def __init__(self, view, index):
        self._view, self._index, self._owner = view, index, None

    def _owned(self):
        if self._owner is None:
            self._owner = self._view.cell(self._index)
        return self._owner.value

    def __getitem__(self, name):
        if name == 'cell_id':
            return self._view.cell_id(self._index)
        if name == 'logical_cell_id':
            ident = self._view.cell_logical_id(self._index)
            if ident is not None:
                return ident
        elif name == 'physical_cell_id':
            ident = self._view.cell_physical_id(self._index)
            if ident is not None:
                return ident
        return self._owned()[name]

    def get(self, name, default=None):
        if name == 'cell_id':
            return self._view.cell_id(self._index)
        if name == 'logical_cell_id':
            ident = self._view.cell_logical_id(self._index)
            if ident is not None:
                return ident
        elif name == 'physical_cell_id':
            ident = self._view.cell_physical_id(self._index)
            if ident is not None:
                return ident
        return self._owned().get(name, default)


class _Cells:
    __slots__ = ('view',)

    def __init__(self, view):
        self.view = view

    def __len__(self):
        return self.view.cell_count

    def __iter__(self):
        for index in range(len(self)):
            yield _Cell(self.view, index)


class _MeshRows:
    __slots__ = ('mesh', 'header', 'cells')

    def __init__(self, mesh):
        self.mesh, self.header = mesh, mesh.header()
        self.cells = _Cells(mesh._compact)

    def __getitem__(self, name):
        if name == 'cells':
            return self.cells
        return self.header.value[name]

    def get(self, name, default=None):
        if name == 'cells':
            return self.cells
        return self.header.value.get(name, default)


def mesh_rows(mesh):
    """Bounded native consumer view, never JSON-persistable disguised dict."""
    return _MeshRows(mesh) if mesh.is_compact else mesh.record()


def stored_mesh(mesh):
    """The spatial issuer owns compact persistence and logical-ID validation."""
    return mesh._compact if mesh.is_compact else mesh.record()


def spatial_record(state):
    """Retain compact mesh ownership while exporting only the small state body."""
    from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import logical_record
    return logical_record(state)


def _same_mesh(a, b, compact_mesh_cls):
    if type(a) is not compact_mesh_cls or type(b) is not compact_mesh_cls:
        return False
    if a._arrays is None or b._arrays is None or a._reader is None or b._reader is None:
        return False
    if a is b:
        return True
    if not (a._arrays is b._arrays and a._header == b._header and a._logical_identity == b._logical_identity):
        return False
    return getattr(b._reader, 'read', None) is a._reader or getattr(a._reader, 'read', None) is b._reader


def _same_live_ref(a, b, ordinary, obj_cls):
    if type(a) is not type(b):
        return False
    if type(a) in ordinary:
        return (a._fields is None and b._fields is None and a._view is not None
                and a._view is b._view and a.index == b.index)
    if type(a) is obj_cls:
        a._live()
        b._live()
        base_a, overlay_a, keys_a, over_keys_a, _, overrides_a = a._owner.value
        base_b, overlay_b, keys_b, over_keys_b, _, overrides_b = b._owner.value
        if (keys_a != keys_b or over_keys_a != over_keys_b or
                overrides_a.keys() != overrides_b.keys() or
                (overlay_a is None) != (overlay_b is None)):
            return False
        if not _same_live_ref(base_a, base_b, ordinary, obj_cls):
            return False
        if overlay_a is not None and not _same_live_ref(overlay_a, overlay_b, ordinary, obj_cls):
            return False
        return all(_same_live_ref(overrides_a[k], overrides_b[k], ordinary, obj_cls) for k in overrides_a)
    return False


def _check_live_ref(ref, obj_cls):
    ref._live()
    if type(ref) is obj_cls:
        base, overlay, _, _, _, overrides = ref._owner.value
        _check_live_ref(base, obj_cls)
        if overlay is not None:
            _check_live_ref(overlay, obj_cls)
        for child in overrides.values():
            _check_live_ref(child, obj_cls)
        return
    seg = getattr(getattr(ref._view, '_columns', None), 'segment', None)
    if seg is not None:
        seg.check_unchanged()


def compare_spatial_records(test, state, expected):
    """Exact logical comparison, including every geometry byte, without expansion.

    Compact values, the thermal mesh and compact state cells, are compared by
    their exact canonical byte streams in order. A RecordRef borrow has no value
    equality by design, so ``==`` on two borrows of identical cells is False
    (audit D4(i), 16 Oct 2026); every other field keeps ordinary equality.
    """
    from atlas_tectonics._private.codecs.mesh_tables import CompactMesh
    from atlas_tectonics._private.codecs.record_views import (
        LogicalExchange,
        LogicalRecord,
        RecordRef,
        _ObjectRecordRef,
    )
    from atlas_tectonics._private.integration import native_transfer as N
    import json
    actual = spatial_record(state)
    ordinary = (RecordRef, LogicalRecord, LogicalExchange)

    def compact(value):
        return type(value) is CompactMesh or isinstance(value, RecordRef)
    streamed = sorted(key for key in set(actual) | set(expected)
                      if compact(actual.get(key)) or compact(expected.get(key)))
    if not streamed:
        test.assertEqual(actual, expected)
        return
    scratch = N._Allocation(state._budget, 65536+128*(len(actual)+len(expected)),
                            category='indexed-reopen-state-comparison')
    test.assertEqual(set(actual), set(expected))
    test.assertEqual({k: v for k, v in actual.items() if k not in streamed},
                     {k: v for k, v in expected.items() if k not in streamed})

    def chunks(value):
        if type(value) is CompactMesh:
            yield from value.iter_legacy_json()
        elif isinstance(value, RecordRef):
            with value.iter_json() as stream:
                for held in stream:
                    with held:
                        yield bytes(held.value)
        else:
            for piece in json.JSONEncoder(sort_keys=True, separators=(',', ':'),
                                          allow_nan=False).iterencode(value):
                yield piece.encode()
    # Chunk boundaries need not match (legacy JSON vs compact streams). Compare
    # bounded byte slices in order rather than weakening equality to a hash.
    for key in streamed:
        a_val, b_val = actual[key], expected[key]
        if _same_mesh(a_val, b_val, CompactMesh):
            a_val.identity()
            b_val.identity()
            continue
        if _same_live_ref(a_val, b_val, ordinary, _ObjectRecordRef):
            _check_live_ref(a_val, _ObjectRecordRef)
            _check_live_ref(b_val, _ObjectRecordRef)
            continue
        readers = (iter(chunks(a_val)), iter(chunks(b_val)))
        a = b = memoryview(b'')
        while True:
            if not a:
                a = memoryview(next(readers[0], b''))
            if not b:
                b = memoryview(next(readers[1], b''))
            if not a or not b:
                test.assertEqual(bool(a), bool(b), key)
                break
            size = min(len(a), len(b))
            test.assertEqual(a[:size], b[:size], key)
            a, b = a[size:], b[size:]
        del readers, a, b
    _ = scratch
