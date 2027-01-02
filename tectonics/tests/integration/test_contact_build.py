from collections import defaultdict
from contextlib import nullcontext
from fractions import Fraction as Q
from functools import cache
import copy
import hashlib
import json
import math
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, DEFAULT, patch

import numpy as np

from atlas_shared.execution.budgets import WorkBudget, _ResizableLease
from atlas_tectonics._private.codecs import mesh_tables
from atlas_tectonics._private.integration.coupling.s8_layer import _index_transfers
from atlas_tectonics._private.integration.heat import contact_build, contact_cells, contact_layer, contact_prefix, contact_shares
from atlas_tectonics._private.integration.heat.contact_build import born
from atlas_tectonics._private.integration.heat.contact_layer import CONDUCTIVITY, DURATION, HEAT_CAPACITY, Refused
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from tests.integration.test_contact_cells import inside

RING, SLICES, DEPTHS = (5711000, 6371000), 6, (0., 25000., 60000.)
SWEPT = [Q(v)*10**13 for v in (3, 8, 12, 12, 8, 3)]         # m3 through each slice in one interval of 60 m at the rim
TOP = Q(float(Q(60/float(RING[1]*DURATION))*DURATION))*RING[1]                 # 60 m at the rim, as the rates give it
ROCK = dict(duration_s=DURATION, conductivity=CONDUCTIVITY, heat_capacity=HEAT_CAPACITY)


def world(kind):
    """Two plates of half ring slabs, L and R, on either side of the plane x = 0, one motion step apart.

    Each plate has a near and a far slab in every slice. A ridge fills the near ones with new rock and pushes the same
    amount on into the far ones; at a trench the left plate's rock runs the other way and into the sink.
    """
    at = lambda depth, radius, i: np.array([depth, radius*math.cos(math.pi*(i/SLICES-.5)), radius*math.sin(math.pi*(i/SLICES-.5))])
    home, faces, rows, transfers, exchanges = {}, {}, [], [], []
    volume = Q(10)**17
    for side, plate in ((-1, 'L'), (1, 'R')):
        for i in range(SLICES):
            for row in range(2):
                cell = f'{plate}{i}{"nf"[row]}'
                home[cell] = plate
                rows.append(dict(cell_id=cell, kind='exterior', end_volume_m3=_enc(volume)))
                corners = {(a, b, c): at(side*DEPTHS[row+a], RING[b], i+c) for a in (0, 1) for b in (0, 1) for c in (0, 1)}
                middle = sum(corners.values())/8
                walls = {(0, c): f'{plate}{i}:{row}' if row or c else f'contact{i}' for c in (0, 1)}
                walls[0, 1] = f'{plate}{i}:{row+1}'
                walls |= {(2, c): f'{plate}:{i+c}:{row}' for c in (0, 1)} | {(1, c): f'{cell}:rim{c}' for c in (0, 1)}
                for (axis, end), name in walls.items():
                    ring = []
                    for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)):
                        key = [u, v]
                        key.insert(axis, end)
                        ring.append(corners[tuple(key)])
                    ring = faces[name][0] if name in faces else np.array(ring)
                    out = np.cross(ring[1]-ring[0], ring[2]-ring[0])@(ring.mean(0)-middle)
                    faces.setdefault(name, (ring, []))[1].append((cell, 1 if out > 0 else -1))
            if kind == 'ridge' or plate == 'L':
                near, far, rock = f'{plate}{i}n', f'{plate}{i}f', _enc(SWEPT[i]/(2 if kind == 'ridge' else 1))
                a, b = (near, far) if kind == 'ridge' else (far, near)
                transfers.append(dict(face_id=f'{plate}{i}:1', donor=a, receiver=b, volume_m3=rock))
                exchanges.append(dict(face_id=f'{kind}:{plate}{i}', physical_cell_id=near, volume_m3=rock, stock_id=(
                    'new'+plate if kind == 'ridge' else 'slab'), direction='supply' if kind == 'ridge' else 'export'))
    # Rock that reaches the contact's cells from elsewhere, and a cell without rock.
    exchanges.append(dict(face_id='base', physical_cell_id='R0n', volume_m3=_enc(Q(5)), stock_id='basal:b', direction='supply'))
    rows.append(dict(cell_id='empty', kind='exterior', end_volume_m3=_enc(Q(0))))
    transfers += [dict(face_id='nothing'+b, donor=a, receiver=b, volume_m3=_enc(Q(1, 10**60)))
                  for a, b in (('R0n', 'empty'), ('empty', 'R0n'))]
    stocks = [dict(stock_id=s, stock_kind=k, start_volume_m3=_enc(Q(10**18)), end_volume_m3=_enc(Q(10**18)))
              for s, k in (('newL', 'source'), ('newR', 'source'), ('slab', 'sink'), ('basal:b', 'reservoir'))]
    for stock in stocks[:2]:
        stock['stock_lineage'] = dict(kind='declared-finite-shell-birth', supply=dict(boundary_id='ridge'))
    faces['contact1'][1].reverse()                              # as if the mesh listed the right cell first
    return dict(cells=rows, transfers=transfers, selected_finite_inventory_volumes=stocks,
                trajectory=turning(-1 if kind == 'trench' else 1)), exchanges, home, faces


class Support:
    """What `build` reads of a support: two cells of one slab of `world`, cut by the slices' planes through the x axis.
    The planes turn into their places, and their normals have any length."""

    def __init__(self, cells, row, side):
        from atlas_tectonics.integration.geometry.volume import CartesianCell

        self.support_id, omega = cells[0]+'support', [Q(1, 10**13), Q(0), Q(0)]
        ends = sorted(side*DEPTHS[row+a] for a in (0, 1))
        planes = {}
        for i in {j for cell in cells for j in (int(cell[1]), int(cell[1])+1)}:
            angle = math.pi*(i/SLICES-.5)-float(omega[0]*DURATION)
            planes[f'carried:{i}'] = dict(kind='rotated-normal', normal=[_enc(Q(v)) for v in (0, -3*math.sin(angle), 3*math.cos(angle))],
                                          angular_velocity_rad_s=[_enc(v) for v in omega])
        self.row = dict(
            interval_id='i', plate_id=cells[0][0], source_key=[cells[0], 0], kind='inherited', constraints=planes,
            start_time_s=_enc(Q(0)), end_time_s=_enc(DURATION), duration_s=_enc(DURATION),
            radial_layer=dict(radius_m=_enc(Q(RING[1])), top_depth_m=_enc(Q(0)), bottom_depth_m=_enc(Q(RING[1]-RING[0]))),
            voxel=CartesianCell((Q(ends[0]), Q(-7*10**6), Q(-7*10**6)), (Q(ends[1]), Q(7*10**6), Q(7*10**6)), (Q(0),)*3).record(),
            components=[dict(logical_cell_id=cell, constraints=[[f'carried:{int(cell[1])}', 1], [f'carried:{int(cell[1])+1}', -1]])
                        for cell in cells])
        self._json = json.dumps(self.row, sort_keys=True).encode()

    def record(self):
        return self.row


def supported(graph):
    """The supports of `world`'s cells, which get their exact volumes: each slab is a slice of a disc less another."""
    supports, rows = {}, {row['cell_id']: row for row in graph['cells']}
    for side, plate in ((-1, 'L'), (1, 'R')):
        for row in (0, 1):
            volume = math.pi/2/SLICES*(RING[1]**2-RING[0]**2)*(DEPTHS[row+1]-DEPTHS[row])
            for i in range(0, SLICES, 2):
                support = Support([f'{plate}{j}{"nf"[row]}' for j in (i, i+1)], row, side)
                supports[support.support_id] = support
                for part in support.row['components']:
                    rows[part['logical_cell_id']].update(
                        support_id=support.support_id, end_volume_m3=_enc(Q(volume)),
                        end_volume_bounds_m3=[_enc(Q(volume*(1+off))) for off in (-1e-9, 1e-9)])
    return supports


def turning(left, right=0., axis=(0, 0, 1)):
    """A trajectory in which the plates turn this many times 60 m at the rim in the last interval."""
    rate = lambda times: [_enc(Q(60*times/float(RING[1]*DURATION))*v) for v in axis]
    return dict(segments=[
        dict(start_time_s=_enc(-DURATION), end_time_s=_enc(Q(0)), plate_angular_velocity_rad_s=dict(L=rate(9), R=rate(9)),
             boundary_angular_velocity_rad_s=dict(ridge=rate(9), trench=rate(9), z=rate(9))),
        dict(start_time_s=_enc(Q(0)), end_time_s=_enc(DURATION),
             plate_angular_velocity_rad_s=dict(L=rate(left), R=rate(right), X=rate(left), B=rate(2*left)),
             boundary_angular_velocity_rad_s=dict(ridge=rate(0), trench=rate(0), z=rate(0)))])


def turned(graph, plate):
    return np.array([float(_q(v)*DURATION) for v in graph['trajectory']['segments'][-1]['plate_angular_velocity_rad_s'][plate]])


def build(record, graph, exchanges, home, faces, names, walls=None, coldest=1000, **rock):
    return contact_build.build(record, graph, _index_transfers(graph, exchanges), home, faces, names, Q(coldest), walls, **rock)


def group(kind):
    return dict(group_id='g', members=[kind], age=0, birth_time_s=_enc(Q(0)), h_by_cell={}, contacts=[], layers={kind: born(
        boundary(kind, 'left' if kind == 'trench' else None), dict(L=0, R=100), RING, new_k=50)})


def boundary(kind, side=None):
    return SimpleNamespace(kind=kind, left_plate_id='L', right_plate_id='R', subducting_side=side)


@cache
def intervals(kind):
    """Two intervals in a row. Start cells of the second carry other names than the graph's."""
    graph, exchanges, home, faces = world(kind)
    first = build(group(kind), graph, exchanges, home, faces, {}, **ROCK)
    again = copy.deepcopy(first['post_record'])
    for row in again['layers'].values():
        row['shares'] = [{'old '+cell: heat for cell, heat in part.items()} for part in row['shares']]
    names = {'old '+cell: cell for cell in home}
    second = build(again, graph, exchanges, home, faces, names, **ROCK)
    return first, second


def held(entry):
    """Cell -> the joules of all contacts' shares in it."""
    found = defaultdict(Q)
    for row in entry['post_record']['layers'].values():
        for part in row['shares']:
            for cell, heat in part.items():
                found[cell] += _q(heat)
    return found


class Build(unittest.TestCase):
    def test_a_new_contact_has_the_sinking_plate_on_the_left_and_the_temperatures_of_its_rock(self):
        limits = lambda row: [_q(row['layer'][key]) for key in ('T_L', 'T_R', 'T_low', 'T_high')]
        kelvin = dict(L=1573, R=1473)
        for kind, side, plates, want in (('ridge', None, ['L', 'R'], [1573, 1473, 1473, 1600]),
                                         ('trench', 'left', ['L', 'R'], [1573, 1473, 1473, 1573]),
                                         ('trench', 'right', ['R', 'L'], [1473, 1573, 1473, 1573])):
            with self.subTest(kind=kind, side=side):
                row = born(boundary(kind, side), kelvin, RING, new_k=1600, opening=(5900000, 6000000, 100000))
                self.assertEqual((row['plates'], limits(row)), (plates, want))
                self.assertEqual((row['axis'], _q(row['turned']), row['shares']), (None, 0, [{}, {}]))
                self.assertEqual([_q(v) for v in row['layer']['opening']], [5900000, 6000000, 100000])
        with self.assertRaisesRegex(Refused, 'slide'):
            born(boundary('transform'), kelvin, RING, new_k=1600)

    def test_each_interval_uses_the_rates_of_its_own_trajectory(self):
        for kind, sign in (('ridge', 1), ('trench', -1)):
            graph, exchanges, home, faces = world(kind)
            start = build(group(kind), graph, exchanges, home, faces, None, **ROCK)
            first = start['post_record']
            slower = dict(graph, trajectory=turning(.875*sign, -.125*sign))             # same motion, both plates turning
            steady = build(first, slower, exchanges, home, faces, None, **ROCK)
            second = steady['post_record']['layers'][kind]
            changed = build(steady['post_record'], dict(graph, trajectory=turning(.625*sign, -.25*sign)), exchanges, home, faces,
                            None, **ROCK)
            other = build(json.loads(json.dumps(first)), dict(graph, trajectory=turning(.875*sign)), exchanges, home, faces, None,
                          **ROCK)
            third = other['post_record']['layers'][kind]
            with self.subTest(kind=kind):
                moved = lambda row: [float(_q(row['layer'][key])) for key in ('slowest_m', 'fastest_m', 'travel_m')]
                for row, want in ((first['layers'][kind], [60, 60, 60]), (second, [60, 60, 120]), (third, [52.5, 60, 112.5])):
                    np.testing.assert_allclose(moved(row), want, rtol=1e-15)
                self.assertNotEqual(second['layer']['profiles'], third['layer']['profiles'])
                tops = [entry['group_fields']['contacts'][kind]['top_m'] for entry in (start, other)]
                self.assertNotEqual(*tops)
                self.assertEqual(json.loads(json.dumps(third))['top_history'], tops)
                self.assertNotIn('top_history', changed['post_record']['layers'][kind])         # its third interval
                first['layers'][kind].pop('top_history')                                        # an older save
                self.assertNotIn('top_history', build(first, slower, exchanges, home, faces, None, **ROCK)[
                    'post_record']['layers'][kind])
                self.assertEqual([bool(_q(v)) for v in second['axis']], [False, False, True])
                # The right plate lies at positive x. A turn from x to y takes the contact, at positive y, to negative x.
                self.assertEqual(_q(first['layers'][kind]['turned']), 0)
                for entry, want, charge in ((steady, 7.5, 'transfer_error_j'), (changed, 22.5, 'transfer_estimate_j')):
                    self.assertAlmostEqual(float(_q(entry['post_record']['layers'][kind]['turned']))*RING[1], want*sign, 12)
                    issued = entry['group_fields']['contacts'][kind]
                    self.assertIn(charge, issued)
                    self.assertAlmostEqual(float(_q(issued['top_m'])), 60 if entry is steady else 52.5, 12)
                    self.assertLess(_q(issued['transfer_j']), 0)
                    self.assertEqual(_q(issued['sink_j']) > 0, kind == 'trench')

    def test_a_contact_whose_motion_stops_turns_round_or_tilts_is_refused(self):
        graph, exchanges, home, faces = world('trench')
        started = build(group('trench'), graph, exchanges, home, faces, None, **ROCK)['post_record']
        for row, motion, reason in ((group('trench'), turning(1), 'together'), (started, turning(1), 'together'),
                                    (group('trench'), turning(.5, .5), 'together'), (started, turning(-1, axis=(0, 1e-9, 1)), 'axis')):
            with self.subTest(motion=motion), self.assertRaisesRegex(Refused, reason):
                build(row, dict(graph, trajectory=motion), exchanges, home, faces, None, **ROCK)
        graph, exchanges, home, faces = world('ridge')
        with self.assertRaisesRegex(Refused, 'apart'):
            build(group('ridge'), dict(graph, trajectory=turning(-1)), exchanges, home, faces, None, **ROCK)

    def test_transport_and_heat_step_together_give_every_cell_its_share(self):
        for kind in ('ridge', 'trench'):
            _, _, home, faces = world(kind)
            start = {}
            for age, entry in enumerate(intervals(kind), 1):
                with self.subTest(kind=kind, age=age):
                    books = defaultdict(Q, start)
                    for (_, giver, taker), heat in entry['transfer_anomaly_j'].items():
                        books[giver] -= heat
                        books[taker] += heat
                    self.assertEqual({c: h for c, h in books.items() if h and c in home},
                                     {c: _q(h) for c, h in entry['post_record']['h_by_cell'].items()})
                    for face, heat in entry['group_fields']['flows'].items():
                        giver, taker = (cell for cell, _ in faces[face][1])
                        books[giver] -= _q(heat)
                        books[taker] += _q(heat)
                    start = held(entry)
                    self.assertEqual({c: h for c, h in books.items() if h and c in home}, start)
                    self.assertEqual(entry['post_record']['age'], age)
                    self.assertEqual(entry['post_record']['layers'][kind]['layer']['age'], age)

    def test_the_layer_warms_the_cold_side_and_sits_near_the_contact(self):
        for kind in ('ridge', 'trench'):
            left, right = intervals(kind)[1]['post_record']['layers'][kind]['shares']
            for part, sign, plate in ((left, 1, 'L'), (right, -1, 'R')):
                self.assertTrue(all(sign*_q(h) >= 0 for h in part.values()))
                near, far = (sum(abs(_q(h)) for c, h in part.items() if c[2] == row) for row in 'nf')
                self.assertGreater(near, 10*far)
                self.assertEqual({c[0] for c in part}, {plate})

    def test_the_crossing_and_the_sink_are_the_solved_ones(self):
        for kind in ('ridge', 'trench'):
            _, _, _, faces = world(kind)
            record = group(kind)['layers'][kind]['layer']
            for entry in intervals(kind):
                record, heat = contact_layer.move(record, TOP, **ROCK)
                flows, contacts = entry['group_fields']['flows'], entry['post_record']['contacts']
                self.assertEqual([[f, 1 if faces[f][1][0][0][0] == 'L' else -1] for f, _ in contacts], contacts)
                self.assertEqual(sorted(f for f, _ in contacts), [f'contact{i}' for i in range(SLICES)])
                self.assertEqual(sum(sign*_q(flows[f]) for f, sign in contacts), heat['transfer_j'])
                self.assertEqual(entry['post_record']['layers'][kind]['layer'], record)
                if kind == 'trench':
                    self.assertEqual(sum(h for k, h in entry['transfer_anomaly_j'].items() if k[2] == 'finite-stock:slab'),
                                     heat['sink_j'])

    def test_faster_rock_passes_less_at_a_ridge_and_more_at_a_trench(self):
        # New rock keeps the plates of a ridge apart; a sinking plate brings fresh cold. The end slices turn slowest.
        for kind, sign in (('ridge', -1), ('trench', 1)):
            flows = intervals(kind)[1]['group_fields']['flows']
            cross = [abs(_q(flows[f'contact{i}'])) for i in range(SLICES)]
            self.assertGreater(sign*(cross[2]/cross[0]-1), .05)
            self.assertAlmostEqual(float(cross[2]/cross[3]), 1, 9)

    def test_new_rock_comes_at_its_own_temperature_and_the_difference_from_the_solve_is_reported(self):
        entry = intervals('ridge')[0]
        _, heat = contact_layer.move(group('ridge')['layers']['ridge']['layer'], TOP, **ROCK)
        gap = Q(0)
        for right, (plate, contrast) in enumerate((('L', 50), ('R', -50))):
            came = [entry['transfer_anomaly_j'][f'ridge:{plate}{i}', f'finite-stock:new{plate}', f'{plate}{i}n']
                    for i in range(SLICES)]
            self.assertEqual(came, [rock/2*contrast*HEAT_CAPACITY for rock in SWEPT])
            gap += abs(sum(came)-heat['supply_j'][right])
        self.assertGreater(gap, 0)
        self.assertEqual(_q(entry['group_fields']['contacts']['ridge']['supply_gap_j']), gap)

    def test_rock_that_sinks_in_another_amount_than_the_solve_has_it_is_reported(self):
        graph, exchanges, home, faces = world('trench')
        area = contact_layer.moments(group('trench')['layers']['trench']['layer'])(1)
        for times in (-.5, -2):                                 # the solve swallows less than the graph sends, or more
            graph['trajectory'] = turning(times)
            found = build(group('trench'), graph, exchanges, home, faces, {}, **ROCK)['group_fields']['contacts']['trench']
            gaps = [sum(SWEPT)-_q(found['top_m'])*v for v in area]
            self.assertTrue(all((gap > 0) == (times == -.5) for gap in gaps))
            self.assertEqual(_q(found['sink_gap_j']), max(map(abs, gaps))*100*HEAT_CAPACITY)

    def test_every_face_of_a_cell_with_layer_heat_is_listed_and_other_rock_carries_none(self):
        for kind in ('ridge', 'trench'):
            graph, exchanges, _, _ = world(kind)
            rows = [(t['face_id'], t['donor'], t['receiver']) for t in graph['transfers']]
            for x in exchanges:
                ends = 'finite-stock:'+x['stock_id'], x['physical_cell_id']
                rows.append((x['face_id'], *(ends if x['direction'] == 'supply' else ends[::-1])))
            first, second = (entry['transfer_anomaly_j'] for entry in intervals(kind))
            self.assertEqual(set(second), set(rows))
            if kind == 'ridge':                                 # nothing at the start: these cells only receive
                self.assertEqual(set(first), set(rows))
            self.assertEqual((second['base', 'finite-stock:basal:b', 'R0n'], second['nothingempty', 'R0n', 'empty']), (0, 0))

    def test_what_the_walls_do_stays_in_the_ordinary_heat(self):
        graph, exchanges, home, faces = world('trench')
        first, plain = intervals('trench')
        record = copy.deepcopy(first['post_record'])
        record['Rwall'] = {'old L2n': _enc(Q(10)**22), 'old R4f': _enc(Q(-7))}
        names = {'old '+cell: cell for cell in home} | {cell: cell for cell in home}
        slab, basal = ('trench:L2', 'L2n', 'finite-stock:slab'), ('trench:L3', 'L3n', 'finite-stock:slab')
        walls = dict(W={'L2:1': Q(5), 'R1:1': Q(-8)}, dX={'contact2': Q(3)}, dI={'contact2': Q(4), 'R1:1': Q(1)},
                     dS={slab: Q(10)**20, basal: Q(-6)})
        entry = build(record, graph, exchanges, home, faces, names, walls, **ROCK)
        fields, before = entry['group_fields'], plain['group_fields']
        # The layer's own part is the same to the last digit.
        self.assertEqual(entry['post_record']['layers'], plain['post_record']['layers'])
        self.assertEqual((fields['Hmid'], fields['flows']), (before['Hmid'], before['flows']))
        self.assertEqual({f: _q(v) for f, v in fields['P'].items()}, {'L2:1': 5, 'R1:1': -7, 'contact2': 7})
        self.assertEqual({c: _q(v) for c, v in fields['DP'].items()},
                         {'L2n': 12, 'L2f': -5, 'R1n': -7, 'R1f': 7, 'R2n': -7})
        self.assertEqual({c: _q(v) for c, v in fields['Hfinal'].items()}, held(entry))
        self.assertEqual(fields['closed_faces'], ['L2:1', 'R1:1'])
        # 1.2e14 of 1.0012e17 m3 leaves L2n, and that share of its walls' heat goes with it.
        brought = float(Q(10)**22*SWEPT[2]/(Q(10)**17+SWEPT[2]))
        extra = {key: heat-plain['transfer_anomaly_j'][key] for key, heat in entry['transfer_anomaly_j'].items()}
        extra = {key: heat for key, heat in extra.items() if heat}
        self.assertEqual(set(extra), {slab, basal})
        self.assertAlmostEqual(float(extra[slab])/(1e20-brought), 1, 9)
        self.assertEqual(extra[basal], -6)
        paid = {cell: _q(v) for cell, v in fields['k'].items()}
        self.assertEqual(paid, {'L2n': extra[slab], 'L3n': -6})
        for cell in home:
            after, middle = (_q(row.get(cell, _enc(Q(0)))) for row in (entry['post_record']['h_by_cell'], fields['Hmid']))
            self.assertEqual(after+paid.get(cell, 0), middle)
        self.assertEqual({key: _q(v) for key, v in fields['K'].items()}, extra)
        self.assertEqual(fields['unpaid'], {})
        # Before the heat step it holds what it had, less what the sink has now taken in all: exactly dS.
        self.assertEqual(sum(map(_q, fields['Rpre'].values())), 10**22-7-(10**20-6))
        self.assertFalse([cell for cell in fields['Rpre'] if cell.startswith('finite-stock')])
        # The next interval starts from it. A reservoir's part is still there to come back; without dS, the sink takes nothing.
        after = dict(entry['post_record'], Rwall=dict(fields['Rpre'], **{'finite-stock:basal:b': _enc(Q(3))}))
        again = build(after, graph, exchanges, home, faces, None, **ROCK)['group_fields']
        self.assertEqual(sum(map(_q, again['Rpre'].values())), 10**22-7-(10**20-6)+3)
        self.assertGreater(_q(again['Rpre']['finite-stock:basal:b']), 2)
        self.assertEqual(set(again['K']), {slab, basal})
        self.assertEqual({key: -_q(v) for key, v in again['K'].items()}, {key: _q(v) for key, v in again['A'].items()})
        self.assertEqual((_q(fields['Rpre']['L3n']), _q(fields['Rpre']['R4f'])), (6, -7))
        self.assertAlmostEqual(float(_q(fields['Rpre']['L2n'])/(10**22-10**20)), 1, 9)
        with self.assertRaisesRegex(Refused, 'no name in the graph'):
            build(dict(record, Rwall={'lost': _enc(Q(1))}), graph, exchanges, home, faces, names, **ROCK)

    def test_ordinary_heat_that_could_run_out_is_refused_before_any_rock_moves(self):
        graph, exchanges, home, faces = world('trench')
        faces['L2:2'][1].insert(0, ('box', -1))         # a wall whose first cell is the collar's, so heat out of it comes in
        graph['cells'].extend(dict(cell_id=cell, kind='collar', end_volume_m3=_enc(size))
                              for cell, size in [('box', Q(10)**17), ('other', Q(10)**16)])
        record, capacity = group('trench'), Q(10)**17*HEAT_CAPACITY
        run = lambda coldest, **walls: build(record, graph, exchanges, home, faces, None, walls, coldest, **ROCK)
        self.assertEqual(run(300, W={'L2:2': 299*capacity})['group_fields']['P'].keys(), {'L2:2'})
        for walls in (dict(W={'L2:2': -301*capacity}), dict(W={'L2:1': 301*capacity}), dict(dX={'L2:1': -301*capacity}),
                      dict(dI={'contact2': 302*capacity}),
                      dict(dS={('trench:L2', 'L2n', 'finite-stock:slab'): 301*capacity})):
            with self.subTest(**walls), self.assertRaisesRegex(Refused, 'could run out'):
                run(300, **walls)
        # A change inside the collar is passed on. Both cells beside that face are the collar's.
        faces['inside'] = (faces['L2:2'][0], [('box', -1), ('other', 1)])
        fields = run(300, dI={'inside': 299*capacity})['group_fields']
        self.assertEqual(fields['P'], {'inside': _enc(299*capacity)})
        self.assertEqual(fields['DP'], {'box': _enc(299*capacity), 'other': _enc(-299*capacity)})
        # Combine wall and inner debits, then reverse the inner flow from the smaller cell.
        run(300, W={'L2:2': 299*capacity}, dI={'inside': capacity-1})
        with self.assertRaisesRegex(Refused, 'box could run out'):
            run(300, W={'L2:2': 299*capacity}, dI={'inside': capacity})
        with self.assertRaisesRegex(Refused, 'other could run out'):
            run(300, dI={'inside': -30*capacity})
        for name in ('W', 'dX'):
            with self.assertRaisesRegex(Refused, "isn't the plates'"):
                run(300, **{name: {'inside': Q(0)}})
        # The layer's own heat at the end counts, to the last joule.
        near = _q(run(300)['post_record']['layers']['trench']['shares'][0]['L2n'])
        run(300, dX={'contact2': 300*capacity+near-1})
        with self.assertRaisesRegex(Refused, 'L2n could run out'):
            run(300, dX={'contact2': 300*capacity+near})
        # Beyond the layer's reach this cell pays the sink but has neither an end share nor an ordinary face move.
        home['payer'] = 'L'
        graph['cells'].append(dict(cell_id='payer', kind='exterior', end_volume_m3=_enc(Q(10)**17)))
        faces['L1:2'][1].append(('payer', -faces['L1:2'][1][0][1]))
        exchanges.append(dict(exchanges[1], face_id='far', physical_cell_id='payer'))
        payment = {('far', 'payer', 'finite-stock:slab'): Q(1)}
        fields = run(300, dS=payment)['group_fields']
        self.assertEqual(_q(fields['k']['payer']), 1)
        self.assertNotIn('payer', fields['Hfinal'])
        self.assertNotIn('payer', fields['DP'])

    def test_refusals(self):
        graph, exchanges, home, faces = world('ridge')
        record = intervals('ridge')[0]['post_record']
        with self.assertRaisesRegex(Refused, 'no name in the graph'):
            build(record, graph, exchanges, home, faces, {c: None if c == 'L0n' else c for c in home}, **ROCK)
        with self.assertRaisesRegex(Refused, 'no name in the graph'):
            build(record, graph, exchanges, home, faces, {c: 'elsewhere' for c in home}, **ROCK)

    def test_colliding_faces_shared_sinks_and_missing_contacts_are_refused(self):
        for kind, plates, reason in (
                ('ridge', ['L', 'R'], 'colliding contact face'), ('trench', ['L', 'R'], 'shares its'),
                ('trench', ['R', 'L'], 'colliding contact face'), ('ridge', ['L', 'X'], 'no longer move'),
                ('ridge', ['X', 'R'], 'do not touch'), ('trench', ['L', 'X'], 'shares its'),
                ('trench', ['X', 'R'], 'do not touch'), ('trench', ['R', 'X'], 'do not touch')):
            with self.subTest(kind=kind, plates=plates):
                graph, exchanges, home, faces = world(kind)
                record = group(kind)
                record['layers'][kind]['birth_ray'] = [_enc(Q(v)) for v in (0, 1, 1)]
                record['layers']['z'] = dict(record['layers'][kind], plates=plates)
                with self.assertRaisesRegex(Refused, reason):
                    build(record, graph, exchanges, home, faces, None, **ROCK)

    def test_cells_keep_their_names_where_the_graph_has_no_others(self):
        graph, exchanges, home, faces = world('ridge')
        entry = build(intervals('ridge')[0]['post_record'], graph, exchanges, home, faces, None, **ROCK)
        self.assertEqual(entry, intervals('ridge')[1])

    def test_one_face_may_lead_into_two_sinks(self):
        graph, exchanges, home, faces = world('trench')
        graph['selected_finite_inventory_volumes'].append(dict(graph['selected_finite_inventory_volumes'][2], stock_id='deep'))
        exchanges.append(dict(exchanges[2], stock_id='deep'))
        moved = build(group('trench'), graph, exchanges, home, faces, None, **ROCK)['transfer_anomaly_j']
        _, heat = contact_layer.move(group('trench')['layers']['trench']['layer'], TOP, **ROCK)
        both = [moved['trench:L2', 'L2n', 'finite-stock:'+stock] for stock in ('slab', 'deep')]
        self.assertGreater(min(both), 0)
        self.assertEqual(sum(h for k, h in moved.items() if k[2].startswith('finite-stock')), heat['sink_j'])

    def test_layer_heat_that_rock_carries_through_the_walls_counts_in_the_shares(self):
        graph, exchanges, home, faces = world('trench')
        graph['cells'].append(dict(cell_id='box', kind='collar', end_volume_m3=_enc(Q(10)**15)))
        keys = ('in', 'L0n', 'box'), ('out', 'box', 'R5n')
        graph['transfers'] += [dict(face_id=f, donor=a, receiver=b, volume_m3=_enc(Q(10)**12)) for f, a, b in keys]
        record = group('trench')
        plain = build(record, graph, exchanges, home, faces, None, **ROCK)
        record['layers']['trench']['layer']['opening'] = [_enc(Q(v)) for v in (5900000, 6000000, 100000)]
        walls = dict(m=dict(zip(keys, (3*Q(10)**20, -Q(10)**20), strict=True)), I={}, inner_j={'box': 4*Q(10)**20})
        shut, carried = (build(record, graph, exchanges, home, faces, None, w, **ROCK) for w in (None, walls))
        whole = lambda entry: [sum(map(_q, part.values())) for part in entry['post_record']['layers']['trench']['shares']]
        self.assertEqual([a-b for a, b in zip(whole(carried), whole(shut), strict=True)], [-3*10**20, -10**20])
        self.assertEqual([carried['transfer_anomaly_j'][key] for key in keys], [3*10**20, -10**20])
        self.assertEqual([plain['transfer_anomaly_j'].get(key, 0) for key in keys], [0, 0])
        books = defaultdict(Q)
        for (_, giver, taker), heat in carried['transfer_anomaly_j'].items():
            books[giver] -= heat
            books[taker] += heat
        self.assertEqual({c: h for c, h in books.items() if h and (c in home or c == 'box')},
                         {c: _q(h) for c, h in carried['post_record']['h_by_cell'].items()})
        self.assertEqual(books['box'], 4*10**20)
        # A closed crossing and an open connector. Start from a renamed share and keep the change out of the layer.
        graph['cells'].extend(dict(cell_id=cell, kind='collar', end_volume_m3=_enc(Q(10)**15))
                              for cell in ('next', 'right'))
        faces['tile'] = (faces['L0:2'][0], [('right', -1), ('box', 1)])
        faces['open'] = (faces['L0:2'][0], [('box', 1), ('next', -1)])
        record['h_by_cell'] = {'old next': _enc(Q(13))}
        total = books['box']
        walls.update(I={'tile': Q(-7)}, dI={'tile': Q(2)}, inner_j={'box': total-12, 'next': Q(18), 'right': Q(7)})

        def joined(births=None):
            return build(record, graph, exchanges, home, faces, {'old next': 'next'}, walls, births=births, **ROCK)

        entry = joined()
        fields = entry['group_fields']
        self.assertEqual(fields['Hmid'], entry['post_record']['h_by_cell'])
        self.assertEqual(_q(fields['Hmid']['next']), 13)
        self.assertEqual(_q(fields['Hmid']['box']), total)
        self.assertEqual({c: _q(fields['Hfinal'][c]) for c in walls['inner_j']}, walls['inner_j'])
        self.assertEqual([_q(fields['flows'][f]) for f in ('tile', 'open')], [-7, 5])
        self.assertEqual(fields['closed_faces'], ['tile'])
        self.assertEqual(fields['DP'], {'right': _enc(Q(2)), 'box': _enc(Q(-2))})
        walls['I']['tile'] = Q(0)
        with self.assertRaisesRegex(Refused, 'does not balance'):
            joined()
        walls['inner_j'].update(box=total-5, right=Q(0))
        fields = joined()['group_fields']
        self.assertEqual(fields['closed_faces'], ['tile'])
        self.assertNotIn('tile', fields['flows'])
        # Conduction alone. Both collar cells still need their incident rock rows, even with zero anomaly.
        graph['transfers'] = [row for row in graph['transfers'] if row['face_id'] not in ('in', 'out')]
        graph['transfers'] += [dict(face_id='tile', donor=a, receiver=b, volume_m3=_enc(Q(1)))
                               for a, b in (('box', 'right'), ('right', 'box'))]
        right_size = 10**15 + Q(1, 7)
        graph['cells'][-1]['end_volume_m3'] = _enc(right_size)
        births = {cell: Q(0 if plate == 'L' else 100) for cell, plate in home.items()}
        births.update(box=Q(0), right=Q(200, 3), next=Q(50))
        bounds = {cell: (Q(0), Q(100)) for cell in ('box', 'next', 'right', 'L0n')}
        walls = dict(I={'tile': Q(-7)}, inner_j={'box': Q(6), 'next': Q(0), 'right': Q(7)},
                     share_bounds_k=bounds)
        entry = joined(births)
        fields = entry['group_fields']
        self.assertEqual([entry['transfer_anomaly_j']['tile', a, b]
                          for a, b in (('box', 'right'), ('right', 'box'))], [0, 0])
        self.assertEqual(_q(fields['flows']['tile']), -7)
        sizes = dict(box=10**15, next=10**15, right=right_size)
        self.assertEqual({c: _q(v) for c, v in fields['capacity_j_k'].items()},
                         {c: HEAT_CAPACITY*sizes.get(c, 10**17) for c in fields['Hfinal'].keys() | sizes.keys()})
        self.assertEqual({c: _q(v) for c, v in fields['birth_temperature_k'].items()},
                         {c: births[c] for c in fields['Hfinal'].keys() | sizes.keys()})
        self.assertEqual(fields['share_bounds_k'], {c: [_enc(Q(0)), _enc(Q(100))] for c in ('box', 'right')})
        record['layers']['trench']['layer']['opening'] = None
        with self.assertRaisesRegex(Refused, 'exactly one contact with an opening'):
            build(record, graph, exchanges, home, faces, None, dict(m={keys[0]: Q(1)}), **ROCK)

    def test_basal_return_is_mixed_before_transport_and_stays_out_of_thermal_cells(self):
        from atlas_tectonics._private.integration.coupling.s8_layer import _validate_proved_pair
        from atlas_tectonics._private.integration.heat.contact_streams import aggregate_basal, extract

        graph, exchanges, home, faces = world('trench')
        graph['cells'].append(dict(cell_id='box', kind='collar', end_volume_m3=_enc(Q(10)**15)))
        graph['selected_finite_inventory_volumes'][-1].update(
            start_volume_m3=_enc(Q(5)), end_volume_m3=_enc(Q(5)),
            stock_lineage=dict(kind='finite-basal-reservoir', physical_cell_id='block'))
        graph['native_directed_volumes'] = dict(faces=[dict(face_id='base', side='z0', upper=0)])
        exchanges[-1]['physical_cell_id'] = 'box'
        exchanges.append(dict(exchanges[-1], face_id='back', direction='export'))
        index = _index_transfers(graph, exchanges)
        streams = extract(graph, index, home, faces, {}, {'box': 0}, Q(100))
        record = dict(group('trench'), birth_time_s=_enc(Q(0)), provenance={})
        record['layers']['trench']['layer']['opening'] = [_enc(Q(v)) for v in (5900000, 6000000, 100000)]
        node = 'finite-stock:basal:b'
        incoming = {('back', 'box', node): Q(10)}
        basal = aggregate_basal(streams, index, record, {'trench': incoming}, incoming_error_j={})
        walls = dict(m=incoming, basal=basal, I={}, inner_j={'box': Q(-5)})
        entry = contact_build.build(record, graph, index, home, faces, None, Q(1000), walls, **ROCK)
        post = entry['post_record']
        self.assertEqual(_q(post['h_by_cell'][node]), 5)
        self.assertEqual(post['basal_by_lineage'], basal.basal_by_lineage)
        self.assertEqual(entry['transfer_anomaly_j']['base', node, 'box'], 5)
        self.assertEqual(_q(entry['group_fields']['Hmid']['box']), -5)
        for key in ('Hmid', 'Hfinal', 'capacity_j_k'):
            self.assertNotIn(node, entry['group_fields'][key])
        proof = _validate_proved_pair({}, entry, valid_keys=index[4], dup_keys=index[5], geom_kinds=index[1])
        self.assertIsInstance(proof, tuple, proof)
        self.assertEqual(proof[6], {node})

    def test_heat_that_leaves_with_rock_at_zero_is_charged(self):
        for kind, left, drift in (('trench', -2, -1), ('ridge', 2, 1.5)):       # the contact moves over the base too
            with self.subTest(kind=kind):
                graph, exchanges, home, faces = world(kind)
                graph['trajectory'] = turning(left, left+(1 if kind == 'trench' else -1))
                cuts = {}
                run = lambda: build(group(kind), graph, exchanges, home, faces, None, cuts=cuts, **ROCK)
                charge = lambda: _q(run()['group_fields']['contacts'][kind]['left_out_j'])/HEAT_CAPACITY
                plain = charge()                    # five m3 come in from the base, and next to nothing from an empty cell
                self.assertAlmostEqual(float(plain)/500, 1, 9)
                graph['cells'].append(dict(cell_id='box', kind='collar', end_volume_m3=_enc(Q(10)**15)))
                graph['transfers'].append(dict(face_id='in', donor='L0n', receiver='box', volume_m3=_enc(Q(7))))
                self.assertAlmostEqual(float(charge()-plain)/1400, 1, 9)        # the collar's own limit isn't known here
                # A matching volume alone cannot identify an exit. The two turns use opposite rims.
                rim = 'L0n:rim0' if left > 0 else 'L0n:rim1'
                ring, owners = faces[rim]
                turn = turned(graph, 'L')
                rock = owners[0][1]*contact_cells.carried_with_error(turn, ring)[0]
                self.assertGreater(rock, 1e6)
                exchanges.append(dict(face_id='out', physical_cell_id='L0n', volume_m3=_enc(Q(rock)+5), stock_id='basal:b',
                                      direction='export'))
                self.assertAlmostEqual(float(charge()-plain)/(400*(rock+5)+1400), 1, 9)      # and it may have been elsewhere
                cuts['L0n', 'finite-stock:basal:b'] = rim
                near = 100*contact_cells.left_out(run()['post_record']['layers'][kind]['layer'], np.array([-1., 0, 0]), turn,
                                                  turn/left*drift, [ring])[0]
                self.assertLess(near, 50*rock)
                self.assertAlmostEqual(float(charge()-plain)/(4*(near+500)+1400), 1, 4)     # and 5 m3 the face doesn't explain
                cuts.clear()
                for lost in ('L0n:rim', ''):        # that face has gone, or all of them, as where no rock is left
                    for name in [name for name, (_, cells) in faces.items() if [cell for cell, _ in cells] == ['L0n']]:
                        if name.startswith(lost):
                            del faces[name]
                    self.assertAlmostEqual(float(charge()-plain)/(400*(rock+5)+1400), 1, 9)

    def test_what_a_cut_hides_and_which_cells_can_feel_it(self):
        """Rock may turn through a cut both ways, whatever its net volume says, and only near cells can notice."""
        for left in -2, 2:
            graph, exchanges, home, faces = world('trench')
            graph['trajectory'] = turning(left, left+1)
            rims = {way: f'L0n:rim{way}' for way in (0, 1)}
            most = lambda rim, out: contact_cells.left_out(run()['post_record']['layers']['trench']['layer'], np.array([-1., 0, 0]),
                                                      turned(graph, 'L'), turned(graph, 'R'), [faces[rim][0]], out)
            cuts, run = {}, lambda: build(group('trench'), graph, exchanges, home, faces, None, cuts=cuts, **ROCK)

            def read():
                fields = run()['group_fields']
                cells = {cell: float(_q(heat)/HEAT_CAPACITY)/100 for cell, heat in fields['left_out_cells_j'].items()}
                return float(_q(fields['contacts']['trench']['left_out_j'])/HEAT_CAPACITY)/100, cells
            plain, felt = read()
            self.assertAlmostEqual(plain, 5, 6)
            for rim in rims.values():
                ring, owners = faces[rim]
                rock = owners[0][1]*contact_cells.carried_with_error(turned(graph, 'L'), ring)[0]
                both, back = most(rim, owners[0][1])
                cuts.clear()
                cuts['L0n', 'finite-stock:basal:b'] = rim           # nobody issued any rock here, though it turns through
                charge, cells = read()
                self.assertAlmostEqual((charge-plain)/(2*(both+abs(rock))), 1, 7)       # gone, and it may come back
                came = abs(rock)+back                           # what leaves takes nothing from the rest
                self.assertAlmostEqual(back/both, int(rock < 0), delta=.05)     # but for the strip that the contact swept
                self.assertAlmostEqual((cells['L0n']-felt.get('L0n', 0))/came, 1, 7)
                self.assertLess(cells['L4n']-felt.get('L4n', 0), 1e-6*came)        # too far from that face
                # Rock issued both ways: the turn only explains one of them, less 1000005 m3. The two don't cancel.
                there, here = ('export', 'supply') if rock > 0 else ('supply', 'export')
                pair = [dict(face_id=way, physical_cell_id='L0n', volume_m3=_enc(Q(v)), stock_id='basal:b', direction=way)
                        for way, v in ((there, abs(rock)+5+1e6), (here, 1e6))]
                exchanges += pair
                charge, cells = read()
                pool = both+2e6+5
                again = min(pool, float(_q(pair[there != 'export']['volume_m3'])))
                self.assertAlmostEqual((charge-plain)/(2*(pool+again)), 1, 5)
                came = back+2e6+5+min(pool+again, float(_q(pair[there == 'export']['volume_m3'])))
                self.assertAlmostEqual((cells['L0n']-felt.get('L0n', 0))/came, 1, 4)
                del exchanges[-2:]
            cuts.clear()
            cuts['L0n', 'finite-stock:basal:b'] = None              # a cut in pieces: nobody knows
            fields = run()['group_fields']
            self.assertNotIn('left_out_j', fields['contacts']['trench'])
            self.assertNotIn('left_out_cells_j', fields)

    def asked(self, *case, walls=None, **more):
        """What `build` asks `_left_out`, by name, to ask again with changes."""
        seen, real = [], contact_build._left_out
        with patch.object(contact_build, '_left_out', lambda *a: seen.append(copy.deepcopy(a)) or real(*a)):
            build(*case, None, walls, **more, **ROCK)
        args = dict(zip(('layers', 'where', 'faces', 'home', 'booked', 'rocks', 'cuts', 'strayed', 'stretch', 'opening'), *seen, strict=True))
        for row in args['layers'].values():
            row.pop('left_out', None)
        return args

    def test_rock_from_a_reservoir_may_miss_the_whole_contrast_far_from_the_contact(self):
        graph, exchanges, home, faces = world('trench')
        args = self.asked(group('trench'), graph, exchanges, home, faces)
        args['rocks'] = {('up', 'finite-stock:basal:b', 'R0f'): Q(5)}           # 25 km from the contact
        found, feels = contact_build._left_out(*args.values())
        self.assertAlmostEqual(found['trench'][0], 500, 6)
        self.assertAlmostEqual(feels('R0f', 1e17), 500, 6)
        self.assertLess(feels('L0f', 1e17), 1e-100)

    def test_what_a_reservoir_got_may_come_back_and_go_on_into_another(self):
        graph, exchanges, home, faces = world('trench')
        graph['trajectory'] = turning(-2, -1)
        a, b, rim = 'finite-stock:A', 'finite-stock:B', None
        turn = turned(graph, 'L')
        for rim in ('L0n:rim0', 'L0n:rim1'):
            ring, owners = faces[rim]
            rock = owners[0][1]*contact_cells.carried_with_error(turn, ring)[0]
            if rock > 0:
                break
        args = self.asked(group('trench'), graph, exchanges, home, faces)
        for cell in ('R0n', 'R5n'):                             # as if the collar's
            del args['home'][cell]
        cut, out = {('L0n', a): rim}, {('out', 'L0n', a): Q(rock)}
        lost = 100*contact_cells.left_out(args['layers']['trench']['layer'], np.array([-1., 0, 0]), turn, turned(graph, 'R'), [ring])[0]
        self.assertLess(lost, 50*rock)
        lost += 100*float(contact_cells.carried_with_error(turn, ring)[1])

        def ask(rocks, cuts=cut):
            now = copy.deepcopy(args) | dict(rocks=rocks, cuts=cuts)
            found, feels = contact_build._left_out(*now.values())
            kept = now['layers']['trench']['left_out']
            return found['trench'][0], feels, {s: float(_q(v)/HEAT_CAPACITY) for s, v in kept['stocks'].items()}, kept['sides']
        found, _, stocks, _ = ask(out)
        self.assertAlmostEqual(found/(4*lost), 1, 6)            # out and back, and once more as what A holds may leave there
        self.assertAlmostEqual(stocks[a]/(2*lost), 1, 6)
        found, _, stocks, _ = ask(out | {('out', 'L0n', a): Q(rock)+Q(10)**12})
        self.assertAlmostEqual(found/(4*(lost+1e14)), 1, 6)
        # It returns to a cell with no name for its supply at most as much as it got, whichever route comes first.
        back, before = {('ret', a, 'R0n'): Q(10)**12}, ask(out)[1]('R0n', 1e17)
        for rocks in (back | out, out | back):
            _, feels, stocks, sides = ask(rocks)
            self.assertAlmostEqual((feels('R0n', 1e17)-before)/(2*lost), 1, 6)
            self.assertLess(feels('R5n', 1e17), 1e-100*1e19)
            self.assertAlmostEqual(feels('R0n', 1.), 300, 6)    # each of its three parts is at most the whole contrast
        self.assertFalse(sides[f'R return {a} R0n'][2])
        # Through a cut it comes in at the cut.
        _, _, _, sides = ask(out | {('ret', a, 'L0n'): Q(1000)})
        row = sides[f'L return {a} L0n']
        self.assertAlmostEqual(float(_q(row[0])/HEAT_CAPACITY), 1e5, 3)
        self.assertEqual((row[1], row[2]), ([ring.min(0).tolist(), ring.max(0).tolist()], False))
        # From A into the collar and on into B: B gets what the layer sends there itself, and what may come from A.
        _, _, stocks, _ = ask(out | back | {('on', 'R0n', b): Q(10)})
        self.assertAlmostEqual(stocks[b], 2000, 5)
        # The same from where the layer itself can't be: then it all came from A.
        del args['home']['R0f']
        _, _, stocks, _ = ask(out | {('on', 'R0f', b): Q(10)})
        self.assertAlmostEqual(stocks[b], 1000, 5)
        far = {('L5f', b): 'L5f:rim0'}                         # where the layer itself hasn't come
        there = faces['L5f:rim0']
        rock = there[1][0][1]*contact_cells.carried_with_error(turn, there[0])[0]
        way = {('on', 'L5f', b) if rock > 0 else ('on', b, 'L5f'): Q(abs(rock))}
        plain = ask(out | way, cut | far)[2][b]
        self.assertAlmostEqual(ask(out | way | {('both', 'L5f', b): Q(10)}, cut | far)[2][b]-plain, 2000 if rock < 0 else 1000, 3)
        # A ridge has nothing to do with the collar's cells, but its heat may leave from there, too.
        _, _, stocks, _ = ask({('on', 'R0n', b): Q(10), ('cut', 'R5n', b): Q(10)}, {('R5n', b): 'R5n:rim0'})
        self.assertAlmostEqual(stocks[b], 4000, 5)

    def test_a_gap_smaller_than_the_volumes_can_show_is_not_lost(self):
        graph, exchanges, home, faces = world('trench')
        graph['trajectory'] = turning(-600, -599)
        args = self.asked(group('trench'), graph, exchanges, home, faces)
        ring, owners = faces['L0n:rim0']
        rock = owners[0][1]*contact_cells.carried_with_error(turned(graph, 'L'), ring)[0]
        self.assertGreater(abs(rock), 2**40)
        ends = ('L0n', 'finite-stock:A') if rock > 0 else ('finite-stock:A', 'L0n')
        gaps = []
        for more in (Q(0), Q(1, 2**14)):
            now = copy.deepcopy(args) | dict(rocks={('cut', *ends): Q(abs(rock))+more}, cuts={('L0n', 'finite-stock:A'): 'L0n:rim0'})
            contact_build._left_out(*now.values())
            sides = now['layers']['trench']['left_out']['sides']
            gaps.append(next(_q(row[0]) for label, row in sides.items() if ' gap ' in label)/HEAT_CAPACITY)
        self.assertAlmostEqual(float(gaps[1]-gaps[0]), 100/2**14, 9)
        self.assertGreater(gaps[0], 0)                          # what rounding can hide

    def test_plates_that_turn_almost_alike_keep_their_difference(self):
        graph, _, home, faces = world('trench')
        rates = graph['trajectory']['segments'][-1]['plate_angular_velocity_rad_s']
        rates.update((plate, [_enc(Q(v)) for v in (0, 0, way*(Q(2)-k*Q(1, 2**52))/2**52)])
                     for plate, way, k in (('L', -1, 1), ('X', -1, 2), ('R', 1, 1)))
        duration = float(DURATION)                              # as the flow's stage has it
        self.assertEqual(*(float(_q(rates[plate][2]))*duration for plate in 'LX'))              # floats would lose it
        row = group('trench')['layers']['trench']
        one, two = (contact_build.motion(dict(row, plates=[plate, 'R']), graph, {
            cell: plate if at == 'L' else at for cell, at in home.items()}, faces, duration)[5][0] for plate in 'LX')
        self.assertEqual(two[2]-one[2], Q(1, 2**104)*DURATION)

    def test_a_reservoir_that_got_nothing_is_still_known(self):
        graph, exchanges, home, faces = world('trench')
        a = 'finite-stock:A'
        args = self.asked(group('trench'), graph, exchanges, home, faces)
        still = [np.array([Q(0)]*3)]*2
        first = args | dict(rocks={}, cuts={('L0n', a): 'L0n:rim0'}, where={'trench': (args['where']['trench'][0], still)})
        contact_build._left_out(*first.values())
        layers = first['layers']
        self.assertEqual(layers['trench']['left_out']['stocks'], {a: _enc(Q(0))})
        layers['trench']['layer']['age'] = 2
        later = args | dict(layers=layers, rocks={('back', a, 'box'): Q(7)}, cuts={})
        self.assertEqual(contact_build._left_out(*later.values())[1]('box', 1e15), 0)

    def test_a_crossing_counts_the_turn_and_the_blocks_walls(self):
        graph, exchanges, home, faces = world('ridge')
        args = self.asked(group('ridge'), graph, exchanges, home, faces)
        args['rocks'], args['stretch'] = {('up', 'finite-stock:basal:b', 'R0f'): Q(10)**9}, .5
        ask = lambda **new: (contact_build._left_out(*(now := copy.deepcopy(args) | new).values())[0]['ridge'], now['layers'])
        (sunk, crossed), layers = ask()
        moved = float(_q(layers['ridge']['left_out']['turned_m']))
        self.assertGreater(moved, 0)
        most = float(_q(layers['ridge']['layer']['T_high'])-_q(layers['ridge']['layer']['T_low']))
        self.assertAlmostEqual(sunk/(most*1e9*math.exp(.5)), 1, 8)
        weigh = lambda moved: (2-math.exp(-.5)+moved/RING[1]/(2*math.pi))
        self.assertAlmostEqual(crossed/(sunk*weigh(moved)), 1, 9)
        cut = {('L0f', 'finite-stock:A'): 'L0f:rim0', ('box', 'finite-stock:A'): 'R3f:rim0'}
        area = sum(np.linalg.norm(contact_cells.areas([faces[face][0]]), axis=1).sum() for face in cut.values())
        walls = 2*float(contact_layer.DIFFUSED)*most*area/(2*math.pi*RING[0])
        (sunk, crossed), layers = ask(cuts=cut)
        self.assertAlmostEqual((crossed-sunk*weigh(moved))/walls, 1, 4)
        kept = copy.deepcopy(layers)
        for cuts, times in ((cut, 2), ({}, 1)):                 # the walls count again only if they are still there
            later = copy.deepcopy(kept)
            later['ridge']['layer']['age'] = 2
            (sunk, crossed), layers = ask(layers=later, cuts=cuts)
            self.assertAlmostEqual((crossed-sunk*weigh(2*moved))/walls, times, 4)
            self.assertAlmostEqual(float(_q(layers['ridge']['left_out']['walls_m2']))/area, times, 12)
        later['ridge']['layer']['opening'] = [_enc(Q(v)) for v in (5900000, 6000000, 100000)]
        self.assertIsNone(ask(layers=later)[0][1])              # nobody knows it at a ridge's opening

    def test_the_crossing_of_an_opening_trench_counts_all_that_moves_and_the_blocks_walls(self):
        graph, exchanges, home, faces = world('trench')
        args = self.asked(group('trench'), graph, exchanges, home, faces)
        layer = args['layers']['trench']['layer']
        layer['opening'] = [_enc(Q(v)) for v in (5853500, 6191000, 300000)]
        outside = lambda base=5891000, moves=60., total=60.: SimpleNamespace(moves=moves, total_moves=total, interior=SimpleNamespace(
            middle=(base+150000., 0., 0.), step=(150000., 150000., 150000.)))
        args.update(rocks={('up', 'finite-stock:basal:b', 'R0f'): Q(10)**9}, stretch=.5, strayed=60., opening=(outside(), 0.))

        def ask(**new):
            now = copy.deepcopy(args) | new
            return contact_build._left_out(*now.values())[0]['trench'], now['layers']
        (sunk, (now, since)), kept = ask()
        self.assertEqual(now, since)                            # so far they are the same
        self.assertAlmostEqual(sunk/(1e11*math.exp(.5)), 1, 8)
        # What the sheet's edges, the shells and each wall send, by hand from the lengths in km.
        km, spread, pi = 1000., float(contact_layer.DIFFUSED), math.pi
        moved = float(_q(kept['trench']['left_out']['turned_m']))
        near = 5872.25*km

        def by_hand(tilt, lost, went=60., rolled=moved, age=1):
            turn, went = rolled/RING[1], math.sqrt(3)*went
            sec, tan = 1/math.cos(tilt), math.tan(tilt)
            side = 6191*tan                                     # km that the opening's top is off the block's middle
            area = (300*300+18.75*281.25)*sec*km**2
            far = math.hypot(6191*sec, 150)*km
            shells = 2*area*(RING[1]/(RING[1]**2-far**2)+RING[0]**2/near/(near**2-RING[0]**2))
            under = 300*km*(1/pi+math.sin(tilt))*sec*math.log(337.5/18.75)
            beside = 2*37.5*300*km**2*area/(2*pi*((150-side)*km)**3)
            base = (150*km/pi*(math.log(1+((150+side)/18.75)**2)+math.log(1+((150+side)/300)**2))
                    + (sec+tan)*math.hypot(150+side, 300)*km)
            ends = 2*(((sec+tan)/4+sec/2)*math.hypot(37.5, 150+side)*km+37.5*300*km/(2*pi)*(1/281.25+1/300))
            round_ = (2*37.5*300+2*300*300)*km/(2*pi*5853.5)
            still = age*100*spread*(shells+under+beside+base+ends+round_)
            if not lost:
                return still
            rim = (300+600*sec+2*18.75*math.hypot(sec, 1)+262.5)*km
            path = went+rolled+6191*km*sec**2*tan*turn
            wide = math.sqrt(6*lost/(2*pi*100*rim))
            edge = path*(100*(rim*wide+6*wide**2)+6*lost/(2*pi*wide))
            return (2+(turn+went/near)/(2*pi))*lost+edge+still
        for tilt in (0., .02):                                  # a turned trench comes nearer to the walls
            (_, (at, _)), _ = ask(opening=(outside(), tilt))
            self.assertAlmostEqual(at/by_hand(tilt, sunk), 1, 9)
            (none, (at, _)), _ = ask(opening=(outside(), tilt), rocks={})
            self.assertEqual(none, 0)
            self.assertAlmostEqual(at/by_hand(tilt, 0), 1, 9)
        later = copy.deepcopy(kept)
        later['trench']['layer']['age'] = 2
        (sunk, (now, since)), kept = ask(layers=later, opening=(outside(moves=40., total=100.), 0.), strayed=100.)
        ever = float(_q(kept['trench']['left_out']['turned_m']))
        self.assertGreater(ever, moved)
        self.assertAlmostEqual(now/by_hand(0., sunk, 40.), 1, 9)                # all that was ever left out can cross now
        self.assertAlmostEqual(since/by_hand(0., sunk, 100., ever, 2), 1, 9)
        for opening in (None, (outside(5853500), 0.), (outside(), .025)):       # a block without height, a trench past its corner
            (sunk, crossed), _ = ask(opening=opening)
            self.assertGreater(sunk, 0)
            self.assertIsNone(crossed)
        ridge = copy.deepcopy(args['layers'])
        ridge['trench']['layer']['kind'] = 'ridge'
        self.assertIsNone(ask(layers=ridge)[0][1])
        nothing = copy.deepcopy(args['layers'])
        nothing['trench']['layer'].update(T_high=layer['T_low'])
        self.assertEqual(ask(layers=nothing)[0], (0, (0, 0)))

    def test_heat_on_a_path_and_heat_from_a_reservoir_stay_apart(self):
        graph, exchanges, home, faces = world('trench')
        graph['cells'].append(dict(cell_id='box', kind='collar', end_volume_m3=_enc(Q(10)**15)))
        graph['transfers'] += [dict(face_id='on', donor=x, receiver=y, volume_m3=_enc(Q(7))) for x, y in (('L0n', 'R0n'), ('box', 'R1n'))]
        first = build(group('trench'), graph, exchanges, home, faces, None, cuts={}, **ROCK)
        second = build(copy.deepcopy(first['post_record']), graph, exchanges, home, faces, None, cuts={}, **ROCK)
        one, two = (entry['post_record']['layers']['trench']['left_out']['sides'] for entry in (first, second))
        paths = {'R astray': True, 'R astray anywhere': False, 'R supply R0n': False}
        for sides in (one, two):
            self.assertEqual({label: row[2] for label, row in sides.items()}, paths)
        for label in paths:
            self.assertAlmostEqual(float(_q(two[label][0])/_q(one[label][0])), 2, 9)

    def test_nobody_knows_later_than_two_intervals_or_where_the_contact_sweeps_too_much(self):
        record, graph, exchanges, home, faces = self.two()
        args = self.asked(record, graph, exchanges, home, faces)
        args['cuts'] = {('L0n', 'finite-stock:A'): 'L0n:rim0'}
        done = copy.deepcopy(args)
        found, feels = contact_build._left_out(*done.values())
        self.assertEqual(set(found), {'trench', 'ridge'})
        plain, grown = (contact_build._left_out(*(copy.deepcopy(args) | dict(stretch=s)).values())[1]('nowhere', 1.) for s in (0., .5))
        self.assertAlmostEqual(grown/plain, math.exp(.5), 9)
        old = {name: dict(row, layer=dict(row['layer'], age=2)) for name, row in done['layers'].items()}
        turns = lambda end: (end[0], [turn+np.array([0, 0, Q(8, 5)]) for turn in end[1]])
        for change in (dict(layers=dict(old, ridge=dict(old['ridge'], layer=dict(old['ridge']['layer'], age=3)))),
                       dict(layers=dict(old, ridge={k: v for k, v in old['ridge'].items() if k != 'left_out'})),
                       dict(layers=old, cuts=dict.fromkeys(args['cuts'])), dict(layers=old, strayed=None),
                       dict(layers=old, where={name: turns(end) for name, end in args['where'].items()}),
                       dict(layers=old, where=args['where'] | dict(trench=turns(args['where']['trench'])))):   # the ridge comes first
            now = copy.deepcopy(args | change)
            self.assertEqual(contact_build._left_out(*now.values()), (None, None))
            self.assertFalse(any('left_out' in row for row in now['layers'].values()))
        now = copy.deepcopy(args | dict(layers=old))
        self.assertIsNotNone(contact_build._left_out(*now.values())[0])

    def two(self):
        """L sinks under R in the lower slices and spreads from B in the upper ones."""
        graph, exchanges, home, faces = world('trench')
        graph['selected_finite_inventory_volumes'] += world('ridge')[0]['selected_finite_inventory_volumes'][:2]
        exchanges += [row for row in world('ridge')[1] if row['physical_cell_id'][1:] in ('3n', '4n', '5n')]
        home |= {cell: 'B' for cell in home if cell[0] == 'R' and cell[1] in '345'}
        record = group('trench')
        record['layers']['ridge'] = dict(group('ridge')['layers']['ridge'], plates=['L', 'B'])
        graph['trajectory'] = turning(-20, -19)
        graph['trajectory']['segments'][-1]['plate_angular_velocity_rad_s']['B'] = turning(-21)['segments'][-1][
            'plate_angular_velocity_rad_s']['L']
        return record, graph, exchanges, home, faces

    def test_heat_booked_for_one_layer_is_still_missing_from_the_other(self):
        record, graph, exchanges, home, faces = self.two()
        graph['cells'].append(dict(cell_id='box', kind='collar', end_volume_m3=_enc(Q(10)**15)))
        graph['transfers'] += [dict(face_id='in', donor='L4n', receiver='box', volume_m3=_enc(Q(10**9))),
                               dict(face_id='back', donor='box', receiver='L4n', volume_m3=_enc(Q(10**9)))]
        record['layers']['trench']['layer']['opening'] = [_enc(Q(v)) for v in (5900000, 6000000, 100000)]
        walls = dict(m={('in', 'L4n', 'box'): Q(0), ('back', 'box', 'L4n'): Q(0)}, I={}, inner_j={'box': Q(0)})
        lost = []
        for w in (None, walls):
            args = self.asked(record, graph, exchanges, home, faces, walls=w)
            self.assertEqual(contact_build._left_out(*copy.deepcopy(args).values()), (None, None))      # collar walls from elsewhere
            lost.append({name: heat for name, (heat, _) in contact_build._left_out(*(args | dict(strayed=0.)).values())[0].items()})
        # L4n touches both contacts' planes. Its rock takes the layers of both, and only the trench's are booked, at nought.
        self.assertAlmostEqual((lost[0]['trench']-lost[1]['trench'])/4e11, 1, 8)
        self.assertEqual(lost[0]['ridge'], lost[1]['ridge'])
        self.assertGreater(lost[1]['ridge'], 4e9*50)

    def test_a_cut_counts_where_the_layer_has_not_come_and_then_holds_next_to_nothing(self):
        graph, exchanges, home, faces = world('trench')
        cut = {('L0f', 'finite-stock:basal:b'): 'L0f:rim0'}
        run = lambda cuts: build(group('trench'), graph, exchanges, home, faces, None, cuts=cuts, **ROCK)['group_fields']
        self.assertNotIn('L0f', group('trench')['layers']['trench']['shares'][0])
        self.assertIn('left_out_cells_j', run(cut))
        self.assertNotIn('left_out_cells_j', run(dict.fromkeys(cut)))       # in pieces: nobody knows
        plain, charged = (float(_q(run(cuts)['contacts']['trench']['left_out_j'])/HEAT_CAPACITY) for cuts in ({}, cut))
        # The layer isn't there, but nobody issued the rock that turns through.
        self.assertAlmostEqual((charged-plain)/(200*abs(contact_cells.carried_with_error(turned(graph, 'L'), faces['L0f:rim0'][0])[0])), 1, 3)

    def test_what_was_lost_before_still_counts(self):
        graph, exchanges, home, faces = world('trench')
        cuts = {('L0n', 'finite-stock:basal:b'): 'L0n:rim0'}
        run = lambda record: build(record, graph, exchanges, home, faces, None, cuts=cuts, **ROCK)
        heat = lambda built: _q(built['group_fields']['contacts']['trench']['left_out_j'])
        first = run(group('trench'))
        kept = json.loads(json.dumps(first['post_record']['layers']['trench']['left_out']))
        self.assertAlmostEqual(float(_q(kept['all_j'])/heat(first)), 1, 9)
        self.assertGreater(_q(kept['turned_m']), 0)
        old = group('trench')
        old['layers']['trench']['layer']['age'] = 1
        fields = run(old)['group_fields']                                   # an earlier interval, and nobody knows
        self.assertNotIn('left_out_j', fields['contacts']['trench'])
        self.assertNotIn('left_out_cells_j', fields)
        old['layers']['trench']['left_out'] = dict(all_j=_enc(Q(0)), turned_m=_enc(Q(0)), walls_m2=_enc(Q(0)))
        torn = build(old, graph, exchanges, home, faces, None, cuts=dict.fromkeys(cuts), **ROCK)
        self.assertNotIn('left_out', torn['post_record']['layers']['trench'])       # nor will anybody later
        alone = run(old)
        old['layers']['trench']['left_out'] = kept
        both = run(old)
        self.assertAlmostEqual(float((heat(both)-heat(alone))/heat(first)), 1, 9)
        cells = [entry['group_fields']['left_out_cells_j'] for entry in (alone, both, first)]
        self.assertAlmostEqual(float((_q(cells[1]['L0n'])-_q(cells[0]['L0n']))/_q(cells[2]['L0n'])), 1, 9)
        self.assertLess(_q(cells[1].get('L4n', _enc(Q(0)))), 1e-3*float(_q(cells[1]['L0n'])))
        moved = [_q(entry['post_record']['layers']['trench']['left_out']['turned_m']) for entry in (first, alone, both)]
        self.assertEqual(moved, [moved[0], moved[0], 2*moved[0]])           # the same turn again
        sides = [entry['post_record']['layers']['trench']['left_out']['sides'] for entry in (first, alone, both)]
        self.assertEqual(len({frozenset(row) for row in sides}), 1)         # by the same names
        for label in sides[0]:
            self.assertAlmostEqual(float(sum(_q(row[label][0]) for row in sides[:2])/_q(sides[2][label][0])), 1, 9)

    def test_a_turn_that_both_plates_share_brings_old_losses_nearer(self):
        # Seen from each other the plates move the same in both worlds. The side where heat was lost stays in space.
        def reaches(shared, path):
            graph, exchanges, home, faces = world('trench')
            graph['trajectory'] = turning(shared-1, shared)
            old = group('trench')
            old['layers']['trench']['layer']['age'] = 1
            ring = faces['L0n:rim0'][0]
            box = np.array([ring.min(0), ring.max(0)])+[60000, 0, 0]       # so far off that only a turn brings it here
            old['layers']['trench']['left_out'] = dict(all_j=_enc(Q(0)), turned_m=_enc(Q(0)), walls_m2=_enc(Q(0)), sides={
                'L old': [_enc(Q(10)**22), box.tolist(), path]})
            fields = build(old, graph, exchanges, home, faces, None, cuts={}, **ROCK)['group_fields']
            return float(_q(fields['left_out_cells_j'].get('L0n', _enc(Q(0)))))
        for path in (False, True):
            self.assertGreater(reaches(-1000, path), 1e3*reaches(1, path))

        def met(shared):                                        # a cell 25 km away, by the contact's own distance
            graph, exchanges, home, faces = world('trench')
            graph['trajectory'] = turning(shared-1, shared)
            args = self.asked(group('trench'), graph, exchanges, home, faces)
            args['layers']['trench']['layer']['age'] = 2
            args['layers']['trench']['left_out'] = dict(all_j=_enc(Q(0)), turned_m=_enc(Q(0)), walls_m2=_enc(Q(0)), sides={
                'L old': [_enc(Q(10)**22), [[-1e9]*3, [1e9]*3], True]})
            return contact_build._left_out(*args.values())[1]('L0f', 1e17)
        self.assertAlmostEqual(met(-1000)/float(Q(10)**22/HEAT_CAPACITY), 1, 6)
        self.assertLess(met(1), 1e-50)

    def test_a_cut_that_carries_what_the_turn_says_has_no_gap_even_if_the_route_is_booked(self):
        graph, exchanges, home, faces = world('trench')
        cut, name = ('L0n', 'finite-stock:basal:b'), 'L0n:rim1'
        turn, (ring, owners) = turned(graph, 'L'), faces['L0n:rim1']
        rock = owners[0][1]*contact_cells.carried_with_error(turn, ring)[0]
        key = ('out', *(cut if rock > 0 else cut[::-1]))
        exchanges.append(dict(face_id='out', physical_cell_id='L0n', volume_m3=_enc(Q(abs(rock))), stock_id='basal:b',
                              direction='export' if rock > 0 else 'import'))
        seen, real = [], contact_build._left_out
        with patch.object(contact_build, '_left_out', lambda *a: seen.append(copy.deepcopy(a)) or real(*a)):
            build(group('trench'), graph, exchanges, home, faces, None, cuts={cut: name}, **ROCK)
        plain, = seen
        mine = [k for k in plain[5] if k[1:] == key[1:]]
        self.assertEqual(len(mine), 1)
        booked = copy.deepcopy(plain)
        booked[4].setdefault('trench', set()).update(mine)
        found = [real(*args)[0]['trench'][0] for args in (plain, booked)]
        self.assertAlmostEqual(found[1]/found[0], 1, 9)

    def test_no_chance_rounds_to_nothing_and_stretched_rock_counts_more(self):
        self.assertGreaterEqual(contact_build._chance(1e9, 500.), 1e-300)
        self.assertAlmostEqual(contact_build._chance(700., 500.)/(6*math.erfc(1.4)), 1, 7)
        self.assertEqual(contact_build._chance(100., 500.), 1)
        graph, exchanges, home, faces = world('trench')
        real, factors = contact_build._left_out, []
        for stretch in (0., .5):
            with patch.object(contact_build, '_left_out', lambda *a: real(*a[:-2], stretch, a[-1])):
                fields = build(group('trench'), graph, exchanges, home, faces, None, cuts={}, **ROCK)['group_fields']
            factors.append((float(_q(fields['contacts']['trench']['left_out_j'])),
                            sum(float(_q(heat)) for heat in fields['left_out_cells_j'].values())))
        for plain, stretched in zip(*factors, strict=True):
            self.assertAlmostEqual(stretched/plain, math.exp(.5), 9)

    def test_a_ridges_heat_that_reaches_the_trenchs_sink_is_charged_to_the_ridge(self):
        record, graph, exchanges, home, faces = self.two()
        done = build(record, graph, exchanges, home, faces, None, **ROCK)
        charged, (left, right, new) = done['group_fields']['contacts'], (turned(graph, plate) for plate in 'LRB')
        # Past the trench, which moves with R, go L's rock and the ridge, halfway between L and B.
        want = sum(100*contact_cells.left_out(done['post_record']['layers']['ridge']['layer'], np.array([-1., 0, 0]), left-right,
                                              (left+new)/2-right, [faces[f'contact{i}'][0]])[0] for i in range(3))
        self.assertGreater(want, 10**6)
        self.assertAlmostEqual(float(_q(charged['ridge']['left_out_j'])/HEAT_CAPACITY)/want, 1, 3)
        # Here both planes are one. L's rock also leaves the trench's layer there as it spreads from the ridge.
        want = sum(100*contact_cells.left_out(done['post_record']['layers']['trench']['layer'], np.array([-1., 0, 0]), (left-new)/2,
                                              right-(left+new)/2, [faces[f'contact{i}'][0]])[0] for i in range(3, 6))
        self.assertAlmostEqual(float(_q(charged['trench']['left_out_j'])/HEAT_CAPACITY)/want, 1, 3)

    def test_support_lookup_keeps_selected_compact_handles(self):
        from atlas_tectonics._private.integration.geometry import partition_native_patch, partition_routing_patch
        from atlas_tectonics._private.integration.heat.contact_tiles import support_lookup

        item = SimpleNamespace(support_id='piece')
        for supports in ({'piece': item}, iter([item])):
            self.assertIs(support_lookup(supports)('piece'), item)
        view = object()
        with patch.object(partition_routing_patch, 'retain_compact_by_id', return_value=item) as retain:
            lookup = support_lookup(partition_native_patch._Supports(view))
            self.assertIs(lookup('piece'), item)
            self.assertIs(lookup('piece'), item)
            retain.assert_called_once_with(view, 'piece')

    def test_cells_between_the_globes_spheres_are_booked_and_scored_as_they_are(self):
        from atlas_tectonics.integration.geometry import differential_geometry

        pose = differential_geometry._mesh_posed_support_data
        def remember(support, record, **kwargs):
            result = pose(support, record, **kwargs)
            if support.support_id == 'L0nsupport':
                errors.extend(float(result['constraints'][key][1]) for key in ('carried:0', 'carried:1'))
            return result

        # A trench's heat on both sides of x = 0, in slabs between two spheres, against a sum over rays from the centre.
        for kind in ('ridge', 'trench'):
            graph, exchanges, home, faces = world(kind)
            supports, lease = supported(graph), SimpleNamespace(count=7)
            lease.resize = lambda count, lease=lease: setattr(lease, 'count', count)
            budget = WorkBudget(1 << 30)
            how = dict(collect_shares=True, budget=budget, **ROCK)
            flat = build(group(kind), graph, exchanges, home, faces, {}, **how)
            errors = []
            with patch.object(differential_geometry, '_mesh_posed_support_data', new=remember):
                done = build(group(kind), graph, exchanges, home, faces, {}, supports=supports, lease=lease, **how)
            self.assertEqual((budget.reserved_bytes, flat['share_inputs'][None]), (0, {}))
            rounds, contact = done['share_inputs'][None], done['post_record']['layers'][kind]
            # Both carried planes have normal length 3. Each coordinate may move by the stated error.
            self.assertAlmostEqual(rounds['L0n'][1]/(sum(errors)*RING[1]/3), math.sqrt(3), 12)
            self.assertEqual(set(rounds), set(home))
            self.assertEqual(lease.count, 7+sum(64*(sum(len(ring) for ring, _ in part.faces)+2*len(part.chords))
                                               + 1024*(len(part.faces)+len(part.discs)+len(part.solid.rings))
                                               for part, *_ in rounds.values()))
            for part, moved, (volume, least, most) in rounds.values():
                self.assertLess(least, volume)
                self.assertLess(volume, most)
                self.assertGreater(moved, 0)
                self.assertLess(moved, 1e-3)
            for name, plate in zip(contact['plates'], contact['shares'], strict=True) if kind == 'trench' else ():
                for cell in (f'{name}2n', f'{name}5n'):
                    side, i, row = 1 if name == 'R' else -1, int(cell[1]), 'nf'.index(cell[2])
                    normals = [np.array([0, math.sin(a), -math.cos(a)]) for a in (math.pi*(j/SLICES-.5) for j in (i, i+1))]
                    middle = np.array([0, math.cos(math.pi*((i+.5)/SLICES-.5)), math.sin(math.pi*((i+.5)/SLICES-.5))])
                    axis, half = np.array([side, 0., 0]), math.tan(math.pi/2/SLICES)
                    value = lambda x, side=side, right=name == contact['plates'][1]: self.warm(contact['layer'], x, side, right)
                    limits = [(normals[0], 0.), (-normals[1], 0.), (axis, DEPTHS[row+1]), (-axis, -DEPTHS[row])]
                    exact, off = inside(limits, value, axis, np.cross(middle, axis), ((0, .0006), (-half, half)), 150)
                    self.assertLess(off, 1e-3*abs(exact))
                    self.assertLess(abs(float(_q(plate.get(cell, _enc(Q(0))))/HEAT_CAPACITY)-exact), 1e-3*abs(exact)+2*off)
            scored = lambda proof, certified=True, cells=home, budget=budget: contact_prefix._shares(
                dict(proof, group_fields=dict(capacity_j_k=cells)), proof['share_inputs'], (True, certified), (), budget, {}, {})
            terms = scored(done)
            self.assertEqual({term['shares'].bound for term in terms.values()}, {True})
            if kind == 'ridge':
                few = ['L2n', 'R2n', 'R3n']
                self.assertEqual({term['shares'].bound for term in scored(done, False, few).values()}, {False})
                self.assertEqual({term['shares'].bound for term in scored(flat, True, few).values()}, {False})
                # One of two coincident contacts fails to resolve the axial cell's slice, in either order.
                away, across, sides = done['share_inputs'][kind]
                inputs = dict(done['share_inputs'], other=(away.copy(), across, sides))
                pair = dict(done, post_record=dict(layers={kind: contact, 'other': contact}), share_inputs=inputs)
                real, resolved = contact_cells.rounded, set()
                def recut(solid, directions, *args):
                    if directions[0][1] is away:
                        resolved.add(False)
                        return None
                    part = real(solid, directions, *args)
                    if part is not None:
                        resolved.add(True)
                    return part
                mesh = scored(dict(pair, share_inputs=inputs | {None: {}}), True, ['L0n'])
                caps = contact_shares._Rims.caps
                def near_pole(rims, cells, into, direction):
                    if direction is not away or 'L0n' not in cells:
                        return caps(rims, cells, into, direction)
                    # A short arc starting half a metre above the negative pole in x.
                    start = math.acos(1-.5/rims.outer)
                    disc = contact_cells.Disc(1, rims.outer, np.cross(away, into), np.zeros(3),
                                              np.array([-into, away]), rims.outer, [([], (start, 1e-8, 0., 0.))])
                    result = caps(rims, dict(cells, L0n=[disc]), into, direction)
                    self.assertEqual(result['L0n'], (None, None))
                    return result

                for order in ((kind, 'other'), ('other', kind)):
                    pair['post_record']['layers'] = dict.fromkeys(order, contact)
                    resolved.clear()
                    for fault in (patch.object(contact_cells, 'rounded', side_effect=recut),
                                  patch.object(contact_shares._Rims, 'caps', new=near_pole)):
                        with fault:
                            retry = scored(pair, True, ['L0n', 'L2n'])
                        estimate = retry[None, 'cell', 'L0n']['shares']
                        self.assertFalse(estimate.bound)
                        self.assertIsNotNone(estimate.interval_j)
                        self.assertEqual(estimate, mesh[None, 'cell', 'L0n']['shares'])
                        self.assertTrue(retry[None, 'cell', 'L2n']['shares'].bound)
                    self.assertEqual(resolved, {False, True})
                # Only the hidden cell loses its bound. Booking redistributes a fixed total over the whole side.
                hide = [True]
                with patch.object(contact_cells, 'rounded', side_effect=lambda *a: None if hide and hide.pop() else real(*a)):
                    part = build(group(kind), graph, exchanges, home, faces, {}, supports=supports, **how)
                hidden, = home.keys()-part['share_inputs'][None].keys()
                self.assertEqual(hidden, 'L0n')
                totals = {sum(map(_q, proof['post_record']['layers'][kind]['shares'][0].values()))
                          for proof in (part, flat, done)}
                self.assertEqual(len(totals), 1)
                mixed = scored(part, True, [hidden, 'L1n'])
                self.assertEqual({key[2]: term['shares'].bound for key, term in mixed.items()}, {hidden: False, 'L1n': True})
            for (_, _, cell), term in terms.items():
                if '0' < cell[1] < '5':
                    self.assertLess(term['shares'].interval_j, HEAT_CAPACITY*Q(1, 10)*rounds[cell][2][0])
            self.assertEqual(budget.reserved_bytes, 0)

    def warm(self, layer, x, side, right):
        """The anomaly one interval after birth, at a distance along the arc from the contact, in rock with these temperatures."""
        from atlas_tectonics._private.integration.heat.contact_outer import _warmed

        hot, cold, first, last = (float(_q(layer[key])) for key in ('T_R', 'T_L', 'T_low', 'T_high'))
        r = np.hypot(x[..., 0], x[..., 1])
        d = r*np.arctan2(side*x[..., 0], x[..., 1])
        speed = r/RING[1]*float(_q(layer['fastest_m']))
        return (last-first)*_warmed((d if right else -d).ravel(), 1., speed.ravel()).reshape(d.shape)

    def test_birth_field_books_signed_windows_and_what_the_rock_carries(self):
        from atlas_tectonics._private.integration.heat import contact_field, contact_tiles
        if __package__:
            from .test_contact_paths import field
            from .test_contact_tiles import face
        else:
            from test_contact_paths import field
            from test_contact_tiles import face

        graph, exchanges, home, faces = world('trench')
        graph['trajectory'] = turning(2, 1)
        # Place the trench at +X with normal +Y at birth, then turn the
        # end mesh with R. The fixed tile added below stays at Y=0.
        angle = turned(graph, 'R')[2]
        c, s = math.cos(angle), math.sin(angle)
        frame = np.array([[-s, c, 0], [c, s, 0], [0, 0, -1]])
        faces = {k: (ring @ frame, owners) for k, (ring, owners) in faces.items()}
        graph['selected_finite_inventory_volumes'][-1]['stock_lineage'] = dict(
            kind='finite-basal-reservoir', physical_cell_id='block')
        graph['native_directed_volumes'] = dict(faces=[
            dict(face_id='tile', side=None, lower=0, upper=4, signed_volume_m3=_enc(Q(2)))])
        graph['cells'].extend(dict(cell_id=c, kind='collar', index=i, end_volume_m3=_enc(Q(10)**15))
                              for c, i in [('a', 0), ('e', 4)])
        graph['transfers'].append(dict(face_id='tile', donor='a', receiver='e', volume_m3=_enc(Q(2))))
        faces['tile'] = face(5900000, 5900002, 'ea')
        wall = 'L0n:rim0'
        faces[wall][1].append(('a', -1))
        other = 'R0n:rim0'
        faces[other][1].insert(0, ('e', 1))
        record = group('trench')
        record['layers']['trench']['layer']['opening'] = [_enc(Q(v)) for v in (5853500, 6191000, 250000)]
        sink = 'trench:L2', 'L2n', 'finite-stock:slab'
        parts = [dict(kind='contact', target='contact1'), dict(kind='sink', target=sink)]
        near = [dict(kind='wall', target=wall, window=w) for w in [(0., .5), (.5, 1.)]]
        outside = [dict(target=wall, wall='x+', y_m=(-100000., -60000.), span_m=(-125000., 0.), window=(0., 1.)),
                   dict(target=other, wall='y+', x_m=(5891000., 6041000.), z_m=(-125000., 0.), window=(0., 1.))]
        interior = field(0., dz=-2.)
        interior.power = interior.power*1e-7

        def incoming(wall, point, fraction, clock):
            np.testing.assert_array_equal(wall, 3)
            return 1480+fraction

        def solved(layer, **data):
            value, slope = data['inner'](5966000., 20., 125000., .5)
            self.assertEqual(slope[2], 0)           # rock comes in here, and the solve has nothing to do with that
            self.assertEqual(_q(layer['opening'][0]), 5891000)
            self.assertEqual(data['top_m'], TOP)
            self.assertEqual(data['turned'](.5), float(TOP/RING[1])/2)
            self.assertEqual([p['key'] for p in data['patches']], [*range(len(data['patches']))])
            sections.extend(p['target'] for p in data['patches'][4:])
            self.assertEqual(trial.tiles.tiles['tile'][0], -1)
            step = SimpleNamespace(start=0., end=1., cuts=([5891000., 6191000.], [-1., 1.], [-125000., 125000.]),
                                   at=lambda x, *_: (np.full(x.shape, 3.), None))
            with patch.object(contact_tiles.FixedTiles, '__call__', lambda tiles, now: seen.append((tiles, now))):
                data['watch'](step)
            self.assertEqual(seen.pop(), (trial.tiles, step))
            self.assertEqual(trial.rock.sides, dict(L=0, R=1))
            trial.tiles.by_face['tile'] = Q(7), Q(-2)
            return contact_field.Solved(dict(enumerate((10., -2., 11., 13., *[1.]*len(sections)))), {})

        def targets(sheet, tiles, streams):
            heat = tiles.by_face['tile'][0]-streams.m['tile', 'a', 'e']
            return {'a': heat, 'e': -heat}, dict.fromkeys('ae', (Q(0), Q(100)))

        seen, sections = [], []
        trial = contact_tiles.BirthTrial(interior, parts, targets, Q(100), None, None, plates='LR', incoming=incoming)
        with (patch.object(contact_field, 'solve', solved), patch.object(contact_tiles, 'birth_walls', return_value=(near, outside)),
              patch.object(contact_build, '_left_out', wraps=contact_build._left_out) as lost):
            result = build(record, graph, exchanges, home, faces, None, dict(field=trial), collect_shares=True, **ROCK)
            self.assertEqual(sections, [])
            plain, trial = trial, contact_tiles.BirthTrial(interior, parts, targets, Q(100), None, None, plates='LR', incoming=incoming)
            trial.end_faces = {}
            cut = build(record, graph, exchanges, home, faces, None, dict(field=trial), collect_shares=True, **ROCK)
            trial = plain
        # A contact face out to the shell's rim is cut into sections, and what they pass is booked from its first owner.
        self.assertTrue(sections)
        first = dict(result['post_record']['contacts'])
        more = {face: _q(cut['group_fields']['P'][face])-_q(result['group_fields']['P'].get(face, _enc(Q(0)))) for face in sections}
        self.assertEqual(more, {face: first[face]*sections.count(face) for face in sections})
        *_, stretch, opening = lost.call_args_list[0].args
        self.assertGreater(stretch, 0)                          # the collar's rock stretches
        self.assertAlmostEqual(stretch/math.sqrt(3)/contact_shares.strain(interior), 1, 12)
        self.assertEqual(opening, (trial.outside, float(abs(_q(result['post_record']['layers']['trench']['turned'])))))
        fields = result['group_fields']
        now, since = map(_q, fields['contacts']['trench']['crossing_left_out_j'])
        self.assertEqual(now, since)
        self.assertGreater(now, 0)
        tail, end = (Q(trial.outside.warmed(patch)[0]) for patch in outside)
        # The X+ tail uses source cell (Y,Z,X)=(0,0,1), the Y+ end uses (1,0,0).
        depth = 2/3*math.sqrt(float(contact_layer.DIFFUSED)/math.pi)
        self.assertAlmostEqual(float(tail)/(1e-7*float(DURATION)*(40000*125000)*depth), 1, delta=.05)
        self.assertAlmostEqual(float(end)/(4e-7*float(DURATION)*(150000*125000)*depth), 1, delta=.05)
        self.assertEqual({k: _q(v) for k, v in fields['P'].items()},
                         {wall: -8-tail, other: end, 'contact1': -11, 'tile': -2})
        self.assertEqual(set(trial.outside.error_j), {wall, other})
        self.assertIsNone(trial.outside.error_j[other])         # it touches the base, below which nothing is known
        self.assertGreater(trial.outside.error_j[wall], 0)
        self.assertEqual(_q(fields['flows']['tile']), 7)
        self.assertEqual(_q(fields['k']['L2n']), 13)
        # Halfway between the plates at the contact, and 3 K from the walls. Only the supply from the reservoir is unknown.
        self.assertAlmostEqual(float(result['transfer_anomaly_j']['tile', 'a', 'e']/HEAT_CAPACITY), 2*(50+3), 5)
        self.assertAlmostEqual(float(_q(fields['contacts']['trench']['stream_gap_j'])/HEAT_CAPACITY), 5*100, 9)
        self.assertEqual(trial.carried.bound, {('tile', 'a', 'e'): False})
        self.scored(trial, result, _index_transfers(graph, exchanges)[4], graph)

        # Even a converging pair must refuse an end mesh at the wrong angle.
        graph['trajectory'] = turning(1, 0)
        with self.assertRaisesRegex(Refused, 'trench at'):
            build(record, graph, exchanges, home, faces, None, dict(field=trial), **ROCK)

        # Mirror Y and reverse spin. The plates still converge, but the sinking plate is now at +Y.
        mirrored = {k: (ring[::-1] * [1, -1, 1], owners) for k, (ring, owners) in faces.items()}
        graph['trajectory'] = turning(-2, -1)
        with self.assertRaisesRegex(Refused, 'trench at'):
            build(record, graph, exchanges, home, mirrored, None, dict(field=trial), **ROCK)

    def scored(self, trial, result, rocks, graph):
        """The same interval through the scores before the heat step, that step's bookkeeping and the scores after it."""
        from atlas_tectonics._private.integration.heat import contact_history, contact_later_tile_bound, contact_prefix, contact_score, contact_wall_bound

        trial.limits, trial.stream_terms, trial.near, budget = SimpleNamespace(stock_k=Q(0), rock=(Q(1), Q(100))), {}, (), WorkBudget(1 << 30)
        inputs, fields, record = result.pop('share_inputs'), result['group_fields'], result['post_record']
        for cell in fields['capacity_j_k']:
            fields['birth_temperature_k'].setdefault(cell, _enc(Q(0 if cell[0] in 'Le' else 100)))
        births = {cell: _q(fields['birth_temperature_k'][cell]) for cell in fields['capacity_j_k'] if cell not in trial.collar}
        ready = lambda *certification, result=result, graph=graph, trial=trial, **more: contact_prefix.prepare(
            result, trial, rocks, None, terms={}, cell_contrast_k=Q(100), origin_rounding_k=Q(0), plate_births=births,
            share_inputs=inputs, certification=certification, budget=budget, graph=graph, **more)
        with patch.object(contact_shares, 'shares', side_effect=Refused('full')), self.assertRaisesRegex(Refused, 'full'):
            ready(True, False)
        self.assertEqual(budget.reserved_bytes, 0)
        with patch.object(contact_shares, 'shares', wraps=contact_shares.shares) as asked:
            pending = ready(True, False)
        self.assertEqual(budget.reserved_bytes, 0)
        self.assertGreater(budget.statistics()['category_peaks']['s8-shares-scratch'], 5*4*16*20*15**2*16)
        plate = set(fields['capacity_j_k'])-set(trial.collar)
        self.assertTrue(plate)
        certain, nothing = ready(True, True)['rows'], ready(False, False)['rows']
        for cell in plate:
            estimate, bound = (rows[None, 'cell', cell]['terms'] for rows in (pending['rows'], certain))
            self.assertEqual(bound, estimate)
            self.assertFalse(bound['shares'].bound)                        # these cells have no supports
            self.assertNotIn('shares', nothing[None, 'cell', cell]['terms'])
        # With each cell's greatest volume its estimate of what nobody booked becomes a bound, in the collar too.
        # One cell is far below the opening, another in the grid box around it.
        far, near, *_ = sorted(plate)
        places = {far: dict(voxel_index=[0, 0, 0]), near: dict(voxel_index=[0, 1, 0])}
        full = dict(graph, cells=[dict(one, end_volume_bounds_m3=[_enc(Q(0)), _enc(Q(10)**15)], **places.get(one['cell_id'], {}))
                                  for one in graph['cells']], grid_origin_m=[_enc(Q(0))]*3,
                    grid_lines=[[_enc(Q(v)) for v in line] for line in ((-7000000, 7000000), (0, 5000000, 7000000), (-7000000, 7000000))],
                    grid_basis=[[_enc(Q(int(i == j))) for j in range(3)] for i in (1, 2, 0)])
        # The same with an interval before it, as its save would hand it over.
        stage, top, turn = trial.rock.sheet.stages[0], trial.rock.top, trial.rock.turned(1.)
        later = copy.copy(trial)
        later.rock, later.outside, later.prior_travel = copy.copy(trial.rock), copy.copy(trial.outside), top
        later.rock.sheet = SimpleNamespace(**vars(trial.rock.sheet) | dict(stages=(stage, stage)))
        later.outside.record, later.outside.turns = dict(trial.outside.record, age=1), (0., turn, 2*turn)
        again = dict(result, post_record=dict(record, layers=dict(trench=dict(record['layers']['trench'], top_history=[_enc(Q(top))]*2))))
        segments = graph['trajectory']['segments'][-1:]
        for given in (dict(graph=full), dict(graph=dict(full, trajectory=dict(segments=segments*2)), trial=later, result=again)):
            with (patch.object(contact_later_tile_bound, 'later_tile_terms', return_value={}),      # they need the later solve
                  patch.object(contact_wall_bound, 'wall_terms', return_value=({}, {}))):
                both, plain = (ready(True, sure, **given)['rows'] for sure in (True, False))
                short = given['graph']['trajectory']['segments'][:-1] if 'trial' in given else []
                lost = ready(True, True, **given | dict(graph=dict(full, trajectory=dict(segments=short))))['rows']
            heat = {}
            for cell in fields['capacity_j_k']:
                old, new = (rows[None, 'cell', cell]['terms'] for rows in (plain, both))
                self.assertEqual((old['left out'].bound, new['left out'].bound), (False, True))
                heat[cell] = new['left out'].interval_j
                self.assertEqual({**new, 'left out': 0, 'shares': 0}, {**old, 'left out': 0, 'shares': 0})
                self.assertEqual(lost[None, 'cell', cell]['terms']['left out'], old['left out'])
            self.assertEqual({cell for cell in plate if heat[cell] == heat[near]}, plate-{far})
            self.assertGreater(heat[near], 2*heat[far])
            self.assertGreater(heat[far], 0)
        self.changed_speed(ready, result, pending)
        self.assertEqual(asked.call_args.args[3], plate)
        self.assertLessEqual({cell for side in asked.call_args.args[2]['trench'] for _, row in side for cell, _ in row}, plate)

        cells = sorted(fields['capacity_j_k'])
        capacity = [float(_q(fields['capacity_j_k'][cell])) for cell in cells]
        heat = [1000*size for size in capacity]
        state = dict(sources=[], active={'g': record}, retired={}, groups={'g': fields})
        _, _, finish = contact_history.prepare(state, cells, dict(enthalpy_j=heat, capacity_j_k=capacity), DURATION, CONDUCTIVITY,
                                               HEAT_CAPACITY, boundary={}, pending_scores={'g': pending})
        untouched = copy.deepcopy(pending['rows'])
        self.assertEqual(pending['plate_births'], births)
        with patch.object(contact_score, 'judge', wraps=contact_score.judge) as judge:
            with self.assertRaises(contact_history.Unresolved):
                finish(heat)
        self.assertEqual(pending['rows'], untouched)
        rows = judge.call_args.args[0]
        for cell in cells:
            terms = rows[None, 'cell', cell]['terms']
            self.assertIn('field', terms)
            if cell in plate:
                self.assertFalse(terms['shares'].bound)
                self.assertEqual(terms['scaling'], contact_score.Term(Q(0)))
            else:
                self.assertEqual(terms['shares'], contact_score.Term(Q(0), Q(0)))
        for face, off in trial.outside.error_j.items():             # beyond the walls nobody knows more than that
            self.assertEqual(rows['trench', 'wall', face]['terms']['outside'].interval_j, None if off is None else Q(off))
        tile = rows['trench', 'tile', 'tile']['terms']['background']
        self.assertGreater(tile.interval_j, 0)
        self.assertFalse(tile.bound)
        self.assertNotIn('background', rows['trench', 'walls', None]['terms'])          # these two aren't flat along an axis

        # Put them where the field ends, then one of them below it. There a nonzero offset has no estimate.
        first, second = trial.booked['W']
        name, layer, turns, tiles, _, flows = pending['background']
        high = np.array([[6191000., y, z] for y, z in ((0, 0), (1e5, 0), (1e5, 1e5), (0, 1e5))])
        warmed = lambda walls, offset: contact_prefix.background(
            dict(background=(name, layer, turns, tiles, walls, flows), rows={}),
            dict(layers={name: dict(offset_history=[[_enc(Q(offset))]*2])}))
        for ring, offset, known in ((high, 1, True), (high-[300001, 0, 0], 1, False), (high-[300001, 0, 0], 0, True)):
            terms = warmed({first: high, second: ring}, offset)
            self.assertFalse(any(row['background'].bound for row in terms.values()))
            self.assertEqual((name, 'wall', second) in terms, known)
            with patch.object(contact_score, 'judge', return_value={}) as judge:
                contact_prefix.assess(pending, {}, Q(0), terms)
            total = judge.call_args.args[0][name, 'walls', None]['terms'].get('background')
            self.assertEqual(total, contact_score.Term(sum(terms[name, 'wall', face]['background'].interval_j
                                                           for face in (first, second)), bound=False) if known else None)
        self.assertEqual(pending['rows'], untouched)
        self.assertEqual(contact_prefix.background(pending, dict(layers={name: {}})), {})
        self.certified(trial, record, ready, high, births)

    def certified(self, trial, record, ready, high, births):
        """What the gate lets `prepare` be certain of, before the heat step and after it."""
        from atlas_tectonics._private.integration.heat import contact_background, contact_prefix, contact_score

        name, least = trial.opening, contact_score.Term(Q(sys.float_info.min))
        first, second = trial.booked['W']
        tile, high_wall, other = (name, 'tile', 'tile'), (name, 'wall', first), (name, 'wall', second)
        row, kept = record['layers'][name], dict.fromkeys(contact_background.KEPT[:5], _enc(Q(5)))
        faces, before = trial.rock.faces, dict(trial.rock.faces)
        term = lambda rows, key: rows[key]['terms'].get('background')
        whole = (name, 'crossing', None), (name, 'sink', None)
        axis = lambda layers, opening, ln_k, returned: {} if returned is None else {whole[0]: contact_score.Term(returned, returned)}

        def scored(ln_k, sure=False):
            row.update(kept)
            with patch.object(contact_background, 'axis_terms', side_effect=axis) as asked:
                pending = ready(False, sure, background_ln_k=ln_k)
            self.returned = asked.call_args.args[3]
            self.assertEqual(asked.call_args.args[:3], (record['layers'], name, ln_k if self.returned is not None else ANY))
            self.assertEqual({key: term(pending['rows'], key) for key in whole}, dict.fromkeys(whole) | axis(*asked.call_args.args))
            late = contact_prefix.background(pending, dict(layers={name: dict(offset_history=[[_enc(Q(1))]*2])}))
            with patch.object(contact_score, 'judge', return_value={}) as judge:
                contact_prefix.assess(pending, {}, Q(0), late)
            return pending, late, judge.call_args.args[0]

        try:
            faces.update({first: (high, faces[first][1]), second: (high, faces[second][1])})
            for ln_k, want in ((-1500., least), (-math.inf, contact_score.Term(Q(0)))):
                pending, late, rows = scored(ln_k)
                self.assertEqual((pending['background'], late), (None, {}))
                self.assertEqual([term(rows, key) for key in (tile, high_wall, other)], [want]*3)
                self.assertEqual(term(rows, (name, 'walls', None)), contact_score.Term(2*want.interval_j))
                self.assertLessEqual(kept.keys(), row.keys())
            self.cells_certified(trial, record, kept, scored, births)
            # Without the gate, a little over the limit or with a refusal, the old estimate comes back.
            for ln_k, refusal in ((None, None), (-700., None), (-1500., Refused('no'))):
                with patch.object(contact_background, 'background_terms', side_effect=[refusal, DEFAULT],
                                  wraps=contact_background.background_terms) if refusal else nullcontext():
                    pending, late, rows = scored(ln_k)
                self.assertIsNotNone(pending['background'])
                self.assertEqual(set(late), {tile, high_wall, other})
                self.assertFalse(any(term(rows, key).bound for key in (*late, (name, 'walls', None))))
                self.assertFalse(kept.keys() & row.keys())
                self.assertIsNone(self.returned)
                self.assertFalse(any('background' in rows[key]['terms'] for key in rows if key[1] == 'cell'))
            # A wall at the base that is too short for the estimate has none. The others stay certain, their sum has none.
            short = np.array([[x, 150000., z] for x, z in ((5891000., 0.), (5893000., 0.), (5893000., 1e5), (5891000., 1e5))])
            faces[second] = short, faces[second][1]
            pending, late, rows = scored(-1500.)
            self.assertIsNotNone(pending['background'])
            self.assertEqual(late, {})
            self.assertEqual([term(rows, key) for key in (tile, high_wall, other, (name, 'walls', None))], [least, least, None, None])
            self.assertIsNotNone(term(rows, (None, 'cell', next(iter(trial.collar)))))      # the cells don't need that wall
        finally:
            faces.update(before)

    def cells_certified(self, trial, record, kept, scored, births):
        """Which cells the gate covers, and with how much heat."""
        layers, least = record['layers'], Q(sys.float_info.min)
        kinds = {key[2]: row for key, row in scored(None)[2].items() if key[1] == 'cell'}
        collar, plate = kinds.keys() & trial.collar.keys(), kinds.keys()-trial.collar.keys()
        self.assertTrue(collar)
        self.assertGreater(len(plate), 1)

        def expect(ln_k, sure, collar_j, plate_j):
            rows = scored(ln_k, sure)[2]
            self.assertEqual(self.returned, 5 if sure and 'collar_bg_ret_k_m3' in kept else None)
            for cell, plain in kinds.items():
                held = collar_j and collar_j(plain['capacity_j_k']) if cell in collar else plate_j if cell in plate else None
                more = {} if held is None else dict(background=contact_score.Term(held, held))
                self.assertEqual(rows[None, 'cell', cell]['terms'], plain['terms'] | more)

        from atlas_tectonics._private.integration.heat import contact_score
        rock = 2*HEAT_CAPACITY*5+least
        expect(-1500., True, lambda size: size*least, rock)
        expect(-801., True, lambda size: size*least, rock)
        expect(-1500., False, lambda size: size*least, None)
        expect(-math.inf, False, lambda size: Q(0), None)
        for ln_k in (-763., -800.):                             # enough for the faces, not for the cells
            self.assertIsNone(scored(ln_k, True)[0]['background'])
            expect(ln_k, True, None, None)
        returned = kept.pop('collar_bg_ret_k_m3')
        layers[trial.opening].pop('collar_bg_ret_k_m3')
        expect(-1500., True, lambda size: size*least, None)
        kept['collar_bg_ret_k_m3'] = returned
        # A cell needs no share, but it needs its plate's temperature. Without it nobody knows how far off it is booked.
        cell = min(plate)
        held = [(own, own.pop(cell)) for row in layers.values() for own in row['shares'] if cell in own]
        self.assertTrue(held)
        expect(-1500., True, lambda size: size*least, rock)
        birth, plate = births.pop(cell), plate-{cell}
        expect(-1500., True, lambda size: size*least, rock)
        births[cell] = birth
        for own, heat in held:
            own[cell] = heat

    def test_carried_heat_counts_only_in_the_contact_with_the_opening(self):
        # L sinks under R in the lower slices and spreads from B in the upper ones.
        graph, exchanges, home, faces = world('trench')
        graph['cells'].append(dict(cell_id='box', kind='collar', end_volume_m3=_enc(Q(10)**15)))
        graph['transfers'].append(dict(face_id='in', donor='L0n', receiver='box', volume_m3=_enc(Q(10)**12)))
        graph['selected_finite_inventory_volumes'] += world('ridge')[0]['selected_finite_inventory_volumes'][:2]
        exchanges += [row for row in world('ridge')[1] if row['physical_cell_id'][1:] in ('3n', '4n', '5n')]
        home |= {cell: 'B' for cell in home if cell[0] == 'R' and cell[1] in '345'}
        record = group('trench')
        record['layers']['trench']['layer']['opening'] = [_enc(Q(v)) for v in (5900000, 6000000, 100000)]
        record['layers']['ridge'] = dict(group('ridge')['layers']['ridge'], plates=['L', 'B'])
        shut, carried = (build(record, graph, exchanges, home, faces, None, walls, **ROCK)['post_record']['layers']
                         for walls in (None, dict(m={('in', 'L0n', 'box'): Q(10)**20}, I={}, inner_j={'box': Q(10)**20})))
        whole = lambda layers, name: [sum(map(_q, part.values())) for part in layers[name]['shares']]
        self.assertEqual(whole(carried, 'ridge'), whole(shut, 'ridge'))
        self.assertEqual(whole(shut, 'trench')[0]-whole(carried, 'trench')[0], 10**20)


    def changed_speed(self, ready, result, first):
        """The birth trial again, with the heat of a contact in its second interval, 6% slower than in its first."""
        from atlas_tectonics._private.integration.heat import contact_score

        fields, row = result['group_fields'], result['post_record']['layers']['trench']
        tops, layer, heats = (TOP, TOP*Q(47, 50)), group('trench')['layers']['trench']['layer'], []
        layer = dict(layer, opening=row['layer']['opening'])
        for top in tops:
            layer, heat = contact_layer.move(layer, top, **ROCK)
            heats.append((heat['transfer_j'], heat['sink_j']))
        self.assertNotIn('transfer_error_j', heat)
        found = {key: value for key, value in fields['contacts']['trench'].items()
                 if key not in ('transfer_error_j', 'sink_error_j')}
        found.update(transfer_j=_enc(heats[1][0]), sink_j=_enc(heats[1][1]))
        later = dict(result, group_fields=dict(fields, contacts=dict(trench=found)), post_record=dict(
            result['post_record'], layers=dict(trench=dict(row, top_history=list(map(_enc, tops))))))
        with patch.object(contact_score, 'reference', wraps=contact_score.reference) as solve:
            second = ready(True, False, result=later)
        solve.assert_called_once()
        # Without the plates' travel in each interval there is nothing to compare with.
        unknown = ready(False, False, result=later)['rows']
        want = contact_score.score(layer, tops, heats)[-1]
        for kind, name in (('crossing', 'transfer_error_j'), ('sink', 'sink_error_j')):
            key = 'trench', kind, None
            before, now = (entry['rows'][key] for entry in (first, second))
            self.assertEqual(before['terms']['solution'], contact_score.Term(_q(fields['contacts']['trench'][name])))
            self.assertEqual(now['terms'], before['terms'] | dict(solution=contact_score.Term(want[name])))
            self.assertIn('field', now['terms'])
            since = contact_score.judge({key: dict(now, age=2)}, contact_score.judge({key: before}))[key]['terms']['solution']
            self.assertEqual((since.since_birth_j, since.bound), (before['terms']['solution'].interval_j+want[name], True))
            self.assertNotIn('solution', unknown[key]['terms'])


class Produce(unittest.TestCase):
    """The same ridge from a packed mesh, whose cells and faces have hashes for names."""

    def setUp(self):
        graph, exchanges, home, faces = world('ridge')
        self.name = name = lambda text: hashlib.sha256(text.encode()).hexdigest()
        point = lambda p: [_enc(Q(float(v))) for v in p]
        one, middle = _enc(Q(1)), [_enc(Q(0))]*3
        record = dict(schema='test.v1', support_tables={}, faces=[
            dict(face_id=name(f), centroid_m=middle, area_vector_m2=middle, owners=[name('mesh '+c) for c, _ in cells],
                 vertices_m=[point(p) for p in ring]) for f, (ring, cells) in faces.items()], cells=[
            dict(cell_id=name('mesh '+c), logical_cell_id=name(c), plate_id=plate, volume_m3=one, centroid_m=middle,
                 faces=[[name(f), sign] for f, (_, cells) in faces.items() for o, sign in cells if o == c])
            for c, plate in home.items()])
        cut = next(f for f in record['faces'] if f['face_id'] == name('L0n:rim0'))
        cut['reservoir_cut'] = dict(cell_id=name('base'), axis=0, end=1)
        outward = faces['L0n:rim0'][1][0][1]*contact_cells.carried_with_error(turned(graph, 'L'), faces['L0n:rim0'][0])[0]
        exchanges.append(dict(face_id='out', physical_cell_id='L0n', volume_m3=_enc(Q(outward)), stock_id='basal:b',
                              direction='export'))
        self.outward = outward
        self.exchanges = exchanges
        self.budget = WorkBudget(1 << 30)
        meta, arrays = mesh_tables.pack_mesh(record, support_writer=None, budget=self.budget)
        view = mesh_tables.CompactMesh(meta, arrays, support_reader=None, expected_geometry_id=meta['geometry_id'],
                                       budget=self.budget)
        for row in graph['cells']:
            row['cell_id'] = name(row['cell_id'])
        for row in graph['transfers']:
            row['donor'], row['receiver'] = name(row['donor']), name(row['receiver'])
        for row in exchanges:
            row['physical_cell_id'] = name(row['physical_cell_id'])
        # The origin solver consumes the closed graph. Keep the prescribed end cells and recover their starts.
        change = defaultdict(Q)
        for row in graph['transfers']:
            change[row['donor']] -= _q(row['volume_m3'])
            change[row['receiver']] += _q(row['volume_m3'])
        for row in exchanges:
            received = _q(row['volume_m3']) * (1 if row['direction'] == 'supply' else -1)
            change[row['physical_cell_id']] += received
            change[row['stock_id']] -= received
        for row in graph['cells']:
            row['start_volume_m3'] = _enc(_q(row['end_volume_m3']) - change[row['cell_id']])
        for row in graph['selected_finite_inventory_volumes']:
            row['end_volume_m3'] = _enc(_q(row['start_volume_m3']) + change[row['stock_id']])
        def energy(volume, kelvin):
            return dict(enthalpy_j=_enc(_q(volume)*HEAT_CAPACITY*kelvin))
        cells = [dict(cell_id=r['cell_id'], exact=energy(r['start_volume_m3'], 1000)) for r in graph['cells']]
        stocks = [dict(stock_id=r['stock_id'], kind=r['stock_kind'], volume_m3=r['start_volume_m3'],
                       exact=energy(r['start_volume_m3'], 1000)) for r in graph['selected_finite_inventory_volumes']]
        stocks[-1]['lineage'] = dict(kind='finite-basal-reservoir', physical_cell_id=name('base'))
        self.inputs = dict(mesh=SimpleNamespace(_compact=view), cell_map=None, transfer_index=_index_transfers(graph, exchanges),
                           state=dict(cells=cells, finite_stock_state=dict(stocks=stocks)),
                           source_flow_stage=SimpleNamespace(duration_s=DURATION), cancel=None,
                           material=SimpleNamespace(conductivity_w_m_k=CONDUCTIVITY, density_kg_m3=3300, heat_capacity_j_kg_k=1200))
        self.graph = graph

    def produce(self, active, triggers=None, **history):
        with nullcontext() if self.budget is None else _ResizableLease(self.budget) as lease:
            proved, refused, self.origins = contact_build.produce(
                dict(sources={}, active=active, retired={}, **history), self.graph, triggers_by_pair=triggers,
                lease=lease, **self.inputs)
            return proved, refused

    def test_opening_uses_donor_range_and_scores_use_cell_contrast(self):
        from atlas_tectonics._private.integration.heat import contact_prefix, contact_tiles

        self.inputs['state']['finite_stock_state']['stocks'][-1]['lineage']['reservoir'] = dict(face_index=[0, 0])
        row = group('ridge')
        row['layers']['ridge']['layer']['opening'] = [_enc(Q(v)) for v in (5900000, 6000000, 100000)]
        row['layers']['ridge']['shares'] = [{self.name('L0n'): _enc(Q(1))}, {}]
        self.inputs.update(walls={'g': dict(donor_contrast_k=Q(111), cell_contrast_k=Q(222))},
                           partition=SimpleNamespace(supports={}))
        proof = dict(post_record=dict(row), group_fields=dict(capacity_j_k=dict.fromkeys(map(self.name, ('L0n', 'R0n', 'collar')))),
                     headroom=(Q(1), Q(0)), share_inputs='faces')
        with (patch.object(contact_tiles, 'from_stage', return_value=SimpleNamespace(limits={}, opening='ridge')) as stage,
              patch.object(contact_build, 'build', return_value=proof) as built,
              patch.object(contact_prefix, 'prepare', side_effect=lambda *_, **__: dict(score_refs={})) as prepare,
              patch.object(contact_build, 'background_gate', return_value=(-1500., dict(kept=1))),
              patch.object(contact_build, 'shares_certification', side_effect=[(True, True), (True, False)]) as certify,
              patch.object(_ResizableLease, 'resize', autospec=True, side_effect=_ResizableLease.resize) as resize):
            proved = self.produce({'g': row})[0]
            self.assertIs(proved['g']['post_record'].pop('shares_certified'), True)
            self.assertEqual(prepare.call_args.kwargs['certification'], (True, True))
            self.assertEqual((prepare.call_args.kwargs['background_ln_k'], proved['g']['post_record']['layers']['ridge']['kept']), (-1500., 1))
            layers, *given = certify.call_args.args
            self.assertEqual((set(layers['active']), layers['retired']), ({'g'}, {}))
            rates = self.graph['trajectory']['segments'][-1]['plate_angular_velocity_rad_s']
            self.assertEqual(given, [row, row['layers'], rates])
            resize.reset_mock()
            proof.update(headroom=(Q(1), Q(0)), share_inputs='faces')
            self.assertNotIn('shares_certified', self.produce({'g': row})[0]['g']['post_record'])
            self.assertEqual(prepare.call_args.kwargs['certification'], (True, False))
        self.assertIs(prepare.call_args.kwargs['graph'], self.graph)
        self.assertEqual((stage.call_args.args[2], prepare.call_args.kwargs['cell_contrast_k']), (111, 222))
        self.assertTrue(built.call_args.kwargs['collect_shares'])
        self.assertEqual(built.call_args.kwargs['supports'], {})
        self.assertIsInstance(built.call_args.kwargs['lease'], _ResizableLease)
        *_, before, during, after = (call.args[1] for call in resize.call_args_list)
        self.assertEqual(before, after)
        self.assertGreater(during, before)
        self.assertEqual((prepare.call_args.kwargs['share_inputs'], prepare.call_args.kwargs['budget']), ('faces', self.budget))
        self.assertEqual(prepare.call_args.kwargs['plate_births'], {self.name('L0n'): 0, self.name('R0n'): 100})

    def test_scores_of_an_earlier_interval_do_not_outlive_one_without_any(self):
        proved, refused = self.produce({'g': dict(group('ridge'), score_prefix=['old'], shares_certified=True)})
        self.assertEqual(refused, {})
        self.assertNotIn('score_prefix', proved['g']['post_record'])
        self.assertNotIn('shares_certified', proved['g']['post_record'])
        self.assertNotIn('share_inputs', proved['g'])

    def test_a_packed_mesh_gives_the_same_layers(self):
        used = self.budget.reserved_bytes
        proved, refused = self.produce({'g': group('ridge'), 'still': dict(age=3)})
        self.assertEqual(refused, {})
        self.assertEqual(set(proved), {'g'})
        fields = proved['g']['group_fields']
        self.assertEqual(set(fields['birth_temperature_k']), set(fields['Hfinal']))
        self.assertEqual(_q(fields['birth_temperature_k'][self.name('L0n')]), 0)
        self.assertEqual(_q(self.origins['origin_rounding_k']), 0)
        self.assertEqual(_q(self.origins['next_origin_rounding_k']), Q(1, 2**61))
        self.assertIn('finite-stock:basal:b', self.origins['retained_origins'])
        lost = proved['g']['group_fields']['contacts']['ridge']['left_out_j']
        self.assertLess(_q(lost)/HEAT_CAPACITY, 50*self.outward)
        there, here = (entry['post_record']['layers']['ridge'] for entry in (proved['g'], intervals('ridge')[0]))
        self.assertEqual(there['layer'], here['layer'])
        for mine, plain in zip(there['shares'], here['shares'], strict=True):
            self.assertEqual(set(mine), {self.name(cell) for cell in plain})
            for cell, heat in plain.items():
                self.assertAlmostEqual(float(_q(mine[self.name(cell)])/_q(heat)), 1, 12)
        self.assertEqual(self.budget.reserved_bytes, used)

    def test_a_refusal_leaves_the_other_groups_their_proofs_and_what_was_folded_back_is_left_alone(self):
        old = group('ridge')
        old['layers']['ridge']['layer']['age'] = 333
        proved, refused = self.produce({'g': group('ridge'), 'old': old})
        self.assertEqual((set(proved), set(refused)), ({'g'}, {'old'}))
        self.assertIn('interval 334', refused['old'][0])
        self.assertEqual(self.produce({'old': old}), ({}, refused))
        self.assertIsNone(self.origins)
        for triggers in ({'old': ['x']}, {'late': ['x']}):
            proved, refused = self.produce({'g': group('ridge'), 'old': dict(old, members=['late'])}, triggers)
            self.assertEqual((set(proved), refused), ({'g'}, {}))
        self.assertEqual(self.produce({'g': group('ridge')}, {'ridge': ['x']}), ({}, {}))

    def test_it_works_without_a_budget_or_members(self):
        self.budget = None
        alone = group('ridge')
        del alone['members']
        self.assertEqual(set(self.produce({'g': alone})[0]), {'g'})

    def test_an_older_group_cannot_restart_its_origins(self):
        older = dict(group('ridge'), age=1)
        self.assertEqual(self.produce({'g': older}), ({}, {'g': ['missing committed origins after birth']}))
        self.assertIsNone(self.origins)

    def test_a_missing_collar_keeps_its_plate_origins_for_the_other_group(self):
        other = dict(group('trench'), group_id='other')
        other['layers']['trench'] = born(
            SimpleNamespace(kind='trench', left_plate_id='B', right_plate_id='C', subducting_side='left'),
            dict(B=40, C=80), RING, new_k=None, opening=(5891000, 6191000, 300000))
        home, faces, basal = contact_build.read(self.inputs['mesh']._compact, {'L', 'R'})
        home[self.name('R5f')], home[self.name('R4f')] = 'B', 'C'
        with patch.object(contact_build, 'read', return_value=(home, faces, basal)):
            proved, refused = self.produce({'g': group('ridge'), 'other': other})
        self.assertEqual(refused, {'other': ['missing collar solution']})
        self.assertEqual(set(proved), {'g'})
        expected = 40+60*SWEPT[5]/(2*10**17)
        self.assertLessEqual(abs(_q(self.origins['retained_origins'][self.name('R5f')])-expected), Q(1, 2**61))

    def test_history_follows_the_retained_mixture_and_an_idle_reservoir(self):
        size = _enc(Q(8))
        self.graph['selected_finite_inventory_volumes'].append(
            dict(stock_id='idle', stock_kind='reservoir', start_volume_m3=size, end_volume_m3=size))
        self.inputs['state']['finite_stock_state']['stocks'].append(
            dict(stock_id='idle', kind='reservoir', volume_m3=size, lineage={},
                 exact=dict(enthalpy_j=_enc(8*HEAT_CAPACITY*723))))
        self.inputs['transfer_index'] = _index_transfers(self.graph, self.exchanges)
        first, refused = self.produce({'g': group('ridge')})
        self.assertFalse(refused)
        prior = self.origins
        self.assertEqual(_q(prior['retained_origins']['finite-stock:idle']), 723)
        # Repeat the same closed rows to isolate the history handoff from changes of geometry.
        second, refused = self.produce({'g': first['g']['post_record']}, **prior)
        self.assertFalse(refused)
        self.assertEqual(set(second), {'g'})
        self.assertEqual(_q(self.origins['origin_rounding_k']), Q(1, 2**61))
        self.assertEqual(_q(self.origins['next_origin_rounding_k']), Q(1, 2**60))
        cell = self.name('R0n')
        self.assertGreater(_q(self.origins['retained_origins'][cell]), _q(prior['retained_origins'][cell]))

    def test_start_floor_uses_issued_inventory_and_whole_source_before_any_fold(self):
        start = self.inputs['state']
        stock = start['finite_stock_state']['stocks'][0]
        # 50 K of new rock above the left plate. Its whole source must pay, even for a tiny supply.
        stock['exact']['enthalpy_j'] = _enc(50*HEAT_CAPACITY*_q(stock['volume_m3']))
        self.assertEqual(self.produce({'g': group('ridge')}), ({}, {'g': ['non-positive ordinary heat at start']}))
        stock['exact']['enthalpy_j'] = _enc(800*HEAT_CAPACITY*_q(stock['volume_m3']))
        first, second = self.graph['cells'][:2]
        first.update(kind='collar', index=0)
        v = _q(first['start_volume_m3'])*HEAT_CAPACITY
        stage = SimpleNamespace(inventory=SimpleNamespace(array=lambda key: np.array([float(320*v)])))
        # One hot group folding away cannot fund another group's positive share.
        debit_capacity = _q(second['start_volume_m3'])*HEAT_CAPACITY
        groups = {i: dict(h_by_cell={'parent': _enc(k*debit_capacity)}) for i, k in enumerate((750, -700))}
        seeds = {}
        floor = lambda: contact_build._coldest(groups, start, self.graph, {'parent': second['cell_id']},
                                              {}, self.inputs['transfer_index'], stage, seeds=seeds)
        self.assertEqual(floor(), 250)
        self.assertEqual(seeds[first['cell_id']], Q(float(320*v))/v)
        del groups[0]
        self.assertEqual(floor(), Q(float(320*v))/v)
        basal = start['finite_stock_state']['stocks'][-1]
        basal['exact']['enthalpy_j'] = _enc(200*HEAT_CAPACITY*_q(basal['volume_m3']))
        self.assertEqual(floor(), 200)


if __name__ == '__main__':
    unittest.main()
