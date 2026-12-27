"""Bounded correction of first-owner heat transfers before the exact FINISH issuer.

Inputs are borrowed in LOW face order. The caller owns the returned IssueOwner
and any separately admitted seal bundle. All energies are in joules.
"""
from collections import defaultdict, deque
from contextlib import ExitStack
from math import inf, nextafter, ulp

import gmpy2 as g
import numpy as np
from scipy import sparse
from scipy.linalg import LinAlgError, cho_solve_banded, cholesky_banded
from scipy.sparse.csgraph import connected_components, reverse_cuthill_mckee

from atlas_shared.execution import process_meter as METER
from atlas_shared.execution.budgets import _workspace
from . import closed_owned, finish_entry_arithmetic, finish_issue_owned, gmp_resources, mpfr_lu
from .finish_arithmetic import rational
from .hho_k2_closure import Refused
from .low_geometry_kernel import _check

Q = g.mpq
EPS = Q(1, 10**14)


def _greatest(lo, hi, steps):
    # Descending powers of two. A subset of smaller steps totalling at
    # least one larger step can replace that step exactly.
    bits = {}
    value = 0
    for weight, face, high in steps:
        take = value + weight <= hi
        bits[face] = high if take else 1-high
        if take:
            value += weight
    return bits if lo <= value <= hi else None


def _row(stock, moves, limits):
    """Intersect the exact dyadic offset lattice with the exact energy limits."""
    origin = stock + sum(min(d, 0) for _, d in moves)
    unit = min((abs(d) for _, d in moves), default=Q(1))
    steps = []
    for face, delta in moves:
        ratio = abs(delta)/unit
        if ratio.denominator != 1 or int(ratio.numerator).bit_count() != 1:
            raise Refused('non-dyadic offset')
        steps.append((int(ratio), face, int(delta > 0)))
    steps.sort(reverse=True)
    total = sum(w for w, _, _ in steps)
    lo = max(0, int(-((origin-limits[0])//unit)))
    hi = min(total, int((limits[1]-origin)//unit))
    if lo > hi:
        raise Refused('no admissible adjacent stock')
    return None if (lo, hi) == (0, total) else (lo, hi, steps)


def _tree(part, graph, rows, check):
    """Propagate feasible bits to the root, then recover one joint assignment."""
    parent = {part[0]: None}
    order = [part[0]]
    for i in order:
        for f, j in graph[i]:
            if f != parent[i]:
                parent[j] = f
                order.append(j)
    states = {}
    for i in reversed(order):
        check()
        lo, hi, steps = rows[i]
        edge = parent[i]
        free, fixed = [], {}
        offset = 0
        options = [(0, 0)]
        for w, f, h in steps:
            if f == edge:
                options = [(1-h, 0), (h, w)]
            elif f not in states or len(states[f]) == 2:
                free.append((w, f, h))
            else:
                fixed[f] = next(iter(states[f]))
                if fixed[f] == h:
                    offset += w
        states[edge] = {}
        for bit, cost in options:
            shift = offset+cost
            choice = _greatest(lo-shift, hi-shift, free)
            if choice is not None:
                states[edge][bit] = fixed | choice
        if not states[edge]:
            raise Refused('incompatible tree choices')
    answer = {}
    for i in order:
        edge = parent[i]
        answer.update(states[edge][answer[edge] if edge is not None else 0])
    return answer


def _cyclic(part, graph, rows, stats, check):
    """Branch on shared face IDs, including distinct parallel edges."""
    peer = {i: dict(graph[i]) for i in part}
    # Keep only a path of pending decisions, not a dictionary per depth.
    path = []
    while True:
        check()
        if stats['nodes'] >= 100_000:
            raise Refused('cyclic search unresolved at node cap')
        stats['nodes'] += 1
        fixed = dict(path)
        queue = deque(part)
        while queue:
            check()
            i = queue.popleft()
            lo, hi, steps = rows[i]
            remaining = []
            span = 0
            for w, f, h in steps:
                if f not in fixed:
                    remaining.append((w, f, h))
                    span += w
                elif fixed[f] == h:
                    lo -= w
                    hi -= w
            if hi < 0 or lo > span or _greatest(lo, hi, remaining) is None:
                break
            for w, f, h in remaining:
                if w <= hi and span-w >= lo:
                    break
                if f in peer[i]:
                    fixed[f] = 1-h if w > hi else h
                    queue.append(peer[i][f])
        else:
            branch = None
            proposed = fixed.copy()
            for i in part:
                lo, hi, steps = rows[i]
                local, shared = [], []
                for w, f, h in steps:
                    if f not in peer[i]:
                        local.append((w, f, h))
                    else:
                        if f not in fixed:
                            shared.append((w, f, h))
                        if fixed.get(f, 0) == h:
                            lo -= w
                            hi -= w
                choice = _greatest(lo, hi, local)
                if choice is None:
                    credit = sum(w for w, _, h in shared if not h)
                    repair = _greatest(lo+credit, hi+credit, sorted(local+shared, reverse=True))
                    if repair is None:
                        break
                    branch = next(f for _, f, _ in shared if repair[f])
                    break
                proposed.update(choice)
            else:
                return proposed
            if branch is not None:
                path.append((branch, 1))
                continue
        while path and not path[-1][1]:
            path.pop()
        if not path:
            raise Refused('incompatible cyclic choices')
        path[-1] = (path[-1][0], 0)


def _adjacent(rows, stats, check):
    graph = defaultdict(list)
    first = {}
    for i, (_, _, steps) in rows.items():
        for _, f, _ in steps:
            if f in first:
                j = first.pop(f)
                graph[i].append((f, j))
                graph[j].append((f, i))
            else:
                first[f] = i
    seen, flips = set(), []
    for root in rows:
        if root in seen:
            continue
        part = [root]
        seen.add(root)
        for i in part:
            for _, j in graph[i]:
                if j not in seen:
                    part.append(j)
                    seen.add(j)
        if sum(len(graph[i]) for i in part) == 2*(len(part)-1):
            stats['trees'] += 1
            picked = _tree(part, graph, rows, check)
        else:
            stats['cycles'] += 1
            picked = _cyclic(sorted(part), graph, rows, stats, check)
        flips.extend(f for f, bit in picked.items() if bit)
    return flips

def _booked(budget, amount):
    return METER.burst(budget, amount) if METER.active(budget) else _workspace(
        budget, amount, 'heat-inward-factor')


class _Laplacian:
    """One operator per duration and boundary mask. Reuse the last active factor."""
    def __init__(self, n, faces, weights, dt, check, cancel, budget):
        self.check, self.cancel, self.budget = check, cancel, budget
        self.edges = []
        self.rows = [dict() for _ in range(n)]
        grounds = []
        for f, ((i, j, _), conductance) in enumerate(zip(faces, weights, strict=True)):
            check()
            w = Q(dt*float(conductance))
            if not w:
                continue
            self.edges.append((f, i, j, w))
            a = self.rows[i]
            a[i] = a.get(i, 0)+w
            if j is None:
                grounds.append(i)
            else:
                b = self.rows[j]
                b[j] = b.get(j, 0)+w
                a[j] = b[i] = a.get(j, 0)-w
        idx, col, data = [], [], []
        for i, row in enumerate(self.rows):
            check()
            for j, w in row.items():
                idx.append(i)
                col.append(j)
                data.append(float(w))
        self.matrix = sparse.csr_matrix((data, (idx, col)), shape=(n, n))
        self.diag = self.matrix.diagonal()
        count, self.labels = connected_components(self.matrix, directed=False)
        self.floating = np.ones(count, bool)
        self.floating[self.labels[grounds]] = False
        self.key = self.factor = None
        self.hold = ExitStack()     # the factor's booking, for as long as the factor lives
        self.fallbacks = self.slow_bytes = 0
        self.largest = (0, 0, 0)    # cells, band and bytes of the largest factor

    def drop(self):
        self.factor = None
        self.hold.close()

    def _refactor(self, on):
        """Order the active cells and factor their band. The slow solver takes over if a pivot is not positive."""
        self.drop()
        n = len(on)
        active = np.flatnonzero(on)
        m = len(active)
        active_nnz = int((self.matrix.indptr[active+1]-self.matrix.indptr[active]).sum())
        with _booked(self.budget, 64*active_nnz+128*m+16*n):
            sub = self.matrix[active, :][:, active]
            order = reverse_cuthill_mckee(sub, symmetric_mode=True)
            pos = np.empty(m, np.intp)
            pos[order] = np.arange(m)
            sub = sub.tocoo()
            row, col = pos[sub.row], pos[sub.col]
            lower = row >= col
            row, col, data = row[lower]-col[lower], col[lower], sub.data[lower]
            self.order, self.band = active[order].tolist(), int(row.max())
            del sub, order, pos, lower, active
            size = 8*m*(self.band+1)
            self.largest = max(self.largest, (m, self.band, size), key=lambda held: held[2])
            self.hold.enter_context(_booked(self.budget, size))
            band = np.zeros((self.band+1, m), order='F')
            band[row, col] = data
            try:
                self.factor = cholesky_banded(band, overwrite_ab=True, lower=True, check_finite=False)
            except LinAlgError:
                pass
            finally:
                if self.factor is None:
                    del band
                    self.drop()

    def solve(self, on, rhs):
        if np.any(self.floating & (np.bincount(self.labels[~on], minlength=len(self.floating)) == 0)):
            raise Refused('fully active floating component')
        ids = list(rhs)
        norm = max(map(abs, rhs.values()))
        x = dict.fromkeys(ids, Q(0))
        if not norm:
            return x
        tol = norm/10**30
        key = on.tobytes()
        if key != self.key:
            self.key = None
            self._refactor(on)
            self.key = key
        order = self.order

        def residual():
            out = {}
            for i in ids:
                self.check()
                out[i] = rhs[i]-sum(v*x[j] for j, v in self.rows[i].items() if j in x)
            return out

        prev = None
        if self.factor is not None:
            for step in range(17):
                self.check()
                r = residual()
                peak = max(map(abs, r.values()))
                if peak <= tol:
                    return x
                if step == 16 or (prev is not None and peak > prev/10):
                    break
                d = cho_solve_banded((self.factor, True), np.array([float(r[i]) for i in order]), check_finite=False)
                if not np.isfinite(d).all():
                    break
                for i, change in zip(order, d, strict=True):
                    if change:
                        x[i] = Q(g.mpfr(x[i])+g.mpfr(float(change)))
                prev = peak

        self.fallbacks += 1
        # Partial pivoting keeps at most one band below the diagonal and two above it.
        size = 416*len(order)*(3*self.band+1)+1024*len(order)
        self.slow_bytes = max(self.slow_bytes, size)
        with _booked(self.budget, size):
            pos = {i: k for k, i in enumerate(order)}
            rows = []
            for i in order:
                self.check()
                rows.append([(pos[j], v) for j, v in self.rows[i].items() if j in pos])
            try:
                factors = mpfr_lu.factor(rows, precision=288, cancel=self.cancel)
                sol = mpfr_lu.solve(factors, [rhs[i] for i in order], cancel=self.cancel)
            except ValueError as exc:
                raise Refused('singular active solve') from exc
            del factors, rows
        x = dict(zip(order, map(Q, sol), strict=True))
        if max(map(abs, residual().values())) > tol:
            raise Refused('active residual')
        return x


def _box(initial, neighbours, faces, fixed, closed):
    lo, hi = initial.copy(), initial.copy()
    for f, (i, j, _) in enumerate(faces):
        if f in closed:
            continue
        if j is None:
            if f not in fixed:
                continue
            value = float(fixed[f])
        else:
            value = neighbours[j]
            lo[j] = min(lo[j], neighbours[i])
            hi[j] = max(hi[j], neighbours[i])
        lo[i] = min(lo[i], value)
        hi[i] = max(hi[i], value)
    return lo, hi


def _decay(ar, old, new, cap, temperature):
    before = [c*Q(float(e)/float(c)) for e, c in zip(old, cap, strict=True)]
    after = [c*Q(float(t)) for c, t in zip(cap, temperature, strict=True)]
    return [closed_owned._quadratic(ar, a, b, cap)['nonincrease'] for a, b in (
        (old, new), (old, [Q(float(e)) for e in new]), (before, after))]


class _Finish:
    def __init__(self, ar, old, cap, source, fixed, low_faces, low_T, high, residual, closed_faces=frozenset()):
        self.ar, self.check = ar, ar.check
        self.old, self.cap, self.fixed, self.closed_faces = old, cap, fixed, closed_faces
        self.closed = not fixed and not any(source)
        self.faces = low_faces
        self.high = np.asarray(high, dtype=float)
        if not np.isfinite(self.high).all():
            raise Refused('nonfinite HIGH')
        self.hq = [Q(float(f)) for f in self.high]
        self.capacity = np.array(cap, float)
        self.initial = np.array(old, float)/self.capacity
        load = [e+s for e, s in zip(old, source, strict=True)]
        hull = [e/c for e, c in zip(load, cap, strict=True)] + list(fixed.values())
        lower, upper = min(hull), max(hull)
        public = np.array(load, float)/self.capacity
        walls = list(map(float, fixed.values()))
        self.floor = min(public.min(), min(walls, default=inf))
        self.ceiling = max(public.max(), max(walls, default=-inf))
        lo, hi = _box(self.initial, low_T, low_faces, fixed, closed_faces)
        self.lo = np.maximum(lo, self.floor)
        self.hi = np.minimum(hi, self.ceiling)
        face_round = [Q(0)]*len(cap)
        for (i, j, _), fv in zip(low_faces, self.high, strict=True):
            half_u = Q(ulp(float(fv)))/2
            face_round[i] += half_u
            if j is not None:
                face_round[j] += half_u
        self.eps, self.box, self.limits, self.projected = [], [], [], []
        for i, (c, l, h) in enumerate(zip(cap, self.lo, self.hi, strict=True)):
            t_ulp = Q(ulp(max(abs(float(l)), abs(float(h)))))
            own = 2*t_ulp + face_round[i]/c
            eps_i = own if own > EPS else EPS
            self.eps.append(eps_i)
            l, h = Q(float(l)), Q(float(h))
            if closed_faces:    # a uniform cut-off part is its own box, and rounding can put that just past the bound
                l, h = min(l, upper), max(h, lower)
            left, right = c*max(l, lower), c*min(h, upper)
            if left > right:
                raise Refused('empty clamped box')
            self.box.append((left, right))
            self.limits.append((c*max(l-eps_i, lower), c*min(h+eps_i, upper)))
            self.projected.append((float(c*(l-eps_i))/float(c), float(c*(h+eps_i))/float(c)))
        self.eps_f = np.array([float(e) for e in self.eps])
        for f, ((i, j, _), amount) in enumerate(zip(low_faces, self.hq, strict=True)):
            if not amount:
                continue
            if j is None and f not in fixed:
                raise Refused('nonzero outward power')
            load[i] -= amount
            if j is not None:
                load[j] += amount
        self.stock = [e+r for e, r in zip(load, residual, strict=True)]
        self.op = None
        self.psi, self.sides = {}, {}      # the quick search's last potentials and held sides
        self._decay, self._retry = None, False
        self.stats = dict(solves=0, trees=0, cycles=0, nodes=0, flips=0, fallbacks=0,
                          active=0, factor=(0, 0, 0), slow_bytes=0)

    def public(self, energies):
        return np.array(energies, float)/self.capacity

    def admissible(self, stock, active, ideal, rounding, *, raw=False):
        if not raw:
            self._decay = None
        t = self.public(stock)
        if not np.isfinite(t).all():
            return False
        for i, (e, (l, h), (a, b)) in enumerate(zip(stock, self.limits, self.projected, strict=True)):
            if not (l <= e <= h and a <= t[i] <= b):
                return False
        for i, side in active.items():
            c = self.cap[i]
            eps_i = self.eps[i]
            target = self.box[i][int(side > 0)]/c
            cast = Q(float(stock[i]))/c
            public = Q(float(t[i]))
            envelope = (rounding[i]+abs(Q(float(stock[i]))-stock[i]))/c + abs(public-cast)
            if abs(ideal[i]/c-target) > eps_i or abs(public-target) > eps_i+envelope:
                return False
        lo, hi = _box(self.initial, t, self.faces, self.fixed, self.closed_faces)
        excess = np.maximum(lo-t, t-hi)
        misses = int(np.count_nonzero(excess > 1e-9))
        signs = _decay(self.ar, self.old, stock, self.cap, t) if self.closed else []
        if not raw and self.closed:
            self._decay = signs
        if not all(signs):
            return False
        self.stats.update(issued_1A=True, active_ok=True, active=len(active),
                          moving_misses=misses, decay=signs)
        return True

    def rebuild(self, psi, alternatives=False):
        stock = self.stock.copy()
        ideal = self.stock.copy()
        rounding = [Q(0)]*len(stock)
        flux = self.high.copy()
        choices = {}
        for f, i, j, weight in self.op.edges:
            self.check()
            shift = weight*(psi.get(i, 0)-psi.get(j, 0))
            if not shift:
                continue
            value = self.hq[f]-shift
            flux[f] = float(value)
            rounded = Q(float(flux[f]))
            error = value-rounded
            ideal[i] += shift
            stock[i] += shift+error
            rounding[i] += abs(error)
            if j is not None:
                ideal[j] -= shift
                stock[j] -= shift+error
                rounding[j] += abs(error)
                if alternatives and error:
                    alt = nextafter(flux[f], inf if error > 0 else -inf)
                    choices[f] = (alt, Q(alt)-rounded, abs(value-Q(alt))-abs(error))
        return flux, stock, ideal, rounding, choices

    def adjacent(self, state):
        flux, stock, ideal, rounding, choices = state
        moves = [[] for _ in stock]
        for f, (_, delta, _) in choices.items():
            self.check()
            i, j, _ = self.faces[f]
            moves[i].append((f, -delta))
            moves[j].append((f, delta))
        rows = {}
        for i, steps in enumerate(moves):
            row = _row(stock[i], steps, self.limits[i])
            if row is not None:
                rows[i] = row
        flips = _adjacent(rows, self.stats, self.check)
        for f in flips:
            prev = flux[f]
            flux[f], delta, change = choices[f]
            choices[f] = (prev, -delta, -change)
            i, j, _ = self.faces[f]
            stock[i] -= delta
            stock[j] += delta
            rounding[i] += change
            rounding[j] += change
        self.stats['flips'] = len(flips)
        return flips

    def membership(self, t):
        return (t > self.hi).astype(int)-(t < self.lo).astype(int)

    def outside(self, stock):
        return np.array([(e > h)-(e < l) for e, (l, h) in zip(stock, self.limits, strict=True)])

    def target(self, i, side):
        l, h = self.box[i]
        bound = l if side < 0 else h
        step = Q(ulp(float(bound)))
        return bound-side*min(step/16 if self._retry else step, (h-l)/2, self.cap[i]*self.eps[i]/2)

    def energies(self, psi):
        out = []
        for e, row in zip(self.stock, self.op.rows, strict=True):
            self.check()
            out.append(e+sum(v*psi[j] for j, v in row.items() if j in psi))
        return out

    def descend(self):
        """The side each cell is held at (-1 low, 1 high, 0 free), by a search that always ends.

        The smallest change of the transfers that keeps every cell in its box is a convex problem in the potentials
        psi: psi >= 0 where a cell is held low, psi <= 0 where it is held high. It starts from the quick search's last
        potentials. Every step lowers the same convex function, so no set of held cells comes back. If rounding ever
        brought one back, the search would stop with a refusal. Each step solves for the held cells and releases those
        whose potential would change sign, all together if that lowers the function, otherwise the first to reach zero.
        Then it also holds the cells outside their box on one side. The operator is an M-matrix, so their potentials
        start in the right direction.
        """
        op = self.op
        psi = {i: v for i, v in self.psi.items() if v*self.sides[i] < 0}
        side = np.zeros(len(self.cap), int)
        for i in psi:
            side[i] = self.sides[i]
        goal = {i: self.target(i, side[i]) for i in psi}
        energy, seen = self.energies(psi), set()

        def height(psi, energy):
            return sum(v*((energy[i]+self.stock[i])/2-goal[i]) for i, v in psi.items())

        while True:
            while psi:
                rest = {i: goal[i]-energy[i] for i in psi}
                # The potentials of an isolated group with every cell held can move together without moving heat. Move
                # them until one reaches zero.
                full = op.floating.copy()
                full[op.labels[side == 0]] = False
                for group in np.flatnonzero(full):
                    cells = [i for i in psi if op.labels[i] == group]
                    need = sum(rest[i] for i in cells)
                    way = 1 if need > 0 or (need == 0 and any(side[i] == 1 for i in cells)) else -1
                    shift = min((abs(psi[i]) for i in cells if side[i] == way), default=None)
                    if shift is None:
                        raise Refused('fully active floating component')
                    for i in cells:
                        psi[i] += way*shift
                        if not psi[i]:
                            del psi[i], rest[i]
                            side[i] = 0
                if not psi:
                    break
                step = op.solve(side != 0, rest)
                self.stats['solves'] += 1
                reach = {i: psi[i]/-d for i, d in step.items() if side[i]*(psi[i]+d) > 0}
                now = height(psi, energy) if reach else None
                for share in (Q(1), min(reach.values())) if reach else (Q(1),):
                    trial = {i: Q(g.mpfr(v+share*step[i])) for i, v in psi.items() if reach.get(i, 2) > share}
                    energy = self.energies(trial)
                    if not reach or height(trial, energy) < now:
                        break
                for i in psi.keys()-trial.keys():
                    side[i] = 0
                psi = trial
                if not reach:
                    break
            t = self.public(energy)
            off = np.where(side, 0, self.membership(t))
            # Dividing by the capacity can round a cell past its limit when its energy already meets the target.
            for i in map(int, np.flatnonzero(off)):
                if off[i]*(self.target(i, off[i])-energy[i]) >= 0:
                    off[i] = 0
            if not off.any():
                return side
            if side.tobytes() in seen:
                raise Refused('heat limits repeat a set of held cells')
            seen.add(side.tobytes())
            add = off == off[np.argmax(np.where(off, np.maximum(self.lo-t, t-self.hi), -inf))]
            side = np.where(add, off, side)
            for i in map(int, np.flatnonzero(add)):
                psi[i], goal[i] = Q(0), self.target(i, side[i])

    def arm(self, oracle, active, exact=False):
        op = self.op
        scale = op.diag/self.capacity
        seen = set()
        solves = r1 = 0
        shown = active
        if exact:       # also hold the cells whose miss the rounded temperature doesn't show, exactly at their limits
            active = np.where(shown, shown, self.outside(self.stock))
        while active.any():
            key = active.tobytes()
            if key in seen or solves == 64:
                return None
            seen.add(key)
            on = active != 0
            sides = {int(i): int(active[i]) for i in np.flatnonzero(on)}
            targets = {i: self.target(i, side) if shown[i] else self.limits[i][int(side > 0)]
                       for i, side in sides.items()}
            target_T = np.where(active > 0, self.hi, self.lo)
            energy = self.stock
            psi = {}
            while True:
                self.check()
                dp = op.solve(on, {i: e-energy[i] for i, e in targets.items()})
                solves += 1
                self.stats['solves'] += 1
                psi = {i: psi.get(i, 0)+dp[i] for i in sides}
                self.psi, self.sides = psi, sides
                if oracle:
                    energy = self.energies(psi)
                    t = np.array([float(e/c) for e, c in zip(energy, self.cap, strict=True)])
                else:
                    state = self.rebuild(psi)
                    energy = state[1]
                    t = self.public(energy)
                potential = np.zeros(len(t))
                for i, value in psi.items():
                    potential[i] = float(value)
                new = rounded = self.membership(t-scale*potential)
                if exact:
                    new = np.where(rounded, rounded, np.where(on, active*(active*potential < 0), self.outside(energy)))
                if not np.array_equal(active, new):
                    active, shown = new, rounded
                    break
                converged = (bool(np.all(np.abs(t[on]-target_T[on]) <= self.eps_f[on]))
                             and bool(np.all(self.lo-t <= self.eps_f))
                             and bool(np.all(t-self.hi <= self.eps_f))
                             and min(t) >= self.floor and max(t) <= self.ceiling)
                if converged or r1 == (32 if oracle else 5) or solves == 64:
                    if oracle:
                        state = self.rebuild(psi, alternatives=True)
                    flux, stock, ideal, rounding, choices = state
                    if self.admissible(stock, sides, ideal, rounding):
                        return flux, stock
                    if oracle:
                        flipped = set(self.adjacent(state))
                        if self.admissible(stock, sides, ideal, rounding):
                            return flux, stock
                        if self._retry and self.closed and self._decay == [True, False, False]:
                            # shortcut: single pass skips per-flip exact d0 check; if real steps overshoot to [F, T, T], try single flips
                            kept = 0
                            for f in sorted(choices):
                                self.check()
                                alt, delta, change = choices[f]
                                i, j, _ = self.faces[f]
                                ei, ej = stock[i], stock[j]
                                ni, nj = ei - delta, ej + delta
                                if not (self.limits[i][0] <= ni <= self.limits[i][1]
                                        and self.limits[j][0] <= nj <= self.limits[j][1]):
                                    continue
                                ci, cj = self.cap[i], self.cap[j]
                                fci, fcj = float(ci), float(cj)
                                if not ((Q(float(ni))**2 - Q(float(ei))**2)/ci + (Q(float(nj))**2 - Q(float(ej))**2)/cj < 0
                                        and ci*(Q(float(ni)/fci)**2 - Q(float(ei)/fci)**2) + cj*(Q(float(nj)/fcj)**2 - Q(float(ej)/fcj)**2) < 0):
                                    continue
                                flux[f], stock[i], stock[j] = alt, ni, nj
                                rounding[i] += change
                                rounding[j] += change
                                self.stats['flips'] += -1 if f in flipped else 1
                                kept += 1
                            if kept and self.admissible(stock, sides, ideal, rounding):
                                return flux, stock
                    return None
                r1 += 1
        return None

    def select(self, weights, dt, cancel):
        if self.admissible(self.stock, {}, None, None, raw=True):
            self.stats['arm'] = 'passthrough'
            return self.high, self.stock
        # The matrix arrays. Factors book their own memory. A meter reads the exact
        # rows and energies as they grow; without one they are booked here.
        n = len(self.cap)
        budget = self.ar.workspace.lease.budgets[0]
        amount = 256*(n+2*len(self.faces))+1024*n if METER.active(budget) else 65536*n
        with _booked(budget, amount):
            try:
                return self._limited(weights, dt, cancel, budget)
            finally:
                op, self.op = self.op, None
                if op is not None:
                    self.stats.update(fallbacks=op.fallbacks, factor=op.largest, slow_bytes=op.slow_bytes)
                    op.drop()

    def _limited(self, weights, dt, cancel, budget):
        self.op = _Laplacian(len(self.cap), self.faces, weights, dt, self.check, cancel, budget)
        error = ()      # the refusal's text only: the exception itself would keep this search's arrays alive

        def attempt(start, oracles=(False, True), exact=False):
            nonlocal error
            try:
                active = start()
            except Refused as exc:
                error = exc.args
                return None
            for oracle in oracles:
                try:
                    result = self.arm(oracle, active, exact)
                except Refused as exc:
                    error = exc.args
                    continue
                if result is not None:
                    self.stats['arm'] = 'exact_Q_flux' if oracle else 'issued_F'
                    return result
                error = ('no admissible inward issue',)
            return None

        # The quick search can repeat itself, or hold a whole isolated group. Then start from the one that always ends.
        shown = self.membership(self.public(self.stock))
        result = attempt(lambda: shown)
        if result is None and shown.any():
            result = attempt(self.descend)
        refusal = error
        if result is None and self.closed and self._decay == [True, False, False]:
            # ulp(bound)/16 lets the saved value round back to the old one while exact energy drops past what the remainder can add.
            self._retry = True
            result = attempt(self.descend, (True,))
            self._retry = False
        if result is None:      # the correction itself can bring out a hidden miss, so try this whatever the start shows
            result = attempt(lambda: shown, exact=True)
        if result is None:
            raise Refused(*refusal)
        return result


def _correct(ar, old, cap, dt, source, boundary, low_energy, low_faces, weights,
             low_T, high, ids, residual, cancel, closed):
    old, cap, src = [[Q(float(v)) for v in seq] for seq in (old, cap, source)]
    src = [Q(dt)*v for v in src]
    fixed, powers = {}, {}
    for f, fid in enumerate(ids):
        if fid in boundary:
            kind, value = boundary[fid]
            if kind == 'temperature':
                fixed[f] = Q(float(value))
            elif value:
                raise Refused('nonzero outward power')
            else:
                powers[f] = Q(0)
    if residual is None:
        load = [e+s for e, s in zip(old, src, strict=True)]
        residual = closed_owned._residual(ar, list(map(rational, low_energy)),
                                         [(i, j, rational(v)) for i, j, v in low_faces], load)
    else:
        residual = list(map(rational, residual))
    step = _Finish(ar, old, cap, src, fixed, low_faces, low_T, high, residual,
                   frozenset(f for f, fid in enumerate(ids) if fid in closed))
    flux, stock = step.select(weights, dt, cancel)
    step.stats['edited_faces'] = int(np.count_nonzero(flux != step.high))
    faces = [(i, j, Q(float(v))) for (i, j, _), v in zip(low_faces, flux, strict=True)]
    return (old, cap, stock, faces, ids, src, residual), fixed, powers, step.stats


def _join(args, layers):
    """Add the layers' own energy and exact transfers to a finished background. The residual stays the same."""
    old, cap, stock, faces, ids, src, residual = args
    combined = list(map(rational, layers.old))
    stock = [e+b-a for e, a, b in zip(combined, old, stock, strict=True)]
    for f, (i, j, amount) in enumerate(faces):
        if ids[f] in layers.moves:
            moved = rational(layers.moves[ids[f]])
            stock[i] -= moved
            stock[j] += moved
            faces[f] = i, j, amount+moved
    return combined, cap, stock, faces, ids, src, residual


class LayersOutside(ValueError):
    """Layer heat takes ``cells`` (positions in the call) out of range; ``faces`` are the layer faces they touch."""
    def __init__(self, cells, faces):
        super().__init__(f'Contact layers take cells {cells} outside the loaded range, through faces {", ".join(faces)}')
        self.cells, self.faces = cells, faces


class LayersUnplaced(ValueError):
    """Layer heat names ``faces`` that are not between two cells of this mesh."""
    def __init__(self, faces):
        super().__init__('Contact layers name faces that are not between two cells: '+', '.join(faces))
        self.faces = faces


def _outside(args, layers):
    """Cells outside the range of the loaded temperatures, and the layer faces that touch them."""
    old, cap, stock, faces, ids, src, _ = args
    base = old if layers.background is None else list(map(rational, layers.background))
    deltas = [Q(0)]*len(stock) if layers.delta is None else list(map(rational, layers.delta))
    loaded = [(e+s)/c for e, s, c in zip(base, src, cap, strict=True)]
    lower, upper = min(loaded), max(loaded)
    cells = [i for i, (e, d, c) in enumerate(zip(stock, deltas, cap, strict=True))
             if not lower <= (e-d)/c <= upper]
    return cells, [ids[f] for f, (i, j, _) in enumerate(faces)
                   if ids[f] in layers.moves and (i in cells or j in cells)]


def finish(old, capacity, dt, source, normalized_boundary, low_energy, low_faces,
           low_conductances, low_T, high_F, face_ids, *, low_residual=None,
           target, budget, cancel=None, _sealed_output=None, layers=None):
    """Return (issue owner, diagnostics). Never blend a failed closed candidate.

    With ``layers`` the inputs are the background alone, and the one issue holds both.
    """
    def check():
        _check(cancel)
        METER.tick(budget)
        return False

    check()
    n, nf = len(old), len(face_ids)
    with gmp_resources.OwnedWorkspace(budget, 65536, category='heat-inward', cancelled=cancel) as work:
        ar = finish_entry_arithmetic.Arithmetic(work, g, gmp_resources, n, nf, 1075, check)
        with g.context(precision=288):
            args, fixed, powers, info = _correct(ar, old, capacity, float(dt), source,
                normalized_boundary, low_energy, low_faces, low_conductances,
                low_T, high_F, face_ids, low_residual, cancel, frozenset() if layers is None else layers.closed)
            if layers is not None:
                args = _join(args, layers)
        ar.settle((args, fixed, powers))
        layer_bg = None if layers is None or layers.background is None else list(map(rational, layers.background))
        layer_delta = None if layers is None or layers.delta is None else list(map(rational, layers.delta))
        try:
            owner = finish_issue_owned.issue(*args, rational(target), fixed, powers, check,
                                             budget=budget, _sealed_output=_sealed_output,
                                             layer_background=layer_bg, layer_delta=layer_delta)
        except ValueError as error:
            cells, touching = ((), ()) if layers is None else _outside(args, layers)
            if not cells:
                raise
            raise LayersOutside(cells, touching) from error
        return owner, info
