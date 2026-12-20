"""Shared I03 spherical history controls and worlds for tests.
SPDX-License-Identifier: AGPL-3.0-only
"""
from decimal import Decimal, localcontext
from fractions import Fraction
import json
import math

import numpy as np

import tests.fixtures.i02_workflow_fixtures as F2
import tests.fixtures.i03_fixtures as F
from atlas_tectonics.integration import bridges as B, transfer as T
from atlas_tectonics.integration.geometry import junction_paths as GP, sphere as S
from atlas_tectonics.kinematics import Rotation

CASE2 = json.loads((F.CASES/'i03_controls_v2.json').read_text(encoding='utf-8'))
CASE3 = json.loads((F.CASES/'i03_controls_v3.json').read_text(encoding='utf-8'))
CASE4 = json.loads((F.CASES/'i03_controls_v4.json').read_text(encoding='utf-8'))
RELATIVE = F.tolerance('relative')
AREA_SR = F.tolerance('area_closure_absolute_sr')


def v2_control(name):
    return CASE2['controls'][name]


def v3_control(name):
    return CASE3['controls'][name]


def v4_control(name):
    return CASE4['controls'][name]


def footprint(rule, representation='3d', azimuth_deg=None, region='region', faces=None, tolerance=None):
    lon, lat = rule['centre_lon_lat_deg']
    top, bottom = v3_control('bridge_identity')['depth_m']
    return B.Footprint(region, tuple(faces or rule['footprint_faces']), math.radians(lon), math.radians(lat),
                       math.radians(rule.get('azimuth_deg', 0.) if azimuth_deg is None else azimuth_deg), top, bottom,
                       representation, tolerance)


def unchanged(extract):
    return B.RegionalResult(extract.extract_id, extract.footprint.representation, dict(extract.pieces))


_JUNCTION_PATHS = v4_control('junction_paths')


def junction_paths_world(tilt=None, *, epoch=F.EPOCH, time_s=F.START):
    vertices, rings = F.sector_mesh(tuple(_JUNCTION_PATHS['longitudes_deg']), tuple(_JUNCTION_PATHS['latitudes_deg']), tilt=tilt)
    def owner(name):
        south = name.endswith('south') or ('-b' in name and int(name[-2:]) < 2)
        return 'O' if south else 'P%d' % (F.sector_of(name)//4)
    faces = tuple(S.Face(name, owner(name), ring) for name, ring in rings.items())
    boundaries = []
    for k in range(3):
        i = 4*k
        boundaries.append(S.Boundary('ridge%d' % k, S.RIDGE, 'P%d' % ((k-1) % 3), 'P%d' % k,
                                     tuple(F.vertex(i, j) for j in range(2, 5))+('N',), F.origin(), accretion_fraction=.5))
        boundaries.append(S.Boundary('trench%d' % k, S.TRENCH, 'P%d' % k, 'O',
                                     tuple(F.vertex(j % 12, 2) for j in range(i, i+5)), F.origin(),
                                     subducting_side='left'))
    return S.build_network(sphere=F.sphere(), vertices=vertices, faces=faces,
                           plates=tuple(S.Plate(p, F.IDENTITY) for p in ('O', 'P0', 'P1', 'P2')),
                           boundaries=tuple(boundaries), epoch_id=epoch, time_s=time_s)


def junction_paths_motion(accuracy=_JUNCTION_PATHS['accuracy_rad'], ceiling=_JUNCTION_PATHS['max_segments'], tilt=None):
    rate = np.array(_JUNCTION_PATHS['junction_rate_rad'])
    turn = (lambda r: r) if tilt is None else (lambda r: tilt.inverse().then(r).then(tilt))
    rotations = {'O': F.IDENTITY}
    for k in range(3):
        lon = math.radians(60+120*k)
        rotations['P%d' % k] = turn(GP.exponential(rate+_JUNCTION_PATHS['spread_rad']*np.array((-math.sin(lon), math.cos(lon), 0.))))
    # An initially tilted declaration has identity local plate frames, so its supplied local axes are tilted too.
    path = T.JunctionPath('junction:N', 'O', turn(GP.exponential(rate)), accuracy, ceiling)
    return T.Motion(0, 1, rotations, supplies=tuple(s for k in range(3) for s in F.both_sides('ridge%d' % k)),
                    sinks=tuple(F.sink('trench%d' % k) for k in range(3)), junction_paths=(path,))


def hemispheres(tilt=None, fraction=.5):
    rule = v2_control('hemispheres')
    lons, lats = rule['longitudes_deg'], rule['latitudes_deg']
    equator, half, count = lats.index(0), len(lons)//2, len(lons)
    vertices, rings = F.sector_mesh(lons, lats, tilt=tilt)

    def owner(name):
        south = name.endswith('south') or ('-b' in name and int(name[-2:]) < equator)
        return 'O' if not south else ('S1' if F.sector_of(name) < half else 'S2')
    faces = tuple(S.Face(name, owner(name), ring) for name, ring in rings.items())
    boundaries = (
        S.Boundary('trench-s1', S.TRENCH, 'O', 'S1', tuple(F.vertex(i, equator) for i in range(half+1)), F.origin(),
                   subducting_side='right'),
        S.Boundary('trench-s2', S.TRENCH, 'O', 'S2', tuple(F.vertex(i % count, equator) for i in range(half, count+1)),
                   F.origin(), subducting_side='right'),
        S.Boundary('ridge', S.RIDGE, 'S1', 'S2', tuple(F.vertex(0, j) for j in range(equator, -1, -1))+('S',)
                   + tuple(F.vertex(half, j) for j in range(equator+1)), F.origin(), accretion_fraction=fraction))
    plates = tuple(S.Plate(name, F.IDENTITY) for name in ('O', 'S1', 'S2'))
    return S.build_network(sphere=F.sphere(), vertices=vertices, faces=faces, plates=plates, boundaries=boundaries,
                           epoch_id=F.EPOCH, time_s=F.START)


def check_state(test, state):
    network, material = state.network, state.material
    test.assertTrue(material.closure()['identity_exact'])
    test.assertLessEqual(abs(network.statistics['area_residual_sr']), AREA_SR)
    for index, area in enumerate(network.face_area_m2):
        held = math.fsum(material.stock[material.piece_face == index, 0])
        test.assertLessEqual(abs(held-area), max(RELATIVE*area, float(material.occupancy_allowance_m2[index])))


def rotating_north(lons=None, sectors=None, moved=None, n2_carrier='right', epoch=F.EPOCH, start=F.START):
    rule = v2_control('rotating_north')
    lons, lats = lons or rule['longitudes_deg'], rule['latitudes_deg']
    sectors = sectors or rule['plate_sectors']
    equator, count, bands = lats.index(0), len(lons), len(lats)
    first, last = sectors[0], sectors[-1]+1
    vertices, rings = F.sector_mesh(lons, lats)
    if moved is not None:
        vertices[moved['name']] = F.direction(*moved['to_lon_lat_deg'])

    def owner(name):
        if name.endswith('south') or ('-b' in name and int(name[-2:]) < equator):
            return 'S'
        return 'N1' if F.sector_of(name) in sectors else 'N2'
    faces = tuple(S.Face(name, owner(name), ring) for name, ring in rings.items())
    boundaries = (
        S.Boundary('seam-west', S.TRANSFORM, 'N2', 'N1', tuple(F.vertex(first, j) for j in range(equator, bands))+('N',),
                   F.origin()),
        S.Boundary('seam-east', S.TRANSFORM, 'N2', 'N1', ('N',)+tuple(F.vertex(last, j) for j in range(bands-1, equator-1, -1)),
                   F.origin()),
        S.Boundary('equator-n1', S.TRANSFORM, 'N1', 'S', tuple(F.vertex(i, equator) for i in range(first, last+1)),
                   F.origin(), carrier_side='right'),
        S.Boundary('equator-n2', S.TRANSFORM, 'N2', 'S',
                   tuple(F.vertex(i % count, equator) for i in range(last, count+first+1)), F.origin(),
                   carrier_side=n2_carrier))
    plates = tuple(S.Plate(name, F.IDENTITY) for name in ('N1', 'N2', 'S'))
    return S.build_network(sphere=F.sphere(), vertices=vertices, faces=faces, plates=plates, boundaries=boundaries,
                           epoch_id=epoch, time_s=start)


def north_motion(step):
    """rotating_north's motion for interval ``step``: N1 and N2 turn by omega, S is fixed."""
    turn = F.spin(v2_control('rotating_north')['omega_deg'])
    return T.Motion(step, step+1, {'N1': turn, 'N2': turn, 'S': F.IDENTITY})


def four_north(tilt=None):
    """The carried_ridge world: four northern plates over S, a ridge carried by N2 ending on S's equator line."""
    rule = v2_control('carried_ridge')
    lons, lats = rule['longitudes_deg'], v2_control('rotating_north')['latitudes_deg']
    equator, bands, count = lats.index(0), len(lats), len(lons)
    vertices, rings = F.sector_mesh(lons, lats, tilt=tilt)
    ia, iw, ie, ib = (lons.index(rule[key]) for key in ('ridge_lon', 'trench_w_lon', 'trench_e_lon', 'ridge_b_lon'))

    def owner(name):
        if name.endswith('south') or ('-b' in name and int(name[-2:]) < equator):
            return 'S'
        sector = F.sector_of(name)
        return 'N2' if ia <= sector < iw else 'N1' if iw <= sector < ie else 'N3' if ie <= sector < ib else 'N4'
    faces = tuple(S.Face(name, owner(name), ring) for name, ring in rings.items())
    north = lambda i: tuple(F.vertex(i, j) for j in range(equator, bands))+('N',)
    line = lambda i0, i1: tuple(F.vertex(i % count, equator) for i in range(i0, i1+1))
    boundaries = (
        S.Boundary('ridge-a', S.RIDGE, 'N4', 'N2', north(ia), F.origin(), accretion_fraction=1.),
        S.Boundary('trench-w', S.TRENCH, 'N2', 'N1', north(iw), F.origin(), subducting_side='right'),
        S.Boundary('trench-e', S.TRENCH, 'N1', 'N3', north(ie), F.origin(), subducting_side='left'),
        S.Boundary('ridge-b', S.RIDGE, 'N3', 'N4', north(ib), F.origin(), accretion_fraction=0.),
        S.Boundary('eq-n2', S.TRANSFORM, 'N2', 'S', line(ia, iw), F.origin(), carrier_side='right'),
        S.Boundary('eq-n1', S.TRANSFORM, 'N1', 'S', line(iw, ie), F.origin(), carrier_side='right'),
        S.Boundary('eq-n3', S.TRANSFORM, 'N3', 'S', line(ie, ib), F.origin(), carrier_side='right'),
        S.Boundary('eq-n4', S.TRANSFORM, 'N4', 'S', line(ib, count+ia), F.origin(), carrier_side='right'))
    plates = tuple(S.Plate(name, F.IDENTITY) for name in ('N1', 'N2', 'N3', 'N4', 'S'))
    return S.build_network(sphere=F.sphere(), vertices=vertices, faces=faces, plates=plates, boundaries=boundaries,
                           epoch_id=F.EPOCH, time_s=F.START)


def d3_frames(rule):
    return [Rotation.from_axis_angle(tuple(f['axis']), math.radians(f['angle_deg'])) for f in rule['d3_frames']]


CARRIED_SUPPLIES, CARRIED_SINKS = (F.supply('ridge-a', 'left'),), (F.sink('trench-w'),)


def carried(w, tilt=None):
    return lambda k: {'N1': F.IDENTITY, 'N3': F.IDENTITY, 'N4': F.IDENTITY, 'S': F.IDENTITY, 'N2': F.spin(w, tilt)}


def sliding(rule, tilt=None):
    """hemispheres_slide's rotations: every record carries each junction to one point that slides along O's line."""
    def rotations(k):
        z = np.array((0., 0., 1.)) if tilt is None else tilt.apply(np.array((0., 0., 1.)))
        lon = math.radians(k*rule['delta_deg'])
        through = np.array((math.cos(lon), math.sin(lon), 0.))
        if tilt is not None:
            through = tilt.apply(through)
        spin = Rotation.from_axis_angle(tuple(z), math.radians(rule['delta_deg']))
        return {'O': Rotation.from_axis_angle(tuple(z), math.radians(rule['gamma_deg'])),
                'S1': Rotation.from_axis_angle(tuple(through), math.radians(rule['alpha_deg'])).then(spin),
                'S2': Rotation.from_axis_angle(tuple(through), math.radians(-rule['alpha_deg'])).then(spin)}
    return rotations


HEMISPHERE_SUPPLIES, HEMISPHERE_SINKS = F.both_sides('ridge'), (F.sink('trench-s1'), F.sink('trench-s2'))


DIGITS = v2_control('thin_face_bound')['reference_digits']


def _decimal(value):
    """A binary64 value (or an exact Fraction) as a Decimal at the working precision."""
    value = Fraction(value)
    return Decimal(value.numerator)/Decimal(value.denominator)


def _atan(t):
    """arctan(t) of a Decimal, to the working precision: halve the argument, then sum the Taylor series."""
    halvings = 0
    while abs(t) > Decimal('0.01'):
        t = t/(1+(1+t*t).sqrt())
        halvings += 1
    term, total, k, power = t, t, 1, t
    eps = Decimal(10)**(-(DIGITS+5))
    while abs(term) > eps:
        power *= -t*t
        k += 2
        term = power/k
        total += term
    return total*(2**halvings)


def true_area(rings):
    """The spherical area of the rings' directions normalised exactly (outer minus holes), each fanned from its first
    vertex with the exact arctangent: the area the binary64 rows stand for, not the formula on the same numbers."""
    def unit(v):
        v = [_decimal(float(x)) for x in v]
        norm = (v[0]*v[0]+v[1]*v[1]+v[2]*v[2]).sqrt()
        return [x/norm for x in v]
    dot = lambda a, b: a[0]*b[0]+a[1]*b[1]+a[2]*b[2]
    cross = lambda a, b: (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])
    with localcontext() as context:
        context.prec = DIGITS+10
        areas = []
        for ring in rings:
            pts = [unit(v) for v in ring]
            total = Decimal(0)
            for b, c in zip(pts[1:-1], pts[2:], strict=False):
                a = pts[0]
                denominator = 1+dot(a, b)+dot(b, c)+dot(c, a)
                assert denominator > 0
                total += 2*_atan(dot(a, cross(b, c))/denominator)
            areas.append(abs(total))
        return areas[0]-sum(areas[1:], Decimal(0))


_TRANSIENT = v4_control('transient')
TRENCHES = ('trench-s1', 'trench-s2-e', 'trench-s2-w')
RIDGE_SIDES = (('ridge', 'left'), ('ridge', 'right'), ('ridge-os2', 'right'))


def transient_world(*, ledger=False):
    """A small S1 wedge, not an antipodal hemisphere with an invalid far end.

    O owns the north; S2 owns the south except the S1 triangle whose V-shaped
    ridge goes (0,0) -> (45,-30) -> (90,0). The supplied rotations move both old
    ridge ends north across the trench, with X inside both old end segments.
    The outer O/S2 ridge/trench transitions are rotation poles, so stay fixed.
    """
    vertices, rings = F.sector_mesh(_TRANSIENT['longitudes_deg'], _TRANSIENT['latitudes_deg'])

    def owner(name):
        south = name.endswith('south') or ('-b' in name and int(name[-2:]) < 2)
        return 'S2' if south else 'O'

    faces = [S.Face(name, owner(name), ring) for name, ring in rings.items()
             if name not in ('s00-b01', 's01-b01')]
    v = F.vertex
    faces.extend((S.Face('s00-b01-n', 'S1', (v(0, 2), v(1, 1), v(1, 2))),
                  S.Face('s00-b01-s', 'S2', (v(0, 1), v(1, 1), v(0, 2))),
                  S.Face('s01-b01-n', 'S1', (v(1, 1), v(2, 2), v(1, 2))),
                  S.Face('s01-b01-s', 'S2', (v(1, 1), v(2, 1), v(2, 2)))))

    def equator(a, b):
        return tuple(v(i % 8, 2) for i in range(a, b+1))

    boundaries = (
        S.Boundary('trench-s1', S.TRENCH, 'O', 'S1', equator(0, 2), F.origin(), subducting_side='right'),
        S.Boundary('trench-s2-e', S.TRENCH, 'O', 'S2', equator(2, 3), F.origin(), subducting_side='right'),
        S.Boundary('ridge-os2', S.RIDGE, 'O', 'S2', equator(3, 7), F.origin(), accretion_fraction=0.),
        S.Boundary('trench-s2-w', S.TRENCH, 'O', 'S2', equator(7, 8), F.origin(), subducting_side='right'),
        S.Boundary('ridge', S.RIDGE, 'S1', 'S2', (v(0, 2), v(1, 1), v(2, 2)),
                   F.origin(), accretion_fraction=.5),
    )
    return S.build_network(sphere=F.sphere(), vertices=vertices, faces=tuple(faces),
                           plates=tuple(S.Plate(p, F.IDENTITY) for p in ('O', 'S1', 'S2')),
                           boundaries=boundaries, epoch_id=F2.EPOCH if ledger else F.EPOCH,
                           time_s=F2.START if ledger else F.START)


def ridge_supplies(**changes):
    return tuple(F.supply(ridge, side, **changes) for ridge, side in RIDGE_SIDES)


def transient_motion(**changes):
    values = dict(start_step=0, end_step=1,
                  rotations={'O': F.IDENTITY,
                             'S1': F.Rotation.from_axis_angle(_TRANSIENT['rotation_axis'], math.radians(_TRANSIENT['rotation_deg'][0])),
                             'S2': F.Rotation.from_axis_angle(_TRANSIENT['rotation_axis'], math.radians(_TRANSIENT['rotation_deg'][1]))},
                  supplies=ridge_supplies(), sinks=tuple(F.sink(name) for name in TRENCHES))
    values.update(changes)
    return T.Motion(**values)
