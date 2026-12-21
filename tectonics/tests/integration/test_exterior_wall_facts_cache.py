"""Focused unit tests for pass-local exterior wall fact reuse in differential_ale."""
from fractions import Fraction as Q
from itertools import product
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from atlas_tectonics.integration.geometry import differential_ale as DA
from atlas_tectonics.integration.geometry import volume as V


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _plane_path_identity(path):
    normal, theta, omega = path
    first = next(q for q in normal if q)
    return (tuple(q / first for q in normal), theta, omega), (1 if first > 0 else -1)


class _FakeOwned:
    live_count = 0
    max_live = 0

    def __init__(self, value):
        self.value = value
        self._closed = False
        _FakeOwned.live_count += 1
        _FakeOwned.max_live = max(_FakeOwned.max_live, _FakeOwned.live_count)

    def close(self):
        if not self._closed:
            self._closed = True
            _FakeOwned.live_count -= 1

    def __del__(self):
        self.close()


class _FakeStreams:
    def add(self, *args, **kwargs):
        pass

    def exchange(self, *args, **kwargs):
        pass

    def keep(self, *args, **kwargs):
        pass


class _FakeObserver:
    def __init__(self):
        self.parts = []
        self.marks = []

    def part(self, name, seconds):
        self.parts.append((name, seconds))

    def mark(self, name):
        self.marks.append(name)

    def wall(self, *args):
        pass

    def lookahead(self, *args):
        pass

    def begin_interface(self):
        pass

    def interface(self, *args):
        pass


def _make_voxel(lower, upper, cid):
    return SimpleNamespace(
        lower_m=tuple(Q(x) for x in lower),
        upper_m=tuple(Q(x) for x in upper),
        origin_m=(Q(0), Q(0), Q(0)),
        basis=((Q(1), Q(0), Q(0)), (Q(0), Q(1), Q(0)), (Q(0), Q(0), Q(1))),
        cell_id=cid,
    )


def _build_fixture():
    row0 = {
        'material_angular_velocity_rad_s': ['0', '0', '0'],
        'voxel_index': [0, 0, 0],
        'source_chart_id': 'c0',
        'plate_id': 'p1',
        'constraints': {
            'c_coin': {'kind': 'moving-ray-edge', 'name': 'c_coin', 'normal': [1, 0, 0]},
            'c_deform': {'kind': 'moving-ray-edge', 'name': 'c_deform', 'deforming': True},
            'c_fixed': {'kind': 'fixed-plane', 'name': 'c_fixed', 'normal': [0, 1, 0]},
        },
    }
    row1 = {
        'material_angular_velocity_rad_s': ['0', '0', '0'],
        'voxel_index': [1, 1, 1],
        'source_chart_id': 'c0',
        'plate_id': 'p1',
        'constraints': {
            'c_m': {'kind': 'fixed-plane', 'name': 'c_m', 'normal': [0, 0, 1], 'is_material': True},
        },
    }
    part0 = {'logical_cell_id': 'cell0', 'partition_path': ['0'], 'constraints': [('c_coin', 1), ('c_deform', 1), ('c_fixed', 1)]}
    part0b = {'logical_cell_id': 'cell0b', 'partition_path': ['0b'], 'constraints': [('c_fixed', -1)]}
    part1 = {'logical_cell_id': 'cell1', 'partition_path': ['1'], 'constraints': [('c_m', 1)]}
    components = {
        'cell0': ('sup0', row0, part0),
        'cell0b': ('sup0', row0, part0b),
        'cell1': ('sup1', row1, part1),
    }
    component_keys = {
        ((0, 0, 0), ('c0', ('0',))): 'cell0',
        ((0, 0, 0), ('c0', ('0b',))): 'cell0b',
        ((1, 1, 1), ('c0', ('1',))): 'cell1',
    }
    boxes = {
        (0, 0, 0): _make_voxel((0, 0, 0), (1, 1, 1), 'v0'),
        (1, 1, 1): _make_voxel((1, 1, 1), (2, 2, 2), 'v1'),
    }
    boundaries = {
        ('rigid', ((Q(1), Q(0), Q(0)), (), (Q(0), Q(0), Q(0)))): [
            {'boundary_id': 'b1', 'kind': 'ridge', 'left_plate_id': 'p1', 'right_plate_id': 'p2'}
        ]
    }
    return components, component_keys, boxes, boundaries


def _make_doubles():
    tracker = dict(
        owned_calls=0, load_vec_calls=0, face_calls=0, material_calls=0,
        rigid_calls=0, plane_path_id_calls=0, identity_calls=0, live_during_step=[],
    )

    def _rigid_plane_path(c):
        tracker['rigid_calls'] += 1
        tracker['live_during_step'].append(('rigid', _FakeOwned.live_count))
        if c.get('raise_in') == 'rigid':
            raise ValueError('bad rigid: ' + c.get('name', '?'))
        if c['kind'] == 'moving-ray-edge':
            if c.get('deforming'):
                return None
            return tuple(Q(x) for x in c['normal']), (), tuple(Q(x) for x in c.get('vel', (0, 0, 0)))
        if c['kind'] == 'fixed-plane':
            return tuple(Q(x) for x in c['normal']), (), (Q(0), Q(0), Q(0))
        return None

    def _material_plane(c, omega):
        tracker['material_calls'] += 1
        tracker['live_during_step'].append(('material', _FakeOwned.live_count))
        if c.get('raise_in') == 'material':
            raise ValueError('bad material: ' + c.get('name', '?'))
        if c.get('oom_in') == 'material':
            raise MemoryError('oom in material')
        if c.get('rec_in') == 'material':
            raise RecursionError('rec in material')
        return bool(c.get('is_material', False))

    def _plane_path_identity_tracked(path):
        tracker['plane_path_id_calls'] += 1
        tracker['live_during_step'].append(('plane_path_id', _FakeOwned.live_count))
        return _plane_path_identity(path)

    def _interface_identity(c):
        tracker['identity_calls'] += 1
        tracker['live_during_step'].append(('identity', _FakeOwned.live_count))
        if c.get('raise_in') == 'identity':
            raise ValueError('bad identity: ' + c.get('name', '?'))
        path = _rigid_plane_path(c)
        if path is not None:
            plane, orient = _plane_path_identity_tracked(path)
            return ('rigid', plane), orient
        if c['kind'] == 'moving-ray-edge':
            return ('deforming-ray-edge', c['name'].encode()), 1
        return None

    def _load_vec_tracked(v):
        tracker['load_vec_calls'] += 1
        return tuple(Q(x) for x in v)

    def _face_tracked(voxel, axis, end):
        tracker['face_calls'] += 1
        fixed = voxel.lower_m[axis] if end == 0 else voxel.upper_m[axis]
        origin = tuple(voxel.origin_m[j] + voxel.basis[j][axis] * fixed for j in range(3))
        normal = tuple((1 if end else -1) * voxel.basis[j][axis] for j in range(3))
        return origin, (), (), normal, ()

    def _owned_constraint(val):
        tracker['owned_calls'] += 1
        if isinstance(val, dict) and val.get('raise_in') == 'owned':
            raise RuntimeError('owned_constraint failed')
        return _FakeOwned(val)

    fake_d = SimpleNamespace(
        O=SimpleNamespace(_dot=_dot, _cross=_cross),
        _load_vec=_load_vec_tracked,
        _material_plane=_material_plane,
        _rigid_plane_path=_rigid_plane_path,
        _plane_path_identity=_plane_path_identity_tracked,
        _interface_identity=_interface_identity,
        _qtext=str,
    )
    fake_w = SimpleNamespace(
        _face=_face_tracked,
        _decode=Q,
        _hash=lambda d: str(hash(repr(sorted(d.items())))) if isinstance(d, dict) else str(d),
    )
    fake_s = SimpleNamespace(
        open_wall_batches=lambda *args, **kwargs: None,
        open_interface_batches=lambda *args, **kwargs: None,
    )
    return tracker, fake_d, fake_w, fake_s, _owned_constraint


class ExteriorWallFactsCacheTests(unittest.TestCase):
    def test_wait_fill_preserves_visit_order_and_stops_at_error(self):
        failure = ValueError('later wall')
        events = iter([{'query': True, 'key': key} for key in (0, 1)] + [{'error': failure}])
        offered = []
        controller = SimpleNamespace(limit=1, ahead=4, _pull=None, hungry=lambda: False, offer=offered.extend)
        windows = DA._wall_windows(events, controller)
        self.assertEqual(next(windows), [{'query': True, 'key': 0}])
        controller.hungry = lambda: True
        controller._pull()
        self.assertEqual([event['key'] for event in offered], [0, 1])
        self.assertEqual(list(windows), [[{'query': True, 'key': 1}], [{'error': failure}]])
        self.assertEqual(offered, [{'query': True, 'key': 0}, {'query': True, 'key': 1}, {'error': failure}])
        self.assertIsNone(controller._pull)

    def test_wait_fill_seconds_are_charged_once(self):
        now = 0
        waiting = False
        learned = []
        observer = _FakeObserver()
        reported = []
        observer.wall = lambda measured, seconds: reported.append(seconds)

        def events(*args):
            nonlocal now
            for key in ('a', 'b'):
                now += 2
                yield dict(key=key, support=key, axis=0, end=0, stock='stock', native=False,
                           other=None, found=None, query=True)

        def offer(batch):
            nonlocal now
            now += 3

        controller = SimpleNamespace(limit=1, ahead=4, _pull=None, hungry=lambda: waiting,
                                     offer=offer, prepare=lambda jobs: None, close_batch=lambda: None,
                                     begin_wall=lambda: None, close=lambda: None,
                                     wall=lambda *args: learned.append(args[-1]))

        def wall(*args):
            nonlocal now, waiting
            waiting = True
            controller._pull()
            waiting = False
            now += 7
            bounds = [('0', '1'), ('0', '1')]
            return 'w', dict(inward_volume_bounds_m3=bounds, outward_volume_bounds_m3=bounds)

        with patch.object(DA, 'perf_counter', lambda: now), patch.object(DA, '_exterior_wall_events', events), \
                patch.object(DA.S, 'open_wall_batches', return_value=controller), \
                patch.object(DA.S, 'open_interface_batches', return_value=None):
            DA._route_exterior_surfaces({}, (), {}, {}, {}, {}, {}, _FakeStreams(),
                                         wall=wall, interface=None, _observer=observer)
        self.assertEqual(reported, [7, 7])
        self.assertEqual(learned, reported)
        self.assertEqual(dict(observer.parts)['fixed-walls:events'], 4)
        self.assertEqual(dict(observer.parts)['fixed-walls:schedule'], 6)
        self.assertEqual(sum(reported) + sum(seconds for _, seconds in observer.parts), now)

    def setUp(self):
        _FakeOwned.live_count = 0
        _FakeOwned.max_live = 0

    def test_pass_local_reuse_ownership_and_observer_parts(self):
        tracker, fake_d, fake_w, fake_s, fake_owned = _make_doubles()
        comps, ckeys, boxes, boundaries = _build_fixture()
        observer = _FakeObserver()
        wall_fn = lambda *args: ('w', {'inward_volume_bounds_m3': ['0', '0'], 'outward_volume_bounds_m3': ['0', '0']})
        iface_fn = lambda *args, **kwargs: ('i', {'inward_volume_bounds_m3': ['0', '0'], 'outward_volume_bounds_m3': ['0', '0']})

        with patch.multiple(DA, D=fake_d, W=fake_w, S=fake_s, owned_constraint=fake_owned):
            owned = DA._route_exterior_surfaces(
                comps, ckeys, boxes, {}, {}, boundaries, {}, _FakeStreams(),
                wall=wall_fn, interface=iface_fn, _observer=observer,
            )

        self.assertEqual(len(owned), 1)
        self.assertEqual(tracker['owned_calls'], 4)
        self.assertEqual(tracker['load_vec_calls'], 2)
        self.assertEqual(tracker['face_calls'], 12)
        self.assertEqual(tracker['material_calls'], 4)
        self.assertEqual(tracker['rigid_calls'], 4)
        self.assertEqual(tracker['plane_path_id_calls'], 2)
        self.assertEqual(tracker['identity_calls'], 2)
        self.assertEqual(_FakeOwned.live_count, 0)
        self.assertEqual(_FakeOwned.max_live, 1)
        self.assertTrue(all(live == 1 for _, live in tracker['live_during_step']))
        self.assertEqual([name for name, _ in observer.parts],
                         ['fixed-walls:events', 'fixed-walls:schedule', 'fixed-walls:groups'])

    def test_literal_releases_owner_on_normal_deferred_and_raised_paths(self):
        _, fake_d, fake_w, fake_s, fake_owned = _make_doubles()
        comps, _, _, _ = _build_fixture()
        _, row0, _ = comps['cell0']
        row_err = {
            'constraints': {
                'bad_fixed': {'kind': 'fixed-plane', 'name': 'bad_fixed', 'normal': [0, 1, 0], 'raise_in': 'material'},
                'bad_mov': {'kind': 'moving-ray-edge', 'name': 'bad_mov', 'normal': [1, 0, 0], 'raise_in': 'material'},
                'bad_owned': {'kind': 'fixed-plane', 'name': 'bad_owned', 'normal': [0, 1, 0], 'raise_in': 'owned'},
            }
        }
        cache = DA._wall_cache()
        omega = (Q(0), Q(0), Q(0))
        with patch.multiple(DA, D=fake_d, W=fake_w, S=fake_s, owned_constraint=fake_owned):
            DA._literal(row0, 'c_coin', omega, cache, True)
            self.assertEqual(_FakeOwned.live_count, 0)

            fact_deferred = DA._literal(row_err, 'bad_fixed', omega, cache, True)
            self.assertIs(type(fact_deferred[1]), DA._Raised)
            self.assertEqual(_FakeOwned.live_count, 0)

            try:
                DA._literal(row_err, 'bad_mov', omega, cache, True)
                self.fail('expected ValueError')
            except ValueError as exc:
                self.assertEqual(_FakeOwned.live_count, 0)
                self.assertIn('bad material', str(exc))

            with self.assertRaisesRegex(RuntimeError, 'owned_constraint failed'):
                DA._literal(row_err, 'bad_owned', omega, cache, True)
            self.assertEqual(_FakeOwned.live_count, 0)

            with self.assertRaises(KeyError):
                DA._literal(row_err, 'missing_name', omega, cache, True)
            self.assertEqual(_FakeOwned.live_count, 0)

    def test_deferred_error_order_and_immediate_resource_error_propagation(self):
        cases = [
            ('non_moving_material_deferred', lambda r0, r1: r0['constraints']['c_fixed'].update(raise_in='material'), ValueError, True),
            ('deforming_identity_deferred', lambda r0, r1: r0['constraints']['c_deform'].update(raise_in='identity'), ValueError, True),
            ('moving_material_immediate', lambda r0, r1: r0['constraints']['c_deform'].update(raise_in='material'), ValueError, False),
            ('oom_immediate', lambda r0, r1: r0['constraints']['c_fixed'].update(oom_in='material'), MemoryError, False),
            ('recursion_immediate', lambda r0, r1: r0['constraints']['c_fixed'].update(rec_in='material'), RecursionError, False),
        ]
        iface_fn = lambda *args, **kwargs: ('i', {'inward_volume_bounds_m3': ['0', '0'], 'outward_volume_bounds_m3': ['0', '0']})
        for label, mutate, exc_type, expect_walls_run in cases:
            with self.subTest(label=label):
                _, fake_d, fake_w, fake_s, fake_owned = _make_doubles()
                comps, ckeys, boxes, boundaries = _build_fixture()
                mutate(comps['cell0'][1], comps['cell1'][1])
                wall_calls = [0]

                def wall_fn(*args):
                    wall_calls[0] += 1
                    return 'w', {'inward_volume_bounds_m3': ['0', '0'], 'outward_volume_bounds_m3': ['0', '0']}

                with patch.multiple(DA, D=fake_d, W=fake_w, S=fake_s, owned_constraint=fake_owned):
                    with self.assertRaises(exc_type):
                        DA._route_exterior_surfaces(
                            comps, ckeys, boxes, {}, {}, boundaries, {}, _FakeStreams(),
                            wall=wall_fn, interface=iface_fn,
                        )
                if expect_walls_run:
                    self.assertGreater(wall_calls[0], 0)
                else:
                    self.assertEqual(wall_calls[0], 0)
                self.assertEqual(_FakeOwned.live_count, 0)


class VoxelOwnersTests(unittest.TestCase):
    @staticmethod
    def _brute_inside(a, b):
        return (a.origin_m == b.origin_m and a.basis == b.basis and
                all(b.lower_m[j] <= a.lower_m[j] and a.upper_m[j] <= b.upper_m[j] for j in range(3)))

    def test_voxel_owners_matches_brute_force_ties_frames_and_irregular_grids(self):
        origin = (Q(0), Q(0), Q(0))
        basis = ((Q(1), Q(0), Q(0)), (Q(0), Q(1), Q(0)), (Q(0), Q(0), Q(1)))
        other_origin = (Q(1), Q(0), Q(0))
        rotated = ((Q(0), Q(-1), Q(0)), (Q(1), Q(0), Q(0)), (Q(0), Q(0), Q(1)))
        grids = [
            ('monotonic_and_zero_width', ((Q(0), Q(1), Q(1), Q(3)), (Q(0), Q(2), Q(5)), (Q(-1), Q(0), Q(2)))),
            ('irregular_separated_runs', ((Q(2), Q(0), Q(1), Q(0), Q(2)), (Q(0), Q(1)), (Q(0), Q(1)))),
            ('empty_axis', ((Q(0),), (Q(0), Q(1)), (Q(0), Q(1)))),
        ]
        for label, lines in grids:
            with self.subTest(label=label):
                boxes = {at: V.CartesianCell(tuple(lines[j][at[j]] for j in range(3)),
                                            tuple(lines[j][at[j] + 1] for j in range(3)), origin, basis)
                         for at in product(*(range(len(a) - 1) for a in lines))}
                native_boxes = [
                    V.CartesianCell((Q(1), Q(0), Q(0)), (Q(3), Q(2), Q(2)), origin, basis),
                    V.CartesianCell((Q(0), Q(0), Q(-1)), (Q(3), Q(5), Q(2)), other_origin, basis),
                    V.CartesianCell((Q(1), Q(0), Q(-1)), (Q(3), Q(5), Q(2)), origin, rotated),
                    V.CartesianCell((Q(0), Q(0), Q(-1)), (Q(2), Q(2), Q(1)), origin, basis),
                    V.CartesianCell((Q(1), Q(0), Q(-1)), (Q(3), Q(5), Q(2)), origin, basis),  # overlaps 0 later
                    V.CartesianCell((Q(2), Q(0), Q(0)), (Q(1), Q(1), Q(1)), origin, basis),  # inverted lo > hi
                    V.CartesianCell((Q(1), Q(0), Q(0)), (Q(1), Q(5), Q(2)), origin, basis),  # exact [1,1] slab
                ]
                basal = [
                    ({'stock_id': 's_hi'}, V.CartesianCell((Q(1), Q(2), Q(-1)), (Q(3), Q(5), Q(2)), origin, basis)),
                    ({'stock_id': 's_wrong'}, V.CartesianCell((Q(0), Q(0), Q(-1)), (Q(3), Q(5), Q(2)), origin, rotated)),
                    ({'stock_id': 's_lo'}, V.CartesianCell((Q(0), Q(0), Q(-1)), (Q(3), Q(5), Q(0)), origin, basis)),
                    ({'stock_id': 's_lo2'}, V.CartesianCell((Q(0), Q(0), Q(-1)), (Q(3), Q(5), Q(2)), origin, basis)),
                ]
                shape = tuple(max(0, len(a) - 1) for a in lines)
                ordered = all(a[k] <= a[k + 1] for a in lines for k in range(len(a) - 1))
                native_at = DA._voxel_owners(enumerate(native_boxes), lines, shape, ordered, origin, basis)
                excluded_at = DA._voxel_owners(basal, lines, shape, ordered, origin, basis)

                expected_native = {at: next((i for i, b in enumerate(native_boxes)
                                             if self._brute_inside(v, b)), None)
                                   for at, v in boxes.items()}
                expected_excluded = {}
                for at, v in boxes.items():
                    found = [s for s, b in basal if self._brute_inside(v, b)]
                    if found:
                        expected_excluded[at] = found[0]
                self.assertTrue(set(native_at).issubset(boxes))
                self.assertEqual({at: native_at.get(at) for at in boxes}, expected_native)
                self.assertEqual(excluded_at, expected_excluded)


if __name__ == '__main__':
    unittest.main()
