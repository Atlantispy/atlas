"""Private direct HHO heat operator. No stock limiting or native issuance here.

Borrow results inside their scopes. Each prepared operator owns one mask,
capacity vector and time step. A new load never changes its factors.
"""
from collections import defaultdict
from concurrent.futures import CancelledError
from contextlib import contextmanager
import math
from tempfile import TemporaryFile
from types import SimpleNamespace as NS

import gmpy2 as g
import numpy as np
from scipy import sparse
from scipy.linalg import lu_factor, lu_solve
from scipy.sparse.linalg import splu

from atlas_shared.execution import process_meter as METER
from atlas_shared.execution.budgets import MemoryLimitError, _workspace
from . import geometry_inventory, hho_k2_closure as closure
from .hho_k2_closure import Refused
from .hho_k2_order import region_order
from .low_geometry_kernel import _check

TOL = 1e-11
SPLIT = 134217729.


def _array(stack,n,dtype=float):
    if n*np.dtype(dtype).itemsize < 1<<24:
        return np.empty(n,dtype)
    handle = stack.enter_context(TemporaryFile())
    mm = np.memmap(handle,dtype=dtype,mode='w+',shape=(n,))
    stack.callback(mm._mmap.close)
    return mm


def _positive(values,n):
    a = np.broadcast_to(np.asarray(values,float),(n,)).copy()
    if not (np.all(a>0) and np.isfinite(a).all()):
        raise Refused('nonpositive or nonfinite coefficient')
    a.flags.writeable = False
    return a


@contextmanager
def assemble(geometry,conductivity,*,budget,cancel=None):
    """Create one local stiffness store. The caller retains the geometry."""
    _check(cancel)
    nc,nf = len(geometry._cells),len(geometry._incidence)
    size = sum((10+6*len(cell[2]))**2 for cell in geometry._cells)
    # Account mapped arrays at logical size. Quadrature objects are transient.
    retained = 8*size + 4096*nc + 12288*nf
    with _workspace(budget,retained,'heat-hho-blocks') as stack:
        k = _positive(conductivity,nc)
        storage = _array(stack,size)
        width = max(10+6*len(cell[2]) for cell in geometry._cells)
        decode = (geometry_inventory.json_decode_inventory(geometry._encoded,cancel=cancel)[0]
                  if geometry._encoded is not None else 0)
        work = decode + 65536*nf + 384*width**2
        with _workspace(budget,work,'heat-hho-quadrature'):
            cells,walls,neighbours = closure.build(geometry,k,storage,cancel)
        first = np.array([linked[0][0] for linked in geometry._incidence])
        last = np.array([linked[-1][0] for linked in geometry._incidence])
        owner = NS(cells=cells,walls=walls,neighbours=neighbours,first=first,last=last,
                   face_ids=geometry._face_ids,budget=budget,conductivity=k)
        try:
            yield owner
        finally:
            vars(owner).clear()


def modes(ids):
    return (6*ids[:,None]+np.arange(6,dtype=np.int32)).ravel()

def _topology(a,mask,stack,cancel):
    ef = np.flatnonzero(a.first!=a.last)
    index = np.full(len(mask),-1,np.int32)
    # Permute solver coordinates only. _transfer still visits physical faces.
    index[ef[region_order(a,cancel)]] = np.arange(len(ef))
    neighbours = [[] for _ in ef]
    shared = defaultdict(list)
    blocks = []
    for i,cell in enumerate(a.cells):
        _check(cancel)
        ids = cell.ids
        interior = index[ids]>=0
        b = NS(ids=ids,K=cell.K,m=cell.m,first=a.first[ids]==i,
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
    for (i,k),faces in shared.items():
        _check(cancel)
        rows = []
        for cell in (i,k):
            b = blocks[cell]
            pos = {j:n for n,j in enumerate(b.faces)}
            rows.append(b.E[modes(np.array([pos[j] for j in faces]))])
        overlap.append((i,k,*rows,modes(np.array(faces))))
    # Symmetric support only. Numeric entries may be unsymmetric.
    columns = []
    for parts in neighbours:
        _check(cancel)
        columns.append(modes(np.unique(np.concatenate(parts))))
    size = 6*len(ef)
    ptr = np.zeros(size+1,np.int64)
    np.cumsum(np.repeat([len(ids) for ids in columns],6),out=ptr[1:])
    if ptr[-1]>np.iinfo(np.int32).max:
        raise Refused('SuperLU index range')
    ptr = ptr.astype(np.int32)
    idx = _array(stack,int(ptr[-1]),np.int32)
    # First writes bring mapped pages into the metered working set.
    with METER.burst(a.budget,idx.nbytes):
        for j,ids in enumerate(columns):
            _check(cancel)
            idx[ptr[6*j]:ptr[6*j+6]].reshape(6,-1)[:] = ids
    return NS(ptr=ptr,idx=idx,n=size,overlap=overlap,blocks=blocks,ef=ef)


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


try:
    _compiled_action = _compile_action()
except (CancelledError, MemoryLimitError, MemoryError, Refused):
    raise
except Exception as error:
    _compiled_action = None
    _ACTION_ROUTE = 'reference:' + type(error).__name__
else:
    _ACTION_ROUTE = 'compiled:numba' if _compiled_action is not None else 'reference:disabled'


def action_build_info():
    """Inspect the selected implementation only on diagnostic request."""
    if _compiled_action is None:
        return dict(route=_ACTION_ROUTE)
    import hashlib
    import llvmlite
    import numba
    sig, = _compiled_action.signatures
    asm = _compiled_action.inspect_asm(sig)
    return dict(route=_ACTION_ROUTE, numba=numba.__version__, llvmlite=llvmlite.__version__,
                fastmath=False, nogil=True, disk_jit_cache=False, signature=str(sig),
                compiled_assembly_sha256=hashlib.sha256(asm.encode()).hexdigest())


def _action_operand(a):
    return (type(a) in (np.ndarray, np.memmap) and a.ndim == 2 and
            a.dtype == np.float64 and a.flags.c_contiguous and a.flags.aligned)


def action(K, u, *extra, _counts=None):
    if (_compiled_action is not None and not extra and _action_operand(K) and
            _action_operand(u) and u.shape == (K.shape[1], 2)):
        err = np.geterr()
        modes = ('ignore', 'warn', 'raise')
        if err['under'] == 'ignore' and err['over'] in modes and err['invalid'] in modes:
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


def projected64(K):
    # Only for the preconditioner, denominator and binary64 comparison.
    H = K.copy()
    H[:,0] = -K[:,10::6].sum(axis=1)
    H[0] = -H[10::6].sum(axis=0)
    return H


def centre(full):
    v = full.copy()
    v[0] = 0.
    v[10::6] = dd_rows(full[10::6],np.broadcast_to(-full[0],full[10::6].shape))
    return v


def anchor(means):
    return dd_rows(-means.reshape(1,-1))[0]


def schur_back(S,x,b):
    den = abs(b)
    ax = abs(x)
    for j in range(0,len(x),512):
        sl = slice(j,j+512)
        den += abs(S[:,sl])@ax[sl]
    residual = b-S@x
    return float(quotient(abs(residual).max(),den.max()))


def scale(S,d):
    # In place, B = D S D.
    for j in range(0,len(d),512):
        end = min(j+512,len(d))
        sl = slice(S.indptr[j],S.indptr[end])
        S.data[sl] *= d[S.indices[sl]]
        S.data[sl] *= np.repeat(d[j:end],np.diff(S.indptr[j:end+1]))


def _local(b,rhs):
    d = b.d if rhs.ndim==1 else b.d[:,None]
    return d*lu_solve(b.ff,d*rhs)


def _operator(b):
    H = projected64(b.K)
    A = H[np.ix_(b.free,b.free)]
    A[:10,:10] += b.cd*np.outer(b.m,b.m)
    return A


def _fill(top,cap,dt,stack,cancel,budget):
    data = _array(stack,len(top.idx))
    with METER.burst(budget,data.nbytes):
        data.fill(0.)
    for i,b in enumerate(top.blocks):
        _check(cancel)
        b.cd = cap[i]/dt
        A = _operator(b)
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
        # Each cell contributes independently, including parallel faces.
        for pos,j in enumerate(b.faces):
            row = 6*j
            cols = top.idx[top.ptr[row]:top.ptr[row+1]]
            dst = data[top.ptr[row]:top.ptr[row+6]].reshape(6,-1)
            dst[:,np.searchsorted(cols,b.eg)] += S[6*pos:6*pos+6]
    csr = sparse.csr_matrix((data,top.idx,top.ptr),shape=(top.n,top.n))
    # Each block row uses the sorted union of its neighbours' modes.
    csr.has_sorted_indices = csr.has_canonical_format = True
    # Use identical sorted support for S and its scaled factor input.
    values = _array(stack,len(data))
    # The temporary CSC and its mapped values coexist until the copy completes.
    with METER.burst(budget,20*len(top.idx)+4*top.n+4096):
        csc = csr.tocsc()
        values[:] = csc.data
        del csc
    S = sparse.csc_matrix((values,top.idx,top.ptr),shape=csr.shape)
    S.has_sorted_indices = S.has_canonical_format = True
    diag = S.diagonal()
    if not (np.all(diag>0) and np.isfinite(S.data).all()):
        raise Refused('Schur diagonal or entries')
    return S,1/np.sqrt(diag),data


def _direct(S,d,data):
    data[:] = S.data
    B = sparse.csc_matrix((data,S.indices,S.indptr),shape=S.shape,copy=False)
    B.has_sorted_indices = B.has_canonical_format = True
    scale(B,d)
    return splu(B,permc_spec='NATURAL',diag_pivot_thresh=.001,
                options=dict(SymmetricMode=True))


@contextmanager
def prepare(assembled,capacity,dt,boundary_kinds,*,cancel=None):
    """boundary_kinds maps exposed face IDs to temperature or power."""
    _check(cancel)
    a = assembled
    nc,nf = len(a.cells),len(a.first)
    dt = float(dt)
    if not math.isfinite(dt) or dt<=0:
        raise Refused('invalid duration')
    # Account sparse support before building it. Sum of local squares
    # bounds its union. Parallel faces share entries in the actual matrix.
    entries = sum((6*int(np.count_nonzero(a.first[b.ids]!=a.last[b.ids])))**2 for b in a.cells)
    local = sum(len(b.K)**2 for b in a.cells)
    retained = 4096*(nf+nc) + 20*int(entries) + 8*local
    with _workspace(a.budget,retained,'heat-hho-operator') as stack:
        cap = _positive(capacity,nc)
        kinds = {a.face_ids[j]:boundary_kinds.get(a.face_ids[j],'power') for j in a.walls}
        if boundary_kinds.keys()-kinds.keys() or set(kinds.values())-{'power','temperature'}:
            raise Refused('unknown boundary face or kind')
        mask = np.zeros(nf,bool)
        for j in a.walls:
            mask[j] = kinds[a.face_ids[j]]=='temperature'
        with _workspace(a.budget,16*int(entries)+32768*nf,'heat-hho-condense'):
            top = _topology(a,mask,stack,cancel)
            S,d,data = _fill(top,cap,dt,stack,cancel,a.budget)
            stencils = closure.stencils(a,np.flatnonzero(mask),cancel)
        _check(cancel)
        lu = None
        if top.n:
            # Prospective allowance for direct fill and its temporary workspace.
            # Fill is graph dependent. Native peak protection remains external.
            factor_bytes = 96*int(S.nnz)+1024*top.n
            stack.enter_context(a.budget.reserve(int(factor_bytes),category='heat-hho-direct'))
            transient = 32*int(S.nnz)
            with METER.burst(a.budget,int(factor_bytes)+transient) if METER.active(a.budget) else _workspace(
                    a.budget,transient,'heat-hho-factor-work'):
                lu = _direct(S,d,data)
            # Same retained fill price as multigrid3d._native_factor_bytes.
            # The advance already covers four entries per input and row costs.
            # Accessing either exported factor would allocate both CSC copies.
            extra = 24*(int(lu.nnz)-4*int(S.nnz))
            if extra>0:
                stack.enter_context(a.budget.reserve(extra,category='heat-hho-direct'))
        _check(cancel)
        owner = NS(assembly=a,cap=cap,dt=dt,kinds=kinds,mask=mask,stencils=stencils,
                   top=top,S=S,d=d,lu=lu)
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
        r = np.zeros(len(b.free))
        r[:10] = b.m*job.off[i]
        if len(b.W):
            cols = b.K[np.ix_(b.free,b.W)]
            cols[0] = -b.K[10::6][:,b.W].sum(axis=0)
            r -= cols@job.wdd[b.fixed,:,0].ravel()
        loads.append(r)
        if len(b.E):
            l = len(b.L)
            coupling = b.K[np.ix_(b.E,b.L)]
            coupling[:,0] = -b.K[:,10::6][b.E].sum(axis=1)
            rhs[b.eg] += r[l:]-coupling@_local(b,r[:l])
    return rhs,loads


def _solve_schur(p,rhs):
    if not len(rhs):
        return rhs,0.
    x = p.d*p.lu.solve(p.d*rhs)
    bw = schur_back(p.S,x,rhs)
    if not bw<=TOL:
        raise Refused(('Schur backward error',bw))
    return x,bw


def _original(top,x,loads,cancel):
    """Unscaled residual before refinement, including shared block cancellation."""
    residual,denom,rhs = np.zeros((3,len(x)))
    num = den = 0.
    for i,(b,r) in enumerate(zip(top.blocks,loads,strict=True)):
        _check(cancel)
        A = _operator(b)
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
    for i,j,pi,pj,eg in top.overlap:
        left = top.blocks[i].K[np.ix_(pi,pi)]
        right = top.blocks[j].K[np.ix_(pj,pj)]
        denom[eg] += (abs(left+right)-abs(left)-abs(right))@abs(x[eg])
    bw = float(quotient(max(num,abs(residual-rhs).max(initial=0.)),
                        max(den,(denom+abs(rhs)).max(initial=0.))))
    if not bw<=TOL:
        raise Refused(('original backward error',bw))
    return bw


def local_recover(b,H,xe,job,i,cancel):
    K = b.K
    L = b.L
    full = np.zeros((len(K),2))
    full[b.E] = xe
    if len(b.W):
        full[b.W] = job.wdd[b.fixed].reshape(-1,2)

    init = -H[L]@full[:,0]
    init[:10] += b.m*job.off[i]
    _check(cancel)
    full[L,0] = _local(b,init)
    den = abs(H[np.ix_(L,L)])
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
        H = projected64(b.K)
        full,mean,bw,y = local_recover(b,H,x[b.eg],job,i,cancel)
        local_bw = max(local_bw,bw)
        linear[i] = math.fsum([job.ref,*mean])
        side = (~b.first).astype(int)
        pos = (b.E[::6]-10)//6
        sides[np.repeat(side[pos],6),b.eg] = -y[b.E]
        scale_e[b.eg] += abs(H[b.E])@abs(full[:,0]+full[:,1])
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
    width = max(len(b.K) for b in p.top.blocks)
    work = 2048*len(p.mask)+128*width**2+128*p.top.n
    with _workspace(p.assembly.budget,work,'heat-hho-solve'):
        job = _load(p,old_energy,source_power,wall_values,cancel)
        job._action_counts = {site: dict(compiled_calls=0, fallback_calls=0, status_fallbacks=0)
                              for site in ('inner','mean','outer')}
        rhs,loads = _rhs(p,job,cancel)
        initial,bw = _solve_schur(p,rhs)
        original = _original(p.top,initial,loads,cancel)
        x = np.column_stack((initial,np.zeros(p.top.n)))
        for k in range(5):
            state = _sweep(p,job,x,cancel)
            if k and state.max_pair_J<=1e-14 and state.g2_bw<=TOL and state.local_dd_bw<=1e-18:
                break
            if k==4:
                raise Refused(('pair convergence',state.max_pair_J,state.g2_bw))
            dx,err = _solve_schur(p,state.r[:,0])
            bw = max(bw,err)
            x[:,0],x[:,1] = dd_add(x[:,0],x[:,1],dx)
        _check(cancel)
        F = _transfer(p,state.actions)
        result = NS(F=F,linear_T=state.linear_T,k_used=k,routes=job.routes,
                    _action_route=_ACTION_ROUTE,_action_counts=job._action_counts,
                    local_dd_bw=state.local_dd_bw,max_pair_J=state.max_pair_J,
                    g2_bw=state.g2_bw,schur_back=bw,original_bw=original)
        try:
            yield result
        finally:
            vars(result).clear()
