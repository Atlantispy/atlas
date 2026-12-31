"""Bounds for heat across fixed collar tiles over the last interval and since birth.

Use common Bernstein hulls for all windows. Enclose the free kernel on cells in
time and space, integrating singular weights separately. The streamline centre
uses midpoint transport and a three-point rule in each transverse direction.
The far-wall calculation still uses the separate stage-split Gauss grid.
"""
from fractions import Fraction as Q
import math
from types import SimpleNamespace

import numpy as np
from scipy.special import erf, erfc, erfcx

from atlas_tectonics.integration.heat.mimetic_heat import _q
from .contact_interior import fixed_tiles
from .contact_layer import DURATION, HEAT_CAPACITY, Refused
from .contact_reach import _BASE, _D, _ROUND, _dense, first, near_inflow_bound
from .contact_score import Term
from .contact_tile_bound import _BALL, _FAR, _SOURCE, _SPARE

_ZC = math.sqrt(2.0 * _D)
_PHIC = math.sqrt(2.0 * _D / math.e)
_W_GRID = np.geomspace(150.0, 20000.0, 28)
_ROOT = math.sqrt(math.pi*_D)
_GAUSS3_R = np.sqrt([.6, 0., .6])*np.array([-1., 0., 1.])
_GAUSS3 = (1+_GAUSS3_R)/2
_WEIGHT3 = np.array([5., 8., 5.])/18
_SHAPE3 = np.stack(((1-_GAUSS3)**2, 2*_GAUSS3*(1-_GAUSS3), _GAUSS3**2))
_W_PQ = np.outer(_WEIGHT3, _WEIGHT3)
_Z_ERFC_NEG = np.linspace(-8., 0., 161)[:-1]
_ERFC_NEG = 0.5*erfc(_Z_ERFC_NEG)
_A_ERFC = np.linspace(0., 25., 501)
_R_CAPS = (100., 200., 400., 600., 900., 1400.)
_PARTS = np.linspace(.1, .9, 9)


def _gl_sqrt(a, b, n=24):
    """Gauss-Legendre nodes/weights on [a, b] mapped through u = sqrt(t) with sin^2 clustering."""
    p, w = np.polynomial.legendre.leggauss(n)
    sa, sb = math.sqrt(a), math.sqrt(b)
    ang = (math.pi/4)*(p+1)
    u = sa+(sb-sa)*np.sin(ang)**2
    du = (sb-sa)*(math.pi/4)*w*np.sin(2*ang)
    return u*u, 2*u*du


def _time_grid(n_int):
    """Per-stage GL grid split at every integer boundary 0, 1, ..., n_int."""
    parts = [_gl_sqrt(float(k), float(k+1), 24) for k in range(n_int)]
    return np.concatenate([p[0] for p in parts]), np.concatenate([p[1] for p in parts])


def _half_erfc(y, s, drift):
    """Exact antiderivative int_0^s (y+U*r)/(2*r) * exp(-(y+U*r)^2/(4*D*r)) / sqrt(4*pi*D*r) dr."""
    y_arr, s_arr = np.broadcast_arrays(np.asarray(y, float), np.asarray(s, float))
    out = np.zeros_like(y_arr, dtype=float)
    act = s_arr > 0.
    if not act.any():
        return out
    ya, sa = y_arr[act], s_arr[act]
    sgn = np.where(ya >= 0., 1., -1.)
    z = sgn*(ya-drift*sa)/np.sqrt(4*_D*sa)
    res = np.empty_like(ya, dtype=float)
    pos = z >= 0.
    if pos.any():
        yp, sp, zp = ya[pos], sa[pos], z[pos]
        arg = yp+drift*sp
        res[pos] = 0.5*sgn[pos]*np.exp(-arg*arg/(4*_D*sp))*erfcx(zp)
    if (~pos).any():
        yn, zn = ya[~pos], z[~pos]
        # When z < 0, sgn*(y - drift*s) < 0 implies drift*y > 0, so -(drift/_D)*y < 0 always.
        res[~pos] = 0.5*sgn[~pos]*np.exp(-(drift/_D)*yn)*erfc(zn)
    out[act] = res
    return out


def _p_u(y, s0, s1, drift):
    """Exact closed-form 1D dipole kernel p_U(y, s0, s1, drift) for 0 <= s0 <= s1."""
    return _half_erfc(y, float(s1), drift)-_half_erfc(y, float(s0), drift)


def _p_u_half_integrals(s0, s1, drift):
    """Exact closed-form antiderivative of int_{s0}^{s1} k_pos/k_neg(s) ds (zero quadrature)."""
    a, b = math.sqrt(max(float(s0), 0.0)), math.sqrt(max(float(s1), 0.0))
    if b <= a:
        return 0.0, 0.0
    i0 = math.sqrt(_D / math.pi) * (b - a)
    ad = abs(float(drift))
    if ad <= 1e-15:
        iu = i0
    else:
        scale = ad / (2.0 * math.sqrt(_D))
        iu = (_D / ad) * (math.erf(scale * b) - math.erf(scale * a))
    i_pos = iu + (2.0 * max(i0 - iu, 0.0) if drift < 0.0 else 0.0)
    i_neg = iu + (2.0 * max(i0 - iu, 0.0) if drift > 0.0 else 0.0)
    return i_pos, i_neg


def _phi_range(z_lo, z_hi):
    """Exact range [phi_lo, phi_hi] of phi(z) = z * exp(-z^2 / (4 D)) on [z_lo, z_hi].
    Handles infinite endpoints via lim_{|z|->inf} phi(z) = 0.
    """
    p1 = np.where(np.isfinite(z_lo), z_lo * np.exp(-np.minimum(z_lo * z_lo / (4.0 * _D), 700.0)), 0.0)
    p2 = np.where(np.isfinite(z_hi), z_hi * np.exp(-np.minimum(z_hi * z_hi / (4.0 * _D), 700.0)), 0.0)
    phi_lo = np.minimum(p1, p2)
    phi_hi = np.maximum(p1, p2)
    phi_lo = np.where((z_lo < -_ZC) & (-_ZC < z_hi), -_PHIC, phi_lo)
    phi_hi = np.where((z_lo < _ZC) & (_ZC < z_hi), _PHIC, phi_hi)
    return phi_lo, phi_hi


def _p_u_wall_box_fixed_s(y_lo, y_hi, s_a, s_b, drift, n_u=64, *, optional=False):
    """Exact analytical interval enclosure [lo, hi] of
       p_w(y, s_a, s_b, U) = (1 / (2 pi)) int_{sqrt(s_a)}^{sqrt(s_b)} phi(y/u + U u) du
    uniformly over y in [y_lo, y_hi] (vectorised over y arrays).
    """
    a, b = math.sqrt(max(float(s_a), 0.0)), math.sqrt(max(float(s_b), 0.0))
    y_lo = np.asarray(y_lo, float)
    y_hi = np.asarray(y_hi, float)
    if b <= a:
        z = np.zeros_like(y_lo)
        return z, z.copy()
    if a == 0.0:
        # Graded near 0 so the u=0 bin is tiny
        t_grid = np.linspace(0.0, 1.0, n_u + 1)
        u_edges = b * (t_grid * t_grid)
    else:
        u_edges = np.linspace(a, b, n_u + 1)
    u0 = u_edges[:-1][None, :]  # (1, n_u)
    u1 = u_edges[1:][None, :]   # (1, n_u)
    du = u1 - u0

    yl = y_lo[:, None]
    yh = y_hi[:, None]
    U = float(drift)

    # Exact min of y_lo / u + U u on [u0, u1] and exact max of y_hi / u + U u on [u0, u1]
    u0_safe = np.maximum(u0, 1e-300)
    z_lo_0 = np.where(u0 > 0.0, yl / u0_safe + U * u0,
                      np.where(yl > 0.0, np.inf, np.where(yl < 0.0, -np.inf, 0.0)))
    z_lo_1 = yl / u1 + U * u1
    z_min = np.minimum(z_lo_0, z_lo_1)
    if U > 0.0:
        # Interior minimum at u* = sqrt(y_lo / U) when y_lo > 0
        pos_l = yl > 0.0
        u_star_l = np.sqrt(np.where(pos_l, yl / U, 0.0))
        in_l = pos_l & (u_star_l > u0) & (u_star_l < u1)
        z_min = np.where(in_l, np.minimum(z_min, 2.0 * np.sqrt(np.where(pos_l, yl * U, 0.0))), z_min)

    z_hi_0 = np.where(u0 > 0.0, yh / u0_safe + U * u0,
                      np.where(yh > 0.0, np.inf, np.where(yh < 0.0, -np.inf, 0.0)))
    z_hi_1 = yh / u1 + U * u1
    z_max = np.maximum(z_hi_0, z_hi_1)
    if U < 0.0:
        # Interior maximum at u* = sqrt(y_hi / U) when y_hi < 0
        neg_h = yh < 0.0
        u_star_h = np.sqrt(np.where(neg_h, yh / U, 0.0))
        in_h = neg_h & (u_star_h > u0) & (u_star_h < u1)
        z_max = np.where(in_h, np.maximum(z_max, -2.0 * np.sqrt(np.where(neg_h, yh * U, 0.0))), z_max)

    phi_lo, phi_hi = _phi_range(z_min, z_max)
    if optional:
        # Any prefix or suffix can omit a panel. Clipping after summation loses signed extremes.
        phi_lo, phi_hi = np.minimum(phi_lo, 0.), np.maximum(phi_hi, 0.)
    inv_2pi = 1.0 / (2.0 * math.pi)
    lo = inv_2pi * np.sum(phi_lo * du, axis=1)
    hi = inv_2pi * np.sum(phi_hi * du, axis=1)
    return lo, hi


def _p_u_wall_enclose(y_lo, y_hi, s0_lo, s0_hi, s1_lo, s1_hi, drift, n_u=64):
    """Exact analytical interval enclosure [lo, hi] of p_w(y; s0(t), s1(t), drift)
    for ALL y in [y_lo, y_hi] and ALL t with s0(t) in [s0_lo, s0_hi], s1(t) in [s1_lo, s1_hi].
    Uses exact split: [s0(t), s1(t)] = [s0_hi, s1_lo] U [s0(t), s0_hi] U [s1_lo, s1(t)].
    """
    if s1_lo > s0_hi:
        lo, hi = _p_u_wall_box_fixed_s(y_lo, y_hi, s0_hi, s1_lo, drift, n_u=n_u)
        if s0_hi > s0_lo:
            l0, h0 = _p_u_wall_box_fixed_s(y_lo, y_hi, s0_lo, s0_hi, drift, n_u=max(8, n_u // 8), optional=True)
            lo += l0
            hi += h0
        if s1_hi > s1_lo:
            l1, h1 = _p_u_wall_box_fixed_s(y_lo, y_hi, s1_lo, s1_hi, drift, n_u=max(8, n_u // 8), optional=True)
            lo += l1
            hi += h1
        return lo, hi
    else:
        # Overlapping endpoints: entire integral lies inside [s0_lo, s1_hi] with arbitrary sub-interval
        return _p_u_wall_box_fixed_s(y_lo, y_hi, s0_lo, s1_hi, drift, n_u=max(16, n_u // 2), optional=True)


def _half_erfc_s_range(y, s_lo, s_hi, drift):
    """Exact range [h_lo, h_hi] of _half_erfc(y, s, drift) over s in [s_lo, s_hi].
    Since dH/ds = f_U(y, s) changes sign at most once at s* = -y / drift, extrema are at
    s_lo, s_hi, and (if inside) s*.
    """
    h_a = _half_erfc(y, float(s_lo), drift)
    h_b = _half_erfc(y, float(s_hi), drift)
    h_lo = np.minimum(h_a, h_b)
    h_hi = np.maximum(h_a, h_b)
    if drift != 0.0 and s_hi > s_lo:
        s_star = -y / drift
        inside = (s_star > s_lo) & (s_star < s_hi)
        if np.any(inside):
            h_m = _half_erfc(y[inside], s_star[inside], drift)
            h_lo[inside] = np.minimum(h_lo[inside], h_m)
            h_hi[inside] = np.maximum(h_hi[inside], h_m)
    return h_lo, h_hi


def _p_u_abs_enclose(y_lo, y_hi, s1_lo, s1_hi, drift):
    """Upper bound on |p_U| within the scoring window, where s0 is zero.
    Uses exact factorisation H(y, s) = exp(-U*y/D) * [0.5*sgn(y)*erfc(sgn(y)*(y - U*s)/sqrt(4 D s))]:
    the bracketed erfc factor is strictly decreasing in y on both (0, inf) and (-inf, 0) for ALL U, s > 0,
    and exp(-U*y/D) varies across [y_lo, y_hi] by at most exp(+/- |U|*dy/D).
    """
    y_mid = 0.5 * (y_lo + y_hi)
    pos = y_mid > 0.0
    dy = y_hi - y_lo
    yl = np.where(y_lo == 0.0, np.where(pos, 1e-300, -1e-300), y_lo)
    yh = np.where(y_hi == 0.0, np.where(pos, 1e-300, -1e-300), y_hi)

    U = float(drift)
    # Exact multiplicative factors for H(y, s) in [c_lo * H(yh, s), c_hi * H(yl, s)]
    c_hi = np.where(pos, np.exp(max(-U, 0.0) * dy / _D), np.exp(min(-U, 0.0) * dy / _D))
    c_lo = np.where(pos, np.exp(min(U, 0.0) * dy / _D), np.exp(max(U, 0.0) * dy / _D))

    _, h1_hi_raw = _half_erfc_s_range(yl, s1_lo, s1_hi, U)
    h1_lo_raw, _ = _half_erfc_s_range(yh, s1_lo, s1_hi, U)
    return np.minimum(np.maximum(np.abs(c_hi * h1_hi_raw), np.abs(c_lo * h1_lo_raw)), 1.0)


def _m_erfc(a):
    """Strict upper bound on max_z [0.5 * erfc(z) * exp(2 * a * z)] for scalar a >= 0."""
    if a <= 0.:
        return 1.
    if a > 25.:
        return math.inf
    z_pos = np.linspace(0., max(8., a+4.), 241)
    log_pos = 2*a*z_pos-z_pos*z_pos
    if float(log_pos.max()) > 700.:
        return math.inf
    m_pos = float(np.max(0.5*erfcx(z_pos)*np.exp(log_pos)))
    m_neg = float(np.max(_ERFC_NEG*np.exp(2*a*_Z_ERFC_NEG)))
    return max(m_pos, m_neg)*1.002


_M_ERFC_TBL = np.array([_m_erfc(float(a)) for a in _A_ERFC])


def _m_erfc_upper(a_arr):
    """Fast strict upper bound on ``_m_erfc`` using quasiconvex bin-max over ``_A_ERFC``."""
    if np.any(a_arr >= _A_ERFC[-1]):
        return None
    idx = np.clip(np.searchsorted(_A_ERFC, a_arr, side='right')-1, 0, len(_A_ERFC)-2)
    vals = np.maximum(_M_ERFC_TBL[idx], _M_ERFC_TBL[idx+1])
    return vals if np.all(np.isfinite(vals)) else None


def _volterra_panels(l_win, n_int, n_seg=40):
    """sqrt-spaced backward-time panel edges covering [0, l_win] and (if n_int > l_win) [l_win, n_int]."""
    edges = np.linspace(0., math.sqrt(l_win), n_seg+1)**2
    if n_int > l_win+1e-12:
        edges = np.r_[edges, l_win+np.linspace(0., math.sqrt(n_int-l_win), n_seg+1)[1:]**2]
    return edges


def _panel_index(edges, tau):
    return np.clip(np.searchsorted(edges, tau, side='right')-1, 0, len(edges)-2)


def _solve_volterra(edges, m_bars, link_sing, link_const, hom_sing, hom_const, n_diag=16):
    """Exact upper-Riemann panel bound for q <= A_link M + A_hom q.
    Replaces GL16 on the diagonal with an exact right-endpoint Riemann bound on n_diag
    sqrt-spaced sub-panels of [0, h] (valid because sing(d) and const(d) are non-decreasing).
    """
    m = len(edges) - 1
    u_lo, u_hi = edges[:-1], edges[1:]
    h = u_hi - u_lo
    d_max = u_hi[:, None] - u_lo[None, :]
    di_lo = np.maximum(u_lo[:, None] - u_lo[None, :], 0.0)
    di_hi = np.maximum(u_lo[:, None] - u_hi[None, :], 0.0)
    sing_int = 2.0 * (np.sqrt(di_lo) - np.sqrt(di_hi))
    tri = np.tril(np.ones((m, m), dtype=bool), k=-1)
    d_safe = np.where(tri, d_max, 0.0)
    a_link = np.where(tri, link_sing(d_safe) * sing_int + link_const(d_safe) * h[None, :], 0.0)
    a_hom = np.where(tri, hom_sing(d_safe) * sing_int + hom_const(d_safe) * h[None, :], 0.0)

    # Exact diagonal upper bound on [0, h] via n_diag sqrt-spaced sub-panels
    s_frac = np.linspace(0.0, 1.0, n_diag + 1)
    d_sub_lo = h[:, None] * (s_frac[:-1] ** 2)[None, :]
    d_sub_hi = h[:, None] * (s_frac[1:] ** 2)[None, :]
    w_sing = 2.0 * (np.sqrt(d_sub_hi) - np.sqrt(d_sub_lo))
    w_const = d_sub_hi - d_sub_lo
    c_link = np.sum(link_sing(d_sub_hi) * w_sing + link_const(d_sub_hi) * w_const, axis=1)
    c_hom = np.sum(hom_sing(d_sub_hi) * w_sing + hom_const(d_sub_hi) * w_const, axis=1)

    if (not np.all(np.isfinite(c_hom)) or not np.all(np.isfinite(a_hom))
            or not np.all(np.isfinite(c_link)) or not np.all(np.isfinite(a_link))
            or np.any(c_hom >= 1.0)):
        return None
    out = []
    for mb in m_bars:
        link_bar = a_link @ mb + c_link * mb
        qb = np.zeros(m)
        for i in range(m):
            qb[i] = (link_bar[i] + float(a_hom[i, :i] @ qb[:i])) / (1.0 - float(c_hom[i]))
        if not np.all(np.isfinite(qb)):
            return None
        out.append(qb)
    return out


def _m0_bar(edges, l_win, drift):
    """Panel upper bound on sup_y |p_U(y, max(u-L, 0), u, drift)| exploiting contraction for u > L."""
    m = len(edges)-1
    out = np.empty(m)
    m0_cap = 0.5*(1.+math.erf(abs(drift)*math.sqrt(l_win/(4*_D))))
    need_late = float(edges[-1]) > l_win+1e-12
    y_g = None
    dy_g = 0.
    if need_late:
        y_span = max(300., 6*math.sqrt(4*_D*float(edges[-1]))+abs(drift)*float(edges[-1]))
        n_y = max(2400, int(math.ceil(2*y_span/5.)))
        dy_g = 2*y_span/n_y
        y_g = np.linspace(-y_span+dy_g/2, y_span-dy_g/2, n_y)
    for j in range(m):
        u0, u1 = float(edges[j]), float(edges[j+1])
        if u1 <= l_win+1e-12:
            out[j] = 0.5*(1.+math.erf(abs(drift)*math.sqrt(u1/(4*_D))))
        elif u0 <= l_win+1e-12:
            out[j] = m0_cap
        else:
            r0, r1 = u0-l_win, u0
            # Sourceless kernel contracts L^infty, so panel max is at u = u0 plus Lipschitz y-pad.
            lip_pad = 0.5*dy_g*(1./math.sqrt(r0)-1./math.sqrt(r1))/(2.*_ROOT)
            val = float(np.abs(_p_u(y_g, r0, r1, drift)).max())+lip_pad
            out[j] = min(val, m0_cap)
    return out


def _m1_bar(edges, l_win, drift):
    """Panel upper bound on int_{-inf}^{inf} |p_U| dy using exact monotonicity on [0, L] and [L, N]."""
    m = len(edges)-1
    out = np.empty(m)
    for j in range(m):
        u0, u1 = float(edges[j]), float(edges[j+1])
        u_eval = u1 if u1 <= l_win+1e-12 else u0
        out[j] = sum(_p_u_half_integrals(max(u_eval-l_win, 0.), u_eval, drift))
    return out


def _precompute_wall_source(edges, l_win, drift, n_sub=12):
    """Precompute w-independent strict upper bounds on |f_U(y, r)| over each panel's union window.

    Every ``u in [u0, u1]`` satisfies ``[max(u - L, 0), u] <= [max(u0 - L, 0), u1]``. On each
    sub-band ``[ak, bk]`` of that union window, the global cap is ``0.5 + |U| sqrt(bk / (4 pi D))``
    when ``|y| <= |U| bk`` and ``0.5 erfc(y_eff / sqrt(4 D bk))`` otherwise. For ``ak > 0``, the
    exact Lipschitz bound ``(1/sqrt(ak) - 1/sqrt(bk)) / (2 sqrt(pi D))`` encloses each cell of
    ``y_g`` without any heuristic multiplier.
    """
    y_core_max = max(500., abs(drift)*float(edges[-1])+200.)
    y_core = np.arange(-y_core_max, y_core_max+1., 1.)
    y_span = max(y_core_max, 6*math.sqrt(4*_D*float(edges[-1]))+abs(drift)*float(edges[-1]))
    y_g = np.unique(np.r_[np.linspace(-y_span, y_span, 401), y_core])
    gaps = np.diff(y_g)
    half_dy = 0.5*np.maximum(np.r_[gaps[0], gaps], np.r_[gaps, gaps[-1]])
    abs_y_min = np.maximum(np.abs(y_g)-half_dy, 0.)
    abs_drift = abs(drift)
    entries = []
    for j in range(len(edges)-1):
        u0, u1 = float(edges[j]), float(edges[j+1])
        r0, r1 = max(u0-l_win, 0.), u1
        if r0 <= 1e-12:
            r_edges = np.r_[0., np.geomspace(min(1e-2, 0.01*r1), r1, n_sub)]
        else:
            r_edges = np.linspace(math.sqrt(r0), math.sqrt(r1), n_sub+1)**2
        h_edges = [_half_erfc(y_g, float(r), drift) for r in r_edges]
        rows = np.empty((len(r_edges)-1, len(y_g)))
        for k in range(len(r_edges)-1):
            ak, bk = float(r_edges[k]), float(r_edges[k+1])
            y_eff = np.maximum(abs_y_min-abs_drift*bk, 0.)
            cap_k = np.where(
                y_eff > 0.,
                0.5*erfc(y_eff/math.sqrt(4*_D*bk)),
                0.5+abs_drift*math.sqrt(bk/(4*math.pi*_D)),
            )
            if ak <= 1e-12:
                rows[k] = cap_k
            else:
                ha, hb = h_edges[k], h_edges[k+1]
                val = np.abs(hb-ha)
                if drift != 0.:
                    r_star = -y_g/drift
                    inside = (r_star > ak) & (r_star < bk)
                    if inside.any():
                        hm = _half_erfc(y_g[inside], r_star[inside], drift)
                        val[inside] = np.abs(hm-ha[inside])+np.abs(hb[inside]-hm)
                lip_k = (1./math.sqrt(ak)-1./math.sqrt(bk))/(2.*_ROOT)
                rows[k] = np.minimum(val+half_dy*lip_k, cap_k)
        entries.append((np.sqrt(_D*r_edges), rows))
    return entries


def _m_wall_bar(wall_src, w):
    """Evaluate strict upper envelope M_wall(u, w) across panels using ``_m_erfc_upper``."""
    out = np.empty(len(wall_src))
    for j, (sqrt_dr, rows) in enumerate(wall_src):
        mr = _m_erfc_upper(sqrt_dr/w)
        if mr is None:
            return None
        m_pan = np.maximum(mr[:-1], mr[1:])
        out[j] = float(np.max(m_pan@rows))
    return out


def _q2_abs_max_2d(field_3x3, n_sub=4):
    """Exact Bernstein-hull upper bound on max_{[0,1]^2} |f(u, v)| by n_sub x n_sub De Casteljau."""
    from .contact_later_far_walls import q2_subdivide_1d
    best = 0.0
    for i in range(n_sub):
        sx = q2_subdivide_1d(field_3x3, i/n_sub, (i+1)/n_sub, axis=0)
        for j in range(n_sub):
            sxy = q2_subdivide_1d(sx, j/n_sub, (j+1)/n_sub, axis=1)
            best = max(best, float(np.abs(sxy).max()))
    return best


def _eval_q2_2d(field_3x3, u, v):
    bu = np.stack(((1.-u)**2, 2.*u*(1.-u), u**2), axis=0)
    bv = np.stack(((1.-v)**2, 2.*v*(1.-v), v**2), axis=0)
    return np.einsum('ij,i...,j...->...', field_3x3, bu, bv)


def _tile_hulls(speeds, outer, z_idx, dx, dy, dz):
    """Stage-wide uniform Q2 Bernstein hulls for one tile (reused across windows via ctx)."""
    from .contact_later_far_walls import q2_subdivide_1d
    V_b, vx_b, vz_b, gam_b = [], [], [], []
    half_jump_max = quad_coeff_max = gam_grad_max = gam_max = 0.0
    vx_y_slope = vz_y_slope = lip_xz = tile_tilt = 0.0
    lap_gam_max = lap_vx_max = lap_vz_max = 0.0
    frac_y = min(2.0*_FAR*math.sqrt(len(speeds))/dy, 1.0)
    hess_g = hess_v = 0.0
    fro = lambda f: math.sqrt(
        (2.0 / dx**2 * np.abs(np.diff(f, 2, axis=0)).max())**2
        + (2.0 / dz**2 * np.abs(np.diff(f, 2, axis=1)).max())**2
        + 2.0 * (4.0 / (dx * dz) * np.abs(np.diff(np.diff(f, axis=0), axis=1)).max())**2
    )
    for sp_k in speeds:
        seam = sp_k[outer, 0, z_idx, :, :, 2, :]
        V_k, vx_k, vz_k = seam[1], seam[0], seam[2]
        b_neg = sp_k[outer, 0, z_idx, 1, :, :, :]
        b_pos = sp_k[outer, 1, z_idx, 1, :, :, :]
        g_neg = (2.0/dy)*(b_neg[:, 2, :] - b_neg[:, 1, :])
        g_pos = (2.0/dy)*(b_pos[:, 1, :] - b_pos[:, 0, :])
        g_mid = 0.5*(g_neg + g_pos)
        hess_g = max(hess_g, fro(g_mid))
        hess_v = max(hess_v, math.hypot(fro(vx_k), fro(vz_k)))
        V_b.append(V_k)
        vx_b.append(vx_k)
        vz_b.append(vz_k)
        gam_b.append(g_mid)
        half_jump_max = max(half_jump_max, 0.5*_q2_abs_max_2d(g_pos - g_neg, 4))
        gam_max = max(gam_max, _q2_abs_max_2d(g_mid, 4))
        q_neg = _q2_abs_max_2d(b_neg[:, 2, :] - 2.*b_neg[:, 1, :] + b_neg[:, 0, :], 4)/(dy*dy)
        q_pos = _q2_abs_max_2d(b_pos[:, 2, :] - 2.*b_pos[:, 1, :] + b_pos[:, 0, :], 4)/(dy*dy)
        quad_coeff_max = max(quad_coeff_max, q_neg, q_pos)
        gx = (2.0/dx)*float(np.abs(np.diff(g_mid, axis=0)).max())
        gz = (2.0/dz)*float(np.abs(np.diff(g_mid, axis=1)).max())
        gam_grad_max = max(gam_grad_max, math.hypot(gx, gz))
        # Exact Q2 Laplacian bounds (|d^2 f/dx^2| + |d^2 f/dz^2|) for gamma, vx, vz:
        lap_gam_max = max(lap_gam_max,
                          2.0/(dx*dx)*float(np.abs(np.diff(g_mid, 2, axis=0)).max())
                          + 2.0/(dz*dz)*float(np.abs(np.diff(g_mid, 2, axis=1)).max()))
        lap_vx_max = max(lap_vx_max,
                         2.0/(dx*dx)*float(np.abs(np.diff(vx_k, 2, axis=0)).max())
                         + 2.0/(dz*dz)*float(np.abs(np.diff(vx_k, 2, axis=1)).max()))
        lap_vz_max = max(lap_vz_max,
                         2.0/(dx*dx)*float(np.abs(np.diff(vz_k, 2, axis=0)).max())
                         + 2.0/(dz*dz)*float(np.abs(np.diff(vz_k, 2, axis=1)).max()))
        vdx = (2.0/dx)*float(np.abs(np.diff(V_k, axis=0)).max())
        vdz = (2.0/dz)*float(np.abs(np.diff(V_k, axis=1)).max())
        tile_tilt = max(tile_tilt, math.hypot(vdx, vdz))
        j_xx = (2.0/dx)*float(np.abs(np.diff(vx_k, axis=0)).max())
        j_xz = (2.0/dz)*float(np.abs(np.diff(vx_k, axis=1)).max())
        j_zx = (2.0/dx)*float(np.abs(np.diff(vz_k, axis=0)).max())
        j_zz = (2.0/dz)*float(np.abs(np.diff(vz_k, axis=1)).max())
        lip_xz = max(lip_xz, math.sqrt(j_xx**2 + j_xz**2 + j_zx**2 + j_zz**2))
        for yh, y0, y1 in ((0, 1.-frac_y, 1.), (1, 0., frac_y)):
            sub_x = q2_subdivide_1d(sp_k[outer, yh, z_idx, 0], y0, y1, axis=-2)
            sub_z = q2_subdivide_1d(sp_k[outer, yh, z_idx, 2], y0, y1, axis=-2)
            vx_y_slope = max(vx_y_slope, 2.0/(frac_y*dy)*float(np.abs(np.diff(sub_x, axis=-2)).max()))
            vz_y_slope = max(vz_y_slope, 2.0/(frac_y*dy)*float(np.abs(np.diff(sub_z, axis=-2)).max()))
    return dict(
        hess_g=hess_g, hess_v=hess_v, V_b=V_b, vx_b=vx_b, vz_b=vz_b, gam_b=gam_b,
        half_jump_max=half_jump_max, quad_coeff_max=quad_coeff_max,
        gam_grad_max=gam_grad_max, gam_max=gam_max,
        lap_gam_max=lap_gam_max, lap_vx_max=lap_vx_max, lap_vz_max=lap_vz_max,
        vx_y_slope=vx_y_slope, vz_y_slope=vz_y_slope,
        lip_xz=lip_xz, tile_tilt=tile_tilt,
    )


def _local_corner_apart(speeds, x_base, dx, dy, dz, reach_box, tops, turns, ring):
    """Uniform Bernstein Q2 upper bound on |v_y - own*x| within `reach_box` (cylinder + incoming paths) of lower corners."""
    from .contact_later_far_walls import q2_subdivide_1d
    fx, fy, fz = min(reach_box/dx, 1.0), min(reach_box/dy, 1.0), min(reach_box/dz, 1.0)
    x_sub = x_base + fx*dx*np.array([0.0, 0.5, 1.0])
    apart_loc = 0.0
    for k, sp_k in enumerate(speeds):
        turn_k = turns[k+1] - turns[k]
        left_k = turn_k + abs(tops[k])/ring
        for side_z, z0, z1 in ((0, 0.0, fz), (1, 1.0 - fz, 1.0)):
            for yh, y0, y1, own in ((0, 1.0 - fy, 1.0, left_k), (1, 0.0, fy, turn_k)):
                sub = q2_subdivide_1d(q2_subdivide_1d(q2_subdivide_1d(
                    sp_k[0, yh, side_z, 1], 0.0, fx, axis=0), y0, y1, axis=1), z0, z1, axis=2)
                apart_loc = max(apart_loc, float(np.abs(sub - own*x_sub[:, None, None]).max()))
        spin_k = max(abs(turn_k), abs(left_k))
        apart_loc += (float(np.abs(sp_k[0, :, :, 1]).max()) + spin_k*ring)*(reach_box/x_base)**2
    return apart_loc


def _residual_pieces(q_, tilt_, dev_, a_top, most_v, ts, gap):
    gm = q_['gam_max']
    lxz = q_['lip_xz'] + gm
    g_ = q_['gam_grad_max']
    exp_l = np.exp(lxz * ts)
    sh = np.where(gm > 1e-12, most_v * (np.expm1(gm * ts) / max(gm, 1e-12) - ts), 0.0)
    A = a_top + dev_ * ts + sh
    ga = exp_l * (ts * (tilt_ + A * g_) + gap * np.sqrt(ts) / _ROOT)
    L = g_ * ts * exp_l
    lap = ts * exp_l * (q_['lap_gam_max'] + g_ * (q_['lap_vx_max'] + q_['lap_vz_max']) * ts)
    lap = lap + q_['lip_xz'] * (ts**2) * np.exp(2.0 * lxz * ts) * (q_['hess_g'] + g_ * q_['hess_v'] * ts)
    s_ = np.exp(2.0 * gm * ts)
    hj = q_['half_jump_max']
    qc = q_['quad_coeff_max']
    vp = q_['vx_y_slope'] + q_['vz_y_slope']
    c0 = hj * A + qc * A * A + vp * A * ga + 2.0 * _D * ga * L
    c1 = hj + 2.0 * qc * A + vp * (ga + A * L) + (ga * ga) * s_ / (2.0 * ts) + _D * (L * L + lap)
    c2 = qc + vp * L + ga * L * s_ / ts
    c3 = (L * L) * s_ / (2.0 * ts)
    return np.array([c0, c1, c2, c3]), ga, L, sh


def _corner_bound(here, past, apart_base, brought_total, fast_x, t_edges, slope_norm=0.0, n_theta=32):
    """Panel upper bound on lower-tile corner integral over t in [t_edges[0], t_edges[-1]]
    and theta in [0, pi/2], with zero GL quadrature.
    """
    v_mag = math.hypot(here[0], past, here[2])
    th_edges = np.linspace(0.0, math.pi / 2.0, n_theta + 1)
    dth = np.diff(th_edges)
    cos_lo = np.cos(th_edges[1:])  # cos decreasing on [0, pi/2]
    sin_lo = np.sin(th_edges[:-1])  # sin increasing on [0, pi/2]

    total = 0.0
    for t_lo, t_hi in zip(t_edges[:-1], t_edges[1:], strict=True):
        dt = float(t_hi - t_lo)
        w = math.sqrt(4.0 * _D * t_hi)  # erfc(xm/w) increasing in w -> max at t_hi
        sxt, szt = t_hi * here[0], t_hi * here[2]
        apart_t = apart_base + 2.0 * brought_total / _D * (_BASE * math.sqrt(_D * t_hi) + fast_x * t_hi)
        reach = 6.0 * w + max(sxt, szt)
        d_edges = np.r_[0.0, np.geomspace(1.0, reach, 80)]
        d_lo, d_hi = d_edges[:-1], d_edges[1:]
        dd = np.diff(d_edges)

        old_val0 = math.inf
        old_grid = np.full((len(d_lo) - 1, n_theta), math.inf)
        for rc in _R_CAPS:
            r_hi = np.minimum(d_hi, rc)
            r_lo = np.maximum(np.minimum(d_lo, rc), 1e-12)
            for pt in _PARTS:
                # mvt / (_D * t) = v_mag / _D is independent of t!
                back = 1.0 - _SOURCE * pt * v_mag * r_hi / (_D * (1.0 - pt))
                if np.any(back <= 0.0):
                    continue
                coeff = _BALL / (pt * back)
                old_val0 = min(old_val0, float(coeff[0] * dd[0] * (math.pi / 2.0)))
                xm = np.maximum(d_lo[1:, None] * cos_lo[None, :] - r_hi[1:, None] - sxt, 0.0)
                zm = np.maximum(d_lo[1:, None] * sin_lo[None, :] - r_hi[1:, None] - szt, 0.0)
                old_grid = np.minimum(
                    old_grid,
                    (coeff[1:] * d_hi[1:] / r_lo[1:] * dd[1:])[:, None] * erfc(xm / w) * erfc(zm / w) * dth[None, :],
                )
        if t_lo > 0.0:
            x_lo = d_lo[1:, None] * cos_lo[None, :]
            z_lo = d_lo[1:, None] * sin_lo[None, :]
            r_max_cell = np.minimum(x_lo, z_lo)
            new_grid = np.full_like(old_grid, math.inf)
            for frac in (0.25, 0.4, 0.55, 0.7, 0.85, 0.99):
                R = np.maximum(frac * r_max_cell, 1e-12)
                # 1/(_D * t) decreasing in t -> max at t_lo
                grad_coeff = np.sqrt(18.0 / (R * R) + 1.0 / (_D * t_lo) + 2.0 * v_mag / (_D * R) + slope_norm / _D)
                xm = np.maximum(x_lo - R - sxt, 0.0)
                zm = np.maximum(z_lo - R - szt, 0.0)
                new_grid = np.minimum(
                    new_grid,
                    (d_hi[1:, None] * dd[1:, None]) * grad_coeff * erfc(xm / w) * erfc(zm / w) * dth[None, :],
                )
            cell_sum = float(np.minimum(old_grid, new_grid).sum())
        else:
            # At t_lo == 0 (first tiny bin), reflected bound old_grid is finite without 1/t
            cell_sum = float(old_grid.sum())
        total += _D * apart_t * dt * (old_val0 + cell_sum)
    return total


def _known_streamline(hull, dx, dz, t0, n_int, v_xz_max, *, n_sub_t=96):
    """Evaluate 3x3 Gauss streamline known integral in u = sqrt(t) with a Panel
    time-quadrature error bound including BOTH direct d/dt and backward-characteristic
    spatial-shift (v_xz . grad_xz) terms (zero unproved GL24).
    """
    V_b, vx_b, vz_b, gam_b = hull['V_b'], hull['vx_b'], hull['vz_b'], hull['gam_b']
    n_stages = len(V_b)
    U0, V0 = np.meshgrid(_GAUSS3, _GAUSS3, indexing='ij')

    gm_max = hull['gam_max']
    g_grad = hull['gam_grad_max']
    l_xz = hull['lip_xz'] + gm_max
    tile_tilt = hull['tile_tilt']
    v_max = max(float(np.abs(V_k).max()) for V_k in V_b)

    def _eval_at_t(t_val):
        if t_val <= 0.0:
            return 1.0  # lim_{t->0+} 2*sqrt(t) * exp(-a^2/(4 D S^2 tau)) / (2 S sqrt(tau)) = 1
        knots = [0.0] + [float(m) for m in range(1, int(math.floor(t_val)) + 1) if float(m) < t_val] + [float(t_val)]
        subs = [p for a_k, b_k in zip(knots[:-1], knots[1:], strict=True) for p in ((a_k, 0.5 * (a_k + b_k)), (0.5 * (a_k + b_k), b_k))]
        u_cur, v_cur = U0.copy(), V0.copy()
        traj = []
        for s_a, s_b in reversed(subs):
            h = s_b - s_a
            st_idx = min(int(math.floor(0.5 * (s_a + s_b))), n_stages - 1)
            vx1 = _eval_q2_2d(vx_b[st_idx], np.clip(u_cur, 0.0, 1.0), np.clip(v_cur, 0.0, 1.0))
            vz1 = _eval_q2_2d(vz_b[st_idx], np.clip(u_cur, 0.0, 1.0), np.clip(v_cur, 0.0, 1.0))
            u_m = np.clip(u_cur - 0.5 * h * vx1 / dx, 0.0, 1.0)
            v_m = np.clip(v_cur - 0.5 * h * vz1 / dz, 0.0, 1.0)
            u_cur = np.clip(u_cur - h * _eval_q2_2d(vx_b[st_idx], u_m, v_m) / dx, 0.0, 1.0)
            v_cur = np.clip(v_cur - h * _eval_q2_2d(vz_b[st_idx], u_m, v_m) / dz, 0.0, 1.0)
            traj.append((s_a, s_b, st_idx, u_m, v_m))
        ln_S = np.zeros((3, 3))
        tau = np.zeros((3, 3))
        a_val = np.zeros((3, 3))
        for s_a, s_b, st_idx, u_m, v_m in reversed(traj):
            h = s_b - s_a
            gm = _eval_q2_2d(gam_b[st_idx], u_m, v_m)
            Vm = _eval_q2_2d(V_b[st_idx], u_m, v_m)
            S0 = np.exp(ln_S)
            e1 = np.exp(gm * h)
            e2 = np.exp(-2.0 * gm * h)
            nz = np.abs(gm * h) > 1e-10
            gm_safe = np.where(nz, gm, 1.0)
            dtau = np.where(nz, (1.0 - e2) / (2.0 * gm_safe), h * (1.0 - gm * h)) / (S0 * S0)
            da_v = np.where(nz, (e1 - 1.0) / gm_safe, h * (1.0 + 0.5 * gm * h))
            a_val = a_val * e1 + Vm * da_v
            tau = tau + dtau
            ln_S = ln_S + gm * h
        S_end = np.exp(ln_S)
        g_val = (math.sqrt(t_val) / (S_end * np.sqrt(tau))) * np.exp(-(a_val * a_val) / (4.0 * _D * S_end * S_end * tau))
        return float(np.sum(g_val * _W_PQ))

    known_int = 0.0
    known_err = 0.0
    for k_win in range(int(t0), n_int):
        ua, ub = math.sqrt(float(k_win)), math.sqrt(float(k_win + 1))
        u_edges = np.linspace(ua, ub, n_sub_t + 1)
        for u0, u1 in zip(u_edges[:-1], u_edges[1:], strict=True):
            du = float(u1 - u0)
            um = 0.5 * (u0 + u1)
            t_hi = float(u1 * u1)
            e1 = math.exp(gm_max * t_hi)
            e2 = e1 * e1
            e4 = e2 * e2
            a_hi = v_max * t_hi * e1
            L_hi = g_grad * t_hi * math.exp(l_xz * t_hi)
            ga_hi = math.exp(l_xz * t_hi) * t_hi * (tile_tilt + a_hi * g_grad)
            # |d/dt ln(S^2 tau / t)| <= 2*gm_max*(1 + e^{4 gm t}) + 2*v_xz*e^{2 gm t}*L_hi
            dln_q = 2.0 * gm_max * (1.0 + e4) + 2.0 * v_xz_max * e2 * L_hi
            # |da/dt| <= v_max + gm_max * |a| + v_xz * |grad a|
            da_dt = v_max + gm_max * a_hi + v_xz_max * ga_hi
            dG_dt = e1 * ((0.5 + 1.0 / math.e) * dln_q + (v_max * e1 * e2 / (2.0 * _D)) * da_dt + (v_max * v_max * e4) / (4.0 * _D))
            L_u = 2.0 * u1 * dG_dt
            known_int += du * _eval_at_t(um * um)
            known_err += 0.25 * L_u * du * du
    return known_int, known_err


def _gauss_tail_moments(r, sigma):
    """Exact upper bounds on int_{|u| >= r} |u|^k * exp(-u^2/(2 sigma^2)) / (sqrt(2 pi) sigma) du
    for k = 0, 1, 2, 3 (two-sided, hence factor 2 over one-sided tail).
    """
    if r <= 0.0:
        return (1.0, math.sqrt(2.0 / math.pi) * sigma, sigma * sigma, 2.0 * math.sqrt(2.0 / math.pi) * sigma**3)
    z = r / (math.sqrt(2.0) * sigma)
    erfc_z = math.erfc(z)
    exp_z = math.exp(-min(z * z, 700.0))
    c = math.sqrt(2.0 / math.pi) * sigma * exp_z
    m0 = erfc_z
    m1 = c
    m2 = sigma * sigma * erfc_z + r * c
    m3 = (r * r + 2.0 * sigma * sigma) * c
    return (m0, m1, m2, m3)


def _make_context(speeds, steps, x_grid, ring, contrast, tops_f, turns_f, spins, powers, some,
                  *, stock_k=None):
    """Hoist stage-wide reductions shared across all four tiles."""
    n_int = len(speeds)
    dx, dy, dz = (float(v) for v in steps)
    jump = abs(contrast)
    slope = np.zeros((3, 3))
    plates_v = np.zeros(3)
    fast_all = np.zeros(3)
    half_max = 0.
    most_v = 0.
    gap = 0.
    tilt = 0.
    spread = 0.
    k_heat = 0.
    diff_heat = 0.

    for k, sp in enumerate(speeds):
        half_k = abs(tops_f[k])/2
        spin_k = spins[k]
        half_max = max(half_max, half_k)
        sk = np.array([[2/size*np.abs(np.diff(sp[..., comp, :, :, :], axis=ax)).max()
                        for ax, size in zip((-3, -2, -1), steps, strict=True)] for comp in range(3)])
        slope = np.maximum(slope, sk)
        pv = np.array([dy*(abs(spin_k)*ring+half_k)/ring, abs(spin_k)*ring+half_k, 0.])
        plates_v = np.maximum(plates_v, pv)
        fast_all = np.maximum(fast_all, np.maximum(np.abs(np.moveaxis(sp, 3, 0)).reshape(3, -1).max(1), pv))
        seam_k = sp[:, 0, :, 1, :, 2, :]
        most_v = max(most_v, float(np.abs(seam_k).max()), abs(spin_k)*ring)
        gk = (float(np.abs(seam_k[1, :, 2]-spin_k*x_grid[1, 2]).max())
              + max(float(np.abs(seam_k[:, side, :, 2*side]-spin_k*x_grid).max()) for side in (0, 1)))
        gap = max(gap, gk)
        seam_dx = 2./dx*float(np.abs(np.diff(seam_k, axis=-2)).max())
        seam_dz = 2./dz*float(np.abs(np.diff(seam_k, axis=-1)).max())
        tilt = max(tilt, math.hypot(seam_dx, seam_dz)+abs(spin_k))
        spread = max(spread, float(sk[1, 1]))
        kelvin_k = float(DURATION/HEAT_CAPACITY)*powers[k]
        k_heat = max(k_heat, float(np.abs(kelvin_k).max()))
        diff_heat = max(diff_heat, float(np.abs(kelvin_k[:, 1]-kelvin_k[:, 0]).max()))

    # The stock may have a larger jump than the plates.
    base_jump = jump if stock_k is None else max(jump, float(stock_k))

    return SimpleNamespace(
        n_int=n_int, dx=dx, dy=dy, dz=dz, x_grid=x_grid, x_ends=(float(x_grid[0, 0]), float(x_grid[1, 2])),
        contrast=contrast, jump=jump, tops_f=tops_f, turns_f=turns_f, spins=spins, speeds=speeds,
        slope=slope, plates_v=plates_v, fast_all=fast_all, half_max=half_max, most_v=most_v,
        gap=gap, tilt=tilt, spread=spread, k_heat=k_heat, diff_heat=diff_heat,
        base_jump=base_jump, hulls={(o, z): _tile_hulls(speeds, o, z, dx, dy, dz) for o in (0, 1) for z in (0, 1)}, some=some, far=_FAR*math.sqrt(n_int),
        wall_best_t_cache={}, corner_cache={},
    )


def _window_bound(t0, n_int, outer, z_idx, speeds, steps, x_grid, ring, contrast,
                  tops_f, turns_f, spins, powers, some, dx, dy, dz, *, ctx=None, stock_k=None):
    """Compute (known_j, err_j, breakdown_dict) for one tile over window [t0, n_int]."""
    if ctx is None:
        ctx = _make_context(
            speeds, steps, x_grid, ring, contrast, tops_f, turns_f, spins, powers, some,
            stock_k=stock_k,
        )
    from .contact_later_far_walls import q2_subdivide_1d
    n_t_stage, n_y_core, n_y_wing, n_u = 48, 600, 70, 48
    # Build time panels split at integer stage boundaries, with a tiny first bin [0, 1e-5]
    # so t_lo > 0 on all subsequent panels (and exact 1/sqrt(t) weights on [0, t_1]).
    t_parts = []
    for k in range(n_int):
        if k == 0:
            t_eps = 1e-5
            s_grid = np.linspace(math.sqrt(t_eps), 1.0, n_t_stage)
            edges_k = np.r_[0.0, s_grid * s_grid]
        else:
            # sin^2 clustering toward both stage endpoints (captures t0 and N cleanly)
            ang = np.linspace(0.0, math.pi / 2.0, n_t_stage + 1)
            edges_k = float(k) + np.sin(ang) ** 2
        t_parts.append(edges_k if k == 0 else edges_k[1:])
    t_edges = np.concatenate(t_parts)
    t_lo = t_edges[:-1]
    t_hi = t_edges[1:]
    dt_p = t_hi - t_lo
    d_sqrt_t = 2.0 * (np.sqrt(t_hi) - np.sqrt(t_lo))
    n_p = len(t_lo)

    s1_lo = np.maximum(n_int - t_hi, 0.0)
    s1_hi = np.maximum(n_int - t_lo, 0.0)
    s0_lo = np.maximum(t0 - t_hi, 0.0)
    s0_hi = np.maximum(t0 - t_lo, 0.0)
    l_win = float(n_int - t0)

    far = ctx.far
    slope = ctx.slope
    dx, dy, dz = ctx.dx, ctx.dy, ctx.dz
    if 2.0 * far >= min(dx, dy, dz):
        raise Refused('far margin exceeds tile/collar half-width')
    length_tile = dx + outer * dz
    outer_share = min(far * length_tile / (dx * dz), 1.0)
    edge_share = min(far * 2.0 * (dx + dz) / (dx * dz), 1.0)
    seam_share = max(0.0, edge_share - outer_share)
    inner_share = max(0.0, 1.0 - edge_share)

    hulls = ctx.hulls
    mine = hulls[outer, z_idx]
    allq = {
        'gam_max': max(q['gam_max'] for q in hulls.values()),
        'half_jump_max': max(q['half_jump_max'] for q in hulls.values()),
        'quad_coeff_max': max(q['quad_coeff_max'] for q in hulls.values()),
        'gam_grad_max': max(q['gam_grad_max'] for q in hulls.values()),
        'lap_gam_max': max(q['lap_gam_max'] for q in hulls.values()),
        'lap_vx_max': max(q['lap_vx_max'] for q in hulls.values()),
        'lap_vz_max': max(q['lap_vz_max'] for q in hulls.values()),
        'hess_g': max(q['hess_g'] for q in hulls.values()),
        'hess_v': max(q['hess_v'] for q in hulls.values()),
        'vx_y_slope': max(max(q['vx_y_slope'] for q in hulls.values()), float(slope[0, 1])),
        'vz_y_slope': max(max(q['vz_y_slope'] for q in hulls.values()), float(slope[2, 1])),
        'lip_xz': max(q['lip_xz'] for q in hulls.values()),
    }

    v_stages = [float(np.sum(np.einsum('ij,ip,jq->pq', V_k, _SHAPE3, _SHAPE3) * _W_PQ)) for V_k in mine['V_b']]
    cum_v = np.zeros(n_int + 1)
    for k, vk in enumerate(v_stages):
        cum_v[k + 1] = cum_v[k] + vk
    k_idx = np.minimum(np.floor(0.5 * (t_lo + t_hi)).astype(int), n_int - 1)
    v_arr = np.asarray(v_stages)[k_idx]
    a_lo_ep = cum_v[k_idx] + v_arr * (t_lo - k_idx)
    a_hi_ep = cum_v[k_idx] + v_arr * (t_hi - k_idx)
    a_min = np.minimum(a_lo_ep, a_hi_ep)
    a_max = np.maximum(a_lo_ep, a_hi_ep)
    drift = float(cum_v[-1] / n_int)
    off_c = np.maximum(np.abs(a_lo_ep - drift * t_lo), np.abs(a_hi_ep - drift * t_hi))
    a_top = np.maximum(np.abs(a_lo_ep), np.abs(a_hi_ep)) + off_c

    vy_rel_strip = 0.0
    vx_strip, vz_strip = float(ctx.plates_v[0]), float(ctx.plates_v[2])
    vy_in_m = vx_in_m = vz_in_m = 0.0
    vy_in_h = vx_in_h = vz_in_h = 0.0
    most_rel = dev_all = 0.0
    vx_base_loc = float(ctx.plates_v[0])
    vy_base_loc = 0.0
    fx_b = min(far / dx, 1.0)
    fy_b = min(far / dy, 1.0)
    ux_lo = uz_lo = math.inf
    ux_hi = uz_hi = -math.inf
    if inner_share:
        for sp_k in ctx.speeds:
            tile = sp_k[outer, 0, z_idx, :, :, 2, :]
            ux_lo = min(ux_lo, float(tile[0].min()))
            ux_hi = max(ux_hi, float(tile[0].max()))
            uz_lo = min(uz_lo, float(tile[2].min()))
            uz_hi = max(uz_hi, float(tile[2].max()))
        ux_mid, uz_mid = 0.5 * (ux_lo + ux_hi), 0.5 * (uz_lo + uz_hi)
        frac = min(2.0 * far / dy, 1.0)
        vx_dev = vy_dev = vz_dev = 0.0
    x_ext_all = (ctx.x_ends[0] - far, ctx.x_ends[1] + far)
    for k, sp_k in enumerate(ctx.speeds):
        seam_all = sp_k[:, 0, :, :, :, 2, :]
        vy_plate_rel = max(abs(ctx.spins[k] * xv + sgn * abs(ctx.tops_f[k]) / 2.0 - drift)
                           for xv in x_ext_all for sgn in (-1.0, 1.0))
        seam_vy_rel = float(np.abs(seam_all[:, :, 1, :, :] - drift).max())
        seam_vx = float(np.abs(seam_all[:, :, 0, :, :]).max())
        seam_vz = float(np.abs(seam_all[:, :, 2, :, :]).max())
        vy_rel_strip = max(vy_rel_strip, seam_vy_rel + far * slope[1, 1], vy_plate_rel)
        vx_strip = max(vx_strip, seam_vx + far * slope[0, 1])
        vz_strip = max(vz_strip, seam_vz + far * slope[2, 1])
        vy_in_m = max(vy_in_m, seam_vy_rel + 2.0 * far * slope[1, 1])
        vx_in_m = max(vx_in_m, seam_vx + 2.0 * far * slope[0, 1])
        vz_in_m = max(vz_in_m, seam_vz + 2.0 * far * slope[2, 1])
        vy_in_h = max(vy_in_h, float(np.abs(sp_k[:, :, :, 1, :, :, :] - drift).max()))
        vx_in_h = max(vx_in_h, float(np.abs(sp_k[:, :, :, 0, :, :, :]).max()))
        vz_in_h = max(vz_in_h, float(np.abs(sp_k[:, :, :, 2, :, :, :]).max()))
        most_rel = max(most_rel, float(np.abs(sp_k[outer, 0, z_idx, 1, :, 2, :] - drift).max()))
        dev_all = max(dev_all, seam_vy_rel, max(abs(ctx.spins[k] * xv - drift) for xv in x_ext_all))
        if outer == 0:
            sub_b = q2_subdivide_1d(sp_k[0, :, :, 0], 0.0, fx_b, axis=-3)
            vx_base_loc = max(vx_base_loc, float(np.abs(sub_b).max()))
            for yh, y0, y1 in ((0, 1.0 - fy_b, 1.0), (1, 0.0, fy_b)):
                sub_by = q2_subdivide_1d(q2_subdivide_1d(sp_k[0, yh, :, 1], 0.0, fx_b, axis=-3), y0, y1, axis=-2)
                vy_base_loc = max(vy_base_loc, float(np.abs(sub_by - drift).max()))
        if inner_share:
            for yh, y0, y1 in ((0, 1.0 - frac, 1.0), (1, 0.0, frac)):
                sub_y = q2_subdivide_1d(sp_k[outer, yh, z_idx], y0, y1, axis=-2)
                vx_dev = max(vx_dev, float(np.abs(sub_y[0] - ux_mid).max()))
                vy_dev = max(vy_dev, float(np.abs(sub_y[1] - drift).max()))
                vz_dev = max(vz_dev, float(np.abs(sub_y[2] - uz_mid).max()))

    known_int, known_int_err = _known_streamline(mine, dx, dz, t0, n_int, vx_strip + vz_strip, n_sub_t=128)
    alone_base = float(HEAT_CAPACITY) * ctx.contrast * _ROOT / math.pi * dx * dz
    known_quad_err_j = abs(alone_base) * known_int_err
    span_t2 = float(n_int**2 - t0**2)
    grow_n = math.exp((allq['lip_xz'] + allq['gam_max']) * n_int)
    rest_a = abs(alone_base) * span_t2 * ctx.most_v * ctx.tilt * _ROOT / (12.0 * _D) * grow_n
    rough_a = abs(alone_base) * span_t2 * ctx.most_v * ctx.gap * length_tile * math.sqrt(_D / math.pi) / (8.0 * _D * dx * dz) * grow_n
    max_travel_x = vx_strip * n_int
    max_travel_z = vz_strip * n_int
    min_gauss_margin = 0.11270166537925831 * min(dx, dz)
    rk2_clip_j = 0.0 if max(max_travel_x, max_travel_z) < min_gauss_margin else abs(alone_base) * min(2.0 * (max_travel_x / dx + max_travel_z / dz), 1.0)

    # All residual coefficients c0..c3, ga, L, sh are monotonically non-decreasing in t -> evaluate at t_hi!
    c_in, ga_in, _, sh_in = _residual_pieces(mine, mine['tile_tilt'], most_rel, a_top, ctx.most_v, t_hi, ctx.gap)
    c_all, ga_all, L_all, sh_all = _residual_pieces(allq, ctx.tilt, dev_all, a_top, ctx.most_v, t_hi, ctx.gap)
    kink = _D * 2.0 * L_all * (2.0 * (dx + dz)) / (dx * dz) / max(1.0 - inner_share, 1e-9)
    c_all_win = c_all + np.array([np.zeros(n_p), kink, np.zeros(n_p), np.zeros(n_p)])

    sg = np.exp(allq['gam_max'] * t_hi)
    v2 = 2.0 * _D * t_hi * (sg**2)
    M = np.array([np.ones(n_p), np.sqrt(2.0 * v2 / math.pi), v2, 2.0 * v2 * np.sqrt(2.0 * v2 / math.pi)])
    # Separate 1/sqrt(t) from non-decreasing numerator in top_k so [0, t_1] integrates analytically via 2*(sqrt(t_hi)-sqrt(t_lo))!
    # top_k[0] = sg / sqrt(4 pi D) * (1/sqrt(t))
    # top_k[1] = sqrt(2 D sg^2 / e) * sg / sqrt(4 pi D) = sg^2 / sqrt(2 pi e)  (NO 1/sqrt(t)!)
    # top_k[2] = 2 * (2 D sg^2) / e * sg / sqrt(4 pi D) * sqrt(t)  (non-decreasing!)
    # top_k[3] = (6 D sg^2)^1.5 * exp(-1.5) * sg / sqrt(4 pi D) * t (non-decreasing!)
    top_k_0_num = sg / math.sqrt(4.0 * math.pi * _D)  # times 1/sqrt(t)
    top_k_123 = np.array([
        sg * sg / math.sqrt(2.0 * math.pi * math.e),
        (4.0 * _D / math.e) * (sg**3) * np.sqrt(t_hi) / math.sqrt(4.0 * math.pi * _D),
        ((6.0 * _D)**1.5 * math.exp(-1.5)) * (sg**4) * t_hi / math.sqrt(4.0 * math.pi * _D),
    ])

    def _int_spans(c_arr, dev_, sh_, q_arr, mask):
        """Exact upper bound on int (q * sum_k c_k * span_k) dt over mask panels."""
        # Non-singular part: M * sg + 2*(dev*t_hi + sh + off_c) * [0, 2*top1, 2*top2, 2*top3]
        shift_tot = dev_ * t_hi + sh_ + off_c
        non_sing = (c_arr[0] * M[0] * sg
                    + c_arr[1] * (M[1] * sg + 4.0 * shift_tot * top_k_123[0])
                    + c_arr[2] * (M[2] * sg + 4.0 * shift_tot * top_k_123[1])
                    + c_arr[3] * (M[3] * sg + 4.0 * shift_tot * top_k_123[2]))
        # Singular 1/sqrt(t) part in k=0: c_arr[0] * 2 * shift_tot * top_k_0_num / sqrt(t)
        sing_num = c_arr[0] * 2.0 * shift_tot * top_k_0_num
        return float(dt_p[mask] @ (q_arr[mask] * non_sing[mask]) + d_sqrt_t[mask] @ (q_arr[mask] * sing_num[mask]))

    # Symmetric graded y-grid (fine in Gaussian core |y| <= y_core, coarser in wings; y = 0 is a cell boundary!)
    y_max = 6000.0 * math.sqrt(n_int)
    y_core = min(3000.0 * math.sqrt(n_int), 0.75 * y_max)
    y_edges = np.concatenate((
        np.linspace(-y_max, -y_core, n_y_wing + 1)[:-1],
        np.linspace(-y_core, y_core, n_y_core + 1),
        np.linspace(y_core, y_max, n_y_wing + 1)[1:],
    ))
    y_lo_arr = y_edges[:-1]
    y_hi_arr = y_edges[1:]
    dy_arr = y_hi_arr - y_lo_arr
    abs_y_max_cell = np.maximum(np.abs(y_lo_arr), np.abs(y_hi_arr))

    x_z_lo, x_z_hi = float(ctx.x_grid[outer, 0]), float(ctx.x_grid[outer, 2])
    x_x_far = float(ctx.x_grid[1, 2])
    axes_w = [(2, dx)] + ([(0, dz)] if outer else [])
    slip_w = max(vx_strip, vx_in_m) + max(vz_strip, vz_in_m) + float(ctx.plates_v[0])
    drift_w_map = {}
    for axis_, _ in axes_w:
        x_w = (ctx.x_ends[1], ctx.x_ends[1] + far) if axis_ == 0 else ctx.x_ends
        drift_w_map[axis_] = float(np.mean([sp_i * 0.5 * (min(x_w) + max(x_w)) for sp_i in ctx.spins]))

    half_k_arr = np.array([abs(t) / 2.0 for t in ctx.tops_f])
    win = t_lo >= t0
    p0_enters = np.empty(n_p) if not outer else None
    meet = np.zeros((4, n_p))
    wall1_z = wall1_x = wall_new = 0.0
    # At rest both halves coincide. Integrate sqrt(N-t) - sqrt(max(t0-t, 0)) exactly.
    heat_rest = 0.0 if drift else ctx.diff_heat * (2.0 / 3.0) * math.sqrt(_D / math.pi) * (n_int**1.5 - t0**1.5)
    wall1_quad_err = 0.0

    for i in range(n_p):
        tl, th, dti = float(t_lo[i]), float(t_hi[i]), float(dt_p[i])
        k_i = int(k_idx[i])
        s0l, s0h = float(s0_lo[i]), float(s0_hi[i])
        s1l, s1h = float(s1_lo[i]), float(s1_hi[i])
        hk_i = float(half_k_arr[k_i])
        sg_i = float(sg[i])
        sh_max = dev_all * th + float(sh_all[i]) + float(off_c[i])

        if drift or (not outer and win[i]):
            ip_hi, in_hi = _p_u_half_integrals(s0l, s1h, drift)
            if drift:
                # The difference has fixed sign, so the widest interval bounds its magnitude.
                heat_rest += dti * (ctx.diff_heat * min(ip_hi, in_hi) + ctx.k_heat * abs(ip_hi - in_hi))
            if not outer and win[i]:
                p0_enters[i] = ip_hi + in_hi

        if tl == 0.0:
            # First tiny bin [0, t_1]: use exact L^1=1 normalization of g0/g_true and uniform ||pw||_inf!
            pw_inf = (_PHIC / (2.0 * math.pi)) * (math.sqrt(s1h) - math.sqrt(s0l))
            sig_hi = math.sqrt(2.0 * _D * th) * sg_i
            meet[0, i] = 1.0
            meet[1, i] = math.sqrt(2.0 / math.pi) * sig_hi + sh_max
            meet[2, i] = (sig_hi + sh_max) ** 2 + sig_hi**2
            meet[3, i] = 4.0 * (2.0 * math.sqrt(2.0 / math.pi) * sig_hi**3 + sh_max**3)
            wall1_quad_err += dti * hk_i * (dx + outer * dz) * pw_inf
            extra_int = allq['gam_max'] * (float(a_top[i]) + sh_max + math.sqrt(2.0 / math.pi) * sig_hi) + slip_w * (float(ga_all[i]) + float(L_all[i]) * (sh_max + math.sqrt(2.0 / math.pi) * sig_hi))
            for _, len_ in axes_w:
                wall_new += dti * len_ * (hk_i * (2.0 * pw_inf + 2.0 * pw_inf) + extra_int * pw_inf)
            continue

        # Exact analytical enclosure of |p_U| and p_w on [y_lo, y_hi] x [tl, th]
        pw_lo, pw_hi = _p_u_wall_enclose(y_lo_arr, y_hi_arr, s0l, s0h, s1l, s1h, drift, n_u=n_u)
        apw_hi = np.maximum(np.abs(pw_lo), np.abs(pw_hi))
        pw_inf = (_PHIC / (2.0 * math.pi)) * (math.sqrt(s1h) - math.sqrt(s0l))

        # Exact enclosure of g0 and stretched g on [y_lo, y_hi] x [tl, th]
        w0_lo, w0_hi = 4.0 * _D * tl, 4.0 * _D * th
        d0_min = np.maximum(0.0, np.maximum(y_lo_arr - a_max[i], a_min[i] - y_hi_arr))
        d0_max = np.maximum(np.abs(y_hi_arr - a_min[i]), np.abs(y_lo_arr - a_max[i]))
        g0_hi = np.exp(-(d0_min * d0_min) / w0_hi) / math.sqrt(math.pi * w0_lo)
        g0_lo = np.exp(-(d0_max * d0_max) / w0_lo) / math.sqrt(math.pi * w0_hi)

        d_min = np.maximum(d0_min - sh_max, 0.0)
        u_max = d0_max + sh_max
        g_env = (sg_i / math.sqrt(math.pi * w0_lo)) * np.exp(-(d_min * d_min) / (w0_hi * sg_i * sg_i))
        g_low = (1.0 / (sg_i * math.sqrt(math.pi * w0_hi))) * np.exp(-(u_max * u_max) * (sg_i * sg_i) / w0_lo)

        # Exact analytical |y| > y_max tail bounds
        r_tail_0 = max(y_max - max(abs(a_min[i]), abs(a_max[i])), 0.0)
        r_tail_g = max(r_tail_0 - sh_max, 0.0)
        t0_m = _gauss_tail_moments(r_tail_0, math.sqrt(2.0 * _D * th))
        tg_m = _gauss_tail_moments(r_tail_g, math.sqrt(2.0 * _D * th) * sg_i)

        if win[i]:
            pu_env = _p_u_abs_enclose(y_lo_arr, y_hi_arr, s1l, s1h, drift)
            for k_m in range(4):
                meet[k_m, i] = float((g_env * pu_env * (u_max**k_m) * dy_arr).sum()) + tg_m[k_m]

        g_diff_hi = np.maximum(g_env - g0_lo, np.maximum(g0_hi - g_low, 0.0))
        shift_w = float((g_diff_hi * apw_hi * dy_arr).sum()) + (tg_m[0] + t0_m[0]) * pw_inf
        extra_fac = allq['gam_max'] * abs_y_max_cell + slip_w * (float(ga_all[i]) + float(L_all[i]) * u_max)
        extra_tail = (allq['gam_max'] * (tg_m[1] + (max(abs(a_min[i]), abs(a_max[i])) + sh_max) * tg_m[0])
                      + slip_w * (float(ga_all[i]) * tg_m[0] + float(L_all[i]) * tg_m[1])) * pw_inf
        extra_w = float((extra_fac * g_env * apw_hi * dy_arr).sum()) + extra_tail

        for axis_, len_ in axes_w:
            dw = drift_w_map[axis_]
            pwd_lo, pwd_hi = _p_u_wall_enclose(y_lo_arr, y_hi_arr, s0l, s0h, s1l, s1h, dw, n_u=n_u)
            miss_hi = np.maximum(np.abs(pwd_hi - pw_lo), np.abs(pw_hi - pwd_lo))
            miss_w = float((g_env * miss_hi * dy_arr).sum()) + 2.0 * tg_m[0] * pw_inf
            wall_new += dti * len_ * (hk_i * (shift_w + miss_w) + extra_w)

        # Exact interval enclosure of wall1_z and wall1_x on [y_lo, y_hi] x [tl, th]
        half_k_signed = ctx.tops_f[k_i] / 2.0
        turn_lo = ctx.turns_f[k_i] + (ctx.turns_f[k_i + 1] - ctx.turns_f[k_i]) * (tl - k_i)
        turn_hi = ctx.turns_f[k_i] + (ctx.turns_f[k_i + 1] - ctx.turns_f[k_i]) * (th - k_i)
        tan_min, tan_max = min(math.tan(turn_lo), math.tan(turn_hi)), max(math.tan(turn_lo), math.tan(turn_hi))
        # Exact range of sgn_z(y, t) on [y_lo, y_hi] x [tan_min, tan_max] (monotone in y and tan!)
        def _sgn_z_at(y_v, tan_v):
            a_z, b_z = x_z_lo * tan_v, x_z_hi * tan_v
            if a_z > b_z:
                a_z, b_z = b_z, a_z
            return np.clip(2.0 * (y_v - a_z) / (b_z - a_z) - 1.0, -1.0, 1.0) if b_z > a_z else np.sign(y_v - a_z)
        sz_vals = (_sgn_z_at(y_lo_arr, tan_min), _sgn_z_at(y_lo_arr, tan_max),
                   _sgn_z_at(y_hi_arr, tan_min), _sgn_z_at(y_hi_arr, tan_max))
        sz_lo = np.minimum(np.minimum(sz_vals[0], sz_vals[1]), np.minimum(sz_vals[2], sz_vals[3]))
        sz_hi = np.maximum(np.maximum(sz_vals[0], sz_vals[1]), np.maximum(sz_vals[2], sz_vals[3]))

        # Interval product [g0_lo, g0_hi] * [sz_lo, sz_hi] * [pw_lo, pw_hi]
        # First [sz_lo, sz_hi] * [pw_lo, pw_hi]:
        sp_p1, sp_p2 = sz_lo * pw_lo, sz_lo * pw_hi
        sp_p3, sp_p4 = sz_hi * pw_lo, sz_hi * pw_hi
        sp_lo = np.minimum(np.minimum(sp_p1, sp_p2), np.minimum(sp_p3, sp_p4))
        sp_hi = np.maximum(np.maximum(sp_p1, sp_p2), np.maximum(sp_p3, sp_p4))
        # Multiply by non-negative [g0_lo, g0_hi]:
        iz_lo = float((np.where(sp_lo >= 0.0, g0_lo * sp_lo, g0_hi * sp_lo) * dy_arr).sum()) - t0_m[0] * pw_inf
        iz_hi = float((np.where(sp_hi >= 0.0, g0_hi * sp_hi, g0_lo * sp_hi) * dy_arr).sum()) + t0_m[0] * pw_inf
        wall1_z += dti * half_k_signed * 0.5 * (iz_lo + iz_hi)
        wall1_quad_err += dti * hk_i * dx * 0.5 * (iz_hi - iz_lo)

        if outer:
            y_cut_min, y_cut_max = min(x_x_far * tan_min, x_x_far * tan_max), max(x_x_far * tan_min, x_x_far * tan_max)
            sx_lo = np.where(y_lo_arr > y_cut_max, 1.0, -1.0)
            sx_hi = np.where(y_hi_arr < y_cut_min, -1.0, 1.0)
            xp_p1, xp_p2 = sx_lo * pw_lo, sx_lo * pw_hi
            xp_p3, xp_p4 = sx_hi * pw_lo, sx_hi * pw_hi
            xp_lo = np.minimum(np.minimum(xp_p1, xp_p2), np.minimum(xp_p3, xp_p4))
            xp_hi = np.maximum(np.maximum(xp_p1, xp_p2), np.maximum(xp_p3, xp_p4))
            ix_lo = float((np.where(xp_lo >= 0.0, g0_lo * xp_lo, g0_hi * xp_lo) * dy_arr).sum()) - t0_m[0] * pw_inf
            ix_hi = float((np.where(xp_hi >= 0.0, g0_hi * xp_hi, g0_lo * xp_hi) * dy_arr).sum()) + t0_m[0] * pw_inf
            wall1_x += dti * half_k_signed * 0.5 * (ix_lo + ix_hi)
            wall1_quad_err += dti * hk_i * dz * 0.5 * (ix_hi - ix_lo)

    wall1_j = float(HEAT_CAPACITY) * ctx.contrast * (dx * wall1_z + outer * dz * wall1_x)
    known_j = alone_base * known_int + wall1_j
    quad_err_j = float(HEAT_CAPACITY) * ctx.jump * wall1_quad_err + known_quad_err_j

    # Bound both the compulsory and the optional parts of the window.
    edges = _volterra_panels(l_win, n_int)
    pan_lo = _panel_index(edges, s1_lo)
    pan_hi = _panel_index(edges, s1_hi)

    def _pan_max(arr):
        """Exact max of panel-constant array `arr` over all Volterra panels intersecting [s1_lo[i], s1_hi[i]]."""
        return np.array([float(arr[int(pan_lo[i]):int(pan_hi[i]) + 1].max()) for i in range(n_p)])

    m0 = _m0_bar(edges, l_win, drift)
    m1 = _m1_bar(edges, l_win, drift)
    late = edges[:-1] >= l_win - 1e-9
    pre = ~win
    last_w = int(np.flatnonzero(~late)[-1]) if np.any(late) else len(m0) - 1

    def _const_solve(vx, vy, vz, m_bars, *, along_vx=None, along_vz=None):
        avx = vx if along_vx is None else along_vx
        avz = vz if along_vz is None else along_vz
        along_c = float(slope[0, 0] + slope[2, 2] + 6.0 * (avx / dx + avz / dz))
        ls = vy / _ROOT
        hs = (vx + vy + vz) / _ROOT
        sol = _solve_volterra(
            edges, m_bars,
            lambda d: np.full_like(d, ls),
            lambda d: np.full_like(d, along_c),
            lambda d: np.full_like(d, hs),
            lambda d: np.zeros_like(d),
        )
        if sol is None:
            raise Refused('rock is too fast for the Volterra panel bound')
        return sol

    qb0_strip, qb1_strip = _const_solve(vx_strip, vy_rel_strip, vz_strip, (m0, m1))
    qb0_collar = qb0_strip
    qb1_in = qb1_strip
    qb0_in = qb0_strip
    qb1_in_tile = qb1_strip
    if outer_share < 1.0:
        (qb0_collar,) = _const_solve(vx_in_m, vy_in_m, vz_in_m, (m0,))
        (qb1_in,) = _const_solve(vx_in_h, vy_in_h, vz_in_h, (m1,))
        if inner_share:
            qb0_in, qb1_in_tile = _const_solve(vx_dev, vy_dev, vz_dev, (m0, m1), along_vx=vx_strip, along_vz=vz_strip)

    q_in = _pan_max(np.minimum(qb0_in, qb0_strip))
    q_col = _pan_max(np.minimum(qb0_collar, qb0_strip))
    q_st = _pan_max(qb0_strip)

    moved_in = _int_spans(c_in, most_rel, sh_in, q_in, win)
    moved_col = _int_spans(c_all_win, dev_all, sh_all, q_col, win)
    moved_st = _int_spans(c_all_win, dev_all, sh_all, q_st, win)
    moved = inner_share * min(moved_in, moved_col) + seam_share * moved_col + outer_share * moved_st
    rest2 = float(dt_p[win] @ ((inner_share * c_in + (1.0 - inner_share) * c_all_win) * meet).sum(0)[win])

    if pre.any():
        p1_strip_L = float(qb1_strip[last_w] + m1[last_w])
        p1_tile_L = float(min(qb1_in_tile[last_w], qb1_strip[last_w]) + m1[last_w])
        p1_seam_L = float(min(qb1_in[last_w], qb1_strip[last_w]) + m1[last_w])
        d_sqrt_pre = 2.0 * (np.sqrt(np.maximum(t0 - t_lo[pre], 0.0)) - np.sqrt(np.maximum(t0 - t_hi[pre], 0.0)))
        # (c * top_k) split into 1/sqrt(t) part (k=0) and non-singular part (k=1,2,3)
        int_in_pre = float(d_sqrt_t[pre] @ (c_in[0, pre] * top_k_0_num[pre])
                           + dt_p[pre] @ (c_in[1:, pre] * top_k_123[:, pre]).sum(0))
        int_all_pre = float(d_sqrt_t[pre] @ (c_all[0, pre] * top_k_0_num[pre])
                            + dt_p[pre] @ (c_all[1:, pre] * top_k_123[:, pre]).sum(0)
                            + d_sqrt_pre @ (2.0 * _D * 2.0 * L_all[pre] * top_k_123[0, pre] / math.sqrt(4.0 * math.pi * _D)))
        moved += inner_share * p1_tile_L * int_in_pre + (seam_share * p1_seam_L + outer_share * p1_strip_L) * int_all_pre

    q1_strip_cap = np.where(late, np.minimum(qb1_strip, qb1_strip[last_w] + m1[last_w] + m1), qb1_strip) if pre.any() else qb1_strip
    q1_tile_cap = np.where(late, np.minimum(qb1_in_tile, qb1_in_tile[last_w] + m1[last_w] + m1), qb1_in_tile) if pre.any() else qb1_in_tile
    q1_s_p = _pan_max(q1_strip_cap)
    q1_t_p = _pan_max(np.minimum(q1_tile_cap, q1_strip_cap))
    h_in_dev = h_out_dev = 0.0
    for pw_k in powers:
        kelv_k = float(DURATION / HEAT_CAPACITY) * pw_k
        h_tile_k = 0.5 * (float(kelv_k[outer, 0, z_idx]) + float(kelv_k[outer, 1, z_idx]))
        h_in_dev = max(h_in_dev, 0.5 * abs(float(kelv_k[outer, 1, z_idx]) - float(kelv_k[outer, 0, z_idx])))
        h_out_dev = max(h_out_dev, float(np.abs(kelv_k - h_tile_k).max()), abs(h_tile_k))
    uneven_j = dx * dz * float(HEAT_CAPACITY) * heat_rest
    heated_j = dx * dz * float(HEAT_CAPACITY) * float(dt_p @ (inner_share * h_in_dev * q1_t_p + (1.0 - inner_share) * h_out_dev * q1_s_p))

    span_w = np.sqrt(4.0 * _D * t_hi / math.pi) + off_c + dev_all * t_hi + sh_all
    gw = allq['gam_max']
    lw = allq['lip_xz'] + gw
    gg = allq['gam_grad_max']
    wall_amp = half_k_arr[k_idx] + gw * (span_w * sg + a_top + sh_all) + slip_w * (ga_all + gg * t_hi * np.exp(lw * t_hi) * span_w * sg)
    frac_y_w = min(far / dy, 1.0)
    # ranges_w = 1 + (2*(off_c + dev_all*t + sh_all)/sqrt(4 pi D)) * (1/sqrt(t))
    ranges_w_sing_num = 2.0 * (off_c + dev_all * t_hi + sh_all) / math.sqrt(4.0 * math.pi * _D)

    t0_hex = float(t0).hex()

    def beside(axis, length):
        bkey = (t0_hex, int(axis), float(length).hex())
        best_t = ctx.wall_best_t_cache.get(bkey)
        if best_t is None:
            other = 2 - axis
            frac_n = min(far / (dx if axis == 0 else dz), 1.0)
            x_w = (ctx.x_ends[1], ctx.x_ends[1] + far) if axis == 0 else ctx.x_ends
            drift_w = drift_w_map[axis]
            wall_src_w = _precompute_wall_source(edges, l_win, drift_w)
            mw_grid_w = [(float(w), _m_wall_bar(wall_src_w, float(w))) for w in _W_GRID]
            v_abs_loc = np.zeros(3)
            vy_in_rel_loc = vy_out_rel = slope_other_loc = 0.0
            for k, sp_k in enumerate(ctx.speeds):
                for yh, y0, y1 in ((0, 1.0 - frac_y_w, 1.0), (1, 0.0, frac_y_w)):
                    if axis == 0:
                        sub = q2_subdivide_1d(q2_subdivide_1d(sp_k[1, yh, :], y0, y1, axis=-2), 1.0 - frac_n, 1.0, axis=-3)
                        slope_other_loc = max(slope_other_loc, 2.0 / dz * float(np.abs(np.diff(sub[:, 2, :, :, :], axis=-1)).max()))
                    else:
                        sub_z0 = q2_subdivide_1d(q2_subdivide_1d(sp_k[:, yh, 0], y0, y1, axis=-2), 0.0, frac_n, axis=-1)
                        sub_z1 = q2_subdivide_1d(q2_subdivide_1d(sp_k[:, yh, 1], y0, y1, axis=-2), 1.0 - frac_n, 1.0, axis=-1)
                        sub = np.concatenate((sub_z0, sub_z1), axis=0)
                        slope_other_loc = max(slope_other_loc, 2.0 / dx * float(np.abs(np.diff(sub[:, 0, :, :, :], axis=-3)).max()))
                    v_abs_loc = np.maximum(v_abs_loc, np.abs(np.moveaxis(sub, 1, 0)).reshape(3, -1).max(1))
                    vy_in_rel_loc = max(vy_in_rel_loc, float(np.abs(sub[:, 1] - drift_w).max()))
                vy_out_rel = max(vy_out_rel, max(abs(ctx.spins[k] * xv + sgn * abs(ctx.tops_f[k]) / 2.0 - drift_w)
                                                 for xv in x_w for sgn in (-1.0, 1.0)))
            fw = np.array([max(v_abs_loc[0], ctx.plates_v[0]), max(vy_in_rel_loc, vy_out_rel), max(v_abs_loc[2], ctx.plates_v[2])])
            along_w = float(slope_other_loc + 6.0 * fw[other] / length)
            rows = []
            for wf, mw in mw_grid_w:
                if mw is None:
                    continue
                sol = _solve_volterra(
                    edges, (mw,),
                    lambda d, wf=wf: (np.exp(np.minimum(_D * d / (wf * wf), 700.0)) * fw[1] + fw[axis]) / _ROOT,
                    lambda d, wf=wf: np.exp(np.minimum(_D * d / (wf * wf), 700.0)) * (fw[axis] * erf(np.sqrt(_D * d) / wf) / wf + along_w),
                    lambda d, wf=wf: (np.exp(np.minimum(_D * d / (wf * wf), 700.0)) * (fw[1] + fw[other]) + fw[axis]) / _ROOT,
                    lambda d, wf=wf: np.exp(np.minimum(_D * d / (wf * wf), 700.0)) * (fw[axis] * erf(np.sqrt(_D * d) / wf) / wf),
                )
                if sol is not None:
                    rows.append(_pan_max(wf * sol[0]))
            if not rows:
                raise Refused("rock is too fast for the wall panel bound")
            best_t = np.min(np.stack(rows, axis=0), axis=0)
            ctx.wall_best_t_cache[bkey] = best_t
        return float(dt_p @ (wall_amp * best_t) + d_sqrt_t @ (wall_amp * best_t * ranges_w_sing_num))

    # Exact closed-form wall1_corner_j = C * jump * outer * D * sum_k half_k * int_k^{k+1} (s1(t)-s0(t)) dt
    if outer:
        wc_int = 0.0
        for k in range(n_int):
            # On [k, k+1]: if k < t0, s1-s0 = n_int - t0 = l_win; else s1-s0 = n_int - t -> integral = n_int - k - 0.5
            wc_int += float(half_k_arr[k]) * (l_win if k < t0 else (n_int - k - 0.5))
        wall1_corner_j = float(HEAT_CAPACITY) * ctx.jump * _D * wc_int
    else:
        wall1_corner_j = 0.0
    wall2_z = float(HEAT_CAPACITY) * ctx.jump * dx * beside(2, dx)
    wall2_x = float(HEAT_CAPACITY) * ctx.jump * dz * beside(0, dz) if outer else 0.0
    wall2_new = float(HEAT_CAPACITY) * ctx.jump * wall_new
    wall2_j = wall2_z + wall2_x + wall2_new + wall1_corner_j

    if outer == 0:
        strips = ctx.some.inflow_strips
        vy_max_tot = ctx.some.relative_y
        # Per-strip stage-max BEFORE layer-cake attenuation
        eff_inflow = near_inflow_bound(strips, 0.0, vy_max_tot, _D * n_int)
        brought_near = eff_inflow * (ctx.base_jump + n_int * ctx.k_heat)
        (qb1_base,) = _const_solve(vx_base_loc, vy_base_loc, vz_dev if inner_share else vz_in_m, (m1,), along_vx=vx_strip, along_vz=vz_strip)
        base_edge = min(2.0 * far / dz, 1.0)
        qb1_b_p = _pan_max((1.0 - base_edge) * np.minimum(qb1_base, qb1_strip) + base_edge * qb1_strip)
        enters_j = brought_near * dz * float(HEAT_CAPACITY) * float(dt_p[win] @ (p0_enters[win] + qb1_b_p[win]))
        if pre.any():
            int_W = brought_near * (t0 + (vx_base_loc / _D) * (_BASE * math.sqrt(_D) * (2.0 / 3.0) * (t0**1.5) + 0.5 * vx_base_loc * t0 * t0))
            p1_base_L = float(m1[last_w] + (1.0 - base_edge) * min(qb1_base[last_w], qb1_strip[last_w]) + base_edge * qb1_strip[last_w])
            enters_j += float(HEAT_CAPACITY) * dz * p1_base_L * int_W
        ckey = (t0_hex, float(ring).hex())
        if ckey in ctx.corner_cache:
            corner_j = ctx.corner_cache[ckey]
        else:
            eff_corner = near_inflow_bound(strips, far, vy_max_tot, _D * n_int)
            brought_corner = eff_corner * (ctx.base_jump + n_int * ctx.k_heat)
            pad = far * slope.sum(1)[:, None]
            here = np.zeros(3)
            past = 0.0
            for k, sp_k in enumerate(ctx.speeds):
                near = np.stack([sp_k[0, 0, side, :, 0, 2, 2 * side] for side in (0, 1)], 1)
                low, high = near.min(1, keepdims=True) - pad, near.max(1, keepdims=True) + pad
                base_v, reach_v = ctx.spins[k] * ctx.x_grid[0, 0], abs(ctx.tops_f[k]) / 2.0 + abs(ctx.spins[k]) * far
                here = np.maximum(here, np.maximum(np.maximum(-low, high)[:, 0], [ctx.plates_v[0], 0.0, 0.0]))
                past = max(past, float((max(high[1, 0], base_v + reach_v) - min(low[1, 0], base_v - reach_v)) / 2.0))
            apart_loc_1 = _local_corner_apart(ctx.speeds, float(ctx.x_grid[0, 0]), dx, dy, dz, 2.0 * far, ctx.tops_f, ctx.turns_f, ring)
            apart_base = float(2.0 * ((apart_loc_1 + slope[1, 1] * ctx.some.lag) * n_int * ctx.some.contrast * _dense(ctx.some, 0.0)[0] + 2.0 * ctx.some.rest))
            t_edges_iv = t_edges[t_edges >= t0 - 1e-12]
            corner_j = float(HEAT_CAPACITY) * _corner_bound(here, past, apart_base, brought_corner, ctx.fast_all[0], t_edges_iv, float(np.linalg.norm(slope)))
            ctx.corner_cache[ckey] = corner_j
    else:
        enters_j = corner_j = 0.0

    scale_err = float(HEAT_CAPACITY) * ctx.jump * dx * dz
    rest2_j = scale_err * rest2
    moved_j = scale_err * moved
    spare_j = _SPARE * abs(alone_base) * (math.sqrt(n_int) - math.sqrt(t0))
    # Measured allowance for RK2 and transverse 3x3 sampling, separate from the time enclosure.
    quad_err_j += 1e-6 * abs(known_j)
    err_j = _ROUND * (rest_a + rough_a + rk2_clip_j + quad_err_j + rest2_j + moved_j + wall2_j + uneven_j + heated_j + enters_j + corner_j) + spare_j
    parts = dict(
        known_j=known_j, rest_a=rest_a, rough_a=rough_a, rk2_clip_j=rk2_clip_j, quad_err_j=quad_err_j,
        known_quad_err_j=known_quad_err_j, wall1_quad_err_j=float(HEAT_CAPACITY) * ctx.jump * wall1_quad_err,
        wall1_j=wall1_j, rest2_j=rest2_j, moved_j=moved_j, wall2_j=wall2_j,
        wall2_z=wall2_z, wall2_x=wall2_x, wall2_new=wall2_new, uneven_j=uneven_j, heated_j=heated_j,
        enters_j=enters_j, corner_j=corner_j, spare_j=spare_j, err_j=err_j,
    )
    return known_j, err_j, parts


def later_tile_terms(name, layer, stages, tops, turns, booked, faces, collar_index,
                     *, some=None, booked_total=None, stock_k=None):
    """Return ``{(name, 'tile', face): {'field': Term(interval_j, since_birth_j)}}`` for any interval ``N >= 1``.

    ``stages`` holds ``(s_0, ..., s_{N-1})`` (length ``layer['age'] + 1``), ``tops`` holds the ``N``
    interval closing speeds (m/interval), and ``turns`` holds the ``N + 1`` cumulative contact angles
    (rad) at ``t = 0, 1, ..., N``. ``booked`` holds ``I`` and ``dI`` for interval ``N`` alone.
    Optional ``booked_total`` supplies cumulative ``I`` and ``dI`` since birth for ``since_birth_j``.
    ``some`` is the whole-history object returned by ``contact_reach.first(layer, flows)``.
    ``stock_k`` is an optional non-negative upper bound (K) on how far any stock's rock can differ
    from any plate's birth temperature across intervals ``0..N-1``. When omitted, stocks are assumed
    to remain within the plates' birth temperature range (``abs(T_R - T_L)``). ``FixedTiles``
    (``I + dI``) traces ``endless`` with ``stop_at_wall=False`` and never samples ``BasalEntry``, so
    no GL sample-weight excess arises on ``booked``. Pass the same ``stock_k`` to both callers.
    """
    stages = tuple(stages)
    n_int = len(stages)
    if n_int != int(layer['age'])+1 or n_int < 1:
        raise Refused('stage history length must equal layer age + 1')
    tops_f = tuple(float(v) for v in tops)
    turns_f = tuple(float(v) for v in turns)
    if len(tops_f) != n_int:
        raise Refused('tops history length must equal stage count')
    if len(turns_f) != n_int+1:
        raise Refused('turns history length must equal stage count + 1')

    step = np.array(stages[-1].step, float)
    dx, _, _ = (float(v) for v in step)
    contrast = float(_q(layer['T_R'])-_q(layer['T_L']))
    ring = float(_q(layer['ring'][1]))
    x_grid = stages[-1].middle[0]+dx*np.array([[-1., -.5, 0.], [0., .5, 1.]])
    spins = tuple((turns_f[k+1]-turns_f[k])+tops_f[k]/(2*ring) for k in range(n_int))
    powers = tuple(st.power for st in stages)
    if some is None:
        flows = [(st, tops_f[k], turns_f[k+1]-turns_f[k]) for k, st in enumerate(stages)]
        some = first(layer, flows)

    speeds = some.speeds
    ctx = _make_context(
        speeds, step, x_grid, ring, contrast, tops_f, turns_f, spins, powers, some,
        stock_k=stock_k,
    )
    found = {}
    for face, (outer, z_idx, sign) in fixed_tiles(faces, collar_index).items():
        known_i, err_i, _ = _window_bound(
            n_int-1, n_int, outer, z_idx, speeds, step, x_grid, ring, contrast,
            tops_f, turns_f, spins, powers, some, ctx.dx, ctx.dy, ctx.dz, ctx=ctx,
        )
        iv_j = abs(sign*(booked['I'][face]+booked['dI'][face])+Q(known_i))+Q(err_i)
        if booked_total is not None:
            if n_int == 1:
                known_b, err_b = known_i, err_i
            else:
                known_b, err_b, _ = _window_bound(
                    0, n_int, outer, z_idx, speeds, step, x_grid, ring, contrast,
                    tops_f, turns_f, spins, powers, some, ctx.dx, ctx.dy, ctx.dz, ctx=ctx,
                )
            sb_j = abs(sign*(booked_total['I'][face]+booked_total['dI'][face])+Q(known_b))+Q(err_b)
        else:
            sb_j = None
        found[name, 'tile', face] = dict(field=Term(iv_j, sb_j))
    return found
