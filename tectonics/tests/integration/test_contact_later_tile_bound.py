"""Tests for the moving-comparison fixed-tile bound after interval 1 (#138)."""
from fractions import Fraction as Q
from itertools import pairwise
import math
import unittest
from unittest.mock import patch

import numpy as np
from scipy.integrate import quad
from scipy.linalg import solve_banded
from scipy.sparse import diags, identity, kron
from scipy.sparse.linalg import splu
from scipy.special import erf, erfc, erfcx

from atlas_tectonics._private.integration.heat import contact_later_tile_bound as ltb
from atlas_tectonics._private.integration.heat import contact_tile_bound as ctb
from atlas_tectonics._private.integration.heat.contact_layer import Refused
from atlas_tectonics._private.integration.heat.contact_reach import _speeds, first
from tests.integration import test_contact_reach
from tests.integration.test_contact_reach import C, D, S, TOP, TURN, collar, layer
from tests.integration.test_contact_tile_bound import along, plates

INDEX = test_contact_reach.Cells.INDEX


def saved_rock():
    v = along(lambda x, y, z: plates(x, y, z)-2*(1-z*z)*(1-x)-30*y)
    v[..., 0] = 70*np.linspace(2, 0, 5)[:, None, None]*(np.linspace(-1, 1, 5)**2-1)
    return collar(v, 3e-7)


def tile_faces(sign=1):
    def ends(k):
        return ((f'c{k}', 1), (f'c{4+k}', -1))
    return {f't{k}': (None, ends(k) if sign == 1 else ends(k)[::-1]) for k in range(4)}


def flows_for(stages, tops, turns):
    return [(st, tops[k], turns[k+1]-turns[k]) for k, st in enumerate(stages)]


def some_for(stages, tops, turns, rec=None):
    base = layer() if rec is None else rec
    return first(dict(base, age=len(stages)-1), flows_for(stages, tops, turns))


def fd_2d_two_interval(s0, s1, *, hx=100., hy=50., lx=18000., ly=2500., steps_per_iv=20):
    """2-interval 2D Crank-Nicolson FD in (x, y) on collar width lx with flat base at x=0."""
    x = np.arange(hx/2, lx+2000., hx)
    y = np.arange(-ly+hy/2, ly, hy)
    one = identity(len(x)), identity(len(y))
    k0 = len(y)//2
    here = x < lx
    at = np.meshgrid(5891e3+x[here], y, indexing='ij')

    def slope(n, h, order):
        if order == 1:
            m = diags([-np.ones(n-1), np.ones(n-1)], [-1, 1]).tolil()
            m[0, 0], m[-1, -1] = -1, 1
            return m/(2*h)
        m = diags([np.ones(n-1), -2*np.ones(n), np.ones(n-1)], [-1, 0, 1]).tolil()
        m[0, 0] = m[-1, -1] = -1
        return m/(h*h)

    sx1, sx2 = slope(len(x), hx, 1), slope(len(x), hx, 2)
    sy1, sy2 = slope(len(y), hy, 1), slope(len(y), hy, 2)
    lap = D*(kron(sx2, one[1])+kron(one[0], sy2))
    temp = (np.where(y[None, :] > 0, 100., 0.)*np.ones((len(x), 1))).ravel()
    flux_iv = []
    half_w = lx/2
    for st in (s0, s1):
        speed = np.zeros((2, len(x), len(y)))
        made = np.zeros((len(x), len(y)))
        speed[:, here] = np.moveaxis(
            st.rock(at[0].ravel(), at[1].ravel(), np.full(at[0].size, 10.), 0.)[:, :2]*S, 1, 0,
        ).reshape(2, *at[0].shape)
        kelvin = st.power*(S/C)
        made[here] = kelvin[(x[here] > half_w).astype(int)[:, None], (y > 0).astype(int)[None, :], 0]
        adv = diags(speed[0].ravel())@kron(sx1, one[1])+diags(speed[1].ravel())@kron(one[0], sy1)
        mat = lap-adv
        dt = 1./steps_per_iv
        fac = splu((identity(mat.shape[0])-0.5*dt*mat).tocsc())
        rhs_mat = identity(mat.shape[0])+0.5*dt*mat
        passed = np.zeros(len(x))
        for _ in range(steps_per_iv):
            nxt = fac.solve(rhs_mat@temp+dt*made.ravel())
            mean = (0.5*(temp+nxt)).reshape(len(x), len(y))
            passed += dt*D*(mean[:, k0]-mean[:, k0-1])/hy
            temp = nxt
        flux_iv.append(-C*150e3*np.array([
            passed[(x > half_w*i) & (x < half_w*(i+1))].sum()*hx for i in (0, 1)
        ]))
    return flux_iv[0], flux_iv[1], flux_iv[0]+flux_iv[1]


def slab_n(inside, outside, width, *, n_int=2, t0=1, steps=160):
    """2D FD in (y, z) beside a wall at z=0 over t in [t0, n_int]."""
    d = 25.
    y, z = np.arange(-2600+d/2, 2600, d), np.arange(-width+d/2, 1800, d)
    ts = np.linspace(0, math.sqrt(n_int), steps+1)**2
    heat = np.zeros((len(z), len(y)))
    here = z < 0
    slow = np.where(here, inside(0., z), outside(0., 1.)[0])

    def own(t):
        u = (y-slow[:, None]*t)/math.sqrt(4*D*t)
        return 100/math.sqrt(4*math.pi*D*t)*np.exp(-u*u)

    def bands(n, r, ends):
        b = np.zeros((3, n))
        b[0, 1:] = b[2, :-1] = -r
        b[1] = 1+2*r
        b[1, [0, -1]] = 1+r if not ends else 1+2*r
        return b

    def lap(a, axis):
        pad = [(1, 1) if k == axis else (0, 0) for k in (0, 1)]
        return np.diff(np.pad(a, pad, mode='edge'), 2, axis)/d**2

    flux = 0.
    for a, b in pairwise(ts):
        m, h = (a+b)/2, b-a
        v = np.where(here[:, None], inside(y[None], z[:, None]), outside(y, m)[1])
        full = 50*(1+np.vectorize(math.erf)((y-slow[:, None]*m)/math.sqrt(4*D*m)))
        src = -(v-slow[:, None])*own(m)
        total = heat+h*(src-v*np.gradient(heat, d, axis=1)+D*lap(full, 0))
        r = D*h/d**2
        total = solve_banded((1, 1), bands(len(z), r, False), total)
        heat = solve_banded((1, 1), bands(len(y), r, True), total.T).T
        if m >= t0:
            k = len(y)//2
            flux += h*D*((heat[here, k]-heat[here, k-1])/d).sum()*d
    return flux


class LaterTileBoundTests(unittest.TestCase):
    def test_quadratic_y_shear_uses_bernstein_basis_against_2d_fd(self):
        # Genuine quadratic y-shear: A*(y/dy)^2 on y > 0, -A*(y/dy)^2 on y < 0.
        amp, dy_local = 200., 3000.
        st = collar(along(lambda x, y, z: np.where(y >= 0., amp*y*y, -amp*y*y)))
        st.step, st.middle = np.array([3000., dy_local, 150e3]), (5894e3, 0., 0.)
        hull = ltb._tile_hulls((_speeds(st),), 0, 0, *st.step)
        self.assertAlmostEqual(hull['quad_coeff_max'], amp/dy_local**2, places=12)
        self.assertAlmostEqual(hull['gam_max'], 0., places=12)

        # Verify against 2-interval 2D FD with genuine quadratic shear (dy > 9*sqrt(4*D*2) for first()).
        amp_fd, dy_fd = 400., 16000.
        s_fd = collar(along(lambda x, y, z: np.where(y >= 0., amp_fd*y*y, -amp_fd*y*y)))
        s_fd.step, s_fd.middle = np.array([9000., dy_fd, 150e3]), (5900e3, 0., 0.)
        _, f2, _ = fd_2d_two_interval(s_fd, s_fd, ly=2500.)
        step = np.array(s_fd.step, float)
        x_grid = s_fd.middle[0]+step[0]*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        some = some_for((s_fd, s_fd), (0., 0.), (0., 0., 0.))
        for k in (0, 1):
            known_i, err_i, _ = ltb._window_bound(
                1, 2, k, 0, (_speeds(s_fd),)*2, step, x_grid, 6371e3, 100.,
                (0., 0.), (0., 0., 0.), (0., 0.), (s_fd.power,)*2, some, *step,
            )
            self.assertLess(abs(float(f2[k])+known_i), err_i)

    def test_corner_bound_uses_whole_history_some_and_multi_interval_brought(self):
        self.assertEqual(ltb._FAR, 3000.)
        rock = saved_rock()
        step = np.array(rock.step, float)
        dx, dy, dz = (float(v) for v in step)
        ring = 6371e3
        x_grid = rock.middle[0]+dx*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        tops = (TOP, TOP)
        turns = (0., TURN, 2*TURN)
        spins = (TURN+TOP/(2*ring),)*2
        some = some_for((rock, rock), tops, turns)
        ctx = ltb._make_context((_speeds(rock),)*2, step, x_grid, ring, 100.,
                                tops, turns, spins, (rock.power,)*2, some)
        max_inflow = ltb.near_inflow_bound(some.inflow_strips, ctx.far, some.fast[1]+some.top+some.lag, some.spread)
        expected_brought = max_inflow*(100.+2*ctx.k_heat)

        seen = []
        orig = ltb._corner_bound

        def spy(here, past, apart_base, brought_total, fast_x, t_edges, slope_norm):
            seen.append((apart_base, brought_total, float(t_edges.min()), float(t_edges.max())))
            return orig(here, past, apart_base, brought_total, fast_x, t_edges, slope_norm)

        with patch.object(ltb, '_corner_bound', spy):
            ltb._window_bound(
                1, 2, 0, 0, (_speeds(rock),)*2, step, x_grid, ring, 100.,
                tops, turns, spins, (rock.power,)*2, some, dx, dy, dz, ctx=ctx,
            )
        self.assertEqual(len(seen), 1)
        apart_base, brought_total, t_min, t_max = seen[0]
        self.assertGreaterEqual(apart_base, 4*some.rest)
        self.assertAlmostEqual(brought_total, expected_brought, places=6)
        self.assertEqual(t_min, 1.)
        self.assertEqual(t_max, 2.)

    def test_time_grid_splits_at_every_stage_boundary(self):
        ts, dts = ltb._time_grid(3)
        self.assertEqual(len(ts), 72)
        for k in range(3):
            seg = ts[24*k:24*(k+1)]
            self.assertTrue(np.all((seg > k) & (seg < k+1)))
            self.assertAlmostEqual(float(dts[24*k:24*(k+1)].sum()), 1., places=12)

    def test_solve_volterra_diagonal_change_of_variables_is_exact(self):
        edges = np.array([0., 1.])
        # Pure singular kernel 1/sqrt(d): exact integral on [0, 1] is 2.
        (qb_s,) = ltb._solve_volterra(
            edges, (np.array([1.]),),
            lambda d: np.ones_like(d), lambda d: np.zeros_like(d),
            lambda d: np.zeros_like(d), lambda d: np.zeros_like(d),
        )
        self.assertAlmostEqual(float(qb_s[0]), 2., places=12)
        # Pure constant kernel 1: exact integral on [0, 1] is 1.
        (qb_c,) = ltb._solve_volterra(
            edges, (np.array([1.]),),
            lambda d: np.zeros_like(d), lambda d: np.ones_like(d),
            lambda d: np.zeros_like(d), lambda d: np.zeros_like(d),
        )
        self.assertAlmostEqual(float(qb_c[0]), 1., places=12)

    def test_m_wall_bar_strictly_bounds_direct_fine_integration(self):
        l_win, n_int = 1., 2.
        edges = ltb._volterra_panels(l_win, n_int)
        sample_panels = (0, 10, 39, 40, 55, len(edges)-2)
        for drift in (0., 12., -13.7, 60.):
            wall_src = ltb._precompute_wall_source(edges, l_win, drift)
            y_probe = np.unique(np.r_[
                np.linspace(-600., 600., 121),
                np.linspace(-abs(drift)*n_int-100., abs(drift)*n_int+100., 81),
                np.array([-5., -1., -0.25, 0.25, 1., 5.]),
            ])
            for w in (300., 800., 2000.):
                mw = ltb._m_wall_bar(wall_src, w)
                self.assertIsNotNone(mw)
                for j in sample_panels:
                    u0, u1 = float(edges[j]), float(edges[j+1])
                    for u in (u0, 0.5*(u0+u1), u1):
                        r0, r1 = max(u-l_win, 0.), u
                        if r1 <= r0:
                            continue
                        # Integrate in log(r) so sharp peaks near r ~ y^2/(4*D) are resolved without ringing.
                        r_lo = max(r0, 1e-12*r1)
                        lr = np.linspace(math.log(r_lo), math.log(r1), 801)
                        lm = 0.5*(lr[:-1]+lr[1:])
                        dlr = lr[1]-lr[0]
                        rr = np.exp(lm)
                        mr = np.array([ltb._m_erfc(math.sqrt(D*float(r))/w) for r in rr])
                        arg = y_probe[:, None]+drift*rr[None, :]
                        fu_w = (np.abs(arg/(2*rr[None, :]))
                                * np.exp(-arg*arg/(4*D*rr[None, :]))
                                / np.sqrt(4*math.pi*D*rr[None, :])
                                * (rr*dlr)[None, :])
                        if drift == 0.:
                            self.assertLessEqual(float(fu_w.sum(axis=1).max()), 0.5+1e-5)
                        direct = float(np.max((fu_w*mr[None, :]).sum(axis=1)))
                        self.assertLessEqual(direct, float(mw[j]), (drift, w, j, u))

    def test_half_erfc_array_s_and_m0_m1_monotonicity(self):
        y = np.array([-200., -10., 10., 200.])
        s = np.array([0.2, 0.5, 1.0, 1.5])
        arr = ltb._half_erfc(y, s, 12.)
        scl = np.array([float(ltb._half_erfc(yi, si, 12.)) for yi, si in zip(y, s, strict=True)])
        np.testing.assert_allclose(arr, scl, rtol=1e-14, atol=1e-15)

        edges = ltb._volterra_panels(1., 2.)
        m0 = ltb._m0_bar(edges, 1., 12.)
        m1 = ltb._m1_bar(edges, 1., 12.)
        self.assertTrue(np.all(np.diff(m0[:40]) >= -1e-15))
        self.assertTrue(np.all(np.diff(m1[:40]) >= -1e-15))
        self.assertTrue(np.all(np.diff(m1[40:]) <= 1e-15))
        self.assertTrue(np.all(m0[40:] <= m0[40]+1e-15))

    def test_closed_form_p_u_matches_scipy_quad(self):
        for y in (-500., -10., 0., 10., 200., 1500.):
            for drift in (-100., -12., 0., 12., 100.):
                for s0, s1 in ((0., 1.), (0.3, 1.5), (1., 2.)):
                    if y == 0. and s0 == 0.:
                        continue
                    got = float(ltb._p_u(np.array([y]), s0, s1, drift)[0])

                    def integrand(u, y=y, drift=drift):
                        s = u*u
                        arg = y+drift*s
                        return 2*u*(arg/(2*s))*math.exp(-arg*arg/(4*D*s))/math.sqrt(4*math.pi*D*s)

                    want, _ = quad(integrand, math.sqrt(s0), math.sqrt(s1), epsabs=1e-13, epsrel=1e-12)
                    self.assertLess(abs(got-want), 1e-11, (y, drift, s0, s1))

    def test_p_u_matches_1d_advection_diffusion_fd(self):
        hy, y_max = 10., 4000.
        yg = np.arange(-y_max+hy/2, y_max, hy)
        m = len(yg)
        y0_idx = int(np.argmin(np.abs(yg-200.)))
        y0 = yg[y0_idx]
        k0 = m//2
        for drift in (0., 60., 100., -100.):
            op = ((D/hy**2)*diags([np.ones(m-1), -2*np.ones(m), np.ones(m-1)], [-1, 0, 1])
                  - (drift/(2*hy))*diags([-np.ones(m-1), np.ones(m-1)], [-1, 1]))
            for n_int, t0 in ((1, 0), (2, 1), (3, 2)):
                nt = 200*n_int
                dt = n_int/nt
                fac = splu((identity(m)-0.5*dt*op).tocsc())
                rhs = identity(m)+0.5*dt*op
                temp = np.zeros(m)
                temp[y0_idx] = 1./hy
                flux = 0.
                for step in range(nt):
                    t_mid = (step+0.5)*dt
                    nxt = fac.solve(rhs@temp)
                    if t_mid >= t0:
                        tm = 0.5*(temp+nxt)
                        flux += dt*(-D*(tm[k0]-tm[k0-1])/hy)
                    temp = nxt
                got = float(ltb._p_u(np.array([y0]), float(t0), float(n_int), drift)[0])
                self.assertAlmostEqual(-flux, got, places=4)

    def test_volterra_upper_envelope_bounds_erfcx_and_fine_quadrature(self):
        k_val = 0.35
        edges1 = ltb._volterra_panels(2., 2.)
        (qb1,) = ltb._solve_volterra(
            edges1, (np.ones(len(edges1)-1),),
            lambda d: np.full_like(d, k_val), lambda d: np.zeros_like(d),
            lambda d: np.full_like(d, k_val), lambda d: np.zeros_like(d),
        )
        exact1 = erfcx(-k_val*np.sqrt(math.pi*edges1[1:]))-1.
        self.assertTrue(np.all(qb1 >= exact1))

        l_win, n_int = 1., 2.
        kl, kh, ca = 0.12, 0.32, 0.05
        edges2 = ltb._volterra_panels(l_win, n_int)

        def m_fn(u):
            return 1. if u <= l_win else math.exp(-2.*(u-l_win))

        m_bar = np.array([max(m_fn(float(u)) for u in np.linspace(edges2[j], edges2[j+1], 5))
                          for j in range(len(edges2)-1)])
        (qb2,) = ltb._solve_volterra(
            edges2, (m_bar,),
            lambda d: np.full_like(d, kl), lambda d: np.full_like(d, ca),
            lambda d: np.full_like(d, kh), lambda d: np.zeros_like(d),
        )
        nt = 400
        ts = np.linspace(0., n_int, nt+1)
        h = n_int/nt
        q_num = np.zeros(nt)
        for i in range(nt):
            tau = float(ts[i+1])
            acc = 0.
            for j in range(i):
                a, b = float(ts[j]), float(ts[j+1])
                si = 2.*(math.sqrt(tau-a)-math.sqrt(tau-b))
                acc += (kl*si+ca*h)*m_fn(0.5*(a+b))+kh*si*q_num[j]
            ch = 2.*kh*math.sqrt(h)
            cl = 2.*kl*math.sqrt(h)+ca*h
            q_num[i] = (acc+cl*m_fn(tau-0.5*h))/(1.-ch)
        pan = ltb._panel_index(edges2, ts[1:])
        self.assertTrue(np.all(qb2[pan] >= q_num))
        self.assertGreater(float(q_num[-1]), 0.)

    def test_saved_stand_in_fits_and_hoisted_n1_reuses_window_bound(self):
        rock = saved_rock()
        faces = tile_faces()
        booked = dict(I=dict.fromkeys(faces, Q(0)), dI=dict.fromkeys(faces, Q(0)))
        for n_int in (1, 2, 3):
            rec = dict(layer(), age=n_int-1)
            stages = (rock,)*n_int
            tops = (TOP,)*n_int
            turns = tuple(TURN*k for k in range(n_int+1))
            out_none = ltb.later_tile_terms('t', rec, stages, tops, turns, booked, faces, INDEX)
            out_both = ltb.later_tile_terms('t', rec, stages, tops, turns, booked, faces, INDEX,
                                            booked_total=booked)
            self.assertEqual(set(out_none), {('t', 'tile', f) for f in faces})
            for f in faces:
                self.assertTrue(out_none['t', 'tile', f]['field'].bound)
                self.assertIsNotNone(out_none['t', 'tile', f]['field'].interval_j)
                self.assertIsNone(out_none['t', 'tile', f]['field'].since_birth_j)
                self.assertIsNotNone(out_both['t', 'tile', f]['field'].since_birth_j)

            speeds = tuple(_speeds(st) for st in stages)
            step = np.array(rock.step, float)
            dx, dy, dz = (float(v) for v in step)
            ring = 6371e3
            x_grid = rock.middle[0]+dx*np.array([[-1., -.5, 0.], [0., .5, 1.]])
            spins = tuple((turns[k+1]-turns[k])+tops[k]/(2*ring) for k in range(n_int))
            powers = tuple(st.power for st in stages)
            some = some_for(stages, tops, turns, rec)
            for outer, z_idx in ((0, 0), (1, 0), (0, 1), (1, 1)):
                k_iv, e_iv, p_iv = ltb._window_bound(
                    n_int-1, n_int, outer, z_idx, speeds, step, x_grid, ring, 100.,
                    tops, turns, spins, powers, some, dx, dy, dz,
                )
                k_sb, e_sb, _ = ltb._window_bound(
                    0, n_int, outer, z_idx, speeds, step, x_grid, ring, 100.,
                    tops, turns, spins, powers, some, dx, dy, dz,
                )
                self.assertTrue(math.isfinite(e_iv) and math.isfinite(e_sb))
                self.assertGreater(p_iv['wall1_j'], 0.)
                self.assertGreater(p_iv['heated_j'], 0.)
                if n_int == 1:
                    self.assertLess(e_iv/(1e-3*abs(k_iv)), 0.20)
                elif n_int == 2:
                    self.assertLess(e_iv/(1e-3*abs(k_iv)), 0.81 if outer else 0.93)
                    self.assertLess(e_sb/(1e-3*abs(k_sb)), 0.50)
                elif n_int == 3:
                    self.assertLess(e_sb/(1e-3*abs(k_sb)), 0.95)

        calls = []
        orig = ltb._window_bound

        def spy(*args, **kwargs):
            calls.append(args[0])
            return orig(*args, **kwargs)

        with patch.object(ltb, '_window_bound', spy):
            ltb.later_tile_terms('t', dict(layer(), age=1), (rock, rock), (TOP, TOP),
                                 (0., TURN, 2*TURN), booked, faces, INDEX)
        self.assertEqual(calls, [1]*4)
        calls.clear()
        with patch.object(ltb, '_window_bound', spy):
            ltb.later_tile_terms('t', layer(), (rock,), (TOP,), (0., TURN),
                                 booked, faces, INDEX, booked_total=booked)
        self.assertEqual(calls, [0]*4)

    def test_strong_x_varying_v_captures_spatial_variance_and_diffusion_error(self):
        s = collar(along(lambda x, y, z: 600.*(x+0.5)))
        step = np.array(s.step, float)
        dx, dy, dz = (float(v) for v in step)
        x_grid = s.middle[0]+dx*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        some = some_for((s,), (0.,), (0., 0.))
        k_var, _, p_var = ltb._window_bound(
            0, 1, 0, 0, (_speeds(s),), step, x_grid, 6371e3, 100.,
            (0.,), (0., 0.), (0.,), (s.power,), some, dx, dy, dz,
        )
        alone = C*100.*math.sqrt(math.pi*D)/math.pi*dx*dz
        v_pts, v_wts = np.polynomial.legendre.leggauss(64)
        vs = 300.*v_pts
        want = alone*float(np.sum(
            0.5*v_wts*np.where(vs == 0., 1., np.sqrt(math.pi)*erf(vs/math.sqrt(4*D))/(2*vs/math.sqrt(4*D)))
        ))
        self.assertAlmostEqual(k_var/want, 1., places=4)
        self.assertLess(k_var, alone*0.98)
        self.assertGreater(p_var['rest_a'], 0.)
        self.assertGreater(p_var['rough_a'], 0.)

    def test_heated_j_dimensional_factor_matches_contact_tile_bound(self):
        s_v = collar((50., 0., 0.), power=3e-7)
        step = np.array(s_v.step, float)
        dx, dy, dz = (float(v) for v in step)
        x_grid = s_v.middle[0]+dx*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        faces = tile_faces()
        booked = dict(I=dict.fromkeys(faces, Q(0)), dI=dict.fromkeys(faces, Q(0)))
        some = some_for((s_v,), (0.,), (0., 0.), layer(0))
        _, _, pv = ltb._window_bound(
            0, 1, 1, 0, (_speeds(s_v),), step, x_grid, 6371e3, 0., (0.,), (0., 0.), (0.,),
            (s_v.power,), some, dx, dy, dz,
        )
        out_ctb = ctb.tile_terms('t', layer(0), s_v, 0., 0., booked, faces, INDEX)
        ctb_j = float(out_ctb['t', 'tile', 't1']['field'].interval_j)
        # Uniform heat cancels in the interior. Only the four edge strips contribute.
        self.assertEqual(pv['uneven_j'], 0.)
        edge_share = 2*ltb._FAR*(dx+dz)/(dx*dz)
        ratio = pv['heated_j']/(edge_share*ctb_j)
        self.assertGreaterEqual(ratio, 0.999)
        self.assertLess(ratio, 1.25)

    def test_negative_contrast_keeps_err_j_positive_and_flips_known_j(self):
        rock = saved_rock()
        step = np.array(rock.step, float)
        dx, dy, dz = (float(v) for v in step)
        ring = 6371e3
        x_grid = rock.middle[0]+dx*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        turns = (0., TURN, 2*TURN)
        spins = (TURN+TOP/(2*ring),)*2
        some_pos = some_for((rock, rock), (TOP, TOP), turns, layer(100))
        some_neg = some_for((rock, rock), (TOP, TOP), turns, layer(-100))
        k_pos, e_pos, _ = ltb._window_bound(
            1, 2, 0, 0, (_speeds(rock),)*2, step, x_grid, ring, 100.,
            (TOP, TOP), turns, spins, (rock.power,)*2, some_pos, dx, dy, dz,
        )
        k_neg, e_neg, p_neg = ltb._window_bound(
            1, 2, 0, 0, (_speeds(rock),)*2, step, x_grid, ring, -100.,
            (TOP, TOP), turns, spins, (rock.power,)*2, some_neg, dx, dy, dz,
        )
        self.assertGreater(k_pos, 0.)
        self.assertAlmostEqual(k_neg, -k_pos, places=3)
        self.assertGreater(e_neg, 0.)
        self.assertAlmostEqual(e_neg, e_pos, places=3)
        for key in ('rest_a', 'rough_a', 'rest2_j', 'moved_j', 'wall2_j', 'uneven_j',
                    'heated_j', 'enters_j', 'corner_j', 'spare_j'):
            self.assertGreaterEqual(p_neg[key], 0., key)

    def test_wall1_j_flips_sign_with_negative_top_and_averages_z_wall_x(self):
        inside = collar(0.)
        step = np.array(inside.step, float)
        dx, dy, dz = (float(v) for v in step)
        ring = 6371e3
        x_grid = inside.middle[0]+dx*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        some_pos = some_for((inside, inside), (TOP, TOP), (0., TURN, 2*TURN))
        some_neg = some_for((inside, inside), (-TOP, -TOP), (0., TURN, 2*TURN))
        _, _, p_pos = ltb._window_bound(
            1, 2, 0, 0, (_speeds(inside),)*2, step, x_grid, ring, 100.,
            (TOP, TOP), (0., TURN, 2*TURN), (TURN+TOP/(2*ring),)*2, (inside.power,)*2,
            some_pos, dx, dy, dz,
        )
        _, _, p_neg = ltb._window_bound(
            1, 2, 0, 0, (_speeds(inside),)*2, step, x_grid, ring, 100.,
            (-TOP, -TOP), (0., TURN, 2*TURN), (TURN-TOP/(2*ring),)*2, (inside.power,)*2,
            some_neg, dx, dy, dz,
        )
        self.assertGreater(p_pos['wall1_j'], 0.)
        self.assertLess(p_neg['wall1_j'], 0.)
        self.assertAlmostEqual(p_neg['wall1_j']/p_pos['wall1_j'], -1., places=6)

        _, _, p_zero = ltb._window_bound(
            1, 2, 0, 0, (_speeds(inside),)*2, step, x_grid, ring, 100.,
            (TOP, TOP), (0., 0., 0.), (TOP/(2*ring),)*2, (inside.power,)*2,
            some_for((inside, inside), (TOP, TOP), (0., 0., 0.)), dx, dy, dz,
        )
        self.assertGreater(p_zero['wall1_j'], 0.)
        _, _, p_zero_neg = ltb._window_bound(
            1, 2, 0, 0, (_speeds(inside),)*2, step, x_grid, ring, 100.,
            (-TOP, -TOP), (0., 0., 0.), (-TOP/(2*ring),)*2, (inside.power,)*2,
            some_for((inside, inside), (-TOP, -TOP), (0., 0., 0.)), dx, dy, dz,
        )
        self.assertAlmostEqual(p_zero_neg['wall1_j']/p_zero['wall1_j'], -1., places=6)

    def test_the_wall_beside_plates_that_close_in_two_intervals(self):
        mean = 6191e3*(TURN+TOP/2/6371e3)
        inside = collar(along(plates))
        step = np.array(inside.step, float)
        dx, dy, dz = (float(v) for v in step)
        x_grid = inside.middle[0]+dx*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        spins = (TURN+TOP/2/6371e3,)*2
        turns = (0., TURN, 2*TURN)
        for n_int, t0 in ((1, 0), (2, 1), (2, 0)):
            fd_flux = slab_n(
                lambda y, z: mean+0*z,
                lambda y, t: (mean, np.where(y < TURN*6191e3*t, mean+TOP/2, mean-TOP/2)),
                2600., n_int=n_int, t0=t0,
            )
            fd_j = fd_flux*dx*C
            some = some_for((inside,)*n_int, (TOP,)*n_int, turns[:n_int+1])
            _, _, p = ltb._window_bound(
                t0, n_int, 0, 0, (_speeds(inside),)*n_int, step, x_grid, 6371e3, 100.,
                (TOP,)*n_int, turns[:n_int+1], spins[:n_int], (inside.power,)*n_int,
                some, dx, dy, dz,
            )
            self.assertGreater(p['wall1_j'], 0.9*fd_j)
            self.assertLess(abs(fd_j-p['wall1_j']), p['wall2_j'])

    def test_rock_that_spreads_includes_q_u_term(self):
        def window(s):
            x_grid = s.middle[0]+s.step[0]*np.array([[-1., -.5, 0.], [0., .5, 1.]])
            some = some_for((s, s), (0., 0.), (0., 0., 0.))
            return ltb._window_bound(
                1, 2, 0, 0, some.speeds, s.step, x_grid, 6371e3, 100.,
                (0., 0.), (0., 0., 0.), (0., 0.), (s.power,)*2, some, *s.step,
            )

        for speed in (0., 300.):
            s = collar(along(lambda x, y, z: speed*y))
            known, error, pieces = window(s)
            g = speed/s.step[1]
            width = lambda t: math.sqrt(math.expm1(2*g*t)/(2*g) if g else t)
            want = C*100*s.step[0]*s.step[2]*math.sqrt(D/(4*math.pi))*quad(lambda t: 1/width(t), 1, 2)[0]
            self.assertLess(abs(known-want), error)
            self.assertEqual(pieces['moved_j'], 0.)
        _, _, curved = window(collar(along(lambda x, y, z: 300.*y*y)))
        self.assertGreater(curved['moved_j'], 0.)

    def test_opposite_sign_heating_across_y0_is_strictly_bounded(self):
        s = collar(0.)
        s.power = np.empty((2, 2, 2))
        s.power[:, 0] = -3e-7
        s.power[:, 1] = +3e-7
        step = np.array(s.step, float)
        dx, dy, dz = (float(v) for v in step)
        x_grid = s.middle[0]+dx*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        _, _, p = ltb._window_bound(
            1, 2, 0, 0, (_speeds(s),)*2, step, x_grid, 6371e3, 100.,
            (0., 0.), (0., 0., 0.), (0., 0.), (s.power,)*2,
            some_for((s, s), (0., 0.), (0., 0., 0.)), dx, dy, dz,
        )
        kelvin = 3e-7*S/C
        want_j = dx*dz*C*(2*kelvin)*(2/3)*math.sqrt(D/math.pi)*(2**1.5-1.)
        self.assertAlmostEqual(p['uneven_j']/want_j, 1., places=2)
        self.assertGreaterEqual(ltb._ROUND*p['uneven_j'], want_j)

    def test_two_interval_2d_fd_speed_change_shear_and_uneven_heating(self):
        v0 = np.zeros((5, 5, 5, 3))
        v0[..., 1] = np.array([40., 20., 5., -15., 0.])[:, None, None]
        v0[..., 0] = np.array([0., 10., 20., 10., 0.])[:, None, None]
        v1 = np.zeros((5, 5, 5, 3))
        v1[..., 1] = np.array([-20., -10., 0., 15., 25.])[:, None, None]
        v1[..., 0] = np.array([0., 5., 10., 5., 0.])[:, None, None]
        s0, s1 = collar(v0), collar(v1)
        for st in (s0, s1):
            st.step, st.middle = np.array([9000., 150e3, 150e3]), (5900e3, 0., 0.)
        kelvin = np.array([[0., 2.], [1., 0.]])
        s0.power = np.repeat(kelvin[:, :, None], 2, 2)*C/S
        s1.power = np.repeat((0.5*kelvin[::-1])[:, :, None], 2, 2)*C/S

        _, f2, ftot = fd_2d_two_interval(s0, s1)
        rec = dict(layer(), age=1)
        faces = tile_faces()
        booked_iv = dict(I={f't{k}': Q(float(f2[k % 2])) for k in range(4)}, dI=dict.fromkeys(faces, Q(0)))
        booked_tot = dict(I={f't{k}': Q(float(ftot[k % 2])) for k in range(4)}, dI=dict.fromkeys(faces, Q(0)))
        out = ltb.later_tile_terms('t', rec, (s0, s1), (0., 0.), (0., 0., 0.),
                                   booked_iv, faces, INDEX, booked_total=booked_tot)
        speeds = (_speeds(s0), _speeds(s1))
        step = np.array(s1.step, float)
        x_grid = s1.middle[0]+step[0]*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        some = some_for((s0, s1), (0., 0.), (0., 0., 0.))
        for k in (0, 1):
            term = out['t', 'tile', f't{k}']['field']
            self.assertLess(float(term.interval_j), 0.25*abs(float(f2[k])))
            self.assertLess(float(term.since_birth_j), 0.25*abs(float(ftot[k])))
            known_i, err_i, _ = ltb._window_bound(
                1, 2, k, 0, speeds, step, x_grid, 6371e3, 100., (0., 0.), (0., 0., 0.), (0., 0.),
                (s0.power, s1.power), some, *step,
            )
            self.assertLess(abs(float(f2[k])+known_i), err_i)

    def test_corner_product_erfc_dominates_2d_hole_hitting_probability(self):
        rng = np.random.default_rng(7)
        t, steps = 2., 400
        sig = math.sqrt(2*D*t/steps)
        sx, sz = 10., 0.
        n_paths = 20000
        for x0, z0 in ((400., 400.), (800., 300.), (1200., 800.)):
            min_x = x0+(np.cumsum(rng.normal(0., sig, (n_paths, steps)), axis=1)-sx).min(axis=1)
            min_z = z0+(np.cumsum(rng.normal(0., sig, (n_paths, steps)), axis=1)-sz).min(axis=1)
            emp = float(np.mean((min_x <= 0.) & (min_z <= 0.)))
            w = math.sqrt(4*D*t)
            self.assertLessEqual(emp, float(erfc(max(x0-sx, 0.)/w)*erfc(max(z0-sz, 0.)/w))+0.01)

    def test_variable_v_known_matches_constant_v_and_ownership_sign(self):
        for speed_v in (0., 12., 60.):
            st = collar((0., speed_v, 0.))
            hull = ltb._tile_hulls((_speeds(st),)*2, 0, 0, *st.step)
            got, err = ltb._known_streamline(hull, st.step[0], st.step[2], 1, 2, 0.)
            want = (math.sqrt(2.)-1. if speed_v == 0.
                    else math.sqrt(math.pi)/(2*(speed_v/math.sqrt(4*D)))
                    * (erf(speed_v/math.sqrt(4*D)*math.sqrt(2.))-erf(speed_v/math.sqrt(4*D))))
            self.assertLessEqual(abs(got-want), err+1e-12)

        rock = saved_rock()
        rec = dict(layer(), age=1)
        f_pos, f_neg = tile_faces(1), tile_faces(-1)
        b_pos = dict(I=dict.fromkeys(f_pos, Q(-500)), dI=dict.fromkeys(f_pos, Q(-100)))
        b_neg = dict(I=dict.fromkeys(f_neg, Q(500)), dI=dict.fromkeys(f_neg, Q(100)))
        o_pos = ltb.later_tile_terms('t', rec, (rock, rock), (TOP, TOP), (0., TURN, 2*TURN), b_pos, f_pos, INDEX)
        o_neg = ltb.later_tile_terms('t', rec, (rock, rock), (TOP, TOP), (0., TURN, 2*TURN), b_neg, f_neg, INDEX)
        for k in f_pos:
            self.assertAlmostEqual(float(o_pos['t', 'tile', k]['field'].interval_j),
                                   float(o_neg['t', 'tile', k]['field'].interval_j), places=4)

    def test_enters_base_inflow_fault_controls_and_refusals(self):
        v = np.zeros((5, 5, 5, 3))
        v[..., 0] = np.array([2., 1., 0., 0., 0.])[:, None, None]
        s_in, s_out = collar(v), collar(-v)
        step = np.array(s_in.step, float)
        x_grid = s_in.middle[0]+step[0]*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        _, _, p_in0 = ltb._window_bound(
            1, 2, 0, 0, (_speeds(s_in),)*2, step, x_grid, 6371e3, 100., (0., 0.), (0., 0., 0.), (0., 0.),
            (s_in.power,)*2, some_for((s_in, s_in), (0., 0.), (0., 0., 0.)), *step,
        )
        _, _, p_out0 = ltb._window_bound(
            1, 2, 0, 0, (_speeds(s_out),)*2, step, x_grid, 6371e3, 100., (0., 0.), (0., 0., 0.), (0., 0.),
            (s_out.power,)*2, some_for((s_out, s_out), (0., 0.), (0., 0., 0.)), *step,
        )
        _, _, p_in1 = ltb._window_bound(
            1, 2, 1, 0, (_speeds(s_in),)*2, step, x_grid, 6371e3, 100., (0., 0.), (0., 0., 0.), (0., 0.),
            (s_in.power,)*2, some_for((s_in, s_in), (0., 0.), (0., 0., 0.)), *step,
        )
        self.assertGreater(p_in0['enters_j'], 0.)
        self.assertEqual(p_out0['enters_j'], 0.)
        self.assertEqual(p_in1['enters_j'], 0.)

        rock = saved_rock()
        rec = dict(layer(), age=1)
        faces = tile_faces()
        booked = dict(I=dict.fromkeys(faces, Q(0)), dI=dict.fromkeys(faces, Q(0)))
        full = ltb.later_tile_terms('t', rec, (rock, rock), (TOP, TOP), (0., TURN, 2*TURN), booked, faces, INDEX)
        with patch.object(ltb, '_corner_bound', lambda *_: 0.):
            no_corner = ltb.later_tile_terms('t', rec, (rock, rock), (TOP, TOP), (0., TURN, 2*TURN), booked, faces, INDEX)
        self.assertGreater(float(full['t', 'tile', 't0']['field'].interval_j),
                           float(no_corner['t', 'tile', 't0']['field'].interval_j))
        self.assertEqual(full['t', 'tile', 't1']['field'].interval_j,
                         no_corner['t', 'tile', 't1']['field'].interval_j)

        with self.assertRaisesRegex(Refused, 'stage history'):
            ltb.later_tile_terms('t', rec, (rock,), (TOP, TOP), (0., TURN, 2*TURN), booked, faces, INDEX)
        with self.assertRaisesRegex(Refused, 'tops history'):
            ltb.later_tile_terms('t', rec, (rock, rock), (TOP,), (0., TURN, 2*TURN), booked, faces, INDEX)
        with self.assertRaisesRegex(Refused, 'turns history'):
            ltb.later_tile_terms('t', rec, (rock, rock), (TOP, TOP), (0., TURN), booked, faces, INDEX)

    def test_stock_k_lower_tiles_and_equal_plates(self):
        # saved_rock() has max_inflow == 0; add +2 m/interval basal inflow so brought_total > 0.
        v_in = along(lambda x, y, z: plates(x, y, z)-2*(1-z*z)*(1-x)-30*y)
        v_in[..., 0] = 70*np.linspace(2, 0, 5)[:, None, None]*(np.linspace(-1, 1, 5)**2-1)+2.
        rock = collar(v_in, 3e-7)
        rec = dict(layer(100), age=1)
        faces = tile_faces()
        turns = (0., TURN, 2*TURN)
        tops = (TOP, TOP)
        booked = dict(I=dict.fromkeys(faces, Q(0)), dI=dict.fromkeys(faces, Q(0)))
        some = some_for((rock, rock), tops, turns, rec)
        out_none = ltb.later_tile_terms(
            't', rec, (rock, rock), tops, turns, booked, faces, INDEX,
            some=some, booked_total=booked,
        )
        out_eq = ltb.later_tile_terms(
            't', rec, (rock, rock), tops, turns, booked, faces, INDEX,
            some=some, booked_total=booked, stock_k=100.,
        )
        out_hi = ltb.later_tile_terms(
            't', rec, (rock, rock), tops, turns, booked, faces, INDEX,
            some=some, booked_total=booked, stock_k=300.,
        )
        layout = ltb.fixed_tiles(faces, INDEX)
        for face, (outer, _, _) in layout.items():
            f_none = out_none['t', 'tile', face]['field']
            f_eq = out_eq['t', 'tile', face]['field']
            f_hi = out_hi['t', 'tile', face]['field']
            self.assertEqual(f_none.interval_j, f_eq.interval_j)
            self.assertEqual(f_none.since_birth_j, f_eq.since_birth_j)
            if outer == 0:
                self.assertGreater(f_hi.interval_j, f_none.interval_j)
                self.assertGreater(f_hi.since_birth_j, f_none.since_birth_j)
            else:
                self.assertEqual(f_hi.interval_j, f_none.interval_j)
                self.assertEqual(f_hi.since_birth_j, f_none.since_birth_j)

        step = np.array(rock.step, float)
        dx, dy, dz = (float(v) for v in step)
        ring = 6371e3
        x_grid = rock.middle[0]+dx*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        spins = (TURN+TOP/(2*ring),)*2
        _, _, p_base = ltb._window_bound(
            1, 2, 0, 0, (_speeds(rock),)*2, step, x_grid, ring, 100.,
            tops, turns, spins, (rock.power,)*2, some, dx, dy, dz,
        )
        _, _, p_hi = ltb._window_bound(
            1, 2, 0, 0, (_speeds(rock),)*2, step, x_grid, ring, 100.,
            tops, turns, spins, (rock.power,)*2, some, dx, dy, dz, stock_k=300.,
        )
        self.assertGreater(p_hi['enters_j'], p_base['enters_j'])
        self.assertGreater(p_hi['corner_j'], p_base['corner_j'])

        # Equal plate temperatures (contrast == 0.0) with positive basal inflow.
        v = np.zeros((5, 5, 5, 3))
        v[..., 0] = np.array([2., 1., 0., 0., 0.])[:, None, None]
        s_in = collar(v)
        rec0 = dict(layer(0), age=1)
        some0 = some_for((s_in, s_in), (0., 0.), (0., 0., 0.), rec0)
        s_step = np.array(s_in.step, float)
        s_xg = s_in.middle[0]+s_step[0]*np.array([[-1., -.5, 0.], [0., .5, 1.]])
        _, _, p0 = ltb._window_bound(
            1, 2, 0, 0, (_speeds(s_in),)*2, s_step, s_xg, ring, 0.,
            (0., 0.), (0., 0., 0.), (0., 0.), (s_in.power,)*2, some0, *s_step, stock_k=50.,
        )
        self.assertGreater(p0['enters_j'], 0.)
        self.assertGreater(p0['corner_j'], 0.)
        out0 = ltb.later_tile_terms(
            't', rec0, (s_in, s_in), (0., 0.), (0., 0., 0.), booked, faces, INDEX,
            some=some0, booked_total=booked, stock_k=50.,
        )
        for face, (outer, _, _) in layout.items():
            f0 = out0['t', 'tile', face]['field']
            if outer == 0:
                self.assertGreater(f0.interval_j, 0.)
                self.assertGreater(f0.since_birth_j, 0.)
            else:
                self.assertEqual(f0.interval_j, 0.)
                self.assertEqual(f0.since_birth_j, 0.)


if __name__ == '__main__':
    unittest.main()
