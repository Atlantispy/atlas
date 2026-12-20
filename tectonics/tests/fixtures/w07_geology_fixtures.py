"""Shared W07 regional geological-binding test fixtures from real W01/W02 inputs."""
from dataclasses import replace

from atlas_tectonics import (BoundaryRegion, CohortDescription, FeaturePrecedence,
    GeologicalCase, GeologicalProvince, LayerComponent, MaterialCohort,
    RegionalGrid1D, SurfaceSelector, build_boundary_network)
from atlas_tectonics.regional.geology import GeologicalMaterialLaw, RegionalPhysicsOwnership
from atlas_tectonics.regional.forcing import RegionalReduction
from atlas_tectonics.regional.workflow import PreparedRegionalWorkflow
from atlas_tectonics.regional.workflow_geometry import RegionalColumnSupport
from tests.fixtures.w01_geology_fixtures import (ROCK, SOURCE, TEMP, column,
    initial, layer)
from tests.fixtures.w01_forcing_fixtures import box, definition, motion, planar


def geology_fixture(*, layered=False, thermal=False, speed=0., density_law='reference-constant',
                    nx=4, nz=4, upper_thickness=.63, heat_production=0., budget=None):
    """A real typed W01 description, then its public W01/W02 initial producer."""
    domain = box(x1=2., y1=1.)
    topology = build_boundary_network(domain, (BoundaryRegion('whole', 'A', domain),))
    low = replace(ROCK, density_kg_m3=2., thermal_expansion_per_k=1e-4,
                  heat_production_w_m3=heat_production)
    high = replace(low, material_id='other-rock', density_kg_m3=3.)
    a = CohortDescription(MaterialCohort('a', 'rock', 'origin-a', -10.), 'synthetic')
    b = CohortDescription(MaterialCohort('b', 'other-rock', 'origin-b', -20.), 'synthetic')
    ls = ((layer('upper', thickness=upper_thickness, components=(LayerComponent('b', 1.),)),
           layer('lower', thickness=1.-upper_thickness, components=(LayerComponent('a', 1.),)))
          if layered else (layer('whole', thickness=1., components=(LayerComponent('a', 1.),)),))
    profile = replace(TEMP, mode='tabulated', depths_m=(0., 1.), temperatures_k=(300., 500.)) if thermal else TEMP
    case = GeologicalCase(case_id='w07-geology-synthetic', topology=topology, time_s=0.,
        epoch_id='epoch', depth_reference_id='original-inward-surface', source_id='synthetic',
        sources=(SOURCE,), materials=(low, high) if layered else (low,),
        cohorts=(a, b) if layered else (a,), thermal_profiles=(profile,),
        columns=(column(layers=ls),),
        provinces=(GeologicalProvince('whole', 'continental', SurfaceSelector('domain'), 'synthetic'),),
        precedence=FeaturePrecedence(('whole',)))
    args = (initial(case), definition(topology, (motion(translation=(speed, 0., 0.)),)),
            planar(origin_m=(0., .5, 0.), length_m=2.),
            RegionalReduction('planar-columns', 'frozen-at-start', SOURCE, 1.),
            RegionalGrid1D(nx, 2.), RegionalColumnSupport('planar-strip', 0., 1., SOURCE))
    with PreparedRegionalWorkflow(*args, backend='reference', budget=budget) as plan:
        state = plan.initialise()
    laws = (GeologicalMaterialLaw('rock', 1., SOURCE, density_law),)
    if layered:
        laws += (GeologicalMaterialLaw('other-rock', 1000., SOURCE, density_law),)
    kwargs = dict(nz=nz, material_laws=laws, ownership=RegionalPhysicsOwnership(SOURCE, SOURCE, SOURCE, SOURCE),
        gravity_m_s2=1., vertical_datum='mechanical-bottom-z0', external_pressure_pa=0.)
    return state, kwargs
