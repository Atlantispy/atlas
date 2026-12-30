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
PLACES, PARTS, ROOTS = 512, 16, 512                     # where the flow and the share are taken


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
    second = OFF*y+WAY*abs(moves)*_D*t                      # every moment counts one way, so with the greatest b it holds for all
    if change <= abs(even):
        second = b*b*second
    else:                                                   # unless b turns round
        second = even**2*second+(2*abs(even)*change+change**2)*(LAST[0]*y+WORDS[0]*way)
    second = second+b*b*WORDS[0]*other*_D*t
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
    """For one interval of the inside flow, beside y = 0 on the outer wall: the speed along y there and how far it is from
    even, the slope of the speed along x, added up over the three directions, and the most speed along z. Then, by part of
    the way along z, the most slope along x of the speed along y, and the least and the most one along y."""
    moves = np.moveaxis(interior.nodes, 3, -1)[1]*float(DURATION)                   # y half, z half, x, y, z, along
    edge = np.stack([moves[half, :, 2, 2-2*half, :, 1] for half in (0, 1)])@_HULL.T
    inner, off = (edge.max()+edge.min())/2, np.ptp(edge)/2
    near = np.minimum(1., 12*math.sqrt(_D*count)/interior.step)
    parts = max(1, min(16, int(1/near[2])))                 # no path that counts gets past the next one
    places = [[_boxes(1-near[0], 1., 1)[0], _boxes(*part, 1)[0], _boxes(0., 1., parts).reshape(-1, 3)] for part in ((1-near[1], 1.), (0., near[1]))]
    def most(p, axis=None):
        found = []
        for half, boxes in enumerate(places):
            boxes = [box@(_SLOPE*2/interior.step[a]) if a == axis else box for a, box in enumerate(boxes)]
            found.append(np.einsum('ai,bj,ck,zijk->zcab', *boxes, moves[half][..., p], optimize=True).reshape(2*parts, -1))
        found = np.concatenate(found, 1)
        found = np.pad(np.stack([-found.min(1), found.max(1)]), ((0, 0), (1, 1)), mode='edge')
        return np.maximum(np.maximum(found[:, :-2], found[:, 2:]), found[:, 1:-1])  # below nil and above it, and beside it
    along = most(1, 1)
    return inner, off, sum(most(0, a).max() for a in range(3)), most(2).max(), most(1, 0).max(0), -along[0], along[1]


def _flow(face, way, x, low, high, z):
    """What goes one way through each m along y, m2/s, in the middle of parts from low to high, and by those of ``z`` too.
    Then the most that the first can change, by m."""
    y = low+(high-low)*(np.arange(PLACES)+.5)/PLACES
    speed = (1-2*way)*face.speed(np.full((PLACES, 1), x), y[:, None], z)
    size = np.diff([float(v) for v in face.span[2]])[0]
    at = np.meshgrid(np.array([low, (low+high)/2, high]), [float(v) for v in (face.span[2][0], np.mean(face.span[2]), face.span[2][1])], indexing='ij')
    values = face.speed(np.full((3, 3), x), *at)
    slopes = [np.abs(2*_SLOPE@values@_HULL.T).max()/abs(high-low), np.abs(_HULL@values@(2*_SLOPE).T).max()/size]
    return np.maximum(speed, 0.)*size/len(z), slopes, np.abs(_HULL@values@_HULL.T).max()


def _end(face, way, x, tile):
    """How far from y = 0 any rock goes that way through this tile, if that ends within a width of the layer, and else None."""
    low, high = (float(v) for v in face.span[2])
    y, z = np.meshgrid(tile*np.array([0., .5, 1.]), [low, (low+high)/2, high], indexing='ij')
    out = (1-2*way)*face.speed(np.full((3, 3), x), y, z)
    parts = 4*int(abs(tile)/math.sqrt(_D))                  # by quarters of a width
    if not parts:
        return None
    fine = _boxes(0., 1., parts)@out@_boxes(0., 1., 64)[:, None].swapaxes(-1, -2)
    some = np.flatnonzero((fine > 0).any((0, 2, 3)))
    if not len(some):
        return 0.
    first = (some[-1]+1)/parts
    if first*abs(tile) > math.sqrt(_D):
        return None
    fine = _boxes(0., first, 256)@out@_boxes(0., 1., 64)[:, None].swapaxes(-1, -2)
    some = np.flatnonzero((fine > 0).any((0, 2, 3)))
    return tile*first*(some[-1]+1)/256 if len(some) else 0.


def carried(rock, face, giver, before=None, way=0, beside=False):
    """J above the giver's birth temperature for each m3, and the most that this is out by. ``giver`` is 0 for the left
    plate and 1 for the right one. ``way`` is 0 for what goes out and 1 for what comes in,
    between the contact and y = 0, or ``beside`` that on the other side of y = 0. None if the last isn't all near there, or
    if this isn't less than all of the contrast.

    For the first two intervals. In the second, ``before`` is the most that the projection put on a face in the first.
    """
    x, (low, high), contrast, count = float(face.span[0][0]), face.span[2], float(HEAT_CAPACITY)*rock.sheet.jump, len(rock.sheet.stages)
    if count > 2 or count == 2 and before is None or count == 1 and beside:
        return None
    ring, now = float(_q(rock.outside.record['ring'][1])), rock.turned(1.)-rock.turned(0.)
    turns, tops = np.array([*np.diff(rock.outside.turns)[:count-1], now]), np.array([rock.prior_travel, rock.top][-count:])
    right = x*np.tan(turns)
    left, front = right+tops*x/ring, right[:-1].sum()       # and where the contact was when the interval started
    if front*(front+right[-1]) < 0:                         # the contact has gone back past y = 0
        return None
    # The face at its widest: at the start if the contact comes back.
    wide = _end(face, way, x, float(max(face.span[1], key=abs))) if beside else max(front, front+right[-1], key=abs)
    if not wide:
        return None
    # Where rock goes, at the middle of many parts of the way along y, of that along z, and of the root of the time.
    z = low+(high-low)*(np.arange(PLACES)+.5)/PLACES
    flow, (steep_y, steep_z), fastest = _flow(face, way, x, 0., wide, z)
    size, line = float(high-low), flow.sum(1)
    part = root = (np.arange(PLACES)+.5)/PLACES
    f = root*root
    width = np.full(PLACES, wide) if beside else front+right[-1]*f
    place = 2*root*abs(width)*np.interp(np.outer(part, width/wide), part, line)/PLACES**2
    net = place.sum()
    if net <= 0:
        return None
    # What the middles miss: an eighth of a part squared, by all that the first slope changes (README).
    across, all_, move = steep_y*size, fastest*size, abs(right[-1])
    miss = 2*abs(wide)*(16*across*abs(wide)+56*all_+2*steep_z*size*size)+across*move*(40*abs(wide)+16*move)+12*move*all_
    miss *= 2/(8*PLACES**2*net)
    inner, off, rise, aside, over, least, high_ = (np.array(v) for v in zip(*(_collar(stage, count) for stage in rock.sheet.stages), strict=True))
    b, c, _ = _halves(*_speeds(left, right, inner))
    gap = max(before or 0., *(abs(shift) for _, shift in rock.shifts.values()))
    y, zs = np.meshgrid(wide*np.array([0., .5, 1.]), float(low)+size*np.array([0., .5, 1.]), indexing='ij')
    leaves = max(abs(_HULL@stage.rock(np.full(y.shape, x), y, zs, 0.)[..., face.axis]@_HULL.T).max() for stage in rock.sheet.stages)
    off, leaves = off.max()+gap, leaves*float(DURATION)+gap
    # From here on in whole times, for which ways, turns and slopes are ``count`` times as long.
    d, a, b, off = _D*count, (abs(b).max()+abs(c).max())*count, abs(b).max()*count, off*count
    most, reach, mean = max(abs(v).max() for v in (left, right, inner))*count+off, max(abs(wide), abs(right).sum()), (left+right+2*inner)/4
    turned = (abs(turns).max()+abs(tops).max()/ring)*count
    leaves, swing, goes = leaves*count, np.ptp(mean)*count/2, abs(mean).max()*count
    # Half of the time inside, but for what a speed along x and its change add, and half outside, where the plates turn. No path
    # that counts gets 12 sqrt(d) away.
    rise, far = rise.max()*count, 12*math.sqrt(d)
    half = (1+rise*(2+most/100))/2+leaves/math.sqrt(4*math.pi*d)
    halves = (rise+turned)*half
    by_z = slice(None, over.shape[1]//2) if face.span[2][1] <= rock.sheet.interior.middle[2] else slice(over.shape[1]//2, None)
    over = (over.max(0)*count+turned)[by_z]
    even, odd = (abs(high_+s*least).max(0)[by_z]*count/2 for s in (1, -1))
    odd = odd+turned
    more, steep, away = _more(a+b, 1/count), 1/math.sqrt(4*math.pi*d), math.sqrt(4*d/math.pi)
    strays = off+(over.max()+(abs(even)+odd).max())*far                             # by the slopes, on top of the three speeds
    # Speeds that aren't even: README, by part of the way along z.
    unsure = over*half*(away*math.pi/2+(more-1)*away*2/3)+odd*half*more*(away*math.pi/2+most*4/3+2*reach)
    unsure += over*leaves*(4/3+(more-1)/2)              # and that much further in
    unsure = steep*(unsure+abs(even)*((reach/2+swing)/2+(more-1)*half*(away*2/3+most/2+reach)
                    + (1/3+(goes/2+swing)*.607/math.sqrt(2*d))*(a+b+strays)))
    unsure += abs(even)*(.2420*2/3+(goes+swing)*steep)*(leaves+rise*far)/math.sqrt(math.pi*d)
    # By z, what goes while the contact is past it, and more of it late, as these terms grow with the root of the time.
    lasts = (2*root*np.sqrt((count-1+f)/count)*(abs(width) >= part[:, None]*abs(wide))).mean(1)
    goes_ = lasts@flow
    by = np.array([v.sum() for v in np.array_split(goes_, len(unsure))])
    uneven = by@unsure/by.sum()+miss*np.ptp(unsure)
    # Then paths past the end along z, for the most that goes there.
    peak = (goes_.max()+steep_z*size*size/len(z)**2*lasts.sum())*len(z)/goes_.sum()
    uneven += steep*more*(2*off+peak*(a+strays)/2*(math.sqrt(d*math.pi)+8/3*aside.max()*count)/size
                          + (halves*(away*2/3+most/2)+leaves/2)*a*math.sqrt(math.pi/d))
    # The share is taken at fewer places. Between them it is off by an eighth of its second slope.
    parts, roots = np.linspace(0, 1, PARTS+1), np.linspace(1e-6, 1, ROOTS+1)
    times = roots**2
    contact = front+right[-1]*times
    y = np.outer(parts, np.full(ROOTS+1, wide) if beside else contact)-contact
    at = share(y, times, left, right, inner)
    unsure = wrong(times, y, left, right, inner)+uneven*np.sqrt((count-1+times)/count)
    def between(v):
        v = np.stack([np.interp(root, roots, row) for row in v])
        i = np.minimum((part*PARTS).astype(int), PARTS-1)
        r = (part*PARTS-i)[:, None]
        return v[i]*(1-r)+v[i+1]*r
    warm, unsure = ((place*between(v)).sum()/net for v in (at, unsure))
    bends = _bends(abs(front)+abs(wide) if beside else front, right[-1], left, right, inner)
    unsure = unsure*(1+miss)+miss*np.ptp(at)+(np.array(bends)/np.array([PARTS, ROOTS])**2).sum()/8+1e-6
    return (contrast*(warm-giver), abs(contrast)*unsure) if unsure < 1 else None
