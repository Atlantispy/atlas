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
