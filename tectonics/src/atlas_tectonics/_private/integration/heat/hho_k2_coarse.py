"""Pair-aware algebraic coarse correction for the direct HHO operator."""
import math
from types import SimpleNamespace as NS

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import splu

from atlas_shared.execution import process_meter as METER
from atlas_shared.execution.budgets import _ResizableLease, _workspace
from .hho_k2_closure import Refused
from .low_geometry_kernel import _check

_LIMIT = int(np.iinfo(np.int32).max)
_WORK = 'heat-hho-coarse-work'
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


def check_saved(saved, policy, budget):
    # Historical default snapshots have no dimensions for cross-host routing.
    if saved is None and policy is None:
        return
    if saved is None or saved.get('policy') != policy or saved['route'] != select_coarse_route(
            saved['nc'], saved['nz'], saved['pred_nnz'], _root_max_bytes(budget), policy):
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


def _reach(a, b, budget, cancel):
    cols = b.shape[1]
    total = 0
    for i in range(a.shape[0]):
        if i % 256 == 0:
            _check(cancel)
        ids = a.indices[a.indptr[i]:a.indptr[i+1]]
        total += min(cols, sum(int(b.indptr[int(j)+1])-int(b.indptr[j]) for j in ids))
        if total > _LIMIT:
            break
    else:
        return total
    with _workspace(budget, 4*cols, _WORK):
        marks = np.full(cols, -1, np.int32)
        total = 0
        for i in range(a.shape[0]):
            _check(cancel)
            for j in a.indices[a.indptr[i]:a.indptr[i+1]]:
                for col in b.indices[b.indptr[j]:b.indptr[int(j)+1]]:
                    if marks[col] != i:
                        marks[col] = i
                        total += 1
            if total > _LIMIT:
                raise Refused(('coarse hierarchy index range', total))
        return total


def _product(a, b, budget, cancel, lease):
    rows = a.shape[0]
    bound = _reach(a, b, budget, cancel)
    before = lease.count
    lease.resize(before + _bytes(rows, bound))
    scratch = 4*(rows+1)+16*b.shape[1]+_bytes(rows, bound)
    with _workspace(budget, scratch, _WORK), METER.burst(budget, scratch+_bytes(rows, bound)):
        out = a @ b
        if out.indices.dtype != np.int32:
            raise Refused('wide coarse product')
        out.sort_indices()
    lease.resize(before + _storage(out))
    return out


def _tentative(c, offsets, candidate, cancel):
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
    index = assignment[owner]
    del assignment, owner
    norms = np.zeros(groups)
    np.hypot.at(norms, index, candidate)
    if not np.all(norms > 1e-14*norms.max()):
        raise Refused('coarse_nullspace')
    return sparse.csr_matrix((candidate/norms[index], index, np.arange(n+1, dtype=np.int32)),
                             shape=(n, groups)), norms


def _next(c, offsets, candidate, inv, omega, budget, cancel, keep):
    n = c.shape[0]
    with _workspace(budget, 128*n+65536, _WORK) as work:
        t, following = _tentative(c, offsets, candidate, cancel)
        temp = work.enter_context(_ResizableLease(budget, category=_WORK))
        scaled = _product(c, t, budget, cancel, temp)
        for i in range(n):
            if i % 256 == 0:
                _check(cancel)
            scaled.data[scaled.indptr[i]:scaled.indptr[i+1]] *= omega*inv[i]
        p = _combine(t, scaled, False, budget, cancel, keep)
        del scaled, t
        temp.resize(0)
        keep.resize(keep.count + _bytes(p.shape[1], p.nnz))
        r = p.T.tocsr()
        w = _product(c, p, budget, cancel, temp)
        child = _product(r, w, budget, cancel, keep)
        del w
        return p, r, child, following


def build(inputs, offsets, policy, budget, stack, cancel, matrix_lease, null_lease):
    matrix, candidate = inputs.pop(), inputs.pop()
    n = matrix.shape[0]
    inner = policy['inner_maxiter'] if policy else 0
    cap = policy['leaf_cap'] if policy else 1024
    keep = stack.enter_context(_ResizableLease(budget, category=_KEEP))
    with _workspace(budget, 2*_bytes(n, matrix.nnz)+16*n, _WORK):
        a = matrix.tocsr()
        b = a.T.tocsr()
        c = _combine(a, b, True, budget, cancel, keep)
        del a, b
    if not inner:
        matrix = None
        matrix_lease.resize(0)
    levels = []
    total = 0
    while True:
        _check(cancel)
        size = c.shape[0]
        total += size
        keep.resize(keep.count + 8*size + 4096)
        with _workspace(budget, 40*size + 9*int(c.nnz), _WORK):
            diag = c.diagonal()
            if not np.isfinite(c.data).all() or not np.all(diag > 0):
                raise Refused('coarse diagonal')
            inv = 1./diag
            rho = float(np.max(np.add.reduceat(np.abs(c.data), c.indptr[:-1])*inv))
            if not math.isfinite(rho) or rho <= 0:
                raise Refused('coarse scaling')
            del diag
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
        omega = 4/(3*rho)
        p, r, child, candidate = _next(c, offsets, candidate, inv, omega, budget, cancel, keep)
        null_lease.resize(8*len(candidate))
        levels.append(NS(c=c, inv=inv, omega=omega, p=p, r=r))
        c = child
        offsets = range(c.shape[0]+1)
    del candidate
    null_lease.resize(0)
    return NS(levels=levels, total=total, inner=inner, matrix=matrix if inner else None)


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


def correction(h, q, cancel):
    if not h.inner:
        return _cycle(h.levels, 0, q, cancel)
    from atlas_tectonics.regional.multigrid3d import fgmres_dr
    return fgmres_dr(h.matrix.__matmul__, lambda v: _cycle(h.levels, 0, v, cancel), q,
                     rtol=.01, restart=h.inner, deflation=0, maxiter=h.inner)[0]
