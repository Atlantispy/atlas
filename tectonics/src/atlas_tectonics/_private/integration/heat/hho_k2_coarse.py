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
from .hho_k2_closure import Refused
from .low_geometry_kernel import _check

_LIMIT = int(np.iinfo(np.int32).max)
_INDEX_LIMIT = _LIMIT
_REACH_CHUNK = 4096
_WORK = 'heat-hho-coarse-work'
_LEAF_CAP = 1024
_AUTO_MULTI_INNER = 4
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


def select_coarse_route(nc, nz, pred_nnz, root_max_bytes, policy):
    if not nc:
        return 'empty'
    if nc > _LIMIT or nz > _LIMIT:
        raise Refused(('coarse SuperLU index range', nc, nz))
    if ((policy and policy['force_l2'])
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


def _bytes(rows, entries):
    return 12*int(entries) + 4*(int(rows)+1)


def _storage(c):
    # Sparse arithmetic may leave a shortened view of a larger allocation.
    def held(a):
        while isinstance(a.base, np.ndarray):
            a = a.base
        return a.nbytes
    return held(c.indptr) + held(c.indices) + held(c.data)


def _merge(a, b, symmetric, cancel, output=None):
    """Count or fill sorted unions without SciPy's sum-sized wide temporary."""
    at = 0
    for i in range(a.shape[0]):
        if i % 256 == 0:
            _check(cancel)
        j, end = map(int, a.indptr[i:i+2])
        k, stop = map(int, b.indptr[i:i+2])
        while j < end or k < stop:
            left = int(a.indices[j]) if j < end else a.shape[1]
            right = int(b.indices[k]) if k < stop else b.shape[1]
            if output is not None:
                data, indices, ptr = output
                x = a.data[j] if left <= right else 0.
                y = b.data[k] if right <= left else 0.
                indices[at] = min(left, right)
                data[at] = .5*(x+y) if symmetric else x-y
            j += left <= right
            k += right <= left
            at += 1
        if output is not None:
            output[2][i+1] = at
    return at


def _combine(a, b, symmetric, budget, cancel, keep):
    rows = a.shape[0]
    bound = int(a.nnz) + int(b.nnz)
    wide = bound > _LIMIT
    if wide:
        # Both matrices are owned by this build and canonical.
        a.sort_indices()
        b.sort_indices()
        bound = _merge(a, b, symmetric, cancel)
        if bound > _LIMIT:
            raise Refused(('coarse union index range', bound))
    amount = _bytes(rows, bound)
    charge = amount if wide else 2*amount
    with _workspace(budget, charge, _WORK), METER.burst(budget, charge):
        if wide:
            arrays = np.empty(bound), np.empty(bound, np.int32), np.zeros(rows+1, np.int32)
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
    # One int32 mask per output column and a rebased row pointer per chunk.
    with _workspace(budget, 4 * (cols + step + 1), _WORK):
        ptr = np.empty(step + 1, np.int32)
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
            if total > _LIMIT:
                raise Refused(('coarse hierarchy index range', total))
        _check(cancel)
        return total


def _product(a, b, budget, cancel, lease):
    _check(cancel)
    rows, inner = a.shape
    cols = b.shape[1]
    if inner != b.shape[0]:
        raise ValueError('incompatible coarse product shapes')
    if max(rows, inner, cols, a.nnz, b.nnz) > _INDEX_LIMIT:
        raise Refused(('coarse product index range', a.shape, b.shape, a.nnz, b.nnz))

    # Both kernels consume the same int32 structure. Internal CSR inputs
    # normally need no copies. Keep any conversions funded through fill.
    specs = ((a.indptr, np.int32), (a.indices, np.int32),
             (b.indptr, np.int32), (b.indices, np.int32),
             (a.data, np.float64), (b.data, np.float64))
    copies = sum(x.size * np.dtype(dt).itemsize for x, dt in specs
                 if x.dtype != dt or not x.flags.c_contiguous)
    before = lease.count
    with _workspace(budget, copies, _WORK):
        ap, ai, bp, bi, ad, bd = (np.ascontiguousarray(x, dtype=dt) for x, dt in specs)
        bound = _reach(rows, cols, ap, ai, bp, bi, budget, cancel)
        amount = _bytes(rows, bound)
        lease.resize(before + amount)
        scratch = 4 * (rows + 1) + (16 * cols if bound else 0)
        with _workspace(budget, scratch, _WORK), METER.burst(budget, scratch + amount):
            ptr = np.empty(rows + 1, np.int32)
            indices = np.empty(bound, np.int32)
            data = np.empty(bound)
            if bound:
                _check(cancel)
                _sparsetools.csr_matmat(rows, cols, ap, ai, ad, bp, bi, bd, ptr, indices, data)
            else:
                ptr.fill(0)
            # Exact cancellation can shorten both views without freeing their bases.
            nnz = int(ptr[-1])
            out = sparse.csr_matrix((data[:nnz], indices[:nnz], ptr), shape=(rows, cols))
            out.sort_indices()
        del ap, ai, bp, bi, ad, bd
    lease.resize(before + _storage(out))
    return out


def _vmb_groups(c, offsets, cancel):
    nodes = len(offsets)-1
    owner = np.repeat(np.arange(nodes, dtype=np.int32), np.diff(offsets))
    assignment = np.full(nodes, -1, np.int32)
    diagonal = np.empty(nodes)
    scores = np.zeros(nodes)
    touched = np.empty(nodes, np.int32)

    def blocks(p, owner, scores, touched):
        count = 0
        for row in range(offsets[p], offsets[p+1]):
            for k in range(c.indptr[row], c.indptr[row+1]):
                q = owner[c.indices[k]]
                value = c.data[k]
                if value:
                    if scores[q] == 0:
                        touched[count] = q
                        count += 1
                    scores[q] = math.hypot(scores[q], value)
        return touched[:count]

    for p in range(nodes):
        if p % 256 == 0:
            _check(cancel)
        ids = blocks(p, owner, scores, touched)
        diagonal[p] = math.sqrt(scores[p])
        scores[ids] = 0

    # Seed only whole, unclaimed strong neighbourhoods.
    strong = np.empty(nodes, np.int32)
    groups = 0
    for p in range(nodes):
        if p % 256 == 0:
            _check(cancel)
        if assignment[p] >= 0:
            continue
        ids = blocks(p, owner, scores, touched)
        scores[p] = 0
        largest = 0.
        for q in ids:
            scores[q] /= diagonal[p]*diagonal[q]
            largest = max(largest, scores[q])
        count = 0
        threshold = .25*largest
        for q in ids:
            if scores[q] > 1e-12 and scores[q] >= threshold:
                if assignment[q] >= 0:
                    break
                strong[count] = q
                count += 1
        else:
            if count:
                assignment[p] = assignment[strong[:count]] = groups
                groups += 1
        scores[ids] = 0
    del strong

    # Attach to the original groups only, so attachments cannot form chains.
    seeded = assignment >= 0
    for p in range(nodes):
        if p % 256 == 0:
            _check(cancel)
        if seeded[p]:
            continue
        ids = blocks(p, owner, scores, touched)
        best, target = 0., nodes
        for q in ids:
            if seeded[q]:
                weight = scores[q]/(diagonal[p]*diagonal[q])
                if weight > 1e-12 and (weight > best or (weight == best and q < target)):
                    best, target = weight, q
        scores[ids] = 0
        if target == nodes:
            assignment[p] = groups
            groups += 1
        else:
            assignment[p] = assignment[target]
    n = c.shape[0]
    if groups >= .85*n:
        raise Refused(('coarse non-shrink', n, groups))
    del ids, seeded, touched, scores, diagonal
    return assignment, groups, owner


def _tentative(c, offsets, candidate, cancel):
    n = c.shape[0]
    assignment, groups, owner = _vmb_groups(c, offsets, cancel)
    index = assignment[owner]
    del assignment, owner
    norms = np.zeros(groups)
    np.hypot.at(norms, index, candidate)
    if not np.all(norms > 1e-14*norms.max()):
        raise Refused('coarse_nullspace')
    return sparse.csr_matrix((candidate/norms[index], index, np.arange(n+1, dtype=np.int32)),
                             shape=(n, groups)), norms


def _compile_route(build):
    try:
        kernel = build()
    except (CancelledError, MemoryLimitError, MemoryError, Refused):
        raise
    except Exception as error:
        return None, 'reference:' + type(error).__name__
    return kernel, 'compiled:numba' if kernel is not None else 'reference:disabled'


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


def _pack_groups(asgn, grps):
    """Pack integer group assignments into flat CSR (ptr, items) with zero per-group Python lists."""
    counts = np.bincount(asgn, minlength=grps).astype(np.int32, copy=False)
    ptr = np.empty(grps + 1, dtype=np.int32)
    ptr[0] = 0
    np.cumsum(counts, dtype=np.int32, out=ptr[1:])
    items = np.empty(len(asgn), dtype=np.int32)
    cursor = ptr[:-1].copy()
    for idx, gg in enumerate(asgn):
        pos = int(cursor[gg])
        items[pos] = idx
        cursor[gg] = pos + 1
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
    col_map[g_idx] = np.arange(n_g, dtype=np.int32)
    if n_e:
        col_map[ext_i] = n_g + np.arange(n_e, dtype=np.int32)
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
    dense = work.enter_context(_ResizableLease(budget, category=_WORK))
    blocks = work.enter_context(_ResizableLease(budget, category=_WORK))
    blocks.resize(288*grps)  # List slots, ndarray headers and possible q0 views.
    null_lease.resize(null_lease.count + 4*(grps+1))
    row_widths = np.empty(size, dtype=np.int32)
    seen = np.zeros(size, dtype=np.int32)
    col_map = np.full(size, -1, dtype=np.int32)
    ext_scratch = np.empty(size, dtype=np.int32)
    tag = 0
    new_off = np.empty(grps + 1, dtype=np.int32)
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
    if nnz_t > _LIMIT:
        raise Refused(('coarse tentative index range', nnz_t))
    t_lease.resize(_bytes(size, nnz_t) + 4*size)
    ptr = np.empty(size + 1, dtype=np.int32)
    ptr[0] = 0
    np.cumsum(row_widths, dtype=np.int32, out=ptr[1:])
    del row_widths
    data = np.empty(nnz_t, dtype=np.float64)
    indices = np.empty(nnz_t, dtype=np.int32)
    for gg in range(grps):
        if gg % 64 == 0:
            _check(cancel)
        g_idx = grp_rows[row_ptr[gg]:row_ptr[gg + 1]]
        qb = q_blocks[gg]
        q_blocks[gg] = None
        mg_w = qb.shape[1]
        c0_g = int(new_off[gg])
        cols_vec = np.arange(c0_g, c0_g + mg_w, dtype=np.int32)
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
        keep.resize(keep.count + _bytes(p.shape[1], p.nnz))
        r = p.T.tocsr()
        w = _product(c, p, budget, cancel, temp)
        if multi:
            raw = _product(r, w, budget, cancel, packed)
            del w
            temp.resize(_bytes(raw.shape[0], raw.nnz))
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
    with _workspace(budget, 2*_bytes(n, matrix.nnz)+16*n, _WORK):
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
        with _workspace(budget, (72 if multi else 40)*size + 9*int(c.nnz) + (65536 if multi else 0), _WORK):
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
            # Dense fill upper bound for both triangular factors, plus native work.
            factor_bytes = 24*size*(size+1)+1024*size
            keep.resize(keep.count + factor_bytes)
            try:
                with (_workspace(budget, _bytes(size, c.nnz), _WORK),
                      METER.burst(budget, factor_bytes+_bytes(size, c.nnz))):
                    leaf = splu(c.tocsc())
            except RuntimeError as error:
                raise Refused('coarse factor') from error
            keep.resize(keep.count - 24*size*(size+1) + 24*int(leaf.nnz))
            levels.append(NS(c=c, inv=inv, leaf=leaf))
            break
        if len(levels) >= 15:
            raise Refused('coarse level limit')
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


def _kcycle(levels, i, rhs, cancel=None, *, k_tol=0.25):
    _check(cancel)
    lv = levels[i]
    if i == len(levels) - 1:
        return lv.leaf.solve(rhs)

    def coarse(q):
        _check(cancel)
        if i + 1 == len(levels) - 1:
            return levels[i + 1].leaf.solve(q)
        c_mat = levels[i + 1].c
        c1 = _kcycle(levels, i + 1, q, cancel=cancel, k_tol=k_tol)
        v1 = c_mat @ c1
        d1 = float(np.dot(c1, v1))
        if not (math.isfinite(d1) and d1 > 0.0):
            return c1
        tau1 = float(np.dot(c1, q))
        alpha1 = tau1 / d1
        r1 = q - alpha1 * v1
        if float(np.linalg.norm(r1)) <= k_tol * float(np.linalg.norm(q)):
            return alpha1 * c1
        c2 = _kcycle(levels, i + 1, r1, cancel=cancel, k_tol=k_tol)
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
