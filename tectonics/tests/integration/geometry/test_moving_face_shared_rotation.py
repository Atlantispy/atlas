"""Shared-pose correlated values on offset Cartesian faces (moving_face_moments, #114 exterior walls)."""
from fractions import Fraction as Q
import unittest
from unittest import mock

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.geometry import moving_face_moments as M
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import volume_bounds as B
from atlas_tectonics.integration.geometry import volume_overlap as O
from atlas_tectonics.integration.geometry import wall_measures as W

SPIN = (Q(0), Q(1, 10), Q(1, 10))
TILT = (Q(0), Q(1, 50), Q(1, 50))
UP = ((Q(10), Q(10), Q(70)), (Q(20), Q(20), Q(80)), 1)       # face z=80
DOWN = ((Q(10), Q(10), Q(70)), (Q(20), Q(20), Q(80)), 0)    # face z=70 with outward w=(0,0,-1): hw=-70
TURNED = dict(origin_m=(Q(2), Q(-3), Q(1)), basis=((Q(3, 5), Q(4, 5), Q(0)), (Q(-4, 5), Q(3, 5), Q(0)), (Q(0), Q(0), Q(1))))


def _fallback(record, component, layer, face, omega, arena):
    velocity = tuple(O._dot(face[3], O._cross(omega, p)) for p in (face[1], face[2], face[0]))

    def fallback(bounds, start, end, level):
        with W._chain(arena) as chain:
            rectangle = W._rectangle(bounds)
            posed = {n: G._constraint_boxes(record['constraints'][n], start, end, level, arena)
                     for n, _ in component['constraints']}
            extrema = G._face_coordinate_extrema(face, bounds)
            radial = W._radial_planes_pair(face, bounds, layer, W._face_dots(face),
                                           (layer.bottom_radius_m**2, layer.top_radius_m**2))
            shapes = []
            for inner in (True, False):
                polygon = rectangle
                for name, sign in component['constraints']:
                    normal, offset = posed[name]
                    polygon = chain.clip(polygon, G._boxed_constraint_lines(face, extrema, normal, offset, sign, inner))
                    if not polygon:
                        break
                for line in radial[0 if inner else 1]:
                    polygon = chain.clip(polygon, line)
                shapes.append(polygon)
            return tuple(tuple(chain.integral(chain.clip(p, tuple(s*q for q in velocity)), tuple(s*q for q in velocity))
                               *(end-start) for p in shapes) for s in (-1, 1))
    return fallback


def _wall(*, rectangle, cell=UP, frame=None, theta=(Q(0),)*3, sign=1, eps=Q(1, 10**16), reverse=False, work=1 << 24):
    """Planes through one face vertex, with a cut eps off it: Class A (interior vertex) or B (on edge u=hi)."""
    G._ROTATION_TABLE.clear()
    budget = WorkBudget(64 << 20, max_predicate_work_units=work)
    lo, hi, end = cell
    face = W._face(V.CartesianCell(lo, hi, **(frame or {}), budget=budget), 2, end)
    layer = V.RadialLayer(Q(100), Q(0), Q(100), budget=budget)
    (u0, u1), (v0, _) = face[4]
    u, v = (u1, v0+5) if rectangle else (u0+3, v0+3)
    vertex = tuple(face[0][j]+u*face[1][j]+v*face[2][j] for j in range(3))
    m1, m2 = O._cross(vertex, (Q(1), Q(0), Q(0))), O._cross(vertex, (Q(0), Q(1), Q(0)))
    normals = ({'m1': m1, 'c': tuple(a+eps*x for a, x in zip(m1, vertex, strict=True))} if rectangle else
               {'a_m1': m1, 'b_m2': m2, 'c_cut': tuple(a+b+eps*x for a, b, x in zip(m1, m2, vertex, strict=True))})

    def plane(normal):
        if any(theta):
            return {'kind': 'snapshot-rotated', 'snapshot_offset_s': G._qtext(Q(1)),
                    'angular_velocity_rad_s': G._store_vec(SPIN),
                    'constraint': {'kind': 'rotated-normal', 'normal': G._store_vec(normal),
                                   'angular_velocity_rad_s': G._store_vec(theta)}}
        return {'kind': 'rotated-normal', 'normal': G._store_vec(normal), 'angular_velocity_rad_s': G._store_vec(SPIN)}
    constraints, literals = {n: plane(v) for n, v in normals.items()}, [(n, sign) for n in normals]
    if reverse:
        constraints, literals = dict(reversed(list(constraints.items()))), literals[::-1]
    record, component = {'constraints': constraints}, {'constraints': literals}
    with B._Arena(budget) as arena:
        result = M.integrate(record, component, layer, face, SPIN, (), (Q(1, 10**12), Q(1, 10**12)), Q(1, 100),
                             fallback=_fallback(record, component, layer, face, SPIN, arena), max_leaves=8, arena=arena)
        return result, arena.work_units


class OffsetFaceSharedRotation(unittest.TestCase):
    def _resolves_inside_the_unshortcut_bound(self, **case):
        bounds, leaves, met = _wall(**case)[0]
        self.assertEqual((leaves, met), (1, True))
        with mock.patch.object(M, '_shared_rotation_predicate', lambda *a, **k: lambda *a: None):
            coarse = _wall(**case, work=1 << 28)[0][0]    # the subdivided route needs far more work
        for (lo, hi), (clo, chi) in zip(bounds, coarse, strict=True):
            self.assertTrue(clo <= lo <= hi <= chi)

    def test_two_moving_planes(self):
        for case in (dict(), dict(theta=TILT), dict(cell=DOWN, sign=-1)):
            with self.subTest(**case):
                self._resolves_inside_the_unshortcut_bound(rectangle=False, **case)

    def test_moving_plane_and_rectangle_edge(self):
        for case in (dict(), dict(theta=TILT), dict(cell=DOWN, sign=-1), dict(frame=TURNED)):
            with self.subTest(**case):
                self._resolves_inside_the_unshortcut_bound(rectangle=True, **case)

    def test_constraint_order_does_not_change_the_result(self):
        for rectangle in (False, True):
            with self.subTest(rectangle=rectangle):
                self.assertEqual(_wall(rectangle=rectangle, theta=TILT), _wall(rectangle=rectangle, theta=TILT, reverse=True))


if __name__ == '__main__':
    unittest.main()
