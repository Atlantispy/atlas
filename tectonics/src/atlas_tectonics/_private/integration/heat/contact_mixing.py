"""How far a finite stock under the collar strays from its once-per-interval mix (#138).

`contact_streams.mix_basal` mixes everything that comes into a stock in an interval before anything leaves. Really it
comes and goes all the time. Here is the most that can matter, whenever in the interval the rock comes or goes.

Take the heat that a stock has above what its own first concentration would give. It grows only by what comes in above
that concentration, and shrinks as rock leaves. So it never is more than all that came in above it, and is spread over
at least the rock that stays when everything leaves first. Below it is the same.
"""
from fractions import Fraction as Q
from typing import NamedTuple

from atlas_tectonics._private.integration.coupling.s8_layer import _STOCK_PREFIX
from atlas_tectonics.integration.heat.mimetic_heat import _q
from .contact_layer import DURATION, HEAT_CAPACITY, Refused
from .contact_score import Term


class StockLimits(NamedTuple):
    plates: tuple               # all plate birth temperatures, min and max
    rock: tuple                 # physical extrema enclosing every inlet, K
    stocks: dict                # physical ranges during this interval, also cover the end
    outlets: dict               # physical and sampled trial outlets through this interval, K
    stock_k: Q                  # greatest difference from any plate
    sides: dict                 # fixed basal node -> side of Y=0

    def entry_k(self, left, right):
        """Wall comparison uses the supplying tile's side throughout history."""
        plates = left, right
        return max((abs(t-plates[self.sides[node]]) for node, pair in self.outlets.items()
                    for t in pair), default=Q(0))


def _current(errors, node):
    """New outlet or end-stock discrepancy. The prior ranges already include inherited errors."""
    return max(errors.delta_out_cur_k.get(node, 0), errors.delta_end_cur_k.get(node, 0))


def retained_hull(pair, errors, node, offset=0):
    """Include the outward-rounded restart interval without adding inherited error twice."""
    if node not in errors.retained_origins:
        return pair
    centre = _q(errors.retained_origins[node])-offset
    error = errors.next_err_k[node]
    return min(pair[0], centre-error), max(pair[1], centre+error)


def stock_limits(streams, index, baseline, power, *, fresh=None, prior=None, origin_err=None):
    """Bound continuous, perfectly mixed stocks without assuming when rock returns.

    At uniform birth, fresh supplies the seeds outside the plates and the range
    including ridge supplies. Conduction and mixing preserve this hull. Even
    recirculating parcels see at most one interval of the extreme source.
    Keep the trial out of the physical hull. Its BasalEntry uses float(baseline)
    before the signed anomaly is known.
    """
    if prior is None:
        seeds, plates, (low, high), sides = fresh
        held = {node: (seeds[node],)*2 for node in streams.basal if index[2][node]}
        if origin_err is not None:
            for node, (a, b) in held.items():
                d = origin_err.held_err_k[node]
                held[node] = a-d, b+d
        outlets = {}
    else:
        plates, (low, high), held = prior.plates, prior.rock, prior.stocks
        sides = prior.sides
        outlets = prior.outlets.copy()
    if origin_err is not None:
        donor = origin_err.donor_out_err_k
        source = max((v for node, v in donor.items()
                      if index[1].get(node.removeprefix(_STOCK_PREFIX)) == 'source'), default=0)
        inlet = max((donor.get(key[1], 0) for node in streams.basal
                     for key in index[3].get(node, ()) if key[2] == node), default=0)
        d = max(source, inlet)
        low, high = low-d, high+d
    rate = DURATION/HEAT_CAPACITY
    rock = low+min(0, Q(float(power.min())))*rate, high+max(0, Q(float(power.max())))*rate
    stocks = {}
    for node in streams.basal:
        start, ins, outs = _rows(streams, index, node)
        came = sum((size for _, size in ins), Q(0))
        gone = sum((size for _, size in outs), Q(0))
        # At cumulative inflow x the volume is at least start-gone+x.
        # Removing all outflow first therefore maximises dilution.
        rest = max(Q(0), start-gone)
        if rest:
            stocks[node] = tuple((rest*t+came*v)/(rest+came)
                                 for t, v in zip(held[node], rock, strict=True))
        else:
            stocks[node] = rock
        lo, hi = stocks[node]
        if origin_err is not None:
            if prior is None:
                outlet_error = origin_err.outlet_err_k[node]
                retained_error = max(outlet_error, origin_err.next_err_k.get(node, 0))
            else:
                outlet_error = retained_error = _current(origin_err, node)
            stocks[node] = lo-retained_error, hi+retained_error
            stocks[node] = retained_hull(stocks[node], origin_err, node)
        if gone:
            trial = Q(float(baseline[node]))
            a, b = min(trial, lo), max(trial, hi)
            if origin_err is not None:
                if start:                               # the first rock out can still be as it was held
                    a, b = min(a, held[node][0]), max(b, held[node][1])
                a, b = a-outlet_error, b+outlet_error
            if node in outlets:
                earlier = outlets[node]
                a, b = min(earlier[0], a), max(earlier[1], b)
            outlets[node] = a, b
    cold, hot = plates
    difference = max((max(b-cold, hot-a) for a, b in outlets.values()), default=Q(0))
    return StockLimits(plates, rock, stocks, outlets, difference, sides)


def _rows(streams, index, node):
    incident = index[3].get(node, ())
    sizes = [(key, streams.ports[key].volume_m3) for key in incident]
    return index[2][node], [r for r in sizes if r[0][2] == node], [r for r in sizes if r[0][1] == node]


def stray(streams, index, held_j, incoming_j, limits, *, held_error_j, incoming_error_j):
    """Return mix_basal's ``mixing_error_j`` for one lineage, J, and by stock the lowest and highest it can be, J/m3.

    The arguments are as mix_basal takes them. ``held_error_j`` must include the earlier mixing errors. ``limits`` holds
    for each inlet the lowest and highest J/m3 that any of its rock can have, and they must be certain. The birth
    temperatures make a lineage of their own, times the heat capacity. What isn't known is None.
    """
    error, swing = {}, {}
    for node in streams.basal:
        start, inlets, outlets = _rows(streams, index, node)
        unsure = [held_error_j.get(node) if start else Q(0), *(incoming_error_j.get(key) for key, _ in inlets)]
        if None in unsure:
            error.update(dict.fromkeys((node, *(key for key, _ in outlets))))
            swing[node] = None
            continue
        came, gone, unsure = (sum(v, Q(0)) for v in ((s for _, s in inlets), (s for _, s in outlets), unsure))
        if not start+came:
            continue
        mean = (held_j.get(node, Q(0))+sum((incoming_j[key] for key, _ in inlets), Q(0)))/(start+came)
        ends = [limits[key] for key, _ in inlets]
        if start:
            first, off = held_j[node]/start, held_error_j[node]/start
            ends.append((first-off, first+off))
        low, high = min(v for v, _ in ends), max(v for _, v in ends)
        if start > gone:
            above = below = unsure
            for key, size in inlets:
                net, least, most = incoming_j[key]-size*first, *(size*(v-first) for v in limits[key])
                if not least <= net <= most:
                    raise Refused(f'heat outside its limits in {key}')
                more = min(max(most, 0), net+max(-least, 0))
                above, below = above+more, below+more-net
            low, high = max(low, first-below/(start-gone)), min(high, first+above/(start-gone))
        swing[node] = low, high
        spread = unsure/(start+came)                # mix_basal charges this much itself
        most = max(Q(0), high-mean-spread, mean-low-spread)
        error.update((key, size*most) for key, size in outlets)
        error[node] = min((start+came-gone)*most, gone*(most+2*spread))
    return error, swing


class Supplied(NamedTuple):
    terms: dict                 # of each route out of a stock, for contact_score.finish_outputs
    swing_k: dict               # by stock the least and most K off its own plate's birth temperature, while it has held rock
    returned: tuple | None      # of stocks' rock in the collar since birth: the most K and K m3 that it is wrong by


def supplied(trial, index, known, own_k, swing_k, returned=(Q(0), Q(0))):
    """How far the heat booked for rock out of the stocks can be out, and how far the stocks themselves are off, in any interval.

    ``known`` has what `contact_motion.stream` gave, and the terms here take the place of those for the same routes.
    ``own_k`` is the birth temperature of each stock's own plate. ``swing_k`` and ``returned`` are the last interval's
    result. For the first one ``swing_k`` is twice what the stock starts off its own plate. The new one covers it, so the
    greatest of ``swing_k`` holds for all rock that came out so far.
    ``index`` is the graph's, for what each stock holds.

    Rock that comes in has its plate's temperature, what is booked on top, and is out by all that `stream` found, which has
    to be all there is. When it comes nobody knows, see `stray`. No rock is outside ``trial.limits``. Then some of it came out
    of a stock before, and the collar was solved with another temperature for that, see `echo`.
    The collar's own heating isn't in here. It adds to any rock at most what it adds to rock that stays in the collar.
    A stock that something isn't known of is in neither result, and its routes keep the full charge.
    """
    streams, record = trial.streams, trial.rock.outside.record
    errors = getattr(trial, 'origin_err', None)
    plates, hull = [_q(record[name]) for name in ('T_L', 'T_R')], [HEAT_CAPACITY*v for v in trial.limits.rock]
    came, off, limits, held, sure = {}, {}, {}, {}, {}
    for key, port in streams.ports.items():
        if key[2] in streams.basal:
            size, side = port.volume_m3, trial.rock._side(port)
            terms = (dict(contents=Term(streams.charge_j[key], bound=trial.carried.bound.get(key, True))) | known[key]).values()
            if returned and side is not None and all(term.bound and term.interval_j is not None for term in terms):
                came[key] = HEAT_CAPACITY*size*plates[side]+streams.m[key]
                off[key] = sum(term.interval_j for term in terms)+HEAT_CAPACITY*min(size*returned[0], returned[1])
                if errors is not None and size:
                    off[key] += HEAT_CAPACITY*size*errors.donor_out_err_k[key[1]]
                mean = came[key]/size if size else hull[0]          # what is booked can be a little outside
                limits[key] = min(hull[0], mean), max(hull[1], mean)
    for node, ends in swing_k.items():
        size, (low, high) = HEAT_CAPACITY*index[2][node], (own_k[node]+v for v in ends)
        held[node], sure[node] = size*(low+high)/2, size*(high-low)/2
    used = {node: HEAT_CAPACITY*trial.stock_outlet_k[node] for node in streams.basal if node in trial.stock_outlet_k}

    def swings(wrong):
        raw = stray(streams, index, held, came, limits, held_error_j=sure,
                    incoming_error_j={key: None if wrong[key] is None else off[key]+wrong[key] for key in off})[1]
        if errors is not None:
            for node, pair in raw.items():
                if pair is not None:
                    d = HEAT_CAPACITY*_current(errors, node)
                    raw[node] = pair[0]-d, pair[1]+d
        return raw
    most, wrong = echo(streams, index, swings(dict.fromkeys(off, Q(0))), used)
    swing = {node: ends for node, ends in swings(wrong).items() if ends}
    found, risen = {}, Q(0)
    for key, port in streams.ports.items():
        if key[1] in streams.basal:
            risen += port.volume_m3
        if key[1] in swing:
            booked = port.volume_m3*used[key[1]]+streams.m[key]
            error = max(port.volume_m3*swing[key[1]][1]-booked, booked-port.volume_m3*swing[key[1]][0])
            found[key] = dict(known[key], contents=Term(error))
    if returned and most is not None:
        most /= HEAT_CAPACITY
        returned = max(returned[0], most), returned[1]+risen*most
    return Supplied(found, {node: tuple(v/HEAT_CAPACITY-own_k[node] for v in ends) for node, ends in swing.items()},
                    None if most is None else returned)


def echo(streams, index, swing, used):
    """The most by which rock that came out of a stock is wrong, J/m3, if the collar was solved with ``used`` by stock,
    and the most heat, J, that this can make each inlet wrong.

    Some of it goes back into a stock and makes that wrong too. Heat only spreads. So what goes back is nowhere more
    wrong than what came out, and all together no more than all that came out. ``swing`` is of the whole temperature: add
    up the lineages first. The second result belongs to ``incoming_error_j``.
    """
    rows = {node: _rows(streams, index, node) for node in swing}
    risen = sum((size for _, _, outlets in rows.values() for _, size in outlets), Q(0))
    first = again = Q(0)
    unknown = dict.fromkeys(key for _, inlets, _ in rows.values() for key, _ in inlets)
    for node, (start, inlets, outlets) in rows.items():
        if not outlets:                             # nothing of it is in the collar
            continue
        if swing[node] is None:
            return None, unknown
        first = max(first, swing[node][1]-used[node], used[node]-swing[node][0])
        least, back = start-sum(size for _, size in outlets), min(risen, sum(size for _, size in inlets))
        if least <= back:                           # it could grow without end
            return None, unknown
        again = max(again, Q(back)/least)
    most = first/(1-again)
    return most, {key: min(size, risen)*most for _, inlets, _ in rows.values() for key, size in inlets}
