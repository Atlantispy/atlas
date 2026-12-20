"""Shared synthetic vertical-shear underthrust test fixtures.
SPDX-License-Identifier: AGPL-3.0-only
"""
from atlas_tectonics.planet.geometry import PlanarGeometry
from atlas_tectonics.materials.materials import MaterialCohort
from atlas_tectonics.subduction.underthrust import (
    UnderthrustInterface, UnderthrustParcel, UnderthrustInterval,
    PreparedUnderthrust,
)


FRAME = 'synthetic-x-z-up'


def polygon(vertices, *, frame=FRAME):
    return PlanarGeometry.polygon(vertices, frame_id=frame)


def rectangle(x0, x1, z0, z1, *, frame=FRAME):
    return polygon(((x0, z0), (x1, z0), (x1, z1), (x0, z1)), frame=frame)


def interface(knots=None, **changes):
    if knots is None:
        knots = ((0., 0.), (2., -2.), (4., -2.))
    options = dict(interface_id='synthetic-ramp', frame_id=FRAME,
                   datum_id='synthetic-z-zero', source_id='supplied-interface',
                   detachment_depth_m=2., section_azimuth_deg=90.)
    options.update(changes)
    return UnderthrustInterface(knots, **options)


def parcels():
    return (
        UnderthrustParcel('incoming', 'foot-block', 'footwall',
            MaterialCohort('lower', 'lower-crust', 'finite-donor', -10.),
            rectangle(-1., 1., -5., -4.), 2., -5., 'relative-heat'),
        UnderthrustParcel('overriding', 'hanging-block', 'hangingwall',
            MaterialCohort('upper', 'upper-crust', 'initial-host', None),
            rectangle(-1., 1., 1., 2.), 4., 3., 'relative-heat'),
    )


def interval(end=1., foot=2., hanging=0., qfoot=7., qhanging=-3.):
    return UnderthrustInterval(end, foot, hanging, qfoot, qhanging,
                              'prescribed-horizontal-motion', 'supplied-force')


def fixture(*, fault=None, material=None, histories=None, receivers=None, **changes):
    options = dict(time_s=0., epoch_id='synthetic-seconds', width_m=3.,
                   gravity_m_s2=10., exterior_id='retained-exterior',
                   source_id='synthetic-underthrust-case',
                   host_space_source_id='complete-synthetic-inventory')
    options.update(changes)
    if receivers is None:
        receivers = (('visible', rectangle(-10., 20., -20., 20.)),)
    return PreparedUnderthrust(
        interface() if fault is None else fault,
        parcels() if material is None else material,
        (interval(),) if histories is None else histories,
        receiver_regions=receivers, **options)
