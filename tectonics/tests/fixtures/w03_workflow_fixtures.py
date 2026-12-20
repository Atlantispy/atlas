"""Shared stationary W01/W02/W03 four-column workflow and initialisation test fixtures."""
from dataclasses import replace

import numpy as np

from atlas_tectonics import (BoundaryRegion, CohortDescription, FeatureGeometry,
    FeaturePrecedence, GeologicalCase, GeologicalProvince, LayerComponent,
    MaterialCohort, RegionalGrid1D, SurfaceSelector, ThermalInitialProfile,
    ThermalParameters, PlateCoolingParameters, build_boundary_network)
from atlas_tectonics.mechanics.compaction import CompactionParameters
from atlas_tectonics.mechanics.compaction_columns import DrainedCompactionConditions
from atlas_tectonics.regional.forcing import RegionalReduction
from atlas_tectonics.regional.workflow import PoreFluidCohort, PreparedRegionalWorkflow
from atlas_tectonics.regional.workflow_geometry import RegionalColumnSupport
from atlas_tectonics.integration.workflows.drained_column_workflow import initialise_w03_columns
from tests.fixtures.w01_geology_fixtures import (ROCK, SOURCE, WATER, column,
    initial, layer)
from tests.fixtures.w01_forcing_fixtures import box, definition, motion, planar
from tests.fixtures.w03_thermal_fixtures import MAT, SUPPORT


MODEL = CompactionParameters('w03-assembly', 'synthetic uncalibrated sediment',
                             .1, .02, 1e5, 1e8, 0., .8)
PLATE = PlateCoolingParameters(ThermalParameters('assembly-cooling', 'synthetic',
                                               300., 1300., 1e-6), 1e5, 3.3)
CONDITIONS = DrainedCompactionConditions('finite-water', 'saturated drained fixture',
                                        'water', 1000., 10.)
EDGES = np.array([0., 100., 1000., 10000., 100000.])
STEP = 1e12
SOLID_A = MaterialCohort('a', 'rock', 'solid-a', -100.)
SOLID_B = MaterialCohort('b', 'rock', 'solid-b', -50.)
FLUID = MaterialCohort('pore', 'water', 'shared-water', -100.)


def workflow_fixture(*, moving=False, mixed_units=False, distinct_fluids=False, cells=4,
                     length_m=4., width_m=2.):
    """Four 2 m2 planar columns, 69 m solid and 31 m pore equivalent thickness."""
    domain = box(x1=length_m, y1=width_m)
    net = build_boundary_network(domain, (BoundaryRegion('whole', 'A', domain),))
    sediments = (layer('upper', 'sediment', 40., .4, (LayerComponent('a', 1.),)),
                 layer('lower', 'sediment', 60., .25, (LayerComponent('b', 1.),)))
    layers = sediments + (layer('crust', 'crust', 29900., 0., (LayerComponent('a', 1.),)),
                         layer('mantle', 'lithospheric_mantle', 70000., 0., (LayerComponent('a', 1.),)))
    main = column('main', layers=layers, profile='initial', fluid_material_id='water')
    profile = ThermalInitialProfile('initial', 'synthetic', 'half_space',
        temperatures_k=(300., 1300.), diffusivity_m2_s=1e-6, cooling_start_time_s=0.)
    kwargs = dict(case_id='w03-assembly-fixture', topology=net, time_s=0., epoch_id='epoch',
        depth_reference_id='local-surface', source_id='synthetic', sources=(SOURCE,),
        materials=(replace(ROCK, density_kg_m3=2650.), WATER),
        cohorts=(CohortDescription(SOLID_A, 'synthetic'), CohortDescription(SOLID_B, 'synthetic')),
        thermal_profiles=(profile,), columns=(main,),
        provinces=(GeologicalProvince('background', 'main', SurfaceSelector('domain'), 'synthetic'),),
        precedence=FeaturePrecedence(('background',)))
    if mixed_units:
        # Identical amounts and thermal profile still do not authenticate parcel order.
        kwargs.update(columns=(main, replace(main, column_id='other')),
            geometries=(FeatureGeometry('right', box(x0=length_m/2, x1=length_m, y1=width_m), 'synthetic'),),
            provinces=kwargs['provinces']+(GeologicalProvince('other-province', 'other',
                SurfaceSelector('geometry', ('right',)), 'synthetic'),),
            precedence=FeaturePrecedence(('other-province', 'background')))
    source = initial(GeologicalCase(**kwargs))
    fluids = tuple(PoreFluidCohort(unit.unit_id,
        replace(FLUID, cohort_id='pore-'+str(i)) if distinct_fluids else FLUID, SOURCE)
        for i, unit in enumerate(source.units) if unit.layer.role == 'sediment')
    forcing = definition(net, (motion(translation=(1., 0., 0.) if moving else (0., 0., 0.)),),
                         duration_s=10*STEP)
    section = planar(origin_m=(0., width_m/2, 0.), length_m=length_m)
    reduction = RegionalReduction('planar-columns', 'frozen-at-start', SOURCE, width_m)
    support = RegionalColumnSupport('planar-strip', 0., 100., SOURCE)
    with PreparedRegionalWorkflow(source, forcing, section, reduction, RegionalGrid1D(cells, length_m),
            support, fluid_cohorts=fluids, backend='reference') as plan:
        return plan.initialise()


def initialise(workflow=None, **changes):
    """Initialise the four-column W03 fixture workflow state."""
    kwargs = dict(subdivisions={'upper': 4, 'lower': 6},
        maximum_effective_stress_pa='normally-consolidated', top_effective_stress_pa=0.,
        conditions=CONDITIONS, reservoir_fluid_m3=100., cooling_model=PLATE,
        buoyancy_material=MAT, support_parameters=SUPPORT, depth_edges_m=EDGES,
        temperature_tolerance_k=1e-9)
    kwargs.update(changes)
    return initialise_w03_columns(workflow if workflow is not None else workflow_fixture(),
                                 'main', {'upper': MODEL, 'lower': MODEL}, **kwargs)
