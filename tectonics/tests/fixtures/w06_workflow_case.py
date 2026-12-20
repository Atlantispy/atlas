"""Small explicit W06 workflow recipes shared by focused tests and timing.

This is not a checkpoint-to-input factory: callers select the original recipe.
The inherited margin is a separate physical domain, never ocean hot birth.
"""
from contextlib import contextmanager
from dataclasses import fields, is_dataclass, replace
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy.integrate import quad

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics import ColumnGrid1D, PreparedRidgeSpreading, RidgeMotion, SpreadingPhase
from atlas_tectonics.crust.precursor import InitialConditionState
from atlas_tectonics.history.geological_records import ThermalInitialProfile
from atlas_tectonics.planet.parameters import PlateCoolingParameters, ThermalParameters
from atlas_tectonics.spreading.cooling import OceanCoolingParameters, PreparedSpreadingCooling
from atlas_tectonics.spreading.history import PlateReassignment, PreparedSpreadingHistory, RidgeHistoryEvent
from atlas_tectonics.spreading.history_cooling import PreparedHistoryCooling
from atlas_tectonics.materials.constitutive import BoussinesqMaterial
from atlas_tectonics.spreading.margin_cooling import PreparedMarginCooling, MarginSupportResult
from atlas_tectonics.codecs.storage import ArrayStore, StoreLimits, Compression
from atlas_tectonics.thermal.thermal_support import ThermalSupportParameters
from atlas_tectonics.integration.workflows.spreading_and_margin_workflow import MarginWorkflowPolicy
from tests.fixtures.w06_history_reference import PiecewiseHistoryReference, case_events
import tests.fixtures.precursor_fixtures as precursor_fixtures


ROOT = Path(__file__).resolve().parents[2]
COOLING = json.loads((ROOT/'cases/w06_cooling.json').read_text(encoding='utf-8'))
CASE = json.loads((ROOT/'cases'/COOLING['spreading_case']).read_text(encoding='utf-8'))
YEAR = CASE['seconds_per_year']


def motion_arguments():
    values = dict(CASE['motion'])
    for side in ('left', 'right', 'ridge'):
        values[side+'_velocity_m_s'] = values.pop(side+'_velocity_m_per_year')/YEAR
    return values


def reference_motion(motion):
    return {name: getattr(motion, name) for name in (
        'ridge_position_m', 'left_velocity_m_s', 'right_velocity_m_s', 'ridge_velocity_m_s')}


def cooling_parameters(case=COOLING):
    plate = PlateCoolingParameters(ThermalParameters(case['case_id'], 'W06 frozen synthetic hot birth',
        case['surface_temperature_k'], case['base_temperature_k'], case['diffusivity_m2_s']),
        case['plate_thickness_m'], case['conductivity_w_m_k'])
    materials = tuple(BoussinesqMaterial(row['phase_id'], row['source_id'], row['density_kg_m3'],
        plate.volumetric_heat_capacity_j_m3_k/row['density_kg_m3'], case['conductivity_w_m_k'],
        alpha, case['base_temperature_k'], 0., 0.,
        (case['surface_temperature_k'], case['base_temperature_k']), case['max_relative_density_anomaly'])
        for row, alpha in zip(CASE['phases'], case['phase_expansion_per_k'], strict=False))
    support = ThermalSupportParameters('w06-hot-birth-column', 'W06 selected column isostasy',
        'w06-fixed-water-level', 'column-isostasy', case['compensation_density_kg_m3'],
        case['water_density_kg_m3'], case['gravity_m_s2'], case['max_relative_deflection'])
    return OceanCoolingParameters(plate, materials, support, case['axial_depth_m'],
        case['birth_enthalpy_stock_j'], case['basal_heat_stock_j'], case['water_stock_m3'],
        case['case_id'], 'finite-hot-birth-enthalpy', 'finite-basal-heat-allowance',
        'finite-fixed-level-water', 'left-thermal-export', 'right-thermal-export')


@contextmanager
def cooling_fixture(*, edges=None, motion=None, parameters=None, context=None, budget=None):
    if edges is None:
        edges = np.linspace(*CASE['domain_m'], 17)
    owner = WorkBudget(CASE['work_budget_bytes']) if budget is None else budget
    grid = ColumnGrid1D(edges, frame_id=CASE['frame_id'], budget=owner)
    with PreparedRidgeSpreading(grid, motion or RidgeMotion(**motion_arguments()),
            tuple(SpreadingPhase(**p) for p in CASE['phases']), time_s=CASE['time_s'],
            epoch_id=CASE['epoch_id'], width_m=CASE['width_m'], source_id=CASE['case_id'],
            context=context, budget=owner) as spreading:
        with PreparedSpreadingCooling(spreading, parameters or cooling_parameters(), budget=owner) as cooling:
            yield cooling


def field_errors(actual, expected, phases=2):
    errors = np.abs(actual-expected)
    return dict(temperature_k=float(np.max(errors[:, :phases], initial=0.)),
                sheet_kg_m2=float(np.max(errors[:, phases], initial=0.)),
                subsidence_m=float(np.max(errors[:, phases+1], initial=0.)),
                depth_m=float(np.max(errors[:, phases+2], initial=0.)),
                heat_j_m2=float(np.max(errors[:, phases+3:], initial=0.)))

HISTORY = json.loads((ROOT/'cases/w06_history.json').read_text(encoding='utf-8'))


def typed_events(events):
    return tuple(RidgeHistoryEvent(**dict(event, reassignments=tuple(
        PlateReassignment(**item) for item in event['reassignments']))) for event in events)


def reference_history(scenario='motion_switch', *, bounds=None, events=None):
    return PiecewiseHistoryReference(case_events(HISTORY, scenario) if events is None else events,
        end_s=HISTORY['duration_years']*YEAR, bounds_m=HISTORY['domain_m'] if bounds is None else bounds,
        thermal_model_id=HISTORY['thermal_model_id'])


@contextmanager
def history_fixture(*, scenario='motion_switch', edges=None, events=None,
                    parameters=None, context=None, budget=None):
    owner = WorkBudget(HISTORY['work_budget_bytes']) if budget is None else budget
    if edges is None:
        edges = np.linspace(*HISTORY['domain_m'], 17)
    if events is None:
        events = case_events(HISTORY, scenario)
    grid = ColumnGrid1D(edges, frame_id=CASE['frame_id'], budget=owner)
    with PreparedSpreadingHistory(grid, typed_events(events), tuple(SpreadingPhase(**p) for p in CASE['phases']),
            time_s=CASE['time_s'], epoch_id=CASE['epoch_id'], width_m=CASE['width_m'],
            source_id=HISTORY['case_id'], context=context, budget=owner) as history:
        with PreparedHistoryCooling(history, parameters or cooling_parameters(), budget=owner) as cooling:
            yield cooling


PLATE = PlateCoolingParameters(ThermalParameters('inherited-plate', 'synthetic conduction choice',
                                                300., 1300., 1e-6), 100000., 3.)
DEPTHS = np.array([0., 20000., 65000., 100000.])


def inherited(amplitude=1., *, mode='tabulated', initial=False, **case_changes):
    material = replace(precursor_fixtures.ROCK, thermal_expansion_per_k=1e-5)
    profile = ThermalInitialProfile('initial', 'fixture', mode, tuple(DEPTHS),
        tuple(300.+DEPTHS/100000.*1000.+amplitude*np.array([0., 150., 200., 0.])))
    case = precursor_fixtures.case(materials=(material,), thermal_profiles=(profile,),
        columns=(precursor_fixtures.column(layers=(precursor_fixtures.layer(thickness=40000.),
            precursor_fixtures.layer('mantle', 60000., 'lithospheric_mantle'))),), **case_changes)
    state = precursor_fixtures.state(case)
    if initial:
        state = InitialConditionState(case, origins=state.origins, cooling_history=state.cooling_history,
                                      material_bases=state.material_bases)
    return state


def changed_case(case, **changes):
    names = ('case_id', 'topology', 'time_s', 'epoch_id', 'depth_reference_id', 'source_id',
             'sources', 'materials', 'cohorts', 'thermal_profiles', 'columns', 'geometries',
             'provinces', 'faults', 'weak_zones', 'precedence')
    return precursor_fixtures.case(**({name:getattr(case, name) for name in names}|changes))


def independent_reference(source, elapsed, edges):
    """Quadrature of original table into independent Fourier modes and depths.

    This never calls production preparation, slope-jump coefficients or cell
    integration. The smallest positive reference time is tau=1e-4, where 240
    modes have exp(-56.8) suppression and the controlled tail is negligible.
    """
    profile = source.case.thermal_profiles[0]
    x = np.asarray(profile.depths_m)/PLATE.thickness_m
    values = np.asarray(profile.temperatures_k)
    tau = elapsed*PLATE.thermal.diffusivity_m2_s/PLATE.thickness_m**2
    def perturbation(z):
        return float(np.interp(z, x, values))-(300.+1000.*z)
    coefficients = []
    for n in range(1, 241):
        pieces = [quad(lambda z: 2*perturbation(z)*math.sin(n*math.pi*z), a, b,
                       epsabs=2e-11, epsrel=2e-12, limit=100)[0] for a, b in zip(x[:-1], x[1:], strict=False)]
        coefficients.append(math.fsum(pieces))
    n = np.arange(1, 241)
    evolved = np.asarray(coefficients)*np.exp(-n*n*math.pi**2*tau)
    def temperature(z):
        return 300.+1000.*z+float(np.dot(evolved, np.sin(n*math.pi*z)))
    means = [quad(temperature, a/100000., b/100000., epsabs=1e-10, epsrel=1e-12)[0]*100000./(b-a)
             for a, b in zip(edges[:-1], edges[1:], strict=False)]
    weights = [math.fsum(quad(lambda z: w(z)*perturbation(z), a, b, epsabs=1e-11)[0]
                        for a, b in zip(x[:-1], x[1:], strict=False)) for w in (lambda z: 1-z, lambda z:z)]
    heat = np.array([1000.*tau+weights[0]-np.sum(evolved/(n*math.pi)),
                     -1000.*tau+weights[1]+np.sum((-1.)**n*evolved/(n*math.pi))])*3e11
    return np.asarray(means), heat


ROUTES = ('constant', 'history', 'margin')
THREAD_VARIABLES = ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMBA_NUM_THREADS')
LIMITS = StoreLimits(65536, 8*1024**2, 64*1024**2)
COMPRESSION = Compression()
CALLER_ALLOWANCE = 16*1024**2


def verify_frozen_design():
    design = CASE['frozen_design']
    if (design != COOLING['frozen_design'] or design != HISTORY['frozen_design'] or
            hashlib.sha256((ROOT/design['path']).read_bytes()).hexdigest() != design['sha256']):
        raise ValueError('frozen W06 design changed; do not repin')


def margin_source(*, temperature_shift_k=0., unknown_reason='earlier thermal history unknown'):
    source = inherited()
    profile = replace(source.case.thermal_profiles[0],
        temperatures_k=(300., 650.+temperature_shift_k, 800., 1300.))
    case = changed_case(source.case, time_s=1e12, thermal_profiles=(profile,))
    unknown = replace(source.cooling_history[0], start_time_s=None, unknown_reason=unknown_reason)
    return precursor_fixtures.state(case, cooling_history=(unknown,))


def margin_policy(source):
    materials = tuple(BoussinesqMaterial(m.material_id, m.source_id, m.density_kg_m3,
        m.specific_heat_j_kg_k, m.conductivity_w_m_k, m.thermal_expansion_per_k,
        m.reference_temperature_k, 0., 0., (300., 2000.), .05) for m in source.case.materials)
    support = ThermalSupportParameters('reference-surface', 'synthetic inherited reference',
        'reference-surface', 'column-isostasy', 3300., 1030., 9.81, .05)
    return MarginWorkflowPolicy(materials, support, 2000., 10., 1e6,
                                'finite-test-ocean', 'w06-inherited-workflow-policy')


@contextmanager
def route_fixture(route, *, budget, context=None, cells=8, source=None, policy=None, **changes):
    if route == 'margin':
        source = margin_source() if source is None else source
        policy = margin_policy(source) if policy is None else policy
        with PreparedMarginCooling(source, 'continent', PLATE, thinning_source_id='fixture',
                geometry_reference_id='reference-surface', context=context, budget=budget, **changes) as plan:
            origin = source.case.time_s
            yield plan, policy, (origin, origin+1e12, origin+1e14, origin+1e15)
    elif route in ('constant', 'history'):
        factory = cooling_fixture if route == 'constant' else history_fixture
        edges = changes.pop('edges', np.linspace(*CASE['domain_m'], cells+1))
        with factory(edges=edges, context=context, budget=budget, **changes) as plan:
            yield plan, None, tuple(years*YEAR for years in CASE['output_years'])
    else:
        raise ValueError('unknown explicit workflow recipe')


def open_store(path, budget, cls=ArrayStore, *, limits=LIMITS):
    return cls(path, limits=limits, compression=COMPRESSION, budget=budget)


def _record(value):
    """Complete typed-state byte fingerprint, independent of persistence codecs."""
    if isinstance(value, np.ndarray):
        return dict(dtype=value.dtype.str, shape=value.shape,
                    sha256=hashlib.sha256(value.tobytes()).hexdigest())
    if isinstance(value, bytes):
        return dict(length=len(value), sha256=hashlib.sha256(value).hexdigest())
    if is_dataclass(value):
        return dict(type=type(value).__name__, fields={f.name: (
            dict(state_id=value.source_state.state_id) if f.name == 'source_state'
            else _record(getattr(value, f.name)))
            for f in fields(value)})
    if isinstance(value, (tuple, list)):
        return [_record(item) for item in value]
    if isinstance(value, dict):
        return {key: _record(item) for key, item in value.items()}
    if isinstance(value, np.generic):
        return value.item()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    # Geological state itself is source-bound by this scientific identity;
    # its actual profile/history records are also fields of MarginThermalResult.
    if hasattr(value, 'state_id'):
        return dict(type=type(value).__name__, state_id=value.state_id)
    raise TypeError('unhandled workflow record '+type(value).__name__)


def checkpoint_signature(checkpoint):
    body = json.dumps(_record(checkpoint), sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    return dict(checkpoint_id=checkpoint.checkpoint_id, output_index=checkpoint.output_index,
                state_type=type(checkpoint.state).__name__, sha256=hashlib.sha256(body).hexdigest())


def scientific_arrays(state):
    if type(state) is MarginSupportResult:
        t = state.thermal
        return tuple(getattr(t, name) for name in ('depth_edges_m', 'mean_temperature_k',
            'initial_reference_temperature_k', 'temperature_change_k', 'outward_heat_j_m2'))
    arrays = tuple(getattr(state, name) for name in ('cell_values', 'centre_values',
        'ocean_fraction', 'centre_valid', 'heat_accounts_j', 'water_accounts_m3'))
    geometry = ('intersections', 'centre_age_s', 'centre_strip_index') if hasattr(
        state.motion, 'intersections') else ('cell_geometry',)
    return arrays+(state.motion.accounts_kg,)+tuple(getattr(state.motion, name) for name in geometry)
