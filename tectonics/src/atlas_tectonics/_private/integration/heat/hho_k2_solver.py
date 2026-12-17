"""Private two-level HHO heat operator. No stock limiting or native issuance here.

Borrow results inside their scopes. Each prepared operator owns one mask,
capacity vector and time step. A new load never changes its factors.
"""
from collections import defaultdict
from contextlib import ExitStack, contextmanager
from io import BytesIO
import math
from tempfile import TemporaryFile
from types import SimpleNamespace as NS

import gmpy2 as g
import numpy as np
from scipy import sparse
from scipy.linalg import cho_factor, cho_solve, eigh, lu_factor, lu_solve
from scipy.sparse.linalg import LinearOperator, gmres, splu

from atlas_shared.execution import process_meter as METER
from atlas_shared.execution.budgets import _ResizableLease, _workspace
from atlas_shared.execution.temp_arrays import BoundedMappedArray, effective_threshold
from . import geometry_inventory, hho_k2_closure as closure
from .hho_k2_closure import Refused
from . import hho_k2_coarse as L2
from .hho_k2_order import region_order
from .low_geometry_kernel import _check

TOL = 1e-11
_TAU = .20
_K_MAX = 12
SPLIT = 134217729.
_MAP_BYTES = None
_S_WINDOW = 64 << 20
_FILL_STAGE_BYTES = _COARSE_STAGE_BYTES = 16 << 20
_K_THRESHOLD = None
_K_WINDOW = 64 << 20
_INDEX32_MAX = np.iinfo(np.int32).max


class _FileCell(NS):
    @property
    def K(self):
        n = self._K_n
        return self._K_store.read_slice(self._K_off, self._K_off+n*n,
                                        max_copy_bytes=8*n*n).reshape(n,n)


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

    def block(self, b):
        n, start = b._K_n, b._K_off
        stop = start+n*n
        if self.window is None or not self.start <= start <= stop <= self.stop:
            self.close()
            count = self.store.window_bytes//8
            if n*n > count:
                return b.K
            # Nearby pairs often revisit an earlier cell in the same window.
            self.start = start - start%count
            if stop > self.start+count:
                return b.K
            self.stop = min(self.start+count, self.store.shape[0])
            self.window = self.store.open_window(self.start, self.stop)
        return self.window.array[start-self.start:stop-self.start].reshape(n,n)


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
def assemble(geometry,conductivity,*,budget,cancel=None):
    """Create one local stiffness store. The caller retains the geometry."""
    _check(cancel)
    nc,nf = len(geometry._cells),_face_count(geometry._incidence)
    width = inc_total = 0
    for cell in geometry._cells:
        degree = len(cell[2])
        width = max(width,10+6*degree)
        inc_total += degree
    pairs,nw = _face_counts(nf,inc_total)
    retained = 2048*nc + 256*pairs + 32*nf + 16*inc_total + 12288*nw
    with _workspace(budget,retained,'heat-hho-blocks') as stack:
        k = _positive(conductivity,nc)
        blocks = stack.enter_context(_ResizableLease(budget,category='heat-hho-blocks'))
        pending = stack.enter_context(ExitStack())
        stream = BytesIO()
        limit = effective_threshold(budget, threshold_bytes=_K_THRESHOLD)

        def append(K):
            nonlocal stream
            start = stream.tell()
            if isinstance(stream, BytesIO):
                end = start+K.nbytes
                if end <= limit and K.nbytes <= budget.available_bytes:
                    blocks.resize(end)
                else:
                    handle = TemporaryFile()
                    pending.callback(handle.close)
                    step = min(_K_WINDOW, 16 << 20)
                    with stream.getbuffer() as buf:
                        for pos in range(0, start, step):
                            _check(cancel)
                            handle.write(buf[pos:pos+step])
                    stream.close()
                    stream = handle
                    blocks.resize(0)
                    _check(cancel)
            stream.write(K.ravel())
            return start//8

        walls_excess = stack.enter_context(_ResizableLease(budget,category='heat-hho-blocks'))
        decode = (geometry_inventory.json_decode_inventory(geometry._encoded,cancel=cancel)[0]
                  if geometry._encoded is not None else 0)
        work = decode + 384*width**2 + 65536 + (512<<10)
        with _workspace(budget,work,'heat-hho-quadrature') as scratch:
            keys = scratch.enter_context(_ResizableLease(budget,category='heat-hho-templates'))
            quad_live = scratch.enter_context(_ResizableLease(budget,category='heat-hho-quadrature'))
            cells,walls,neighbours = closure.build(geometry,k,append,keys,budget,cancel,
                                                   quad_live,walls_excess)
        store = BoundedMappedArray.from_stream(
            stack, stream, stream.tell()//8, budget=budget, category='heat-hho-mapped-window',
            threshold_bytes=limit, window_bytes=_K_WINDOW, readonly=True)
        pending.pop_all()
        blocks.resize(0)
        for i,cell in enumerate(cells):
            _check(cancel)
            n = 10+6*len(cell.ids)
            start = cell.K
            if store.is_ram:
                cell.K = store.ram_view(start, start+n*n).reshape(n,n)
            else:
                del cell.K
                cells[i] = _FileCell(**vars(cell), _K_store=store, _K_off=start, _K_n=n)
        first = np.array([linked[0][0] for linked in geometry._incidence])
        last = np.array([linked[-1][0] for linked in geometry._incidence])
        owner = NS(cells=cells,K_store=store,walls=walls,neighbours=neighbours,first=first,last=last,
                   face_ids=geometry._face_ids,budget=budget,conductivity=k)
        try:
            yield owner
        finally:
            vars(owner).clear()


def modes(ids):
    return (6*ids[:,None]+np.arange(6,dtype=ids.dtype)).ravel()

def _sparse_store(stack, count, dtype, budget):
    limit = effective_threshold(budget, threshold_bytes=_MAP_BYTES)
    size = int(count)*np.dtype(dtype).itemsize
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
        return self.store.read_slice(key.start,key.stop,max_copy_bytes=max(_COARSE_STAGE_BYTES,self.store.window_bytes))


class _WindowedCSC:
    """Canonical square CSC with independently resident row and value stores."""

    def __init__(self, ptr, idx, values):
        self.indptr = ptr
        self.shape = (len(ptr)-1,)*2
        self.nnz = int(ptr[-1])
        self.idx = idx
        self.indices = _IndexSlices(idx)
        self.values = values
        self.step = max(1,min(_S_WINDOW//8,idx.window_bytes//idx.dtype.itemsize,values.window_bytes//8))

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


def _topology(a,mask,stack,cancel):
    ef = np.flatnonzero(a.first!=a.last)
    size = 6*len(ef)
    index = np.full(len(mask),-1,np.int64 if size>_INDEX32_MAX else np.int32)
    # Permute solver coordinates only. _transfer still visits physical faces.
    index[ef[region_order(a,cancel)]] = np.arange(len(ef))
    neighbours = [[] for _ in ef]
    shared = defaultdict(list)
    blocks = []
    cursor = _KCursor(a.K_store) if hasattr(a, 'K_store') and not a.K_store.is_ram else None
    for i,cell in enumerate(a.cells):
        _check(cancel)
        ids = cell.ids
        interior = index[ids]>=0
        block = NS if cursor is None else _FileCell
        storage = (dict(K=cell.K) if cursor is None else
                   dict(_K_store=a.K_store, _K_off=cell._K_off, _K_n=cell._K_n))
        b = block(**storage, ids=ids,m=cell.m,first=a.first[ids]==i,
               W=10+modes(np.flatnonzero(mask[ids])),fixed=ids[mask[ids]],
               E=10+modes(np.flatnonzero(interior)),faces=index[ids[interior]])
        b.eg = modes(b.faces)
        b.L = np.r_[np.arange(10),10+modes(np.flatnonzero(~(interior|mask[ids])))]
        b.free = np.r_[b.L,b.E]
        # The anchor row includes all face constants, prescribed or free.
        b.inner = np.r_[b.L[1:],10+modes(np.flatnonzero(interior|mask[ids]))[::6]]
        b.outer = b.E.reshape(-1,6)[:,1:].ravel()
        blocks.append(b)
        for j in b.faces:
            neighbours[j].append(b.faces)
    for j in ef:
        _check(cancel)
        shared[a.first[j],a.last[j]].append(index[j])
    overlap = []
    ptr = np.zeros(size+1,np.int64)
    for (i,k),faces in shared.items():
        _check(cancel)
        eg = modes(np.asarray(faces,dtype=index.dtype))
        overlap.append((i,k,eg))
        # Parallel faces may name opposite first owners. Size the union
        # without retaining a second copy of every column.
        common = len(eg)+6*len(shared.get((k,i),()))
        ptr[eg+1] = len(blocks[i].eg)+len(blocks[k].eg)-common
    np.cumsum(ptr,out=ptr)
    if size<=_INDEX32_MAX and ptr[-1]<=_INDEX32_MAX:
        ptr = ptr.astype(np.int32)
    idx = _sparse_store(stack,ptr[-1],ptr.dtype,a.budget)
    diagonal = np.empty(size,ptr.dtype)
    with ExitStack() as writing:
        target = _SparseCursor(writing,idx,True)
        with METER.burst(a.budget,idx.nbytes if idx.is_ram else 0):
            for j,parts in enumerate(neighbours):
                _check(cancel)
                ids = modes(np.unique(np.concatenate(parts))).astype(ptr.dtype,copy=False)
                col = 6*j
                diagonal[col:col+6] = ptr[col:col+6]+np.searchsorted(ids,col)+np.arange(6)
                start,stop = int(ptr[col]),int(ptr[col+6])
                if stop-start != 6*len(ids):
                    raise Refused(('row union size',j))
                target.seek(start)
                if stop <= target.stop:
                    target.window.array[start-target.start:stop-target.start].reshape(6,-1)[:] = ids
                else:
                    for pos in ptr[col:col+6]:
                        target.transfer(int(pos),ids)
    return NS(ptr=ptr,cursor=cursor,idx=idx,n=size,overlap=overlap,blocks=blocks,ef=ef,
              diagonal=diagonal,correction=[None]*len(overlap))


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


def _compile_action():
    import numba
    from numba import njit, types

    if numba.config.DISABLE_JIT:
        return None

    # Keep non-overlapping partial sums, smallest first. A negative count
    # returns the whole operation to NumPy and math.fsum, including exceptions.
    @njit(fastmath=False, cache=False)
    def _fsum_add(partials, n, x):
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

    @njit(fastmath=False, cache=False)
    def _fsum_round(partials, n):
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

    @njit(fastmath=False, cache=False)
    def _tail(kh, kl, uh, ul, product):
        return ((kh*uh - product) + kh*ul + kl*uh) + kl*ul

    @njit(nogil=True, fastmath=False, cache=False)
    def _apply(K, u, out):
        rows, width = K.shape
        split = np.empty((width, 4))
        for j in range(width):
            for word in range(2):
                value = u[j, word]
                c = SPLIT * value
                if not math.isfinite(c):
                    return 1
                high = c - (c - value)
                split[j, 2*word] = high
                split[j, 2*word+1] = value - high
        partials = np.empty(128)
        rest = np.empty((3, width))
        for i in range(rows):
            n = 0
            for j in range(width):
                k = K[i, j]
                a = SPLIT * k
                if not math.isfinite(a):
                    return 1
                kh = a - (a - k)
                kl = k - kh
                p = k * u[j, 0]
                n = _fsum_add(partials, n, p)
                if n < 0:
                    return 1
                q = k * u[j, 1]
                rest[0, j] = _tail(kh, kl, split[j, 0], split[j, 1], p)
                rest[1, j] = q
                rest[2, j] = _tail(kh, kl, split[j, 2], split[j, 3], q)
            # Interleaving words can conceal overflow of the first block.
            for block in range(3):
                for j in range(width):
                    n = _fsum_add(partials, n, rest[block, j])
                    if n < 0:
                        return 1
            h = _fsum_round(partials, n)
            n = _fsum_add(partials, n, -h)
            if n < 0:
                return 1
            out[i, 0] = h
            out[i, 1] = _fsum_round(partials, n)
        return 0

    source = types.Array(types.float64, 2, 'C', readonly=True)
    _apply.compile((source, source, types.float64[:, ::1]))
    _apply.disable_compile()
    return _apply


def _compile_schur_acc():
    import numba
    from numba import njit, types

    if numba.config.DISABLE_JIT:
        return None

    @njit(nogil=True, fastmath=False, cache=False)
    def fragment(lo, indptr, indices, data, ax, den, partial, stamp):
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

    @njit(nogil=True, fastmath=False, cache=False)
    def finalize(den,partial,stamp):
        for i in range(len(den)):
            if stamp[i] >= 0:
                total = den[i] + partial[i]
                if not math.isfinite(total):
                    return 1
                den[i] = total
        return 0

    values = types.Array(types.float64, 1, 'C', readonly=True)
    for width in (types.int32, types.int64):
        offsets = types.Array(width, 1, 'C', readonly=True)
        fragment.compile((types.int64, offsets, offsets, values, values, types.float64[::1],
                          types.float64[::1], types.int32[::1]))
    fragment.disable_compile()
    finalize.compile((types.float64[::1],types.float64[::1],types.int32[::1]))
    finalize.disable_compile()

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


_compiled_action, _ACTION_ROUTE = L2._compile_route(_compile_action)
_compiled_schur_acc, _SCHUR_ROUTE = L2._compile_route(_compile_schur_acc)


def action_build_info():
    """Inspect the selected implementation only on diagnostic request."""
    if _compiled_action is None:
        return dict(route=_ACTION_ROUTE, schur_route=_SCHUR_ROUTE)
    import hashlib
    import llvmlite
    import numba
    sig, = _compiled_action.signatures
    asm = _compiled_action.inspect_asm(sig)
    return dict(route=_ACTION_ROUTE, schur_route=_SCHUR_ROUTE,
                numba=numba.__version__, llvmlite=llvmlite.__version__,
                fastmath=False, nogil=True, disk_jit_cache=False, signature=str(sig),
                compiled_assembly_sha256=hashlib.sha256(asm.encode()).hexdigest())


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


def _local(b,rhs):
    d = b.d if rhs.ndim==1 else b.d[:,None]
    return d*lu_solve(b.ff,d*rhs)


def _operator(b,K):
    A = K[np.ix_(b.free,b.free)]
    A[:,0] = b.c0[b.free]
    A[0] = b.r0[b.free]
    A[:10,:10] += b.cd*np.outer(b.m,b.m)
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
    if not (np.all(diag>0) and finite):
        raise Refused('Schur diagonal or entries')
    return S,1/np.sqrt(diag)


def _fill_cells(top,cap,dt,data,scatter,rows_ram,reader,cancel,acc):
    for i,b in enumerate(top.blocks):
        _check(cancel)
        b.cd = cap[i]/dt
        K = b.K if top.cursor is None else top.cursor.block(b)
        b.c0,b.r0 = _border(K)
        A = _operator(b,K)
        del K
        l = len(b.L)
        ll = A[:l,:l]
        diag = ll.diagonal()
        if not np.all(diag>0):
            raise Refused(('local diagonal',i))
        b.d = 1/np.sqrt(diag)
        b.ff = lu_factor(b.d[:,None]*ll*b.d[None,:])
        if not len(b.E):
            continue
        R = A[:l,l:]
        X = _local(b,R)
        err = ratio(abs(ll@X-R).max(axis=0),(abs(ll)@abs(X)+abs(R)).max(axis=0))
        if err.max()>TOL:
            raise Refused(('unscaled local elimination',i,err.max()))
        S = A[l:,l:]-A[l:,:l]@X
        _accumulate_pairs(acc,i,b,S,A[l:,l:],cancel)
        # Scatter columns in cell order. Only the support is symmetric.
        for pos,j in enumerate(b.faces):
            col = 6*int(j)
            start,stop = int(top.ptr[col]),int(top.ptr[col+1])
            if reader is None:
                rows = rows_ram[start:stop]
            else:
                rows = np.empty(stop-start,top.ptr.dtype)
                reader.transfer(start,rows)
            offsets = np.searchsorted(rows,b.eg)
            if scatter is None:
                dst = data[start:top.ptr[col+6]].reshape(6,-1)
                dst[:,offsets] += S[:,6*pos:6*pos+6].T
            else:
                for mode in range(6):
                    scatter.add(int(top.ptr[col+mode]),offsets,S[:,6*pos+mode])


def _accumulate_pairs(acc, i, b, S, face_block, cancel):
    # Free the other incident faces before estimating soft modes on this pair.
    sym = .5*(S+S.T)
    inverse = acc.inverse
    inverse[b.eg] = np.arange(len(b.eg))
    for j in acc.incident[i]:
        _check(cancel)
        p = inverse[acc.groups[j]]
        other = np.ones(len(b.eg), bool)
        other[p] = False
        pp = np.ix_(p,p)
        # The face-face submatrix is unchanged by the border and mass updates.
        # Keep physical first/last order even if traversal reached last first.
        block = face_block[pp]
        prior = acc.top.correction[j]
        if prior is None:
            acc.top.correction[j] = block
        else:
            left,right = (block,prior) if i == acc.top.overlap[j][0] else (prior,block)
            acc.top.correction[j] = abs(left+right)-abs(left)-abs(right)
        acc.raw[j] += S[pp]
        N = sym[pp]
        if other.any():
            oo = sym[np.ix_(other,other)]
            op = sym[np.ix_(other,p)]
            try:
                X = cho_solve(cho_factor(oo),op)
            except (ValueError,np.linalg.LinAlgError):
                try:
                    ff = lu_factor(oo)
                    if np.any(ff[0].diagonal()==0):
                        raise Refused(('singular complement', i, j))
                    X = lu_solve(ff,op)
                except (ValueError,np.linalg.LinAlgError) as err:
                    raise Refused(('local complement', i, j)) from err
            N -= op.T@X
        acc.neumann[j] += N


def _pair_modes(acc,d,cancel,candidate=None):
    start = 0
    packed = []
    for j,eg in enumerate(acc.groups):
        _check(cancel)
        scale = d[eg]
        B,N = acc.raw[j],acc.neumann[j]
        for matrix in (B,N):
            matrix *= scale[:,None]
            matrix *= scale[None,:]
        # Symmetrise only for mode selection. The smoother uses the actual block.
        try:
            lam,V = eigh(.5*(N+N.T),.5*(B+B.T))
        except (ValueError,np.linalg.LinAlgError) as err:
            raise Refused(('coarse_geneo',j)) from err
        acc.neumann[j] = None
        if not np.isfinite(lam).all():
            raise Refused(('spectrum',j))
        k = max(1,int(np.searchsorted(lam,_TAU,side='right')))
        if k>_K_MAX:
            raise Refused(('coarse dimension',j,k))
        P = V[:,:k].copy()
        if not np.isfinite(P).all():
            raise Refused(('basis',j))
        if candidate is not None:
            constant = np.zeros(len(eg))
            constant[::6] = 1./scale[::6]
            candidate[start:start+k] = P.T @ (.5*(B+B.T) @ constant)
            start += k
        lu,piv = lu_factor(B,overwrite_a=True)
        if not np.isfinite(lu).all() or np.any(lu.diagonal()==0):
            raise Refused(('pair_block',j))
        packed.append((eg,lu,piv,P))
    return packed


def _coarse_matrix(S,d,packed,neighbours,offset,heights,nz,cancel):
    # _topology gives every mode of a pair the same sorted union of both cells' modes.
    data = np.empty(nz)
    idx = np.empty(nz,np.int32)
    ptr = np.zeros(offset[-1]+1,np.int32)
    widths = np.diff(np.asarray(offset,dtype=np.int64))
    prefix = np.cumsum(np.asarray(heights,dtype=np.int64)*widths)
    windowed = isinstance(S,_WindowedCSC)
    order = range(len(packed))
    if windowed:
        order = sorted(order,key=lambda j: int(packed[j][0][0]))
    with ExitStack() as reading:
        if windowed:
            indices = _SparseCursor(reading,S.idx)
            values = _SparseCursor(reading,S.values)
        for j in order:
            eg,_,_,P = packed[j]
            _check(cancel)
            col = int(eg[0])
            start,end = map(int,S.indptr[col:col+2])
            if windowed:
                n = end-start
                amount = n*(S.indptr.itemsize+8*len(eg))
                if amount > _COARSE_STAGE_BYTES:
                    raise Refused(('coarse gather exceeds staging',j,amount))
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
            for q in neighbours[j]:
                other,_,_,Q = packed[q]
                sub = slice(pos,pos+Q.shape[1])
                slab[sub] = Q.T @ W[np.searchsorted(rows,other)]
                ids[:,sub] = np.arange(offset[q],offset[q+1])
                pos += Q.shape[1]
            ptr[offset[j]+1:offset[j+1]+1] = cursor+height*np.arange(1,k+1)
    return sparse.csc_matrix((data,idx,ptr),shape=(len(ptr)-1,)*2)


def _factors(top,cap,dt,stack,cancel,budget,policy,op_lease):
    data = _sparse_store(stack,top.ptr[-1],np.float64,budget)
    if data.is_ram:
        with METER.burst(budget,data.nbytes), data.open_window(0,data.shape[0],write=True) as win:
            win.array.fill(0.)
    if not top.n:
        S,d = _fill(top,cap,dt,data,cancel,None)
        return S,d,None
    groups = [item[-1] for item in top.overlap]
    n,m = top.n,len(groups)
    size = 8*sum(len(g)**2 for g in groups)
    op_lease.resize(op_lease.count+size+128*m)
    retained = 2*size+4*n+8*n*_K_MAX+2048*m+65536
    stack.enter_context(budget.reserve(retained,category='heat-hho-twolevel-pairs'))
    # Neumann blocks and the largest local complement or eigensolve.
    width = max(len(b.eg) for b in top.blocks)
    scratch = size+max(16<<20,64*width**2)+16*n+2048*m
    root = L2._root_max_bytes(budget)
    with _workspace(budget,scratch,'heat-hho-pair-build') as pair_work:
        null_lease = pair_work.enter_context(_ResizableLease(budget,category='heat-hho-coarse-bnull'))
        candidate = None
        if root is not None or (policy and policy['force_l2']):
            null_lease.resize(8*min(n,m*_K_MAX))
            candidate = np.empty(null_lease.count//8)
        with METER.burst(budget,retained+scratch):
            incident = [[] for b in top.blocks]
            for j,(left,right,*_) in enumerate(top.overlap):
                incident[left].append(j)
                incident[right].append(j)
            acc = NS(top=top,groups=groups,incident=incident,inverse=np.empty(n,groups[0].dtype),
                     raw=[np.zeros((len(g),len(g)),order='F') for g in groups],
                     neumann=[np.zeros((len(g),len(g))) for g in groups])
            S,d = _fill(top,cap,dt,data,cancel,acc)
            packed = _pair_modes(acc,d,cancel,candidate)
            del acc
        offsets = [0]
        neighbours = []
        for (left,right,*_),(_,_,_,P) in zip(top.overlap,packed,strict=True):
            offsets.append(offsets[-1]+P.shape[1])
            neighbours.append(sorted(set(incident[left]).union(incident[right])))
        nc = offsets[-1]
        heights = [sum(packed[q][3].shape[1] for q in links) for links in neighbours]
        nz = sum(height*block[3].shape[1] for height,block in zip(heights,packed,strict=True))
        if nc>_INDEX32_MAX or nz>_INDEX32_MAX:
            raise Refused(('coarse SuperLU index range',nc,nz))
        pred = max(4*nz,int(2.*1.58*nc**1.39))
        route = L2.select_coarse_route(nc,nz,pred,root,policy)
        direct = route == 'splu'
        if direct:
            del candidate
            null_lease.resize(0)
        else:
            candidate.resize(nc,refcheck=False)
            null_lease.resize(8*nc)
        amount = 96*nz+1024*nc if direct else L2._bytes(nc,nz)
        matrix_lease = stack.enter_context(_ResizableLease(budget,category='heat-hho-twolevel-coarse'))
        matrix_lease.resize(amount)
        with _workspace(budget,32*nz,'heat-hho-coarse-work'), METER.burst(budget,amount+32*nz):
            C = _coarse_matrix(S,d,packed,neighbours,offsets,heights,nz,cancel)
            if not np.isfinite(C.data).all():
                raise Refused('coarse product')
            _check(cancel)
            if direct:
                try:
                    coarse = splu(C,permc_spec='MMD_AT_PLUS_A',diag_pivot_thresh=.001,
                                  options=dict(SymmetricMode=True))
                except RuntimeError as err:
                    raise Refused('coarse factor') from err
                extra = 24*(int(coarse.nnz)-4*nz)
                if extra>0:
                    matrix_lease.resize(amount+extra)
                del C
        if not direct:
            inputs = [candidate,C]
            del candidate,C
            coarse = L2.build(inputs,offsets,policy,budget,stack,cancel,matrix_lease,null_lease)
    record = dict(route=route,nc=nc,nz=nz,pred_nnz=pred,policy=policy)
    if not direct:
        record.update(n_pairs=coarse.n_pairs,is_multivec=coarse.is_multivec,effective_inner=coarse.inner)
    return S,d,NS(blocks=packed,offsets=offsets,coarse=coarse,record=record,
                  actual_lu_nnz=int(coarse.nnz) if direct else None)


@contextmanager
def prepare(assembled,capacity,dt,boundary_kinds,*,cancel=None,coarse_policy=None):
    """boundary_kinds maps exposed face IDs to temperature or power."""
    _check(cancel)
    policy = L2.direct_coarse_policy(**(coarse_policy if coarse_policy is not None else {}))
    a = assembled
    nc,nf = len(a.cells),_face_count(a.first)
    dt = float(dt)
    if not math.isfinite(dt) or dt<=0:
        raise Refused('invalid duration')
    inc_total = slab = width = 0
    for b in a.cells:
        degree = len(b.ids)
        inc_total += degree
        n = 10+6*degree
        width = max(width,n)
        slab = max(slab,8*degree*n)
    pairs,_ = _face_counts(nf,inc_total)
    base = 65536+16*(nf+nc)+512*len(a.walls)
    with _workspace(a.budget,base,'heat-hho-operator') as stack:
        op_lease = stack.enter_context(_ResizableLease(a.budget,category='heat-hho-operator'))
        op_lease.resize(2816*nc+160*inc_total+448*pairs+80*nf+16*(10*nc+6*inc_total))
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
        with _workspace(a.budget,512*nc+1536*nf+65536,'heat-hho-condense'):
            top = _topology(a,mask,stack,cancel)
        # Only eliminated modes need local LU, diagonal and pivots.
        lengths = (len(b.L) for b in top.blocks)
        op_lease.resize(op_lease.count+sum(8*k*k+12*k for k in lengths))
        local_stage = 0 if not hasattr(a, 'K_store') or a.K_store.is_ram else 8*width**2
        # Row unions are streamed, resident arrays and live mappings pay
        # their own leases. Scatter and projection staging do not overlap.
        stage = max(_FILL_STAGE_BYTES,_COARSE_STAGE_BYTES,_S_WINDOW//8)
        scratch = 256*nf+slab+local_stage+stage+64*width**2
        with _workspace(a.budget,scratch,'heat-hho-condense') as work:
            if top.cursor is not None:
                work.callback(top.cursor.close)
            S,d,factors = _factors(top,cap,dt,stack,cancel,a.budget,policy,op_lease)
        if n_dir:
            stencil_ret = stack.enter_context(_ResizableLease(a.budget,category='heat-hho-operator'))
            stencil_ret.resize(4096*(nf+nc))
            with _workspace(a.budget,32768*nf+65536,'heat-hho-condense'):
                stencils = closure.stencils(a,np.flatnonzero(mask),cancel)
        else:
            stencils = {}
        _check(cancel)
        owner = NS(assembly=a,cap=cap,dt=dt,kinds=kinds,mask=mask,stencils=stencils,
                   top=top,S=S,d=d,factors=factors,policy=policy)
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


def _rhs(p,job,cancel):
    rhs = np.zeros(p.top.n)
    loads = []
    for i,b in enumerate(p.top.blocks):
        _check(cancel)
        K = (b.K if p.top.cursor is None else p.top.cursor.block(b)) if len(b.W) or len(b.E) else None
        r = np.zeros(len(b.free))
        r[:10] = b.m*job.off[i]
        if len(b.W):
            cols = K[np.ix_(b.free,b.W)]
            cols[0] = -K[10::6][:,b.W].sum(axis=0)
            r -= cols@job.wdd[b.fixed,:,0].ravel()
        loads.append(r)
        if len(b.E):
            l = len(b.L)
            coupling = K[np.ix_(b.E,b.L)]
            coupling[:,0] = -K[:,10::6][b.E].sum(axis=1)
            rhs[b.eg] += r[l:]-coupling@_local(b,r[:l])
        del K
    return rhs,loads


def _solve_schur(p,rhs,cancel):
    if not np.any(rhs):
        return np.zeros_like(rhs),0.
    # Restart basis plus vectors held by GMRES, preconditioning and residual checks.
    # Residual, denominator, absolute inputs, subtotal/stamps, rebased
    # pointers and a single absolute data window during reference replay.
    extra = 64*len(rhs)+8*p.S.step if isinstance(p.S,_WindowedCSC) else 0
    if p.factors.record['route'] == 'l2-sa-fgmres':
        h = p.factors.coarse
        nc = p.factors.offsets[-1]
        work = 8*(16*len(rhs)+4*h.total+8*nc+2*h.inner*nc)+1048576
        if h.is_multivec:
            work += 8*(4*h.total+4*nc)
        if isinstance(p.S,_WindowedCSC):
            work += 8*p.S.step
        with _workspace(p.assembly.budget,8*81*len(rhs),'heat-hho-krylov-basis'):
            with _workspace(p.assembly.budget,work,'heat-hho-krylov'):
                return _krylov(p,rhs,cancel,flexible=True)
    with _workspace(p.assembly.budget,8*(41+40)*len(rhs)+1048576+extra,'heat-hho-krylov'):
        return _krylov(p,rhs,cancel)


def _krylov(p,rhs,cancel,flexible=False):
    S,d,h = p.S,p.d,p.factors
    iterations = 0

    def precondition(v):
        q = np.empty(h.offsets[-1])
        for j,(eg,_,_,P) in enumerate(h.blocks):
            if j%128==0:
                _check(cancel)
            q[h.offsets[j]:h.offsets[j+1]] = P.T@v[eg]
        c = L2.correction(h.coarse,q,cancel) if flexible else h.coarse.solve(q)
        z = np.empty_like(v)
        for j,(eg,lu,piv,P) in enumerate(h.blocks):
            if j%128==0:
                _check(cancel)
            local = lu_solve((lu,piv),v[eg],overwrite_b=True,check_finite=False)
            z[eg] = local + P@c[h.offsets[j]:h.offsets[j+1]]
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
        from atlas_tectonics.regional.multigrid3d import fgmres_dr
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
            dx,info,_ = fgmres_dr(apply,precondition,b,rtol=1.e-8,restart=40,deflation=0,
                                  maxiter=300-iterations,callback=count)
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


def _original(top,x,loads,cancel):
    """Unscaled residual before refinement, including shared block cancellation."""
    residual,denom,rhs = np.zeros((3,len(x)))
    num = den = 0.
    for i,(b,r) in enumerate(zip(top.blocks,loads,strict=True)):
        _check(cancel)
        A = _operator(b,b.K if top.cursor is None else top.cursor.block(b))
        l = len(b.L)
        ue = x[b.eg]
        base = r[:l]-A[:l,l:]@ue
        ul = _local(b,base)
        ll = A[:l,:l]
        if ratio(abs(ll@ul-base).max(),(abs(ll)@abs(ul)+abs(base)).max())>TOL:
            raise Refused(('recovered local block',i))
        u = np.concatenate((ul,ue))
        ax,w = A@u,abs(A)@abs(u)
        num = max(num,abs(ax[:l]-r[:l]).max())
        den = max(den,(w[:l]+abs(r[:l])).max())
        residual[b.eg] += ax[l:]
        rhs[b.eg] += r[l:]
        denom[b.eg] += w[l:]
    for (_,_,eg),correction in zip(top.overlap,top.correction,strict=True):
        denom[eg] += correction@abs(x[eg])
    bw = float(quotient(max(num,abs(residual-rhs).max(initial=0.)),
                        max(den,(denom+abs(rhs)).max(initial=0.))))
    if not bw<=TOL:
        raise Refused(('original backward error',bw))
    return bw


def local_recover(b,xe,job,i,cancel,K=None):
    if K is None:
        K = b.K
    L = b.L
    full = np.zeros((len(K),2))
    full[b.E] = xe
    if len(b.W):
        full[b.W] = job.wdd[b.fixed].reshape(-1,2)

    HL = K[L]
    HL[:,0] = b.c0[L]
    HL[0] = b.r0
    init = -HL@full[:,0]
    init[:10] += b.m*job.off[i]
    _check(cancel)
    full[L,0] = _local(b,init)
    # A column-only gather would change the layout of the residual product.
    den = HL[np.ix_(np.arange(len(L)),L)]
    del HL
    np.abs(den,out=den)
    den[:10,:10] += b.cd*np.outer(abs(b.m),abs(b.m))
    rows_K = K[b.inner]
    counts = getattr(job, '_action_counts', None)
    y = np.zeros_like(full)
    prev_bw=math.inf
    for t in range(13):
        v = centre(full)
        y[b.inner] = action(rows_K,v,_counts=counts and counts['inner'])
        y[0] = anchor(y[10::6])
        mean = action(b.m[None,:],full[:10],_counts=counts and counts['mean'])
        scalar = dd_rows(*prod(-b.cd,mean),np.array([job.off[i]]))
        mass = dd_rows(*prod(b.m,scalar))
        res = -y[L]
        res[:10] = dd_rows(res[:10],mass)
        bw = float(quotient(abs(res[:,0]).max(),(den@abs(full[L,0])+abs(init)).max()))
        if bw<=1e-30 or t==12 or (t>=2 and bw>0.5*prev_bw):
            break
        prev_bw=bw
        _check(cancel)
        dx = _local(b,res[:,0])
        full[L,0],full[L,1] = dd_add(full[L,0],full[L,1],dx)
    if not bw<=1e-30: raise Refused(('local_dd_bw',i,bw))
    if len(b.outer):
        y[b.outer] = action(K[b.outer],v,_counts=counts and counts['outer'])
    return full,mean[0],bw,y


def _sweep(p,job,x,cancel):
    sides = np.zeros((2,len(x),2))
    scale_e = np.zeros(len(x))
    actions = np.zeros((2,len(p.mask),2))
    linear = np.empty(len(p.cap))
    local_bw = 0.
    for i,b in enumerate(p.top.blocks):
        K = b.K if p.top.cursor is None else p.top.cursor.block(b)
        full,mean,bw,y = local_recover(b,x[b.eg],job,i,cancel,K)
        local_bw = max(local_bw,bw)
        linear[i] = math.fsum([job.ref,*mean])
        side = (~b.first).astype(int)
        pos = (b.E[::6]-10)//6
        sides[np.repeat(side[pos],6),b.eg] = -y[b.E]
        E = K[b.E]
        del K
        E[:,0] = b.c0[b.E]
        np.abs(E,out=E)
        scale_e[b.eg] += E@abs(full[:,0]+full[:,1])
        del E
        actions[side,b.ids] = -y[10::6]
    r = dd_rows(*sides)
    pair = p.dt*abs(r[::6,0]).max(initial=0.)
    bw = quotient(abs(r[:,0]).max(initial=0.),scale_e.max(initial=0.))
    return NS(r=r,actions=actions,linear_T=linear,local_dd_bw=local_bw,
              max_pair_J=float(pair),g2_bw=float(bw))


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


@contextmanager
def solve(prepared,old_energy,source_power,wall_values,*,cancel=None):
    """Borrow raw signed joules (out of first owner) and linear temperatures."""
    _check(cancel)
    p = prepared
    width = max(10+6*len(b.ids) for b in p.top.blocks)
    work = 2048*len(p.mask)+128*width**2+128*p.top.n
    with _workspace(p.assembly.budget,work,'heat-hho-solve') as scratch:
        if p.top.cursor is not None:
            scratch.callback(p.top.cursor.close)
        job = _load(p,old_energy,source_power,wall_values,cancel)
        job._action_counts = {site: dict(compiled_calls=0, fallback_calls=0, status_fallbacks=0)
                              for site in ('inner','mean','outer')}
        rhs,loads = _rhs(p,job,cancel)
        initial,bw = _solve_schur(p,rhs,cancel)
        original = _original(p.top,initial,loads,cancel)
        x = np.column_stack((initial,np.zeros(p.top.n)))
        for k in range(5):
            state = _sweep(p,job,x,cancel)
            if k and state.max_pair_J<=1e-14 and state.g2_bw<=TOL and state.local_dd_bw<=1e-18:
                break
            if k==4:
                raise Refused(('pair convergence',state.max_pair_J,state.g2_bw))
            dx,err = _solve_schur(p,state.r[:,0],cancel)
            bw = max(bw,err)
            x[:,0],x[:,1] = dd_add(x[:,0],x[:,1],dx)
        _check(cancel)
        if p.top.cursor is not None:
            p.top.cursor.close()
        F = _transfer(p,state.actions)
        record = (p.factors.record if p.top.n else
                  dict(route='empty',nc=0,nz=0,pred_nnz=0,policy=p.policy))
        result = NS(F=F,linear_T=state.linear_T,k_used=k,routes=job.routes,
                    direct_coarse_solver=record,actual_lu_nnz=p.factors.actual_lu_nnz if p.top.n else None,
                    _action_route=_ACTION_ROUTE,schur_route=_SCHUR_ROUTE,_action_counts=job._action_counts,
                    local_dd_bw=state.local_dd_bw,max_pair_J=state.max_pair_J,
                    g2_bw=state.g2_bw,schur_back=bw,original_bw=original)
        try:
            yield result
        finally:
            vars(result).clear()
