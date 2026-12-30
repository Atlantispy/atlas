"""How wrong the heat through the collar's fixed Y=0 tiles can be in the first interval, whatever solves it (#138).

The truth T is compared with a layer R that is known, and the heat that the difference takes through a tile is bounded by
what R leaves out, each part times the most of it that can reach the tile. t is the part of the interval, D the area heat
spreads over in it, J the contrast. Nothing here needs the solve, its elements, steps, box or `BirthSheet`.

1. The layer. R is the birth step, spread by conduction and moved along y by a(x, z, t), with u = y-a and G = R_y. a starts
at 0 and a_t = V+D lap a. V is the rock's own speed on the tile, the mean of both plates outside the collar, and mirrored at
the base. So |a| <= ``most`` t, and the slope of a is at most that of V times t, and gap sqrt(t/(pi D)) more for each edge
where V jumps by gap. In T_t+v.grad T = D lap T, R leaves out
  r = -G (v_y-V-v_x a_x-v_z a_z+|grad a|^2 u/2t), and the heating.
v_y-V is at most ``spread`` |y| inside, and half the plates' closing speed outside.

2. The base. Rock below it, beside the hole under the collar, is no flat mirror. So first let T be the truth for a flat
base everywhere. Rock that enters the collar there has a temperature of its own: it brings v_x (T_in-T) in, with |T_in-T|
at most J and the heating. (5) goes back to the real base.

3. What reaches the tile. Heat put in at a place with 1-t left sends the share p through the tile. p starts at 0 and
p_t = div(v p)+D lap p, with no heat lost at the base and a source on the tile. Then the tile's heat is the sum over rock
and time of p r, and that over the base of p v_x (T_in-T). For rock at rest p is p0 = sum over s of f(y, s) P(x, z, s), up
to a sign: f = |y|/2s times the spread along y, adding up to erfc(|y|/sqrt(4Ds))/2, and P the chance to be on the tile's
shadow, whose sum over the plane is the tile's area. So |p0| <= erfc/2, and its sum over the plane is erfc/2 times the area.
Motion adds q = K(p0+q), Kp = -sum of v.grad' k p with k the spread for rock at rest. That is the weak form: it holds
whatever v does at walls, at the trench and at the base, and no part of it takes y as independent of x or z.
|dk/dn| adds up to 1/sqrt(pi D s) along n and k to 1, so whether q is measured by its most, by its sum over the plane or by
its sum over y and z, each K adds at most k/sqrt(s) times what it acts on. If that never falls with the time left, the
whole chain is at most erfcx(-k sqrt(pi t)) times its first link. Along the plane K p0 is only the change of v and the slip
past the edges of p0 and of v. Beside a wall q is weighed by exp(n/w): |dk/dn| exp(n/w) adds up to
exp(Ds/w^2) (exp(-Ds/w^2)/sqrt(pi D s)+erf(sqrt(Ds)/w)/w), p0 is at most exp(Ds/w^2)/2, and any w holds.

4. The sums over y. G meets p0 most with u = y, but only when P stays the same. In general heat that takes s to arrive meets
it as a normal variable meets |y|: by at most 1+a^2 s/(4Dt(s+t)) more, which is never over 1+``most``^2/16D. For |u| the same
integral over s gives `_meets`. q is only known by its most, so there G and |u| G count with the most over all shifts up to
|a| (`_spans`): each flank moves by |a|, and G has two, |u| G four, each as high as its peak.

5. The corner of the hole. The flat base and the real one, with the same heat coming in, differ by E, which is made only where
paths touch the plane of the base beyond the collar's Z wall. Both are within 2 (c+c0) sqrt(t) of the trench alone
(`contact_reach`), and what comes in at the base adds its amount over D times 2.49 sqrt(D t)+|v_x| t to each. So
|E| <= ``apart`` sqrt(t) times the chance to touch that plane, erfc((n-shift)/sqrt(4D)) at n along x or z, whichever is more,
from the lower tile's corner. A ball round a place on the tile that stays clear of that plane, with the base as its mirror,
bounds E's slope: without motion Bernstein's method gives sqrt(12) times the greatest |E| over its radius r, and a source F adds
(sqrt(12)+2/sqrt(pi)) F r/D. Motion is a source of its speed times the slope itself, taken in balls ``part`` as wide. Near
the corner that is 1 over the way to it, which adds up (`_corner`).
Speeds are those of rock and plates within 3 km. The upper tiles are 150 km up.

6. Left out: paths over 3 km or more. At v m an interval the chance is at most 6 erfc((3000-v)/sqrt(4D)), for both ways
along three axes: below 1e-10 up to 300 m, and the bound is only claimed up to there. (The saved rock moves 208 m. At
1,000 m it would be 3e-6.) What such a path takes is at most the contrast and the interval's heating together, and
``_SPARE`` of the tile's own heat holds it and the rounding of that heat, if the heating is no more than the contrast.
``_ROUND`` holds all other rounding. The sums over time are smooth in the angle whose sine is sqrt(t), and 40 points give
all digits. Far faster rock ends in numbers without a size, which can't become a `Term`.

7. Each tile is whole: one face for each quarter of Y = 0. A part of a tile would be compared with the heat of all of it,
and if it was booked that way too, the error wouldn't show.
"""
from fractions import Fraction as Q
import math

import numpy as np
from scipy.special import erfcx

from atlas_tectonics.integration.heat.mimetic_heat import _q
from .contact_interior import fixed_tiles
from .contact_layer import DURATION, HEAT_CAPACITY, Refused
from .contact_reach import _BASE, _D, _ROUND, _area, _speeds, first
from .contact_score import Term

_BALL, _SOURCE = math.sqrt(12), math.sqrt(12)+2/math.sqrt(math.pi)
_FAR = 3000.                    # m: past this no speed counts
_ROOT = math.sqrt(math.pi*_D)
_SPARE = 1e-9                   # of a tile's own heat
_POINTS, _WEIGHTS = np.polynomial.legendre.leggauss(40)
_ANGLE = math.pi/4*(_POINTS+1)                                  # t = sin^2: every sum below is smooth in it
_T, _DT = np.sin(_ANGLE)**2, math.pi/4*_WEIGHTS*np.sin(2*_ANGLE)
_LEFT = 1-_T
_MEET = np.arccos(np.sqrt(_T))/math.pi                          # the sum over y of G/J erfc(|y|/sqrt(4D(1-t)))/2


def _grown(link, k):
    """q from K p0 and the sizes of K's kernel, k/sqrt(s), when there are 1-t left."""
    return link*erfcx(-k*np.sqrt(math.pi*_LEFT))


def _meets(most):
    """What G/J and |u| G/J add up to over y, each times p0's part of it, for a layer up to ``most`` t off the middle."""
    off = most*_T
    return _MEET*(1+most**2/(16*_D)), (math.sqrt(_D/math.pi)*(np.sqrt(_T)-_T)
                                       + off*np.sqrt(_LEFT/(2*math.pi*_T))+off**2/(2*np.sqrt(4*math.pi*_D*_T)))


def _spans(most):
    """What G/J and |u| G/J add up to over y if each place may have the most over all shifts up to ``most`` t."""
    off = most*_T
    return 1+2*off/np.sqrt(4*math.pi*_D*_T), np.sqrt(4*_D*_T/math.pi)+off


def _corner(moves, shift):
    """m: what the slope of E, for 1 K, adds up to on a tile from its corner on. ``moves`` and ``shift`` are m an interval."""
    r = np.linspace(5., 500., 100)[:, None]                     # the largest ball, and its inner part: any choice holds
    part = np.linspace(.02, .98, 49)
    back = 1-_SOURCE*part*moves*r/_D/(1-part)
    wide = np.array([_area(0., 0., shift+v)/4 for v in r[:, 0]])[:, None]
    found = _BALL/part/np.where(back > 0, back, np.nan)*(math.pi/2*r+wide/r)
    return float(np.nanmin(found))


def tile_terms(name, layer, interior, top, turn, booked, faces, collar_index, *, some=None):
    """`contact_score.finish_outputs` takes this as ``terms``. ``top`` and ``turn`` are as in `contact_reach.field_terms`,
    and ``some`` is `contact_reach.first`'s."""
    if layer['age']:
        raise Refused('the tiles were only bounded for the first interval')
    top, turn = float(top), float(turn)
    speed, step, half = _speeds(interior), np.array(interior.step), abs(top)/2
    dx, dy, dz = step
    contrast = float(_q(layer['T_R'])-_q(layer['T_L']))
    jump = abs(contrast)
    ring = float(_q(layer['ring'][1]))
    spin = turn+top/2/ring                                      # of both plates' mean
    x = interior.middle[0]+dx*np.array([[-1, -.5, 0], [0, .5, 1]])
    # The most of each speed, and of its change for each m, as [component, direction]. Then the same with the plates.
    slope = np.array([[2/size*np.abs(np.diff(speed[..., k, :, :, :], axis=axis)).max()
                       for axis, size in zip((-3, -2, -1), step, strict=True)] for k in range(3)])
    plates = np.array([dy*(abs(spin)*ring+half)/ring, abs(spin)*ring+half, 0.])
    fast = np.maximum(np.abs(np.moveaxis(speed, 3, 0)).reshape(3, -1).max(1), plates)
    seam = speed[:, 0, :, 1, :, 2, :]                           # V, by X half, Z half, x and z
    most = max(np.abs(seam).max(), abs(spin)*ring)
    gaps = (np.abs(seam[1, :, 2]-spin*x[1, 2]).max(),           # V past the plates' mean, at X+ and at Z
            max(np.abs(seam[:, side, :, 2*side]-spin*x).max() for side in (0, 1)))
    gap = sum(gaps)
    tilt = math.hypot(slope[1, 0], slope[1, 2])+abs(spin)       # of a for each m, after one interval

    # r/G: the slip, and what goes with |y| and |u|. An edge between two speeds in V tilts a by gap sqrt(t)/_ROOT more.
    spread = slope[1, 1]
    slip = (fast[0]+fast[2])*(tilt*_T+gap*np.sqrt(_T)/_ROOT)
    bent = 2*(tilt**2*_T+gap**2/_ROOT**2)/2
    off = most*_T                                               # |a|
    (meet, meet_u), (ranges, span) = _meets(most), _spans(most)
    at_rest = _DT@((slip+spread*off)*meet+(spread+bent)*meet_u)

    # K p0 over all of the plane, for each m2 of the tile. Its last part: changes along the plane and what slips past
    # its two edges, and past the walls and the base, where the speed may jump.
    along = slope[0, 0]+slope[2, 2]+6*(fast[0]/dx+fast[2]/dz)
    k = fast.sum()/_ROOT
    q = _grown(fast[1]*np.sqrt(_LEFT)/_ROOT+along*_LEFT/2, k)
    moved = _DT@(q*((slip+spread*off)*ranges+(spread+bent)*span))
    # Heating: p0 is odd in y, so only what one side makes more. q adds up over y too.
    kelvin = float(DURATION/HEAT_CAPACITY)*interior.power
    uneven = float(np.abs(kelvin[:, 1]-kelvin[:, 0]).max())*2/3*math.sqrt(_D/math.pi)
    heated = float(np.abs(kelvin).max())*(_DT@_grown(fast[1]*_LEFT+along*2/3*np.sqrt(4*_D/math.pi)*_LEFT**1.5, k))

    # Rock that enters at the base, by the most of p there added up over y and z. Then the corner of the hole.
    some = some or first(layer, [(interior, top, turn)])
    brought = max(speed[0, :, :, 0, 0].max(), 0.)*(jump+float(np.abs(kelvin).max()))                # K m
    enters = brought*dz*(_DT@_grown(np.sqrt(4*_D*_LEFT/math.pi), k))
    pad = _FAR*slope.sum(1)[:, None]
    near = np.stack([speed[0, 0, side, :, 0, 2, 2*side] for side in (0, 1)], 1)
    low, high = near.min(1, keepdims=True)-pad, near.max(1, keepdims=True)+pad
    base, reach = spin*x[0, 0], half+abs(spin)*_FAR
    here = np.maximum(np.maximum(-low, high)[:, 0], [plates[0], 0., 0.])
    past = (max(high[1, 0], base+reach)-min(low[1, 0], base-reach))/2                                # balls may go along y
    apart = 4*(some.apart*some.steep+some.rest)+2*brought/_D*(_BASE*math.sqrt(_D)+fast[0])
    corner = _D*2/3*apart*_corner(math.hypot(here[0], past, here[2]), max(here[0], here[2]))

    def beside(axis, length):
        """The part of the plates' closing for each m of wall, in m2."""
        ends = speed[1, ..., 2, :, :] if axis == 0 else np.stack((speed[:, :, 0, ..., 0], speed[:, :, 1, ..., 2]))
        fastest = np.maximum(np.abs(np.moveaxis(ends, -3, 0)).reshape(3, -1).max(1)+_FAR*slope[:, axis], plates)
        other = 2-axis
        found = math.inf
        for w in np.linspace(150., 1500., 28):                  # any holds, the best is taken
            grows, more = math.exp(_D/w**2), fastest[axis]*math.erf(math.sqrt(_D)/w)/w
            k = grows*(fastest.sum()/_ROOT+more)
            link = grows*((fastest[1]+fastest[axis])*np.sqrt(_LEFT)/_ROOT+grows*more*_LEFT/2
                           + (slope[other, other]+6*fast[other]/length)*_LEFT/2)
            found = min(found, w*(_DT@(_grown(link, k)*ranges)))
        return half*(math.sqrt(_D/math.pi)*(_DT@(np.sqrt(_LEFT)*meet))+found)

    walls = [dx*beside(2, dx), dz*beside(0, dz)]         # each tile ends at one Z wall, the upper ones at X+ too
    root = np.sqrt([.6, 0, .6])*[-1, 0, 1]
    gauss, weight = (1+root)/2, np.array([5, 8, 5])/18
    shape = np.stack(((1-gauss)**2, 2*gauss*(1-gauss), gauss**2))
    square = np.einsum('xzij,ip,jq->xzpq', seam, shape, shape)**2@weight@weight          # the mean of V^2, exactly
    alone = float(HEAT_CAPACITY)*contrast*_ROOT/math.pi*dx*dz   # J towards the left, if it didn't move
    # The rest of the exponential of a^2/4Dt, and a against V t.
    rest = abs(alone)*((most**2/(4*_D))**2/10+most*tilt*_ROOT/(12*_D))
    found = {}
    for face, (outer, z, sign) in fixed_tiles(faces, collar_index).items():
        length = dx+outer*dz
        rough = abs(alone)*most*gap*length*math.sqrt(_D/math.pi)/(8*_D*dx*dz)
        known = alone*(1-square[outer, z]/(12*_D))
        out = jump*(dx*dz*(at_rest+moved)+walls[0]+outer*walls[1])+dx*dz*(uneven+heated)+(1-outer)*(enters+corner)
        found[name, 'tile', face] = dict(field=Term(
            abs(sign*(booked['I'][face]+booked['dI'][face])+Q(known))+Q(_ROUND*(rest+rough+float(HEAT_CAPACITY)*out)+_SPARE*abs(alone))))
    return found
