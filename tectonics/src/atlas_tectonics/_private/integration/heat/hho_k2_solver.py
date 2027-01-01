"""Private two-level HHO heat operator. No stock limiting or native issuance here.

Borrow results inside their scopes. Each prepared operator owns one mask,
capacity vector and time step. A new load never changes its factors.
"""
from contextlib import ExitStack, contextmanager
import math
import os
from pathlib import Path
from tempfile import TemporaryFile
from types import SimpleNamespace as NS

import gmpy2 as g
import numpy as np
from scipy import sparse
from scipy.linalg import cho_factor, cho_solve, eigh, lu_factor, lu_solve
from scipy.linalg.lapack import get_lapack_funcs
from scipy.sparse.linalg import LinearOperator, gmres, splu

from atlas_shared.execution import process_meter as METER
from atlas_shared.execution.budgets import _ResizableLease, _workspace
from atlas_shared.execution.temp_arrays import BoundedMappedArray, effective_threshold, real_room_bytes
from atlas_tectonics._private import numba_cache as _NUMBA_CACHE
from atlas_tectonics.regional.multigrid3d import _native_factor_bytes
from . import geometry_inventory, hho_k2_closure as closure
from .hho_k2_closure import Refused, _Table, _ro
from . import hho_k2_coarse as L2
from .hho_k2_order import factor_entries, region_order
from .low_geometry_kernel import _check

TOL = 1e-11
PAIR_ABS_J = 1e-14
PAIR_REL = 1e-25
_PAIR_SWEEPS = 8
_TAU = .20
_K_MAX = 12
SPLIT = 134217729.
_MAP_BYTES = None
_S_WINDOW = 64 << 20
_FILL_STAGE_BYTES = 16 << 20
_K_THRESHOLD = None
_K_WINDOW = 64 << 20
_K_TRIM, _K_TAIL = 64 << 20, 16 << 20     # copy a block store this small when its unwritten tail is this large
_INDEX32_MAX = np.iinfo(np.int32).max
_DPOTRF, _DPOTRS = get_lapack_funcs(('potrf', 'potrs'), dtype=np.float64)


class _KCursor:
    """One sequential mapping per pass. Gather split blocks in admitted scratch."""

    def __init__(self, store):
        self.store = store
        self.window = None
        self.start = self.stop = 0

    def close(self):
        if self.window is not None:
            self.window.close()
            self.window = None

    def block(self, start, stop):
        size = stop-start
        split = lambda: self.store.read_slice(start, stop, max_copy_bytes=8*size)
        if self.window is None or not self.start <= start <= stop <= self.stop:
            self.close()
            count = self.store.window_bytes//8
            if size > count:
                return split()
            # Nearby pairs often revisit an earlier cell in the same window.
            self.start = start - start%count
            if stop > self.start+count:
                return split()
            self.stop = min(self.start+count, self.store.shape[0])
            self.window = self.store.open_window(self.start, self.stop)
        return self.window.array[start-self.start:stop-self.start]


def _face_count(faces):
    # Physical IDs and the regional permutation remain signed 32-bit.
    count = len(faces)
    if count > np.iinfo(np.int32).max:
        raise Refused('face index range')
    return count


def _positive(values,n):
    a = np.broadcast_to(np.asarray(values,float),(n,)).copy()
    if not (np.all(a>0) and np.isfinite(a).all()):
        raise Refused('nonpositive or nonfinite coefficient')
    a.flags.writeable = False
    return a


def _face_counts(nf,inc_total):
    # A second incidence identifies one interior face.
    pairs = max(0,min(nf,inc_total-nf))
    return pairs,nf-pairs


@contextmanager
def assemble(geometry,conductivity,*,budget,closed=frozenset(),cancel=None):
    """Create one local stiffness store. The caller retains the geometry.

    No heat crosses the inner faces named in ``closed``.
    """
    _check(cancel)
    nc,nf = len(geometry._cells),_face_count(geometry._incidence)
    width = inc_total = bound = 0
    for cell in geometry._cells:
        degree = len(cell[2])
        width = max(width,10+6*degree)
        inc_total += degree
        bound += closure._half_size(10+6*degree)      # block entries if no cell reuses a template
    pairs,nw = _face_counts(nf,inc_total)
    # Cell table, owner arrays and wall records. Stiffness blocks have their own lease.
    retained = 4096 + 256*nc + 32*nf + 8*inc_total + 12288*nw
    with _workspace(budget,retained,'heat-hho-blocks') as stack:
        k = _positive(conductivity,nc)
        cells = closure._CellTable(nc,inc_total,(width-10)//6 if nc else 0)
        decode = (geometry_inventory.json_decode_inventory(geometry._encoded,cancel=cancel)[0]
                  if geometry._encoded is not None else 0)
        work = decode + 384*width**2 + 65536 + (512<<10)
        room = real_room_bytes(budget)
        limit = effective_threshold(budget, threshold_bytes=_K_THRESHOLD, room_bytes=room)
        options = dict(budget=budget, category='heat-hho-mapped-window', threshold_bytes=limit,
                       window_bytes=_K_WINDOW)
        pending = stack.enter_context(ExitStack())
        # One allocation of the upper bound, or a file. A buffer that grows holds its old
        # and new copies at once, which no reading sees coming.
        store = stream = None
        if 8*bound <= limit and 8*bound+work <= _available(budget, room):
            with METER.burst(budget, 8*bound):
                store = BoundedMappedArray(pending, bound, **options)
        else:
            stream = TemporaryFile()
            pending.callback(stream.close)
        used = 0

        def append(K):
            nonlocal used
            start = used
            for part in closure._half(K):
                if stream is None:
                    store.write_slice(used, part.ravel())
                else:
                    stream.write(part.ravel())
                used += part.size
            return start

        walls_excess = stack.enter_context(_ResizableLease(budget,category='heat-hho-blocks'))
        with _workspace(budget,work,'heat-hho-quadrature') as scratch:
            keys = scratch.enter_context(_ResizableLease(budget,category='heat-hho-templates'))
            quad_live = scratch.enter_context(_ResizableLease(budget,category='heat-hho-quadrature'))
            walls = closure.build(geometry,k,append,keys,budget,cancel,quad_live,walls_excess,cells)
        if stream is not None:
            store = BoundedMappedArray.from_stream(stack, stream, used, readonly=True, **options)
            pending.pop_all()
        elif 8*used <= _K_TRIM and 8*(bound-used) > _K_TAIL and (
                8*used <= _available(budget, real_room_bytes(budget))):      # read again: the store is now in memory
            # Reused templates left most of the bound unwritten: keep an exact copy instead.
            with METER.burst(budget, 8*used):
                exact = BoundedMappedArray(stack, used, **options)
            exact.write_slice(0, store.ram_view(0, used))
            pending.close()
            store = exact
        if stream is None:
            store.readonly = True
            store._ram.flags.writeable = False      # as a store built read-only: no view can be made writable
        _check(cancel)
        cells.bind(store)
        first = np.array([linked[0][0] for linked in geometry._incidence])
        last = np.array([linked[-1][0] for linked in geometry._incidence])
        open_faces = np.flatnonzero(first != last)
        if closed:
            open_faces = open_faces[[geometry._face_ids[j] not in closed for j in open_faces]]
        owner = NS(cells=cells,K_store=store,walls=walls,first=first,last=last,open_faces=open_faces,
                   face_ids=geometry._face_ids,budget=budget,conductivity=k)
        try:
            yield owner
        finally:
            vars(owner).clear()


def _available(budget, room):
    """Bytes free on the budget and, under a real-memory cap, in ``room``."""
    return budget.available_bytes if room is None else min(budget.available_bytes, room)


def modes(ids):
    return (6*ids[:,None]+np.arange(6,dtype=ids.dtype)).ravel()

def _sparse_store(stack, count, dtype, budget):
    limit = effective_threshold(budget, threshold_bytes=_MAP_BYTES)
    size = int(count)*np.dtype(dtype).itemsize
    with METER.burst(budget, size if size <= limit else 0):     # a resident store is committed whole, at once
        return BoundedMappedArray(stack, int(count), dtype, budget=budget,
                                  category='heat-hho-mapped-window', threshold_bytes=limit,
                                  window_bytes=max(np.dtype(dtype).itemsize,size) if size <= limit else _S_WINDOW)


class _SparseCursor:
    """Keep a single physical window for nearby rows. Only owned copies escape."""

    def __init__(self, stack, store, write=False):
        self.store = store
        self.write = write
        self.step = store.window_bytes//store.dtype.itemsize
        self.window = None
        self.start = self.stop = 0
        stack.callback(self.close)

    def close(self):
        if self.window is not None:
            self.window.close()
            self.window = None

    def seek(self, pos):
        if not self.start <= pos < self.stop:
            self.close()
            self.start = pos-pos%self.step
            self.stop = min(self.start+self.step,self.store.shape[0])
            self.window = self.store.open_window(self.start,self.stop,write=self.write)

    def transfer(self, pos, array):
        offset = 0
        while offset < len(array):
            self.seek(pos)
            size = min(self.stop-pos,len(array)-offset)
            sl = slice(pos-self.start,pos-self.start+size)
            if self.write:
                self.window.array[sl] = array[offset:offset+size]
            else:
                array[offset:offset+size] = self.window.array[sl]
            offset += size
            pos += size


class _IndexSlices:
    def __init__(self, store):
        self.store = store

    def __getitem__(self, key):
        return self.store.read_slice(key.start,key.stop)


class _WindowedCSC:
    """Canonical square CSC with independently resident row and value stores."""

    def __init__(self, ptr, idx, values):
        self.indptr = ptr
        self.shape = (len(ptr)-1,)*2
        self.nnz = int(ptr[-1])
        self.idx = idx
        self.indices = _IndexSlices(idx)
        self.values = values
        self.step = max(1,min(_S_WINDOW//8,idx.window_bytes//idx.dtype.itemsize,values.window_bytes//8,self.nnz))
        self.window_bytes = self.step*sum(s.dtype.itemsize for s in (idx,values) if not s.is_ram)

    def visit(self, first, last, consume):
        ptr = self.indptr
        end = int(ptr[last])
        for start in range(int(ptr[first]),end,self.step):
            stop = min(start+self.step,end)
            lo = int(ptr.searchsorted(start,side='right'))-1
            hi = int(ptr.searchsorted(stop,side='left'))
            # Rebase only this fragment. Both ends can cut the same column.
            local = ptr[lo:hi+1]-start
            local[0],local[-1] = 0,stop-start
            with self.idx.open_window(start,stop) as rows, self.values.open_window(start,stop) as data:
                if consume(lo,local,rows.array,data.array):
                    return 1
        return 0

    def multiply(self, x, y, first, last, absolute=False):
        from scipy.sparse import _sparsetools

        def product(lo, ptr, rows, data):
            width = len(ptr)-1
            # Same SciPy kernel and ascending additions as CSC @ x. Its
            # seven-argument interface is exercised by the split-column test.
            _sparsetools.csc_matvec(len(y),width,ptr,rows,abs(data) if absolute else data,
                                    x[lo:lo+width],y)
        self.visit(first,last,product)

    def __matmul__(self, x):
        y = np.zeros(self.shape[0])
        self.multiply(x,y,0,len(y))
        return y

    def absolute_sum(self, ax, den):
        subtotal = np.empty_like(den)
        for start in range(0,len(ax),512):
            subtotal.fill(0.)
            self.multiply(ax,subtotal,start,min(start+512,len(ax)),True)
            den += subtotal


class _BlockTpl:
    __slots__ = ("deg", "W", "E", "L", "free", "inner", "outer", "first", "e_pos",
                 "local_n", "l_len", "e_len", "w_len")

    def __init__(self, interior, mask_local, first_local):
        deg = len(interior)
        idx_dtype = np.int32 if 10 + 6 * deg <= _INDEX32_MAX else np.int64
        w_pos = np.flatnonzero(mask_local)
        e_pos = np.flatnonzero(interior)
        l_pos = np.flatnonzero(~(interior | mask_local))
        ew_pos = np.flatnonzero(interior | mask_local)
        W = _ro((10 + modes(w_pos)).astype(idx_dtype, copy=False))
        E = _ro((10 + modes(e_pos)).astype(idx_dtype, copy=False))
        L = _ro(np.r_[np.arange(10, dtype=idx_dtype), (10 + modes(l_pos)).astype(idx_dtype, copy=False)])
        free = _ro(np.r_[L, E])
        inner = _ro(np.r_[L[1:], (10 + 6 * ew_pos).astype(idx_dtype, copy=False)])
        outer = _ro(E.reshape(-1, 6)[:, 1:].flatten())
        first = _ro(np.asarray(first_local, dtype=bool).copy())
        self.deg = deg
        self.W, self.E, self.L = W, E, L
        self.free, self.inner, self.outer = free, inner, outer
        self.first = first
        self.e_pos = _ro(((E[::6] - 10) // 6).astype(np.int32, copy=False))
        self.local_n = 10 + 6 * deg
        self.l_len = len(L)
        self.e_len = len(E)
        self.w_len = len(W)

    @staticmethod
    def price(interior, fixed):
        # Eight owning arrays, slots, scalar fields and tuple entry.
        deg = len(interior)
        e = int(np.count_nonzero(interior))
        w = int(np.count_nonzero(fixed))
        width = 4 if 10 + 6*deg <= _INDEX32_MAX else 8
        local = 10 + 6*(deg-e-w)
        indices = 6*w + 6*e + local + (local+6*e) + (local-1+e+w) + 5*e
        return 1536 + width*indices + deg + 4*e


class _BlockView:
    """Borrow a single cell outside the assembly and solve loops."""
    __slots__ = ('table', 'i')

    def __init__(self, table, i):
        self.table, self.i = table, i

    def __getattr__(self, name):
        return getattr(self.table.template(self.i), name)

    ids = property(lambda b: b.table.a_cells.ids_view(b.i))
    m = property(lambda b: b.table.a_cells.m[b.i])
    K = property(lambda b: b.table.a_cells.K_view(b.i))

    faces = property(lambda b: b.table.faces_view(b.i))
    eg = property(lambda b: b.table.eg_view(b.i))
    fixed = property(lambda b: b.table.fixed_view(b.i))
    cd = property(lambda b: b.table.cd[b.i])
    d = property(lambda b: b.table.d_view(b.i))
    ff = property(lambda b: b.table.ff_view(b.i))
    c0 = property(lambda b: _border(b.K)[0])
    r0 = property(lambda b: _border(b.K)[1])


class _BlockTable(_Table):
    def __init__(self, a, templates, tpl_id, faces_ptr, faces_data, fixed_ptr, fixed_data,
                 l_ptr, lu_ptr, template_bytes):
        self.a_cells = a.cells
        self.templates = tuple(templates)
        self.template_bytes = template_bytes
        self.tpl_id = tpl_id
        self.faces_ptr, self.faces_data = faces_ptr, faces_data
        self.fixed_ptr, self.fixed_data = fixed_ptr, fixed_data
        self.cd = np.empty(len(tpl_id))
        self.l_ptr, self.lu_ptr = l_ptr, lu_ptr
        self.total_l, self.total_lu = int(l_ptr[-1]), int(lu_ptr[-1])

    def allocate(self):
        self.d_data = np.empty(self.total_l)
        self.piv_data = np.empty(self.total_l, np.int32)
        self.lu_data = np.empty(self.total_lu)

    def __len__(self):
        return len(self.tpl_id)

    def _item(self, i):
        return _BlockView(self, i)

    def template(self, i):
        return self.templates[self.tpl_id[i]]

    def block_K(self, i, cursor):
        return self.a_cells.K_view(i, cursor)

    def faces_view(self, i):
        s, e = int(self.faces_ptr[i]), int(self.faces_ptr[i + 1])
        return self.faces_data[s:e]

    def eg_view(self, i):
        return modes(self.faces_view(i))

    def fixed_view(self, i):
        s, e = int(self.fixed_ptr[i]), int(self.fixed_ptr[i + 1])
        return self.fixed_data[s:e]

    def d_view(self, i):
        s, e = int(self.l_ptr[i]), int(self.l_ptr[i + 1])
        return self.d_data[s:e]

    def ff_view(self, i):
        s, e = int(self.l_ptr[i]), int(self.l_ptr[i + 1])
        ls, le = int(self.lu_ptr[i]), int(self.lu_ptr[i + 1])
        l = e - s
        return self.lu_data[ls:le].reshape((l, l), order="F"), self.piv_data[s:e]


class _OverlapTable(_Table):
    __slots__ = ("left", "right", "group_ptr", "group_faces", "dof_ptr", "sq_ptr", "max_dim", "corr_data", "corr_seen")

    def __init__(self, left, right, group_ptr, group_faces):
        self.left = left
        self.right = right
        self.group_ptr = group_ptr
        self.group_faces = group_faces
        self.dof_ptr = 6 * group_ptr.astype(np.int64, copy=False)
        sizes = np.diff(self.dof_ptr)
        sq = np.zeros(len(left) + 1, np.int64)
        np.cumsum(sizes * sizes, out=sq[1:])
        self.sq_ptr = sq
        self.max_dim = int(sizes.max()) if sizes.size else 0

    def allocate_correction(self):
        self.corr_data = np.empty(int(self.sq_ptr[-1]))
        self.corr_seen = np.zeros(len(self), bool)

    def __len__(self):
        return len(self.left)

    def eg_view(self, j):
        s, e = int(self.group_ptr[j]), int(self.group_ptr[j + 1])
        f = self.group_faces[s:e]
        if len(f) == 1:
            start = 6*int(f[0])
            return np.arange(start, start+6, dtype=f.dtype)
        return modes(f)

    def corr_view(self, j):
        g = int(self.dof_ptr[j + 1] - self.dof_ptr[j])
        s, e = int(self.sq_ptr[j]), int(self.sq_ptr[j + 1])
        return self.corr_data[s:e].reshape(g, g)

    def _item(self, j):
        j = int(j)
        return (int(self.left[j]), int(self.right[j]), self.eg_view(j))


class _FactorBlocks(_Table):
    __slots__ = ("overlap", "k_offsets", "lu_data", "piv_data", "P_data", "p_ptr")

    def __init__(self, overlap, k_offsets, lu_data, piv_data, P_data, p_ptr):
        self.overlap = overlap
        self.k_offsets = k_offsets
        self.lu_data = lu_data
        self.piv_data = piv_data
        self.P_data = P_data
        self.p_ptr = p_ptr

    def __len__(self):
        return len(self.overlap)

    def basis(self, j):
        start, end = self.p_ptr[j], self.p_ptr[j+1]
        return self.P_data[start:end].reshape(-1, self.k_offsets[j+1]-self.k_offsets[j])

    def factor(self, j):
        ov = self.overlap
        d0, d1 = int(ov.dof_ptr[j]), int(ov.dof_ptr[j + 1])
        s0, s1 = int(ov.sq_ptr[j]), int(ov.sq_ptr[j + 1])
        g_dim = d1 - d0
        lu = self.lu_data[s0:s1].reshape((g_dim, g_dim), order="F")
        piv = self.piv_data[d0:d1]
        return lu, piv

    def _item(self, j):
        return self.overlap.eg_view(j), *self.factor(j), self.basis(j)


def _topology(a, mask, stack, cancel, op_lease):
    ef = a.open_faces
    size = 6 * len(ef)
    index = np.full(len(mask), -1, np.int64 if size > _INDEX32_MAX else np.int32)
    perm = region_order(a, ef, cancel)
    ef_ord = ef[perm]
    del perm
    index[ef_ord] = np.arange(len(ef), dtype=index.dtype)

    nc = len(a.cells)
    tpl_map = {}
    templates = []
    tpl_id = np.empty(nc, np.int32)
    l_len = np.empty(nc, np.int64)
    base = op_lease.count
    template_bytes = 0
    cursor = _KCursor(a.K_store) if hasattr(a, "K_store") and not a.K_store.is_ram else None

    faces_data = np.empty(2*len(ef), index.dtype)
    fixed_data = np.empty(np.count_nonzero(mask), np.int32)
    faces_ptr = np.zeros(nc+1, np.int64)
    fixed_ptr = np.zeros(nc+1, np.int64)
    for i in range(nc):
        _check(cancel)
        ids = a.cells.ids_view(i)
        interior = index[ids] >= 0
        mask_local = mask[ids]
        first_local = a.first[ids] == i
        key = (len(ids), interior.tobytes(), mask_local.tobytes(), first_local.tobytes())
        tid = tpl_map.get(key)
        if tid is None:
            template_bytes += _BlockTpl.price(interior, mask_local)
            op_lease.resize(base + template_bytes)
            tid = len(templates)
            tpl_map[key] = tid
            templates.append(_BlockTpl(interior, mask_local, first_local))
        tpl = templates[tid]
        tpl_id[i] = tid
        l_len[i] = tpl.l_len
        faces_ptr[i+1] = faces_ptr[i] + tpl.e_len//6
        fixed_ptr[i+1] = fixed_ptr[i] + tpl.w_len//6
        faces_data[faces_ptr[i]:faces_ptr[i+1]] = index[ids[tpl.e_pos]]
        if tpl.w_len:
            fixed_data[fixed_ptr[i]:fixed_ptr[i+1]] = ids[mask_local]
    del tpl_map

    l_ptr = np.zeros(nc + 1, np.int64)
    np.cumsum(l_len, out=l_ptr[1:])
    lu_ptr = np.zeros(nc + 1, np.int64)
    np.cumsum(l_len * l_len, out=lu_ptr[1:])
    del l_len

    blocks = _BlockTable(a, templates, tpl_id, faces_ptr, faces_data, fixed_ptr, fixed_data, l_ptr, lu_ptr, template_bytes)

    # Build directed-pair overlap matching exact first-encounter order in shared[(first[j], last[j])]
    if len(ef):
        f0 = a.first[ef].astype(np.uint64)
        f1 = a.last[ef].astype(np.uint64)
        keys = (f0 << 32) | f1
        del f0, f1
        u_keys, first_idx, inv, counts = np.unique(keys, return_index=True, return_inverse=True, return_counts=True)
        del keys
        pair_ord = np.argsort(first_idx)
        del first_idx
        inv_rank = np.empty_like(pair_ord)
        inv_rank[pair_ord] = np.arange(len(pair_ord))
        pair_id = inv_rank[inv]
        del inv
        u_ins = u_keys[pair_ord]
        counts_ins = counts[pair_ord]
        del pair_ord

        ov_left = (u_ins >> 32).astype(np.int32)
        ov_right = (u_ins & np.uint64(0xFFFFFFFF)).astype(np.int32)
        del u_ins

        rev_keys = (ov_right.astype(np.uint64) << 32) | ov_left.astype(np.uint64)
        pos = np.searchsorted(u_keys, rev_keys)
        pos_safe = np.minimum(pos, len(u_keys) - 1)
        has_rev = (pos < len(u_keys)) & (u_keys[pos_safe] == rev_keys)
        rev_counts = np.where(has_rev, counts[pos_safe], 0)
        reverse = np.where(has_rev, inv_rank[pos_safe], -1).astype(np.int32)
        del inv_rank
        del u_keys, counts, rev_keys, pos, pos_safe, has_rev

        group_ptr = np.zeros(len(ov_left) + 1, np.int32 if len(ef) <= _INDEX32_MAX else np.int64)
        np.cumsum(counts_ins, out=group_ptr[1:])
        ef_pair_order = np.argsort(pair_id, kind="stable")
        group_faces = index[ef][ef_pair_order]
        del pair_id, ef_pair_order

        # Size ptr[eg + 1] = 6 * (nf_left + nf_right - counts_ins - rev_counts)
        degrees = np.diff(faces_ptr)
        c_deg = (degrees[ov_left] + degrees[ov_right] - counts_ins - rev_counts) * 6
        eg_all = modes(group_faces)
        ptr = np.zeros(size + 1, np.int64)
        ptr[eg_all + 1] = np.repeat(np.repeat(c_deg, counts_ins), 6)
        del counts_ins, rev_counts, c_deg, eg_all, degrees
        np.cumsum(ptr, out=ptr)
    else:
        reverse = None
        ov_left = np.empty(0, np.int32)
        ov_right = np.empty(0, np.int32)
        group_ptr = np.zeros(1, np.int32)
        group_faces = np.empty(0, index.dtype)
        ptr = np.zeros(1, np.int64)

    overlap = _OverlapTable(ov_left, ov_right, group_ptr, group_faces)
    if size <= _INDEX32_MAX and ptr[-1] <= _INDEX32_MAX:
        ptr = ptr.astype(np.int32)
    idx = _sparse_store(stack, ptr[-1], ptr.dtype, a.budget)
    diagonal = np.empty(size, ptr.dtype)

    with ExitStack() as writing:
        target = _SparseCursor(writing, idx, True)
        with METER.burst(a.budget, idx.nbytes if idx.is_ram else 0):
            prev_pair = (-1, -1)
            ids = None
            for j in range(len(ef)):
                _check(cancel)
                phys = int(ef_ord[j])
                c0, c1 = int(a.first[phys]), int(a.last[phys])
                pair_key = (c0, c1) if c0 <= c1 else (c1, c0)
                if pair_key != prev_pair:
                    prev_pair = pair_key
                    ids = modes(np.unique(np.concatenate((
                        blocks.faces_view(c0), blocks.faces_view(c1)
                    )))).astype(ptr.dtype, copy=False)
                col = 6 * j
                diagonal[col:col + 6] = ptr[col:col + 6] + np.searchsorted(ids, col) + np.arange(6, dtype=ptr.dtype)
                start, stop = int(ptr[col]), int(ptr[col + 6])
                if stop - start != 6 * len(ids):
                    raise Refused(("row union size", j))
                target.seek(start)
                if stop <= target.stop:
                    target.window.array[start - target.start:stop - target.start].reshape(6, -1)[:] = ids
                else:
                    for pos in ptr[col:col + 6]:
                        target.transfer(int(pos), ids)
    del ef_ord
    return NS(
        ptr=ptr, cursor=cursor, idx=idx, n=size, overlap=overlap, blocks=blocks,
        ef=ef, diagonal=diagonal, reverse=reverse,
    )


def ratio(num,den):
    if not (np.isfinite(num).all() and np.isfinite(den).all()):
        raise Refused('nonfinite backward error')
    return num/np.where(den>0,den,1.)

def two_sum(a,b):
    s = a+b
    v = s-a
    return s,(a-(s-v))+(b-v)


def dd_add(h,l,d):
    s,e = two_sum(h,d)
    return two_sum(s,l+e)


def exact_terms(K,u):
    # Dekker product with its rounding tail.
    P = K*u
    a = SPLIT*K
    ah = a-(a-K)
    al = K-ah
    c = SPLIT*u
    uh = c-(c-u)
    ul = u-uh
    return P,((ah*uh-P)+ah*ul+al*uh)+al*ul


def dd_rows(*parts):
    # Reduce every product component before rounding, then recover the low part.
    terms = np.column_stack(parts)
    y = np.empty((len(terms),2))
    for j,row in enumerate(terms):
        values = row.tolist()
        h = math.fsum(values)
        values.append(-h)
        y[j] = h,math.fsum(values)
    return y


def prod(a,u):
    return (*exact_terms(a,u[:,0]),*exact_terms(a,u[:,1]))


# Keep non-overlapping partial sums, smallest first. A negative count
# returns the whole operation to NumPy and math.fsum, including exceptions.
def _nb_fsum_add(partials, n, x):
    if x == 0.:
        return n
    i = 0
    for j in range(n):
        y = partials[j]
        if abs(x) < abs(y):
            x, y = y, x
        hi = x + y
        lo = y - (hi - x)
        if lo != 0.:
            if i == len(partials):
                return -1
            partials[i] = lo
            i += 1
        x = hi
    if x != 0.:
        if not math.isfinite(x) or i == len(partials):
            return -1
        partials[i] = x
        i += 1
    return i


def _nb_fsum_round(partials, n):
    # Snapshot without consuming the expansion. As in CPython math.fsum,
    # a smaller partial of the same sign can move a sum past a tie.
    if n == 0:
        return 0.
    hi = partials[n-1]
    for j in range(n-2, -1, -1):
        y = partials[j]
        x = hi + y
        lo = y - (x - hi)
        hi = x
        if lo != 0.:
            if j > 0 and ((lo > 0. and partials[j-1] > 0.) or
                          (lo < 0. and partials[j-1] < 0.)):
                y = 2. * lo
                x = hi + y
                if x - hi == y:
                    hi = x
            break
    return hi


def _nb_tail(kh, kl, uh, ul, product):
    return ((kh*uh - product) + kh*ul + kl*uh) + kl*ul


def _nb_fold(x, n, err):
    # Pairwise two_sum leaves at most four values in x and each rounding error in err. Returns both counts.
    m = 0
    while n > 4:
        half = n >> 1
        a, b, e = x[:half], x[n-half:n], err[m:m+half]
        for j in range(half):
            hi = a[j] + b[j]
            v = hi - a[j]
            e[j] = (a[j] - (hi - v)) + (b[j] - v)
            a[j] = hi
        m += half
        n -= half
    return n, m


def _nb_words(partials, n, shift, spare):
    spare[:n] = partials[:n]
    n = _nb_fsum_add(spare, n, shift)
    if n < 0:
        return False, 0., 0.
    h = _nb_fsum_round(spare, n)
    n = _nb_fsum_add(spare, n, -h)
    return n >= 0, h, _nb_fsum_round(spare, n)


def _nb_row(row, split, work, partials, spare):
    # The two words of the row's exact sum. Each _nb_fold leaves errors about 2**-53 as large. Stop when none are left,
    # or when twice their total size cannot change either word. Rounding is monotonic, so equal words at both ends
    # of that bound are the answer.
    width = len(row)
    x, err = work[0], work[1]
    for word in range(2):
        value, high, low = split[3*word], split[3*word+1], split[3*word+2]
        p, tail = x[2*word*width:(2*word+1)*width], x[(2*word+1)*width:(2*word+2)*width]
        for j in range(width):
            k = row[j]
            a = SPLIT * k
            kh = a - (a - k)
            product = k * value[j]
            p[j] = product
            tail[j] = _nb_tail(kh, k - kh, high[j], low[j], product)
    n, size, level = 0, 4*width, 0
    while True:
        kept, size = _nb_fold(x, size, err)
        for j in range(kept):
            n = _nb_fsum_add(partials, n, x[j])
            if n < 0:
                return False, 0., 0.
        x, err = err, x
        level += 1
        if size == 0:
            return _nb_words(partials, n, 0., spare)
        if level < 3:    # still too large to settle the second word
            continue
        for j in range(size):
            err[j] = abs(x[j])
        m = size
        while m > 1:
            half = m >> 1
            a, b = err[:half], err[m-half:m]
            for j in range(half):
                a[j] += b[j]
            m -= half
        bound = 2. * err[0]
        words = _nb_words(partials, n, bound, spare)
        if words == _nb_words(partials, n, -bound, spare):
            return words


def _nb_apply(K, u, out):
    rows, width = K.shape
    split = np.empty((6, width))    # value, high and low part of each word
    large = 0    # operands above 2**480 could overflow and go back to NumPy
    for j in range(width):
        for word in range(2):
            value = u[j, word]
            c = SPLIT * value
            high = c - (c - value)
            split[3*word, j] = value
            split[3*word+1, j] = high
            split[3*word+2, j] = value - high
            large |= not abs(value) <= 2.**480
    partials, spare = np.empty(128), np.empty(128)
    work = np.empty((2, 4*width))
    for i in range(rows):
        row = K[i]
        for j in range(width):
            large |= not abs(row[j]) <= 2.**480
        if large:
            return 1
        done, out[i, 0], out[i, 1] = _nb_row(row, split, work, partials, spare)
        if not done:
            return 1
    return large


def _nb_schur_fragment(lo, indptr, indices, data, ax, den, partial, stamp):
    # Logical 512-column sums survive arbitrary physical window cuts.
    for j in range(len(indptr)-1):
        chunk = np.int32((lo+j) >> 9)
        xj = ax[lo+j]
        for p in range(indptr[j], indptr[j + 1]):
            i = indices[p]
            term = math.fabs(data[p]) * xj
            if not math.isfinite(term):
                return 1
            if stamp[i] == chunk:
                term = partial[i] + term
                if not math.isfinite(term):
                    return 1
            else:
                if stamp[i] >= 0:
                    total = den[i] + partial[i]
                    if not math.isfinite(total):
                        return 1
                    den[i] = total
                stamp[i] = chunk
            partial[i] = term
    return 0


def _nb_schur_finalize(den,partial,stamp):
    for i in range(len(den)):
        if stamp[i] >= 0:
            total = den[i] + partial[i]
            if not math.isfinite(total):
                return 1
            den[i] = total
    return 0


def _nb_precond_restrict(j0, j1, faces, dof_ptr, offsets, p_ptr, P_data, v, q):
    for j in range(j0, j1):
        first = dof_ptr[j]//6
        k0 = offsets[j]
        k = offsets[j+1]-k0
        row = p_ptr[j]
        for col in range(k):
            q[k0+col] = 0.0
        for step in range(dof_ptr[j+1]//6-first):
            base = 6*np.int64(faces[first+step])
            for t in range(6):
                x = v[base+t]
                for col in range(k):
                    q[k0+col] += P_data[row+col]*x
                row += k


def _nb_precond_prolong(j0, j1, faces, dof_ptr, sq_ptr, offsets, p_ptr, lu_data, piv_data, P_data, v, c, z, work):
    for j in range(j0, j1):
        d0 = dof_ptr[j]
        n = dof_ptr[j+1]-d0
        first = d0//6
        for step in range(n//6):
            base = 6*np.int64(faces[first+step])
            for t in range(6):
                work[6*step+t] = v[base+t]
        # LAPACK getrs: row interchanges, unit lower solve, upper solve, on the column-major factor.
        for i in range(n):
            other = piv_data[d0+i]
            work[i], work[other] = work[other], work[i]
        s0 = sq_ptr[j]
        for col in range(n):
            x = work[col]
            at = s0+col*n
            for r in range(col+1, n):
                work[r] -= lu_data[at+r]*x
        for col in range(n-1, -1, -1):
            at = s0+col*n
            x = work[col]/lu_data[at+col]
            work[col] = x
            for r in range(col):
                work[r] -= lu_data[at+r]*x
        k0 = offsets[j]
        k = offsets[j+1]-k0
        row = p_ptr[j]
        for step in range(n//6):
            base = 6*np.int64(faces[first+step])
            for t in range(6):
                coarse = 0.0
                for col in range(k):
                    coarse += P_data[row+col]*c[k0+col]
                row += k
                value = work[6*step+t]+coarse
                if not math.isfinite(value):
                    return 1
                z[base+t] = value
    return 0


_PRECONDITION_CHUNK = 512
_CACHE_SCHEMA = 'atlas.hho-k2-solver-cache.v1'
_CACHE_SOURCES = (__file__,)
_PLAIN_HELPERS = (_nb_fsum_add, _nb_fsum_round, _nb_tail, _nb_fold, _nb_words, _nb_row)
_PLAIN_ENTRYPOINTS = (_nb_apply, _nb_schur_fragment, _nb_schur_finalize,
                      _nb_precond_restrict, _nb_precond_prolong)


def _compile_action(apply):
    from numba import types
    source = types.Array(types.float64, 2, 'C', readonly=True)
    apply.compile((source, source, types.float64[:, ::1]))


def _compile_schur(fragment, finalize):
    from numba import types
    values = types.Array(types.float64, 1, 'C', readonly=True)
    for width in (types.int32, types.int64):
        offsets = types.Array(width, 1, 'C', readonly=True)
        fragment.compile((types.int64, offsets, offsets, values, values, types.float64[::1],
                          types.float64[::1], types.int32[::1]))
    finalize.compile((types.float64[::1],types.float64[::1],types.int32[::1]))


def _accumulator(fragment, finalize):
    def accumulate(S, ax, den):
        partial = np.empty(len(ax),np.float64)
        stamp = np.full(len(ax),-1,np.int32)

        def apply(lo,ptr,rows,data):
            return fragment(lo,ptr,rows,data,ax,den,partial,stamp)

        if isinstance(S,_WindowedCSC):
            status = S.visit(0,len(ax),apply)
        else:
            status = apply(0,S.indptr,S.indices,S.data)
        return status or finalize(den,partial,stamp)
    return accumulate


def _compile_precondition(restrict, prolong):
    from numba import types
    reals = types.Array(types.float64, 1, 'C', readonly=True)
    wide = types.Array(types.int64, 1, 'C', readonly=True)
    pivots = types.Array(types.int32, 1, 'C', readonly=True)
    for width in (types.int32, types.int64):
        faces = types.Array(width, 1, 'C', readonly=True)
        restrict.compile((types.int64, types.int64, faces, wide, wide, wide, reals, reals, types.float64[::1]))
        prolong.compile((types.int64, types.int64, faces, wide, wide, wide, wide, reals, pivots, reals, reals, reals,
                         types.float64[::1], types.float64[::1]))


def _dispatchers(functions, *, helpers=False):
    from numba import njit
    compiled = tuple(njit(nogil=not helpers, fastmath=False, cache=False)(fn) for fn in functions)
    if helpers:
        # The action and its nested calls resolve these names at compilation.
        globals().update((fn.__name__, dispatcher) for fn, dispatcher in zip(functions, compiled, strict=True))
    return compiled


def _raise_fatal(error):
    seen = set()
    while error is not None and id(error) not in seen:
        if isinstance(error, (L2.CancelledError, L2.MemoryLimitError, MemoryError, Refused)):
            raise error
        seen.add(id(error))
        error = error.__cause__ if error.__cause__ is not None else error.__context__


def _disk_kernels(cache_root):
    root = (Path(cache_root) if cache_root is not None else
            _NUMBA_CACHE.default_cache_root('hho-k2-solver-cache'))
    key, meta = _NUMBA_CACHE.cache_provenance(schema=_CACHE_SCHEMA, source_paths=_CACHE_SOURCES)
    helpers = _dispatchers(_PLAIN_HELPERS, helpers=True)
    kernels = _dispatchers(_PLAIN_ENTRYPOINTS)
    action_fn, fragment, finalize, restrict, prolong = kernels

    def compile_all():
        _compile_action(action_fn)
        _compile_schur(fragment, finalize)
        _compile_precondition(restrict, prolong)

    route = _NUMBA_CACHE.populate_cached_route(
        root, cache_key=key, meta=meta, dispatchers=helpers+kernels, entrypoints=kernels,
        compile_entrypoints=compile_all, label='hho_k2_solver', staging_prefix='hho-k2-solver')
    return (action_fn, route), (_accumulator(fragment, finalize), route), ((restrict, prolong), route)


def _memory_group(functions, compile_group):
    def build():
        try:
            if compile_group is _compile_action:
                _dispatchers(_PLAIN_HELPERS, helpers=True)
            kernels = _dispatchers(functions)
            compile_group(*kernels)
            for kernel in kernels:
                kernel.disable_compile()
            if compile_group is _compile_action:
                return kernels[0]
            if compile_group is _compile_schur:
                return _accumulator(*kernels)
            return kernels
        except Exception as error:
            _raise_fatal(error)
            raise

    return L2._compile_route(build)


def _init_compiled_kernels(cache_root=None):
    try:
        import numba
    except Exception as error:
        _raise_fatal(error)
    else:
        with _NUMBA_CACHE.CACHE_LOCK:
            if numba.config.DISABLE_JIT:
                return ((None, 'reference:disabled'),) * 3
            saved_env = os.environ.get('NUMBA_CACHE_DIR')
            saved_cfg = numba.config.CACHE_DIR
            try:
                return _disk_kernels(cache_root)
            except Exception as error:
                _raise_fatal(error)
            finally:
                if saved_env is None:
                    os.environ.pop('NUMBA_CACHE_DIR', None)
                else:
                    os.environ['NUMBA_CACHE_DIR'] = saved_env
                numba.config.CACHE_DIR = saved_cfg

    # A bad generation must not take down unrelated in-memory kernels.
    return (_memory_group(_PLAIN_ENTRYPOINTS[:1], _compile_action),
            _memory_group(_PLAIN_ENTRYPOINTS[1:3], _compile_schur),
            _memory_group(_PLAIN_ENTRYPOINTS[3:], _compile_precondition))


((_compiled_action, _ACTION_ROUTE), (_compiled_schur_acc, _SCHUR_ROUTE),
 (_compiled_precondition, _PRECONDITION_ROUTE)) = _init_compiled_kernels()


def _action_operand(a):
    return (type(a) in (np.ndarray, np.memmap) and a.ndim == 2 and
            a.dtype == np.float64 and a.flags.c_contiguous and a.flags.aligned)


def _compiled_errstate_ok():
    err = np.geterr()
    modes = ('ignore', 'warn', 'raise')
    return err['under'] == 'ignore' and err['over'] in modes and err['invalid'] in modes


def action(K, u, *extra, _counts=None):
    if (_compiled_action is not None and not extra and _action_operand(K) and
            _action_operand(u) and u.shape == (K.shape[1], 2)):
        if _compiled_errstate_ok():
            out = np.empty((len(K), 2))
            if _compiled_action(K, u, out) == 0:
                if _counts is not None:
                    _counts['compiled_calls'] += 1
                return out
            del out
            if _counts is not None:
                _counts['status_fallbacks'] += 1
    if _counts is not None:
        _counts['fallback_calls'] += 1
    return dd_rows(*prod(K,u),*extra)


def quotient(a,b):
    if np.any((b==0)&(a!=0)):
        raise Refused('nonzero over zero')
    return ratio(a,b)


def _border(K):
    """Projected column and row for the binary64 equations only."""
    c0 = -K[:,10::6].sum(axis=1)
    # Reduce the corner in the same two-dimensional order as the rest of the row.
    slab = K[10::6].copy()
    slab[:,0] = c0[10::6]
    r0 = -slab.sum(axis=0)
    c0[0] = r0[0]
    return c0,r0


def centre(full):
    v = full.copy()
    v[0] = 0.
    v[10::6] = dd_rows(full[10::6],np.broadcast_to(-full[0],full[10::6].shape))
    return v


def anchor(means):
    return dd_rows(-means.reshape(1,-1))[0]


def _schur_operand(a):
    return (type(a) in (np.ndarray, np.memmap) and a.ndim == 1 and
            a.flags.c_contiguous and a.flags.aligned)


def _schur_acc_supported(S, x, b, ax, den):
    n = len(x)
    if isinstance(S,_WindowedCSC):
        return (S.shape == (n,n) and 0 < n and (n-1) >> 9 <= _INDEX32_MAX and
                S.step > 0 and _schur_operand(S.indptr) and S.indptr.shape == (n+1,) and
                S.indptr.dtype == S.idx.dtype and S.idx.dtype in (np.int32,np.int64) and
                S.values.dtype == np.float64 and den.flags.writeable and
                ax.shape == den.shape == (n,) and ax.dtype == den.dtype == np.float64 and
                _schur_operand(ax) and _schur_operand(den) and _compiled_errstate_ok())
    # The producer supplies canonical CSC. With duplicates SciPy combines
    # entries before taking their absolute values, so use the reference.
    return (type(S) in (sparse.csc_matrix, sparse.csc_array) and
            S.shape == (n, n) and 0 < n and (n - 1) >> 9 <= _INDEX32_MAX and
            np.ndim(x) == np.ndim(b) == 1 and len(b) == n and
            _schur_operand(ax) and _schur_operand(den) and den.flags.writeable and
            ax.shape == den.shape == (n,) and _schur_operand(S.data) and
            S.data.dtype == ax.dtype == den.dtype == np.float64 and
            _schur_operand(S.indptr) and _schur_operand(S.indices) and
            S.indptr.dtype == S.indices.dtype and S.indices.dtype in (np.int32, np.int64) and
            S.indptr.shape == (n + 1,) and S.indices.shape == S.data.shape and
            S.has_canonical_format and _compiled_errstate_ok())


def schur_back(S,x,b):
    den = abs(b)
    ax = abs(x)
    compiled = _compiled_schur_acc is not None and _schur_acc_supported(S, x, b, ax, den)
    if compiled and _compiled_schur_acc(S, ax, den):
        # A prior chunk may already have flushed. Replay from the original
        # denominator to retain NumPy's warning and exception behaviour.
        den = abs(b)
        compiled = False
    if not compiled and isinstance(S,_WindowedCSC):
        S.absolute_sum(ax,den)
    elif not compiled:
        for j in range(0,len(x),512):
            sl = slice(j,j+512)
            den += abs(S[:,sl])@ax[sl]
    residual = b-S@x
    return float(quotient(abs(residual).max(),den.max())),residual


def _local(d,ff,rhs):
    if rhs.ndim == 2:
        d = d[:,None]
    return d*lu_solve(ff,d*rhs)


def _operator(blocks, i, free, cursor):
    K = blocks.block_K(i, cursor)
    c0, r0 = _border(K)
    A = K[np.ix_(free,free)]
    A[:,0] = c0[free]
    A[0] = r0[free]
    m = blocks.a_cells.m[i]
    A[:10,:10] += blocks.cd[i]*np.outer(m,m)
    return A


class _Scatter:
    """Stable offset sort within a batch, chronological flushes across batches."""

    def __init__(self, store):
        if _FILL_STAGE_BYTES < 64:
            raise Refused('Schur scatter staging')
        self.store = store
        # Include argsort, stable-sort workspace, ordered copies and rebasing.
        n = min(store.shape[0],_FILL_STAGE_BYTES//64)
        self.pos = np.empty(n,np.int64)
        self.val = np.empty(n)
        self.used = 0

    def add(self, start, offsets, values):
        i = 0
        while i < len(offsets):
            if self.used == len(self.pos):
                self.flush()
            count = min(len(offsets)-i,len(self.pos)-self.used)
            sl = slice(self.used,self.used+count)
            np.add(offsets[i:i+count],start,out=self.pos[sl])
            self.val[sl] = values[i:i+count]
            i += count
            self.used += count

    def flush(self):
        order = np.argsort(self.pos[:self.used],kind='stable')
        pos, val = self.pos[order],self.val[order]
        i = 0
        step = self.store.window_bytes//8
        while i < self.used:
            start = int(pos[i])
            j = int(pos.searchsorted(start+step))
            with self.store.open_window(start,int(pos[j-1])+1,write=True) as win:
                np.add.at(win.array,pos[i:j]-start,val[i:j])
            i = j
        self.used = 0


def _fill(top,cap,dt,values,cancel,acc):
    idx = top.idx
    rows_ram = idx.ram_view(0,idx.shape[0]) if idx.is_ram else None
    with ExitStack() as writing:
        reader = None if idx.is_ram else _SparseCursor(writing,idx)
        if values.is_ram:
            data = writing.enter_context(values.open_window(0,values.shape[0],write=True)).array
            scatter = None
        else:
            data = None
            for start in range(0,values.shape[0],values.window_bytes//8):
                _check(cancel)
                with values.open_window(start,min(start+values.window_bytes//8,values.shape[0]),write=True) as win:
                    win.array.fill(0.)
            scatter = _Scatter(values)
        _fill_cells(top,cap,dt,data,scatter,rows_ram,reader,cancel,acc)
        if scatter is not None:
            scatter.flush()
    if top.cursor is not None:
        top.cursor.close()
    if values.is_ram and idx.is_ram:
        S = sparse.csc_matrix((data,rows_ram,top.ptr),shape=(top.n,top.n))
        S.has_sorted_indices = S.has_canonical_format = True
        diag = S.diagonal()
        finite = all(np.isfinite(data[j:j+(_S_WINDOW//8)]).all()
                     for j in range(0,len(data),_S_WINDOW//8))
    else:
        S = _WindowedCSC(top.ptr,idx,values)
        diag = np.empty(top.n)
        finite = True
        for start in range(0,S.nnz,S.step):
            _check(cancel)
            stop = min(start+S.step,S.nnz)
            lo,hi = top.diagonal.searchsorted([start,stop])
            with values.open_window(start,stop) as win:
                finite &= np.isfinite(win.array).all()
                diag[lo:hi] = win.array[top.diagonal[lo:hi]-start]
    del top.diagonal
    step = _S_WINDOW // 8
    if not finite or not all((diag[j:j+step] > 0).all() for j in range(0, len(diag), step)):
        raise Refused('Schur diagonal or entries')
    np.sqrt(diag, out=diag)
    np.divide(1., diag, out=diag)
    return S, diag


def _fill_cells(top, cap, dt, data, scatter, rows_ram, reader, cancel, acc):
    blocks = top.blocks
    for i in range(len(blocks)):
        _check(cancel)
        tpl = blocks.template(i)
        blocks.cd[i] = cap[i] / dt
        A = _operator(blocks, i, tpl.free, top.cursor)
        l = tpl.l_len
        ll = A[:l, :l]
        diag = ll.diagonal()
        if not np.all(diag > 0):
            raise Refused(("local diagonal", i))
        d_val = 1 / np.sqrt(diag)
        lu_val, piv_val = lu_factor(d_val[:, None] * ll * d_val[None, :], overwrite_a=True)
        lu, piv = blocks.ff_view(i)
        blocks.d_view(i)[:] = d_val
        piv[:] = piv_val
        lu[:] = lu_val
        if not tpl.e_len:
            continue
        R = A[:l, l:]
        X = _local(d_val, (lu_val, piv_val), R)
        err = ratio(abs(ll @ X - R).max(axis=0), (abs(ll) @ abs(X) + abs(R)).max(axis=0))
        if err.max() > TOL:
            raise Refused(("unscaled local elimination", i, err.max()))
        S = A[l:, l:] - A[l:, :l] @ X
        faces_i = blocks.faces_view(i)
        eg_i = modes(faces_i)
        _accumulate_pairs(acc, i, eg_i, S, A[l:, l:], cancel)
        for pos, j in enumerate(faces_i):
            col = 6 * int(j)
            start, stop = int(top.ptr[col]), int(top.ptr[col + 1])
            if reader is None:
                rows = rows_ram[start:stop]
            else:
                rows = np.empty(stop - start, top.ptr.dtype)
                reader.transfer(start, rows)
            offsets = np.searchsorted(rows, eg_i)
            if scatter is None:
                dst = data[start:top.ptr[col + 6]].reshape(6, -1)
                dst[:, offsets] += S[:, 6 * pos:6 * pos + 6].T
            else:
                for mode in range(6):
                    scatter.add(int(top.ptr[col + mode]), offsets, S[:, 6 * pos + mode])


def _accumulate_pairs(acc, i, eg_i, S, face_block, cancel):
    sym = .5 * (S + S.T)
    sym_finite = None
    n_eg = len(eg_i)
    inverse = acc.inverse
    inverse[eg_i] = np.arange(n_eg, dtype=inverse.dtype)
    ov = acc.top.overlap
    ip0, ip1 = int(acc.inc_ptr[i]), int(acc.inc_ptr[i + 1])
    for j in acc.inc_pairs[ip0:ip1]:
        j = int(j)
        _check(cancel)
        p = inverse[ov.eg_view(j)]
        pp = np.ix_(p, p)
        block = face_block[pp]
        sq0, sq1 = int(ov.sq_ptr[j]), int(ov.sq_ptr[j + 1])
        g_dim = len(p)
        if not ov.corr_seen[j]:
            ov.corr_seen[j] = True
            ov.corr_data[sq0:sq1].reshape(g_dim, g_dim)[:] = block
        else:
            prior = ov.corr_data[sq0:sq1].reshape(g_dim, g_dim)
            left, right = (block, prior) if i == int(ov.left[j]) else (prior, block)
            prior[:] = abs(left + right) - abs(left) - abs(right)
        acc.raw_data[sq0:sq1].reshape((g_dim, g_dim), order="F")[:] += S[pp]
        N = sym[pp]
        other = np.ones(n_eg, bool)
        other[p] = False
        oi = np.flatnonzero(other)
        if oi.size:
            if sym_finite is None:
                sym_finite = bool(np.isfinite(sym).all())
            op = sym[oi[:, None], p]
            oo = sym[oi[:, None], oi]
            try:
                if sym_finite:
                    # The symmetric gather's transpose is writable Fortran-order storage.
                    c, info = _DPOTRF(oo.T, lower=0, clean=0, overwrite_a=1)
                    if info:
                        raise np.linalg.LinAlgError
                    X, _ = _DPOTRS(c, op, lower=0, overwrite_b=0)
                else:
                    X = cho_solve(cho_factor(oo), op)
            except (ValueError, np.linalg.LinAlgError):
                # A failed Cholesky may already have overwritten earlier pivots.
                oo = sym[oi[:, None], oi]
                try:
                    ff = lu_factor(oo)
                    if np.any(ff[0].diagonal() == 0):
                        raise Refused(("singular complement", i, j))
                    X = lu_solve(ff, op)
                except (ValueError, np.linalg.LinAlgError) as err:
                    raise Refused(("local complement", i, j)) from err
            N -= op.T @ X
        acc.neumann_data[sq0:sq1].reshape(g_dim, g_dim)[:] += N


def _pair_modes(acc, d, cancel, candidate=None):
    ov = acc.top.overlap
    m = len(ov)
    dof_ptr = ov.dof_ptr
    sq_ptr = ov.sq_ptr
    piv_data = np.empty(int(dof_ptr[-1]), np.int32)
    k_offsets = np.zeros(m+1, np.int64)
    p_ptr = np.zeros(m+1, np.int64)
    ptr, gather = acc.top.ptr, 0
    start = 0
    for j in range(m):
        _check(cancel)
        d0, d1 = int(dof_ptr[j]), int(dof_ptr[j + 1])
        sq0, sq1 = int(sq_ptr[j]), int(sq_ptr[j + 1])
        g_dim = d1 - d0
        eg = ov.eg_view(j)
        scale = d[eg]
        B = acc.raw_data[sq0:sq1].reshape((g_dim, g_dim), order="F")
        N = acc.neumann_data[sq0:sq1].reshape(g_dim, g_dim)
        for matrix in (B, N):
            matrix *= scale[:, None]
            matrix *= scale[None, :]
        try:
            lam, V = eigh(.5 * (N + N.T), .5 * (B + B.T))
        except (ValueError, np.linalg.LinAlgError) as err:
            raise Refused(("coarse_geneo", j)) from err
        if not np.isfinite(lam).all():
            raise Refused(("spectrum", j))
        k = max(1, int(np.searchsorted(lam, _TAU, side="right")))
        if k > _K_MAX:
            raise Refused(("coarse dimension", j, k))
        P = V[:, :k].copy()
        if not np.isfinite(P).all():
            raise Refused(("basis", j))
        if candidate is not None:
            constant = np.zeros(g_dim)
            constant[::6] = 1. / scale[::6]
            candidate[start:start + k] = P.T @ (.5 * (B + B.T) @ constant)
            start += k
        lu, piv = lu_factor(B, overwrite_a=True)
        if not np.isfinite(lu).all() or np.any(lu.diagonal() == 0):
            raise Refused(("pair_block", j))
        if not np.shares_memory(lu, B):
            B[:] = lu
        piv_data[d0:d1] = piv
        # The eigensolve consumed N. Its square holds all k <= g_dim columns.
        span = g_dim * k
        acc.neumann_data[sq0:sq0+span] = P.ravel()
        p_ptr[j+1] = p_ptr[j] + span
        k_offsets[j+1] = k_offsets[j] + k
        # _coarse_matrix's rows, panel, scaled basis and product for this pair.
        n = int(ptr[eg[0]+1]-ptr[eg[0]])
        gather = max(gather, n*(ptr.itemsize+8*(g_dim+k)) + 8*g_dim*k)
    return k_offsets, piv_data, p_ptr, gather


def _coarse_matrix(S,d,packed,inc_ptr,inc_pairs,offset,heights,widths,pairs,nz,cancel):
    # _topology gives every mode of a pair the same sorted union of both cells' modes.
    idt = np.int64 if max(int(offset[-1]), int(nz)) > _INDEX32_MAX else np.int32
    data = np.empty(nz)
    idx = np.empty(nz, idt)
    ptr = np.zeros(int(offset[-1])+1, idt)
    ov = packed.overlap
    prefix = np.cumsum(heights*widths)
    single = len(ov.group_faces) == len(ov) == offset[-1]
    if single:
        bases = packed.P_data.reshape(len(ov), 6, 1)
    windowed = isinstance(S,_WindowedCSC)
    order = pairs if windowed else range(len(packed))
    with ExitStack() as reading:
        if windowed:
            indices = _SparseCursor(reading,S.idx)
            values = _SparseCursor(reading,S.values)
        for j in order:
            W = rows = None             # free the last pair's before making this one's
            eg, P = ov.eg_view(j), packed.basis(j)
            _check(cancel)
            col = int(eg[0])
            start,end = map(int,S.indptr[col:col+2])
            if windowed:
                n = end-start
                rows = np.empty(n,S.indptr.dtype)
                indices.transfer(start,rows)
                # Gather the complete C-order advanced-indexing operand.
                # Stripping its transpose could change BLAS rounding.
                panel = np.empty((len(eg),n))
                for row,c in zip(panel,eg,strict=True):
                    values.transfer(int(S.indptr[c]),row)
                W = panel.T @ (d[eg,None]*P)
                del panel,row
            else:
                rows = S.indices[start:end]
                W = S.data[S.indptr[eg,None]+np.arange(len(rows))].T @ (d[eg,None]*P)
            W *= d[rows,None]
            height = heights[j]
            k = P.shape[1]
            stop = int(prefix[j])
            cursor = stop-height*k
            slab = data[cursor:stop].reshape(k,height).T
            ids = idx[cursor:stop].reshape(k,height)
            pos = 0
            left, right = ov.left[j], ov.right[j]
            links = np.union1d(inc_pairs[inc_ptr[left]:inc_ptr[left+1]],
                               inc_pairs[inc_ptr[right]:inc_ptr[right+1]])
            if single:
                # The six consecutive modes occupy contiguous sorted rows.
                starts = np.searchsorted(rows, 6*ov.group_faces[links])
                ids[0] = links
                for pos, q in enumerate(links):
                    lo = starts[pos]
                    slab[pos:pos+1] = bases[q].T @ W[lo:lo+6]
                ptr[j+1] = stop
                continue
            for q in links:
                other, Q = ov.eg_view(q), packed.basis(q)
                sub = slice(pos,pos+Q.shape[1])
                slab[sub] = Q.T @ W[np.searchsorted(rows,other)]
                ids[:,sub] = np.arange(offset[q],offset[q+1])
                pos += Q.shape[1]
            ptr[offset[j]+1:offset[j+1]+1] = int(cursor)+int(height)*np.arange(1,k+1,dtype=idt)
    return sparse.csc_matrix((data,idx,ptr),shape=(len(ptr)-1,)*2)


def _coarse_factor(C, pairs, offsets):
    """Factor a copy of the coarse matrix with its pairs in this order.

    The matrix is symmetric positive definite, so elimination is stable without row swaps (Higham, Accuracy and Stability
    of Numerical Algorithms, chapter 10). With no swaps, and no small columns merged (relax=1), it stores exactly the
    entries that factor_entries counts."""
    widths = np.diff(offsets)[pairs]
    order = np.repeat(offsets[pairs]-np.cumsum(widths)+widths, widths)+np.arange(offsets[-1])
    place = np.empty(len(order), C.indices.dtype)
    place[order] = np.arange(len(order), dtype=place.dtype)
    C = C[:, order]
    C.indices = place[C.indices]
    C.has_sorted_indices = False
    lu = splu(C, permc_spec='NATURAL', diag_pivot_thresh=0., relax=1, options=dict(SymmetricMode=True))

    def solve(rhs):
        out = np.empty_like(rhs)
        out[order] = lu.solve(rhs[order])
        return out
    return NS(solve=solve, nnz=int(lu.nnz))


def _factors(top, cap, dt, stack, cancel, budget, policy, op_lease, later, held):
    data = _sparse_store(stack, top.ptr[-1], np.float64, budget)
    if data.is_ram:
        with METER.burst(budget, data.nbytes), data.open_window(0, data.shape[0], write=True) as win:
            win.array.fill(0.)
    if not top.n:
        S, d = _fill(top, cap, dt, data, cancel, None)
        return S, d, None
    ov = top.overlap
    n, m = top.n, len(ov)
    size = 8 * int(ov.sq_ptr[-1])
    op_lease.resize(op_lease.count + size + m)
    with METER.burst(budget, size):
        ov.allocate_correction()
    retained = size + 4 * n + 16 * m + 65536
    pair_ret = stack.enter_context(_ResizableLease(budget, category="heat-hho-twolevel-pairs"))
    pair_ret.resize(retained)
    width = max(t.e_len for t in top.blocks.templates)
    scratch = size + max(16 << 20, 64 * width ** 2) + ov.group_faces.dtype.itemsize * n
    null_lease = stack.enter_context(_ResizableLease(budget, category="heat-hho-coarse-bnull"))
    incidence = stack.enter_context(_ResizableLease(budget, category="heat-hho-coarse-work"))
    coarse_meta = stack.enter_context(_ResizableLease(budget, category="heat-hho-coarse-work"))
    nc_cells = len(top.blocks)
    inc_idt = np.dtype(np.int64 if max(nc_cells, 2*m) > _INDEX32_MAX else np.int32)
    incidence.resize(8*(nc_cells+1) + 2*m*inc_idt.itemsize)
    temporary = 8*nc_cells + max(48*m, 16*m + 4*m*inc_idt.itemsize)
    with (_workspace(budget, temporary, "heat-hho-coarse-work"),
          METER.burst(budget, incidence.count + temporary)):
        all_cells = np.empty(2 * m, inc_idt)
        all_cells[0::2] = ov.left
        all_cells[1::2] = ov.right
        c_ord = np.argsort(all_cells, kind="stable")
        inc_pairs = (c_ord//2).astype(inc_idt)
        inc_ptr = np.zeros(nc_cells + 1, np.int64)
        np.cumsum(np.bincount(all_cells, minlength=nc_cells), out=inc_ptr[1:])
        del all_cells, c_ord
    with _workspace(budget, scratch, "heat-hho-pair-build"):
        null_lease.resize(8 * min(n, m * _K_MAX))
        with METER.burst(budget, retained + scratch + null_lease.count):
            candidate = np.empty(null_lease.count // 8)
            raw_data = np.zeros(int(ov.sq_ptr[-1]), np.float64)
            neumann_data = np.zeros(int(ov.sq_ptr[-1]), np.float64)
            acc = NS(
                top=top, inc_ptr=inc_ptr, inc_pairs=inc_pairs,
                inverse=np.empty(n, ov.group_faces.dtype),
                raw_data=raw_data, neumann_data=neumann_data,
            )
            S, d = _fill(top, cap, dt, data, cancel, acc)
            del acc.inverse, ov.corr_seen
            op_lease.resize(op_lease.count - m)
            offsets, piv_data, p_ptr, gather = _pair_modes(acc, d, cancel, candidate)
            del acc
            nc = int(offsets[-1])
        p_total = int(p_ptr[-1])
        p_bytes = 8 * p_total
        pair_ret.resize(retained + p_bytes)
        with METER.burst(budget, p_bytes):
            P_data = np.empty(p_total)
            sq_ptr = ov.sq_ptr
            for j in range(m):
                if j % 512 == 0:
                    _check(cancel)
                p0, p1 = int(p_ptr[j]), int(p_ptr[j+1])
                sq0 = int(sq_ptr[j])
                P_data[p0:p1] = neumann_data[sq0:sq0 + (p1-p0)]
        del neumann_data
        packed = _FactorBlocks(ov, offsets, raw_data, piv_data, P_data, p_ptr)
    coarse_meta.resize(8*m + 4096)
    widths = np.diff(offsets)
    coarse_meta.resize(8*nc_cells + 48*m + 4096)
    # Only the current directed pair and its reverse touch both cells.
    totals = np.zeros(nc_cells, np.int64)
    np.add.at(totals, ov.left, widths)
    np.add.at(totals, ov.right, widths)
    heights = totals[ov.left] + totals[ov.right] - widths
    has_reverse = top.reverse >= 0
    heights[has_reverse] -= widths[top.reverse[has_reverse]]
    del top.reverse, has_reverse, totals
    nz = int(heights @ widths)
    coarse_meta.resize(16*m + 4096)
    _check(cancel)
    # The faces are already in nested-dissection order. The pairs follow their first faces.
    with _workspace(budget, 256*(m+nc_cells), 'heat-hho-coarse-work'), METER.burst(budget, 256*(m+nc_cells)):
        pairs = np.argsort(ov.group_faces[ov.group_ptr[:-1]])
        pred = factor_entries(nc_cells, ov.left, ov.right, widths, pairs, lambda: _check(cancel))
    factor = _native_factor_bytes(nc,nz,pred)
    later += _direct_krylov_bytes(n, S, ov) + (S.window_bytes if isinstance(S,_WindowedCSC) else 0)
    need = factor+max(32*nz, later-held)
    METER.tick(budget)
    # The matrix is dropped before the solve starts. The candidate is dropped before a direct factor. That gives back its
    # whole booking, but real memory only for the nc entries written.
    # The caller's booking (``held``) pays for part of the solve in the same way: on the ledger, but not in real memory.
    # That booking, 64*width**2, also covers the gather of a matrix on disk. The meter doesn't count it.
    if not isinstance(S,_WindowedCSC):
        gather = 0
    room = real_room_bytes(budget)
    free = budget.available_bytes+null_lease.count
    if room is not None:
        free = min(free, room+8*nc-(factor+max(32*nz+gather, later)-need))
    route = L2.select_coarse_route(nc, nz, pred, need, free, policy)
    direct = route == 'splu'
    if direct:
        del candidate
        null_lease.resize(0)
    else:
        candidate.resize(nc,refcheck=False)
        null_lease.resize(8*nc)
    amount = factor if direct else L2._bytes(nc,nz,8 if max(nc,nz)>_INDEX32_MAX else 4)
    matrix_lease = stack.enter_context(_ResizableLease(budget,category='heat-hho-twolevel-coarse'))
    matrix_lease.resize(amount)
    with _workspace(budget,32*nz,'heat-hho-coarse-work'), METER.burst(budget,amount+32*nz+gather):
        C = _coarse_matrix(S,d,packed,inc_ptr,inc_pairs,offsets,heights,widths,pairs,nz,cancel)
        del inc_ptr, inc_pairs, heights, widths
        incidence.resize(0)
        coarse_meta.resize(0)
        if not np.isfinite(C.data).all():
            raise Refused('coarse product')
        _check(cancel)
        if direct:
            try:
                coarse = _coarse_factor(C,pairs,offsets)
            except RuntimeError as err:
                raise Refused('coarse factor') from err
            del C
    if not direct:
        inputs = [candidate,C]
        del candidate,C
        coarse = L2.build(inputs,offsets,policy,budget,stack,cancel,matrix_lease,null_lease)
    record = dict(route=route,nc=nc,nz=nz,pred_nnz=pred,policy=policy)
    if not direct:
        record.update(n_pairs=coarse.n_pairs,is_multivec=coarse.is_multivec,effective_inner=coarse.inner)
    return S,d,NS(blocks=packed,offsets=offsets,coarse=coarse,record=record,
                  actual_lu_nnz=coarse.nnz if direct else None)


@contextmanager
def prepare(assembled,capacity,dt,boundary_kinds,*,cancel=None,coarse_policy=None):
    """boundary_kinds maps exposed face IDs to temperature or power."""
    _check(cancel)
    policy = L2.direct_coarse_policy(**(coarse_policy if coarse_policy is not None else {}))
    a = assembled
    nc,nf = len(a.cells),_face_count(a.first)
    if nc > _INDEX32_MAX:
        raise Refused('cell index range')
    dt = float(dt)
    if not math.isfinite(dt) or dt<=0:
        raise Refused('invalid duration')
    inc_total,degree = a.cells.inc_total,a.cells.max_degree
    width = 10+6*degree if nc else 0
    slab = 8*degree*width
    pairs,_ = _face_counts(nf,inc_total)
    base = 65536+16*(nf+nc)+512*len(a.walls)
    with _workspace(a.budget,base,'heat-hho-operator') as stack:
        op_lease = stack.enter_context(_ResizableLease(a.budget,category='heat-hho-operator'))
        op_lease.resize(128*nc+32*inc_total+96*pairs+48*nf)
        cap = _positive(capacity,nc)
        kinds = {a.face_ids[j]:boundary_kinds.get(a.face_ids[j],'power') for j in a.walls}
        if boundary_kinds.keys()-kinds.keys() or set(kinds.values())-{'power','temperature'}:
            raise Refused('unknown boundary face or kind')
        mask = np.zeros(nf,bool)
        n_dir = 0
        for j in a.walls:
            fixed = kinds[a.face_ids[j]]=='temperature'
            mask[j] = fixed
            n_dir += fixed
        with _workspace(a.budget,512*nc+512*nf+256*pairs+65536,'heat-hho-condense'):
            top = _topology(a,mask,stack,cancel,op_lease)
        if n_dir:
            stencil_ret = stack.enter_context(_ResizableLease(a.budget,category='heat-hho-operator'))
            with _workspace(a.budget,8*n_dir+65536,'heat-hho-condense') as work:
                sten_work = work.enter_context(_ResizableLease(a.budget,category='heat-hho-condense'))
                stencils = closure.stencils(a,np.flatnonzero(mask),cancel,sten_work,stencil_ret)
        else:
            stencils = {}
        owner = NS(assembly=a,width=width,cap=cap,dt=dt,kinds=kinds,mask=mask,stencils=stencils,top=top,policy=policy)
        owner.solve_bytes = _solve_bytes(owner)
        # Only eliminated modes need local LU, diagonal and pivots.
        op_lease.resize(op_lease.count+12*top.blocks.total_l+8*top.blocks.total_lu)
        with METER.burst(a.budget, 12*top.blocks.total_l+8*top.blocks.total_lu):
            top.blocks.allocate()
        # The whole matrix of one cell, and its kept half where that is read from a file.
        local_stage = 8*width**2 + (0 if not hasattr(a, 'K_store') or a.K_store.is_ram else 8*closure._half_size(width))
        # Row unions are streamed, resident arrays and live mappings pay
        # their own leases. Scatter and projection staging do not overlap.
        stage = max(_FILL_STAGE_BYTES,_S_WINDOW//8)
        scratch = slab+local_stage+stage+64*width**2
        with _workspace(a.budget,scratch,'heat-hho-condense') as work:
            if top.cursor is not None:
                work.callback(top.cursor.close)
            # The solve opens one window on the cell matrices again. This scratch's booking is released before it.
            window = 0 if top.cursor is None else min(a.K_store.window_bytes, 8*a.K_store.shape[0])
            owner.S,owner.d,owner.factors = _factors(top,cap,dt,stack,cancel,a.budget,policy,op_lease,
                                                     owner.solve_bytes+window,scratch)
        _check(cancel)
        try:
            yield owner
        finally:
            vars(owner).clear()


def _load(p,old_energy,source_power,wall_values,cancel):
    a = p.assembly
    old,source = np.asarray(old_energy,float),np.asarray(source_power,float)
    if old.shape!=p.cap.shape or source.shape!=p.cap.shape or wall_values.keys()-p.kinds.keys():
        raise Refused('load shape or wall identity')
    wall = np.zeros(len(p.mask))
    for j in a.walls:
        fid = a.face_ids[j]
        if p.mask[j]:
            try:
                wall[j] = wall_values[fid]
            except KeyError as exc:
                raise Refused(('missing temperature',fid)) from exc
        elif wall_values.get(fid,0.)!=0:
            raise Refused('nonzero outward power needs the existing heat route')
    if not all(np.isfinite(v).all() for v in (old,source,wall)):
        raise Refused('nonfinite load')
    ref = float(old[0]/p.cap[0])
    # Subtract the reference in exact energy units, before the division by dt.
    q = g.mpq
    base,dt = q(ref),q(p.dt)
    off = np.array([float(q(float(e))+dt*q(float(s))-base*q(float(c)))
                    for e,s,c in zip(old,source,p.cap,strict=True)])/p.dt
    wdd,routes = closure.wall_modes(p,wall,old,ref,cancel)
    return NS(ref=ref,off=off,wdd=wdd,routes=routes)


def _rhs(p, job, cancel):
    rhs = np.zeros(p.top.n)
    blocks = p.top.blocks
    loads = []
    for i in range(len(blocks)):
        _check(cancel)
        tpl = blocks.template(i)
        K = blocks.block_K(i, p.top.cursor) if tpl.w_len or tpl.e_len else None
        r = np.zeros(tpl.l_len + tpl.e_len)
        r[:10] = blocks.a_cells.m[i] * job.off[i]
        if tpl.w_len:
            cols = K[np.ix_(tpl.free, tpl.W)]
            cols[0] = -K[10::6][:, tpl.W].sum(axis=0)
            r -= cols @ job.wdd[blocks.fixed_view(i), :, 0].ravel()
        loads.append(r)
        if tpl.e_len:
            l = tpl.l_len
            coupling = K[np.ix_(tpl.E, tpl.L)]
            coupling[:, 0] = -K[:, 10::6][tpl.E].sum(axis=1)
            rhs[blocks.eg_view(i)] += r[l:] - coupling @ _local(blocks.d_view(i), blocks.ff_view(i), r[:l])
        del K
    return rhs, loads


_KRYLOV_RESTART = 40
_V_THRESHOLD = None
_V_WINDOW = 64 << 20
_Z_THRESHOLD = None
_Z_WINDOW = 64 << 20


class _ZStore(BoundedMappedArray):
    """Poll cancellation per raw transfer chunk or mapped window."""

    cancel = None

    def open_window(self, start, stop, *, write=False):
        _check(self.cancel)
        return super().open_window(start, stop, write=write)

    def _transfer(self, start, array, write):
        super()._transfer(start, array, write, _on_chunk=lambda: _check(self.cancel))


def _mode_bytes(ov):
    # Mixed groups share one expanded index across both passes and all iterations.
    return 0 if len(ov.group_faces) == len(ov) else 6*ov.group_faces.nbytes


def _direct_krylov_bytes(n, S, ov):
    # Restart basis plus vectors held by GMRES, preconditioning and residual checks.
    # Residual, denominator, absolute inputs, subtotal/stamps, rebased
    # pointers and a single absolute data window during reference replay.
    extra = 64*n+8*S.step if isinstance(S,_WindowedCSC) else 0
    return 8*(41+40)*n+1048576+extra+_mode_bytes(ov)


def _solve_schur(p,rhs,cancel,basis_info=None):
    if not np.any(rhs):
        return np.zeros_like(rhs),0.
    ov = p.factors.blocks.overlap
    if p.factors.record['route'] == 'l2-sa-fgmres':
        h = p.factors.coarse
        nc = int(p.factors.offsets[-1])
        work = 8*(16*len(rhs)+4*h.total+8*nc+2*h.inner*nc)+1048576
        if h.is_multivec:
            work += 8*(4*h.total+4*nc)
        if isinstance(p.S,_WindowedCSC):
            work += 8*p.S.step
        mode_bytes = _mode_bytes(ov)
        from atlas_tectonics.regional import multigrid3d
        budget = p.assembly.budget
        n, r = len(rhs), _KRYLOV_RESTART
        room = None
        if _Z_THRESHOLD is None or _V_THRESHOLD is None:
            METER.tick(budget)
            room = real_room_bytes(budget)      # one reading for both choices: ram_need counts a Z kept in memory
        z_disk = 8*r*n > effective_threshold(budget, threshold_bytes=_Z_THRESHOLD, room_bytes=room)
        z_width = min(multigrid3d._Z_CHUNK, n) if z_disk else 0
        dense_z = 0 if z_disk else 8*r*n
        ram_v = 8*(r+1)*n
        if _V_THRESHOLD is None:
            ram_need = ram_v + dense_z + 8*r*z_width + work + mode_bytes
            v_disk = ram_need > _available(budget, room)
        else:
            v_disk = ram_v > effective_threshold(budget, threshold_bytes=_V_THRESHOLD, room_bytes=room)
        v_width = 0
        if v_disk:
            try:
                v_width = min(multigrid3d._v_chunk(r, _V_WINDOW), n)
            except ValueError as exc:
                raise Refused(str(exc)) from exc
        basis = (8*n if v_disk else ram_v) + dense_z + 8*r*max(v_width, z_width)
        if basis_info is not None:
            for key, disk in (('v', v_disk), ('z', z_disk)):
                if basis_info[key] != 'disk':
                    basis_info[key] = 'disk' if disk else 'ram'
        with _workspace(budget, basis, 'heat-hho-krylov-basis') as stack:
            def stored(window):
                store = _ZStore(stack, (r*n,), budget=budget, category='heat-hho-krylov-basis',
                                window_bytes=window, threshold_bytes=1)
                store.cancel = cancel
                return store

            z_store = stored(_Z_WINDOW) if z_disk else None
            v_store = stored(_V_WINDOW) if v_disk else None
            with _workspace(budget, work+mode_bytes, 'heat-hho-krylov'):
                return _krylov(p,rhs,cancel,flexible=True,z_store=z_store,v_store=v_store)
    if basis_info is not None:
        basis_info['v'] = 'ram'
    with _workspace(p.assembly.budget,_direct_krylov_bytes(len(rhs),p.S,ov),'heat-hho-krylov'):
        return _krylov(p,rhs,cancel)


def _krylov(p,rhs,cancel,flexible=False,z_store=None,v_store=None):
    S,d,h = p.S,p.d,p.factors
    iterations = 0

    blocks = h.blocks
    ov = blocks.overlap
    m = len(ov)
    offsets = h.offsets
    faces = ov.group_faces
    single = len(faces) == m
    dof_ptr = ov.dof_ptr
    # The compiled passes read the tables as _factors types them; any other layout keeps the per-pair loops.
    tables = (dof_ptr, offsets, blocks.p_ptr, ov.sq_ptr, blocks.P_data, blocks.lu_data, blocks.piv_data, faces)
    kernel = _compiled_precondition
    if kernel is not None and not (m and all(map(_schur_operand, tables)) and faces.dtype in (np.int32, np.int64)
            and [a.dtype for a in tables[:-1]] == [np.int64]*4+[np.float64]*2+[np.int32]):
        kernel = None
    if kernel is not None:
        restrict, prolong = kernel
        work = np.empty(ov.max_dim)
    eg_modes = None if single or kernel is not None else modes(faces)
    uniform = single and offsets[-1] == m
    if uniform:
        bases = blocks.P_data.reshape(m, 6, 1)
        factors = blocks.lu_data.reshape(m, 6, 6).transpose(0, 2, 1)
        pivots = blocks.piv_data.reshape(m, 6)

    def selector(j):
        if single:
            face = faces[j]
        else:
            start, stop = dof_ptr[j], dof_ptr[j+1]
            if stop-start != 6:
                return eg_modes[start:stop]
            face = faces[ov.group_ptr[j]]
        lo = 6*int(face)
        return slice(lo, lo+6)

    def precondition(v):
        if kernel is not None and _compiled_errstate_ok() and _schur_operand(v) and v.dtype == np.float64:
            q = np.empty(offsets[-1])
            for j in range(0, m, _PRECONDITION_CHUNK):
                _check(cancel)
                restrict(j, min(m, j+_PRECONDITION_CHUNK), faces, dof_ptr, offsets, blocks.p_ptr, blocks.P_data, v, q)
            c = L2.correction(h.coarse,q,cancel) if flexible else h.coarse.solve(q)
            z = np.empty_like(v)
            if _schur_operand(c) and c.dtype == np.float64:
                for j in range(0, m, _PRECONDITION_CHUNK):
                    _check(cancel)
                    if prolong(j, min(m, j+_PRECONDITION_CHUNK), faces, dof_ptr, ov.sq_ptr, offsets, blocks.p_ptr,
                               blocks.lu_data, blocks.piv_data, blocks.P_data, v, c, z, work):
                        break
                else:
                    return z
        # Only a nonfinite output reaches here; the per-pair loops then raise NumPy's own warnings and refusals.
        nonlocal eg_modes
        if eg_modes is None and not single:
            eg_modes = modes(faces)
        q = np.empty(offsets[-1])
        for j in range(m):
            if j % 128 == 0:
                _check(cancel)
            P = bases[j] if uniform else blocks.basis(j)
            q[offsets[j]:offsets[j+1]] = P.T @ v[selector(j)]
        c = L2.correction(h.coarse,q,cancel) if flexible else h.coarse.solve(q)
        z = np.empty_like(v)
        for j in range(m):
            if j % 128 == 0:
                _check(cancel)
            sl = selector(j)
            if uniform:
                lu, piv, P = factors[j], pivots[j], bases[j]
            else:
                lu, piv = blocks.factor(j)
                P = blocks.basis(j)
            local = lu_solve((lu,piv), v[sl], overwrite_b=not isinstance(sl, slice), check_finite=False)
            z[sl] = local + P @ c[offsets[j]:offsets[j+1]]
        if not np.isfinite(z).all():
            raise Refused('nonfinite preconditioner')
        return z

    def apply(v):
        product = d*(S@(d*(v if flexible else precondition(v))))
        if not np.isfinite(product).all():
            raise Refused('nonfinite product')
        return product

    def count(value):
        nonlocal iterations
        iterations += 1
        _check(cancel)
        if not np.isfinite(value) or iterations>300:
            raise Refused(('Krylov callback',iterations,float(value)))

    if flexible:
        from atlas_tectonics.regional.multigrid3d import _NonFiniteNormError, fgmres_dr
    else:
        operator = LinearOperator(S.shape,matvec=apply,dtype=np.float64)
    x = np.zeros_like(rhs)
    residual = rhs
    # GMRES stops in scaled coordinates. Only the original equations decide acceptance.
    for step in range(1,5):
        b = d*residual
        scale = float(np.max(np.abs(b)))
        if not scale or not math.isfinite(scale):
            raise Refused('invalid scaled RHS')
        if flexible:
            try:
                dx,info,_ = fgmres_dr(apply,precondition,b,rtol=1.e-8,restart=_KRYLOV_RESTART,deflation=0,
                                      maxiter=300-iterations,callback=count,z_store=z_store,v_store=v_store)
            except _NonFiniteNormError as exc:
                raise Refused(('Krylov norm', str(exc))) from exc
            x += d*dx
        else:
            y,info = gmres(operator,b/scale,restart=40,maxiter=300-iterations,rtol=1.e-8,atol=0.,
                           callback=count,callback_type='legacy')
            x += d*precondition(scale*y)
        bw,residual = schur_back(S,x,rhs)
        if bw<=TOL:
            return x,bw
        if iterations>=300:
            break
    raise Refused(('unscaled Schur',bw,info,iterations,step))


def _original(top, x, loads, cancel):
    residual, denom, rhs = np.zeros((3, len(x)))
    num = den = 0.
    blocks = top.blocks
    for i in range(len(blocks)):
        _check(cancel)
        tpl = blocks.template(i)
        A = _operator(blocks, i, tpl.free, top.cursor)
        l = tpl.l_len
        eg = blocks.eg_view(i)
        r = loads[i]
        ue = x[eg]
        base = r[:l] - A[:l, l:] @ ue
        d_i = blocks.d_view(i)
        ff_i = blocks.ff_view(i)
        ul = _local(d_i, ff_i, base)
        ll = A[:l, :l]
        if ratio(abs(ll @ ul - base).max(), (abs(ll) @ abs(ul) + abs(base)).max()) > TOL:
            raise Refused(("recovered local block", i))
        u = np.concatenate((ul, ue))
        ax, w = A @ u, abs(A) @ abs(u)
        num = max(num, abs(ax[:l] - r[:l]).max())
        den = max(den, (w[:l] + abs(r[:l])).max())
        residual[eg] += ax[l:]
        rhs[eg] += r[l:]
        denom[eg] += w[l:]
    ov = top.overlap
    for j in range(len(ov)):
        if j % 4096 == 0:
            _check(cancel)
        eg = ov.eg_view(j)
        denom[eg] += ov.corr_view(j) @ abs(x[eg])
    bw = float(quotient(max(num, abs(residual - rhs).max(initial=0.)),
                             max(den, (denom + abs(rhs)).max(initial=0.))))
    if not bw <= TOL:
        raise Refused(("original backward error", bw))
    return bw


def local_recover(b,xe,job,i,cancel,K=None):
    if K is None:
        K = b.K
    return _recover(b, xe, job, i, cancel, K, _border(K), b.m, b.cd, b.d, b.ff, b.fixed)


def _scalar_term(cd, mean, off):
    # exact_terms on plain floats: the terms and order of the NumPy form below, which stays the fallback.
    if _compiled_errstate_ok():
        c = -float(cd)
        terms = [*exact_terms(c, float(mean[0, 0])), *exact_terms(c, float(mean[0, 1])), float(off)]
        if all(map(math.isfinite, terms)):
            try:
                h = math.fsum(terms)
                terms.append(-h)
                return h, math.fsum(terms)
            except (OverflowError, ValueError):
                pass
    return dd_rows(*prod(-cd, mean), np.array([off]))[0]


def _recover(b, xe, job, i, cancel, K, border, m, cd, d, ff, fixed):
    c0, r0 = border
    L = b.L
    full = np.zeros((len(K),2))
    full[b.E] = xe
    if len(b.W):
        full[b.W] = job.wdd[fixed].reshape(-1,2)

    HL = K[L]
    HL[:,0] = c0[L]
    HL[0] = r0
    init = -HL@full[:,0]
    init[:10] += m*job.off[i]
    _check(cancel)
    full[L,0] = _local(d,ff,init)
    # A column-only gather would change the layout of the residual product.
    den = HL[np.ix_(np.arange(len(L)),L)]
    del HL
    np.abs(den,out=den)
    den[:10,:10] += cd*np.outer(abs(m),abs(m))
    rows_K = K[b.inner]
    counts = getattr(job, '_action_counts', None)
    y = np.zeros_like(full)
    m_col, scalar = m[:, None], np.empty((1, 2))
    prev_bw=math.inf
    for t in range(13):
        v = centre(full)
        y[b.inner] = action(rows_K,v,_counts=counts and counts['inner'])
        y[0] = anchor(y[10::6])
        mean = action(m[None,:],full[:10],_counts=counts and counts['mean'])
        scalar[0] = _scalar_term(cd, mean, job.off[i])
        mass = action(m_col, scalar)
        res = -y[L]
        res[:10] = dd_rows(res[:10],mass)
        bw = float(quotient(abs(res[:,0]).max(),(den@abs(full[L,0])+abs(init)).max()))
        if bw<=1e-30 or t==12 or (t>=2 and bw>0.5*prev_bw):
            break
        prev_bw=bw
        _check(cancel)
        dx = _local(d,ff,res[:,0])
        full[L,0],full[L,1] = dd_add(full[L,0],full[L,1],dx)
    if not bw<=1e-30: raise Refused(('local_dd_bw',i,bw))
    if len(b.outer):
        y[b.outer] = action(K[b.outer],v,_counts=counts and counts['outer'])
    return full,mean[0],bw,y


def _pair_gate(r,scale_e,dt):
    pair_vec = dt*abs(r[::6,0])
    row_J = dt*scale_e[::6]
    pair_ok = bool(np.all(pair_vec<=np.maximum(PAIR_ABS_J,PAIR_REL*row_J)))
    res_abs = abs(r[:,0])
    zero_scale_bad = bool(np.any((scale_e==0.)&(res_abs!=0.)))
    local_g2_bw = (math.inf if zero_scale_bad else
                   float(np.divide(res_abs,scale_e,out=np.zeros_like(res_abs),where=scale_e>0.).max(initial=0.)))
    return float(pair_vec.max(initial=0.)),pair_ok,float(res_abs.max(initial=0.)),local_g2_bw


def _sweep(p,job,x,cancel):
    sides = np.zeros((2,len(x),2))
    scale_e = np.zeros(len(x))
    actions = np.zeros((2,len(p.mask),2))
    linear = np.empty(len(p.cap))
    local_bw = 0.
    blocks = p.top.blocks
    for i in range(len(blocks)):
        _check(cancel)
        b = blocks.template(i)
        K = blocks.block_K(i, p.top.cursor)
        border = _border(K)
        eg = blocks.eg_view(i)
        cells = blocks.a_cells
        full,mean,bw,y = _recover(b,x[eg],job,i,cancel,K,border,cells.m[i],blocks.cd[i],
                                  blocks.d_view(i),blocks.ff_view(i),blocks.fixed_view(i))
        local_bw = max(local_bw,bw)
        linear[i] = math.fsum([job.ref,*mean])
        side = (~b.first).astype(int)
        pos = b.e_pos
        sides[np.repeat(side[pos],6),eg] = -y[b.E]
        E = K[b.E]
        del K
        E[:,0] = border[0][b.E]
        np.abs(E,out=E)
        scale_e[eg] += E@abs(full[:,0]+full[:,1])
        del E
        actions[side,cells.ids_view(i)] = -y[10::6]
    r = dd_rows(*sides)
    max_pair_J,pair_ok,residual_max,local_g2_bw = _pair_gate(r,scale_e,p.dt)
    return NS(r=r,actions=actions,linear_T=linear,local_dd_bw=local_bw,zero_residual=residual_max==0.,
              max_pair_J=max_pair_J,pair_ok=pair_ok,
              g2_bw=float(quotient(residual_max,scale_e.max(initial=0.))),local_g2_bw=local_g2_bw)


def _transfer(p,actions):
    # Couple the two sides before the single conversion to public joules.
    F = np.zeros(len(p.mask))
    with g.context(precision=288):
        dt = g.mpfr(p.dt)
        def value(pair):
            return g.mpfr(float(pair[0]))+g.mpfr(float(pair[1]))
        for j in p.top.ef:
            F[j] = float(dt*(value(actions[0,j])-value(actions[1,j]))/2)
        for j in p.stencils:
            F[j] = float(dt*value(actions[0,j]))
    if not np.isfinite(F).all():
        raise Refused('nonfinite face energy')
    return F


def _solve_bytes(p):
    nf, nc, n = len(p.mask), len(p.cap), p.top.n
    blocks = p.top.blocks
    loads = 8*(blocks.total_l + 6*len(blocks.faces_data)) + 128*nc + 64
    walls = len(p.stencils)
    support = max((max(len(s.ids), len(s.D), 0 if s.support is None else len(s.support))
                   for s in p.stencils.values() if s is not None), default=0)
    job = 96*nf + (160*walls + 1024 if walls else 128) + 8*nc
    cell = 128*p.width**2 + 65536
    # Loads die before refinement. Krylov storage has its own reservation.
    return job + max(16*nf + 64*nc + 48*support + 65536,  # wall projection
                     loads + 48*n + cell,                # original residual
                     40*nf + 8*nc + 104*n + cell)        # sweep and transfer


@contextmanager
def solve(prepared,old_energy,source_power,wall_values,*,cancel=None):
    """Borrow raw signed joules (out of first owner) and linear temperatures."""
    _check(cancel)
    p = prepared
    with _workspace(p.assembly.budget,p.solve_bytes,'heat-hho-solve') as scratch:
        if p.top.cursor is not None:
            scratch.callback(p.top.cursor.close)
        job = _load(p,old_energy,source_power,wall_values,cancel)
        job._action_counts = {site: dict(compiled_calls=0, fallback_calls=0, status_fallbacks=0)
                              for site in ('inner','mean','outer')}
        rhs,loads = _rhs(p,job,cancel)
        basis_info = dict(v='none', z='none')
        initial,bw = _solve_schur(p,rhs,cancel,basis_info)
        del rhs
        original = _original(p.top,initial,loads,cancel)
        del loads
        x = np.column_stack((initial,np.zeros(p.top.n)))
        del initial
        for k in range(_PAIR_SWEEPS):
            state = _sweep(p,job,x,cancel)
            if (state.pair_ok and state.g2_bw<=TOL and state.local_g2_bw<=TOL
                    and state.local_dd_bw<=1e-18 and (k or state.zero_residual)):
                break
            if k==_PAIR_SWEEPS-1:
                failed = tuple(name for name, ok in (
                    ('pair_ok', state.pair_ok),
                    ('g2_bw', state.g2_bw<=TOL),
                    ('local_g2_bw', state.local_g2_bw<=TOL),
                    ('local_dd_bw', state.local_dd_bw<=1e-18),
                    ('zero_residual', bool(k or state.zero_residual)),
                ) if not ok)
                raise Refused(('pair convergence',state.max_pair_J,state.g2_bw,
                               state.local_g2_bw,state.local_dd_bw,failed))
            r0 = state.r[:,0]  # Preserve the strided input without retaining the actions.
            state = None
            dx,err = _solve_schur(p,r0,cancel,basis_info)
            del r0
            bw = max(bw,err)
            x[:,0],x[:,1] = dd_add(x[:,0],x[:,1],dx)
            del dx
        _check(cancel)
        if p.top.cursor is not None:
            p.top.cursor.close()
        F = _transfer(p,state.actions)
        record = (p.factors.record if p.top.n else
                  dict(route='empty',nc=0,nz=0,pred_nnz=0,policy=p.policy))
        def place(store):
            return 'ram' if store.is_ram else 'disk'

        stores = dict(k=place(p.assembly.K_store) if hasattr(p.assembly, 'K_store') else 'none',
                      idx=place(p.top.idx), values=place(p.S.values) if isinstance(p.S,_WindowedCSC) else 'ram')
        result = NS(F=F,linear_T=state.linear_T,krylov_basis=basis_info,heat_stores=stores,k_used=k,routes=job.routes,
                    direct_coarse_solver=record,actual_lu_nnz=p.factors.actual_lu_nnz if p.top.n else None,
                    _action_route=_ACTION_ROUTE,schur_route=_SCHUR_ROUTE,_action_counts=job._action_counts,
                    local_dd_bw=state.local_dd_bw,max_pair_J=state.max_pair_J,
                    g2_bw=state.g2_bw,schur_back=bw,original_bw=original)
        del state, job, x
        try:
            yield result
        finally:
            vars(result).clear()
