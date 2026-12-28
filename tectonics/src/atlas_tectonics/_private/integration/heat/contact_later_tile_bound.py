"""Moving-comparison bounds on heat through the collar's fixed Y=0 tiles for any interval N >= 1 (#138).

Reuses ``_BALL``, ``_SOURCE``, and ``_FAR`` from ``contact_tile_bound`` and whole-history
``first(layer, flows)`` from ``contact_reach`` without modifying ``contact_tile_bound.py``:

1. ``_q2_y_eval`` evaluates the non-negative per-half Q2 Bernstein basis matching ``_speeds``.
2. Whole-history ``some = first(layer, flows)`` and multi-interval heating
   ``brought_total = max_inflow * (base_jump + n_int * k_heat)`` drive ``_corner_bound`` (at ``t = N``
   for the trench/collar/heating part, valid on all of ``[t0, N]``) and ``enters_j``.
3. ``_time_grid`` splits at every integer stage boundary ``0, 1, ..., n_int`` so stage-dependent
   quantities never jump inside a quadrature panel.
4. ``_solve_volterra`` uses the exact diagonal change of variables
   ``dd / sqrt(d) = 2 * sqrt(h) * cos(ang) d(ang)`` for ``d = h * sin^2(ang)``.
5. Cell-centered ``y_g`` avoids sampling ``y = 0`` as a one-sided trace; ``_m0_bar``/``_m1_bar``
   exploit parabolic contraction for ``u > L = n_int - t0`` with an explicit Lipschitz
   ``y``-discretization pad; ``_half_erfc`` accepts array ``s`` (shared branch logic).
6. Stage reductions and whole-history ``some`` are hoisted once in ``later_tile_terms`` across
   all four tiles; when ``n_int == 1`` and ``booked_total`` is given, ``(known_i, err_i)`` is
   reused for ``(known_b, err_b)``.
"""
from fractions import Fraction as Q
import math
from types import SimpleNamespace

import numpy as np
from scipy.special import erf, erfc, erfcx

from atlas_tectonics.integration.heat.mimetic_heat import _q
from .contact_interior import fixed_tiles
from .contact_layer import DURATION, HEAT_CAPACITY, Refused
from .contact_reach import _BASE, _D, _ROUND, _speeds, first
from .contact_score import Term
from .contact_tile_bound import _BALL, _FAR, _SOURCE, _SPARE

_ROOT = math.sqrt(math.pi*_D)
_GL64_P, _GL64_W = np.polynomial.legendre.leggauss(64)
_GL16_P, _GL16_W = np.polynomial.legendre.leggauss(16)
_GAUSS3_R = np.sqrt([.6, 0., .6])*np.array([-1., 0., 1.])
_GAUSS3 = (1+_GAUSS3_R)/2
_WEIGHT3 = np.array([5., 8., 5.])/18
_SHAPE3 = np.stack(((1-_GAUSS3)**2, 2*_GAUSS3*(1-_GAUSS3), _GAUSS3**2))
_W_PQ = np.outer(_WEIGHT3, _WEIGHT3)
_W_GRID = np.linspace(300., 5000., 28)
_Z_ERFC_NEG = np.linspace(-8., 0., 161)[:-1]
_ERFC_NEG = 0.5*erfc(_Z_ERFC_NEG)
_A_ERFC = np.linspace(0., 25., 501)
_R_CAPS = (100., 200., 400., 600., 900., 1400.)
_PARTS = np.linspace(.1, .9, 9)
_TH_Q = (math.pi/4)*(_GL16_P+1)
_DTH_Q = (math.pi/4)*_GL16_W
_COS_Q, _SIN_Q = np.cos(_TH_Q), np.sin(_TH_Q)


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


def _p_u_wall(y, s0, s1, drift):
    """Wall-integrated kernel int_{s0}^{s1} sqrt(D*s/pi) * f_U(y, s) ds via 64-pt GL in sqrt(s)."""
    a, b = math.sqrt(max(float(s0), 0.)), math.sqrt(max(float(s1), 0.))
    y_arr = np.asarray(y, float)
    if b <= a:
        return np.zeros_like(y_arr)
    u = a+(b-a)*(_GL64_P+1)/2
    wu = (b-a)*_GL64_W/2
    s = np.maximum(u*u, 1e-300)
    arg = y_arr[..., None]+drift*s
    val = (arg/(2*s))*np.exp(-arg*arg/(4*_D*s))/np.sqrt(4*math.pi*_D*s)
    return (val*(np.sqrt(_D*s/math.pi)*2*u*wu)).sum(-1)


def _p_u_half_integrals(s0, s1, drift):
    """Exact upper bounds on int_{y>0} |p_U| dy and int_{y<0} |p_U| dy over s in [s0, s1]."""
    a, b = math.sqrt(max(float(s0), 0.)), math.sqrt(max(float(s1), 0.))
    if b <= a:
        return 0., 0.
    u = a+(b-a)*(_GL64_P+1)/2
    wu = (b-a)*_GL64_W/2
    s = np.maximum(u*u, 1e-300)
    k0 = np.sqrt(_D/(4*math.pi*s))
    ku = k0*np.exp(-drift*drift*s/(4*_D))
    wt = 2*u*wu
    i_pos = float(np.sum((ku+(2*(k0-ku) if drift < 0. else 0.))*wt))
    i_neg = float(np.sum((ku+(2*(k0-ku) if drift > 0. else 0.))*wt))
    return i_pos, i_neg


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


def _solve_volterra(edges, m_bars, link_sing, link_const, hom_sing, hom_const):
    """Strictly lower-triangular upper-Riemann panel bound for q <= A_link M + A_hom q.

    Each kernel is ``sing(d)/sqrt(d) + const(d)`` with non-negative, non-decreasing ``sing`` and
    ``const``. Returns a list of panel upper-envelope arrays matching ``m_bars``, or ``None`` if
    any diagonal step exceeds unity or overflows.
    """
    m = len(edges)-1
    u_lo, u_hi = edges[:-1], edges[1:]
    h = u_hi-u_lo
    d_max = u_hi[:, None]-u_lo[None, :]
    di_lo = np.maximum(u_lo[:, None]-u_lo[None, :], 0.)
    di_hi = np.maximum(u_lo[:, None]-u_hi[None, :], 0.)
    sing_int = 2.*(np.sqrt(di_lo)-np.sqrt(di_hi))
    tri = np.tril(np.ones((m, m), dtype=bool), k=-1)
    d_safe = np.where(tri, d_max, 0.)
    a_link = np.where(tri, link_sing(d_safe)*sing_int+link_const(d_safe)*h[None, :], 0.)
    a_hom = np.where(tri, hom_sing(d_safe)*sing_int+hom_const(d_safe)*h[None, :], 0.)

    # d = h * sin^2(ang) => dd / sqrt(d) = 2 * sqrt(h) * cos(ang) d(ang).
    ang = (math.pi/4)*(_GL16_P+1)
    sin_a, cos_a = np.sin(ang), np.cos(ang)
    w_a = (math.pi/4)*_GL16_W
    u_gl = np.sqrt(h)[:, None]*sin_a[None, :]
    d_gl = h[:, None]*(sin_a*sin_a)[None, :]
    du_gl = 2*np.sqrt(h)[:, None]*(w_a*cos_a)[None, :]
    c_link = np.sum((link_sing(d_gl)+link_const(d_gl)*u_gl)*du_gl, axis=1)
    c_hom = np.sum((hom_sing(d_gl)+hom_const(d_gl)*u_gl)*du_gl, axis=1)
    if (not np.all(np.isfinite(c_hom)) or not np.all(np.isfinite(a_hom))
            or not np.all(np.isfinite(c_link)) or not np.all(np.isfinite(a_link))
            or np.any(c_hom >= 1.)):
        return None
    out = []
    for mb in m_bars:
        link_bar = a_link@mb+c_link*mb
        qb = np.zeros(m)
        for i in range(m):
            qb[i] = (link_bar[i]+float(a_hom[i, :i]@qb[:i]))/(1.-float(c_hom[i]))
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
        out[j] = sum(_p_u_half_integrals(max(u_eval-l_win, 0.), u_eval, drift))*1.002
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


def _known_variable_v_3x3(v_pq_stages, t0, n_int):
    """Exact 3x3 Gauss-averaged int_{t0}^{N} exp(-a(x_p, z_q, t)^2 / (4 D t)) / (2 sqrt(t)) dt."""
    v_arr = np.asarray(v_pq_stages, float)
    cum = np.zeros((len(v_arr)+1, 3, 3))
    cum[1:] = np.cumsum(v_arr, axis=0)
    total = 0.
    for k in range(int(t0), n_int):
        ts, dts = _gl_sqrt(float(k), float(k+1), 24)
        a_t = cum[k][None, :, :]+v_arr[k][None, :, :]*(ts-k)[:, None, None]
        avg_exp = np.einsum('tpq,pq->t', np.exp(-a_t*a_t/(4*_D*ts[:, None, None])), _W_PQ)
        total += float(dts@(avg_exp/(2*np.sqrt(ts))))
    return total


def _known_variable_v(v_stages, t0, n_int):
    """Exact integral int_{t0}^{N} exp(-a(t)^2 / (4 D t)) / (2 sqrt(t)) dt for piecewise-constant V_k."""
    return _known_variable_v_3x3([np.full((3, 3), float(vk)) for vk in v_stages], t0, n_int)


def _q2_y_eval(y, dy, vals5):
    """Evaluate per-half Q2 Bernstein profile matching ``_speeds`` (non-negative weights)."""
    out = np.zeros_like(y, dtype=float)
    for mask, shift, v_sub in (((y >= -dy) & (y < 0.), dy, vals5[:3]),
                               ((y >= 0.) & (y <= dy), 0., vals5[2:])):
        if mask.any():
            s_val = (y[mask]+shift)/dy
            om = 1.-s_val
            out[mask] = om*om*v_sub[0]+2.*s_val*om*v_sub[1]+s_val*s_val*v_sub[2]
    return out


def _tile_y_profile(speeds_k, outer, z_idx):
    """3x3 Gauss y-speeds on the tile, tile mean, Gauss-averaged y-nodes, and Bernstein deviation."""
    seam = speeds_k[outer, 0, z_idx, 1, :, 2, :]
    v_pq = np.einsum('ij,ip,jq->pq', seam, _SHAPE3, _SHAPE3)
    v0 = float(np.sum(v_pq*_W_PQ))
    vals, errs = [], []
    for yh, iy in ((0, 0), (0, 1), (0, 2), (1, 1), (1, 2)):
        face = speeds_k[outer, yh, z_idx, 1, :, iy, :]
        mean_y = float(np.einsum('ij,ip,jq->pq', face, _SHAPE3, _SHAPE3)@_WEIGHT3@_WEIGHT3)
        vals.append(mean_y)
        errs.append(float(np.abs((face-seam)-(mean_y-v0)).max()))
    return v0, v_pq, np.array(vals), np.array(errs)


def _wall_strip_speeds(speeds_k, plates_v, spin, x_ends, half, drift, far, slope_k, axis):
    """Upper bound on |v - (0, drift, 0)| within ``far`` of BOTH the outer wall (axis) and y = 0."""
    seam_all = speeds_k[:, 0, :, :, :, 2, :]
    if axis == 0:
        v_wall = seam_all[1, :, :, 2, :]
    else:
        v_wall = np.stack((seam_all[:, 0, :, :, 0], seam_all[:, 1, :, :, 2]), axis=1)
    pad_y = far*slope_k[:, 1]
    pad_n = far*slope_k[:, axis]
    v_abs = np.abs(np.moveaxis(v_wall, -2, 0)).reshape(3, -1).max(1)+pad_y+pad_n
    vy_w = v_wall[..., 1, :].ravel()
    vy_in_rel = float(np.abs(vy_w-drift).max()+pad_y[1]+pad_n[1])
    vy_out_rel = max(abs(spin*xv+sgn*half-drift) for xv in x_ends for sgn in (-1., 1.))
    return np.array([max(v_abs[0], plates_v[0]), max(vy_in_rel, vy_out_rel), max(v_abs[2], plates_v[2])])


def _corner_bound(here, past, apart_base, brought_total, fast_x, t_pts, dt_pts):
    """Rigorous tightened lower-tile hole-corner bound (J / C) using product erfc and adaptive r(d)."""
    total = 0.
    for t, dt in zip(t_pts, dt_pts, strict=True):
        w = math.sqrt(4*_D*t)
        sxt, szt = t*here[0], t*here[2]
        mvt = t*math.hypot(here[0], past, here[2])
        apart_t = apart_base+2*brought_total/_D*(_BASE*math.sqrt(_D*t)+fast_x*t)
        reach = 6*w+max(sxt, szt)
        d_edges = np.r_[0., np.geomspace(1., reach, 80)]
        d_lo, d_hi = d_edges[:-1], d_edges[1:]
        dd = np.diff(d_edges)
        best = math.inf
        for rc in _R_CAPS:
            r_hi = np.minimum(d_hi, rc)
            r_lo = np.maximum(np.minimum(d_lo, rc), 1e-12)
            for pt in _PARTS:
                back = 1-_SOURCE*pt*mvt*r_hi/(_D*t*(1-pt))
                if np.any(back <= 0):
                    continue
                coeff = _BALL/(pt*back)
                val0 = float(coeff[0]*dd[0]*(math.pi/2))
                xm = np.maximum(d_lo[1:, None]*_COS_Q[None, :]-r_hi[1:, None]-sxt, 0.)
                zm = np.maximum(d_lo[1:, None]*_SIN_Q[None, :]-r_hi[1:, None]-szt, 0.)
                prob = erfc(xm/w)*erfc(zm/w)
                val = val0+float(((coeff[1:]*d_hi[1:]/r_lo[1:]*dd[1:])[:, None]*prob*_DTH_Q[None, :]).sum())
                if val < best:
                    best = val
        total += _D*apart_t*dt*best
    return total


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
    max_inflow = 0.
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
        tilt = max(tilt, math.hypot(sk[1, 0], sk[1, 2])+abs(spin_k))
        spread = max(spread, float(sk[1, 1]))
        kelvin_k = float(DURATION/HEAT_CAPACITY)*powers[k]
        k_heat = max(k_heat, float(np.abs(kelvin_k).max()))
        diff_heat = max(diff_heat, float(np.abs(kelvin_k[:, 1]-kelvin_k[:, 0]).max()))
        max_inflow = max(max_inflow, max(float(sp[0, :, :, 0, 0].max()), 0.))
    # Multi-interval heating matches some.contrast (or stock_k when larger) + some.power.
    base_jump = jump if stock_k is None else max(jump, float(stock_k))
    brought_total = max_inflow*(base_jump+n_int*k_heat)
    return SimpleNamespace(
        n_int=n_int, dx=dx, dy=dy, dz=dz, x_grid=x_grid, x_ends=(float(x_grid[0, 0]), float(x_grid[1, 2])),
        contrast=contrast, jump=jump, tops_f=tops_f, turns_f=turns_f, spins=spins, speeds=speeds,
        slope=slope, plates_v=plates_v, fast_all=fast_all, half_max=half_max, most_v=most_v,
        gap=gap, tilt=tilt, spread=spread, k_heat=k_heat, diff_heat=diff_heat,
        brought_total=brought_total, some=some, far=_FAR*math.sqrt(n_int),
    )


def _window_bound(t0, n_int, outer, z_idx, speeds, steps, x_grid, ring, contrast,
                  tops_f, turns_f, spins, powers, some, dx, dy, dz, *, ctx=None, stock_k=None):
    """Compute (known_j, err_j, breakdown_dict) for one tile over window [t0, n_int]."""
    if ctx is None:
        ctx = _make_context(
            speeds, steps, x_grid, ring, contrast, tops_f, turns_f, spins, powers, some,
            stock_k=stock_k,
        )
    ts, dts = _time_grid(n_int)
    s1 = n_int-ts
    s0 = np.maximum(t0-ts, 0.)
    l_win = float(n_int-t0)
    far = ctx.far
    slope = ctx.slope
    dx, dy, dz = ctx.dx, ctx.dy, ctx.dz

    v_stages, v_pq_stages, y_shear_stages, y_err_stages = [], [], [], []
    for sp in ctx.speeds:
        v0, v_pq, yvals, yerrs = _tile_y_profile(sp, outer, z_idx)
        v_stages.append(v0)
        v_pq_stages.append(v_pq)
        y_shear_stages.append(yvals-v0)
        y_err_stages.append(yerrs)

    cum_v = np.zeros(n_int+1)
    for k, vk in enumerate(v_stages):
        cum_v[k+1] = cum_v[k]+vk
    k_idx = np.minimum(ts.astype(int), n_int-1)
    a_ts = cum_v[k_idx]+np.asarray(v_stages)[k_idx]*(ts-k_idx)

    # Constant mean y-drift U over [0, n_int] keeps flat-base mirror symmetry identically.
    drift = float(cum_v[-1]/n_int)
    vy_rel_strip = 0.
    vx_strip, vz_strip = float(ctx.plates_v[0]), float(ctx.plates_v[2])
    vy_in_m = vx_in_m = vz_in_m = 0.
    vy_in_h = vx_in_h = vz_in_h = 0.
    most_rel = 0.
    for k, sp in enumerate(ctx.speeds):
        seam_all = sp[:, 0, :, :, :, 2, :]
        vy_plate_rel = max(abs(ctx.spins[k]*xv+sgn*abs(ctx.tops_f[k])/2-drift)
                           for xv in ctx.x_ends for sgn in (-1., 1.))
        seam_vy_rel = float(np.abs(seam_all[:, :, 1, :, :]-drift).max())
        seam_vx = float(np.abs(seam_all[:, :, 0, :, :]).max())
        seam_vz = float(np.abs(seam_all[:, :, 2, :, :]).max())
        vy_rel_strip = max(vy_rel_strip, seam_vy_rel+far*slope[1, 1], vy_plate_rel)
        vx_strip = max(vx_strip, seam_vx+far*slope[0, 1])
        vz_strip = max(vz_strip, seam_vz+far*slope[2, 1])
        # Piece A (interior > far from outer walls, no plates ±TOP/2): |y| <= 2*far for moved.
        vy_in_m = max(vy_in_m, seam_vy_rel+2*far*slope[1, 1])
        vx_in_m = max(vx_in_m, seam_vx+2*far*slope[0, 1])
        vz_in_m = max(vz_in_m, seam_vz+2*far*slope[2, 1])
        # Piece A for heated_j: whole-collar |y| <= dy across all 4 tiles, no plates ±TOP/2.
        vy_in_h = max(vy_in_h, float(np.abs(sp[:, :, :, 1, :, :, :]-drift).max()))
        vx_in_h = max(vx_in_h, float(np.abs(sp[:, :, :, 0, :, :, :]).max()))
        vz_in_h = max(vz_in_h, float(np.abs(sp[:, :, :, 2, :, :, :]).max()))
        most_rel = max(most_rel, float(np.abs(sp[outer, 0, z_idx, 1, :, 2, :]-drift).max()))
    k_u = float((vx_strip+vy_rel_strip+vz_strip)/_ROOT)

    # Known half-space heat evaluated on the tile's 3x3 Gauss points (x_p, z_q).
    alone_base = float(HEAT_CAPACITY)*ctx.contrast*_ROOT/math.pi*dx*dz
    known_j = alone_base*_known_variable_v_3x3(v_pq_stages, t0, n_int)
    span_t2 = float(n_int**2-t0**2)
    rest_a = abs(alone_base)*span_t2*ctx.most_v*ctx.tilt*_ROOT/(12*_D)
    length_tile = dx+outer*dz
    rough_a = abs(alone_base)*span_t2*ctx.most_v*ctx.gap*length_tile*math.sqrt(_D/math.pi)/(8*_D*dx*dz)

    x_z_lo, x_z_hi = float(ctx.x_grid[outer, 0]), float(ctx.x_grid[outer, 2])
    x_x_far = float(ctx.x_grid[1, 2])

    # Cell-centered y_g avoids sampling y = 0 directly as a one-sided trace.
    y_max = 6000.*math.sqrt(n_int)
    dy_g = 2*y_max/2400
    y_g = np.linspace(-y_max+dy_g/2, y_max-dy_g/2, 2400)
    meet_u = np.empty(len(ts))
    meet_u_y = np.empty(len(ts))
    first_shear_int = 0.
    edge_shear_err = 0.
    wall1_z = 0.
    wall1_x = 0.
    heat_rest = 0.
    for i in range(len(ts)):
        t_i = float(ts[i])
        k_i = int(k_idx[i])
        a_i = float(a_ts[i])
        pu = _p_u(y_g, s0[i], s1[i], drift)
        pw = _p_u_wall(y_g, s0[i], s1[i], drift)
        apu = np.abs(pu)
        g = np.exp(-(y_g-a_i)**2/(4*_D*t_i))/math.sqrt(4*math.pi*_D*t_i)
        meet_u[i] = float(np.sum(g*apu)*dy_g)
        meet_u_y[i] = float(np.sum(g*np.abs(y_g-a_i)*apu)*dy_g)
        vy_res = _q2_y_eval(y_g, dy, y_shear_stages[k_i])
        vy_err = _q2_y_eval(y_g, dy, y_err_stages[k_i])
        first_shear_int += float(dts[i])*float(np.sum(-g*vy_res*pu)*dy_g)
        edge_shear_err += float(dts[i])*float(np.sum(g*vy_err*apu)*dy_g)

        half_k_signed = ctx.tops_f[k_i]/2
        turn_i = ctx.turns_f[k_i]+(ctx.turns_f[k_i+1]-ctx.turns_f[k_i])*(t_i-k_i)
        tan_i = math.tan(turn_i)
        y_lo, y_hi = x_z_lo*tan_i, x_z_hi*tan_i
        if y_lo > y_hi:
            y_lo, y_hi = y_hi, y_lo
        sgn_z = np.clip(2*(y_g-y_lo)/(y_hi-y_lo)-1., -1., 1.) if y_hi > y_lo else np.sign(y_g-y_lo)
        wall1_z += float(dts[i])*half_k_signed*float(np.sum(g*sgn_z*pw)*dy_g)
        if outer:
            wall1_x += float(dts[i])*half_k_signed*float(np.sum(g*np.sign(y_g-x_x_far*tan_i)*pw)*dy_g)

        int_pos, int_neg = _p_u_half_integrals(s0[i], s1[i], drift)
        heat_rest += float(dts[i])*(ctx.diff_heat*min(int_pos, int_neg)+ctx.k_heat*abs(int_pos-int_neg))

    wall1_j = float(HEAT_CAPACITY)*ctx.contrast*(dx*wall1_z+outer*dz*wall1_x)
    known_j += float(HEAT_CAPACITY)*ctx.contrast*dx*dz*first_shear_int+wall1_j

    # Full backward-time Volterra recursion over u in [0, n_int] (including u in [L, n_int]).
    edges = _volterra_panels(l_win, n_int)
    pan = _panel_index(edges, s1)
    m0 = _m0_bar(edges, l_win, drift)
    m1 = _m1_bar(edges, l_win, drift)

    def _const_solve(vx, vy, vz, m_bars):
        along_c = float(slope[0, 0]+slope[2, 2]+6*(vx/dx+vz/dz))
        ls = vy/_ROOT
        hs = (vx+vy+vz)/_ROOT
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
    strip_share = min(far*length_tile/(dx*dz), 1.)
    inner_share = 1.-strip_share
    if inner_share > 0.:
        (qb0_in,) = _const_solve(vx_in_m, vy_in_m, vz_in_m, (m0,))
        (qb1_in,) = _const_solve(vx_in_h, vy_in_h, vz_in_h, (m1,))
        q_u = inner_share*np.minimum(qb0_in[pan], qb0_strip[pan])+strip_share*qb0_strip[pan]
        q_u_heat = inner_share*np.minimum(qb1_in[pan], qb1_strip[pan])+strip_share*qb1_strip[pan]
    else:
        q_u = qb0_strip[pan]
        q_u_heat = qb1_strip[pan]

    slip = (vx_strip+vz_strip)*(ctx.tilt*ts+ctx.gap*np.sqrt(ts)/_ROOT)
    bent = ctx.tilt*ctx.tilt*ts+ctx.gap*ctx.gap/(_ROOT*_ROOT)
    off_rel = np.abs(a_ts-drift*ts)+most_rel*ts
    rest2 = float(dts@(slip*meet_u+bent*meet_u_y))+edge_shear_err
    ranges = 1+2*off_rel/np.sqrt(4*math.pi*_D*ts)
    span = np.sqrt(4*_D*ts/math.pi)+off_rel
    moved = float(dts@(q_u*((slip+ctx.spread*off_rel)*ranges+(ctx.spread+bent)*span)))

    uneven_j = dx*dz*float(HEAT_CAPACITY)*heat_rest
    heated_j = dx*dz*float(HEAT_CAPACITY)*ctx.k_heat*float(dts@q_u_heat)

    wall_src = _precompute_wall_source(edges, l_win, drift)
    mw_grid = [(float(w), _m_wall_bar(wall_src, float(w))) for w in _W_GRID]

    def beside(axis, length):
        fw = np.zeros(3)
        for k, sp in enumerate(ctx.speeds):
            fw = np.maximum(fw, _wall_strip_speeds(
                sp, ctx.plates_v, ctx.spins[k], ctx.x_ends, abs(ctx.tops_f[k])/2, drift, far, slope, axis,
            ))
        other = 2-axis
        along_w = float(slope[other, other]+6*ctx.fast_all[other]/length)
        rows = []
        for wf, mw in mw_grid:
            if mw is None:
                continue
            sol = _solve_volterra(
                edges, (mw,),
                lambda d, wf=wf: (np.exp(np.minimum(_D*d/(wf*wf), 700.))*fw[1]+fw[axis])/_ROOT,
                lambda d, wf=wf: np.exp(np.minimum(_D*d/(wf*wf), 700.))*(fw[axis]*erf(np.sqrt(_D*d)/wf)/wf+along_w),
                lambda d, wf=wf: (np.exp(np.minimum(_D*d/(wf*wf), 700.))*(fw[1]+fw[other])+fw[axis])/_ROOT,
                lambda d, wf=wf: np.exp(np.minimum(_D*d/(wf*wf), 700.))*(fw[axis]*erf(np.sqrt(_D*d)/wf)/wf),
            )
            if sol is not None:
                rows.append(wf*sol[0][pan])
        if not rows:
            raise Refused('wall Volterra bound diverged')
        best_t = np.min(np.stack(rows, axis=0), axis=0)
        return ctx.half_max*float(dts@(best_t*ranges))

    wall1_corner_j = (float(HEAT_CAPACITY)*ctx.jump*outer*ctx.half_max*_D*float(dts@(s1-s0))
                      if outer else 0.)
    wall2_j = float(HEAT_CAPACITY)*ctx.jump*(dx*beside(2, dx)+outer*dz*beside(0, dz))+wall1_corner_j

    if outer == 0:
        # enters_j has no separate p_0 term, so charge p_0 + q with multi-interval brought_total.
        p0_enters = np.array([sum(_p_u_half_integrals(float(s0[i]), float(s1[i]), drift)) for i in range(len(ts))])
        enters_j = ctx.brought_total*dz*float(HEAT_CAPACITY)*float(dts@(p0_enters+qb1_strip[pan]))
        pad = far*slope.sum(1)[:, None]
        here = np.zeros(3)
        past = 0.
        for k, sp in enumerate(ctx.speeds):
            near = np.stack([sp[0, 0, side, :, 0, 2, 2*side] for side in (0, 1)], 1)
            low, high = near.min(1, keepdims=True)-pad, near.max(1, keepdims=True)+pad
            base_v, reach_v = ctx.spins[k]*ctx.x_grid[0, 0], abs(ctx.tops_f[k])/2+abs(ctx.spins[k])*far
            here = np.maximum(here, np.maximum(np.maximum(-low, high)[:, 0], [ctx.plates_v[0], 0., 0.]))
            past = max(past, float((max(high[1, 0], base_v+reach_v)-min(low[1, 0], base_v-reach_v))/2))
        # Whole-history some (from contact_reach.first) bounds the trench/collar/heating part at t = N.
        apart_base = float(4*(ctx.some.apart*ctx.some.steep+ctx.some.rest))
        ts_iv, dts_iv = _gl_sqrt(float(t0), float(n_int), 24)
        corner_j = float(HEAT_CAPACITY)*_corner_bound(
            here, past, apart_base, ctx.brought_total, ctx.fast_all[0], ts_iv, dts_iv,
        )
    else:
        enters_j = 0.
        corner_j = 0.

    scale_err = float(HEAT_CAPACITY)*ctx.jump*dx*dz
    rest2_j = scale_err*rest2
    moved_j = scale_err*moved
    spare_j = _SPARE*abs(alone_base)*(math.sqrt(n_int)-math.sqrt(t0))
    err_j = _ROUND*(rest_a+rough_a+rest2_j+moved_j+wall2_j+uneven_j+heated_j+enters_j+corner_j)+spare_j
    parts = dict(
        known_j=known_j, rest_a=rest_a, rough_a=rough_a, wall1_j=wall1_j,
        rest2_j=rest2_j, moved_j=moved_j, wall2_j=wall2_j, uneven_j=uneven_j,
        heated_j=heated_j, enters_j=enters_j, corner_j=corner_j, spare_j=spare_j,
        err_j=err_j, drift=drift, k_u=k_u,
    )
    return known_j, err_j, parts


def later_tile_terms(name, layer, stages, tops, turns, booked, faces, collar_index,
                     *, some=None, booked_total=None, stock_k=None):
    """Return ``{(name, 'tile', face): {'field': Term(interval_j, since_birth_j)}}`` for any interval ``N >= 1``.

    ``stages`` holds ``(s_0, ..., s_{N-1})`` (length ``layer['age'] + 1``), ``tops`` holds the ``N``
    interval closing speeds (m/interval), and ``turns`` holds the ``N + 1`` cumulative contact angles
    (rad) at ``t = 0, 1, ..., N``. ``booked`` holds ``I`` and ``dI`` for interval ``N`` alone; optional
    ``booked_total`` supplies cumulative ``I`` and ``dI`` since birth for ``since_birth_j``.
    ``some`` is the whole-history object returned by ``contact_reach.first(layer, flows)``.
    ``stock_k`` is an optional non-negative upper bound (K) on how far any stock's rock can differ
    from any plate's birth temperature across intervals ``0..N-1``; when ``None``, all stocks are
    assumed to remain within the plates' birth temperature range (``abs(T_R - T_L)``). ``FixedTiles``
    (``I + dI``) traces ``endless`` with ``stop_at_wall=False`` and never samples ``BasalEntry``, so
    no GL sample-weight excess arises on ``booked``. Tiles use only stock-independent fields of
    ``first()``. When sharing its result with cells, pass the same ``stock_k`` to ``first()`` for them.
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

    speeds = tuple(_speeds(st) for st in stages)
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
