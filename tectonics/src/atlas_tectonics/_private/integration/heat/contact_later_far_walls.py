"""Multi-interval far-wall heating bounds for collar intervals after birth.

Extends the single-interval far-wall bound to intervals [t0, N] (N >= 2) using:
- De Casteljau Q2 Bernstein subdivision on the unified cross-seam wall slab and
  block-edge halo segments.
- Stagewise drift-aware 1st-order jump booking with Taylor adjoint remainder,
  closed-form 1D O(j^2) bound, and analytical spatial quadrature bound.
- Exact 2D half-plane edge drift flux for stagewise seam/outer edges.
- Linear Volterra split q = q_1 + q_rem eliminating 1st-order double counting.
- Exact mirror-at-base [t0, N] block-edge bound with stagewise telescoping
  linear corner booking, Duhamel q_wt, and N-rescaling homogeneity.
- Exact Lipschitz stage-shifted adjoint envelope _m0_bar_stages.
"""
import math
from collections.abc import Sequence

import numpy as np
from scipy.special import erf, erfc, erfcx

from atlas_tectonics.integration.heat.mimetic_heat import _q
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused
from .contact_later_tile_bound import (
    _m0_bar,
    _p_u,
    _panel_index,
    _solve_volterra,
    _time_grid,
    _volterra_panels,
)
from .contact_reach import _speeds
from .contact_outer import _CORNER, _corner_factor, _count, _off, depths

_DEEP_BASE = 2500.0
_CUT_REL = 1e-10
_EDGE_SEGS = 32
_WALL_SUB = 8
_X_H3 = math.sqrt((3.0-math.sqrt(6.0))/2.0)
_C_H3 = abs((4.0*_X_H3**3-6.0*_X_H3)*math.exp(-_X_H3*_X_H3))/(8.0*math.sqrt(math.pi))
_INV_2_SQRT_2PIE = 1.0/(2.0*math.sqrt(2.0*math.pi*math.e))
_GL3_P = (1.0+math.sqrt(0.6)*np.array([-1.0, 0.0, 1.0]))/2.0
_GL3_W = np.array([5.0, 8.0, 5.0])/18.0
_GL32_P, _GL32_W = np.polynomial.legendre.leggauss(32)
_GL16_P, _GL16_W = np.polynomial.legendre.leggauss(16)
_GL8_P, _GL8_W = np.polynomial.legendre.leggauss(8)


def _gl_nodes(n=16):
    if n == 32:
        return _GL32_P, _GL32_W
    return (_GL8_P, _GL8_W) if n == 8 else (_GL16_P, _GL16_W)


def _gl_lin(lo, hi, n=16):
    p, w = _gl_nodes(n)
    return 0.5*(lo+hi)+0.5*(hi-lo)*p, 0.5*(hi-lo)*w


def _gl_trig_unit(m, n=16):
    """Gauss-Legendre on [m, m+1] via t = m + sin^2(th), making both endpoint sqrts analytic."""
    p, w = _gl_nodes(n)
    th = (math.pi/4.0)*(p+1.0)
    return float(m)+np.sin(th)**2, (math.pi/4.0)*np.sin(2.0*th)*w


def _gl_trig_dyadic(m, n=16, *, left_k=0, right_k=0):
    """Dyadically graded theta panels on [0, pi/2] avoiding th=0 and/or th=pi/2 branch points.

    Omits the tiny endpoint tail [0, eps] (and [pi/2 - eps, pi/2] when right_k > 0) with
    eps = (pi/4) * 2^-K. Bound the omitted tails directly on the real axis.
    Every kept panel keeps Re(sin^2(th)) > 0 (and Re(cos^2(th)) > 0 when right_k > 0) on E_2.0.
    """
    if left_k == 0 and right_k == 0:
        return _gl_trig_unit(m, n)
    panels = []
    if left_k > 0:
        for j in range(left_k, 0, -1):
            a = (math.pi/4.0)*(2.0**(-j))
            panels.append((a, 2.0*a, 8 if j >= 9 else n))
    else:
        panels.append((0.0, math.pi/4.0, n))
    if right_k > 0:
        for j in range(1, right_k+1):
            a = (math.pi/4.0)*(2.0**(-j))
            panels.append((math.pi/2.0-2.0*a, math.pi/2.0-a, 8 if j >= 9 else n))
    else:
        panels.append((math.pi/4.0, math.pi/2.0, n))
    ths, dths = zip(*(_gl_lin(lo, hi, ord_n) for lo, hi, ord_n in panels), strict=True)
    th = np.concatenate(ths)
    dth = np.concatenate(dths)
    return float(m)+np.sin(th)**2, np.sin(2.0*th)*dth


def _gl_u_panels(s0, s1, n=16, *, split_at=None):
    """Linear Gauss-Legendre in u = sqrt(s) with dyadic 4x splits away from 0 (and optional split_at)."""
    if s1 <= s0:
        return np.array([], float), np.array([], float)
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
    us, dus = zip(*(_gl_lin(math.sqrt(a), math.sqrt(b), n) for a, b in zip(cuts[:-1], cuts[1:], strict=True)), strict=True)
    return np.concatenate(us), np.concatenate(dus)


# Explicit Bernstein-ellipse constants for 16-pt Gauss-Legendre on E_2.0 (rho = 2.0).
# Trefethen (2008) Thm 19.3: |I - Q_n| <= (64/15) / (1 - rho^-2) * rho^-2n * max_{E_rho} |f|.
_TRIG_DYAD_K = 18
_TRIG_EPS = (math.pi/4.0)*(2.0**(-_TRIG_DYAD_K))
_TRIG_TAIL_SIN2 = math.sin(_TRIG_EPS)**2
_QUAD_RHO = 2.0
_QUAD_C16 = (64.0/15.0)/(1.0-_QUAD_RHO**(-2))*_QUAD_RHO**(-32)
# Analytic E_2.0 bounds (ae = 1.25, be = 0.75; sin^2 and cos^2 keep Re > 0 on every dyadic panel).
_DYAD_JAC_SUM = 0.738   # sum_{j=1}^8 jac_j + (C8/C16)*sum_{j>=9} jac_j = 0.737266 < 0.738 on E_2.0
_DYAD_JAC_HI = 0.431    # max_{E_2.0} (pi/8)|sin(2 th)| on [pi/4, pi/2]
_TRIG_JAC_FULL = 1.397  # max_{E_2.0} (pi/4)|sin(2 th)| on [0, pi/2]
_SEC_PHI_MAX = 1.164    # max sec(arg) over convex sector |arg z| <= 2*atan(3/sqrt(119)) < 0.537 rad
_TRIG_RAT_S2 = 0.098    # max Im(sin^2)^2 / Re(sin^2) on dyadic [a_j, 2 a_j]
_TRIG_RAT_1PS2 = 0.387  # max Im(sin^2)^2 / Re(1 + sin^2) on [0, pi/2]
_TRIG_MAX_S2 = 1.204    # max |sin^2(th)| on [0, pi/2] over E_2.0
_TRIG_MAX_JAC_SIN = 1.380  # max |(pi/4)*sin(2 th)*sin(th)| on [0, pi/2] over E_2.0
_TRIG_NEG_S2 = 0.185    # max -Re(sin^2(th)) on [0, pi/2] over E_2.0
_ULIN_MAX_U = 1.125     # max |u| on [0, 1] over E_2.0
_ULIN_NEG = 0.075       # max -Re(u^2) on [0, 1] over E_2.0
_UDYAD_RAT = 0.601      # max Im(u^2)^2 / Re(u^2) on [1, 2] over E_2.0
_UDYAD_MAX_U = 2.125    # max |u| on [1, 2] over E_2.0
_UDYAD_MIN_U = 0.875    # min |u| on [1, 2] over E_2.0
_DUFFY_RAT = 0.185      # max Im(lam^2)^2 / Re(1 + lam^2) on [0, 1] over E_2.0
_TAN_SIN_PHI = 0.305    # tan(phi_max)*sin(phi_max) bounding Im(s)^2/Re(s) <= |s|*0.305 in sector


def q2_subdivide_1d(ctrl, a, b, axis=-1):
    """Exact De Casteljau Q2 Bernstein control points on [a, b] within [0, 1]."""
    arr = np.moveaxis(np.asarray(ctrl, float), axis, 0)
    b0, b1, b2 = arr[0], arr[1], arr[2]
    ma, mb = 1.0-a, 1.0-b
    c0 = ma*ma*b0+2.0*ma*a*b1+a*a*b2
    c1 = ma*mb*b0+(ma*b+a*mb)*b1+a*b*b2
    c2 = mb*mb*b0+2.0*mb*b*b1+b*b*b2
    return np.moveaxis(np.stack((c0, c1, c2), axis=0), 0, axis)


def q2_box_hull(ctrl, bounds):
    """Exact Q2 Bernstein control points on sub-box ``bounds`` = ((x0,x1),(y0,y1),(z0,z1))."""
    out = np.asarray(ctrl, float)
    for k, (lo, hi) in enumerate(bounds):
        out = q2_subdivide_1d(out, float(lo), float(hi), axis=k-3)
    return out


def _quad_to_bernstein(vals, axis=-1):
    """Convert 3 equally spaced values on [0, 1] along ``axis`` to Q2 Bernstein control points."""
    arr = np.moveaxis(np.asarray(vals, float), axis, 0).copy()
    arr[1] = 2.0*arr[1]-0.5*(arr[0]+arr[2])
    return np.moveaxis(arr, 0, axis)


def _disp(t, tau, u_stages, *, lo=0, hi=None):
    # Unit stages only. Keep the adjacent stage where squared nodes can round across a cut.
    tot = np.zeros_like(tau, dtype=float)
    n = len(u_stages)
    for k in range(lo, n if hi is None else min(hi, n)):
        tot += u_stages[k]*np.maximum(np.minimum(t, float(k+1))-np.maximum(tau, float(k)), 0.0)
    return tot


def _corner_weight(t0, n_int, k):
    return sum(1.0 if k == m else (2.0 if k < m else 0.0) for m in range(int(t0), n_int))


def _w_lin(a):
    return max(float(a), 0.0)**2.5


def _corner_lin_weight(t0, n_int, k):
    return (_w_lin(n_int-k)-_w_lin(n_int-k-1))-(_w_lin(t0-k)-_w_lin(t0-k-1))


def _edge_drift_exact(d, changes, u_stages, pace_stages, t0, n_int, *, return_abs=False):
    """Exact 2D half-plane edge flux per metre over [t0, n_int] for stagewise drift."""
    total = 0.0
    abs_total = 0.0
    for m in range(int(t0), n_int):
        ts_u, dts_u = _gl_trig_unit(m, 16)
        ts_d, dts_d = (None, None)
        for k in range(m+1):
            ck = changes[k]
            if ck == 0.0:
                continue
            if k == m-1:
                if ts_d is None:
                    ts_d, dts_d = _gl_trig_dyadic(m, 16, left_k=_TRIG_DYAD_K)
                ts, dts = ts_d, dts_d
            else:
                ts, dts = ts_u, dts_u
            lo = max(0, k-1)
            for ti, dti in zip(ts, dts, strict=True):
                t = float(ti)
                uu, duu = _gl_u_panels(t-min(t, float(k+1)), t-float(k), 16)
                ss = uu*uu
                tau = t-ss
                an = _disp(t, tau, u_stages, lo=lo, hi=m+1)
                ap = _disp(t, tau, pace_stages, lo=lo, hi=m+1)
                v = -ap/(math.sqrt(2.0*d)*uu)
                rest_v = 0.5*v*erfc(-v/math.sqrt(2.0))+np.exp(-0.5*v*v)/math.sqrt(2.0*math.pi)
                kern = (d/math.sqrt(2.0*math.pi))*np.exp(-an*an/(4.0*d*ss))*rest_v
                term = ck*float(duu@(2.0*uu*kern))
                total += float(dti)*term
                abs_total += abs(float(dti)*term)
    return (total, abs_total) if return_abs else total


def _flux_drift_inner_closed(d, a_base, u, s0, s1):
    """Exact inner integral of D*exp(-(a_base+u*s)^2/(4*D*s))/sqrt(4*pi*D*s) over [s0, s1]."""
    if s1 <= s0:
        return 0.0
    if a_base < 0.0 or (a_base == 0.0 and u < 0.0):
        a_base, u = -a_base, -u
    if abs(u)*math.sqrt(s1/d) < 1e-2:
        uu, duu = _gl_u_panels(s0, s1, 16)
        ss = uu*uu
        a = a_base+u*ss
        return float(duu@np.exp(-a*a/(4.0*d*ss)))*math.sqrt(d/math.pi)

    def anti(s):
        if s <= 0.0:
            return 0.0
        sq = math.sqrt(4.0*d*s)
        f = (a_base+u*s)/sq
        g = (a_base-u*s)/sq
        t1 = -math.erfc(f)
        if g >= 0.0:
            t2 = math.exp(-f*f)*float(erfcx(g))
        else:
            t2 = 2.0*math.exp(-a_base*u/d)-math.exp(-f*f)*float(erfcx(-g))
        return (d/(2.0*u))*(t1+t2)

    return anti(s1)-anti(s0)


def _flux_drift_exact(d, powers, u_stages, t0, n_int, *, return_abs=False):
    total = 0.0
    abs_total = 0.0
    for m in range(int(t0), n_int):
        ts_u, dts_u = _gl_trig_unit(m, 16)
        ts_d, dts_d = (None, None)
        for k in range(m+1):
            pk = powers[k]
            if pk == 0.0:
                continue
            if k == m-1:
                if ts_d is None:
                    ts_d, dts_d = _gl_trig_dyadic(m, 16, left_k=_TRIG_DYAD_K)
                ts, dts = ts_d, dts_d
            else:
                ts, dts = ts_u, dts_u
            uk = float(u_stages[k])
            for ti, dti in zip(ts, dts, strict=True):
                t = float(ti)
                s0 = t-min(t, float(k+1))
                s1 = t-float(k)
                a0 = float(_disp(t, np.array([t-s0]), u_stages, lo=k, hi=m+1)[0])
                term = pk*_flux_drift_inner_closed(d, a0-uk*s0, uk, s0, s1)
                total += float(dti)*term
                abs_total += abs(float(dti)*term)
    return (total, abs_total) if return_abs else total


def _kern_uv(d, s_arr, a_arr, ad, bd):
    """4*sqrt(s*a)*K(r; s, a) with the 1/s factor cancelled via mu + bd = s*(ad + bd)/(a + s)."""
    denom = a_arr+s_arr
    inv_d = 1.0/denom
    var = 2.0*d*a_arr*s_arr*inv_d
    mu = (s_arr*ad-a_arr*bd)*inv_d
    sq_2v = np.sqrt(2.0*var)
    e_ab = np.exp(-(ad*ad/(4.0*d*a_arr)+bd*bd/(4.0*d*s_arr)))
    e_sum = np.exp(-((ad+bd)**2)/(4.0*d*denom))
    return (1.0/(4.0*math.pi*d))*inv_d*(4.0*d*a_arr*e_ab+(ad+bd)*math.sqrt(math.pi)*sq_2v*e_sum*erf(mu/sq_2v))


def _rect_duffy_uv(d, rf, s_lo, s_hi, a_lo, a_hi, u_stages, n=16, *,
                   a_stages, s_stages, back_cache, fwd_cache):
    """Integrate 1st-order jump kernel over [s_lo, s_hi] x [a_lo, a_hi] in pole-free (u, v) = (sqrt(s), sqrt(a))."""
    if s_hi <= s_lo or a_hi <= a_lo:
        return 0.0
    a_s0, a_s1 = a_stages
    s_s0, s_s1 = s_stages
    if s_lo == 0.0 and a_lo == 0.0:
        u_hi, v_hi = math.sqrt(s_hi), math.sqrt(a_hi)
        mm = min(u_hi, v_hi)
        x, wx = _gl_lin(0.0, mm, n)
        t, wt = _gl_lin(0.0, 1.0, n)
        xx, tt = x[:, None], t[None, :]
        ww = (wx[:, None]*wt[None, :])*xx
        s1, a1 = xx*xx, (tt*xx)**2
        tot = float(np.sum(ww*_kern_uv(
            d, s1, a1,
            ad=_disp(rf, rf-a1, u_stages, lo=a_s0, hi=a_s1),
            bd=_disp(rf+s1, np.full_like(s1, rf), u_stages, lo=s_s0, hi=s_s1),
        )))
        tot += float(np.sum(ww*_kern_uv(
            d, a1, s1,
            ad=_disp(rf, rf-s1, u_stages, lo=a_s0, hi=a_s1),
            bd=_disp(rf+a1, np.full_like(a1, rf), u_stages, lo=s_s0, hi=s_s1),
        )))
        if u_hi > mm:
            uu, duu = _gl_u_panels(mm*mm, u_hi*u_hi, n)
            vv, dvv = _gl_lin(0.0, mm, n)
        elif v_hi > mm:
            vv, dvv = _gl_u_panels(mm*mm, v_hi*v_hi, n)
            uu, duu = _gl_lin(0.0, mm, n)
        else:
            return tot
        s_vec, a_vec = uu*uu, vv*vv
        ad_v = _disp(rf, rf-a_vec, u_stages, lo=a_s0, hi=a_s1)[None, :]
        bd_v = _disp(rf+s_vec, np.full_like(s_vec, rf), u_stages, lo=s_s0, hi=s_s1)[:, None]
        return tot+float(np.sum((duu[:, None]*dvv[None, :])*_kern_uv(d, s_vec[:, None], a_vec[None, :], ad_v, bd_v)))

    # At zero the opposite panel determines the split, so only share positive bounds.
    forward = fwd_cache.get(s_lo) if s_lo > 0.0 else None
    if forward is None:
        uu, duu = _gl_u_panels(s_lo, s_hi, n, split_at=a_lo if s_lo == 0.0 else None)
        s_vec = uu*uu
        bd_v = _disp(rf+s_vec, np.full_like(s_vec, rf), u_stages, lo=s_s0, hi=s_s1)[:, None]
        if s_lo > 0.0:
            fwd_cache[s_lo] = s_vec, duu, bd_v
    else:
        s_vec, duu, bd_v = forward
    backward = back_cache.get(a_lo) if a_lo > 0.0 else None
    if backward is None:
        vv, dvv = _gl_u_panels(a_lo, a_hi, n, split_at=s_lo if a_lo == 0.0 else None)
        a_vec = vv*vv
        ad_v = _disp(rf, rf-a_vec, u_stages, lo=a_s0, hi=a_s1)[None, :]
        if a_lo > 0.0:
            back_cache[a_lo] = a_vec, dvv, ad_v
    else:
        a_vec, dvv, ad_v = backward
    return float(np.sum((duu[:, None]*dvv[None, :])*_kern_uv(d, s_vec[:, None], a_vec[None, :], ad_v, bd_v)))


_JUMP_CACHE_MAX_ENTRIES = 1024
# Measured 1,024-entry dict + keys + ndarray headers/buffers ~= 3.68 MiB <= 4 MiB.
JUMP_CACHE_BYTES = 4 << 20


def _flux_jump_1st_order_drift(d, powers, u_stages, j_stages, t0, n_int, *, return_abs=False, jump_cache=None):
    """Exact 1st-order wall-jump flux perturbation around piecewise-constant drift U_k."""
    total = 0.0
    abs_total = 0.0
    u_key = None if jump_cache is None else tuple(float(u) for u in u_stages)
    t0_i = int(t0)
    for m in range(n_int):
        jm = j_stages[m]
        if jm == 0.0:
            continue
        cut_stages = range(max(m, t0_i), n_int)
        split_k = max(0, m-1)
        # Contiguous groups preserve k order and use different quadrature grids.
        for left_k, ks in ((0, range(split_k)), (_TRIG_DYAD_K, range(split_k, m+1))):
            group_ks = [k for k in ks if powers[k] != 0.0]
            if not group_ks:
                continue
            rs, drs = _gl_trig_dyadic(m, 16, left_k=left_k, right_k=_TRIG_DYAD_K)
            vecs = {}
            missing = []
            for k in group_ks:
                for j in cut_stages:
                    ckey = None if jump_cache is None else (float(d), u_key, m, k, j)
                    vec = None if jump_cache is None else jump_cache.get(ckey)
                    if vec is None:
                        vec = np.empty(len(rs), dtype=np.float64)
                        missing.append((k, j, ckey, vec))
                    vecs[k, j] = vec
            if missing:
                for ir, r in enumerate(rs):
                    rf = float(r)
                    back_cache = {}
                    fwd_cache = {}
                    for k, j, _, vec in missing:
                        vec[ir] = _rect_duffy_uv(
                            d, rf,
                            0.0 if j == m else float(j)-rf,
                            float(j+1)-rf,
                            rf-min(rf, float(k+1)),
                            rf-float(k),
                            u_stages, 16,
                            a_stages=(max(0, k-1), m+1), s_stages=(m, j+2),
                            back_cache=back_cache, fwd_cache=fwd_cache,
                        )
                del back_cache, fwd_cache
                if jump_cache is not None:
                    for _, _, ckey, vec in missing:
                        if len(jump_cache) >= _JUMP_CACHE_MAX_ENTRIES:
                            break
                        vec.setflags(write=False)
                        jump_cache[ckey] = vec
            # Reduce in the original (m, k, r, j) order, even on partial hits.
            for k in group_ks:
                pk = powers[k]
                cut_vecs = [vecs[k, j] for j in cut_stages]
                for dr, *vals in zip(drs, *cut_vecs, strict=True):
                    term = pk*sum(map(float, vals))
                    total += float(dr)*jm*term
                    abs_total += abs(float(dr)*jm*term)
            del cut_vecs, vecs, missing
    return (total, abs_total) if return_abs else total


def _quad_err_flux_drift(d, powers, u_stages, t0, n_int):
    """Split bound (real tail + outer on E_2.0 + inner roundoff/low-speed) for _flux_drift_exact."""
    u_max = max((abs(float(u)) for u in u_stages), default=0.0)
    n_f = float(n_int)
    p2 = (u_max*u_max*n_f)/d
    root_d = math.sqrt(d/math.pi)
    # Closed-form inner uses switch |u|*sqrt(s1/d) >= 1e-2 (roundoff <= 1e-12); fallback is 16-pt linear-u.
    scale_in = root_d*max(1e-12, _QUAD_C16*_ULIN_MAX_U*math.exp(0.25*p2*_ULIN_NEG))
    # k == m: entire in sin(th); inner = sin(th)*int_0^1 exp(-u_m^2 sin^2(th) y^2 / (4 D)) dy.
    out_same = root_d*_QUAD_C16*_TRIG_MAX_JAC_SIN*math.exp(0.25*p2*_TRIG_NEG_S2)
    # k == m - 1: dyadic outer keeps Re(s0) > 0; straight-line contour has |int_0^1 dxi/(2 sqrt(|s0+xi|))| <= 1.
    tail_adj = _TRIG_TAIL_SIN2*root_d
    out_adj = root_d*_QUAD_C16*(_DYAD_JAC_SUM+_DYAD_JAC_HI)*math.exp(0.25*p2*max(_TRIG_RAT_S2, _TAN_SIN_PHI*n_f))
    # k <= m - 2: single panel has Re(s) >= 0.8157 > 0, so |int ds/(2 sqrt(s))| <= 1/(2 sqrt(0.8157)) < 0.56.
    out_far = 0.56*root_d*_QUAD_C16*_TRIG_JAC_FULL*math.exp(0.25*p2*_TRIG_RAT_1PS2)
    err = 0.0
    for m in range(int(t0), n_int):
        for k in range(m+1):
            pk = abs(float(powers[k]))
            if pk == 0.0:
                continue
            if k == m:
                err += pk*(out_same+scale_in)
            elif k == m-1:
                err += pk*(tail_adj+out_adj+scale_in)
            else:
                err += pk*(out_far+scale_in)
    return err


def _edge_rv_env(pe, exp_an):
    # |rest_v(v)| <= 0.5*|v|*(1 + (2/sqrt(pi))*|v/sqrt(2)|*exp((Im v)^2/2)) + exp(Re(-v^2/2))/sqrt(2*pi)
    v_abs = pe*_UDYAD_MAX_U/(math.sqrt(2.0)*_UDYAD_MIN_U)
    return (0.5*v_abs*(1.0+(2.0/math.sqrt(math.pi))*(v_abs/math.sqrt(2.0))*exp_an)
            +exp_an/math.sqrt(2.0*math.pi))


def _quad_err_edge_drift(d, changes, u_stages, pace_stages, t0, n_int):
    """Split bound (real tail + outer on E_2.0 + real-node inner) for _edge_drift_exact."""
    u_max = max((abs(float(u)) for u in u_stages), default=0.0)
    p_max = max((abs(float(v)) for v in pace_stages), default=0.0)
    pe = max(u_max, p_max)*math.sqrt(float(n_int)/d)
    p2 = pe*pe
    n_f = float(n_int)
    sq_n = math.sqrt(n_f)
    # Real tail envelope (for k == m - 1 on [0, _TRIG_EPS]): real s in [0, n_int], rest_v <= 1/sqrt(2*pi) + pe/sqrt(2).
    m_real = (d/math.sqrt(2.0*math.pi))*(1.0/math.sqrt(2.0*math.pi)+pe)*n_f
    tail_err = _TRIG_TAIL_SIN2*m_real
    # Outer on E_2.0 along straight-line s in [s0(t), s1(t)] with Re(s) > 0 everywhere.
    exp_out_adj = math.exp(0.25*p2*max(_TRIG_RAT_S2, _TAN_SIN_PHI*n_f))
    exp_out_far = math.exp(0.25*p2*max(_TRIG_RAT_1PS2, _TAN_SIN_PHI*n_f))
    base_out_adj = (d/math.sqrt(2.0*math.pi))*exp_out_adj*_edge_rv_env(pe*_TRIG_MAX_S2, exp_out_adj)*n_f
    base_out_far = (d/math.sqrt(2.0*math.pi))*exp_out_far*_edge_rv_env(pe*_TRIG_MAX_S2, exp_out_far)*n_f
    # Inner at real outer nodes t_i: s_lo >= _TRIG_TAIL_SIN2 for dyadic panels => bounded panel count.
    max_dyad_pan = 1+math.ceil(math.log(max(n_f/_TRIG_TAIL_SIN2, 1.0), 4.0))
    exp_in = math.exp(0.25*p2*max(_UDYAD_RAT, _ULIN_NEG))
    base_in = (d/math.sqrt(2.0*math.pi))*exp_in*_edge_rv_env(pe, exp_in)
    inner_err = max_dyad_pan*(2.0*_UDYAD_MAX_U*sq_n)*base_in*_QUAD_C16
    err = 0.0
    for m in range(int(t0), n_int):
        for k in range(m+1):
            ck = abs(float(changes[k]))
            if ck == 0.0:
                continue
            if k == m-1:
                outer_err = (_DYAD_JAC_SUM+_DYAD_JAC_HI)*base_out_adj*_QUAD_C16
                err += ck*(tail_err+outer_err+inner_err)
            else:
                outer_err = _TRIG_JAC_FULL*base_out_far*_QUAD_C16
                err += ck*(outer_err+inner_err)
    return err


def _quad_err_flux_jump(d, powers, u_stages, j_stages, t0, n_int):
    """Split bound (real tails + outer on E_2.0 + real-node inner) for _flux_jump_1st_order_drift."""
    u_max = max((abs(float(u)) for u in u_stages), default=0.0)
    pe = u_max*math.sqrt(float(n_int)/d)
    p2 = pe*pe
    n_f = float(n_int)
    # Real tail envelope on [0, _TRIG_EPS] and [pi/2 - _TRIG_EPS, pi/2]:
    # |K_uv| <= (1/pi)*(1 + pe*(1 + pe)) over area du*dv <= n_int.
    m_real = (1.0/math.pi)*(1.0+pe*(1.0+pe))*n_f
    # Outer on E_2.0 along straight-line (s, a) in convex sector |arg z| <= 0.537 rad (sec <= _SEC_PHI_MAX).
    exp_out = math.exp(0.5*p2*max(_TRIG_RAT_1PS2, _TAN_SIN_PHI*n_f))
    k_env_out = (_SEC_PHI_MAX/math.pi)*exp_out*(1.0+_SEC_PHI_MAX*pe*(1.0+pe))*n_f
    # Inner at real outer nodes r_i: at most n_int s_cuts; each rect has <= max_dyad_pan panels per axis.
    max_dyad_pan = 1+math.ceil(math.log(max(n_f/_TRIG_TAIL_SIN2, 1.0), 4.0))
    exp_in = math.exp(0.5*p2*max(_UDYAD_RAT, _DUFFY_RAT, _ULIN_NEG))
    k_env_in = (_SEC_PHI_MAX/math.pi)*exp_in*(1.0+_SEC_PHI_MAX*pe*(1.0+pe))
    # 2D product-rule error over at most n_int stage cuts, (2*max_dyad_pan) panels along each axis.
    inner_err = n_f*2.0*max_dyad_pan*n_f*k_env_in*_QUAD_C16
    err = 0.0
    for m in range(n_int):
        jm = abs(float(j_stages[m]))
        if jm == 0.0:
            continue
        for k in range(m+1):
            pk = abs(float(powers[k]))
            if pk == 0.0:
                continue
            if k >= m-1:
                jac = 2.0*_DYAD_JAC_SUM
                tail = 2.0*_TRIG_TAIL_SIN2*m_real
            else:
                jac = _DYAD_JAC_SUM+_DYAD_JAC_HI
                tail = _TRIG_TAIL_SIN2*m_real
            outer_err = jac*k_env_out*_QUAD_C16
            err += jm*pk*(tail+outer_err+inner_err)
    return err


def _m0_bar_stages(d, edges, l_win, centre_stages):
    """Strict panel upper bound on sup_y |p_U(y, max(u-L, 0), u)| for piecewise U_k.

    Uses exact Lipschitz pads in both y and u (no empirical safety factor).
    """
    n_int = len(centre_stages)
    if all(abs(uk-centre_stages[0]) < 1e-12 for uk in centre_stages):
        return _m0_bar(edges, l_win, centre_stages[0])
    m = len(edges)-1
    out = np.empty(m)
    max_u = max(abs(uk) for uk in centre_stages)
    m0_cap = 0.5*(1.0+math.erf(max_u*math.sqrt(l_win/(4.0*d))))
    root = math.sqrt(math.pi*d)
    y_span = max(300.0, 6.0*math.sqrt(4.0*d*float(n_int))+max_u*float(n_int))
    n_y = max(2400, int(math.ceil(2.0*y_span/5.0)))
    dy_g = 2.0*y_span/n_y
    y_g = np.linspace(-y_span+dy_g/2.0, y_span-dy_g/2.0, n_y)
    for j in range(m):
        u0, u1 = float(edges[j]), float(edges[j+1])
        if u1 <= min(l_win, 1.0)+1e-12:
            out[j] = 0.5*(1.0+math.erf(abs(centre_stages[-1])*math.sqrt(u1/(4.0*d))))
        elif u0 <= l_win+1e-12:
            out[j] = m0_cap
        else:
            u_mid = 0.5*(u0+u1)
            tau = float(n_int)-u_mid
            t_start = float(n_int)-l_win
            r0 = u0-l_win
            acc = np.zeros_like(y_g)
            u_pad = 0.0
            y_pad = 0.0
            for st_k in range(int(math.floor(t_start)), n_int):
                ta = max(t_start, float(st_k))
                tb = min(float(n_int), float(st_k+1))
                if tb <= ta:
                    continue
                s_lo, s_hi = ta-tau, tb-tau
                ck = centre_stages[st_k]
                a_at_stk = float(_disp(float(st_k), np.array([tau]), centre_stages)[0])
                y_shift = a_at_stk+ck*(tau-float(st_k))
                acc += _p_u(y_g+y_shift, s_lo, s_hi, ck)
                y_pad += 0.5*dy_g*(1.0/math.sqrt(s_lo)-1.0/math.sqrt(s_hi))/(2.0*root)
                # Exact |d/ds _half_erfc| <= |c|/(4*sqrt(pi*D*s)) + 1/(2*sqrt(2*pi*e)*s).
                u_pad += 0.5*(u1-u0)*2.0*(max_u/(4.0*root*math.sqrt(r0))+_INV_2_SQRT_2PIE/r0)
            out[j] = min(float(np.abs(acc).max())+y_pad+u_pad, m0_cap)
    return out


def _volterra_linear_splits(edges, m0, ls_apart, lc_changes, hs_hom):
    """Exact linear Volterra split q = q_1 + q_rem (q_1 = L_apart(m0)) sharing q_1 and its homogeneous solve."""
    m = len(edges)-1
    u_lo, u_hi = edges[:-1], edges[1:]
    h = u_hi-u_lo
    di_lo = np.maximum(u_lo[:, None]-u_lo[None, :], 0.0)
    di_hi = np.maximum(u_lo[:, None]-u_hi[None, :], 0.0)
    sing_int = 2.0*(np.sqrt(di_lo)-np.sqrt(di_hi))
    tri = np.tril(np.ones((m, m), dtype=bool), k=-1)
    q1 = np.where(tri, ls_apart*sing_int, 0.0)@m0+2.0*ls_apart*np.sqrt(h)*m0
    sol_chs = []
    for lc in lc_changes:
        sol_ch = _solve_volterra(
            edges, (m0,),
            lambda d: np.zeros_like(d),
            lambda d, lc=lc: np.full_like(d, lc),
            lambda d: np.full_like(d, hs_hom),
            lambda d: np.zeros_like(d),
        )
        if sol_ch is None:
            return None, None
        sol_chs.append(sol_ch[0])
    sol_hq1 = _solve_volterra(
        edges, (q1,),
        lambda d: np.full_like(d, hs_hom),
        lambda d: np.zeros_like(d),
        lambda d: np.full_like(d, hs_hom),
        lambda d: np.zeros_like(d),
    )
    if sol_hq1 is None:
        return None, None
    hq1 = sol_hq1[0]
    return q1, tuple(sol_ch+hq1 for sol_ch in sol_chs)


_V_WIN_MAX = 0.5


def _mean_max(d, speed, t):
    """Expected maximum displacement of Brownian motion with signed drift."""
    root = np.sqrt(t)
    if speed == 0.0:
        return 2.0*math.sqrt(d/math.pi)*root
    z = speed*root/(2.0*math.sqrt(d))
    return math.sqrt(d/math.pi)*root*np.exp(-z*z)+0.5*speed*t*erfc(-z)+d*erf(z)/speed


def _gets_t(d, speed, t_arr):
    spread = 2.0*math.sqrt(d/math.pi)*np.sqrt(t_arr)
    moved = speed*t_arr
    return spread+moved, d*t_arr+moved*spread+0.5*moved**2


def _comes_n(d, away, speed, n_int):
    return min(1.0, 2.0*math.erfc(max(away-speed*n_int, 0.0)/math.sqrt(4.0*d*n_int)))


def _strays_n(moves, sides, n_int):
    d = float(DIFFUSED)
    deep_m = _DEEP_BASE*math.sqrt(float(n_int))
    wide = math.sqrt(4.0*d*n_int)
    left = deep_m-2.0*max(moves)*n_int
    z = max(left, 0.0)/wide
    return (
        3.0
        *(wide*(math.exp(-z*z)/math.sqrt(math.pi)-z*math.erfc(z))+max(-left, 0.0))
        *math.prod(v+8.0*deep_m for v in sides)
    )


def _spread_J_int(ac, sc, ta, tb):
    """Exact closed-form integral over t in [ta, tb] of J(t - ac, sc - t)."""
    if tb <= ta or sc <= ac:
        return 0.0
    C = float(sc - ac)
    sqC = math.sqrt(C)
    C15 = C * sqC

    def F(t):
        A = max(float(t - ac), 0.0)
        s = max(float(sc - t), 0.0)
        return (0.4 * (A ** 2.5) - C15 * t - 1.5 * sqC * (s * s) + 0.8 * (s ** 2.5)) / (3.0 * math.sqrt(math.pi))

    return F(tb) - F(ta)


def _spread_weight(t0, n_int, k, m):
    """Exact closed-form 1st-order spread weight W_spread(t0, n_int; k, m) (in units of sqrt(D))."""
    if m < k or m >= n_int:
        return 0.0
    ta, tb = float(m), float(m + 1)

    def piece(sc):
        if sc <= ta:
            return 0.0
        hi = min(tb, float(sc))
        val = _spread_J_int(float(k), float(sc), ta, hi)
        if m > k:
            val -= _spread_J_int(float(k + 1), float(sc), ta, hi)
        return val

    return piece(n_int) - piece(t0)



def _beside_multi(paces, jumps_k, off_k, along_k, turn, powers, t0, n_int, *,
                    inward_only=None, pace_abs_max=None, lin_wts=None):
    """Exact stagewise-drift mirror-at-base block-edge bound (per D * length) over [t0, n_int]."""
    paces_arr = np.asarray(paces, float)
    jumps_arr = np.asarray(jumps_k, float)
    off_arr = np.asarray(off_k, float)
    along_arr = np.asarray(along_k, float)
    pw_arr = np.asarray(powers, float)
    lin_wts_arr = (np.array([_corner_lin_weight(t0, n_int, k) for k in range(n_int)], float)
                   if lin_wts is None else np.asarray(lin_wts, float))
    pw_lin = pw_arr*lin_wts_arr
    inw_arr = [bool(p <= 0.0) for p in paces_arr] if inward_only is None else list(inward_only)
    pabs_arr = np.abs(paces_arr) if pace_abs_max is None else np.asarray(pace_abs_max, float)

    total = 0.0
    for m in range(n_int):
        inward_m = all(inw_arr[m:])
        p_abs_m = float(pabs_arr[m:].max())
        pace_arg_m = p_abs_m * (-1.0 if inward_m else 1.0)
        off_t = float(off_arr[m])
        off_adj = float(off_arr[m:].max())
        along_t = float(along_arr[m])
        along_adj = float(along_arr[m:].max())
        jumps_t = float(jumps_arr[m])
        jumps_adj = float(jumps_arr[m:].max())

        enters_adj = max(pace_arg_m, 0.0) + off_adj
        pace_a_m = abs(pace_arg_m)
        fast_adj = pace_a_m + off_adj
        both_adj = math.hypot(off_adj, along_adj)
        way_adj = max(enters_adj, jumps_adj / 2.0)
        p_mirror_m = float(pabs_arr[:m + 1].max())

        ts, dts = _gl_trig_unit(m, 32)
        for ti, dti in zip(ts, dts, strict=True):
            t = float(ti)
            s1 = float(n_int)-t
            s0 = max(float(t0)-t, 0.0)
            dur = s1-s0
            if dur <= 0.0:
                continue
            ss1 = math.sqrt(s1)
            q_wt = sum(abs(float(pw_arr[k]))*(math.sqrt(max(t-float(k), 0.0))-math.sqrt(max(t-float(k+1), 0.0)))/math.sqrt(math.pi) for k in range(m+1))
            q_u2_wt = sum(abs(float(pw_arr[k]))*(max(t-float(k), 0.0)**1.5-max(t-float(k+1), 0.0)**1.5) for k in range(m+1))
            t_wt = sum(abs(float(pw_arr[k]))*max(min(t, float(k+1))-float(k), 0.0) for k in range(m+1))
            if s0 <= 0.0:
                p_hit0 = 1.0
                dl2 = 0.5*s1
            else:
                p_hit0 = (2.0/math.pi)*math.acos(math.sqrt(s0/s1))
                dl2 = (s1*math.atan(math.sqrt(dur/s0))-math.sqrt(s0*dur))/math.pi
            dl4_4th = 0.9307*math.sqrt(dur)*p_hit0**0.25
            fs = fast_adj * ss1
            as_ = along_adj * ss1
            ws = way_adj * ss1
            bs = both_adj * ss1
            # Exact time-averaged squared speed p_rms^2(t) = (1/s1) int_t^N p(r)^2 dr (DDS / Ito isometry)
            p_rms2 = sum(
                (float(pabs_arr[j])**2) * max(min(float(n_int), float(j + 1)) - max(t, float(j)), 0.0)
                for j in range(m, n_int)
            ) / s1 if inward_m else pace_a_m**2
            reach_s = 2.0/math.sqrt(math.pi)+as_
            stay_s = 1.0 + fast_adj * (dl4_4th + fast_adj * s1 / 2.0)
            time_s = math.sqrt(dl2) + fast_adj * s1 / 2.0
            grow_s = (
                float(erfcx(-4.0*ws))**0.25
                *math.exp(ws*fs+as_**2)
                *math.sqrt(2.0*float(erfcx(-2.0*as_))-1.0)
            )
            more_turn = t_wt*ss1*reach_s*(
                float(erfcx(-fs - as_)) * off_t / 2.0
                + float(erfcx(-bs)) * (2.0 * turn + 1.5 * along_t * ss1 * off_t)
            )*p_hit0
            more_girs = q_wt*(
                1.3039 * math.hypot(off_t, along_t) * s1 * math.sqrt(p_hit0) * math.exp(bs**2 / 4.0)
                + ss1 * reach_s * (along_t * (2.0 * math.sqrt(dur) + along_adj * dur) + (2.0 * off_t + jumps_t) * time_s)
            )
            p_w_direct = q_wt * ss1 * reach_s * off_t * time_s
            if inward_m:
                # Exact: p(r) <= 0 and dL_r >= 0 => int p dL <= 0 a.s. => E[Z^2] <= exp(p_rms^2 * s1)
                mean_s1 = math.exp(p_rms2 * s1)
            else:
                p_s1 = pace_a_m * ss1
                mean_s1 = 2.0*p_s1/math.sqrt(math.pi)+(1.0+2.0*p_s1**2)*float(erfcx(-p_s1))
            climb_0 = 2.0*ss1/math.sqrt(math.pi)
            # Brownian & drift-squared terms use exact p_rms2; reflection local-time term keeps pace_a_m^2
            u2_p = q_wt*climb_0*(
                p_rms2 * (0.9683 + 0.25) * s1 * math.sqrt(p_hit0)
                + (pace_a_m**2) * 1.3916 * ss1 * dl4_4th
                + p_rms2 * pace_a_m * 0.177 * (s1**1.5) * math.sqrt(p_hit0)
            )
            u2_q = pace_a_m * p_mirror_m * (q_u2_wt / (18.0 * math.pi)) * ss1 * math.sqrt(p_hit0) * (1.0 + pace_a_m * ss1 / math.sqrt(2.0))
            u2_part = (u2_p+u2_q)*math.sqrt(mean_s1)
            total += float(dti)*(
                grow_s*(stay_s*(more_turn+more_girs)+p_w_direct)
                + u2_part
            )

    # Couple reflected lattice walks by identical steps, suppressing steps into
    # the missing quadrant. Coordinate order survives even at the corner.
    # Thus the upper-right target probability increases in y in the limit.
    # Bound both cumulative responses before taking the window difference.
    cross_err = 0.0
    for k in range(n_int - 1):
        dp_max = float(np.abs(paces_arr[k + 1:] - paces_arr[k]).max())
        wt_k = lin_wts_arr[k] + 2.0 * (_w_lin(t0-k) - _w_lin(t0-k-1))
        cross_err += abs(float(pw_arr[k])) * float(_CORNER[1]) * 1.01 * wt_k * dp_max
    # Per-stage _CORNER[1] 1% uncertainty
    corner_err = 0.01 * float(_CORNER[1]) * sum(
        abs(float(pw_lin[k])) * float(pabs_arr[k]) for k in range(n_int)
    )
    return total + cross_err + corner_err


def _oct_range(lo, hi, mid, step, half_idx):
    base = mid+(half_idx-1)*step
    return (max(0.0, min(1.0, (lo-base)/step)), max(0.0, min(1.0, (hi-base)/step)))


def _leaves_multi(stages, speeds_list, plates_list, axis, up, spans, entry_k, t0, n_int, *, jump_cache=None):
    """Heating (K m^3) leaving one far-wall patch over [t0, n_int], and its error bound.

    Quadrature error on ``_flux_drift_exact``, ``_edge_drift_exact``, and
    ``_flux_jump_1st_order_drift`` is bounded by ``proved_quad_err`` using a split
    triangle-inequality bound: elementary real endpoint tails (where ``s0 = sin^2(th)``
    or ``s_cut = cos^2(th)`` approaches a stage-change ``log`` branch point),
    outer 16-pt ``_gl_trig_dyadic`` / ``_gl_trig_unit`` error on ``E_2.0`` (where
    ``Re(s) > 0`` and ``Re(a) > 0`` everywhere on the straight-line inner contour),
    and real-node inner error (exact closed-form ``_flux_drift_inner_closed``,
    ``_gl_u_panels``, and pole-free Duffy triangles ``_rect_duffy_uv``).
    The ``1e-6 * leaves_abs`` term inside ``max(1e-6 * leaves_abs, proved_quad_err)``
    is an explicit floating-point/roundoff safety floor above ``proved_quad_err``.
    The repeat-crossing factor ``most`` reuses ``contact_outer._count`` (``c = 1.12``)
    over the full horizon ``[0, n_int]`` (scaled by ``sqrt(n_int / d)``).
    """
    d = float(DIFFUSED)
    root, unit = math.sqrt(math.pi*d), math.sqrt(d/math.pi)
    step = np.array(stages[-1].step, float)
    middle = np.array(stages[-1].middle, float)
    out = 1.0 if up else -1.0
    along = [a for a in range(3) if a != axis]
    half = [int(up) if a == axis else int(spans[a][0] >= middle[a]) for a in range(3)]
    own_oct = tuple(half)
    sides = [float(np.ptp(spans[a])) for a in along]
    area = sides[0]*sides[1]
    deep_m = _DEEP_BASE*math.sqrt(float(n_int))
    shape = [o for o in np.ndindex(2, 2, 2) if o[axis] == half[axis]]
    own_pos = shape.index(own_oct)

    def spot(p_arr, q_arr):
        at = [None]*3
        pa, qa = np.broadcast_arrays(np.asarray(p_arr, float), np.asarray(q_arr, float))
        at[axis] = np.full(pa.shape, middle[axis]+out*step[axis])
        at[along[0]], at[along[1]] = pa, qa
        return at

    def eval_plate(pl_fn, right, at):
        return np.stack(np.broadcast_arrays(*pl_fn(right, *at), at[0])[:3]).astype(float)

    def sample_both(st, pl_fn, p_arr, q_arr):
        at = spot(p_arr, q_arr)
        rock_v = np.moveaxis(st.sample(*at, lower=tuple(not h for h in half))[0], -1, 0)*float(DURATION)
        return rock_v, eval_plate(pl_fn, half[1], at)

    p3, q3 = (spans[a][0]+sides[n]*_GL3_P for n, a in enumerate(along))
    pp3, qq3 = np.meshgrid(p3, q3, indexing="ij")
    avg3 = lambda v: float(_GL3_W@v@_GL3_W)

    slopes = np.zeros((3, 3))
    steep = 0.0
    u3_stages, j3_stages, centre_stages, power_stages, kelvin_stages = [], [], [], [], []
    warm_stages = []
    fast = jumps_sub = lean = lean_n = bend = 0.0
    fast_g = jumps_g = 0.0
    slip_own, slip_g = [0.0, 0.0], [0.0, 0.0]
    inner_list, outer_list = [], []
    n_lo, n_hi = (max(0.0, 1.0-deep_m/step[axis]), 1.0) if up else (0.0, min(1.0, deep_m/step[axis]))
    normal_scale = 2.0/((n_hi-n_lo)*step[axis])
    apart_k = 0.0
    apart_stages, fast_stages, jumps_stages, v_n_stages, slip_own_stages, steep_stages = [], [], [], [], [], []
    halo_spans = [(spans[a][0]-deep_m, spans[a][1]+deep_m) for a in along]

    for st, sp, pl_fn in zip(stages, speeds_list, plates_list, strict=True):
        kelvin = np.asarray(st.power, float)*float(DURATION/HEAT_CAPACITY)
        kelvin_stages.append(kelvin)
        power_stages.append(float(kelvin[own_oct]))
        warm_stages.append(float(np.abs([kelvin[o] for o in shape]).max()))
        speed_k = np.stack([sp[o] for o in shape])
        sk = np.array([2.0 / size * np.abs(np.diff(speed_k, axis=a - 3)).max((0, 2, 3, 4)) for a, size in enumerate(step)]).T
        slopes = np.maximum(slopes, sk)
        inner_k = np.take(speed_k, 2*half[axis], axis=axis-3)
        outer_k = np.array([
            eval_plate(pl_fn, o[1], spot(*np.meshgrid(
                *(middle[a] + step[a] * (o[a] - 1 + np.array([0.0, 0.5, 1.0])) for a in along), indexing="ij"
            ))) for o in shape
        ])
        inner_list.append(inner_k)
        outer_list.append(outer_k)
        steep_k = max(2.0 / step[a] * np.abs(np.diff(outer_k, axis=2 + n)).max() for n, a in enumerate(along))
        steep = max(steep, steep_k)
        steep_stages.append(steep_k)
        mean_g = out*(inner_k[:, axis]+outer_k[:, axis])/2.0
        jump_g = inner_k[:, axis]-outer_k[:, axis]
        fast_g = max(fast_g, float(np.abs(mean_g).max()))
        jumps_g = max(jumps_g, float(np.abs(jump_g).max()))
        for n, a in enumerate(along):
            slip_g[n] = max(slip_g[n], float(max(np.abs(v[:, a]).max() for v in (inner_k, outer_k))))

        in_own, out_own = inner_k[own_pos], outer_k[own_pos]
        mean_o = out*(in_own[axis]+out_own[axis])/2.0
        lean_dirs = [2.0/step[a]*np.abs(np.diff(mean_o, axis=n)).max() for n, a in enumerate(along)]
        lean = max(lean, math.hypot(*lean_dirs))
        lean_n = max(lean_n, sum(lean_dirs))
        bend = max(bend, sum(2.0/step[a]**2*np.abs(np.diff(mean_o, 2, axis=n)).max() for n, a in enumerate(along)))

        r3, b3 = sample_both(st, pl_fn, pp3, qq3)
        u3 = out*(r3[axis]+b3[axis])/2.0
        j3 = out*(r3[axis]-b3[axis])
        u3_stages.append(u3)
        j3_stages.append(j3)
        ck = avg3(u3)
        centre_stages.append(ck)

        apart_this = fast_this = jumps_this = v_n_this = 0.0
        slip_this = [0.0, 0.0]
        for o in shape:
            o_b = [None, None, None]
            o_b[axis] = (n_lo, n_hi)
            ok_oct = True
            for n, a in enumerate(along):
                r_o = _oct_range(halo_spans[n][0], halo_spans[n][1], middle[a], step[a], o[a])
                if r_o[1] <= r_o[0]:
                    ok_oct = False
                    break
                o_b[a] = r_o
            if not ok_oct:
                continue
            nx_sub = _WALL_SUB if o[along[0]] == half[along[0]] else 1
            ny_sub = _WALL_SUB if o[along[1]] == half[along[1]] else 1
            u_lo_o, u_hi_o = o_b[along[0]]
            v_lo_o, v_hi_o = o_b[along[1]]
            for ix in range(nx_sub):
                u0_i = u_lo_o+(u_hi_o-u_lo_o)*ix/nx_sub
                u1_i = u_lo_o+(u_hi_o-u_lo_o)*(ix+1)/nx_sub
                p_sub = np.linspace(middle[along[0]] + (o[along[0]] - 1 + u0_i) * step[along[0]],
                                    middle[along[0]] + (o[along[0]] - 1 + u1_i) * step[along[0]], 3)
                for iy in range(ny_sub):
                    v0_j = v_lo_o+(v_hi_o-v_lo_o)*iy/ny_sub
                    v1_j = v_lo_o+(v_hi_o-v_lo_o)*(iy+1)/ny_sub
                    q_sub = np.linspace(middle[along[1]] + (o[along[1]] - 1 + v0_j) * step[along[1]],
                                        middle[along[1]] + (o[along[1]] - 1 + v1_j) * step[along[1]], 3)
                    sub_b = [None, None, None]
                    sub_b[axis] = (n_lo, n_hi)
                    sub_b[along[0]], sub_b[along[1]] = (u0_i, u1_i), (v0_j, v1_j)
                    in_all_s = q2_box_hull(sp[o], tuple(sub_b))
                    in_s = in_all_s[axis]
                    out_raw_all = eval_plate(pl_fn, o[1], spot(*np.meshgrid(p_sub, q_sub, indexing="ij")))
                    out_all_s = _quad_to_bernstein(_quad_to_bernstein(out_raw_all, axis=1), axis=2)
                    out_s = out_all_s[axis]
                    v_n_this = max(v_n_this, float(np.abs(in_s).max()), float(np.abs(out_s).max()) + steep_k * deep_m)
                    in_wall = np.take(in_s, 2 if up else 0, axis=axis-3)
                    jumps_this = max(jumps_this, float(np.abs(in_wall - out_s).max()))
                    fast_this = max(fast_this, float(np.abs(0.5 * (in_wall + out_s)).max()))
                    ap_s = max(float(np.abs(out * in_s - ck).max()), float(np.abs(out * out_s - ck).max()) + float(steep_k * deep_m))
                    apart_this = max(apart_this, ap_s)
                    for n, a in enumerate(along):
                        slip_this[n] = max(slip_this[n], float(np.abs(in_all_s[a]).max()), float(np.abs(out_all_s[a]).max()))
        apart_stages.append(apart_this)
        apart_k = max(apart_k, apart_this)
        fast_stages.append(fast_this)
        fast = max(fast, fast_this)
        jumps_stages.append(jumps_this + float(steep_k * deep_m))
        jumps_sub = max(jumps_sub, jumps_this)
        v_n_stages.append(v_n_this)
        slip_own_stages.append([v + float(steep_k * deep_m) for v in slip_this])
        for n in (0, 1):
            slip_own[n] = max(slip_own[n], slip_this[n])

    # Exact halo-padded sub-patch area-averaged spread per stage
    spread_eff_stages = []
    for sp in speeds_list:
        u_lo_p, u_hi_p = _oct_range(spans[along[0]][0], spans[along[0]][1], middle[along[0]], step[along[0]], half[along[0]])
        v_lo_p, v_hi_p = _oct_range(spans[along[1]][0], spans[along[1]][1], middle[along[1]], step[along[1]], half[along[1]])
        du_h, dv_h = deep_m / step[along[0]], deep_m / step[along[1]]
        tot_sp = 0.0
        for ix in range(_WALL_SUB):
            ua, ub = u_lo_p + (u_hi_p - u_lo_p) * ix / _WALL_SUB, u_lo_p + (u_hi_p - u_lo_p) * (ix + 1) / _WALL_SUB
            p_lo_h = middle[along[0]] + (half[along[0]] - 1 + ua - du_h) * step[along[0]]
            p_hi_h = middle[along[0]] + (half[along[0]] - 1 + ub + du_h) * step[along[0]]
            for iy in range(_WALL_SUB):
                va, vb = v_lo_p + (v_hi_p - v_lo_p) * iy / _WALL_SUB, v_lo_p + (v_hi_p - v_lo_p) * (iy + 1) / _WALL_SUB
                q_lo_h = middle[along[1]] + (half[along[1]] - 1 + va - dv_h) * step[along[1]]
                q_hi_h = middle[along[1]] + (half[along[1]] - 1 + vb + dv_h) * step[along[1]]
                sp_cell = 0.0
                for o in shape:
                    rp = _oct_range(p_lo_h, p_hi_h, middle[along[0]], step[along[0]], o[along[0]])
                    rq = _oct_range(q_lo_h, q_hi_h, middle[along[1]], step[along[1]], o[along[1]])
                    if rp[1] <= rp[0] or rq[1] <= rq[0]:
                        continue
                    sb = [None, None, None]
                    sb[axis] = (n_lo, n_hi)
                    sb[along[0]], sb[along[1]] = rp, rq
                    in_s = q2_box_hull(sp[o], tuple(sb))[axis]
                    sp_cell = max(sp_cell, normal_scale * float(np.abs(np.diff(in_s, axis=axis - 3)).max()))
                tot_sp += sp_cell
        spread_eff_stages.append(tot_sp / (_WALL_SUB * _WALL_SUB))

    deep = (slopes+steep)*deep_m
    slip = [v+float(steep*deep_m) for v in slip_own]
    slip_g = [slip_g[n]+float(deep[a, axis]) for n, a in enumerate(along)]
    apart = apart_k
    jumps_h = jumps_sub+float(steep*deep_m)
    moves_g = [fast_g+jumps_g/2.0+float(deep[axis, axis]), *slip_g]
    centre_max = max(abs(c) for c in centre_stages)

    # Stage-suffix adjoint bounds for t in [m, m+1]
    moves_adj, slip_adj, fast_adj, apart_adj, lively_adj, most_adj = [], [], [], [], [], []
    for m in range(n_int):
        vn_m = max(v_n_stages[m:])
        sl_m = [max(slip_own_stages[j][n] for j in range(m, n_int)) for n in (0, 1)]
        fa_m = max(fast_stages[m:])
        ap_m = max(apart_stages[m:])
        cm_m = max(abs(centre_stages[j]) for j in range(m, n_int))
        rem_m = float(n_int - m)
        sc_m = math.sqrt(rem_m / d)
        moves_adj.append([vn_m, *sl_m])
        slip_adj.append(sl_m)
        fast_adj.append(fa_m)
        apart_adj.append(ap_m)
        lively_adj.append(float(erfcx(-max(fa_m, cm_m) * sc_m)))
        most_adj.append(_count(*(v * sc_m for v in ((vn_m, *sl_m) if axis else (vn_m, 0.0, sum(sl_m)))), bool(axis)))

    # 1. Exact booked 1D drift + jump
    w3 = np.outer(_GL3_W, _GL3_W)
    leaves_1d = leaves_abs = proved_quad_err = 0.0
    for ip in range(3):
        for iq in range(3):
            u_seq = [float(u[ip, iq]) for u in u3_stages]
            j_seq = [float(j[ip, iq]) for j in j3_stages]
            f_drift, f_drift_abs = _flux_drift_exact(d, power_stages, u_seq, t0, n_int, return_abs=True)
            f_jump, f_jump_abs = _flux_jump_1st_order_drift(
                d, power_stages, u_seq, j_seq, t0, n_int, return_abs=True, jump_cache=jump_cache)
            wt = float(w3[ip, iq])
            leaves_1d += wt*(f_drift+f_jump)
            leaves_abs += area*wt*(f_drift_abs+f_jump_abs)
            proved_quad_err += area*wt*(
                _quad_err_flux_drift(d, power_stages, u_seq, t0, n_int)
                +_quad_err_flux_jump(d, power_stages, u_seq, j_seq, t0, n_int)
            )
    leaves_1d *= area

    # 2. Volterra + stagewise power integrals
    l_win = float(n_int-t0)
    edges = _volterra_panels(l_win, n_int)
    ts_grid, dts_grid = _time_grid(n_int)
    stage_idx = np.minimum(ts_grid.astype(int), n_int - 1)
    s1 = float(n_int)-ts_grid
    s0 = np.maximum(float(t0)-ts_grid, 0.0)
    t_left = np.maximum(s1, 0.0)
    pan = _panel_index(edges, s1)
    m0 = _m0_bar_stages(d, edges, l_win, centre_stages)
    rim = min(2.0*sum(sides)*deep_m/area, 1.0)
    chain = (apart+sum(slip))/root
    changes_in = float(sum(slopes[a, a] for a in along))
    changes_rim = changes_in+6.0*sum(v/side for v, side in zip(slip, sides, strict=True))
    q1_p, qr_pair = _volterra_linear_splits(edges, m0, apart/root, (changes_in, changes_rim), chain)
    if qr_pair is None:
        raise Refused('far-wall error bound diverged')
    qr_in, qr_rim = qr_pair
    q1_t = q1_p[pan]
    qr_rim_t = qr_rim[pan]
    qr_t = (1.0-rim)*np.minimum(qr_in[pan], qr_rim_t)+rim*qr_rim_t
    del qr_rim_t
    q_tot = q1_t+qr_t

    def p_int1_vec(p_seq):
        out_v = np.zeros_like(ts_grid)
        for k_s, pk in enumerate(p_seq):
            out_v += abs(float(pk)) * np.maximum(np.minimum(ts_grid, float(k_s + 1)) - float(k_s), 0.0)
        return out_v

    def p_int15_vec(p_seq):
        out_v = np.zeros_like(ts_grid)
        for k_s, pk in enumerate(p_seq):
            out_v += abs(float(pk)) * (np.maximum(ts_grid - float(k_s), 0.0)**1.5 - np.maximum(ts_grid - float(k_s + 1), 0.0)**1.5)
        return out_v

    def p_int2_vec(p_seq):
        out_v = np.zeros_like(ts_grid)
        for k_s, pk in enumerate(p_seq):
            out_v += abs(float(pk)) * (np.maximum(ts_grid - float(k_s), 0.0)**2 - np.maximum(ts_grid - float(k_s + 1), 0.0)**2)
        return out_v


    lively_t = np.array([lively_adj[m] for m in stage_idx])
    most_t = np.array([most_adj[m] for m in stage_idx])
    moves_t_vec = [np.array([moves_adj[m][c] for m in stage_idx]) for c in range(3)]
    ways_t = [_gets_t(d, moves_t_vec[c], t_left) for c in range(3)]

    # Numerical envelope for conduction during this interval. Earlier hits can
    # still conduct, so neither first arrivals nor a difference of upper
    # moments proves this estimate. Keep the full moments outside its range.
    first, second = ways_t[0]
    for m, (speed, *_) in enumerate(moves_adj):
        if speed <= _V_WIN_MAX*math.sqrt(d):
            on = stage_idx == m
            first[on] = _mean_max(d, speed, s1[on])-_mean_max(d, -speed, s0[on])
            second[on] -= _gets_t(d, speed, s0[on])[1]

    own_p1 = p_int1_vec(power_stages)
    own_p15 = p_int15_vec(power_stages)
    own_p2 = p_int2_vec(power_stages)
    own_heat = max(map(abs, power_stages))
    spread_t = np.array([spread_eff_stages[m] for m in stage_idx])

    n_f = float(n_int)
    u2_dev = 2.0*fast*apart+apart**2
    lively = lively_adj[0]
    scale_n = math.sqrt(n_f/d)
    most = most_adj[0]
    j2_avg = max(avg3(jq**2) for jq in j3_stages)
    j_l2_slab = math.sqrt(j2_avg)+float(steep*deep_m)
    d2p_bound = (s1-s0)*(_C_H3/d)
    q0_unit = (np.sqrt(s1)-np.sqrt(s0))/root
    du_local = spread_t * (2.0 * np.sqrt(d * s1) + moves_t_vec[0] * s1) + lean_n * (2.0 * np.sqrt(d * s1) + np.maximum(moves_t_vec[1], moves_t_vec[2]) * s1)

    spread_1st = math.sqrt(d) * sum(
        abs(float(power_stages[k])) * spread_eff_stages[m] * _spread_weight(t0, n_int, k, m)
        for k in range(n_int) for m in range(k, n_int)
    )
    oj2_1d_w = (j_l2_slab**2 / (24.0 * root)) * float(dts_grid @ (own_p15 * lively_t))
    quad_bound_w = 2.0 * (own_heat * unit / 2.0 * (u2_dev / (4.0 * d))**2 * 0.0572 * (n_f**3.5) + float(dts_grid @ own_p2) * 3.0 * jumps_h * u2_dev / (192.0 * d))

    within_norm_w = (
        0.5 * apart**2 * float(dts_grid @ (d2p_bound * own_p1)) * j_l2_slab / 2.0
        + float(dts_grid @ (lively_t * du_local * q0_unit * own_p1)) * j_l2_slab / 2.0
        + oj2_1d_w
        + float(dts_grid @ (qr_t * jumps_h / 2.0 * own_p1))
        + quad_bound_w
        + spread_1st
        + float(dts_grid @ (spread_t * own_p2 * lively_t)) * 0.1251 * centre_max
        + float(dts_grid @ (q_tot * spread_t * unit * (2.0 / 3.0) * own_p15))
    )
    within_tang_w = (
        float(dts_grid @ (lively_t * own_p2)) * (sum(slip) * lean + d * bend) / 4.0
        + own_heat * lively * d * lean**2 * 0.0572 / root * (n_f**3.5)
        + float(dts_grid @ (q_tot * (sum(slip) * lean + d * bend) * own_p2 / 2.0))
    )

    clw_stages = tuple(_corner_lin_weight(t0, n_int, k) for k in range(n_int))

    def rim_w(p_seq, full=False):
        tot = 0.0
        for k in range(n_int):
            w25_k = clw_stages[k]
            w30_k = (max(n_f - k, 0.0)**3 - max(n_f - k - 1, 0.0)**3) - (max(float(t0) - k, 0.0)**3 - max(float(t0) - k - 1, 0.0)**3)
            jh_k = max(jumps_stages[k:])
            fa_k, ap_k = fast_adj[k], apart_adj[k]
            u2_k = fa_k**2 if full else (2.0 * fa_k * ap_k + ap_k**2)
            tot += abs(float(p_seq[k])) * unit * (jh_k / 8.0 * w25_k + u2_k / (4.0 * d) * unit * w30_k)
        return tot

    wrong = area * within_norm_w + area * within_tang_w

    cw_stages = tuple(_corner_weight(t0, n_int, k) for k in range(n_int))
    leaves_edges = 0.0
    gaps = {}

    for n, a in enumerate(along):
        other = along[1-n]
        length = sides[1-n]
        for end in (0, 1):
            seam = (half[a] == 0) == (end == 1)
            base = a == 0 and half[a] == 0 and end == 0
            edge = middle[a]+(half[a]+end-1)*step[a]
            gap = gaps[n, end] = abs(spans[a][end]-edge)
            cut = gap > _CUT_REL*step[a]
            if base:
                chg_stages = [2.0 * warm_stages[k] for k in range(n_int)]
                chg_max = max(chg_stages)
            else:
                other_oct = tuple(1-h if b == a else h for b, h in enumerate(half))
                change_stages = [(float(kelvin_stages[k][other_oct]) if seam else 0.0) - power_stages[k] for k in range(n_int)]
                chg_stages = [abs(c) for c in change_stages]
                chg_max = max(chg_stages)
            chg_t = np.array([chg_stages[m] for m in stage_idx])
            comes_t = np.array([_comes_n(d, gap if cut else sides[n], slip_adj[m][n], n_int - m) for m in stage_idx])
            wrong += float(dts_grid @ (most_t * comes_t * chg_t * ways_t[0][0] * ways_t[1 + n][0] * (length + 2.0 * ways_t[2 - n][0])))
            if cut:
                wrong += length * rim_w(warm_stages, full=True)
                continue
            if base:
                seg_lo = spans[other][0]
                n_b = (0.0, min(1.0, deep_m/step[axis])) if not up else (max(0.0, 1.0-deep_m/step[axis]), 1.0)
                x_b = (0.0, min(1.0, deep_m/step[0]))
                w_rest = sum(power_stages[k]*cw_stages[k] for k in range(n_int))
                w_rest_abs = sum(abs(power_stages[k]*cw_stages[k]) for k in range(n_int))
                leaves_edges += length*d*float(_CORNER[0])*w_rest
                leaves_abs += length*d*float(_CORNER[0])*w_rest_abs
                seg_w = length/_EDGE_SEGS
                for s_i in range(_EDGE_SEGS):
                    z_a = seg_lo+seg_w*s_i
                    z_b = seg_lo+seg_w*(s_i+1)
                    z_lo_h, z_hi_h = z_a - deep_m, z_b + deep_m
                    paces_seg, seg_inw_k, seg_abs_k, jump_k, off_k, along_k = [], [], [], [], [], []
                    pts_3 = np.linspace(z_a, z_b, 3)
                    at_e = spot(*((edge, pts_3) if n == 0 else (pts_3, edge)))
                    for k, (st, sp, pl_fn) in enumerate(zip(stages, speeds_list, plates_list, strict=True)):
                        r_e = np.moveaxis(st.sample(*at_e, lower=tuple(not h for h in half))[0], -1, 0)*float(DURATION)
                        b_e = eval_plate(pl_fn, half[1], at_e)
                        hull_e = _quad_to_bernstein(np.array([r_e, b_e]), axis=-1)
                        paces_e = out*(hull_e[0, axis]+hull_e[1, axis])/2.0
                        p_k = float(paces_e.mean())
                        paces_seg.append(p_k)
                        seg_inw_k.append(bool(paces_e.max() <= 0.0))
                        seg_abs_k.append(float(np.abs(paces_e).max()))
                        j_k_val = float(np.abs(hull_e[0, axis] - hull_e[1, axis]).max())
                        off_k_val = float(np.abs(out * hull_e[1, axis] - p_k).max()) + float(steep_stages[k] * deep_m)
                        along_k_val = 0.0
                        for o in shape:
                            if o[0] != 0:
                                continue
                            o_z0, o_z1 = _oct_range(z_lo_h, z_hi_h, middle[other], step[other], o[other])
                            if o_z1 <= o_z0:
                                continue
                            sb = [None, None, None]
                            sb[0] = x_b
                            sb[axis] = n_b
                            sb[other] = (o_z0, o_z1)
                            in_h = q2_box_hull(sp[o], tuple(sb))
                            along_k_val = max(along_k_val, float(np.abs(in_h[0]).max()))
                            out_p = np.linspace(middle[other] + (o[other] - 1 + o_z0) * step[other],
                                                middle[other] + (o[other] - 1 + o_z1) * step[other], 3)
                            out_h = _quad_to_bernstein(eval_plate(pl_fn, o[1], spot(*((edge, out_p) if n == 0 else (out_p, edge)))), axis=-1)
                            along_k_val = max(along_k_val, float(np.abs(out_h[0]).max()) + 2.0 * float(steep_stages[k] * deep_m))
                            if axis == 1:
                                in_base_line = in_h[axis, 0, 2 if up else 0, :]
                                dx_var = float(np.abs(in_h[axis]-in_base_line[None, None, :]).max())
                            else:
                                in_base_line = in_h[axis, 0, :, 2 if up else 0]
                                dx_var = float(np.abs(in_h[axis]-in_base_line[None, :, None]).max())
                            j_k_val = max(j_k_val, float(np.abs(in_base_line - out_h[axis]).max()) + dx_var + float(steep_stages[k] * deep_m))
                            off_k_val = max(off_k_val, float(np.abs(out * in_h[axis] - p_k).max()),
                                            float(np.abs(out * out_h[axis] - p_k).max()) + 2.0 * float(steep_stages[k] * deep_m))
                        jump_k.append(j_k_val)
                        off_k.append(off_k_val)
                        along_k.append(along_k_val)
                    w_lin_seg = sum(power_stages[k]*clw_stages[k]*paces_seg[k] for k in range(n_int))
                    w_lin_seg_abs = sum(abs(power_stages[k]*clw_stages[k]*paces_seg[k]) for k in range(n_int))
                    leaves_edges += seg_w*math.sqrt(d)*float(_CORNER[1])*w_lin_seg
                    leaves_abs += seg_w*math.sqrt(d)*float(_CORNER[1])*w_lin_seg_abs
                    turn_seg = float(steep*_DEEP_BASE)
                    b_val = seg_w * d * _beside_multi(
                        tuple(v/math.sqrt(d) for v in paces_seg),
                        tuple(v / math.sqrt(d) for v in jump_k),
                        tuple(v / math.sqrt(d) for v in off_k),
                        tuple(v / math.sqrt(d) for v in along_k),
                        turn_seg/math.sqrt(d),
                        power_stages, t0, n_int,
                        inward_only=seg_inw_k,
                        pace_abs_max=tuple(v / math.sqrt(d) for v in seg_abs_k),
                        lin_wts=clw_stages,
                    )
                    wrong += b_val
                continue
            if not chg_max or not (seam and a == 1):
                w_sl = length * (
                    rim_w(warm_stages, full=True)
                    if (seam and a == 1)
                    else float(slopes[axis, a] + steep) * (1.0 + 2.0 * fast * scale_n) * d * float(dts_grid @ own_p2) / 2.0
                )
                wrong += w_sl
            if not chg_max:
                continue
            sign = 1.0 if end else -1.0
            line_pts = spans[other][0]+length*_GL3_P
            off_e_k = []
            pace_k_list = []
            boxes = []
            for o in shape:
                if not seam and o[a] != half[a]:
                    continue
                eb = [None, None, None]
                eb[axis] = (n_lo, n_hi)
                e_pts = []
                for aa in along:
                    lo_e, hi_e = (edge, edge) if aa == a else spans[aa]
                    u_e, v_e = _oct_range(lo_e-deep_m, hi_e+deep_m, middle[aa], step[aa], o[aa])
                    if v_e <= u_e:
                        break
                    eb[aa] = (u_e, v_e)
                    e_pts.append(np.linspace(middle[aa]+(o[aa]-1+u_e)*step[aa], middle[aa]+(o[aa]-1+v_e)*step[aa], 3))
                else:
                    boxes.append((o, tuple(eb), spot(*np.meshgrid(*e_pts, indexing="ij"))))
            for k, (st, sp, pl_fn) in enumerate(zip(stages, speeds_list, plates_list, strict=True)):
                out_pad_k = (1.0 if seam else 2.0) * float(steep_stages[k] * deep_m)
                r_l, b_l = sample_both(st, pl_fn, *((edge, line_pts) if n == 0 else (line_pts, edge)))
                pace_k = sign*float(_GL3_W@(r_l[a]+b_l[a])/2.0)
                pace_k_list.append(pace_k)
                oe_this = 0.0
                for o, box, points in boxes:
                    in_e = q2_box_hull(sp[o][a], box)
                    raw = eval_plate(pl_fn, o[1], points)[a]
                    out_e = _quad_to_bernstein(_quad_to_bernstein(raw, axis=0), axis=1)
                    oe_this = max(oe_this, float(np.abs(sign * in_e - pace_k).max()),
                                  float(np.abs(sign * out_e - pace_k).max()) + out_pad_k)
                off_e_k.append(oe_this)
            edge_val, edge_abs = _edge_drift_exact(d, change_stages, centre_stages, pace_k_list, t0, n_int, return_abs=True)
            leaves_edges += length*edge_val
            leaves_abs += length*edge_abs
            proved_quad_err += length*_quad_err_edge_drift(d, change_stages, centre_stages, pace_k_list, t0, n_int)
            off_suffix = np.maximum.accumulate(off_e_k[::-1])[::-1]
            more_t = np.array([
                lively_adj[m] * (float(erfcx(-(apart_adj[m] + off_suffix[m] + slip_adj[m][1 - n]) * math.sqrt(t_left[idx] / d))) - 1.0)
                for idx, m in enumerate(stage_idx)
            ])
            w_rim = (rim_w([max(warm_stages[k], chg_stages[k]) for k in range(n_int)], full=True)
                     if (seam and a == 1) else rim_w(chg_stages, full=False)) * length
            chg_p1 = p_int1_vec(chg_stages)
            chg_p15 = p_int15_vec(chg_stages)
            w_chg_dev_25 = sum(
                lively_adj[k] * max(apart_stages[m] + off_e_k[m] for m in range(k, n_int)) * chg_stages[k] * clw_stages[k]
                for k in range(n_int)
            )
            off_e_t = np.array([off_e_k[m] for m in stage_idx])
            apart_t = np.array([apart_stages[m] for m in stage_idx])
            w_dr = length * (
                unit * 4.0 / 15.0 * w_chg_dev_25
                + float(dts_grid @ (more_t * unit * (2.0 * off_e_t * chg_p1 * np.sqrt(t_left) + apart_t * 2.0 / 3.0 * chg_p15)))
            )
            wrong += w_rim + w_dr

    # 4. 3D corners
    for ends in np.ndindex(2, 2):
        stage_powers_c = np.zeros((n_int, 2, 2))
        for past in np.ndindex(2, 2):
            place = list(half)
            for a, end, on in zip(along, ends, past, strict=True):
                place[a] += (2*end-1)*on
            if set(place) <= {0, 1}:
                for k in range(n_int):
                    stage_powers_c[k, past[0], past[1]] = float(kelvin_stages[k][tuple(place)])
        factors_k = [_corner_factor(pk) for pk in stage_powers_c]
        if not any(factors_k):
            continue
        factor_t = np.array([factors_k[m] for m in stage_idx])
        comes_c = np.array([
            math.prod(_comes_n(d, gaps[n, end], slip_adj[m][n], n_int - m) for n, end in enumerate(ends))
            for m in stage_idx
        ])
        w_c = float(dts_grid @ (most_t * comes_c * factor_t * ways_t[0][0] * ways_t[1][0] * ways_t[2][0]))
        wrong += w_c

    lost = most*_strays_n(moves_g, sides, n_int)
    if axis != 0 and half[0] == 0:
        other, length, own, past = along[1], sides[1], half[along[1]], 1-half[along[1]]
        rows = {o[other]: idx for idx, o in enumerate(shape) if o[0] == 0}
        climb = rises_own = rises_past = emerges_own = emerges_all = round_it = fastest = 0.0
        for inner_k, outer_k, sp in zip(inner_list, outer_list, speeds_list, strict=True):
            rises = inner_k[:, 0, 0]
            emerges = out*outer_k[:, axis, 0]
            climb = max(climb, float((2.0/step[0]*np.abs(np.diff(outer_k, axis=2)).max((0, 2, 3)))[axis]))
            rises_own = max(rises_own, float(rises[rows[own]].max()))
            rises_past = max(rises_past, float(rises[rows[past], -own].max()))
            emerges_own = max(emerges_own, float(emerges[rows[own]].max()))
            emerges_all = max(emerges_all, float(emerges[list(rows.values())].max()))
            speed_k = np.stack([sp[o] for o in shape])
            fastest = max(fastest, float(speed_k[list(rows.values()), 0, 0].max()), float(emerges.max()))
            round_k = float((2*own-1)*outer_k[rows[own], other, 0, -own])
            round_it = max(round_it, round_k)
            fastest = max(fastest, round_k)
        heat_fn = lambda v, one, more, two, also: max(v, 0.0) * one[0] * two[0] + more * one[1] * two[0] + also * one[0] * two[1]
        full = (np.full_like(ts_grid, length), np.zeros_like(ts_grid))
        arrives = heat_fn(rises_own, ways_t[0], float(slopes[0, axis]), full, 0.0)
        arrives = arrives + heat_fn(emerges_own, ways_t[1], climb, full, 0.0)
        for end in (0, 1):
            if end != own or gaps[1, end] > _CUT_REL*step[other]:
                arrives = arrives + heat_fn(max(rises_own, rises_past), ways_t[0], float(slopes[0, axis]), ways_t[2], float(slopes[0, other]))
                arrives = arrives + heat_fn(emerges_all, ways_t[1], climb, ways_t[2], steep)
            if end == own:
                comes_e1 = np.array([_comes_n(d, gaps[1, end], slip_adj[m][1], n_int - m) for m in stage_idx])
                arrives = arrives + comes_e1 * heat_fn(round_it, ways_t[0], steep, ways_t[1], climb)
        warm_left = np.zeros_like(ts_grid)
        for k_s, wk in enumerate(warm_stages):
            warm_left += wk * np.maximum(float(k_s + 1) - np.maximum(ts_grid, float(k_s)), 0.0)
        comes_e0 = np.array([_comes_n(d, gaps[0, 0], slip_adj[m][0], n_int - m) for m in stage_idx])
        w_ent = float(dts_grid @ (most_t * comes_e0 * arrives * (entry_k + warm_left)))
        w_ent += entry_k * 3.0 * fastest / (8.0 * deep_m) * lost
        wrong += w_ent

    leaves = leaves_1d+leaves_edges
    err = wrong + max(warm_stages) * lost + max(1e-6 * leaves_abs, proved_quad_err)
    return leaves, err


class LaterBeyond:
    """Heating and strict error bounds for far-wall patches in intervals after birth.

    Matches the ``Beyond`` contract for ``contact_score.finish_outputs(..., scales=...)`` while
    supporting piecewise-constant stage flows and per-stage plate velocity callables.
    """

    def __init__(self, record, interior, prior_stages=(), *, turns=None, plates=None, entry_k=None, jump_cache=None):
        since = int(record['age'])
        if since <= 0:
            raise Refused('LaterBeyond requires age >= 1')
        prior_stages = tuple(prior_stages)
        if len(prior_stages) != since:
            raise Refused('prior stages must match the contact age')
        if turns is None or len(turns) != since+2:
            raise Refused('turns must cover every stage boundary since birth')
        self.record = record
        self.interior = interior
        self.prior_stages = prior_stages
        self.stages = (*prior_stages, interior)
        self.since = since
        self.turns = tuple(float(t) for t in turns)
        self.turn_span = (min(self.turns), max(self.turns))
        self.entry_k = entry_k
        self.error_j = {}
        self.booked = {}                            # `warmed` as each patch was booked, with the patch, so that its id stays its own
        self.heat_j = {}
        self.guessed = set()
        self.moves = 1.25**3*float(np.abs(interior.nodes).max())*float(DURATION)
        self.prior_moves = sum(1.25**3*float(np.abs(st.nodes).max())*float(DURATION) for st in prior_stages)
        self.total_moves = self.prior_moves+self.moves
        self.spreads = tuple(float(np.ptp(np.append(st.power, 0))) for st in self.stages)
        if plates is None:
            self.plates = None
            self.plates_list = None
        elif callable(plates):
            self.plates = plates
            self.plates_list = (plates,)*(since+1)
        elif isinstance(plates, Sequence) and len(plates) == since+1 and all(callable(p) for p in plates):
            self.plates = plates
            self.plates_list = tuple(plates)
        else:
            raise Refused('plates must be a callable or sequence of since + 1 callables')
        self._speeds_list = None if self.plates_list is None else tuple(_speeds(st) for st in self.stages)
        self._jump_cache = jump_cache

    def _place(self, patch):
        axis, up = 'xyz'.index(patch['wall'][0]), patch['wall'][1] == '+'
        spans = [patch.get('x_m'), patch.get('y_m'), patch.get('z_m')]
        if axis != 1:
            spans[2-axis] = patch['span_m']
        spans[axis] = (self.interior.middle[axis]+(1 if up else -1)*self.interior.step[axis],)*2
        return axis, up, spans

    def warmed(self, patch, *, since_birth=False):
        """Heating leaving ``patch`` (J) and its strict error bound (or None without ``entry_k``)."""
        if self.plates_list is None:
            raise Refused('warmed requires plate velocities')
        axis, up, spans = self._place(patch)
        low = axis != 0 and spans[0][0] < self.interior.middle[0]
        n_int = self.since+1
        t0 = 0 if since_birth else self.since
        heat, error = _leaves_multi(
            self.stages,
            self._speeds_list,
            self.plates_list,
            axis,
            up,
            spans,
            self.entry_k or 0.0,
            t0,
            n_int,
            jump_cache=self._jump_cache,
        )
        cap = float(HEAT_CAPACITY)
        return cap*heat, None if low and self.entry_k is None else cap*error

    def scale_j(self, patch=None, *, since_birth=False, result=None):
        """Guaranteed heating magnitude ``max(0, |heat_j| - error_j)`` for wall scaling."""
        heat, error = self.warmed(patch, since_birth=since_birth) if result is None else result
        if error is None:
            return None
        return max(0.0, abs(heat)-error)

    def scales(self):
        """Guaranteed heating magnitude per booked face using signed accumulated ``heat_j``."""
        return {
            target: None if err is None else max(0.0, abs(self.heat_j[target])-err)
            for target, err in self.error_j.items()
        }

    def __call__(self, patch):
        axis, up, spans = self._place(patch)
        xs, ys = np.meshgrid(spans[0], spans[1], indexing='ij')
        depth = depths(xs, ys, self.turn_span)
        if depth.min() <= 0 <= depth.max():
            raise Refused('this part of the wall crosses the trench')
        away = float(np.abs(depth).min())-self.total_moves
        if away <= 0.0:
            raise Refused('this part of the wall touches the trench')
        target = patch['target']
        if self.plates_list is None:
            self.guessed.add(target)
            return 0.0
        heat, error = self.warmed(patch)
        self.booked[id(patch), self.entry_k] = patch, (heat, error)
        sides = [high-low for a, (low, high) in enumerate(spans) if a != axis]
        age_end = float(self.since+1)
        trench_err = float(HEAT_CAPACITY)*sides[0]*sides[1]*float(DIFFUSED)*float(_off(self.record, away/2.0, age_end))
        known = self.error_j.get(target, 0.0)
        self.error_j[target] = None if None in (known, error) else known+error+trench_err
        self.heat_j[target] = self.heat_j.get(target, 0.0)+heat
        return heat
