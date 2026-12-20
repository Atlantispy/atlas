"""Synthetic W01 Stage-7 workflow cases and cohort boundaries."""
from dataclasses import replace
import math

from atlas_tectonics import (
    BoundaryRegion, CohortDescription, FeatureGeometry, FeaturePrecedence,
    GeologicalCase, GeologicalProvince, LayerComponent,
    MaterialBoundary, MaterialCohort, RegionalGrid1D, SphericalFrame,
    SurfaceSelector, build_boundary_network,
)
from atlas_tectonics.regional.forcing import RegionalReduction
from atlas_tectonics.regional.workflow_geometry import RegionalColumnSupport
from tests.fixtures.w01_geology_fixtures import (ROCK, SOURCE, TEMP, WATER,
    column, initial, layer)
from tests.fixtures.w01_forcing_fixtures import (
    atlas, box, definition, motion, planar, spherical,
)


COHORT_A = MaterialCohort('a', 'rock', 'origin-a', -100.)
COHORT_B = MaterialCohort('b', 'other-rock', 'origin-b', -10.)
LEFT = MaterialBoundary('open', {'a': 4., 'b': 0.}, 'left-reservoir')
RIGHT = MaterialBoundary('open', None, 'right-reservoir')
STEADY_LEFT = MaterialBoundary('open', {'a': 1., 'b': 3.}, 'left-reservoir')


def workflow_fixture(*, cells=3, duration=.25, porosity=0., uniform=False,
                     thermal=True, source=SOURCE, topology=None, epoch='epoch'):
    """A/B depths [1,2,3]/[3,2,1], full width 2 m, total depth 4 m."""
    domain = box(x1=3., y1=2.)
    net = topology or build_boundary_network(domain, (BoundaryRegion('whole', 'A', domain),))
    geometries = tuple(FeatureGeometry('stripe-'+str(i), box(x0=float(i), x1=float(i+1), y1=2.),
                                      'synthetic') for i in (1, 2))
    profiles = tuple(replace(TEMP, profile_id='temperature-'+str(i),
                            temperatures_k=(300. if uniform else 300.+100.*i,)) if thermal else
                     replace(TEMP, profile_id='temperature-'+str(i), mode='unknown',
                             temperatures_k=(), unknown_reason='Not measured in synthetic input.')
                     for i in range(3))
    columns = tuple(column('column-'+str(i), layers=(
        layer('a-layer', thickness=1. if uniform else float(i+1), porosity=porosity,
              components=(LayerComponent('a', 1.),)),
        layer('b-layer', thickness=3. if uniform else float(3-i), porosity=porosity,
              components=(LayerComponent('b', 1.),))),
        profile=profiles[i].profile_id,
        **({'fluid_material_id': 'water'} if porosity else {})) for i in range(3))
    materials = (ROCK, replace(ROCK, material_id='other-rock')) + ((WATER,) if porosity else ())
    case = GeologicalCase(case_id='workflow-synthetic', topology=net, time_s=0., epoch_id=epoch,
        depth_reference_id='local-surface', source_id='synthetic', sources=(source,),
        materials=materials,
        cohorts=(CohortDescription(COHORT_A, 'synthetic'), CohortDescription(COHORT_B, 'synthetic')),
        thermal_profiles=profiles, columns=columns, geometries=geometries,
        provinces=(GeologicalProvince('background', 'column-0', SurfaceSelector('domain'), 'synthetic'),
                   GeologicalProvince('stripe-1', 'column-1', SurfaceSelector('geometry', ('stripe-1',)), 'synthetic'),
                   GeologicalProvince('stripe-2', 'column-2', SurfaceSelector('geometry', ('stripe-2',)), 'synthetic')),
        precedence=FeaturePrecedence(('stripe-2', 'stripe-1', 'background')))
    state = initial(case)
    motions = tuple(motion(p, epoch=epoch) for p in sorted(set(net.plate_ids)))
    return (state, definition(net, motions, epoch_id=epoch, duration_s=duration),
            planar(epoch_id=epoch, origin_m=(0., 1., 0.), length_m=3.),
            RegionalReduction('planar-columns', 'frozen-at-start', SOURCE, 2.),
            RegionalGrid1D(cells, 3.), RegionalColumnSupport('planar-strip', 0., 4., SOURCE))


def spherical_fixture(*, cells=1, hemisphere='north-hemisphere'):
    net = atlas(SphericalFrame(10., 'world'))
    case = GeologicalCase(case_id='spherical-workflow', topology=net, time_s=0., epoch_id='epoch',
        depth_reference_id='radial-surface', source_id='synthetic', sources=(SOURCE,), materials=(ROCK,),
        cohorts=(CohortDescription(COHORT_A, 'synthetic'),), thermal_profiles=(TEMP,),
        columns=(column(layers=(layer(thickness=2., components=(LayerComponent('a', 1.),)),)),),
        provinces=(GeologicalProvince('background', 'continental', SurfaceSelector('domain'), 'synthetic'),),
        precedence=FeaturePrecedence(('background',)))
    d, section = spherical(net, length=5.*math.pi, omega=(0., 0., .01))
    return (initial(case), d, section,
            RegionalReduction('great-circle-columns', 'frozen-at-start', SOURCE, 10.),
            RegionalGrid1D(cells, section.length_m), RegionalColumnSupport(hemisphere, 0., 2., SOURCE))


def cohort_values(state, cohort_id):
    index = next(i for i, c in enumerate(state.material.cohorts) if c.cohort_id == cohort_id)
    return state.material.thickness_m[index]
