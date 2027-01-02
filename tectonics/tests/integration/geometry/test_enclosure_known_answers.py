"""#123. Offline known answers for physical shell volumes, facets and directed sweeps."""
from fractions import Fraction as Q
from itertools import pairwise
import json
import math
from time import perf_counter
import unittest

import gmpy2 as gmp

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.geometry import differential_geometry as D
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import wall_measures as W
from atlas_tectonics.mechanics.pressure_midpoint_values import _scale
if __package__ == 'integration.geometry':
    from fixtures.shell_heat_fixtures import (
        PI, bracket as _bracket, initial as _initial, mesh as _mesh,
        plane as _plane, shell as _shell, support as _support,
    )
else:
    from ...fixtures.shell_heat_fixtures import (
        PI, bracket as _bracket, initial as _initial, mesh as _mesh,
        plane as _plane, shell as _shell, support as _support,
    )


def _comparison(bounds, reference):
    lo, hi = bounds
    a, b = reference
    return dict(lower=float(lo), upper=float(hi), width=float(hi-lo), expected=float((a+b)/2),
                containment='yes' if lo <= a <= b <= hi else
                'no' if hi < a or lo > b else 'unresolved')


def _sweep(case, width, leaves, budget):
    spin = Q(1, 10)
    duration = Q(1, 2)
    layer = V.RadialLayer(10, 0, 5 if case == 'box' else 3, budget=budget)
    lower, upper = (0, 0, -11 if case.endswith('full') else 0), (11, 11, 11)
    options = dict(max_width_m3=width, max_leaves=leaves, budget=budget)
    end = 0
    inward, outward = (Q(219, 10) if lower[2] else Q(219, 20),)*2, (0, 0)
    constraints = {}
    if case == 'box':
        lower, upper, duration = (-2, 0, 7), (4, 2, 8), 1
        inward, outward = (Q(4, 5),)*2, (Q(1, 5),)*2
    elif case == 'reverse':
        lower, upper, end = (0, -11, 0), (11, 0, 11), 1
        inward, outward = outward, inward
    elif case == 'interface':
        rays = [dict(direction=D._store_vec(ray), angular_velocity_rad_s=D._store_vec((0, 0, Q(1, 40))))
                for ray in ((1, 1, 0), (0, 0, 1))]
        constraints = {'edge': dict(kind='moving-ray-edge', rays=rays)}
        inward, outward = outward, (Q(657, 80),)*2
    elif case == 'thin':
        a = _bracket(lambda: gmp.atan(gmp.mpfr(3)/100))
        b = _bracket(lambda: gmp.atan(gmp.mpfr(1)/100))
        inward = _scale((a[0]-b[1], a[1]-b[0]), 219)
    box = V.CartesianCell(lower, upper, budget=budget)
    if case in ('component', 'component-full', 'reverse'):
        constraints = {'trailing': _plane((1, 1, 0), spin), 'leading': _plane((0, -1, 0), spin)}
    elif case == 'thin':
        constraints = {'trailing': _plane((3, 100, 0), spin), 'leading': _plane((-1, -100, 0), spin)}
    support, key = _support(box, layer, constraints, (1,)*len(constraints), budget,
                               duration=duration, spin=spin)
    if case == 'interface':
        answer = D.enclose_component_interface(support, key, 'edge', **options)
    else:
        answer = D.enclose_component_wall(support, key, 1, end, endpoint=None, **options)
    result = answer.record()
    for name in ('inward', 'outward'):
        result[name] = tuple(map(W._decode, result[name+'_volume_bounds_m3']))
    signs = {name: _comparison(result[name], ref) for name, ref in (('inward', inward), ('outward', outward))}
    return dict(case=case, requested=float(width), leaves=result['leaves'], work=result['work_units'],
                met=result['met'], within_width=all(hi-lo <= width for lo, hi in
                  (result['inward'], result['outward'])), **signs)


def _summarise(keys, rows, unit, width):
    totals = {}
    zero = positive = 0
    for key, (lo, hi) in rows.items():
        group, index = keys[key]
        if len(group) == 2:
            # For both poses the two sectors meeting a quadrant are the ones at its axes.
            x, y = (2*i-1 for i in index[:2])
            empty = group not in ((x, -x), (y, y))
        else:
            empty = (index[0]-index[1])*group[0] < 0
        zero += empty and lo == hi == 0
        positive += not empty and lo > 0
        a, b = totals.get(group, (0, 0))
        totals[group] = a+lo, b+hi
    total = tuple(map(sum, zip(*totals.values(), strict=True)))
    return dict(groups=[_comparison(pair, unit) for pair in totals.values()],
                total=_comparison(total, _scale(unit, len(totals))), requested=float(width),
                within_width=total[1]-total[0] <= width, zero=zero, positive=positive,
                classified=zero+positive == len(keys))


def _quarters(spin, width, budget, snapshot=False, exact=False):
    supports, keys = _shell((-10, 0, 10), (10, 0, 3), [(3, 4, 0), (-4, 3, 0)], budget, spin=spin, snapshot=snapshot)
    rows = {}
    leaves = 0
    met = True
    for support, key in zip(supports, keys, strict=True):
        r = D.component_volume_bounds(support, key, endpoint='end' if spin and not snapshot else 'start',
                                     max_width_m3=width/len(keys), max_leaves=256,
                                     positive_witness=True, budget=budget).record()
        rows[key] = W._decode(r['lower_m3']), W._decode(r['upper_m3'])
        leaves += r['leaves']
        met &= r['met'] and rows[key][1]-rows[key][0] <= width/len(keys)
    return dict(case='rotated' if spin else 'fixed', met=met, leaves=leaves, **dict(rows=rows) if exact else {},
                **_summarise(keys, rows, _scale(PI, 219), width))


def _octant(width, budget, relative=None):
    lines = (0, Q(1, 2), 1)
    supports, keys = _shell(lines, (2, Q(11, 10), Q(19, 10)), [(1, -1, 0)], budget)
    inputs = _initial(lines, supports, keys, width, budget, relative=relative)
    rows = {c['cell_id']: tuple(map(W._decode, c['volume_bounds_m3'])) for c in inputs[1].record()['cells']}
    met = all(hi-lo <= width/len(keys) and (relative is None or hi-lo <= relative*lo)
              for lo, hi in rows.values())
    return inputs, dict(case='octant', met=met, relative=None if relative is None else float(relative),
                        **_summarise(keys, rows, _scale(PI, Q(91, 1500)), width))


def _facets(mesh):
    # Divergence of x/3 is one. Coordinate planes contribute zero.
    signs = {fid: sign for cell in mesh['cells'] for fid, sign in cell['faces']}
    inner = outer = Q(0)
    for face in mesh['faces']:
        if len(face['owners']) != 1:
            continue
        term = signs[face['face_id']]*V._dot(tuple(map(W._decode, face['centroid_m'])),
                                              tuple(map(W._decode, face['area_vector_m2'])))/3
        if term > 0:
            outer += term
        else:
            inner -= term
    flat = sum(W._decode(c['volume_m3']) for c in mesh['cells'])
    exact = _scale(PI, Q(91, 750))
    bound = W._decode(mesh['geometry_volume_max_deviation_m3'])
    knots = [list(map(W._decode, axis)) for axis in mesh['thermal_shared_lines']]
    return dict(case='facets', intervals=[len(k)-1 for k in knots],
                max_span=float(max(b-a for k in knots for a, b in pairwise(k))),
                outer_deficit=float(PI[0]*Q(729, 6000)-outer), inner_gain=float(PI[0]/6000-inner),
                signed_net=float(flat-exact[0]), deviation=float(bound), closed=outer-inner == flat,
                containment=_comparison((flat-bound, flat+bound), exact)['containment'])


def _passed(row):
    if row['case'] == 'facets':
        return row['closed'] and row['containment'] == 'yes'
    if 'groups' in row:
        return row['met'] and row['classified'] and row['within_width'] and all(
            result['containment'] == 'yes' for result in [*row['groups'], row['total']])
    return row['met'] and row['within_width'] and all(row[s]['containment'] == 'yes'
                                                    for s in ('inward', 'outward'))


def measurements(budget):
    yield _sweep('box', Q(1, 1000), 8, budget)
    for case in ('component', 'component-full', 'reverse', 'interface'):
        yield _sweep(case, Q(1, 10**8), 1024, budget)
    for spin in (0, Q(1, 10)):
        for width in (Q(4096), Q(1024 if spin else 256)):
            yield _quarters(spin, width, budget)
    yield _octant(Q(1), budget)[1]
    inputs, row = _octant(Q(1, 16), budget, Q(1, 16))
    yield row
    previous = None
    for span in (None, Q(1, 4), Q(1, 8)):
        row = _facets(_mesh(inputs, Q(1), span, budget))
        if previous and previous['max_span'] > row['max_span']:
            ratio = previous['max_span']/row['max_span']
            row['observed_rates'] = {k: math.log(abs(previous[k]/row[k]), ratio)
                                     for k in ('outer_deficit', 'inner_gain', 'signed_net')
                                     if row[k] and previous[k]}
        yield row
        previous = row


class RootConeReuse(unittest.TestCase):
    @staticmethod
    def fixture(case):
        cell = V.CartesianCell((-2,)*3 if case == 'inside' else (2,)*3, (3,)*3)
        layer = V.RadialLayer(10, 0, 9)
        normals = {
            'plane': [(-1, 0, 0), (0, 1, 0), (-1, 0, 0)],
            'pair': [(1, 0, -1), (-1, 0, -1), (1, 0, -1)],
            'inside': [(1, 0, 0), (0, 1, 0), (1, 0, 0)],
            'clip': [(1, 0, 0), (0, 1, 0), (1, 0, 0)],
        }[case]
        constraints = {name: _plane(n, Q(1, 20) if case == 'pair' else 0)
                       for name, n in zip('abc', normals, strict=True)}
        return _support(cell, layer, constraints, (1, 1, 1), WorkBudget(1 << 28), duration=1)

    def test_root_proof_order_and_release(self):
        from contextlib import nullcontext
        from unittest.mock import patch
        from atlas_tectonics.integration.geometry import cone_zero as cone

        for case, saving in [('plane', 192), ('inside', 128), ('clip', 320), ('pair', 0)]:
            support, key = self.fixture(case)
            held = []
            original = cone._RootConeHandoff
            pose = D._component_point_pose

            def track(owner):
                held.append(original(owner))
                return held[-1]

            def released():
                self.assertTrue(held)
                for item in held:
                    self.assertEqual((item.owner, item.vertices, item.planes), (None, None, None))

            def checked_pose(*args, **kwargs):
                released()
                return pose(*args, **kwargs)

            def run(allow):
                held.clear()
                budget = WorkBudget(1 << 28)
                reserve = budget.try_reserve

                def optional(count, *, category='work'):
                    if not allow and category == 'differential-cone-root-handoff':
                        return nullcontext(False)
                    return reserve(count, category=category)

                details = []
                prove = D._component_zero_proofs

                def capture(*args):
                    details.append(args[6])
                    return prove(*args)

                with patch.object(budget, 'try_reserve', optional), patch.object(
                        cone, '_RootConeHandoff', track), patch.object(
                        D, '_component_point_pose', checked_pose), patch.object(
                        D, '_component_zero_proofs', capture):
                    answer = D.component_volume_bounds(support, key, endpoint='end',
                        max_width_m3=Q(1, 100), max_leaves=2, positive_witness=True, budget=budget)
                    detail = details[0]
                    record = json.loads(answer._json)
                    identity = answer.measure_id
                    del answer
                released()
                self.assertEqual(budget.reserved_bytes, 0)
                return record.pop('work_units'), record, identity, detail

            with self.subTest(case=case):
                before = run(False)
                after = run(True)
                self.assertEqual(before[1:], after[1:])
                self.assertEqual(before[0]-after[0], saving)
                if case == 'plane':
                    self.assertEqual(after[3]['plane_voxel_zero_volume']['literal'], ['a', 1])
                if case == 'pair':
                    self.assertIn('corotating_pair_zero_volume', after[3])


class ComplementaryCut(unittest.TestCase):
    def test_opposing_cuts_and_single_cut(self):
        from atlas_shared.execution.budgets import PredicateWorkLimitError
        from atlas_tectonics.integration.parallel import results, selection

        budget = WorkBudget(256 << 20, max_predicate_work_units=1 << 40)
        layer = V.RadialLayer(10, 0, 3, budget=budget)
        box = V.CartesianCell((-11,)*3, (11,)*3, budget=budget)

        def edge(a, b):
            return dict(kind='moving-ray-edge', rays=[
                dict(direction=D._store_vec(ray), angular_velocity_rad_s=D._store_vec((0, 0, Q(1, 40))))
                for ray in (a, b)])

        # The face straddles the xz plane. Neither half alone excludes it.
        face = edge((1, 1, 0), (1, -1, 1))
        cut = dict(kind='snapshot-rotated', snapshot_offset_s=D._qtext(Q(0)),
                   constraint=edge((1, 0, 0), (0, 0, 1)), angular_velocity_rad_s=D._store_vec((0, 0, Q(1, 10))))

        def query(resource, paired=True):
            cuts = dict(edge=face, left=cut)
            if paired:
                cuts['right'] = cut
            support, key = _support(box, layer, cuts, (1, 1, -1) if paired else (1, 1), budget,
                                    duration=Q(1, 2), spin=Q(1, 10))
            return D.enclose_component_interface(support, key, 'edge', max_width_m3=100,
                                                 max_leaves=1, budget=resource).record()

        hit = query(budget)
        self.assertEqual(hit['rule'], 'exact-zero-area-from-complementary-moving-cuts')
        for name in ('inward', 'outward'):
            self.assertEqual(list(map(W._decode, hit[name+'_volume_bounds_m3'])), [0, 0])
        self.assertEqual(hit['leaves'], 1)
        self.assertIs(hit['met'], True)
        cert = hit['zero_area_certificate']
        self.assertEqual(cert['method'], 'exact-complementary-moving-cuts-coaxial-transverse-generator')
        self.assertEqual(cert['constraint_names'], ['left', 'right'])
        self.assertEqual(cert['halfspace_signs'], [1, -1])
        self.assertNotIn('gate_kernel_evaluations', cert)
        self.assertNotIn('moving_interface_moments', hit)
        self.assertEqual(results._interface_facts(hit), (hit['work_units'], results.ZERO_AREA))
        self.assertFalse(selection._Observer._integrator(None, hit))
        self.assertEqual(budget.reserved_bytes, 0)

        limited = WorkBudget(256 << 20, max_predicate_work_units=hit['work_units']-1)
        with self.assertRaises(PredicateWorkLimitError):
            query(limited)
        self.assertEqual(limited.reserved_bytes, 0)

        miss = query(budget, paired=False)
        self.assertIn('moving_interface_moments', miss)
        self.assertEqual(miss['rule'], 'material-velocity-minus-actual-two-ray-face-velocity')
        self.assertNotIn('zero_area_certificate', miss)
        self.assertEqual(budget.reserved_bytes, 0)


class OffsetWall(unittest.TestCase):
    def test_sector(self):
        from atlas_tectonics.integration.geometry.interface_exclusion import annular_sector_plane_bounds

        # Quarter circle. The valley at 45 degrees reaches -sqrt(2).
        unit, zero = (Q(1),)*2, (Q(0),)*2
        negative = (Q(-1),)*2
        lo, hi = annular_sector_plane_bounds((-1, -1, 0), negative, negative, unit, unit, zero, 2, 3)
        self.assertGreaterEqual(lo*lo, 18)
        self.assertGreater(lo, Q(-425, 100))
        self.assertEqual(hi, -2)
        self.assertIsNone(annular_sector_plane_bounds((1, 0, 0), unit, negative, unit, unit, negative, 2, 3))

    def test_strict_wall(self):
        from atlas_tectonics.integration.geometry import interface_exclusion as IE

        budget = WorkBudget(16 << 20)
        a, b = (3, 4, 0), (3, 0, 4)
        def screen(d, inner, second=b):
            layer = V.RadialLayer(10, 0, 10-inner, budget=budget)
            cell = V.CartesianCell((-11,)*3, (d, 11, 11), budget=budget)
            ia, ib = (tuple((Q(v), Q(v)) for v in ray) for ray in (a, second))
            with D.B._Arena(budget) as arena:
                return IE.offset_wall_zero_area(a, second, layer, cell, ia, ib, Q(1), arena,
                                                D.O._box_planes(cell))
        for d in (-1, 0, 2):
            self.assertIsNotNone(screen(d, 5))
        for d in (3, 3+Q(1, 10**12)):
            self.assertIsNone(screen(d, 5))
        self.assertIsNone(screen(0, 0))
        self.assertIsNone(screen(-1, 5, (0, 0, 0)))
        self.assertIsNone(screen(-1, 5, (-3, -4, 0)))
        self.assertEqual(budget.reserved_bytes, 0)

    def test_paired_interface_on_one_support(self):
        from unittest.mock import patch

        budget = WorkBudget(256 << 20, max_predicate_work_units=1 << 40)
        layer = V.RadialLayer(10, 0, 3, budget=budget)
        box = V.CartesianCell((0, 0, 0), (11, 11, 11), budget=budget)
        rays = [dict(direction=D._store_vec(ray), angular_velocity_rad_s=D._store_vec((0, 0, Q(1, 40))))
                for ray in ((1, 1, 0), (0, 0, 1))]
        support, key = _support(box, layer, {'edge': dict(kind='moving-ray-edge', rays=rays)}, (1,), budget,
                                duration=Q(1, 2), spin=Q(1, 10))
        row, far = support.record(), W._hash('far side')
        row['components'].append(dict(row['components'][0], logical_cell_id=far, constraints=[['edge', -1]]))
        row.update(max_components=2, interval_id=None)
        row['interval_id'] = W._hash(row)
        one, twin, elsewhere = (D._issue(D.DifferentialSupport, r, budget)
                                for r in (row, row, dict(row, plate_id='fixture:elsewhere')))
        ask = dict(other_logical_cell_id=far, max_width_m3=100, max_leaves=64, budget=budget)
        own = D.enclose_component_interface(one, key, 'edge', other_support=one, **ask)
        self.assertTrue(own.record()['met'])
        with patch.object(D, '_interface_identity', wraps=D._interface_identity) as planes:
            self.assertEqual(D.enclose_component_interface(one, key, 'edge', other_support=twin, **ask)._json, own._json)
            planes.assert_not_called()      # this support's planes are held
            D.enclose_component_interface(elsewhere, key, 'edge', other_support=elsewhere, **ask)
            self.assertEqual(planes.call_count, 1)      # another support's are not
        with self.assertRaisesRegex(V.VolumeError, 'share actual interval, plate, layer and voxel'):
            D.enclose_component_interface(one, key, 'edge', other_support=elsewhere, **ask)
        with self.assertRaisesRegex(V.VolumeError, 'opposite sides'):
            D.enclose_component_interface(one, key, 'edge', other_support=one, **dict(ask, other_logical_cell_id=key))

    def test_a_boundary_both_sides_share_is_cut_once(self):
        from unittest.mock import patch

        budget = WorkBudget(256 << 20, max_predicate_work_units=1 << 40)
        layer = V.RadialLayer(10, 0, 3, budget=budget)
        box = V.CartesianCell((0, 0, 0), (11, 11, 11), budget=budget)
        rays = [dict(direction=D._store_vec(ray), angular_velocity_rad_s=D._store_vec((0, 0, Q(1, 40))))
                for ray in ((1, 1, 0), (0, 0, 1))]
        planes = {'edge': dict(kind='moving-ray-edge', rays=rays), 'side': _plane((1, 1, -1), Q(1, 10)),
                  'other': _plane((1, 1, -2), Q(1, 10))}
        support, key = _support(box, layer, planes, (1, 1, 1), budget, duration=Q(1, 2), spin=Q(1, 10))
        row = support.record()
        row['components'][0]['constraints'] = [['edge', 1], ['side', 1]]
        measured = {}
        real = D._moving_interface_leaf
        for case, far in (('shared', [['edge', -1], ['side', 1]]), ('alone', [['edge', -1]]),
                          ('different', [['edge', -1], ['other', 1]])):
            pair = dict(row, components=[row['components'][0], dict(row['components'][0], logical_cell_id=W._hash(case),
                                                                    constraints=far)], max_components=2, interval_id=None)
            pair['interval_id'] = W._hash(pair)
            one = D._issue(D.DifferentialSupport, pair, budget)
            seen, held = set(), budget.reserved_bytes
            with patch.object(D, '_moving_interface_leaf',
                              lambda *args, **kwargs: seen.add(tuple(args[7])) or real(*args, **kwargs)):
                record = D.enclose_component_interface(one, key, 'edge', other_support=one, other_logical_cell_id=W._hash(case),
                                                       max_width_m3=100, max_leaves=64, budget=budget).record()
            measured[case] = seen, {name: record[name] for name in (
                'inward_volume_bounds_m3', 'outward_volume_bounds_m3', 'leaves', 'met')}
            self.assertTrue(record['met'])
            self.assertEqual(budget.reserved_bytes, held)
        # The neighbour's copy of the shared side is the same cut; a different boundary stays.
        self.assertEqual(measured['shared'][0], {(('side', 1),)})
        self.assertEqual(measured['shared'], measured['alone'])
        self.assertEqual(measured['different'][0], {(('side', 1), ('neighbour:other', 1))})

    def test_query(self):
        from concurrent.futures import CancelledError
        from unittest.mock import patch
        from atlas_shared.execution.budgets import MemoryLimitError, PredicateWorkLimitError
        from atlas_tectonics.integration import endpoint_checkpoints as EC
        from atlas_tectonics.integration.geometry import interface_exclusion as IE
        from atlas_tectonics.integration.parallel import results, selection

        budget = WorkBudget(256 << 20, max_predicate_work_units=1 << 40)
        layer = V.RadialLayer(10, 0, 5, budget=budget)
        def query(left=9, second=(3, 4, 0), resource=budget, screen=False):
            box = V.CartesianCell((left, -11, -11), (11,)*3, budget=budget)
            rays = [dict(direction=D._store_vec(direction), angular_velocity_rad_s=D._store_vec(velocity))
                    for direction, velocity in (((0, 4, 3), (0, 0, Q(1, 1000))),
                                                (second, (Q(1, 1000), 0, 0)))]
            cuts = dict(edge=dict(kind='moving-ray-edge', rays=rays), clip=_plane((0, 1, 0)))
            support, key = _support(box, layer, cuts, (1, 1), budget, duration=Q(1, 10))
            answer = D.enclose_component_interface(support, key, 'edge', max_width_m3=100,
                max_leaves=1, budget=resource, _screen_only=screen)
            return None if answer is None else answer.record()

        self.assertIsNone(query(screen=True))
        hit = query()
        self.assertEqual(hit['rule'], 'exact-zero-area-from-actual-offset-voxel-wall')
        for name in ('inward', 'outward'):
            self.assertEqual(list(map(W._decode, hit[name+'_volume_bounds_m3'])), [0, 0])
        facts = results._interface_facts(hit)
        self.assertEqual(facts, (hit['work_units'], results.ZERO_AREA))
        self.assertFalse(selection._Observer._integrator(None, hit))
        self.assertEqual(EC.INTERFACE_QUERY_CONTRACT, 'atlas.moving-interface-save.v4')
        for second in ((0, 4, 3), (0, -4, -3)):
            with self.assertRaisesRegex(V.VolumeError, 'finite radial parameter chart'):
                query(second=second)
        with patch.object(IE, 'offset_wall_zero_area', return_value=None):
            base = query(-1)
        miss = query(-1)
        self.assertEqual(miss.pop('work_units') - base.pop('work_units'), 384)
        self.assertEqual(miss, base)
        for limited, error in ((WorkBudget(256 << 20, max_predicate_work_units=facts[0]-1), PredicateWorkLimitError),
                               (WorkBudget(256), MemoryLimitError)):
            with self.assertRaises(error):
                query(resource=limited)
            self.assertEqual(limited.reserved_bytes, 0)
        with patch.object(IE, 'annular_sector_plane_bounds', side_effect=CancelledError), self.assertRaises(CancelledError):
            query()
        self.assertEqual(budget.reserved_bytes, 0)


class ExclusionReuse(unittest.TestCase):
    """Planes and generator forms kept between zero-area checks change no answer, work count or booking."""
    def test_a_repeat_decodes_nothing_and_charges_the_same(self):
        from unittest.mock import patch
        from atlas_tectonics.integration.geometry import interface_exclusion as IE
        from atlas_tectonics.integration.geometry import volume_bounds as B

        spin = (0, 0, Q(1, 40))
        def turning(normal):
            return dict(kind='rotated-normal', normal=D._store_vec(normal), angular_velocity_rad_s=D._store_vec(spin))
        edge = dict(kind='moving-ray-edge', rays=[dict(direction=D._store_vec(ray), angular_velocity_rad_s=D._store_vec(spin))
                                                  for ray in ((1, 0, 0), (0, 1, 1))])
        cuts = dict(both=turning((-1, -1, 0)), across=turning((1, -1, 0)), near=_plane((0, -1, 2)), far=_plane((0, 1, -4)),
                    skew=dict(turning((1, 0, 0)), angular_velocity_rad_s=D._store_vec((Q(1, 40), 0, 0))), off=_plane((0, 1, 0), 1))
        wall = ('wall', (Q(0), Q(0), Q(1))),
        def check(literals, fixed):
            budget = WorkBudget(64 << 20)
            with B._Arena(budget) as arena:
                answer = IE.zero_area(edge, cuts, literals, Q(1, 2), arena, fixed=fixed)
                spent = answer, arena.work_units, budget.peak_reserved_bytes, budget.reserved_bytes
            self.assertEqual(budget.reserved_bytes, 0)
            return spent

        self.addCleanup(D._ROTATION_TABLE.clear)
        for literals, method in (((('both', 1),), 'exact-coaxial-halfspace-generator-exclusion'),
                                 ((('across', 1), ('across', -1)), 'exact-opposite-halfspaces-transverse-generator'),
                                 ((('near', 1), ('far', 1)), 'exact-coaxial-halfspace-pair-generator-exclusion'),
                                 ((('near', 1), ('skew', 1), ('off', 1)), None)):
            for fixed in ((), wall):
                D._ROTATION_TABLE.clear()
                with patch.object(D, 'ROTATION_TABLE_CAP_BYTES', None):
                    alone = check(literals, fixed)
                self.assertEqual(alone[0] and alone[0]['method'], method)
                self.assertEqual(check(literals, fixed), alone)
                # None is a kept answer too: 'off' has no plane here and 'skew' has no form.
                with patch.object(D, '_rigid_plane_path', side_effect=AssertionError), \
                        patch.object(IE, '_generator_form', side_effect=AssertionError):
                    self.assertEqual(check(literals, fixed), alone)


class BoxTrim(unittest.TestCase):
    """#50. A split cell is cut back to its outer polyhedron before it is queued."""
    def test_ends_are_outward_and_the_same_on_both_kernels(self):
        from atlas_tectonics.integration.geometry import volume_bounds as B

        turned = (Q(3, 5), Q(-4, 5), 0), (Q(4, 5), Q(3, 5), 0), (0, 0, 1)
        seen = []
        for kernel in filter(None, (B._python, B._gmp)):
            budget = WorkBudget(64 << 20)
            cell = V.CartesianCell((0, 0, 0), (8, 8, Q(1, 3)), (1, 2, 3), turned, budget=budget)
            row = []
            for cut in (Q(37, 7), 7):
                with B._Arena(budget) as arena:
                    # Local x <= cut, written in the world frame.
                    poly = kernel._clip(kernel._owned_box(cell, arena), kernel._plane((Q(3, 5), Q(4, 5), 0, cut+Q(11, 5))), arena)
                    before = arena.work_units
                    row.append((kernel._tight_local_bounds(poly, cell, arena), arena.work_units-before))
                self.assertEqual(budget.reserved_bytes, 0)
            seen.append((row, budget.peak_reserved_bytes))
        # 37/7 goes out to the next quarter; a third is not on its grid and stays the cell's own end.
        self.assertEqual(seen[0][0], [(((0, 0, 0), (Q(11, 2), 8, Q(1, 3))), 72), (None, 72)])
        self.assertEqual(seen[-1][0], seen[0][0])
        self.assertGreaterEqual(seen[-1][1], seen[0][1])

    def test_trimmed_queries_keep_the_known_volumes(self):
        from unittest.mock import patch
        from atlas_tectonics.integration.geometry import volume_bounds as B

        results = []
        for kernel in filter(None, (B._python, B._gmp)):
            taken, real = [], kernel._tight_local_bounds

            def watch(poly, cell, arena):
                tight = real(poly, cell, arena)
                if tight:
                    local = [[sum(cell.basis[i][j]*(p[i]-cell.origin_m[i]) for i in range(3)) for j in range(3)]
                             for p in kernel._points(poly)]
                    self.assertTrue(all(a <= q <= b for point in local for a, q, b in zip(tight[0], point, tight[1], strict=True)))
                    self.assertTrue(all(lo <= a < b <= hi for lo, a, b, hi in
                                        zip(cell.lower_m, *tight, cell.upper_m, strict=True)))
                    taken.append(tight)
                return tight
            budget = WorkBudget(256 << 20)
            with patch.object(B, '_resident', lambda: kernel), patch.object(kernel, '_tight_local_bounds', watch):
                # Fixed planes, the same planes turned to an interval end, and those met again as a later start.
                rows = [_quarters(0, Q(4096), budget), _quarters(Q(1, 10), Q(4096), budget, exact=True),
                        _quarters(Q(1, 10), Q(4096), budget, snapshot=True, exact=True)]
                rows.append(_octant(Q(1, 16), budget, Q(1, 16))[1])
            json.dumps(rows[0])  # the ordinary summary stays printable
            for row in rows:
                self.assertTrue(_passed(row), row)
            self.assertGreater(len(taken), 100)
            self.assertEqual(budget.reserved_bytes, 0)
            results.append((rows, taken))
        self.assertEqual(results[-1], results[0])
        # The later start is the earlier end's geometry, cell for cell.
        self.assertEqual(results[0][0][2]['rows'], results[0][0][1]['rows'])

    def test_a_refused_trim_or_new_cell_leaves_nothing_reserved(self):
        from unittest.mock import patch
        from atlas_shared.execution.budgets import MemoryLimitError
        from atlas_tectonics.integration.geometry import volume_bounds as B

        kernel = B._resident()
        budget = WorkBudget(64 << 20)
        supports, keys = _shell((-10, 0, 10), (10, 0, 3), [(3, 4, 0), (-4, 3, 0)], budget)
        held = budget.reserved_bytes
        real, cell = kernel._tight_local_bounds, V.CartesianCell
        taken = []

        def refuse(*args):
            with budget.reserve(1 << 40, category='test'):
                raise AssertionError('admitted')

        def trim(poly, box, arena):
            taken.append(real(poly, box, arena))
            return taken[-1]

        def build(lower, upper, *args, **kwargs):
            return refuse() if (lower, upper) in taken else cell(lower, upper, *args, **kwargs)
        build.from_record = cell.from_record
        # First the trim itself is refused, then the cell built from the first trim taken.
        for stand_in in (refuse, trim):
            failed = None
            with patch.object(kernel, '_tight_local_bounds', stand_in), patch.object(V, 'CartesianCell', build):
                for support, key in zip(supports, keys, strict=True):
                    try:
                        D.component_volume_bounds(support, key, endpoint='start', max_width_m3=Q(128),
                                                  max_leaves=256, positive_witness=True, budget=budget)
                    except MemoryLimitError as error:
                        failed = error.component_volume_failure['exception_type'], hasattr(error, 'component_split_failure')
                        break
            self.assertEqual(failed, ('MemoryLimitError', False))
            self.assertEqual(budget.reserved_bytes, held)


class KnownAnswers(unittest.TestCase):
    def test_wall_velocity_coefficients(self):
        from atlas_tectonics.integration.geometry import volume_overlap as O

        cell = V.CartesianCell((0, 0, 0), (2, 3, 4), (1, -2, 3), budget=WorkBudget(1 << 20))
        for end in (0, 1):
            face = W._face(cell, 0, end)
            for omega in ((Q(1, 3), Q(-2, 5), Q(3, 7)), (0, 0, 0)):
                expected = tuple(O._dot(face[3], O._cross(omega, face[j])) for j in (1, 2, 0))
                self.assertEqual(W._wall_velocities(face, omega), expected)

    def test_worker_measure_leaves_its_id_to_the_adopter(self):
        from unittest.mock import patch

        budget = WorkBudget(64 << 20)
        supports, keys = _shell((-10, 0, 10), (10, 0, 3), [(3, 4, 0), (-4, 3, 0)], budget)
        support, key = supports[0], next(iter(keys))

        def measure():
            return D.component_volume_bounds(support, key, endpoint='start', max_width_m3=Q(128),
                                             max_leaves=256, positive_witness=True, budget=budget)
        hashes = []
        real = D._effort_hash
        with patch.object(D, '_effort_hash', lambda *args: hashes.append(1) or real(*args)):
            serial = measure()
            self.assertEqual((len(hashes), hasattr(serial, '_measure_id')), (1, True))
            with D._defer_worker_measure_id():
                worker = measure()
            self.assertEqual((len(hashes), hasattr(worker, '_measure_id')), (1, False))
            self.assertEqual(worker._json, serial._json)
            self.assertEqual((worker.measure_id, len(hashes)), (serial.measure_id, 2))     # made once, on demand
            with self.assertRaises(ZeroDivisionError), D._defer_worker_measure_id():
                1/0
            self.assertTrue(hasattr(measure(), '_measure_id'))
        # The assembled partition bounds carry the same id from a worker's measures.
        lines = (0, Q(1, 2), 1)
        cells, names = _shell(lines, (2, Q(11, 10), Q(19, 10)), [(1, -1, 0)], budget)
        serial = _initial(lines, cells, names, Q(1, 16), budget, relative=Q(1, 16))[1]
        with D._defer_worker_measure_id():
            worker = _initial(lines, cells, names, Q(1, 16), budget, relative=Q(1, 16))[1]
        self.assertEqual((worker.bounds_id, worker.record()), (serial.bounds_id, serial.record()))

    def test_signed_wall_and_moving_edge(self):
        budget = WorkBudget(256 << 20)
        for case in ('box', 'component', 'reverse', 'interface'):
            with self.subTest(case=case):
                row = _sweep(case, Q(1, 1000), 8, budget)
                self.assertTrue(_passed(row), row)
                self.assertGreater(max(row[s]['lower'] for s in ('inward', 'outward')), 0)
        # A wedge about 1.1 degrees wide that turns 2.9 degrees: eight leaves cannot make it narrow, only correct.
        row = _sweep('thin', Q(1, 1000), 8, budget)
        self.assertEqual({row[s]['containment'] for s in ('inward', 'outward')}, {'yes'}, row)

    def test_shell_and_octant(self):
        budget = WorkBudget(256 << 20)
        for spin in (0, Q(1, 10)):
            row = _quarters(spin, Q(4096), budget)
            self.assertTrue(_passed(row), row)
        inputs, row = _octant(Q(1, 16), budget, Q(1, 16))
        self.assertTrue(_passed(row), row)
        # The inner sphere cuts the origin voxel. Its physical witness is only a subset.
        cell = next(c for c in inputs[1].record()['cells'] if tuple(c['voxel_index']) == (0, 0, 0))
        query, = cell['initial_accuracy']['queries']
        self.assertEqual(query['leaves'], 1)
        self.assertTrue(0 < W._decode(cell['positive_witness_m3']) < W._decode(cell['volume_bounds_m3'][0]))
        self.assertTrue(_passed(_facets(_mesh(inputs, Q(2), None, budget))))

    def test_shell_centre(self):
        from atlas_tectonics.integration.geometry.shell_volume import nearest_to_origin
        budget = WorkBudget(64 << 20)
        for lower, upper, nearest, empty in (
                ((-3,)*3, (3,)*3, (0, 0, 0), False),
                ((-1,)*3, (7,)*3, (0, 0, 0), False),
                ((-3,)*3, (9,)*3, (0, 0, 0), False),
                ((1, -1, -1), (7, 1, 1), (1, 0, 0), False),
                ((1, 1, -3), (5, 5, 3), (1, 1, 0), False),
                ((1, 1, 2), (4,)*3, (1, 1, 2), True),
                ((Q(-1, 2),)*3, (Q(1, 2),)*3, (0, 0, 0), True)):
            with self.subTest(lower=lower), D.B._Arena(budget) as arena:
                box = V.CartesianCell(lower, upper, budget=budget)
                poly = D.B._owned_box(box, arena)
                vertices = D.B._points(poly)
                vertex = min((V._dot(v, v), v) for v in vertices)
                square, foot = nearest_to_origin(poly, vertex, arena)
                self.assertEqual((square, foot), (V._dot(nearest, nearest), nearest))
                self.assertTrue(all(V._dot(foot, v) >= square for v in vertices))
                point = D._shell_centre(D.B, poly, vertices, D.B._barycentre(poly), (Q(1), Q(4)), arena)
                if empty:
                    self.assertIs(point, D._EMPTY_SHELL)
                else:
                    self.assertTrue(1 < V._dot(point, point) < 4)
                    self.assertTrue(all(a < x < b for a, x, b in zip(lower, point, upper, strict=True)))

        # The box crosses the shell. The clipped face x = floor has all corners outside.
        layer = V.RadialLayer(2, 0, 1, budget=budget)
        box = V.CartesianCell((0, -3, -3), (6, 3, 3), budget=budget)
        for floor in (Q(21, 10), Q(2), Q(19, 10), 2-Q(1, 1 << 60)):
            with self.subTest(floor=floor), D.B._Arena(budget) as arena:
                plane = dict(_plane((1, 0, 0)), offset=V._encoded(floor))
                shell = [None]
                bounds, point = D._component_volume_leaf(
                    layer, box, (('x', 1),), {'x': plane}, Q(0), 0, arena,
                    witness_point=True, detail={}, _shell_out=shell)
                if floor >= 2:
                    self.assertEqual((bounds, point), ((0, 0), None))
                elif floor == Q(19, 10):
                    self.assertTrue(floor < point[0] < 2)
                    self.assertTrue(0 < bounds[0] <= shell[0][0])
                else:
                    # A nonempty sliver beyond the 48 halvings must remain undecided.
                    self.assertEqual((bounds[0], point, shell[0]), (0, None, None))
                    self.assertGreater(bounds[1], 0)

        # Only the edge x = y = 1 reaches the shell among the clipped box's edges.
        with D.B._Arena(budget) as arena:
            cuts = {name: dict(_plane(normal), offset=V._encoded(Q(1)))
                    for name, normal in (('x', (1, 0, 0)), ('y', (0, 1, 0)))}
            shell = [None]
            bounds, point = D._component_volume_leaf(
                layer, box, (('x', 1), ('y', 1)), cuts, Q(0), 0, arena,
                witness_point=True, detail={}, _shell_out=shell)
            self.assertTrue(0 < bounds[0] <= shell[0][0])
            self.assertTrue(point[0] > 1 and point[1] > 1 and V._dot(point, point) < 4)

    def test_initial_width_is_shared_only_when_the_relative_bound_cannot_cover_the_total(self):
        budget = WorkBudget(256 << 20)
        lines = (0, Q(1, 2), 1)
        supports, keys = _shell(lines, (2, Q(11, 10), Q(19, 10)), [(1, -1, 0)], budget)
        # The whole shell holds 3.05 m3, so a relative bound of 1/16 allows 0.19 m3 in all.
        for total, requested in ((Q(1, 5), Q(1, 5)), (Q(1, 16), Q(1, 16)/len(keys))):
            with self.subTest(total=total):
                cells = _initial(lines, supports, keys, total, budget, relative=Q(1, 16))[1].record()['cells']
                self.assertEqual({W._decode(c['initial_accuracy']['absolute_width_m3']) for c in cells}, {requested})
                self.assertLessEqual(sum(W._decode(hi)-W._decode(lo)
                                         for lo, hi in (c['volume_bounds_m3'] for c in cells)), total)


if __name__ == '__main__':
    resource = WorkBudget(256 << 20)
    start = perf_counter()
    passed = True
    for result in measurements(resource):
        passed &= _passed(result)
        print(json.dumps(dict(result, elapsed_s=perf_counter()-start,
                              peak_reserved_bytes=resource.peak_reserved_bytes)), flush=True)
    raise SystemExit(int(not passed))
