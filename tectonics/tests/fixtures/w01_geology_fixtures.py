"""Synthetic W01 geological records and planar or spherical test cases.
SPDX-License-Identifier: AGPL-3.0-only
"""
import math
from dataclasses import replace

from atlas_tectonics import (BoundaryNetwork, BoundaryRegion, CohortDescription,
    ColumnDescription, FaultDescription, FeatureGeometry, FeaturePrecedence,
    CoolingHistory, InitialConditionState, InputOrigin, MaterialVolumeBasis,
    GeologicalCase, GeologicalLayer, GeologicalProvince, GeologySource,
    LayerComponent, MaterialCohort, MaterialDefinition, PlanarGeometry,
    SphericalChart, SphericalGeometry, SurfaceSelector, ThermalInitialProfile,
    WeakZoneDescription, build_boundary_network)

SOURCE = GeologySource('synthetic','synthetic','Synthetic case; no Earth calibration.')
ROCK = MaterialDefinition('rock','solid','synthetic',3000.,3.,1000.,0.,3e-5,300.,(0.,2000.))
WATER = MaterialDefinition('water','fluid','synthetic',1000.,.6,4000.,0.,0.,300.)
COHORT = CohortDescription(MaterialCohort('old','rock','origin-old',-100.),'synthetic')
TEMP = ThermalInitialProfile('initial','synthetic','constant',temperatures_k=(300.,))


def layer(name='crust', role='crust', thickness=10., porosity=0., components=None):
    return GeologicalLayer(name,role,thickness,components or (LayerComponent('old',1.),),porosity,'synthetic',
                           'not measured' if porosity is None else None)


def column(name='continental', layers=None, profile='initial', **kw):
    ls = (layer(),layer('mantle','lithospheric_mantle',20.)) if layers is None else layers
    return ColumnDescription(name,'continental',ls,math.fsum(x.bulk_thickness_m for x in ls),profile,'synthetic',**kw)


def regional():
    domain = PlanarGeometry.polygon([(0,0),(10,0),(10,10),(0,10)],frame_id='test-frame')
    left = PlanarGeometry.polygon([(0,0),(5,0),(5,10),(0,10)],frame_id='test-frame')
    right = PlanarGeometry.polygon([(5,0),(10,0),(10,10),(5,10)],frame_id='test-frame')
    return build_boundary_network(domain,(BoundaryRegion('left','p1',left),BoundaryRegion('right','p2',right)))


def ingredients(topology=None):
    return dict(case_id='initial-test',topology=regional() if topology is None else topology,
        time_s=0.,epoch_id='test-epoch',depth_reference_id='local-surface',source_id='synthetic',
        sources=(SOURCE,),materials=(ROCK,),cohorts=(COHORT,),thermal_profiles=(TEMP,),
        columns=(column(),),provinces=(GeologicalProvince('background','continental',SurfaceSelector('domain'),'synthetic'),),
        precedence=FeaturePrecedence(('background',)))


def make(topology=None, **changes):
    d = ingredients(topology); d.update(changes)
    return GeologicalCase(**d)


def rich(topology=None):
    d=ingredients(topology)
    if type(d['topology']) is not BoundaryNetwork:
        s=d['topology'].sphere; chart=SphericalChart(s,(1,0,0))
        trace=SphericalGeometry.polyline([(1,-.1,0),(1,.1,0)],chart=chart)
        patch=SphericalGeometry.polygon([(1,-.2,-.2),(1,.2,-.2),(1,.2,.2),(1,-.2,.2)],chart=chart)
    else:
        trace=PlanarGeometry.polyline([(1,1),(4,4)],frame_id='test-frame')
        patch=PlanarGeometry.polygon([(1,1),(4,1),(4,4),(1,4)],frame_id='test-frame')
    d.update(geometries=(FeatureGeometry('trace',trace,'synthetic'),FeatureGeometry('patch',patch,'synthetic')),
        columns=(column(),column('other')),
        provinces=(d['provinces'][0],GeologicalProvince('island','other',SurfaceSelector('geometry',('patch',)),'synthetic')),
        faults=(FaultDescription('fault',('trace',),0.,20.,math.pi/4,'right','synthetic'),),
        weak_zones=(WeakZoneDescription('zone',SurfaceSelector('geometry',('trace',)),0.,20.,.1,.5,'synthetic'),),
        precedence=FeaturePrecedence(('island','background')))
    return GeologicalCase(**d)


def initial(case, **changes):
    if 'origins' not in changes:
        changes['origins'] = tuple(InputOrigin(s.source_id, 'authored', 'stage5-synthetic') for s in case.sources)
    if 'cooling_history' not in changes:
        changes['cooling_history'] = tuple(CoolingHistory(t.profile_id, t.source_id,
            t.cooling_start_time_s if t.mode == 'half_space' else None,
            None if t.mode == 'half_space' else 'not supplied') for t in case.thermal_profiles)
    if 'material_bases' not in changes:
        changes['material_bases'] = tuple(MaterialVolumeBasis(m.material_id,
            'fluid' if m.material_class == 'fluid' else 'grain', m.source_id) for m in case.materials)
    return InitialConditionState(case, **changes)


def regional_case(**changes):
    args = ingredients(changes.get('topology'))
    args.update(columns=(args['columns'][0], column('other', profile='hot')),
        thermal_profiles=(TEMP, replace(TEMP, profile_id='hot', temperatures_k=(500.,))),
        provinces=(args['provinces'][0], GeologicalProvince('left-province', 'other',
            SurfaceSelector('plates', ('p1',)), 'synthetic')),
        precedence=FeaturePrecedence(('left-province', 'background')))
    args.update(changes)
    return GeologicalCase(**args)
