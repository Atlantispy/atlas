"""Small New World contract plans and spherical arc-control worlds."""
import math

import numpy as np

from atlas_tectonics import SphericalFrame
from tectonics.tools.run.new_world_contract import new_request, resolve_request

SPHERE = SphericalFrame(6371000., 'arc-control')


def plan(seed=0, fraction=.3, support=192, plates=6, radius=6371000., memory=128 << 20, seconds=30.):
    settings = {k: dict(mode='fixed', value=v) for k,v in
        dict(radius_m=radius, gravity_m_s2=9.81, plate_count=plates, continental_fraction=fraction).items()}
    return resolve_request(new_request(f'{seed:032x}', settings=settings, support_cells=support,
        resources=dict(max_wall_seconds=seconds, max_work_bytes=memory)))


def point(longitude, latitude=0.):
    lon, lat = map(math.radians, (longitude, latitude))
    return np.array([math.cos(lat)*math.cos(lon), math.cos(lat)*math.sin(lon), math.sin(lat)])


def world(ring, *, rotation=None, subdivide=False, sphere=SPHERE, second=None):
    from dataclasses import replace
    from atlas_tectonics import (FeatureGeometry, FeaturePrecedence, GeologicalProvince,
                                 SphericalChart, SphericalGeometry, SurfaceSelector,
                                 build_spherical_atlas)
    from tectonics.tools.run.new_world_structure import WorldStructure
    from . import precursor_fixtures as native
    if __package__ == 'fixtures':
        from planet.test_w01_spherical_atlas import octants
    else:
        from ..planet.test_w01_spherical_atlas import octants
    rotation = np.eye(3) if rotation is None else rotation
    vertices, patches = octants(sphere=sphere)
    vertices = {name: rotation@value for name, value in vertices.items()}
    patches = tuple(replace(p, plate_id=p.patch_id, region_id=p.patch_id,
        chart=SphericalChart(sphere, tuple(rotation@np.asarray(p.chart.centre)))) for p in patches)
    if subdivide:
        vertices['middle'] = rotation@point(45.)
        refined = []
        for p in patches:
            ids = []
            for first, last in zip(p.vertex_ids, p.vertex_ids[1:]+p.vertex_ids[:1], strict=True):
                ids.append(first)
                if {first, last} == {'px', 'py'}:
                    ids.append('middle')
            refined.append(replace(p, vertex_ids=tuple(ids)))
        patches = tuple(refined)
    atlas = build_spherical_atlas(sphere, vertices, patches)
    def polygon(values):
        points = np.asarray([rotation@point(*value) for value in values])
        # An equatorial chart retains exactly zero z for the exact-touch and
        # coincident-edge controls; a tilted chart can introduce a real ULP gap.
        centre = point(0.) if (0.,0.) in values else point(45.)
        return SphericalGeometry.polygon(points, chart=SphericalChart(sphere, tuple(rotation@centre)))
    geometries = [FeatureGeometry('crust', polygon(ring), 'fixture')]
    provinces = [GeologicalProvince('background', 'continent', SurfaceSelector('domain'), 'fixture'),
                 GeologicalProvince('feature', 'ocean', SurfaceSelector('geometry', ('crust',)), 'fixture')]
    columns = [native.column(), native.column('ocean', crust_type='oceanic')]
    order = ('feature', 'background')
    if second:
        geometries.append(FeatureGeometry('priority', polygon(second), 'fixture'))
        provinces.append(GeologicalProvince('priority', 'priority', SurfaceSelector('geometry', ('priority',)), 'fixture'))
        columns.append(native.column('priority'))
        order = ('priority', 'feature', 'background')
    case = native.case(sphere, columns=tuple(columns), geometries=tuple(geometries),
                       provinces=tuple(provinces), precedence=FeaturePrecedence(order))
    return atlas, WorldStructure(native.state(case), {})
