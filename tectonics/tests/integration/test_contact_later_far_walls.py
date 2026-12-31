"""Multi-interval far-wall heat bounds and LaterBeyond contract checks."""
import math
import unittest
from unittest.mock import patch

import numpy as np
from scipy.integrate import quad
from scipy.linalg import solve_banded
from scipy.sparse import identity, lil_matrix
from scipy.sparse.linalg import splu
from scipy.special import erfc, erfcx, ndtr

from atlas_tectonics._private.integration.heat import contact_later_far_walls as fw
from atlas_tectonics._private.integration.heat import contact_outer, contact_score
from fractions import Fraction as Q
from atlas_tectonics._private.integration.heat.contact_layer import Refused
from .test_contact_reach import TOP, TURN, layer
from .test_contact_warmed import (
    C,
    CENTRE,
    D,
    FAR,
    HIGH,
    KELVIN,
    LOW,
    POWER,
    S,
    even,
    patches,
    rock,
    spans,
)


def _record(age=1):
    rec = layer()
    rec['age'] = age
    return rec


def _warmed_rock(scale=1.0):
    turn, left = -2.99e-6*scale, (-2.99e-6+68.039/6191e3)*scale

    def speed(x, y, z):
        mean = np.where(y < 0, left, turn)*(CENTRE[0]+150e3*x)
        wave = np.array([0, 1, -1.4, 1, 0])[np.rint((z+1)*2).astype(int)]
        return (
            -40.0*scale*(1-x)*(1-z*z)*(1-y*y),
            scale*(14.0*(1-abs(y))+mean/scale*abs(y)+4.0*wave*abs(y)),
            0*x,
        )

    return rock(speed)


def _boxes_multi(case, drift, powers, t0, n_int):
    """Exact 3D heat leaving ``case`` over [t0, n_int] for uniform drift and stage powers."""
    axis, ends = spans(case)
    side = 1 if case['wall'][1] == '+' else -1
    bell = lambda v: math.exp(-v*v/2)/math.sqrt(2*math.pi)
    rest = lambda v: v*ndtr(v)+bell(v)
    roots, weights = np.polynomial.legendre.leggauss(24)
    total = 0.0
    for m in range(int(t0), n_int):
        for r, w in zip((roots+1)/2, weights/2, strict=True):
            t = m+r*r
            dt = w*2*r
            for k in range(m+1):
                pk = powers[k]
                if pk == 0.0:
                    continue
                s_lo = t-min(t, float(k+1))
                s_hi = t-float(k)
                sr, sw = np.polynomial.legendre.leggauss(16)
                for sr_i, sw_i in zip((sr+1)/2, sw/2, strict=True):
                    sa, sb = math.sqrt(s_lo), math.sqrt(s_hi)
                    u = sa+(sb-sa)*sr_i
                    age = u*u
                    da = 2*u*(sb-sa)*sw_i
                    spread = math.sqrt(2*D*age)
                    if spread == 0.0:
                        continue
                    for box in np.ndindex(3, 2, 2):
                        part = 1.0
                        for a, half in enumerate(box):
                            low = CENTRE[a]+(half-(2 if a == 0 else 1))*150e3+drift[a]*age
                            wide = 150e3
                            if a == 0 and half == 0:
                                low, wide = 5891e3-300e3, 300e3
                            if a == axis:
                                at = CENTRE[a]+side*150e3
                                part *= side*(bell((at-low-wide)/spread)-bell((at-low)/spread))/spread
                            else:
                                part *= spread*np.subtract(*(np.subtract(*(rest((v-e)/spread) for v in ends[a][::-1])) for e in (low, low+wide)))
                        total += dt*da*part*pk
    return total*D*S


def _line_multi(powers, u_stages, j_stages, t0, n_int, h=5.0, steps_per_iv=400):
    """1D endless-wall FD flux (K m^2) over [t0, n_int] with stagewise drift and jump."""
    n = np.arange(-3000.0+h/2.0, 3000.0, h)
    k0 = len(n)//2
    e = np.zeros(len(n))
    out = 0.0
    for m in range(n_int):
        pk, uk, jk = powers[m], u_stages[m], j_stages[m]
        v = np.where(n < 0, uk+jk/2.0, uk-jk/2.0)
        warm = (n < 0)*pk
        ts = np.linspace(0.0, 1.0, steps_per_iv+1)**2
        lower, upper = -D/h**2-v/(2.0*h), -D/h**2+v/(2.0*h)
        for a, b in zip(ts[:-1], ts[1:], strict=True):
            dt = b-a
            for part in (1.0, 0.5):
                mat = np.zeros((3, len(n)))
                mat[0, 1:], mat[1], mat[2, :-1] = (
                    part*dt*upper[:-1],
                    1.0+part*dt*2.0*D/h**2,
                    part*dt*lower[1:],
                )
                mat[1, 0] += part*dt*lower[0]
                mat[1, -1] += part*dt*upper[-1]
                done = solve_banded((1, 1), mat, e+part*dt*warm)
            middle, e = done, 2.0*done-e
            if m >= t0:
                out += dt*D*(middle[k0-1]-middle[k0])/h
    return out


def _wedge_2d_fd(u_n=0.0, u_x=0.0, n_int=2, h=50.0, length=2000.0, steps_per_iv=80):
    """2D masked 3*pi/2 wedge Crank-Nicolson excess flux (divided by D) per interval."""
    xs = np.arange(-length+h/2.0, length, h)
    ns = np.arange(-length+h/2.0, length, h)
    nx, nn = len(xs), len(ns)
    ix0, in0 = nx//2, nn//2
    xx, nn_g = np.meshgrid(xs, ns, indexing='ij')
    active = ~((xx < 0) & (nn_g < 0))
    warm = ((xx > 0) & (nn_g < 0)).astype(float)
    idx_map = -np.ones((nx, nn), dtype=int)
    pts = np.argwhere(active)
    for k, (i, j) in enumerate(pts):
        idx_map[i, j] = k
    m = len(pts)
    mat_a = lil_matrix((m, m))
    rhs_src = np.zeros(m)
    wall_pairs = []
    for k, (i, j) in enumerate(pts):
        rhs_src[k] = warm[i, j]
        diag = 0.0
        for di, dj, vel in ((-1, 0, u_x), (1, 0, u_x), (0, -1, u_n), (0, 1, u_n)):
            ni, nj = i+di, j+dj
            if 0 <= ni < nx and 0 <= nj < nn and active[ni, nj]:
                sgn = di if di else dj
                coeff = D/(h*h)-sgn*vel/(2.0*h)
                mat_a[k, idx_map[ni, nj]] += coeff
                diag -= coeff
        mat_a[k, k] = diag
        if i >= ix0 and j == in0-1:
            wall_pairs.append((k, idx_map[i, in0]))
    mat_a = mat_a.tocsc()
    eye = identity(m, format='csc')
    mat_f = lil_matrix((nn, nn))
    for j in range(nn):
        diag = 0.0
        for dj in (-1, 1):
            if 0 <= j+dj < nn:
                coeff = D/(h*h)-dj*u_n/(2.0*h)
                mat_f[j, j+dj] += coeff
                diag -= coeff
        mat_f[j, j] = diag
    mat_f = mat_f.tocsc()
    eye_f = identity(nn, format='csc')
    tw, tf, wf = np.zeros(m), np.zeros(nn), (ns < 0).astype(float)
    out = []
    for _ in range(n_int):
        ts = np.linspace(0.0, 1.0, steps_per_iv+1)**2
        ex = 0.0
        for a, b in zip(ts[:-1], ts[1:], strict=True):
            dt = b-a
            fac_w = splu((eye-0.5*dt*mat_a).tocsc())
            twn = fac_w.solve((eye+0.5*dt*mat_a)@tw+dt*rhs_src)
            mw = 0.5*(tw+twn)
            fac_f = splu((eye_f-0.5*dt*mat_f).tocsc())
            tfn = fac_f.solve((eye_f+0.5*dt*mat_f)@tf+dt*wf)
            mf = 0.5*(tf+tfn)
            ex += dt*(sum(D*(mw[km]-mw[kp])/h for km, kp in wall_pairs)*h-D*(mf[in0-1]-mf[in0])/h*length)
            tw, tf = twn, tfn
        out.append(ex/D)
    return out


class LaterFarWalls(unittest.TestCase):
    def test_q2_subdivision_and_hull_exactness(self):
        rng = np.random.default_rng(7)
        ctrl = rng.normal(size=(3, 3, 3, 3))
        sub = fw.q2_box_hull(ctrl, ((0.2, 0.7), (0.0, 0.4), (0.5, 1.0)))
        us = np.linspace(0.2, 0.7, 9)
        vs = np.linspace(0.0, 0.4, 9)
        ws = np.linspace(0.5, 1.0, 9)
        uu, vv, ww = np.meshgrid(us, vs, ws, indexing='ij')

        def bern(t, i):
            return ((1-t)**2, 2*t*(1-t), t**2)[i]

        vals = sum(
            ctrl[:, i, j, k][:, None, None, None]*bern(uu, i)*bern(vv, j)*bern(ww, k)
            for i in range(3) for j in range(3) for k in range(3)
        )
        for comp in range(3):
            self.assertLessEqual(sub[comp].min(), vals[comp].min()+1e-12)
            self.assertGreaterEqual(sub[comp].max(), vals[comp].max()-1e-12)

    def test_refuses_bad_arguments(self):
        st = rock(even(0.0, 0.0, 0.0))
        still = lambda right, x, y, z: (0.0, 0.0, 0.0)
        with self.assertRaises(Refused):
            fw.LaterBeyond(_record(0), st, (), turns=(0.0, TURN), plates=still)
        with self.assertRaises(Refused):
            fw.LaterBeyond(_record(1), st, (), turns=(0.0, TURN, 2*TURN), plates=still)
        with self.assertRaises(Refused):
            fw.LaterBeyond(_record(1), st, (st,), turns=(0.0, TURN), plates=still)
        with self.assertRaises(Refused):
            fw.LaterBeyond(_record(1), st, (st,), turns=None, plates=still)
        with self.assertRaises(Refused):
            fw.LaterBeyond(_record(1), st, (st,), turns=(0.0, TURN, 2*TURN), plates=(still,))
        plain = fw.LaterBeyond(_record(1), st, (st,), turns=(0.0, TURN, 2*TURN))
        with self.assertRaises(Refused):
            plain.warmed(dict(wall='y+', x_m=HIGH, z_m=FAR))
        case = dict(wall='y+', x_m=HIGH, z_m=FAR, window=(1.0, 2.0), target='end')
        plain(case)
        self.assertEqual(plain.guessed, {'end'})
        lb = fw.LaterBeyond(_record(1), st, (st,), turns=(0.0, TURN, 2*TURN), plates=still)
        with self.assertRaises(Refused):
            lb(dict(wall='x+', y_m=(-5.0, 5.0), span_m=FAR, target='cross'))
        with self.assertRaises(Refused):
            lb(dict(wall='x+', y_m=(0.0, 100.0), span_m=FAR, target='zero'))

    def test_uniform_drift_matches_boxes_multi(self):
        with patch.object(fw, '_CORNER', (0.0, 0.0)):
            for drift in ((0.0, 0.0, 0.0), (0.0, -40.0, 20.0), (0.0, 18.0, -25.0)):
                st = rock(even(*drift))
                lb = fw.LaterBeyond(
                    _record(1), st, (st,),
                    turns=(0.0, TURN, 2*TURN),
                    plates=lambda right, x, y, z, d=drift: d,
                    entry_k=0.0,
                )
                for case in patches():
                    for since_birth, t0 in ((False, 1), (True, 0)):
                        heat, error = lb.warmed(case, since_birth=since_birth)
                        true = _boxes_multi(case, drift, (POWER, POWER), t0, 2)
                        with self.subTest(drift=drift, since_birth=since_birth, **case):
                            self.assertLessEqual(abs(heat-true), error)
                            self.assertLess(abs(heat-true), 2e-5*true)
                            axis_c = 'xyz'.index(case['wall'][0])
                            out_c = 1.0 if case['wall'][1] == '+' else -1.0
                            is_base = axis_c != 0 and (case.get('x_m') or case['span_m'])[0] < CENTRE[0]
                            if not (is_base and out_c*drift[axis_c] > 0.0):
                                self.assertLess(error, 1e-3*true)

    def test_line_multi_drift_jump_and_o_j2_remainder(self):
        root = math.sqrt(math.pi*D)
        for pw, us, js, t0, ni in [
            ((1.0,), (0.0,), (20.0,), 0, 1),
            ((1.0,), (50.0,), (20.0,), 0, 1),
            ((1.0,), (-50.0,), (-20.0,), 0, 1),
            ((1.0, 1.0), (60.0, 60.0), (25.0, 25.0), 1, 2),
            ((1.0, 1.0), (-60.0, -60.0), (25.0, 25.0), 1, 2),
            ((1.0, 1.0), (-50.0, -25.0), (20.0, -10.0), 1, 2),
            ((1.0, 1.0), (-50.0, -25.0), (20.0, 10.0), 0, 2),
        ]:
            fd = _line_multi(pw, us, js, t0, ni)
            bk = fw._flux_drift_exact(D, pw, us, t0, ni)+fw._flux_jump_1st_order_drift(D, pw, us, js, t0, ni)
            j_max = max(abs(x) for x in js)
            u_max = max(abs(x) for x in us)
            lively = float(erfcx(-u_max*math.sqrt(float(ni)/D)))
            bnd = (j_max**2/(24.0*root))*0.4*(float(ni)**2.5)*lively
            with self.subTest(us=us, js=js, t0=t0, ni=ni):
                self.assertLessEqual(abs(fd-bk), bnd)
        # Spatially varying U(z), j(z) across a single patch.
        st = rock(lambda x, y, z: (0*x, -30.0+15.0*z, 0*x))
        plates = lambda right, x, y, z: (0.0, -36.0+12.0*(z/150e3), 0.0)
        lb = fw.LaterBeyond(_record(1), st, (st,), turns=(0.0, TURN, 2*TURN), plates=plates, entry_k=0.0)
        heat, err = lb.warmed(dict(wall='y+', x_m=HIGH, z_m=FAR))
        same = fw.LaterBeyond(
            _record(1), st, (st,), turns=(0.0, TURN, 2*TURN),
            plates=lambda right, x, y, z: (0.0, -30.0+15.0*(z/150e3), 0.0),
            entry_k=0.0,
        ).warmed(dict(wall='y+', x_m=HIGH, z_m=FAR))[0]
        self.assertGreater(err, 0.0)
        self.assertGreater(abs(heat-same), 1e-4*heat)

    def test_m0_bar_stages_strict_and_d2p_bound(self):
        from atlas_tectonics._private.integration.heat import contact_later_tile_bound as ltb
        for s0, s1 in ((0.0, 1.0), (0.0, 2.0), (1.0, 2.0), (0.5, 1.5)):
            h_u = 0.05
            mx = 0.0
            for u in (-60.0, 0.0, 30.0, 60.0):
                ys = np.linspace(-3000.0, 3000.0, 1201)
                d2 = (ltb._p_u(ys, s0, s1, u+h_u)-2*ltb._p_u(ys, s0, s1, u)+ltb._p_u(ys, s0, s1, u-h_u))/h_u**2
                mx = max(mx, float(np.abs(d2).max()))
            bnd = (s1-s0)*fw._C_H3/D
            self.assertLessEqual(mx, bnd)
        edges = ltb._volterra_panels(1.0, 2)
        centres = (-40.0, -15.0)
        bar = fw._m0_bar_stages(D, edges, 1.0, centres)
        y_chk = np.linspace(-4000.0, 4000.0, 801)
        for j in range(len(edges)-1):
            u = 0.5*(edges[j]+edges[j+1])
            tau = 2.0-u
            t_start = max(tau, 1.0)
            acc = np.zeros_like(y_chk)
            for k in range(int(math.floor(t_start)), 2):
                ta, tb = max(t_start, float(k)), min(2.0, float(k+1))
                if tb <= ta:
                    continue
                a_stk = float(fw._disp(float(k), np.array([tau]), centres)[0])
                acc += ltb._p_u(y_chk+a_stk+centres[k]*(tau-float(k)), ta-tau, tb-tau, centres[k])
            self.assertGreaterEqual(bar[j]+1e-12, float(np.abs(acc).max()))

    def test_wedge_drift_bound_and_sign_changing_edge(self):
        rest = _wedge_2d_fd(0.0, 0.0, n_int=2, h=50.0, length=2000.0, steps_per_iv=80)
        for un, ux in ((40.0, 0.0), (-40.0, 0.0), (0.0, 40.0), (0.0, -40.0), (0.0, -140.0), (-40.0, -40.0)):
            fd_v = _wedge_2d_fd(un, ux, n_int=2, h=50.0, length=2000.0, steps_per_iv=80)
            for t0 in (0, 1):
                fd_diff = abs(sum(fd_v[t0:])-sum(rest[t0:]))
                lin = sum(fw._corner_lin_weight(t0, 2, k) for k in range(2))*float(contact_outer._CORNER[1])*(un/math.sqrt(D))
                err = fw._beside_multi(
                    (un/math.sqrt(D), un/math.sqrt(D)),
                    (0.0,)*2,
                    (0.0,)*2,
                    (abs(ux)/math.sqrt(D),)*2,
                    0.0,
                    (1.0, 1.0),
                    t0,
                    2,
                )
                with self.subTest(un=un, ux=ux, t0=t0):
                    self.assertGreaterEqual(err, abs(sum(fd_v[t0:])-sum(rest[t0:])-lin))
                    self.assertGreater(err+abs(lin)+1e-12, fd_diff)
        # Sign-changing flow along the block edge: (-50, 0, +40) and (+50, 0, -40).
        for low, high in ((-50.0, 40.0), (50.0, -40.0)):
            asked = []

            def spy(paces, jump, off, along, turn, powers, t0, n_int, *, inward_only=None, pace_abs_max=None, lin_wts=None):
                asked.append((paces, jump, off, along, inward_only, pace_abs_max))
                return 0.0

            st = rock(lambda x, y, z, low=low, high=high: (0*x, low+(high-low)*np.clip(z, 0, 1), 0*x))
            lb = fw.LaterBeyond(_record(1), st, (st,), turns=(0.0, TURN, 2*TURN), plates=lambda *_: (0.0, 0.0, 0.0), entry_k=0.0)
            with patch.object(fw, '_beside_multi', spy):
                lb.warmed(dict(wall='y+', x_m=LOW, z_m=FAR))
            self.assertEqual(len(asked), 32)
            # Segment 17 crosses 0 (rock in [-2.1875, +0.625] or [+2.1875, -0.625], plate 0):
            # exact Q2 segment mean is -+0.390625, inward_only is False, pace_abs_max is 1.09375.
            want_mean = -0.390625 if low < high else 0.390625
            self.assertAlmostEqual(asked[17][0][0]*math.sqrt(D), want_mean, places=6)
            self.assertEqual(asked[17][4], [False, False])
            self.assertAlmostEqual(asked[17][5][0]*math.sqrt(D), 1.09375, places=6)

    def test_seam_cut_10cm_and_entering_rock(self):
        power = np.zeros((2, 2, 2))
        power[:, :, 0] = POWER
        st = rock(even(0.0, 0.0, 0.0), power)
        still = lambda right, x, y, z: (0.0, 0.0, 0.0)
        lb = fw.LaterBeyond(_record(1), st, (st,), turns=(0.0, TURN, 2*TURN), plates=still, entry_k=0.0)
        heat, err = lb.warmed(dict(wall='y+', x_m=HIGH, z_m=(0.1, FAR[1])))
        self.assertEqual(heat, 0.0)
        edge = KELVIN*C*150e3*D/(4.0*math.pi)*sum(fw._corner_weight(1, 2, k) for k in range(2))
        self.assertGreater(err, edge)
        # Entering rock: lower half returns None when entry_k is None; >0 adds positive bound.
        no_ek = fw.LaterBeyond(_record(1), rock(lambda x, y, z: (3.0*(1-x)/2, 0*x, 0*x)), (rock(lambda x, y, z: (3.0*(1-x)/2, 0*x, 0*x)),), turns=(0.0, TURN, 2*TURN), plates=still)
        self.assertIsNone(no_ek.warmed(dict(wall='y+', x_m=LOW, z_m=FAR))[1])
        self.assertIsNotNone(no_ek.warmed(dict(wall='y+', x_m=HIGH, z_m=FAR))[1])
        with_ek = fw.LaterBeyond(_record(1), no_ek.interior, no_ek.prior_stages, turns=(0.0, TURN, 2*TURN), plates=still, entry_k=3.0)
        e0 = fw.LaterBeyond(_record(1), no_ek.interior, no_ek.prior_stages, turns=(0.0, TURN, 2*TURN), plates=still, entry_k=0.0).warmed(dict(wall='y+', x_m=LOW, z_m=FAR))[1]
        self.assertGreater(with_ek.warmed(dict(wall='y+', x_m=LOW, z_m=FAR))[1], e0)
        # Regression: positive vx only on oy=1 (y > 0) / oz=1 (z > 0) must raise
        # the isolated strays*entry_k*fastest term (strays=1e12 minus strays=0).
        st_y0 = rock(even(0.0, 0.0, 0.0), 0.0)
        st_y1 = rock(lambda x, y, z: (np.where(y > 0, 80.0, 0.0)*(1-x), 0*x, 0*x), 0.0)
        st_z1 = rock(lambda x, y, z: (np.where(z > 0, 80.0, 0.0)*(1-x), 0*x, 0*x), 0.0)
        for st_cur, case in (
            (st_y1, dict(wall='y+', x_m=LOW, z_m=FAR)),
            (st_z1, dict(wall='z+', y_m=(60e3, 150e3), span_m=LOW)),
        ):
            deltas = []
            for st_in in (st_y0, st_cur):
                with patch.object(fw, '_strays_n', lambda *_: 0.0):
                    e0 = fw.LaterBeyond(_record(1), st_in, (st_in,), turns=(0.0, TURN, 2*TURN), plates=still, entry_k=5.0).warmed(case)[1]
                with patch.object(fw, '_strays_n', lambda *_: 1e12):
                    e1 = fw.LaterBeyond(_record(1), st_in, (st_in,), turns=(0.0, TURN, 2*TURN), plates=still, entry_k=5.0).warmed(case)[1]
                deltas.append(e1-e0)
            self.assertGreater(deltas[1], deltas[0])
        near = 100.0
        true_cut = C*KELVIN*150e3*quad(
            lambda t: sum(
                quad(lambda s: D/(2*math.sqrt(math.pi))*(math.exp(-near**2/(4*D*s))/math.sqrt(math.pi)-near/(2*math.sqrt(D*s))*erfc(near/(2*math.sqrt(D*s)))), t-min(t, k+1), t-k)[0]
                for k in range(2)
            ),
            1.0, 2.0,
        )[0]
        _, err_cut = lb.warmed(dict(wall='y+', x_m=HIGH, z_m=(0.0, near)))
        self.assertGreater(err_cut, true_cut)

    def test_strays_and_most_factor(self):
        slow, fast = (fw._strays_n([v, 0.0, 0.0], (150e3, 150e3), 2) for v in (0.0, 900.0))
        self.assertLess(slow, 1e-6*150e3**2*math.sqrt(D/math.pi))
        self.assertGreater(fast, 150e3**2*50.0)
        st = rock(lambda x, y, z: (4.0*(1-x)/2, 30.0+0*x, 0*x))
        plates = lambda right, x, y, z: (0.0, 30.0, 0.0)
        errs = []
        called_count = []
        orig_count = fw._count

        def spy_count(*args):
            val = orig_count(*args)
            called_count.append((args, val))
            return val

        for stray in (0.0, 1e12):
            with patch.object(fw, '_strays_n', lambda *_, s=stray: s), \
                 patch.object(fw, '_count', side_effect=spy_count):
                errs.append(fw.LaterBeyond(_record(1), st, (st,), turns=(0.0, TURN, 2*TURN), plates=plates, entry_k=5.0).warmed(dict(wall='y+', x_m=LOW, z_m=FAR))[1])
        self.assertEqual(len(called_count), 4)  # each stage suffix, twice
        self.assertTrue(called_count[0][0][3])
        want_most = called_count[0][1]
        self.assertGreaterEqual(errs[1]-errs[0], C*want_most*1e12*KELVIN)

    def test_later_beyond_booking_scale_and_contact_score(self):
        st = _warmed_rock(1.0)
        plates = contact_outer.rigid(_record(1), TOP, TURN)
        lb = fw.LaterBeyond(_record(1), st, (st,), turns=(0.0, TURN, 2*TURN), plates=plates, entry_k=2.3e-4)
        case = dict(wall='y+', x_m=HIGH, z_m=FAR, window=(1.0, 2.0), target='w')
        heat = lb(case)
        wh, we = lb.warmed(case)
        self.assertEqual(heat, wh)
        self.assertFalse(lb.guessed)
        self.assertGreaterEqual(lb.error_j['w'], we)
        sc = lb.scale_j(case)
        self.assertAlmostEqual(sc, max(0.0, abs(wh)-we), places=6)
        no_ek = fw.LaterBeyond(_record(1), st, (st,), turns=(0.0, TURN, 2*TURN), plates=plates)
        self.assertIsNone(no_ek.scale_j(dict(wall='y+', x_m=LOW, z_m=FAR, target='low')))
        # The scores take its error and scale. Uses the Joined fixture.
        from .test_contact_score import Joined, outputs
        built = Joined().built()
        heat_q, sc_q = Q(round(heat)), Q(round(sc))
        trial = type('Trial', (), dict(
            booked=dict(W=dict(w=heat_q), dX={}, dS={}, I={}, dI={}),
            streams=type('S', (), dict(m={}, ports={}, charge_j={}))(),
            carried=type('Cr', (), dict(bound={}))(),
            outside=lb,
        ))()
        rows = outputs('one', built, trial=trial, scales=dict(w=sc_q))
        self.assertEqual(rows['one', 'wall', 'w']['scale_j'], sc_q)
        self.assertTrue(rows['one', 'wall', 'w']['terms']['outside'].bound)

    def test_warmed_rock_all_14_patches_under_limit(self):
        st1 = _warmed_rock(1.0)
        sth = _warmed_rock(0.5)
        p1 = contact_outer.rigid(_record(1), TOP, TURN)
        ph = contact_outer.rigid(_record(1), 0.5*TOP, 0.5*TURN)
        y_neg, y_pos = (-150e3, -60e3), (60e3, 150e3)
        uniq_14 = [
            ('y- low', dict(wall='y-', x_m=LOW, z_m=FAR)),
            ('y- high', dict(wall='y-', x_m=HIGH, z_m=FAR)),
            ('y+ low', dict(wall='y+', x_m=LOW, z_m=FAR)),
            ('y+ high', dict(wall='y+', x_m=HIGH, z_m=FAR)),
            ('x+ y<0', dict(wall='x+', y_m=y_neg, span_m=FAR)),
            ('x+ y>0', dict(wall='x+', y_m=y_pos, span_m=FAR)),
            ('z- lo y<0', dict(wall='z-', y_m=y_neg, span_m=LOW)),
            ('z- hi y<0', dict(wall='z-', y_m=y_neg, span_m=HIGH)),
            ('z- lo y>0', dict(wall='z-', y_m=y_pos, span_m=LOW)),
            ('z- hi y>0', dict(wall='z-', y_m=y_pos, span_m=HIGH)),
            ('z+ lo y<0', dict(wall='z+', y_m=y_neg, span_m=LOW)),
            ('z+ hi y<0', dict(wall='z+', y_m=y_neg, span_m=HIGH)),
            ('z+ lo y>0', dict(wall='z+', y_m=y_pos, span_m=LOW)),
            ('z+ hi y>0', dict(wall='z+', y_m=y_pos, span_m=HIGH)),
        ]
        for label, prior, cur, plates_arg, turns, sb in [
            ('repeat', (st1,), st1, (p1, p1), (0.0, TURN, 2*TURN), False),
            ('sb2', (st1,), st1, (p1, p1), (0.0, TURN, 2*TURN), True),
            ('half_st1', (st1,), sth, (p1, ph), (0.0, TURN, 1.5*TURN), False),
        ]:
            lb = fw.LaterBeyond(_record(1), cur, prior, turns=turns, plates=plates_arg, entry_k=2.3e-4)
            for name, case in uniq_14:
                heat, err = lb.warmed(case, since_birth=sb)
                s_heat = abs(heat)-err
                with self.subTest(run=label, patch=name):
                    self.assertGreater(s_heat, 0.0)
                    if label != 'half_st1':
                        self.assertLess(err, 1e-3*s_heat)

    def test_linear_speed_1d_and_n_rescaling_invariance(self):
        # 1D linear velocity u(n) = slope * n vanishing at the wall n = 0.
        def line_linear(slope, t0, n_int, h=5.0, steps_per_iv=400):
            n = np.arange(-3000.0+h/2.0, 3000.0, h)
            k0 = len(n)//2
            v = np.where(n < 0, slope*n, 0.0)
            warm = (n < 0)*1.0
            e = np.zeros(len(n))
            out = 0.0
            for m in range(n_int):
                ts = np.linspace(0.0, 1.0, steps_per_iv+1)**2
                lower, upper = -D/h**2-v/(2.0*h), -D/h**2+v/(2.0*h)
                for a, b in zip(ts[:-1], ts[1:], strict=True):
                    dt = b-a
                    for part in (1.0, 0.5):
                        mat = np.zeros((3, len(n)))
                        mat[0, 1:], mat[1], mat[2, :-1] = (
                            part*dt*upper[:-1],
                            1.0+part*dt*2.0*D/h**2,
                            part*dt*lower[1:],
                        )
                        mat[1, 0] += part*dt*lower[0]
                        mat[1, -1] += part*dt*upper[-1]
                        done = solve_banded((1, 1), mat, e+part*dt*warm)
                    middle, e = done, 2.0*done-e
                    if m >= t0:
                        out += dt*D*(middle[k0-1]-middle[k0])/h
            return out

        power_arr = np.zeros((2, 2, 2))
        power_arr[1, 1, 1] = POWER
        case = dict(wall='y+', x_m=HIGH, z_m=FAR)
        still = lambda *_: (0.0, 0.0, 0.0)
        for slope in (1e-5, 1e-4, 3e-4):
            st = rock(lambda x, y, z, s=slope: (0*x, s*150e3*(y-1.0), 0*x), power_arr)
            # Zero-speed edge reference with same corner geometry; isolate linear-slope shift.
            st0 = rock(even(0.0, 0.0, 0.0), power_arr)
            lb = fw.LaterBeyond(_record(1), st, (st,), turns=(0.0, TURN, 2*TURN), plates=still, entry_k=0.0)
            lb0 = fw.LaterBeyond(_record(1), st0, (st0,), turns=(0.0, TURN, 2*TURN), plates=still, entry_k=0.0)
            for since_birth, t0 in ((False, 1), (True, 0)):
                h_s, e_s = lb.warmed(case, since_birth=since_birth)
                h_0, _ = lb0.warmed(case, since_birth=since_birth)
                true_diff = (line_linear(slope, t0, 2)-line_linear(0.0, t0, 2))*C*KELVIN*150e3**2
                with self.subTest(slope=slope, since_birth=since_birth):
                    self.assertLessEqual(abs((h_s-h_0)-true_diff), e_s)

        # N-rescaling invariance for _beside_multi: N equal intervals match N^2 * _beside_multi_1(sqrt(N)*args).
        for n_int in (2, 3):
            sq = math.sqrt(float(n_int))
            p, j, o, al, tu = -0.15, 0.02, 0.01, 0.03, 0.004
            b_n = fw._beside_multi((p,)*n_int, (j,)*n_int, (o,)*n_int, (al,)*n_int, tu, (1.0,)*n_int, 0, n_int)
            b_1 = fw._beside_multi((p*sq,), (j*sq,), (o*sq,), (al*sq,), tu*sq, (1.0,), 0, 1)
            with self.subTest(n_int=n_int):
                self.assertAlmostEqual(b_n/(n_int**2*b_1), 1.0, places=10)

        # N-rescaling invariance for _leaves_multi (no entry_k/trench, uniform power & scaled plate).
        for n_int in (2, 3):
            sq = math.sqrt(float(n_int))
            base_sp = (0.0, -30.0, 12.0)
            st1 = rock(even(*base_sp))
            st1.middle = (0.0, 0.0, 0.0)
            stn = rock(even(*(v/sq for v in base_sp)))
            stn.step = tuple(s*sq for s in st1.step)
            stn.middle = (0.0, 0.0, 0.0)
            xm_1 = (0.0, st1.step[0])
            zm_1 = (0.0, st1.step[2])
            xm_n = (0.0, stn.step[0])
            zm_n = (0.0, stn.step[2])
            p1 = lambda *_, v=base_sp: v
            pn = lambda *_, v=tuple(x/sq for x in base_sp): v
            # Direct _leaves_multi call for N=1 vs N=n_int (since LaterBeyond refuses age=0).
            h1, e1 = fw._leaves_multi((st1,), (fw._speeds(st1),), (p1,), 1, True, [xm_1, (st1.step[1],)*2, zm_1], 0.0, 0, 1)
            sp_n = (fw._speeds(stn),)*n_int
            hn, en = fw._leaves_multi((stn,)*n_int, sp_n, (pn,)*n_int, 1, True, [xm_n, (stn.step[1],)*2, zm_n], 0.0, 0, n_int)
            scale_t = float(n_int)**2.5
            with self.subTest(leaves_scale=n_int):
                self.assertAlmostEqual(hn/(scale_t*h1), 1.0, places=5)
                self.assertLessEqual(en/(scale_t*e1), 1.05)

    def test_alternating_octant_cut_face_corner_meet(self):
        # Stage 0 lights (0,1,1), stage 1 lights (0,1,0): sum |P| matches across z,
        # so stagewise signed equality must NOT skip _meet on y+ HIGH cut at z = 140 km.
        p0 = np.zeros((2, 2, 2))
        p0[0, 1, 1] = POWER
        p1 = np.zeros((2, 2, 2))
        p1[0, 1, 0] = POWER
        st0 = rock(even(0.0, 0.0, 0.0), p0)
        st1 = rock(even(0.0, 0.0, 0.0), p1)
        still = lambda *_: (0.0, 0.0, 0.0)
        case = dict(wall='y+', x_m=HIGH, z_m=(0.0, 140e3))
        lb = fw.LaterBeyond(_record(1), st1, (st0,), turns=(0.0, TURN, 2*TURN), plates=still, entry_k=0.0)
        _, err = lb.warmed(case)
        meet_min = C*KELVIN*(D**1.5/(2.0*math.pi**1.5))*(4.0/15.0)*(2.0**2.5-3.0)
        self.assertGreaterEqual(err, meet_min)

    def test_flux_jump_since_birth_stage_kink_and_leaves_abs(self):
        # (a) Stage boundary r + s = 1 kink on since_birth with alternating U_k.
        got = fw._flux_jump_1st_order_drift(D, (1.0, 1.0), (136.0, -136.0), (20.0, 20.0), 0, 2)
        p48, w48 = np.polynomial.legendre.leggauss(48)

        def gl_sub(a, b):
            sa, sb = math.sqrt(a), math.sqrt(b)
            ang = (math.pi/4.0)*(p48+1.0)
            u = sa+(sb-sa)*np.sin(ang)**2
            du = (sb-sa)*(math.pi/4.0)*w48*np.sin(2.0*ang)
            return u*u, 2.0*u*du

        from scipy.special import erf as sp_erf
        ref = 0.0
        for m in range(2):
            rs, drs = gl_sub(float(m), float(m+1))
            for r, dr in zip(rs, drs, strict=True):
                rf = float(r)
                s_end = 2.0-rf
                cuts = [0.0]+([1.0-rf] if m == 0 and 0.0 < 1.0-rf < s_end else [])+[s_end]
                ss_l, dss_l = zip(*(gl_sub(a, b) for a, b in zip(cuts[:-1], cuts[1:], strict=True)), strict=True)
                ss, dss = np.concatenate(ss_l), np.concatenate(dss_l)
                b = np.array([float(fw._disp(rf+float(si), np.array([rf]), (136.0, -136.0))[0]) for si in ss])
                inner = 0.0
                for k in range(m+1):
                    aa, daa = gl_sub(rf-min(rf, float(k+1)), rf-float(k))
                    a = fw._disp(rf, rf-aa, (136.0, -136.0))
                    sm, am = ss[:, None], aa[None, :]
                    ad, bd = a[None, :], b[:, None]
                    denom = am+sm
                    var = 2.0*D*am*sm/denom
                    mu = (sm*ad-am*bd)/denom
                    sq_2v = np.sqrt(2.0*var)
                    kern = (1.0/(16.0*math.pi*D*sm*np.sqrt(sm*am)))*(
                        2.0*var*np.exp(-(ad*ad/(4.0*D*am)+bd*bd/(4.0*D*sm)))
                        +(mu+bd)*math.sqrt(math.pi)*sq_2v*np.exp(-((ad+bd)**2)/(4.0*D*denom))*sp_erf(mu/sq_2v)
                    )
                    inner += float(dss@(kern@daa))
                ref += float(dr)*20.0*inner
        wall_heat = fw._flux_drift_exact(D, (1.0, 1.0), (136.0, -136.0), 0, 2)
        self.assertLess(abs(got-ref)/wall_heat, 1e-9)

        # (b) Opposite-sign leaves_1d and leaves_edges still charge 1e-6 * leaves_abs.
        # y+ high with only (1,1,1) lit has 4 edges of length 150e3, so _edge_drift_exact=-25*150e3 cancels leaves_1d=+100*area.
        pwr = np.zeros((2, 2, 2))
        pwr[1, 1, 1] = POWER
        st = rock(even(0.0, 0.0, 0.0), pwr)
        still = lambda *_: (0.0, 0.0, 0.0)
        def _mock_ret(val):
            return lambda *a, return_abs=False, **kw: (val, abs(val)) if return_abs else val

        with patch.object(fw, '_flux_drift_exact', side_effect=_mock_ret(100.0)), \
             patch.object(fw, '_flux_jump_1st_order_drift', side_effect=_mock_ret(0.0)), \
             patch.object(fw, '_edge_drift_exact', side_effect=_mock_ret(-25.0*150e3)):
            h_c, e_c = fw._leaves_multi((st, st), (fw._speeds(st), fw._speeds(st)), (still, still), 1, True, [HIGH, (150e3, 150e3), FAR], 0.0, 1, 2)
            with patch.object(fw, '_edge_drift_exact', side_effect=_mock_ret(0.0)):
                _, e_0 = fw._leaves_multi((st, st), (fw._speeds(st), fw._speeds(st)), (still, still), 1, True, [HIGH, (150e3, 150e3), FAR], 0.0, 1, 2)
        self.assertLess(abs(h_c), 1e-12*150e3**2*100.0)
        self.assertGreaterEqual(e_c-e_0, 1e-6*150e3**2*100.0-1e-6)

    def test_cross_seam_deep_halo_fast_and_slip(self):
        # Zero velocity on own octant (z >= 0); fast slip/normal only across z = 0 seam (z < 0).
        st0 = rock(even(0.0, 0.0, 0.0))
        sth = rock(lambda x, y, z: (0*x, np.where(z < 0, 40.0, 0.0), np.where(z < 0, 50.0, 0.0)))
        still = lambda *_: (0.0, 0.0, 0.0)
        case = dict(wall='y+', x_m=HIGH, z_m=FAR)
        _, e0 = fw.LaterBeyond(_record(1), st0, (st0,), turns=(0.0, TURN, 2*TURN), plates=still, entry_k=0.0).warmed(case)
        _, eh = fw.LaterBeyond(_record(1), sth, (sth,), turns=(0.0, TURN, 2*TURN), plates=still, entry_k=0.0).warmed(case)
        self.assertGreater(eh, 1.5*e0)

    def test_later_beyond_moves_away_and_split_scales(self):
        st0 = rock(even(0.0, 10.0, 0.0))
        st1 = rock(even(0.0, 20.0, 0.0))
        still = lambda *_: (0.0, 0.0, 0.0)
        lb = fw.LaterBeyond(_record(1), st1, (st0,), turns=(0.0, TURN, 2*TURN), plates=still, entry_k=0.0)
        want_m0 = 1.25**3*10.0
        want_m1 = 1.25**3*20.0
        self.assertAlmostEqual(lb.prior_moves, want_m0, places=9)
        self.assertAlmostEqual(lb.moves, want_m1, places=9)
        self.assertAlmostEqual(lb.total_moves, want_m0+want_m1, places=9)
        self.assertEqual(len(lb.spreads), 2)
        self.assertEqual(lb.turns, (0.0, float(TURN), float(2*TURN)))
        # Patch clears trench geometrically (y_m >= 10 m) yet fails away - total_moves <= 0.
        with self.assertRaises(Refused):
            lb(dict(wall='x+', y_m=(10.0, 100.0), span_m=FAR, target='too_near'))
        # scale_j(..., result=...) must NOT call warmed.
        with patch.object(lb, 'warmed', side_effect=AssertionError('should not call warmed')):
            self.assertEqual(lb.scale_j(result=(100.0, 25.0)), 75.0)
            self.assertEqual(lb.scale_j(result=(-100.0, 25.0)), 75.0)
            self.assertIsNone(lb.scale_j(result=(100.0, None)))
        # Split-face scales() aggregates signed heat_j across patches with the same target.
        lb_s = fw.LaterBeyond(_record(1), st0, (st0,), turns=(0.0, TURN, 2*TURN), plates=still, entry_k=0.0)
        c_pos = dict(wall='y+', x_m=HIGH, z_m=FAR, target='split')
        c_neg = dict(wall='y-', x_m=HIGH, z_m=FAR, target='split')
        h_a, e_a = lb_s.warmed(c_pos)
        h_b, e_b = lb_s.warmed(c_neg)
        with patch.object(lb_s, 'warmed', side_effect=[(h_a, e_a), (-0.4*h_b, e_b)]):
            out_a = lb_s(c_pos)
            out_b = lb_s(c_neg)
        self.assertAlmostEqual(lb_s.heat_j['split'], out_a+out_b, places=6)
        with patch.object(lb_s, 'warmed', side_effect=AssertionError('scales must not re-run warmed')):
            sc_map = lb_s.scales()
        self.assertAlmostEqual(sc_map['split'], max(0.0, abs(out_a+out_b)-lb_s.error_j['split']), places=6)

    def test_multistage_alternating_outer_quadrature_and_hoisted_weights(self):
        from scipy.special import erf as sp_erf
        from scipy.special import erfc as sp_erfc

        def gl_lin(lo, hi, n):
            p, w = np.polynomial.legendre.leggauss(n)
            return 0.5*(lo+hi)+0.5*(hi-lo)*p, 0.5*(hi-lo)*w

        def trig_u(m, n):
            p, w = np.polynomial.legendre.leggauss(n)
            th = (math.pi/4.0)*(p+1.0)
            return float(m)+np.sin(th)**2, (math.pi/4.0)*np.sin(2.0*th)*w

        def u_pan(s0, s1, n, split_at=None):
            if s1 <= s0:
                return np.array([]), np.array([])
            cuts = [float(s0)]
            base = float(s0) if s0 > 0.0 else (float(split_at) if split_at and 0.0 < split_at < s1 else 0.0)
            if base > 0.0:
                if s0 == 0.0:
                    cuts.append(base)
                cur = 4.0*base
                while cur < float(s1):
                    cuts.append(cur)
                    cur *= 4.0
            cuts.append(float(s1))
            us, dus = zip(*(gl_lin(math.sqrt(a), math.sqrt(b), n) for a, b in zip(cuts[:-1], cuts[1:], strict=True)), strict=True)
            return np.concatenate(us), np.concatenate(dus)

        def k_uv(rf, s_a, a_a, u_seq):
            ad = fw._disp(rf, rf-a_a, u_seq)
            bd = fw._disp(rf+s_a, np.full_like(s_a, rf), u_seq)
            denom = a_a+s_a
            var = 2.0*D*a_a*s_a/denom
            mu = (s_a*ad-a_a*bd)/denom
            sq_2v = np.sqrt(2.0*var)
            e_ab = np.exp(-(ad*ad/(4.0*D*a_a)+bd*bd/(4.0*D*s_a)))
            e_sum = np.exp(-((ad+bd)**2)/(4.0*D*denom))
            return (1.0/(4.0*math.pi*D*denom))*(4.0*D*a_a*e_ab+(ad+bd)*math.sqrt(math.pi)*sq_2v*e_sum*sp_erf(mu/sq_2v))

        def ref_fj(p_seq, u_seq, j_seq, t0, n_int, n_out=32, n_in=24):
            tot = 0.0
            for m in range(n_int):
                jm = j_seq[m]
                if jm == 0.0:
                    continue
                rs, drs = trig_u(m, n_out)
                for r, dr in zip(rs, drs, strict=True):
                    rf = float(r)
                    s0, s1 = max(float(t0)-rf, 0.0), float(n_int)-rf
                    if s1 <= s0:
                        continue
                    cuts = [s0]+[float(j)-rf for j in range(m+1, n_int) if s0 < float(j)-rf < s1]+[s1]
                    inner = 0.0
                    for k in range(m+1):
                        pk = p_seq[k]
                        if pk == 0.0:
                            continue
                        a_lo, a_hi = rf-min(rf, float(k+1)), rf-float(k)
                        for sa, sb in zip(cuts[:-1], cuts[1:], strict=True):
                            if sa == 0.0 and a_lo == 0.0:
                                u_hi, v_hi = math.sqrt(sb), math.sqrt(a_hi)
                                mm = min(u_hi, v_hi)
                                x, wx = gl_lin(0.0, mm, n_in)
                                t, wt = gl_lin(0.0, 1.0, n_in)
                                xx, tt = x[:, None], t[None, :]
                                ww = (wx[:, None]*wt[None, :])*xx
                                val = float(np.sum(ww*k_uv(rf, xx*xx, (tt*xx)**2, u_seq)))
                                val += float(np.sum(ww*k_uv(rf, (tt*xx)**2, xx*xx, u_seq)))
                                if u_hi > mm:
                                    uu, duu = u_pan(mm*mm, u_hi*u_hi, n_in)
                                    vv, dvv = gl_lin(0.0, mm, n_in)
                                    val += float(np.sum((duu[:, None]*dvv[None, :])*k_uv(rf, (uu*uu)[:, None], (vv*vv)[None, :], u_seq)))
                                elif v_hi > mm:
                                    vv, dvv = u_pan(mm*mm, v_hi*v_hi, n_in)
                                    uu, duu = gl_lin(0.0, mm, n_in)
                                    val += float(np.sum((duu[:, None]*dvv[None, :])*k_uv(rf, (uu*uu)[:, None], (vv*vv)[None, :], u_seq)))
                            else:
                                uu, duu = u_pan(sa, sb, n_in, split_at=(a_lo if sa == 0.0 else None))
                                vv, dvv = u_pan(a_lo, a_hi, n_in, split_at=(sa if a_lo == 0.0 else None))
                                val = float(np.sum((duu[:, None]*dvv[None, :])*k_uv(rf, (uu*uu)[:, None], (vv*vv)[None, :], u_seq)))
                            inner += pk*val
                    tot += float(dr)*jm*inner
            return tot

        def ref_fd(p_seq, u_seq, t0, n_int, n=32):
            tot = 0.0
            for m in range(t0, n_int):
                ts, dts = trig_u(m, n)
                for ti, dti in zip(ts, dts, strict=True):
                    t = float(ti)
                    for k in range(m+1):
                        pk = p_seq[k]
                        if pk == 0.0:
                            continue
                        uu, duu = u_pan(t-min(t, float(k+1)), t-float(k), n)
                        ss = uu*uu
                        a = fw._disp(t, t-ss, u_seq)
                        tot += float(dti)*pk*float(duu@np.exp(-a*a/(4.0*D*ss)))*math.sqrt(D/math.pi)
            return tot

        def ref_ed(c_seq, u_seq, p_seq, t0, n_int, n=32):
            tot = 0.0
            for m in range(t0, n_int):
                ts, dts = trig_u(m, n)
                for ti, dti in zip(ts, dts, strict=True):
                    t = float(ti)
                    for k in range(m+1):
                        ck = c_seq[k]
                        if ck == 0.0:
                            continue
                        uu, duu = u_pan(t-min(t, float(k+1)), t-float(k), n)
                        ss = uu*uu
                        an = fw._disp(t, t-ss, u_seq)
                        ap = fw._disp(t, t-ss, p_seq)
                        v = -ap/np.sqrt(2.0*D*ss)
                        rv = 0.5*v*sp_erfc(-v/math.sqrt(2.0))+np.exp(-0.5*v*v)/math.sqrt(2.0*math.pi)
                        tot += float(dti)*ck*float(duu@(2.0*uu*(D/math.sqrt(2.0*math.pi))*np.exp(-an*an/(4.0*D*ss))*rv))
            return tot

        u_alt = (136.0, -136.0, 136.0)
        j_alt = (90.0, -90.0, 90.0)
        got_fj = fw._flux_jump_1st_order_drift(D, (1.0, 1.0, 1.0), u_alt, j_alt, 1, 3)
        want_fj = ref_fj((1.0, 1.0, 1.0), u_alt, j_alt, 1, 3)
        self.assertLess(abs(got_fj-want_fj)/abs(want_fj), 1e-10)

        got_fd = fw._flux_drift_exact(D, (1.0, 1.0, 1.0), u_alt, 1, 3)
        want_fd = ref_fd((1.0, 1.0, 1.0), u_alt, 1, 3)
        # Dyadic outer grading on k = m - 1 omits [0, eps] (sin^2(eps) = 8.98e-12), bounded by _quad_err_flux_drift.
        self.assertLess(abs(got_fd-want_fd)/abs(want_fd), 1e-11)
        self.assertLess(abs(got_fd-want_fd), fw._quad_err_flux_drift(D, (1.0, 1.0, 1.0), u_alt, 1, 3))

        # High-speed alternating drift with active stage-1 source only.
        u_hi = (1000.0, -1000.0, 1000.0)
        got_fj_hi = fw._flux_jump_1st_order_drift(D, (0.0, 1.0, 0.0), u_hi, j_alt, 1, 3)
        want_fj_hi = ref_fj((0.0, 1.0, 0.0), u_hi, j_alt, 1, 3)
        self.assertLess(abs(got_fj_hi-want_fj_hi)/abs(want_fj_hi), 1e-9)

        got_fd_hi = fw._flux_drift_exact(D, (0.0, 1.0, 0.0), u_hi, 1, 3)
        want_fd_hi = ref_fd((0.0, 1.0, 0.0), u_hi, 1, 3)
        # Dyadic outer grading on k = m - 1 omits [0, eps] (sin^2(eps) = 8.98e-12), bounded by _quad_err_flux_drift.
        self.assertLess(abs(got_fd_hi-want_fd_hi)/abs(want_fd_hi), 1e-11)
        self.assertLess(abs(got_fd_hi-want_fd_hi), fw._quad_err_flux_drift(D, (0.0, 1.0, 0.0), u_hi, 1, 3))

        got_ed_hi = fw._edge_drift_exact(D, (0.0, 1.0, 0.0), u_hi, u_hi, 1, 3)
        want_ed_hi = ref_ed((0.0, 1.0, 0.0), u_hi, u_hi, 1, 3)
        self.assertLess(abs(got_ed_hi-want_ed_hi)/abs(want_ed_hi), 1e-10)

        # _corner_lin_weight must be hoisted once per stage in _leaves_multi.
        calls = 0
        orig_clw = fw._corner_lin_weight

        def spy_clw(*args):
            nonlocal calls
            calls += 1
            return orig_clw(*args)

        st0 = rock(even(0.0, 0.0, 0.0), np.full((2, 2, 2), POWER))
        still = lambda *_: (0.0, 0.0, 0.0)
        with patch.object(fw, '_corner_lin_weight', side_effect=spy_clw):
            fw._leaves_multi((st0, st0), (fw._speeds(st0), fw._speeds(st0)), (still, still), 1, True, [HIGH, (150e3, 150e3), FAR], 0.0, 1, 2)
        self.assertEqual(calls, 2)

    def test_dyadic_outer_log_branch_and_low_speed_switch(self):
        from scipy.integrate import quad
        from scipy.special import exp1

        # Exact s0^2 log(s0) branch-point case on _edge_drift_exact (k=m-1, D=1, u=(0, 0.85)).
        def edge_exact_integrand(th, c=0.85):
            s0 = math.sin(th)**2
            q = 0.25*(c*s0)**2

            def ant(s):
                return s*math.exp(-q/s)-q*float(exp1(q/s))

            return math.sin(2.0*th)*(ant(1.0+s0)-ant(s0))/(2.0*math.pi)

        ref_edge, _ = quad(edge_exact_integrand, 0.0, math.pi/2.0, epsabs=1e-14, epsrel=1e-13)
        got_edge = fw._edge_drift_exact(1.0, (1.0, 0.0), (0.0, 0.85), (0.0, 0.0), 1, 2)
        self.assertLess(abs(got_edge-ref_edge), fw._quad_err_edge_drift(1.0, (1.0, 0.0), (0.0, 0.85), (0.0, 0.0), 1, 2))
        self.assertLess(abs(got_edge-ref_edge)/abs(ref_edge), 1e-7)

        # Low-speed switch at pe=1e-4 and pe=1e-2 must avoid D/(2u) cancellation (rel < 1e-13).
        for pe in (1e-4, 1e-3, 1e-2):
            u = pe*math.sqrt(D)
            got = fw._flux_drift_inner_closed(D, 0.0, u, 0.0, 1.0)
            want, _ = quad(lambda s, u=u: D*math.exp(-(u*s)**2/(4.0*D*s))/math.sqrt(4.0*math.pi*D*s), 0.0, 1.0, epsabs=1e-14, epsrel=1e-13)
            self.assertLess(abs(got-want)/want, 1e-13)

        # Verify dyadic outer helper weight sum and endpoint separation.
        ts, dts = fw._gl_trig_dyadic(1, 16, left_k=fw._TRIG_DYAD_K, right_k=fw._TRIG_DYAD_K)
        self.assertAlmostEqual(float(np.sum(dts)), 1.0-2.0*fw._TRIG_TAIL_SIN2, places=12)
        self.assertGreater(float(np.min(ts-1.0)), 0.0)
        self.assertGreater(float(np.min(2.0-ts)), 0.0)

        # Verify _flux_drift_exact bound on k == m - 1 (zero and nonzero adjacent drift).
        for u_seq in ((0.0, 0.0), (0.0, 1.5)):
            got_f = fw._flux_drift_exact(1.0, (1.0, 0.0), u_seq, 1, 2)
            want_f, _ = quad(
                lambda th, u_seq=u_seq: math.sin(2.0*th)*fw._flux_drift_inner_closed(
                    1.0, u_seq[1]*math.sin(th)**2, 0.0, math.sin(th)**2, 1.0+math.sin(th)**2,
                ),
                0.0, math.pi/2.0, epsabs=1e-14, epsrel=1e-13,
            )
            bnd_f = fw._quad_err_flux_drift(1.0, (1.0, 0.0), u_seq, 1, 2)
            self.assertLess(abs(got_f-want_f), bnd_f)

    def test_narrow_seam_change_by_stage(self):
        w = 36.125
        still = lambda *_: (0.0, 0.0, 0.0)
        rec = _record(age=1)

        def run_case(st0, st1, wall, spm, ym):
            b = fw.LaterBeyond(rec, st0, (st1,), turns=(0.0, 0.0, 0.0), plates=[still, still], entry_k=0.0)
            return b.warmed({'wall': wall, 'span_m': spm, 'y_m': ym})

        # (a) Narrow patch beside y=0 with equal powers across y=0 on both X and Z walls.
        st_w = _warmed_rock()
        for wall, spm in (('x+', FAR), ('z+', LOW), ('z+', HIGH)):
            h, e = run_case(st_w, st_w, wall, spm, (0.0, w))
            self.assertLess(e/abs(h), 0.05, msg=f'{wall} {spm[0]:.0f} narrowed seam too wide')

        st_eq = rock(even(0.0, 0.0, 0.0), np.full((2, 2, 2), POWER))
        for wall, spm in (('x+', FAR), ('z+', LOW), ('z+', HIGH)):
            h, e = run_case(st_eq, st_eq, wall, spm, (0.0, w))
            self.assertLess(e/abs(h), 1e-4, msg=f'{wall} {spm[0]:.0f} equal seam should vanish')

        # (b) Multi-stage differing powers across y=0 (keep x-halves matched so _meet is zero).
        def y_pair(p_here, p_other):
            arr = np.full((2, 2, 2), p_here)
            arr[:, 0, :] = p_other
            return rock(even(0.0, 0.0, 0.0), arr)

        h_eq, e_eq = run_case(y_pair(POWER, POWER), y_pair(POWER, POWER), 'z+', HIGH, (0.0, w))
        _, e_q = run_case(y_pair(POWER, POWER), y_pair(POWER, 0.75*POWER), 'z+', HIGH, (0.0, w))
        _, e_s0 = run_case(y_pair(POWER, 0.5*POWER), y_pair(POWER, POWER), 'z+', HIGH, (0.0, w))
        _, e_s1 = run_case(y_pair(POWER, POWER), y_pair(POWER, 0.5*POWER), 'z+', HIGH, (0.0, w))
        _, e_opp = run_case(y_pair(POWER, POWER), y_pair(POWER, -POWER), 'z+', HIGH, (0.0, w))
        self.assertLess(e_eq/abs(h_eq), 1e-4)
        # The later source has less time to diffuse across the seam.
        self.assertGreater(e_s0, e_eq)
        self.assertGreater(e_s1, e_s0)
        # Subtracting two nonzero-diff cases cancels the constant outer (x=+, y=0) _meet corner term.
        self.assertAlmostEqual((e_opp-e_s1)/(e_s1-e_q), 6.0, delta=1e-3)
        # Opposite-sign jump (|Delta P| = 2*P > warm = P) exceeds the 1*warm seam scale.
        _, e_both = run_case(y_pair(POWER, -POWER), y_pair(POWER, -POWER), 'z+', HIGH, (0.0, w))
        # Keep the earlier jump fixed within each difference and cancel the corner on both sides.
        _, e_q0 = run_case(y_pair(POWER, 0.75*POWER), y_pair(POWER, POWER), 'z+', HIGH, (0.0, w))
        _, b_s0 = run_case(y_pair(POWER, 0.5*POWER), y_pair(POWER, -POWER), 'z+', HIGH, (0.0, w))
        self.assertAlmostEqual((e_both-b_s0)/(e_s0-e_q0), 6.0, delta=1e-3)
        self.assertGreater(e_both/abs(h_eq), 20.0)

        # (c) Free outer end charges max_k |P_here[k]|; base end keeps 2.0*warm.
        _, e_free_lo = run_case(y_pair(0.2*POWER, 0.2*POWER), y_pair(0.2*POWER, 0.2*POWER), 'x+', FAR, (150e3-w, 150e3))
        _, e_free_hi = run_case(y_pair(0.2*POWER, POWER), y_pair(0.2*POWER, POWER), 'x+', FAR, (150e3-w, 150e3))
        self.assertAlmostEqual(e_free_hi/e_free_lo, 1.0, delta=1e-2)

        _, e_base_lo = run_case(y_pair(0.2*POWER, 0.2*POWER), y_pair(0.2*POWER, 0.2*POWER), 'z+', (5891e3, 5891e3+w), (75e3, 150e3))
        _, e_base_hi = run_case(y_pair(0.2*POWER, POWER), y_pair(0.2*POWER, POWER), 'z+', (5891e3, 5891e3+w), (75e3, 150e3))
        self.assertGreater(e_base_hi/e_base_lo, 4.5)

    def test_x_plus_normal_gradient_not_charged_as_wall_jump(self):
        w = 36.125
        still = lambda *_: (0.0, 0.0, 0.0)
        rec = _record(age=1)

        def eval_xp(st):
            b = fw.LaterBeyond(rec, st, (st,), turns=(0.0, 0.0, 0.0), plates=[still, still], entry_k=0.0)
            return b.warmed({'wall': 'x+', 'span_m': FAR, 'y_m': (0.0, w)})

        # Narrow X+ patch on warmed flow: removing dn_var from jumps_sub/fast drops e/|h| well below 0.005.
        h_w, e_w = eval_xp(_warmed_rock())
        self.assertLess(e_w/abs(h_w), 0.005)

        # Pure normal velocity gradient vanishing at the wall (in_wall == out_s == 0): charged via spread, not jump.
        st_grad = rock(lambda x, y, z: (-40.0*(1.0-x), 0.0*x, 0.0*x), np.full((2, 2, 2), POWER))
        h_g, e_g = eval_xp(st_grad)
        self.assertLess(e_g/abs(h_g), 0.001)

        # Genuine wall jump (in_wall = 1.8 m/iv, out_s = 0) stays charged in full.
        st_jump = rock(lambda x, y, z: (1.8+0.0*x, 0.0*x, 0.0*x), np.full((2, 2, 2), POWER))
        _, e_j = eval_xp(st_jump)
        self.assertGreater(e_j, 500.0*e_g)

    def test_jump_cache_bit_exact_n2_n3_cap_miss_and_budget(self):
        """0-ULP parity vs pre-change binary64 outputs (n_int=2,3), LaterTrial forwarding, and RevocableOwner lifecycle."""
        from copy import copy
        import struct
        from types import SimpleNamespace
        from atlas_shared.execution.budgets import WorkBudget
        from atlas_shared.execution.owner import RevocableOwner
        from atlas_tectonics._private.integration.heat import contact_build, contact_interior, contact_tiles

        fhex = lambda pair: tuple(struct.pack('<d', x).hex() for x in pair)
        d = float(fw.DIFFUSED)
        # Pre-change binary64 (<d) reference outputs captured on dev808.
        pre_change = {
            'n2_t1': (d, (1.2e-6, -0.7e-6), (12.5, -8.3), (3.4, -2.1), 1, 2,
                      ('8d249316865963be', '57c61dbef0449e3e')),
            'n2_t0': (d, (1.2e-6, -0.7e-6), (12.5, -8.3), (3.4, -2.1), 0, 2,
                      ('1a0ce90de8618d3e', '6c58f2c38ab0a73e')),
            'n3_t1': (d, (1.2e-6, -0.7e-6, 0.95e-6), (12.5, -8.3, 5.7), (3.4, -2.1, 1.8), 1, 3,
                      ('357103f478626e3e', 'dd867c0ec328b13e')),
            'n3_t0': (d, (1.2e-6, -0.7e-6, 0.95e-6), (12.5, -8.3, 5.7), (3.4, -2.1, 1.8), 0, 3,
                      ('cf5847e873e8943e', '7941ee40cc6fb53e')),
        }

        # 1) Pre-change 0-ULP parity across cached, uncached (jump_cache=None), and cap-saturated (max=2) modes.
        shared_n2, shared_n3 = {}, {}
        for name, (dd, pw, us, js, t0, n_int, want_hex) in pre_change.items():
            cache = shared_n2 if n_int == 2 else shared_n3
            got_cached = fw._flux_jump_1st_order_drift(dd, pw, us, js, t0, n_int, return_abs=True, jump_cache=cache)
            got_uncached = fw._flux_jump_1st_order_drift(dd, pw, us, js, t0, n_int, return_abs=True, jump_cache=None)
            self.assertEqual(fhex(got_cached), want_hex, msg=f'cached mismatch on {name}')
            self.assertEqual(fhex(got_uncached), want_hex, msg=f'uncached mismatch on {name}')
            with patch.object(fw, '_JUMP_CACHE_MAX_ENTRIES', 2):
                tiny = {}
                got_capped = fw._flux_jump_1st_order_drift(dd, pw, us, js, t0, n_int, return_abs=True, jump_cache=tiny)
                self.assertEqual(len(tiny), 2)
                self.assertEqual(fhex(got_capped), want_hex, msg=f'capped mismatch on {name}')
        self.assertTrue(all(not v.flags.writeable for v in shared_n2.values()))
        self.assertTrue(all(not v.flags.writeable for v in shared_n3.values()))

        # 2) Cache-miss negative control: perturbed u_stages misses and matches uncached 0-ULP.
        before_len = len(shared_n2)
        u_pert = (12.5 + 1e-3, -8.3)
        miss_cached = fw._flux_jump_1st_order_drift(
            d, (1.2e-6, -0.7e-6), u_pert, (3.4, -2.1), 1, 2, return_abs=True, jump_cache=shared_n2)
        miss_uncached = fw._flux_jump_1st_order_drift(
            d, (1.2e-6, -0.7e-6), u_pert, (3.4, -2.1), 1, 2, return_abs=True, jump_cache=None)
        self.assertGreater(len(shared_n2), before_len)
        self.assertEqual(fhex(miss_cached), fhex(miss_uncached))

        # 3) LaterBeyond default uncached (None), explicit {} hit count (since_birth=False -> True), and alike sharing.
        st = rock(lambda x, y, z: (1.8+0.0*x, 0.0*x, 0.0*x), np.full((2, 2, 2), POWER))
        still = lambda *_: (0.0, 0.0, 0.0)
        rec = _record(age=1)
        patch_xp = {'wall': 'x+', 'span_m': FAR, 'y_m': (0.0, 36.125)}
        lb = fw.LaterBeyond(rec, st, (st,), turns=(0.0, 0.0, 0.0), plates=[still, still], entry_k=0.0, jump_cache={})
        lb_uncached = fw.LaterBeyond(rec, st, (st,), turns=(0.0, 0.0, 0.0), plates=[still, still], entry_k=0.0)
        self.assertIsNone(lb_uncached._jump_cache)

        orig_duffy = fw._rect_duffy_uv
        duffy_calls = []

        def spy_duffy(*args, **kwargs):
            duffy_calls.append(1)
            return orig_duffy(*args, **kwargs)

        with patch.object(fw, '_rect_duffy_uv', spy_duffy):
            r_cur = lb.warmed(patch_xp, since_birth=False)
            n_cur = len(duffy_calls)
            duffy_calls.clear()
            r_birth = lb.warmed(patch_xp, since_birth=True)
            n_birth = len(duffy_calls)
            duffy_calls.clear()
            alike = copy(lb)
            alike.stages = tuple(copy(s) for s in lb.stages)
            alike.entry_k = 12.5
            for s in alike.stages:
                s.power = np.asarray(s.power, float) * 0.5
            r_alike = alike.warmed(patch_xp, since_birth=False)
            n_alike = len(duffy_calls)

        self.assertGreater(n_cur, 0)
        self.assertLess(n_birth, n_cur)
        self.assertEqual(n_alike, 0)
        self.assertIs(alike._jump_cache, lb._jump_cache)
        self.assertEqual(fhex(r_cur), fhex(lb_uncached.warmed(patch_xp, since_birth=False)))
        self.assertEqual(fhex(r_birth), fhex(lb_uncached.warmed(patch_xp, since_birth=True)))
        alike_unc = copy(lb_uncached)
        alike_unc.stages = alike.stages
        alike_unc.entry_k = alike.entry_k
        self.assertEqual(fhex(r_alike), fhex(alike_unc.warmed(patch_xp, since_birth=False)))

        # 4) Real LaterTrial.solve -> LaterBeyond._jump_cache forwarding (both default None and explicit dict).
        self.assertIsNone(contact_tiles.LaterTrial.jump_cache)
        real_trial = contact_tiles.LaterTrial.__new__(contact_tiles.LaterTrial)
        real_trial.interior = st
        real_trial.prior_interiors = (st,)
        real_trial.prior_profile = None
        real_trial.turns = (0.0, 0.0)
        real_trial.prior_travel = 0.0
        real_trial.incoming = None
        real_trial.cancel = None
        real_trial.birth_entry = None
        forwarded = []

        def fake_run(self_t, *args, **kwargs):
            forwarded.append(kwargs['outside'])
            return 'ok'

        solve_graph = {'cells': []}
        with (patch.object(contact_interior, 'CarriedSheet', return_value=SimpleNamespace()),
              patch.object(contact_tiles, 'continuation_walls', return_value=([], [])),
              patch.object(contact_tiles.LaterTrial, '_run', fake_run)):
            real_trial.solve(rec, 0.0, 0.0, None, solve_graph, None, {}, {}, {})
            self.assertIsInstance(forwarded[-1], fw.LaterBeyond)
            self.assertIsNone(forwarded[-1]._jump_cache)
            shared_trial_cache = {}
            real_trial.jump_cache = shared_trial_cache
            real_trial.solve(rec, 0.0, 0.0, None, solve_graph, None, {}, {}, {})
            self.assertIs(forwarded[-1]._jump_cache, shared_trial_cache)

        # 5) WorkBudget + RevocableOwner admission, mandatory-priority revocation, existing-owner fallback, and cleanup.
        events = []

        class _FakeLease:
            def __init__(self, budget):
                self.budgets = (budget,)
                self.count = 0

            def resize(self, n):
                events.append(('resize', n, self.budgets[0].reserved_bytes))
                self.count = n

        def run_produce_probe(max_bytes, *, on_build=None, pre_owner=False, use_lease=True):
            events.clear()
            budget = WorkBudget(max_bytes) if use_lease else None
            lease = _FakeLease(budget) if use_lease else None
            seen = {}
            fake_trial = SimpleNamespace(outside=SimpleNamespace(_jump_cache=None))

            def fake_from_stage(*args, **kwargs):
                return fake_trial

            def fake_build(*args, **kwargs):
                seen['jump_cache'] = fake_trial.jump_cache
                seen['reserved_during'] = None if budget is None else budget.reserved_bytes
                seen['categories_during'] = None if budget is None else dict(budget.statistics()['categories'])
                if fake_trial.jump_cache is not None:
                    fake_trial.jump_cache[('k',)] = np.zeros(4, dtype=np.float64)
                    fake_trial.outside._jump_cache = fake_trial.jump_cache
                if on_build is not None:
                    on_build(budget, fake_trial, seen)
                raise Refused('probe stop')

            layers = {'active': {'g1': {
                'age': 1,
                'layers': {'c1': {'plates': ('p0', 'p1'), 'layer': {'age': 1, 'opening': (1, 2, 3)}}},
            }}, 'retained_origins': {}, 'next_origin_rounding_k': ['0', '1']}
            mesh = SimpleNamespace(_compact=SimpleNamespace(cell_count=1, face_count=1, _arrays={'f.vertex': []}))
            flow_stage = SimpleNamespace(duration_s=1.0)
            material = SimpleNamespace(conductivity_w_m_k=1.0, density_kg_m3=1.0, heat_capacity_j_kg_k=1.0)
            walls_in = {'g1': {'donor_contrast_k': 1.0, 'cell_contrast_k': 1.0}}
            partition = SimpleNamespace(supports={})
            with (patch.object(contact_build, 'read', return_value=({}, {}, {})),
                  patch.object(contact_build, '_coldest', return_value=100.0),
                  patch.object(contact_build.contact_origins, 'plate_birth_map', return_value={}),
                  patch.object(contact_build.contact_origins, 'step_origins',
                               return_value=SimpleNamespace(birth_temperature_k={}, stock_outlet_k={})),
                  patch.object(contact_build, 'build', fake_build),
                  patch('atlas_tectonics._private.integration.heat.contact_tiles.from_stage', fake_from_stage)):
                if pre_owner:
                    with RevocableOwner((budget,), lambda: None) as existing:
                        contact_build.produce(
                            layers, {}, mesh=mesh, cell_map={}, transfer_index=([], {}, {}, {}, {}),
                            triggers_by_pair=(), lease=lease, source_flow_stage=flow_stage,
                            material=material, cancel=None, state={}, walls=walls_in, partition=partition,
                        )
                        seen['existing_owner_intact'] = (budget._revoker is existing)
                else:
                    contact_build.produce(
                        layers, {}, mesh=mesh, cell_map={}, transfer_index=([], {}, {}, {}, {}),
                        triggers_by_pair=(), lease=lease, source_flow_stage=flow_stage,
                        material=material, cancel=None, state={}, walls=walls_in, partition=partition,
                    )
            return budget, fake_trial, seen

        # 5a) Tight-budget negative control: budget has P + 2 MiB (< P + 4 MiB).
        # 4 MiB cache admits first, then mandatory P reservation triggers RevocableOwner revocation and succeeds.
        p_mandatory = 8 << 20

        def trigger_mandatory_shortfall(budget, trial, seen):
            cached_ref = trial.jump_cache
            with budget.reserve(p_mandatory, category='mandatory-collar-test'):
                seen['reserved_in_mandatory'] = budget.reserved_bytes
                seen['trial_cache_after_revoke'] = trial.jump_cache
                seen['outside_cache_after_revoke'] = trial.outside._jump_cache
                seen['dict_len_after_revoke'] = len(cached_ref)

        b_rev, trial_rev, seen_rev = run_produce_probe(
            p_mandatory + (2 << 20), on_build=trigger_mandatory_shortfall)
        self.assertIsInstance(seen_rev['jump_cache'], dict)
        self.assertEqual(seen_rev['reserved_during'], fw.JUMP_CACHE_BYTES)
        self.assertEqual(seen_rev['reserved_in_mandatory'], p_mandatory)
        self.assertIsNone(seen_rev['trial_cache_after_revoke'])
        self.assertIsNone(seen_rev['outside_cache_after_revoke'])
        self.assertEqual(seen_rev['dict_len_after_revoke'], 0)
        self.assertIsNone(trial_rev.jump_cache)
        self.assertIsNone(trial_rev.outside._jump_cache)
        self.assertEqual(b_rev.reserved_bytes, 0)
        self.assertEqual(b_rev.statistics()['refusals'], 0)
        self.assertIsNone(b_rev._revoker)
        self.assertEqual(events[-1][2], 0)

        # 5b) Existing RevocableOwner on trial_budget -> falls back cleanly to uncached without clobbering it.
        b_pre, _, seen_pre = run_produce_probe(fw.JUMP_CACHE_BYTES + (1 << 20), pre_owner=True)
        self.assertIsNone(seen_pre['jump_cache'])
        self.assertEqual(seen_pre['reserved_during'], 0)
        self.assertTrue(seen_pre['existing_owner_intact'])
        self.assertEqual(b_pre.reserved_bytes, 0)

        # 5c) Sub-4 MiB budget -> try_reserve declines silently, jump_cache=None, reserved_bytes==0, refusals==0.
        b_tight, _, seen_tight = run_produce_probe(fw.JUMP_CACHE_BYTES - 1)
        self.assertIsNone(seen_tight['jump_cache'])
        self.assertEqual(seen_tight['reserved_during'], 0)
        self.assertEqual(b_tight.reserved_bytes, 0)
        self.assertEqual(b_tight.statistics()['refusals'], 0)
        self.assertIsNone(b_tight._revoker)

        # 5d) Sufficient budget -> reserves JUMP_CACHE_BYTES, clears once & releases BEFORE lease.resize(held).
        b_ok, trial_ok, seen_ok = run_produce_probe(fw.JUMP_CACHE_BYTES + (1 << 20))
        self.assertIsInstance(seen_ok['jump_cache'], dict)
        self.assertEqual(seen_ok['reserved_during'], fw.JUMP_CACHE_BYTES)
        self.assertEqual(seen_ok['categories_during'].get('s8-far-wall-jump-cache'), fw.JUMP_CACHE_BYTES)
        self.assertEqual(len(seen_ok['jump_cache']), 0)
        self.assertIsNone(trial_ok.jump_cache)
        self.assertIsNone(trial_ok.outside._jump_cache)
        self.assertEqual(b_ok.reserved_bytes, 0)
        self.assertIsNone(b_ok._revoker)
        self.assertEqual(events[-1][2], 0)

        # 5e) No trial_budget (lease=None) -> produce supplies {} and clears/detaches it in finally.
        _, trial_nb, seen_nb = run_produce_probe(0, use_lease=False)
        self.assertIsInstance(seen_nb['jump_cache'], dict)
        self.assertEqual(len(seen_nb['jump_cache']), 0)
        self.assertIsNone(trial_nb.jump_cache)
        self.assertIsNone(trial_nb.outside._jump_cache)


if __name__ == '__main__':
    unittest.main()
