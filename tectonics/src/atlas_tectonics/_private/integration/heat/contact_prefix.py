"""JSON records for one accepted moving group's scores and physical supports."""
from contextlib import nullcontext
from fractions import Fraction as Q
import math
import sys
from types import SimpleNamespace

import numpy as np

from atlas_shared.execution import profiling

from atlas_tectonics.integration.coupling.spatial_transport import _short
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from .contact_layer import DIFFUSED, HEAT_CAPACITY
from .contact_score import Term


def _identity(value):
    """Only patch sets are unordered. Keep wall coordinates exact, including mesh binary64 values."""
    if isinstance(value, tuple):
        return [_identity(item) for item in value]
    if isinstance(value, frozenset):
        return {'faces': sorted(value)}
    if value is None or type(value) in (str, int):
        return value
    return {'q': _enc(value)}


def _restore(value):
    if isinstance(value, list):
        return tuple(map(_restore, value))
    if isinstance(value, dict):
        return _q(value['q']) if 'q' in value else frozenset(value['faces'])
    return value


def _put(value):
    return None if value is None else _enc(value)


def _get(value):
    return None if value is None else _q(value)


def _put_short(value, up=True):
    """A bound on the safe side, by at most 2**-128 of itself, where that saves digits. Sums get longer every interval."""
    if value is None or value.numerator.bit_length()+value.denominator.bit_length() <= 256:
        return _put(value)
    return _enc(_short(value, up))


def encode(judged, supports):
    """Pair contact_score.judge results with contact_remap.supports before closing the mesh.

    Errors round up and what certainly flowed rounds down, after this interval was judged on the exact values.
    """
    records = []
    for key in sorted(judged, key=lambda k: (k[0] or '', k[1], k[2])):
        row = judged[key]
        terms = {cause: [_put_short(t.interval_j), _put_short(t.since_birth_j), t.bound] for cause, t in row['terms'].items()}
        saved = dict(row, terms=terms, heat_j=_put(row['heat_j']), scale_j=[_put_short(v, False) for v in row['scale_j']],
                     error_j=list(map(_put_short, row['error_j'])))
        if 'capacity_j_k' in row:
            saved['capacity_j_k'] = _enc(row['capacity_j_k'])
        if 'signed_j' in row:
            saved['signed_j'] = list(map(_enc, row['signed_j']))
        if 'outlet_worst' in row:
            saved['outlet_worst'] = [_put(row['outlet_worst'][0]), row['outlet_worst'][1]]
        records.append([_identity(key), saved, _identity(supports.get(key))])
    return records


def decode(records):
    """Return before, old for contact_remap.remap(rows, before, old, current, cell_map)."""
    before, old = {}, {}
    for raw, saved, support in records:
        key = _restore(raw)
        terms = {cause: Term(_get(now), _get(total), bound) for cause, (now, total, bound) in saved['terms'].items()}
        row = dict(saved, terms=terms, heat_j=_get(saved['heat_j']), scale_j=tuple(map(_get, saved['scale_j'])),
                   error_j=tuple(map(_q, saved['error_j'])))
        if 'capacity_j_k' in saved:
            row['capacity_j_k'] = _q(saved['capacity_j_k'])
        if 'signed_j' in saved:
            row['signed_j'] = tuple(map(_q, saved['signed_j']))
        if 'outlet_worst' in saved:
            row['outlet_worst'] = (_get(saved['outlet_worst'][0]), saved['outlet_worst'][1])
        before[key] = row
        if support is not None:
            old[key] = _restore(support)
    return before, old


def _carry(name, kind, parts, booked, rows, match):
    """Accumulate in current first-owner orientation. Unsigned saves retain judge's additive error bound."""
    total = None
    complete = True
    for face in booked[parts[0]]:
        key = name, kind, face
        row = rows[key]
        values = tuple(booked[part][face] for part in parts)
        if row['age'] == 1:
            row['signed_j'] = values
            continue
        prior = match.before.get(key, {}).get('signed_j')
        if prior is None:
            complete = False
            continue
        if total is None:
            total = {part: {} for part in parts}
        values = tuple(now + match.sign[key]*old for now, old in zip(values, prior, strict=True))
        row['signed_j'] = values
        for part, value in zip(parts, values, strict=True):
            total[part][face] = value
    return total if complete else None


def _shares(built, inputs, certification, collar, budget, refs, states, *, lease=None, boxes=None):
    """`contact_shares` for the scored plate cells, as `contact_build.shares_certification` allows: nothing, an estimate
    or a bound. ``refs`` gets each contact's true heat in this interval, as `contact_score.reference` bounds it,
    and ``states`` what the next one goes on from. ``lease`` grows by what ``states`` takes, and the caller settles that.
    Keep only the padded bounds and displaced volume for `plate_terms` after the shell scratch lease ends."""
    from atlas_tectonics.integration.coupling.regional_inventory import _width
    from . import contact_cells, contact_score, contact_shares

    contacts = built['post_record']['layers']
    scored = set(built['group_fields']['capacity_j_k']).difference(collar)
    eligible, certified = certification
    if not scored or not eligible:
        return {}
    profiling.checkpoint('s8-contact-shares-start')

    def hold(size):
        return nullcontext() if budget is None else budget.reserve(size, category='s8-shares-scratch')

    rounds = inputs.get(None, {})
    with hold(131072*len(contacts) + (1 << 24)*bool(rounds)):
        solved = {}
        with hold(5*4*16*20*15**2*16):
            for name, row in contacts.items():
                history = row['top_history']

                def keep(layer, name=name, top=history[-1]):
                    solved[name] = (SimpleNamespace(mesh=layer.mesh, w=(layer.w[0],), right=layer.right, area=layer.area,
                                                    unit=layer.unit), *inputs[name][:2])
                    with hold(4*layer.w[0].nbytes + 65536):     # one array's text, the next one's Base64 and text, and the sums
                        states[name] = contact_score.saved(layer, top)
                        if lease is not None:
                            lease.resize(lease.count + _width(states[name]))
                refs[name] = contact_score.reference(row['layer'], list(map(_q, history)), watch=keep,
                                                     prior=row.get('score_ref'))[-1]
        # Keep the bodies covered from their construction through the final rim sums.
        bodies = {}
        if rounds:
            inner, outer = map(lambda v: float(_q(v)), next(iter(contacts.values()))['layer']['ring'])
            for cell in scored & rounds.keys():
                part, moved, (_, *bounds) = rounds[cell]
                body = contact_shares.enclosed(part, inner, outer, moved, bounds)
                if body is not None:
                    bodies[cell] = body
        entries = pieces = 0                    # `contact_cells.integrate` cuts the triangles in reach, a batch at a time
        for name, (layer, away, across) in solved.items():
            reach = layer.mesh.edges[-1]
            for right, side in enumerate(inputs[name][2]):
                into, triangles, mine = across if right else -across, 0, {cell for _, owners in side for cell, _ in owners}
                round_ = [(ring, cell) for cell in mine & bodies.keys() for ring, _ in bodies[cell].round.faces]
                entries += len(round_)+sum(len(bodies[cell].faces) for cell in mine & bodies.keys())
                for ring, owners in side:
                    if any(cell in scored and cell not in bodies for cell, _ in owners):
                        entries += 1
                        round_.append((ring, None))
                for ring, _ in round_:
                    if (ring@into).min() < reach and (ring@away).max() > -reach:
                        triangles += len(ring)-2
                pieces = max(pieces, min(triangles, contact_cells._BATCH)*(layer.mesh.mid+2))
        # The estimate for each face, and its row of owners here. Sums along rims take 512 arcs at a time.
        with hold(4096*pieces + (1500+320)*entries):
            def evaluate(cells, curved):
                faces = {}
                for name in contacts:
                    faces[name] = [[(ring, mine) for ring, owners in side
                                    if (mine := [row for row in owners if row[0] in cells and row[0] not in curved])]
                                   + [(ring, [(cell, 1)]) for cell in sorted({cell for _, owners in side for cell, _ in owners}
                                                                             & curved.keys()) for ring in curved[cell].faces]
                                   for side in inputs[name][2]]
                return contact_shares.shares(built['post_record'], solved, faces, cells, curved,
                                             {cell: rounds[cell][2][0] for cell in curved})
            found = evaluate(scored, bodies)
            # An unresolved slice on any incident contact needs the flat estimate for the entire cell.
            retry = {cell for cell in bodies if not found[None, 'cell', cell]['shares'].bound}
            if retry:
                found.update(evaluate(retry, {}))
            if not certified:
                for causes in found.values():
                    causes['shares'] = causes['shares']._replace(bound=False)
            if boxes is not None and bodies:
                pad = 2*contact_cells._CORNER*outer
                for cell, body in bodies.items():
                    points = np.concatenate(body.faces)
                    boxes[cell] = points.min(0)-pad, points.max(0)+pad, body.moved
    profiling.checkpoint('s8-contact-shares')
    return found


def _cell_background(built, collar, ln_k, returned, plate_births, *, opening=None, boxes=None):
    """What the rest of the world changes the heat of whole cells by, where `contact_build.background_gate` bounds it.

    In the collar the change is under exp(``ln_k``) K, and below the least normal number of K under -800.
    A plate's cell can get rock out of a reservoir. The rock's unsigned heat since birth only spreads, sinks or leaves:
    keep 2 M without both enclosures. Otherwise mesh, field and shares already charge the booking.
    Only the true perturbation remains, at most M and limited by diffusion from the returning rock.
    """
    if ln_k is None or ln_k >= -800.:
        return {}
    capacity = built['group_fields']['capacity_j_k']
    least = Q(sys.float_info.min)
    kelvin = Q(0) if ln_k == -math.inf else least
    found = {(None, 'cell', cell): Term(*[_q(capacity[cell])*kelvin]*2) for cell in capacity.keys() & collar.keys()}
    if returned is not None:
        total = HEAT_CAPACITY*returned
        held = Term(*[2*total+least]*2)
        found.update({(None, 'cell', cell): held for cell in plate_births})
        if total and boxes and opening and 'collar_bg_taker_box' in opening:
            from . import contact_background, contact_reach
            low, high = opening['collar_bg_taker_box']
            n = opening['layer']['age']
            # One speed allowance per box plus two for path drift.
            motion = 4*n*_q(opening['collar_bg_speed_m'])
            scale = 12*_q(opening['collar_bg_ret_max_k'])
            for cell in plate_births.keys() & boxes.keys():
                lo, hi, _ = boxes[cell]
                gap = max(np.max(lo-high), np.max(low-hi))
                room = max(0, Q(float(gap))-motion)
                tail = room**2/(16*DIFFUSED*n)
                # Exponentiate joules directly. The probability alone can underflow first.
                log_e = contact_background._up(Q(contact_background._log(_q(capacity[cell])*scale))-tail)
                energy = Q(0) if log_e <= math.log(sys.float_info.min) else Q(math.exp(log_e)*contact_reach._ROUND)
                found[None, 'cell', cell] = Term(*[min(total, energy)+least]*2)
    return found


def prepare(built, trial, rocks, cell_map, *, terms, cell_contrast_k, origin_rounding_k, share_inputs,
            certification, plate_births, budget, graph, previous=(), background_ln_k=None, lease=None):
    """Collect one opening's terms while its live face and port views are available.

    Keep unmatched rows alongside the result. Only an accepted interval's
    encoded records can be the next interval's previous input.
    ``background_ln_k`` is what `contact_build.background_gate` found. ``plate_births`` has the temperature at birth, K,
    of the plate of each scored cell outside the collar. ``graph`` is the interval's, for `contact_left_out`.
    ``score_refs`` of the result go into the contacts' records, and ``lease`` already holds them.
    """
    from . import contact_background, contact_left_out, contact_motion, contact_reach, contact_remap, contact_score
    from .contact_later_tile_bound import later_tile_terms
    from .contact_wall_bound import wall_terms

    contacts = built['post_record']['layers']
    by_name = {name: {} for name in contacts}
    name, rock, collar = trial.opening, trial.rock, trial.collar
    layer, stages = trial.outside.record, rock.sheet.stages
    # from_stage supplies at most one earlier interval. Its closing speed is non-negative.
    tops = (trial.prior_travel, rock.top) if layer['age'] else (rock.top,)
    turns = trial.outside.turns if layer['age'] else (0., rock.turned(1.))
    flows = [(stage, top, turns[i+1]-turns[i]) for i, (stage, top) in enumerate(zip(stages, tops, strict=True))]
    stock_k = trial.limits.stock_k
    some = contact_reach.first(layer, flows, stock_k=stock_k)
    fields = built['group_fields']
    # The field residual covers the whole booking this interval. Keep prior charges in judge.
    covered = Term(Q(0))
    by_name[None] = contact_reach.cell_terms(layer, flows, fields, collar, some=some)
    for causes in by_name[None].values():
        causes.update(outside=covered, streams=covered)
    refs, states, boxes = {}, {}, {}
    shares = _shares(built, share_inputs, certification, collar, budget, refs, states, lease=lease, boxes=boxes)
    plates = contact_reach.plate_terms(layer, flows, fields, rock.faces, collar, some=some, boxes=boxes)
    # A bound share and the full field residual cover what remains in an enclosed plate cell.
    # Flat retries and missing shells keep both collar-wide charges.
    for key, causes in plates.items():
        if key[2] in boxes and shares[key]['shares'].bound:
            causes.update(outside=covered, streams=covered)
    by_name[None].update(plates)
    for key, causes in shares.items():
        by_name[None].setdefault(key, {}).update(causes)
    del plates, shares
    contact_map = {}
    if certification[1]:
        left_cells, contact_map = contact_left_out.terms(contacts, name, trial, flows, some, graph, fields['capacity_j_k'])
        for key, causes in left_cells.items():
            by_name[None].setdefault(key, {}).update(causes)
    opening = by_name[name]
    opening.update(contact_reach.field_terms(name, layer, flows, trial.booked, some=some))
    for causes in opening.values():
        causes.update(outside=covered, streams=covered)
    for source in (contact_motion.timing(name, built, trial, rocks), terms):
        for key, causes in source.items():
            by_name[key[0]].setdefault(key, {}).update(causes)
    # `contact_layer.move` knows its own error only while the speed never changed.
    for contact, true in refs.items():
        found = fields['contacts'][contact]
        for kind, heat in (('crossing', 'transfer'), ('sink', 'sink')):
            if heat+'_reference_j' in true and found.get(heat+'_error_j') is None:
                off = max(abs(_q(found[heat+'_j'])-v) for v in true[heat+'_reference_j'])
                by_name[contact].setdefault((contact, kind, None), {}).setdefault('solution', Term(off))
    for key, causes in trial.stream_terms.items():
        opening.setdefault((name, 'stream', key), {}).update(causes)
    certain = contact_background.certified_terms(name, layer, trial, flows, background_ln_k)
    if not certain:
        for key in contact_background.KEPT:
            contacts[name].pop(key, None)
    returned = contacts[name].get('collar_bg_ret_k_m3') if certification[1] else None
    returned = None if returned is None else _q(returned)
    around = _cell_background(built, collar, background_ln_k if certain else None, returned, plate_births,
                              opening=contacts[name], boxes=boxes)
    del boxes
    around.update(contact_background.axis_terms(contacts, name, background_ln_k, returned))
    for key, held in around.items():
        by_name[key[0]].setdefault(key, {})['background'] = held
    for key, held in contact_map.items():
        by_name[key[0]].setdefault(key, {})['left out'] = held
    rows = contact_score.cells(built, cell_contrast_k, trial=trial,
                               origin_rounding_k=origin_rounding_k, terms=by_name[None])
    groups = {contact: contact_score.booked_rows(contact, built, trial=trial, rocks=rocks) for contact in contacts}
    for group in groups.values():
        rows.update(group)
    current = contact_remap.supports(rows, trial.rock.faces, trial.streams.ports)
    before, old = decode(previous)
    match = contact_remap.remap(rows, before, old, current, cell_map)
    tiles = _carry(name, 'tile', ('I', 'dI'), trial.booked, rows, match)
    walls = _carry(name, 'wall', ('W',), trial.booked, rows, match)
    profiling.checkpoint('s8-contact-tiles-start')
    tile_errors = later_tile_terms(name, layer, stages, tops, turns, trial.booked, rock.faces, collar,
                                   some=some, stock_k=stock_k, booked_total=tiles)
    profiling.checkpoint('s8-contact-tiles')
    # The tiles endpoint also starts the wall work.
    wall_errors, scales = wall_terms(name, layer, trial.outside, trial.near, trial.outside_patches,
                                     trial.booked, rock.faces, collar, booked_total=walls,
                                     session=getattr(trial, 'wall_session', None))
    profiling.checkpoint('s8-contact-walls')
    for errors in (tile_errors, wall_errors):
        for key, causes in errors.items():
            causes['streams'] = covered
            if key[1] == 'tile':  # Wall residuals still need the far reference's uncertainty.
                causes['outside'] = covered
            opening.setdefault(key, {}).update(causes)
    for key, causes in certain.items():
        opening.setdefault(key, {}).update(causes)
    for contact, group in groups.items():
        contact_score.finish_outputs(contact, group, by_name[contact], scales if contact == name else None)
    # Conduction needs owner order, never the corners or the solver's field.
    owners = {face: (None, cells) for face, (_, cells) in rock.faces.items()
              if any(cell in fields['capacity_j_k'] for cell, _ in cells)}
    after = None
    if any(key[1] in ('tile', 'wall') and key not in certain for key in groups[name]):
        # `background` runs after the heat step. Copies let go of the trial's mesh and patches until then.
        after = (name, layer, tuple(trial.outside.turns), trial.tiles.tiles,
                 {face: np.array(rock.faces[face][0]) for face in trial.booked['W']},
                 tuple((np.array(flow.nodes), flow.step, flow.middle, top, turn) for flow, top, turn in flows))
    # Only W changes the admissible range. The booked transfer itself is already in P.
    wall_in = {}
    for face, heat in trial.booked['W'].items():
        if heat:
            (first, _), (second, _) = rock.faces[face][1]
            wall_in[first] = wall_in.get(first, 0) - heat
            wall_in[second] = wall_in.get(second, 0) + heat
    return dict(rock_bounds_k=trial.limits.rock, wall_in_j={c: w for c, w in wall_in.items() if w},
                rows=rows, supports=current, before=match.before, lost=len(match.lost),
                missing=len(match.missing), faces=owners, background=after, plate_births=plate_births,
                score_refs=states)


def background(pending, record):
    """`contact_background` for the opening's faces without a bound, once the heat step has given the plates' offsets.

    Only an estimate: the offsets are averages of whole cells, and say nothing about rock that comes in.
    """
    from .contact_background import background_terms
    from .contact_layer import Refused

    if pending['background'] is None:
        return {}
    name, layer, turns, tiles, walls, flows = pending['background']
    offsets = record['layers'][name].get('offset_history', ())
    if len(offsets) != len(flows):
        return {}
    trial = SimpleNamespace(opening=name, outside=SimpleNamespace(turns=turns), tiles=SimpleNamespace(tiles=tiles),
                            booked={'W': walls}, rock=SimpleNamespace(faces={face: (ring, ()) for face, ring in walls.items()}))
    stages = [(SimpleNamespace(nodes=nodes, step=step, middle=middle), top, turn) for nodes, step, middle, top, turn in flows]
    try:
        found = background_terms(name, layer, trial, stages, offsets)
    except Refused:
        return {}
    return {key: {'background': causes['background']._replace(bound=False)} for key, causes in found.items()
            if key not in pending['rows'] or 'background' not in pending['rows'][key]['terms']}


def assess(pending, mesh_terms, capacity_gap_k, extra_terms):
    """Finish after projection. An unmatched support or an incomplete score cannot seed a successor."""
    from . import contact_score

    rows = pending['rows'].copy()
    for key, causes in mesh_terms.items():
        row = rows[key]
        terms = row['terms'] | causes
        terms['capacity'] = Term(row['capacity_j_k']*capacity_gap_k)
        rows[key] = dict(row, terms=terms)
    for key, causes in extra_terms.items():
        rows[key] = dict(rows[key], terms=rows[key]['terms'] | causes)
    if extra_terms:
        name = next(iter(extra_terms))[0]
        walls = rows[name, 'walls', None]
        rows[name, 'walls', None] = dict(walls, terms=walls['terms'].copy())
        contact_score.finish_outputs(name, rows, None, None)       # the walls' sum now has this cause too
    judged = contact_score.judge(rows, pending['before'], prior_unscored_mesh_k=pending.get('prior_unscored_mesh_k'))
    for key, row in judged.items():
        if not row['passed']:
            return None, f"{key} " + ', '.join(row['why'])
    return encode(judged, pending['supports']), None
