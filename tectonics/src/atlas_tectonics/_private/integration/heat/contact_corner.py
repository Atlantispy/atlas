"""Heat of the little rock that leaves a new collar's outer wall between the contact and y = 0, and how certain it is (#138).

The contact outside goes along with the right plate, and that inside with the collar's rock. So a little rock leaves to
the other plate, and all of it is so close to the contact that it has about half the contrast. Heat goes along random
paths, and the part of them that began beyond y = 0 is the temperature. On a path that ends at the wall each moment was
as likely spent inside as outside. With the mean of both speeds the first effect of their difference is nil, and only
its square is left.
"""
import math

import numpy as np
from scipy.special import erfc, gamma

from atlas_tectonics.integration.heat.mimetic_heat import _q
from . import contact_outer
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY

_D = float(DIFFUSED)
# From a quadratic's values at both ends and the middle: its slopes there, and coefficients that it never passes.
_SLOPE = np.array([[-1.5, 2., -.5], [-.5, 0., .5], [.5, -2., 1.5]])
_HULL = np.array([[1., 0., 0.], [-.5, 2., -.5], [0., 0., 1.]])
# All are closed forms, rounded up, with proofs in the README. The second order for changes of speed of any sort, for each metre
# off the contact, and for each of the rock's way.
SECOND, OFF, WAY = .1250001, .03827, .014602
# How large terms with three and four changes of speed can get, two of them across the wall. LAST is that of the slope of two
# and three.
WORDS, LAST = (.691796, .895497), (.282095, .750001)


def _boxes(low, high, parts):
    """From a quadratic's values at 0, 1/2 and 1 to coefficients that it never passes, on equal parts of low to high."""
    ends = np.linspace(low, high, parts+1)
    t = ends[:-1, None]+(high-low)/parts*np.array([0., .5, 1.])
    return _HULL@np.stack((2*(t-.5)*(t-1), 4*t*(1-t), 2*t*(t-.5)), -1)


def _speeds(left, right, inner):
    """In the frame of the contact, by interval: the left plate's speed and that of the rock inside, m an interval."""
    left, right, inner = (np.atleast_1d(v).astype(float) for v in (left, right, inner))
    return left-right, inner-right


def share(y, f, left, right, inner):
    """Of the contrast above the left plate, y m to the right of the contact, a part f of the last interval after its start,
    if rock everywhere went at the mean of the speed ``inner`` in the collar and that of the plate on the same side, m an
    interval. All three may be given for each of two intervals."""
    y, (left, inner) = np.asarray(y, float), _speeds(left, right, inner)
    along, beside = (left+inner)/2, inner/2
    if len(left) == 1:
        return (y >= 0)+contact_outer._warmed(y, f, along[0], beside[0])
    # Seen from the left plate it is the same with both plates and all signs changed.
    return np.where(y >= 0, _next(abs(y), f, along, beside), 1-_next(abs(y), f, -beside, -along))


def _next(y, f, along, beside):
    """The same in the second interval, for y >= 0. What there was is a sum of exponentials on each side of the contact. Each
    spreads as if there were no contact, then comes the part that the contact changes, from either side of it."""
    y, f = (np.asarray(v, float)[..., None] for v in (y, f))
    s = contact_outer._PLACES
    p0, q0 = ((v+np.sqrt(v*v+4*_D*s))/(2*_D) for v in (along[0], -beside[0]))
    part = contact_outer._STEPS/(s*(p0+q0))
    wide = np.sqrt(4*_D*f)
    middle, root = (y-beside[1]*f)/wide, q0*wide/2          # where it comes from, in widths, and only from this side
    total = erfc(-middle)-(part*p0*np.exp(root*(root-2*middle))*erfc(root-middle)).sum(-1, keepdims=True).real
    def spread(s, p, q):
        """``p`` and ``q`` of the plates as in `contact_outer`. The other two roots belong to rock that comes nearer."""
        near, back = q+beside[1]/_D, p-along[1]/_D
        same = (near-p)/(near+q)*(1/near-(part*p0/(near[..., None]+q0)).sum(-1))
        return np.exp(-q*y)*(same+(part*q0/(back[..., None]+p0)).sum(-1))/(_D*(p+q))
    return total[..., 0]/2+contact_outer._back(spread, f[..., 0], along[1], beside[1])


def _more(speed, f=1.):
    """How much steeper the temperature can get by speeds that differ this much from an even one."""
    u = np.asarray(speed*np.sqrt(f/_D))
    return 1+math.sqrt(math.pi)*u*np.exp(np.minimum(u*u, 700.))*erfc(-u)


def _halves(left, inner):
    """b, c and the rock's own way of the proof (README): the speed is way + b o + s (c + b o), with o = 1 left and -1 right
    of the contact and s = 1 outside and -1 inside. By interval."""
    return left/4, left/4-inner/2, left/4+inner/2


def _middle(v):
    return (v.max()+v.min())/2, np.ptp(v)/2


def wrong(f, y, left, right, inner):
    """The most that `share` can be out by at the wall, if the three speeds are even.

    In x the first and the third order of the change across the wall are nil. In y all is even about the contact but for
    ``y``, the way of the rock and c, so the second and third order only count by those. The fourth is by its size.
    """
    b, c, way = _halves(*_speeds(left, right, inner))
    t, y = (len(b)-1+np.asarray(f))/_D, np.abs(y)
    (even, change), (moves, other), a = _middle(b), _middle(way), abs(b).max()+abs(c).max()
    b, way, most = abs(b).max(), abs(way).max()*_D*t, _more(abs(b).max(), t*_D)
    second = even**2*(OFF*y+WAY*abs(moves)*_D*t)+(2*abs(even)*change+change**2)*(LAST[0]*y+WORDS[0]*way)+even**2*WORDS[0]*other*_D*t
    third = (a*a-b*b)*b*WORDS[0]*t**1.5+b**3*t*(LAST[1]*y+2*WORDS[1]*way)/_D
    return SECOND*(a*a-b*b)*t+second*np.sqrt(t)/_D+third+(WORDS[1]*(a*b*most)**2+(a*most)**4/4)*t*t


def _bends(start, turn, left, right, inner):
    """The most of the second slope of `share` along a line in the part of the way from the contact to y = 0, and along one in
    the root of the time. That way is start + turn f. As in `wrong` by the number of changes of speed, but all from rock at
    rest here. The heat equation gives the second slope in y from the first ones. README has the proof."""
    left, inner = _speeds(left, right, inner)
    n, speeds = np.arange(80), np.stack([left+inner, inner])/2/math.sqrt(_D)
    fast, wide, turn = abs(speeds).max(), max(abs(start), abs(start+turn))/math.sqrt(_D), abs(turn)/math.sqrt(_D)
    size, slope = fast**n/gamma(n/2+1), fast**n/gamma((n+1)/2)
    if len(left) == 1:                                      # here in y by the root of the time
        bend = (turn/2+fast)*slope.sum()/2+(n*size).sum()/4
        return turn**2*bend, turn**2*bend+turn*(n*slope).sum()+(n*(n-1)*size).sum()/2
    # For each unit of what is there: the most of the time by the slope in time. Then the slope in y, and that in time.
    quick, steep = ((.484+1.2358*n)*size).sum(), (2**(n/2)*slope).sum()/2
    first = quick/2+np.ptp(speeds, 1).max()*steep
    bend = first+fast*steep
    return wide**2*bend, 2*(first+turn*steep)+4*((quick+2*turn*slope.sum())*first+turn**2*bend)


def _collar(interior, count):
    """The speed along y on the outer wall at y = 0, how far it is from even, and the slopes of the speeds along x and y
    near there, each added up over the three directions, and the most speed along z there. All for one interval of the inside flow."""
    moves = np.moveaxis(interior.nodes, 3, -1)[1]*float(DURATION)                   # y half, z half, x, y, z, along
    edge = np.stack([moves[half, :, 2, 2-2*half, :, 1] for half in (0, 1)])@_HULL.T
    inner, off = (edge.max()+edge.min())/2, np.ptp(edge)/2
    near = np.minimum(1., 12*math.sqrt(_D*count)/interior.step)
    places = [[_boxes(1-near[0], 1., 1)[0], _boxes(*part, 1)[0], _HULL] for part in ((1-near[1], 1.), (0., near[1]))]
    aside = max(np.abs(np.einsum('ai,bj,ck,zijk->zabc', *boxes, moves[half][..., 2], optimize=True)).max() for half, boxes in enumerate(places))
    slopes = np.zeros(2)
    for axis in range(3):
        most = np.zeros(2)
        for half in (0, 1):
            boxes = [box@(_SLOPE*2/interior.step[axis]) if a == axis else box for a, box in enumerate(places[half])]
            found = np.einsum('ai,bj,ck,zijkp->zabcp', *boxes, moves[half][..., :2], optimize=True)
            most = np.maximum(most, np.abs(found).max((0, 1, 2, 3)))
        slopes += most
    return inner, off, slopes, aside


def carried(rock, face, ends, before=None):
    """J above the giver's birth temperature for each m3, and the most that this is out by. ``ends`` are 0 for the left
    plate and 1 for the right one: who gives the rock, and who gets it. None if that isn't less than all of the
    contrast: too much rock comes back in, or the speeds differ too much.

    For the first two intervals. In the second, ``before`` is the most that the projection put on a face in the first.
    """
    x, (low, high), contrast, count = face.span[0][0], face.span[2], float(HEAT_CAPACITY)*rock.sheet.jump, len(rock.sheet.stages)
    if count > 2 or count == 2 and before is None:
        return None
    ring, now = float(_q(rock.outside.record['ring'][1])), rock.turned(1.)-rock.turned(0.)
    turns, tops = np.array([*np.diff(rock.outside.turns)[:count-1], now]), np.array([rock.prior_travel, rock.top][-count:])
    right = x*np.tan(turns)
    left, front = right+tops*x/ring, right[:-1].sum()       # and where the contact was when the interval started
    # The face at its widest: at the start if the contact comes back.
    y, z = np.meshgrid(max(front, front+right[-1], key=abs)*np.array([0., .5, 1.]), low+(high-low)*np.array([0., .5, 1.]), indexing='ij')
    out = _HULL@face.speed(np.full(y.shape, x), y, z)@_HULL.T
    back = max(0., -out.min())                              # the most that comes back in
    inner, off, slopes, aside = (np.array(v) for v in zip(*(_collar(stage, count) for stage in rock.sheet.stages), strict=True))
    b, c, _ = _halves(*_speeds(left, right, inner))
    gap = max(before or 0., *(abs(shift) for _, shift in rock.shifts.values()))
    leaves = max(abs(_HULL@stage.rock(np.full(y.shape, x), y, z, 0.)[..., face.axis]@_HULL.T).max() for stage in rock.sheet.stages)
    off, leaves = off.max()+gap, leaves*float(DURATION)+gap
    # From here on in whole times, for which ways, turns and slopes are ``count`` times as long.
    d, a, b = _D*count, (abs(b).max()+abs(c).max())*count, abs(b).max()*count
    most, wide = max(abs(v).max() for v in (left, right, inner))*count+off*count, abs(right).sum()
    turned = (abs(turns).max()+abs(tops).max()/ring)*count
    # Half of the time inside, but for what a speed along x changes, and half outside, where the plates turn. No path
    # that counts gets 12 sqrt(d) away.
    rise, along = slopes.max(0)*count
    half = (1+rise*(2+most/100))/2
    rise, along = ((slope+turned)*half for slope in (rise, along))
    steep = _more(a+b+off*count+along*24*math.sqrt(d), 1/count)/math.sqrt(4*math.pi*d)
    way = math.sqrt(4*d/math.pi)
    # Speeds that aren't even, by the mean distance of a path from its end, and paths past the end along z.
    uneven = steep*(2*off*count+along*(way*math.pi/2+most*4/3+2*wide)
                    + a/2*(math.sqrt(d*math.pi)+8/3*aside.max()*count)/(high-low)
                    + (rise*(way*2/3+most/2)+leaves*count/2)*a*math.sqrt(math.pi/d))
    (roots, by), (points, weight) = (((v+1)/2, w/2) for v, w in map(np.polynomial.legendre.leggauss, (256, 16)))
    root, part, z = np.meshgrid(roots, points, points, indexing='ij')               # part of the way from the contact
    f = root*root
    width = front+right[-1]*f
    place = np.einsum('ijk,i,j,k->ijk', root*abs(width), by, weight, weight)
    speed = face.speed(np.full(f.shape, x), width*(1-part), low+z*(high-low))
    net = (place*speed).sum()
    if net <= 0 or front*(front+right[-1]) < 0:             # the contact has gone back past y = 0
        return None
    away, f = (-width*part)[..., :1], f[:, :1, :1]          # the same all along z
    warm = share(away, f, left, right, inner)
    unsure = wrong(f, away, left, right, inner)+uneven*np.sqrt((count-1+f)/count)
    # The mean is over what goes out. Points can't follow a speed that is cut off at nil, so what comes back is charged.
    warm, unsure = (place*speed*warm).sum()/net, (place*((speed+back)*unsure+back)).sum()/net
    # Both sums have polynomials exactly, up to the degree 2n-1 less the volume's, 7 in the root and 2 in the part.
    # Jackson: one of them is within pi^2/16 of the second slope, over that degree and over the next. Both the sum and the truth.
    above = np.array([2*len(points)-2, 2*len(roots)-7])
    missed = math.pi**2/8*(np.array(_bends(front, right[-1], left, right, inner))/(above*(above-1))).sum()
    unsure += missed*(1+2*back*place.sum()/net)+1e-7        # and the last for `contact_outer._back`, and for rounding
    return (contrast*(warm-ends[0]), abs(contrast)*unsure) if unsure < 1 else None
