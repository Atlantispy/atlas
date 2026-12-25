"""Pair-aware algebraic coarse correction for the direct HHO operator."""
import math
from concurrent.futures import CancelledError
from functools import cache
from types import SimpleNamespace as NS

import numpy as np
from scipy import sparse
from scipy.linalg import cho_factor, cho_solve, eigh, lu_factor, lu_solve
from scipy.sparse import _sparsetools
from scipy.sparse.linalg import splu

from atlas_shared.execution import process_meter as METER
from atlas_shared.execution.budgets import MemoryLimitError, _ResizableLease, _workspace
from atlas_tectonics.regional.multigrid3d import _native_factor_bytes
from .hho_k2_closure import Refused
from .low_geometry_kernel import _check

_INT32_MAX = int(np.iinfo(np.int32).max)
_LIMIT = _INT32_MAX
_REACH_CHUNK = 4096
_LOOP_CHUNK = 256
_WORK = 'heat-hho-coarse-work'
_LEAF_CAP = 1024
_AUTO_MULTI_INNER = 4
_K_BRANCH_SHRINK = 0.4
_KEEP = 'heat-hho-twolevel-coarse'


def direct_coarse_policy(*, force_l2=False, leaf_cap=1024, inner_maxiter=0):
    if (type(force_l2) is not bool or type(leaf_cap) is not int or leaf_cap < 1
            or type(inner_maxiter) is not int or not 0 <= inner_maxiter <= 8):
        raise ValueError('Invalid direct heat coarse policy')
    if force_l2 or leaf_cap != 1024 or inner_maxiter:
        return dict(force_l2=force_l2, leaf_cap=leaf_cap, inner_maxiter=inner_maxiter)
    return None


def _root_max_bytes(budget):
    if budget is None:
        return None
    while budget._parent is not None:
        budget = budget._parent
    return budget.max_bytes


def _idx_dtype(*values):
    return np.dtype(np.int64 if max(values) > _LIMIT else np.int32)


def select_coarse_route(nc, nz, pred_nnz, root_max_bytes, policy):
    if not nc:
        return 'empty'
    if ((policy and policy['force_l2'])
            or nc > _LIMIT or nz > _LIMIT
            or (root_max_bytes is not None and 48*pred_nnz > root_max_bytes)):
        return 'l2-sa-fgmres'
    return 'splu'


def effective_coarse_inner(nc, n_pairs, policy):
    cap = policy['leaf_cap'] if policy is not None else _LEAF_CAP
    # Each pair contributes at least one column.
    multi = nc > cap and nc != n_pairs
    inner = policy['inner_maxiter'] if policy is not None else (_AUTO_MULTI_INNER if multi else 0)
    return cap, multi, inner


def check_saved(saved, policy, budget):
    # Historical default snapshots have no dimensions for cross-host routing.
    if saved is None and policy is None:
        return
    if saved is None or saved.get('policy') != policy or saved['route'] != select_coarse_route(
            saved['nc'], saved['nz'], saved['pred_nnz'], _root_max_bytes(budget), policy):
        raise ValueError('Saved direct heat coarse solver differs')
    if saved['route'] == 'l2-sa-fgmres':
        pairs = saved.get('n_pairs')
        if type(pairs) is not int or not 1 <= pairs <= saved['nc']:
            raise ValueError('Saved direct heat coarse solver differs')
        _, multi, inner = effective_coarse_inner(saved['nc'], pairs, policy)
        recorded = saved.get('effective_inner')
        if saved.get('is_multivec') is not multi or type(recorded) is not int or recorded != inner:
            raise ValueError('Saved direct heat coarse solver differs')


def _bytes(rows, entries, idx_bytes=4):
    ib = int(idx_bytes)
    return (8 + ib)*int(entries) + ib*(int(rows)+1)


def _storage(c):
    # Sparse arithmetic may leave a shortened view of a larger allocation.
    def held(a):
        while isinstance(a.base, np.ndarray):
            a = a.base
        return a.nbytes
    return held(c.indptr) + held(c.indices) + held(c.data)


def _scaled_hypot(a, b):
    """Scaled Frobenius step avoiding unnecessary intermediate overflow; identical in CPython and Numba."""
    if a < 0.0:
        a = -a
    if b < 0.0:
        b = -b
    if b > a:
        a, b = b, a
    if a == 0.0:
        return 0.0
    r = b / a
    return a * math.sqrt(1.0 + r * r)


def _compile_route(build):
    try:
        kernel = build()
    except (CancelledError, MemoryLimitError, MemoryError, Refused):
        raise
    except Exception as error:
        return None, 'reference:' + type(error).__name__
    return kernel, 'compiled:numba' if kernel is not None else 'reference:disabled'


def _nb_type(name):
    from numba import types
    return types.int32 if name == 'int32' else types.int64


def _merge_chunk(start, stop, ap, ai, ad, bp, bi, bd, cols, symmetric, fill, out_data, out_idx, out_ptr, at):
    for i in range(start, stop):
        j = int(ap[i])
        end = int(ap[i + 1])
        k = int(bp[i])
        stop_b = int(bp[i + 1])
        while j < end or k < stop_b:
            left = int(ai[j]) if j < end else cols
            right = int(bi[k]) if k < stop_b else cols
            if fill:
                x = ad[j] if left <= right else 0.0
                y = bd[k] if right <= left else 0.0
                out_idx[at] = left if left <= right else right
                out_data[at] = 0.5 * (x + y) if symmetric else x - y
            if left <= right:
                j += 1
            if right <= left:
                k += 1
            at += 1
        if fill:
            out_ptr[i + 1] = at
    return at


@cache
def _merge_route(a_kind, b_kind, out_kind):
    def build():
        import numba
        from numba import njit, types
        if numba.config.DISABLE_JIT:
            return None
        ta = types.Array(_nb_type(a_kind), 1, 'C', readonly=True)
        tb = types.Array(_nb_type(b_kind), 1, 'C', readonly=True)
        ft = types.Array(types.float64, 1, 'C', readonly=True)
        ot = types.Array(_nb_type(out_kind), 1, 'C')
        kernel = njit(nogil=True, fastmath=False, cache=False)(_merge_chunk)
        kernel.compile((
            types.int64, types.int64, ta, ta, ft, tb, tb, ft,
            types.int64, types.boolean, types.boolean,
            types.float64[::1], ot, ot, types.int64,
        ))
        kernel.disable_compile()
        return kernel
    return _compile_route(build)


def _merge(a, b, symmetric, cancel, output=None):
    """Count or fill sorted unions without SciPy's sum-sized wide temporary."""
    rows, cols = a.shape
    if rows == 0:
        return 0
    fill = output is not None
    if fill:
        out_data, out_idx, out_ptr = output
    else:
        out_dt = np.int64 if 'int64' in (a.indptr.dtype.name, b.indptr.dtype.name) else a.indptr.dtype
        out_data = np.empty(0, dtype=np.float64)
        out_idx = out_ptr = np.empty(0, dtype=out_dt)
    kernel = _merge_route(a.indptr.dtype.name, b.indptr.dtype.name, out_idx.dtype.name)[0]
    step = _merge_chunk if kernel is None else kernel
    at = 0
    for start in range(0, rows, _LOOP_CHUNK):
        _check(cancel)
        stop = min(rows, start + _LOOP_CHUNK)
        at = int(step(start, stop, a.indptr, a.indices, a.data, b.indptr, b.indices, b.data,
                      cols, bool(symmetric), fill, out_data, out_idx, out_ptr, at))
    return at


def _combine(a, b, symmetric, budget, cancel, keep):
    rows = a.shape[0]
    cols = a.shape[1]
    bound = int(a.nnz) + int(b.nnz)
    wide = bound > _LIMIT or max(rows, cols) > _LIMIT
    if wide:
        # Both matrices are owned by this build and canonical.
        a.sort_indices()
        b.sort_indices()
        bound = _merge(a, b, symmetric, cancel)
    idt = _idx_dtype(rows, cols, bound)
    amount = _bytes(rows, bound, idt.itemsize)
    downcast = 4*(rows+1+bound) if wide and idt == np.int64 and max(rows, cols, bound) <= _INT32_MAX else 0
    charge = amount+downcast if wide else 2*amount
    with _workspace(budget, charge, _WORK), METER.burst(budget, charge):
        if wide:
            arrays = np.empty(bound), np.empty(bound, idt), np.zeros(rows+1, idt)
            _merge(a, b, symmetric, cancel, arrays)
            out = sparse.csr_matrix(arrays, shape=a.shape)
            del arrays
            out.eliminate_zeros()
        else:
            out = a+b if symmetric else a-b
            if symmetric:
                out.data *= .5
        keep.resize(keep.count + _storage(out))
        return out


def _reach(rows, cols, ap, ai, bp, bi, budget, cancel):
    """Count distinct structural columns once, before allocating the numeric result."""
    if not rows or not cols or not ap[-1] or not bp[-1]:
        return 0
    step = min(rows, _REACH_CHUNK)
    idt = ap.dtype
    ib = idt.itemsize
    # One index-typed mask per output column and a rebased row pointer per chunk.
    with _workspace(budget, ib * (cols + step + 1), _WORK):
        ptr = np.empty(step + 1, idt)
        total = 0
        for start in range(0, rows, step):
            _check(cancel)
            stop = min(rows, start + step)
            first, last = int(ap[start]), int(ap[stop])
            if first == last:
                continue
            sub = ptr[:stop - start + 1]
            np.subtract(ap[start:stop + 1], ap[start], out=sub)
            total += int(_sparsetools.csr_matmat_maxnnz(
                stop - start, cols, sub, ai[first:last], bp, bi))
        _check(cancel)
        return total


def _product(a, b, budget, cancel, lease):
    _check(cancel)
    rows, inner = a.shape
    cols = b.shape[1]
    if inner != b.shape[0]:
        raise ValueError('incompatible coarse product shapes')

    # Both kernels consume matching index dtypes. Internal CSR inputs normally
    # need no copies; promote to int64 only when dimensions or nnz exceed int32.
    idt = _idx_dtype(rows, inner, cols, int(a.nnz), int(b.nnz),
                     int(a.indptr.dtype == np.int64 or b.indptr.dtype == np.int64) and (_LIMIT + 1) or 0)
    specs = ((a.indptr, idt), (a.indices, idt),
             (b.indptr, idt), (b.indices, idt),
             (a.data, np.float64), (b.data, np.float64))
    copies = sum(x.size * np.dtype(dt).itemsize for x, dt in specs
                 if x.dtype != dt or not x.flags.c_contiguous)
    before = lease.count
    with _workspace(budget, copies, _WORK):
        ap, ai, bp, bi, ad, bd = (np.ascontiguousarray(x, dtype=dt) for x, dt in specs)
        bound = _reach(rows, cols, ap, ai, bp, bi, budget, cancel)
        out_idt = _idx_dtype(rows, cols, bound, int(idt == np.int64) and (_LIMIT + 1) or 0)
        promo = 0
        if out_idt != idt:
            promo = 8 * (ap.size + ai.size + bp.size + bi.size)
        with _workspace(budget, promo, _WORK):
            if out_idt != idt:
                ap = ap.astype(out_idt)
                ai = ai.astype(out_idt)
                bp = bp.astype(out_idt)
                bi = bi.astype(out_idt)
            ib = out_idt.itemsize
            amount = _bytes(rows, bound, ib)
            lease.resize(before + amount)
            scratch = ib * (rows + 1) + ((8 + 2 * ib) * cols if bound else 0)
            with _workspace(budget, scratch, _WORK), METER.burst(budget, scratch + amount):
                ptr = np.empty(rows + 1, out_idt)
                indices = np.empty(bound, out_idt)
                data = np.empty(bound)
                if bound:
                    _check(cancel)
                    _sparsetools.csr_matmat(rows, cols, ap, ai, ad, bp, bi, bd, ptr, indices, data)
                else:
                    ptr.fill(0)
                # Exact cancellation can shorten both views without freeing their bases.
                nnz = int(ptr[-1])
                downcast = 4*(rows+1+nnz) if out_idt == np.int64 and max(rows, cols, nnz) <= _INT32_MAX else 0
                if downcast:
                    with _workspace(budget, downcast, _WORK), METER.burst(budget, downcast):
                        out = sparse.csr_matrix((data[:nnz], indices[:nnz], ptr), shape=(rows, cols))
                else:
                    out = sparse.csr_matrix((data[:nnz], indices[:nnz], ptr), shape=(rows, cols))
                out.sort_indices()
            del ap, ai, bp, bi, ad, bd
    lease.resize(before + _storage(out))
    return out


def _make_vmb_kernels(hypot_fn, inline_wrap, jit_wrap):
    def block_scores(p, indptr, indices, data, offsets, owner, scores, touched):
        count = 0
        for row in range(int(offsets[p]), int(offsets[p + 1])):
            for k in range(int(indptr[row]), int(indptr[row + 1])):
                q = int(owner[indices[k]])
                value = data[k]
                if value != 0.0:
                    if scores[q] == 0.0:
                        touched[count] = q
                        count += 1
                    scores[q] = hypot_fn(scores[q], value)
        return count

    block_fn = inline_wrap(block_scores)

    def diag_fn(start, stop, indptr, indices, data, offsets, owner, scores, touched, diagonal):
        for p in range(start, stop):
            n_ids = block_fn(p, indptr, indices, data, offsets, owner, scores, touched)
            diagonal[p] = math.sqrt(scores[p])
            for t in range(n_ids):
                scores[touched[t]] = 0.0

    def seed_fn(start, stop, indptr, indices, data, offsets, owner, scores, touched, diagonal,
                assignment, strong, groups):
        for p in range(start, stop):
            if assignment[p] >= 0:
                continue
            n_ids = block_fn(p, indptr, indices, data, offsets, owner, scores, touched)
            scores[p] = 0.0
            largest = 0.0
            dp = diagonal[p]
            for t in range(n_ids):
                q = int(touched[t])
                val = scores[q] / (dp * diagonal[q])
                scores[q] = val
                if val > largest:
                    largest = val
            s_count = 0
            threshold = 0.25 * largest
            ok = True
            for t in range(n_ids):
                q = int(touched[t])
                val = scores[q]
                if val > 1e-12 and val >= threshold:
                    if assignment[q] >= 0:
                        ok = False
                        break
                    strong[s_count] = q
                    s_count += 1
            if ok and s_count > 0:
                assignment[p] = groups
                for t in range(s_count):
                    assignment[strong[t]] = groups
                groups += 1
            for t in range(n_ids):
                scores[touched[t]] = 0.0
        return groups

    def attach_fn(start, stop, nodes, indptr, indices, data, offsets, owner, scores, touched,
                  diagonal, seeded, assignment, groups):
        for p in range(start, stop):
            if seeded[p]:
                continue
            n_ids = block_fn(p, indptr, indices, data, offsets, owner, scores, touched)
            best = 0.0
            target = nodes
            dp = diagonal[p]
            for t in range(n_ids):
                q = int(touched[t])
                if seeded[q]:
                    weight = scores[q] / (dp * diagonal[q])
                    if weight > 1e-12 and (weight > best or (weight == best and q < target)):
                        best = weight
                        target = q
            for t in range(n_ids):
                scores[touched[t]] = 0.0
            if target == nodes:
                assignment[p] = groups
                groups += 1
            else:
                assignment[p] = assignment[target]
        return groups

    return jit_wrap(diag_fn), jit_wrap(seed_fn), jit_wrap(attach_fn)


_VMB_REF_KERNELS = _make_vmb_kernels(_scaled_hypot, lambda fn: fn, lambda fn: fn)


@cache
def _vmb_groups_route(csr_kind, off_kind, out_kind):
    def build():
        import numba
        from numba import njit, types
        if numba.config.DISABLE_JIT:
            return None
        ct = types.Array(_nb_type(csr_kind), 1, 'C', readonly=True)
        ot = types.Array(_nb_type(off_kind), 1, 'C', readonly=True)
        wt = types.Array(_nb_type(out_kind), 1, 'C', readonly=True)
        mw = types.Array(_nb_type(out_kind), 1, 'C')
        ft = types.Array(types.float64, 1, 'C', readonly=True)
        mf = types.float64[::1]
        bt = types.Array(types.boolean, 1, 'C', readonly=True)
        inline = njit(nogil=True, fastmath=False, cache=False, inline='always')
        jit = njit(nogil=True, fastmath=False, cache=False)
        diag_k, seed_k, attach_k = _make_vmb_kernels(inline(_scaled_hypot), inline, jit)
        diag_k.compile((types.int64, types.int64, ct, ct, ft, ot, wt, mf, mw, mf))
        diag_k.disable_compile()
        seed_k.compile((types.int64, types.int64, ct, ct, ft, ot, wt, mf, mw, ft, mw, mw, types.int64))
        seed_k.disable_compile()
        attach_k.compile((types.int64, types.int64, types.int64, ct, ct, ft, ot, wt, mf, mw, ft, bt, mw, types.int64))
        attach_k.disable_compile()
        return (diag_k, seed_k, attach_k)
    return _compile_route(build)


def _vmb_groups(c, offsets, cancel):
    nodes = len(offsets) - 1
    off_idt = _idx_dtype(nodes, int(offsets[-1]))
    off_arr = np.ascontiguousarray(offsets, dtype=off_idt)
    out_idt = _idx_dtype(nodes, c.shape[0])
    owner = np.repeat(np.arange(nodes, dtype=out_idt), np.diff(off_arr))
    assignment = np.full(nodes, -1, out_idt)
    diagonal = np.empty(nodes, dtype=np.float64)
    scores = np.zeros(nodes, dtype=np.float64)
    touched = np.empty(nodes, out_idt)
    strong = np.empty(nodes, out_idt)

    kernels = _vmb_groups_route(c.indptr.dtype.name, off_arr.dtype.name, out_idt.name)[0]
    diag_k, seed_k, attach_k = _VMB_REF_KERNELS if kernels is None else kernels

    for start in range(0, nodes, _LOOP_CHUNK):
        _check(cancel)
        stop = min(nodes, start + _LOOP_CHUNK)
        diag_k(start, stop, c.indptr, c.indices, c.data, off_arr, owner, scores, touched, diagonal)

    # Seed only whole, unclaimed strong neighbourhoods.
    groups = 0
    for start in range(0, nodes, _LOOP_CHUNK):
        _check(cancel)
        stop = min(nodes, start + _LOOP_CHUNK)
        groups = int(seed_k(start, stop, c.indptr, c.indices, c.data, off_arr, owner, scores,
                            touched, diagonal, assignment, strong, groups))
    del strong

    # Attach to the original groups only, so attachments cannot form chains.
    seeded = assignment >= 0
    for start in range(0, nodes, _LOOP_CHUNK):
        _check(cancel)
        stop = min(nodes, start + _LOOP_CHUNK)
        groups = int(attach_k(start, stop, nodes, c.indptr, c.indices, c.data, off_arr, owner, scores,
                              touched, diagonal, seeded, assignment, groups))
    n = c.shape[0]
    if groups >= .85*n:
        raise Refused(('coarse non-shrink', n, groups))
    del seeded, touched, scores, diagonal
    return assignment, groups, owner


def _tentative(c, offsets, candidate, cancel):
    n = c.shape[0]
    assignment, groups, owner = _vmb_groups(c, offsets, cancel)
    idt = _idx_dtype(n, groups)
    index = assignment[owner]
    del assignment, owner
    norms = np.zeros(groups)
    np.hypot.at(norms, index, candidate)
    if not np.all(norms > 1e-14*norms.max()):
        raise Refused('coarse_nullspace')
    return sparse.csr_matrix((candidate/norms[index], index, np.arange(n+1, dtype=idt)),
                             shape=(n, groups)), norms


def _sgs_sweep(n, indptr, indices, data, diag, rhs, x, forward):
    rows = range(n) if forward else range(n-1, -1, -1)
    for i in rows:
        value = rhs[i]
        for k in range(indptr[i], indptr[i+1]):
            j = indices[k]
            if j != i:
                value -= data[k]*x[j]
        x[i] = value/diag[i]


@cache
def _sgs_route():
    def compile_sweep():
        import numba
        from numba import njit, types
        if numba.config.DISABLE_JIT:
            return None
        sweep = njit(nogil=True, fastmath=False, cache=False)(_sgs_sweep)
        f = types.Array(types.float64, 1, 'C', readonly=True)
        for index in (types.int32, types.int64):
            idx = types.Array(index, 1, 'C', readonly=True)
            sweep.compile((types.int64, idx, idx, f, f, f, types.float64[::1], types.boolean))
        sweep.disable_compile()
        return sweep
    return _compile_route(compile_sweep)


def _pack_scatter(asgn, cursor, items):
    for idx in range(len(asgn)):
        gg = asgn[idx]
        pos = cursor[gg]
        items[pos] = idx
        cursor[gg] = pos + 1


@cache
def _pack_route(asgn_kind, idx_kind):
    def build():
        import numba
        from numba import njit, types
        if numba.config.DISABLE_JIT:
            return None
        at = types.Array(_nb_type(asgn_kind), 1, 'C', readonly=True)
        it = types.Array(_nb_type(idx_kind), 1, 'C')
        kernel = njit(nogil=True, fastmath=False, cache=False)(_pack_scatter)
        kernel.compile((at, it, it))
        kernel.disable_compile()
        return kernel
    return _compile_route(build)


def _pack_groups(asgn, grps):
    """Pack integer group assignments into flat CSR (ptr, items) with zero per-group Python lists."""
    idt = np.dtype(np.int64 if asgn.dtype == np.int64 or max(len(asgn), grps) > _LIMIT else np.int32)
    counts = np.bincount(asgn, minlength=grps).astype(idt, copy=False)
    ptr = np.empty(grps + 1, dtype=idt)
    ptr[0] = 0
    np.cumsum(counts, dtype=idt, out=ptr[1:])
    items = np.empty(len(asgn), dtype=idt)
    cursor = ptr[:-1].copy()
    if len(asgn):
        kernel = _pack_route(asgn.dtype.name, idt.name)[0]
        scatter = _pack_scatter if kernel is None else kernel
        scatter(asgn, cursor, items)
    return ptr, items


def _lanczos(c, inv, rho, cancel):
    """Deterministic seeded Lanczos estimate for D^{-1} C with margin and rho cap."""
    n = c.shape[0]
    q = np.cos(np.arange(n, dtype=np.float64) + 1.0)
    q /= np.linalg.norm(q)
    s_inv = np.sqrt(inv)
    alphas, betas = [], []
    q_prev = np.zeros_like(q)
    beta = 0.0
    for _ in range(min(30, n)):
        _check(cancel)
        w = s_inv * (c @ (s_inv * q))
        if betas:
            w -= beta * q_prev
        alpha = float(np.dot(q, w))
        w -= alpha * q
        beta = float(np.linalg.norm(w))
        alphas.append(alpha)
        if beta <= 1e-14:
            break
        betas.append(beta)
        q_prev, q = q, w / beta
    tri = np.diag(alphas)
    if len(betas) == len(alphas):
        betas = betas[:-1]
    if betas:
        tri += np.diag(betas, 1) + np.diag(betas, -1)
    lmax_est = float(np.max(np.linalg.eigvalsh(tri)))
    if not math.isfinite(lmax_est):
        raise Refused('coarse scaling')
    lmax = min(rho, max(1.0, 1.05 * lmax_est))
    return lmax, lmax_est


def _local_schur(c, g_idx, ext_i, col_map, gg):
    """Exact sorted CSR row gather into dense c_loc, cg_e, ce_e -> symmetric 1-ring Schur S_loc (zero 2nd-ring slice)."""
    n_g = len(g_idx)
    n_e = len(ext_i)
    mdt = col_map.dtype
    col_map[g_idx] = np.arange(n_g, dtype=mdt)
    if n_e:
        col_map[ext_i] = n_g + np.arange(n_e, dtype=mdt)
    c_loc = np.zeros((n_g, n_g), dtype=np.float64)
    cg_e = np.zeros((n_g, n_e), dtype=np.float64) if n_e else None
    try:
        for li, rr in enumerate(g_idx):
            p0, p1 = int(c.indptr[rr]), int(c.indptr[rr + 1])
            m = col_map[c.indices[p0:p1]]
            g_mask = (m >= 0) & (m < n_g)
            if np.any(g_mask):
                c_loc[li, m[g_mask]] = c.data[p0:p1][g_mask]
            if n_e:
                e_mask = m >= n_g
                if np.any(e_mask):
                    cg_e[li, m[e_mask] - n_g] = c.data[p0:p1][e_mask]
        # Both inputs come from explicitly symmetrised CSR levels.
        if not n_e:
            return c_loc
        ce_e = np.zeros((n_e, n_e), dtype=np.float64)
        for ej, er in enumerate(ext_i):
            p0, p1 = int(c.indptr[er]), int(c.indptr[er + 1])
            m = col_map[c.indices[p0:p1]] - n_g
            e_mask = m >= 0
            if np.any(e_mask):
                ce_e[ej, m[e_mask]] = c.data[p0:p1][e_mask]
        ce_e[np.diag_indices_from(ce_e)] += 1e-14 * np.maximum(1.0, ce_e.diagonal())
        sol = _ring_solve(ce_e, cg_e.T, gg)
        del ce_e
        s_loc = c_loc - cg_e @ sol
        del c_loc, cg_e, sol
        return 0.5 * (s_loc + s_loc.T)
    finally:
        col_map[g_idx] = -1
        if n_e:
            col_map[ext_i] = -1


def _ring_solve(matrix, rhs, gg):
    try:
        factor = cho_factor(matrix, check_finite=False)
    except (ValueError, np.linalg.LinAlgError):
        pass
    else:
        return cho_solve(factor, rhs, check_finite=False)
    # Leave the failed factor's exception scope before funding the LU copy.
    try:
        lu = lu_factor(matrix, check_finite=False)
        if np.any(lu[0].diagonal() == 0):
            raise Refused(('coarse_schur', gg))
        return lu_solve(lu, rhs, check_finite=False)
    except (ValueError, np.linalg.LinAlgError) as exc:
        raise Refused(('coarse_schur', gg)) from exc


def _spectral_group(c, diag_c, g_idx, ext_i, col_map, gg, q0, lcap):
    n_g = len(g_idx)
    s_loc = _local_schur(c, g_idx, ext_i, col_map, gg)
    basis = np.empty((n_g, n_g))
    basis[:, 0] = q0
    skip = int(np.argmax(np.abs(q0)))
    col = 1
    for jj in range(n_g):
        if jj != skip:
            basis[:, col] = 0.0
            basis[jj, col] = 1.0
            col += 1
    q_full = np.linalg.qr(basis)[0]
    del basis
    q_perp = q_full[:, 1:]
    d_perp = (q_perp.T * diag_c[g_idx]) @ q_perp
    d_perp = 0.5 * (d_perp + d_perp.T)
    k_perp = q_perp.T @ (s_loc @ q_perp)
    k_perp = 0.5 * (k_perp + k_perp.T)
    del s_loc
    try:
        lam_l, vec_l = eigh(k_perp, d_perp, check_finite=False)
    except (ValueError, np.linalg.LinAlgError) as exc:
        raise Refused(('coarse_spectral', gg)) from exc
    del k_perp, d_perp
    if not np.isfinite(lam_l).all():
        raise Refused(('coarse_spectral', gg))
    extra = min(lcap - 1, int(np.searchsorted(lam_l, 0.55, side='right')))
    if extra > 0:
        q_keep = np.linalg.qr(np.column_stack((q0, q_perp @ vec_l[:, :extra])))[0]
        if float(np.dot(q_keep[:, 0], q0)) < 0.0:
            q_keep[:, 0] *= -1.0
    else:
        q_keep = q0[:, None]
    del q_full, q_perp, lam_l, vec_l
    if not np.isfinite(q_keep).all():
        raise Refused(('coarse_basis', gg))
    return q_keep


def _tentative_multi(c, diag_c, offsets, candidate, cancel, is_l0, budget, work, null_lease, t_lease):
    """Preserve each aggregate's candidate and low-energy complement."""
    size = c.shape[0]
    asgn, grps, own = _vmb_groups(c, offsets, cancel)
    row_ptr, grp_rows = _pack_groups(asgn[own], grps)
    # At level zero only, skip complements of groups containing only unit nodes.
    if is_l0:
        unit = np.ones(grps, dtype=bool)
        unit[asgn[np.diff(offsets) != 1]] = False
    del asgn, own
    idt = _idx_dtype(size, grps)
    dense = work.enter_context(_ResizableLease(budget, category=_WORK))
    blocks = work.enter_context(_ResizableLease(budget, category=_WORK))
    blocks.resize(288*grps)  # List slots, ndarray headers and possible q0 views.
    null_lease.resize(null_lease.count + idt.itemsize*(grps+1))
    row_widths = np.empty(size, dtype=np.int32)
    seen = np.zeros(size, dtype=idt)
    col_map = np.full(size, -1, dtype=idt)
    ext_scratch = np.empty(size, dtype=idt)
    tag = 0
    new_off = np.empty(grps + 1, dtype=idt)
    new_off[0] = 0
    q_blocks = [None] * grps
    norms_grp = np.empty(grps, dtype=np.float64)
    col_cur = 0

    for gg in range(grps):
        if gg % 64 == 0:
            _check(cancel)
        g_idx = grp_rows[row_ptr[gg]:row_ptr[gg + 1]]
        n_g = len(g_idx)
        v0 = candidate[g_idx]
        nrm0 = float(np.linalg.norm(v0))
        norms_grp[gg] = nrm0
        if not math.isfinite(nrm0) or nrm0 == 0.0:
            raise Refused('coarse_nullspace')
        lcap = 1 if is_l0 and unit[gg] else min(28, max(1, 3*n_g//4))
        before = blocks.count
        blocks.resize(before + 8*n_g*lcap)
        q0 = v0 / nrm0
        del v0
        if lcap == 1:
            q_keep = q0[:, None]
        else:
            tag += 1
            seen[g_idx] = tag
            ext_n = 0
            for rr in g_idx:
                for col in c.indices[c.indptr[rr]:c.indptr[rr + 1]]:
                    if seen[col] != tag:
                        seen[col] = tag
                        ext_scratch[ext_n] = col
                        ext_n += 1
            ext_i = ext_scratch[:ext_n]
            if ext_n:
                ext_i.sort()
            phase_a = 8*(3*n_g**2 + 3*n_g*ext_n + 2*ext_n**2) + 16*size
            phase_b = 8*(7*n_g**2 + 2*n_g*lcap)
            dense.resize(max(phase_a, phase_b) + 65536)
            with METER.burst(budget, dense.count):
                q_keep = _spectral_group(c, diag_c, g_idx, ext_i, col_map, gg, q0, lcap)
            dense.resize(0)
        q_blocks[gg] = q_keep
        row_widths[g_idx] = q_keep.shape[1]
        col_cur += q_keep.shape[1]
        new_off[gg + 1] = col_cur
        blocks.resize(before + q_keep.nbytes)
        del q0, q_keep

    del seen, col_map, ext_scratch
    tot_c = int(new_off[-1])
    if tot_c >= 0.85 * size:
        raise Refused(('coarse non-shrink', size, tot_c))
    # Exclude the complement columns, whose coefficients are zero by construction.
    max_norm = float(norms_grp.max()) if grps else 0.0
    if not (max_norm > 0.0 and np.all(norms_grp > 1e-14 * max_norm)):
        raise Refused('coarse_nullspace')

    null_lease.resize(null_lease.count + 8*tot_c)
    b_nxt = np.zeros(tot_c, dtype=np.float64)
    b_nxt[new_off[:-1]] = norms_grp
    del norms_grp

    nnz_t = int(row_widths.sum(dtype=np.int64))
    t_idt = _idx_dtype(size, tot_c, nnz_t)
    t_lease.resize(_bytes(size, nnz_t, t_idt.itemsize) + 4*size)
    ptr = np.empty(size + 1, dtype=t_idt)
    ptr[0] = 0
    np.cumsum(row_widths, dtype=t_idt, out=ptr[1:])
    del row_widths
    data = np.empty(nnz_t, dtype=np.float64)
    indices = np.empty(nnz_t, dtype=t_idt)
    for gg in range(grps):
        if gg % 64 == 0:
            _check(cancel)
        g_idx = grp_rows[row_ptr[gg]:row_ptr[gg + 1]]
        qb = q_blocks[gg]
        q_blocks[gg] = None
        mg_w = qb.shape[1]
        c0_g = int(new_off[gg])
        cols_vec = np.arange(c0_g, c0_g + mg_w, dtype=t_idt)
        for li, rr in enumerate(g_idx):
            p0, p1 = int(ptr[rr]), int(ptr[rr + 1])
            data[p0:p1] = qb[li]
            indices[p0:p1] = cols_vec
        remaining = blocks.count - qb.nbytes
        del qb
        blocks.resize(remaining)
    del q_blocks
    blocks.resize(0)
    t_mat = sparse.csr_matrix((data, indices, ptr), shape=(size, tot_c))
    t_mat.has_sorted_indices = t_mat.has_canonical_format = True
    return t_mat, b_nxt, new_off


def _next(c, offsets, candidate, inv, omega, budget, cancel, keep, null_lease, diag, first, smooth=True):
    n = c.shape[0]
    multi = diag is not None
    scratch = 96*n + 32*(len(offsets)-1) if multi else 128*n
    with _workspace(budget, scratch+65536, _WORK) as work:
        if multi:
            packed = work.enter_context(_ResizableLease(budget, category=_WORK))
            t, following, next_offsets = _tentative_multi(
                c, diag, offsets, candidate, cancel, first, budget, work, null_lease, packed)
        else:
            t, following = _tentative(c, offsets, candidate, cancel)
            next_offsets = range(len(following)+1)
        temp = work.enter_context(_ResizableLease(budget, category=_WORK))
        if smooth:
            scaled = _product(c, t, budget, cancel, temp)
            for i in range(n):
                if i % 256 == 0:
                    _check(cancel)
                scaled.data[scaled.indptr[i]:scaled.indptr[i+1]] *= omega*inv[i]
            p = _combine(t, scaled, False, budget, cancel, keep)
            del scaled, t
        else:
            # A coarse matrix grew on the way down: smoothing would fill it further, so keep the tentative prolongator.
            p = t
            del t
            keep.resize(keep.count + _storage(p))
        if multi:
            packed.resize(0)
        temp.resize(0)
        keep.resize(keep.count + _bytes(p.shape[1], p.nnz, p.indptr.dtype.itemsize))
        r = p.T.tocsr()
        w = _product(c, p, budget, cancel, temp)
        if multi:
            raw = _product(r, w, budget, cancel, packed)
            del w
            temp.resize(_bytes(raw.shape[0], raw.nnz, raw.indptr.dtype.itemsize))
            child = _combine(raw, raw.T.tocsr(), True, budget, cancel, keep)
            del raw
        else:
            child = _product(r, w, budget, cancel, keep)
            del w
        return p, r, child, following, next_offsets


def build(inputs, offsets, policy, budget, stack, cancel, matrix_lease, null_lease):
    matrix, candidate = inputs.pop(), inputs.pop()
    n = matrix.shape[0]
    n_pairs = len(offsets) - 1
    cap, multi, inner = effective_coarse_inner(n, n_pairs, policy)
    keep = stack.enter_context(_ResizableLease(budget, category=_KEEP))
    with _workspace(budget, 2*_bytes(n, matrix.nnz, matrix.indptr.dtype.itemsize)+16*n, _WORK):
        a = matrix.tocsr()
        # The coarse producer hands off a CSC matrix. Only scalar inner solves reuse it.
        if not inner or multi:
            matrix = None
            matrix_lease.resize(0)
        b = a.T.tocsr()
        c = _combine(a, b, True, budget, cancel, keep)
        del a, b
    levels = []
    total = 0
    smooth, prev_nnz = True, None
    while True:
        _check(cancel)
        size = c.shape[0]
        total += size
        if multi:
            c.sort_indices()
        keep.resize(keep.count + (16 if multi else 8)*size + 4096)
        ib = c.indptr.dtype.itemsize
        with _workspace(budget, (72 if multi else 40)*size + (8 + ib - 3)*int(c.nnz) + ib*size + (65536 if multi else 0), _WORK):
            diag = c.diagonal()
            if not np.isfinite(c.data).all() or not np.all(diag > 0):
                raise Refused('coarse diagonal')
            inv = 1./diag
            rho = float(np.max(np.add.reduceat(np.abs(c.data), c.indptr[:-1])*inv))
            if not math.isfinite(rho) or rho <= 0:
                raise Refused('coarse scaling')
            if multi and size > cap:
                scale, estimate = _lanczos(c, inv, rho, cancel)
            else:
                scale = rho
                diag = None
        if size <= cap:
            if size > _LIMIT or int(c.nnz) > _LIMIT:
                raise Refused(('coarse leaf index range', size, int(c.nnz)))
            # Dense factors are the most the fill can reach.
            factor_bytes = _native_factor_bytes(size, int(c.nnz), size*(size+1))
            leaf_bytes = _bytes(size, c.nnz, c.indptr.dtype.itemsize)
            keep.resize(keep.count + factor_bytes)
            try:
                with (_workspace(budget, leaf_bytes, _WORK),
                      METER.burst(budget, factor_bytes+leaf_bytes)):
                    leaf = splu(c.tocsc())
            except RuntimeError as error:
                raise Refused('coarse factor') from error
            keep.resize(keep.count - factor_bytes + _native_factor_bytes(size, int(c.nnz), int(leaf.nnz)))
            levels.append(NS(c=c, inv=inv, leaf=leaf))
            break
        omega = 4/(3*scale)
        smooth = smooth and (prev_nnz is None or c.nnz <= prev_nnz)    # latched: once off, off
        prev_nnz = c.nnz
        p, r, child, candidate, offsets = _next(
            c, offsets, candidate, inv, omega, budget, cancel, keep, null_lease, diag, not levels, smooth)
        null_lease.resize(candidate.nbytes + (offsets.nbytes if multi else 0))
        level = NS(c=c, inv=inv, omega=omega, p=p, r=r, smooth=smooth)
        if multi:
            level.diag = diag
            level.rho = rho
            level.lmax_est = estimate
        levels.append(level)
        c = child
    del candidate, offsets
    null_lease.resize(0)
    return NS(levels=levels, total=total, inner=inner, matrix=matrix, n_pairs=n_pairs, is_multivec=multi)


def _cycle(levels, i, rhs, cancel):
    _check(cancel)
    level = levels[i]
    if i == len(levels)-1:
        return level.leaf.solve(rhs)
    u = level.omega*(rhs*level.inv)
    residual = level.r @ (rhs-level.c@u)
    u += level.p @ _cycle(levels, i+1, residual, cancel)
    u += level.omega*((rhs-level.c@u)*level.inv)
    return u


def _kcycle(levels, i, rhs, cancel=None, *, k_tol=0.25, _branch_size=None):
    _check(cancel)
    if _branch_size is None:
        _branch_size = levels[0].c.shape[0]
    lv = levels[i]
    if i == len(levels) - 1:
        return lv.leaf.solve(rhs)

    def coarse(q):
        _check(cancel)
        if i + 1 == len(levels) - 1:
            return levels[i + 1].leaf.solve(q)
        next_size = levels[i + 1].c.shape[0]
        allow_k = next_size <= _K_BRANCH_SHRINK * _branch_size
        next_branch = next_size if allow_k else _branch_size
        c1 = _kcycle(levels, i + 1, q, cancel=cancel, k_tol=k_tol, _branch_size=next_branch)
        if not allow_k:
            return c1
        c_mat = levels[i + 1].c
        v1 = c_mat @ c1
        d1 = float(np.dot(c1, v1))
        if not (math.isfinite(d1) and d1 > 0.0):
            return c1
        tau1 = float(np.dot(c1, q))
        alpha1 = tau1 / d1
        r1 = q - alpha1 * v1
        if float(np.linalg.norm(r1)) <= k_tol * float(np.linalg.norm(q)):
            return alpha1 * c1
        c2 = _kcycle(levels, i + 1, r1, cancel=cancel, k_tol=k_tol, _branch_size=next_branch)
        v2 = c_mat @ c2
        c2v2 = float(np.dot(c2, v2))
        beta = float(np.dot(c1, v2)) / d1
        d2 = c2v2 - beta * beta * d1
        if not (math.isfinite(d2) and d2 > 1e-14 * c2v2):
            return alpha1 * c1
        alpha2 = float(np.dot(c2, r1)) / d2
        return (alpha1 - alpha2 * beta) * c1 + alpha2 * c2

    x = np.zeros_like(rhs)
    c = lv.c
    sweep = _sgs_route()[0]
    if (sweep is None or c.indptr.dtype != c.indices.dtype
            or c.indices.dtype not in (np.int32, np.int64) or not rhs.flags.c_contiguous):
        sweep = _sgs_sweep
    sweep(len(x), c.indptr, c.indices, c.data, lv.diag, rhs, x, True)
    res = lv.r @ (rhs - lv.c @ x)
    x += lv.p @ coarse(res)
    sweep(len(x), c.indptr, c.indices, c.data, lv.diag, rhs, x, False)
    return x


def _fcg(h, q, cancel=None, rtol=0.01):
    """Notay FCG(inner) reusing preconditioned p0 directly on initial breakdown."""
    if not h.inner:
        return _kcycle(h.levels, 0, q, cancel=cancel)
    c_mat = h.levels[0].c
    nrm0 = float(np.linalg.norm(q))
    if nrm0 == 0.0:
        return np.zeros_like(q)
    x = np.zeros_like(q)
    r = q.copy()
    dirs, c_dirs, ds = [], [], []
    for _ in range(h.inner):
        p0 = _kcycle(h.levels, 0, r, cancel=cancel)
        p = p0
        cp = c_mat @ p
        for pj, cpj, dj in zip(dirs, c_dirs, ds, strict=True):
            gamma = float(np.dot(p, cpj)) / dj
            p = p - gamma * pj
            cp = cp - gamma * cpj
        d = float(np.dot(p, cp))
        if not (math.isfinite(d) and d > 0.0):
            return p0 if not dirs else x
        alpha = float(np.dot(p, r)) / d
        x += alpha * p
        r -= alpha * cp
        if float(np.linalg.norm(r)) <= rtol * nrm0:
            break
        dirs.append(p)
        c_dirs.append(cp)
        ds.append(d)
    return x


def correction(h, q, cancel):
    if h.is_multivec:
        return _fcg(h, q, cancel)
    if not h.inner:
        return _cycle(h.levels, 0, q, cancel)
    from atlas_tectonics.regional.multigrid3d import fgmres_dr
    return fgmres_dr(h.matrix.__matmul__, lambda v: _cycle(h.levels, 0, v, cancel), q,
                     rtol=.01, restart=h.inner, deflation=0, maxiter=h.inner)[0]
