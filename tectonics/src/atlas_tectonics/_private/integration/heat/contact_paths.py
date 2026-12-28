"""First-interval characteristics of the issued, continuous Q2 collar (#138)."""
from typing import NamedTuple

import numpy as np

from atlas_tectonics.regional.execution3d import _cancel
from .contact_interior import _ROCK_BATCH, _q2
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused


class Paths(NamedTuple):
    point: np.ndarray
    inverse: np.ndarray
    clock: np.ndarray
    heating: np.ndarray
    wall: np.ndarray
    fraction: np.ndarray

    @property
    def gradient(self):
        return self.inverse[..., 1, :]


def _segment(interior, start, width):
    """Midpoint trajectory p(r) = start + r*(a + r*b), r in [0,1].

    Cut at the first internal plane or wall. The internal Q2 velocity is
    continuous but its derivative and funded heating can jump.
    """
    centre, reach = interior.middle, interior.step*(1+interior.past)
    offset = start-centre
    dt = width[:, None]*float(DURATION)
    a = -dt*interior.rock(*start.T, 0.)
    probe = start+.5*a
    # An Euler predictor can already be outside. Use the nearest wall
    # velocity for the trial parabola only. Integrate only up to the hit.
    beyond = abs(probe-centre) > reach
    if beyond.any():
        np.clip(probe, centre-reach, centre+reach, out=probe)
    # On departure the normal direction selects the trace even when
    # the midpoint rounds back onto the plane. Keep its Q2 coordinate.
    seam = offset == 0
    lower = seam & (a < 0)
    u, jac, power = interior.sample(*probe.T, lower=lower.T)
    b = -dt*u-a
    trial = start+(a+b)
    end = trial-centre

    # A reversal can conceal a double crossing or a wall excursion.
    turns = a*(a+2*b) < 0
    if turns.any():
        extremum = offset[turns]-.25*a[turns]**2/b[turns]
        if (np.any(extremum*offset[turns] <= 0) or
                np.any(np.abs(extremum) > np.broadcast_to(reach, start.shape)[turns])):
            raise Refused('unresolved turning path at a collar plane')

    # A zero normal speed on a seam gives no outgoing side. A stationary
    # label is unambiguous only when the two incident traces agree.
    tangent = seam & (a == 0)
    if tangent.any():
        for axis in np.flatnonzero(tangent.any(axis=0)):
            rows = tangent[:, axis]
            opposite = lower[rows]
            opposite[:, axis] = True
            _, other, q = interior.sample(*probe[rows].T, lower=opposite.T)
            if np.any(b[rows, axis] != 0) or np.any(q != power[rows]):
                raise Refused('unresolved tangent trace on a collar seam')
            if np.any(other != jac[rows]):
                # Only the normal column uses distinct nodes; accept numerical agreement within
                # 8*eps of contributing physical derivative terms (16*eps/step on _q2 weights,
                # not analytic continuity). Zero-weight nodes contribute 0.
                tol = np.zeros_like(other)
                for side in (lower[rows], opposite):
                    high = (probe[rows] > centre) | ((probe[rows] == centre) & ~side)
                    parts = [np.abs(_q2(v)[int(k == axis)]) for k, v in enumerate(
                        (2*((probe[rows]-centre)/interior.step)+np.where(high, -1., 1.)).T)]
                    size = np.einsum('npijk,ni,nj,nk->np',
                                     np.abs(interior.nodes[tuple(high.T.astype(np.intp))]), *parts)
                    np.maximum(tol[..., axis], 16*np.finfo(float).eps*size/interior.step[axis],
                               out=tol[..., axis])
                if np.any(~(np.abs(other-jac[rows]) <= tol)):
                    raise Refused('unresolved tangent trace on a collar seam')

    crossing = ~seam & (offset*end <= 0)
    # The Euler probe is not the path itself. Decline if it landed in
    # another chart without a resolved crossing, or rounded onto a seam.
    if np.any(((probe-centre)*offset <= 0) & ~seam & ~crossing):
        raise Refused('ambiguous midpoint chart on a collar path')
    # A reverse departure from an exact wall hits at time zero, even
    # when the entire displacement rounds away in world coordinates.
    leaving = (abs(offset) == reach) & (offset*a > 0)
    wall = leaving | (~crossing & ((abs(end) > reach) |
                                   ((abs(end) == reach) & (abs(offset) < reach))))
    if np.any(beyond & ~(wall | crossing)):
        raise Refused('unresolved midpoint outside the collar')
    event = crossing | wall
    if not event.any():
        return trial, width, jac, power, None

    # Root with the sign of the incoming normal velocity, rationalised
    # to keep the small root of a nearly linear displacement.
    plane = np.where(wall, np.copysign(reach, end), 0.)
    event &= ~leaving
    d, v, c = offset[event]-plane[event], a[event], b[event]
    disc = v*v-4*d*c
    if np.any(disc <= 0):
        raise Refused('unresolved grazing path on a collar seam')
    hit = np.full_like(start, np.inf)
    hit[leaving] = 0.
    root = np.copysign(np.sqrt(disc), np.where(d == 0, -v, d))
    incoming = d*v <= 0
    times = np.empty_like(d)
    times[incoming] = -2*d[incoming]/(v[incoming]-root[incoming])
    times[~incoming] = (-v[~incoming]-root[~incoming])/(2*c[~incoming])
    hit[event] = np.where(end[event] == plane[event], 1., np.minimum(times, 1.))
    r = np.minimum(1., hit.min(axis=1, keepdims=True))
    point = start+r*(a+r*b)
    np.copyto(point, centre+plane, where=hit == r)
    reached = wall & (hit == r)
    if np.any(reached.sum(axis=1) > 1):
        raise Refused('simultaneous collar wall entries')
    side = (reached*np.sign(plane)) @ np.arange(1, 4)
    if np.any(np.abs(point-centre) > reach):
        raise Refused('backward path leaves the collar')
    cut = (r[:, 0] > 0) & ((r[:, 0] < 1) | beyond.any(axis=1) |
                          (crossing & ((probe-centre)*offset <= 0)).any(axis=1))
    if cut.any():
        half = .5*r[cut]
        middle = start[cut]+half*(a[cut]+half*b[cut])
        if np.any((middle == centre) & ~seam[cut]):
            raise Refused('unresolved short crossing on a collar seam')
        _, jac[cut], power[cut] = interior.sample(*middle.T, lower=lower[cut].T)
    return point, width*r[:, 0], jac, power, side


def _batch(interior, point, f, steps, cancel, wall, fraction, stop_at_wall,
           *, inverse, gram, heating, stage_idx=0):
    n = len(point)
    eye = np.eye(3)
    if f == 0:
        if np.any(np.abs(point-interior.middle) > interior.step*(1+interior.past)):
            raise Refused('birth label outside the collar')
        return

    active = slice(None)
    for remaining in range(steps-1, -1, -1):
        rows = active
        left = np.full(n if isinstance(rows, slice) else len(rows), f/steps)
        # A monotone passage can visit at most four charts in this box.
        for _piece in range(4):
            _cancel(cancel)
            stop, used, jac, q, side = _segment(interior, point[rows], left)
            point[rows] = stop
            heating[rows] += used*(float(DURATION)/float(HEAT_CAPACITY))*q

            # In reverse time G' = I - A G - G Aᵀ (A = grad u).
            # Each earlier segment transports all later noise into its
            # own coordinates. At birth G_YY integrates |grad Y_birth|².
            # Freeze A at the segment midpoint and use a second order
            # exponential and Simpson quadrature (exact for simple shear).
            z = -used[:, None, None]*float(DURATION)*jac
            square = z @ z
            step = eye+z+.5*square
            half = eye+.5*z+.125*square
            inverse[rows] = step @ inverse[rows]
            transpose = step.swapaxes(1, 2)
            local = eye+4*(half @ half.swapaxes(1, 2))+step @ transpose
            gram[rows] = (step @ gram[rows] @ transpose +
                          (used[:, None, None]/6)*local)

            more = used < left
            if side is not None:
                # A wall reached exactly at birth has no earlier exterior leg.
                done = (side != 0) & ((remaining > 0) | more)
            if side is not None and done.any():
                if not stop_at_wall:
                    raise Refused('backward path reaches the collar wall')
                stopped = done if isinstance(rows, slice) else rows[done]
                wall[stopped] = side[done]
                fraction[stopped] = stage_idx+remaining*(f/steps)+(left[done]-used[done])
                more &= ~done
            if not more.any():
                break
            rows = np.flatnonzero(more) if isinstance(rows, slice) else rows[more]
            left = left[more]-used[more]
        else:
            raise Refused('unresolved repeated collar crossing')
        if stop_at_wall and remaining:
            active = np.flatnonzero(wall == 0)
            if not len(active):
                break
    return


def backtrace(interior, x, y, z, f, *, steps=16, cancel=None, stop_at_wall=False):
    """Map broadcast XYZ (m) at scalar fraction f of the first interval to birth.

    Stop at birth or, if requested, first wall entry in reverse time.
    The walls lie ``interior.past`` cells further out.
    wall is signed axis (1=X, 2=Y, 3=Z), zero for birth. fraction is
    the entry time from birth. Return XYZ there, inverse at FIXED time,
    Y diffusion clock (m²) and funded heating (K) on the inside leg only.
    No derivative of the hit time or error bound.
    Caller owns 15 doubles and one signed byte per point plus batch scratch.
    """
    return backtrace_stages((interior,), x, y, z, f, steps=steps, cancel=cancel,
                            stop_at_wall=stop_at_wall)


def backtrace_stages(stages, x, y, z, f, *, steps=16, cancel=None, stop_at_wall=False):
    """Chain reverse characteristics from stages[-1] at fraction f back to stages[0] at birth.

    Reuses _batch with the full 3x3 Gram chain rule (A = A_0 A_1, G = A_0 G_1 A_0^T + G_0).
    When stop_at_wall is True, wall holds the signed axis of the first entry and fraction
    holds the cumulative time since birth in [0, len(stages) - 1 + f]. Exact shared-endpoint
    touches pass to the earlier stage's leaving check.
    """
    stages = tuple(stages)
    if not stages:
        raise Refused('backtrace_stages requires at least one stage')
    coords = np.broadcast_arrays(x, y, z)
    shape = coords[0].shape
    size = coords[0].size
    since = len(stages)-1
    out = Paths(np.empty((size, 3)), np.empty((size, 3, 3)), np.empty(size), np.empty(size),
                np.zeros(size, np.int8), np.zeros(size))
    eye = np.eye(3)
    for first in range(0, size, _ROCK_BATCH):
        part = slice(first, first+_ROCK_BATCH)
        pts = out.point[part]
        for axis, coord in enumerate(coords):
            pts[:, axis] = coord.flat[part]
        inv, heat = out.inverse[part], out.heating[part]
        inv[:] = eye
        heat[:] = 0.
        gram = np.zeros((len(pts), 3, 3))
        w, fr = out.wall[part], out.fraction[part]
        # Keep zero-copy slice views until stop_at_wall actually stops a subset of rows.
        live = slice(None)
        for s_idx in range(since, -1, -1):
            span = float(f) if s_idx == since else 1.
            if isinstance(live, slice):
                _batch(stages[s_idx], pts, span, steps, cancel, w, fr, stop_at_wall,
                       inverse=inv, gram=gram, heating=heat, stage_idx=s_idx)
                if stop_at_wall and s_idx and np.any(w != 0):
                    live = np.flatnonzero(w == 0)
                    if not len(live):
                        break
            else:
                p_sub, i_sub, g_sub, h_sub = pts[live], inv[live], gram[live], heat[live]
                w_sub, fr_sub = w[live], fr[live]
                _batch(stages[s_idx], p_sub, span, steps, cancel, w_sub, fr_sub, stop_at_wall,
                       inverse=i_sub, gram=g_sub, heating=h_sub, stage_idx=s_idx)
                pts[live], inv[live], gram[live], heat[live] = p_sub, i_sub, g_sub, h_sub
                w[live], fr[live] = w_sub, fr_sub
                if s_idx:
                    live = live[w[live] == 0]
                    if not len(live):
                        break
        out.clock[part] = float(DIFFUSED)*gram[:, 1, 1]
    return Paths(*(a.reshape(shape+a.shape[1:]) for a in out))
