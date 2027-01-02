from contextlib import contextmanager

from dataclasses import replace

from fractions import Fraction as Q
from itertools import pairwise

import gzip

import math

import json

import numpy as np

from threadpoolctl import threadpool_limits

from atlas_tectonics._private.regional import runtime_regional_source as F

from atlas_tectonics._private.integration.runtime_collar_funding import fund

from atlas_tectonics.integration import material as M
from atlas_tectonics.history.geological_records import ThermalInitialProfile

from atlas_tectonics.integration.coupling import radial_strength as R

from atlas_tectonics.integration.coupling import regional_evolution as O

from atlas_tectonics.materials.constitutive import BoussinesqMaterial, DiffusiveScales

from atlas_tectonics.integration.coupling.basal_inventory import carve_basal_inventory

from atlas_tectonics.integration.coupling.regional_inventory import (HaloReservoir, ComponentRegistry,
    birth_source_id, _birth_source_id, _width, field_names, finite_birth_stocks, finite_export_stocks)

from atlas_tectonics.integration.transfer import Supply, Sink

from atlas_tectonics.integration.coupling.radial_strength import CreepLaw

from atlas_tectonics.regional.collar3d import PreparedRegionalCollar3D

from atlas_tectonics.regional.evolution3d import PreparedRegionalEvolution3D

from atlas_tectonics.regional.execution import RegionalMechanicsScales

from atlas_tectonics.integration.coupling.radial_pressure import RadialDatum

from atlas_tectonics.regional.execution3d import SIDES

from atlas_shared.execution.budgets import WorkBudget

from atlas_tectonics._fixtures.tests.i04_differential_modes import ForceControl

E1_D2_PRESET = 'earth-scale-e1-d2-v1'
S8_DEPTH_PRESET = 'earth-scale-s8-depth-v1'
_E1_D2_RHO0_Q = Q(3300)
_E1_D2_G_Q = Q(981, 100)
_E1_D2_ALPHA_Q = Q(3, 10**5)
_E1_D2_K_Q = Q(33, 10)
_E1_D2_CP_Q = Q(1200)
_E1_D2_T_WEST_Q = Q(1473)
_E1_D2_T_EAST_Q = Q(1573)
_E1_D2_T_REF_Q = Q(1523)  # Option B: rho(T_mean) == rho0 == 3300 kg/m^3
_E1_D2_DT_S = float(Q(3000)*Q(36525, 100)*86400)  # 3,000 Julian years (94,672,800,000 s)


def _preset_physics(preset, world):
    """Return preset source kwargs for a validated world profile, or None for default worlds."""
    if preset is None:
        return None
    top, bottom = map(Q, world['depth_range_m'])
    lz = Q(world['lengths_m'][2])
    oz = -(top+bottom)/2 - lz/2
    p0 = _E1_D2_RHO0_Q*_E1_D2_G_Q*(-oz)
    delta_t = _E1_D2_T_EAST_Q - _E1_D2_T_WEST_Q
    temperatures = (float(_E1_D2_T_WEST_Q), float(_E1_D2_T_EAST_Q))
    profiles = None
    if preset == S8_DEPTH_PRESET:
        # Synthetic source knots, independent of the thermal boundary conditions.
        profiles = tuple(ThermalInitialProfile(
            f's8:{side}', S8_DEPTH_PRESET, 'tabulated', (0., 7000., 660000.), (t-1., t, t),
            interpolation='linear', extrapolation='refuse')
            for side, t in zip(('west', 'east'), temperatures, strict=True))
    return dict(
        source_kwargs=dict(
            alpha_per_k=float(_E1_D2_ALPHA_Q),
            density_kg_m3=float(_E1_D2_RHO0_Q),
            k_w_m_k=float(_E1_D2_K_Q),
            heat_capacity_j_kg_k=float(_E1_D2_CP_Q),
            temperatures_k=temperatures, thermal_profiles=profiles,
            enthalpy_reference_k=float(_E1_D2_T_REF_Q),
            material_id='e1d2-mantle',
            creep_law_id='e1d2:constant-creep',
            profile_id='e1d2:physical-profile',
            thermal_id='e1d2:thermal',
            region_id='e1d2:regional-owner',
        ),
        density_q=_E1_D2_RHO0_Q,
        gravity_q=_E1_D2_G_Q,
        alpha_q=_E1_D2_ALPHA_Q,
        k_q=_E1_D2_K_Q,
        cp_q=_E1_D2_CP_Q,
        delta_t_q=delta_t,
        t_born_f=float(_E1_D2_T_REF_Q),
        t_ref_f=float(_E1_D2_T_REF_Q),
        t_range_k=(1000., 2000.),
        diffusive_surface_t_k=1000.,
        eta0_pa_s=1.0e21,
        creep_a=5.0e-22,
        mech_velocity_m_s=1.864e-9,
        torque_n_m=1.0e27,
        step_duration_s=_E1_D2_DT_S,
        basal_drag_pa_s_m=3.0e15,
        pressure_at_origin_pa=p0,
        pressure_source='E1-D2 Option B hydrostatic affine basal reservoir pressure',
        datum_provenance='E1-D2 Option B constant-magnitude radial gravity; zero outer load; fixed support sphere',
        material_id='e1d2-mantle',
        boussinesq_id='e1d2:option-b-mantle',
        boussinesq_note='E1-D2 Option B upper mantle Boussinesq reference',
        creep_law_id='e1d2:constant-creep',
        creep_note='e1d2 Option B linear Arrhenius creep (eta ~ 1e21 Pa s at 1523 K)',
        plasticity_note='e1d2 Option B creep-only mantle material',
        constitutive_note='e1d2 Option B starting-force thermal density and radial geometry',
        diffusive_note='e1d2 Option B SI scales',
        birth_profile_id='s8:birth-profile' if profiles else 'e1d2:birth-profile',
        birth_note='e1d2:authored-T1523',
        supply_prefix='e1d2:finite-ridge-',
        supply_note='e1d2:explicit-ridge-birth',
        birth_history='e1d2:virgin-birth-history',
        sink_id='e1d2:finite-slab-receiver',
        pressure_ref_source='explicit zero Q1 decomposition only; no physical body omitted',
    )

def capture_ale_replay(path, *, partition, interval, native, projection, directed,
                       width, stream_width, max_leaves, budget, max_native_mask_leaves=None):
    """Failure-only, lossless operands; never an accepted/restorable world.

    Stream each already-issued JSON record once through bounded gzip scratch.
    Supports are referenced by their own IDs rather than copied per query.
    This avoids repeating native mechanics to investigate the next contact.
    """
    from atlas_tectonics.integration.geometry import volume as V
    def records():
        yield from (('partition', partition), ('interval', interval), ('native', native),
                    ('projection', projection), ('directed', directed))
        yield from (('support', support) for support in partition.supports)
    with budget.reserve(1 << 20, category='test-ale-replay-stream'):
        count, size = 0, 0
        for _, value in records():
            count += 1; size += len(value._json)
        header = dict(schema='atlas.ale-replay-inputs.v1', diagnostic_only=True,
            scientific_acceptance=False, records=count, original_record_bytes=size,
            max_volume_error_m3=V._encoded(width), max_stream_error_m3=V._encoded(stream_width),
            max_leaves=max_leaves)
        if max_native_mask_leaves is not None:
            header['max_native_mask_leaves'] = max_native_mask_leaves
        with path.open('xb') as raw:
            with gzip.GzipFile(filename='', mode='wb', fileobj=raw, compresslevel=1, mtime=0) as stream:
                stream.write(json.dumps(header, sort_keys=True, separators=(',', ':')).encode('ascii')+b'\n')
                for kind, value in records():
                    stream.write(b'{"kind":"'+kind.encode('ascii')+b'","record":')
                    data = memoryview(value._json)
                    for start in range(0, len(data), 65536):
                        stream.write(data[start:start+65536])
                    stream.write(b'}\n')
    return count, size

@contextmanager
def radial_differential_fixture(*, budget=None, reference_pa=0., pressure_space='q1',
                                material_quadrature=False, capture_birth=False,
                                initial_finite_rows=True):
    """Prepare a fresh source; dual admission is explicit, never a save migration.

    When initial_finite_rows is False (saved starts), case['state'] is retained
    for advancing consumers and only finite_rows (birth stocks,
    finite_export_stocks, basal row appends, and material_quadrature copies)
    and birth construction scratch are skipped.
    """
    budget = WorkBudget(256 << 20) if budget is None else budget
    original = list(F.physical_source(budget))
    original[-1] = (-.5, 1., -2.)
    yield from _build_differential_fixture(original, budget=budget, reference_pa=reference_pa,
        pressure_space=pressure_space, material_quadrature=material_quadrature, capture_birth=capture_birth,
        initial_finite_rows=initial_finite_rows)


@contextmanager
def differential_fixture_for_world(world, *, budget=None, reference_pa=0., pressure_space='q1',
                                   material_quadrature=False, preset=None, capture_birth=False,
                                   initial_finite_rows=True):
    """The fixture's preparation on a validated seeded world instead of the fixed radial-differential source."""
    budget = WorkBudget(256 << 20) if budget is None else budget
    physics = _preset_physics(preset, world)
    source_kwargs = dict(alpha_per_k=.02) if physics is None else physics['source_kwargs']
    with F.seeded_physical_source(world, budget, **source_kwargs) as (source, layout):
        yield from _seeded_fixture(world, source, layout, budget=budget, reference_pa=reference_pa,
                                   pressure_space=pressure_space, material_quadrature=material_quadrature,
                                   physics=physics, capture_birth=capture_birth,
                                   initial_finite_rows=initial_finite_rows)


def _seeded_fixture(world, source, layout, physics=None, **options):
    control_extra = ({} if physics is None else
                     dict(torque_n_m=physics['torque_n_m'], step_duration_s=physics['step_duration_s']))
    control = ForceControl('seeded-coaxial' if world['plate_count'] == 3 else 'seeded-transform',
                           layout.pop('control_plates'), layout.pop('control_shell'), **control_extra)
    radius, (top, bottom) = Q(world['radius_m']), map(Q, world['depth_range_m'])
    # Design r3 section 4.2: domain bounds from the shell's exact lower volume.
    shell = 4*Q(314159, 100000)/3*((radius-top)**3-(radius-bottom)**3)
    span_cap = radius/10
    support_radius = _below(radius-bottom)
    seeded = dict(force_control=control, ale_volume_error_m3=shell/100,
        # Thermal-only facet span cap at both mesh endpoints (#114: R/10); the fixture has none.
        max_thermal_span_m=span_cap,
        initial_metrics=dict(physical_volume_error_m3=shell/1000, thermal_volume_error_m3=shell/100,
                             max_thermal_span_m=span_cap),
        measure_policy_widths=dict(max_initial_width_m3=shell/1000, max_l1_material_error_m3=shell/100,
                                   max_l1_rebase_m3=shell/1000),
        radial_layer=(world['radius_m'], *world['depth_range_m']),
        radial_datum=(world['radius_m'], support_radius))
    if physics is not None:
        seeded.update(
            radial_datum=RadialDatum(world['radius_m'], float(physics['gravity_q']), physics['t_ref_f'],
                                     support_radius, float(physics['density_q']), 0., physics['datum_provenance']),
            reservoir_pressure=dict(pressure_at_origin_pa=physics['pressure_at_origin_pa'],
                                    density_kg_m3=physics['density_q'], gravity_m_s2=physics['gravity_q'],
                                    source=physics['pressure_source']),
            torque_width_args=dict(density_kg_m3=physics['density_q'], gravity_m_s2=physics['gravity_q'],
                                   alpha_per_k=physics['alpha_q'], delta_t_k=physics['delta_t_q']),
            basal_drag_pa_s_m=physics['basal_drag_pa_s_m'])
    yield from _build_differential_fixture(list(source), seeded=seeded, physics=physics, **options, **layout)


def _below(value):
    """The largest binary64 not above ``value``: the support sphere must not reach into the shell."""
    rounded = float(value)
    return rounded if Q(rounded) <= value else math.nextafter(rounded, -math.inf)


def _build_differential_fixture(original, *, budget, reference_pa, pressure_space, material_quadrature,
                                cells=(2, 2, 2), radius_m=10., depth_range_m=(0., 3.), plate_ids=('A', 'B'),
                                reservoir_depth_m=Q(1, 4), seeded=None, physics=None, capture_birth=False,
                                initial_finite_rows=True):
    # plan_preparation.load_preparation cuts this text at the initial funding line; keep that line verbatim.
    nx, ny, nz = cells
    top, bottom = depth_range_m
    sphere, moving = original[:2]
    if seeded is None:  # the legacy source declares its cohorts at alpha 0; a seeded source is built at .02
        records = tuple(replace(c, sublayers=tuple(replace(layer, alpha_per_k=.02)
                        for layer in c.sublayers)) for c in moving.cohorts)
        original[1] = M.declare_moving(sphere, records, enthalpy_reference_k=1., budget=budget)
    source = tuple(original)
    volume_map = F.physical_map(source, budget, cells=cells)
    if physics is None:
        rho_q, rho_f, alpha_f, k_f, cp_f = Q(1.1), 1.1, .02, .1, 1.
        t_born_f, t_ref_f, t_range_k = 1.5, 1., (1., 2.)
        mat_id, creep_id = 'synthetic', 'test:constant-creep'
        boussinesq_id, boussinesq_note = 'test:differential-radial', 'same source-wide declared material'
        creep_a, creep_note = .5, 'synthetic already-SI n1 Arrhenius law, not calibrated lithosphere'
        plasticity_note = 'explicit creep-only synthetic verification material'
        constitutive_note = 'fresh source-wide thermal density and current radial geometry'
        diff_scales = DiffusiveScales('synthetic SI scales', 1., 1., 1., 1., 1., 1.)
        mech_scales = RegionalMechanicsScales(1., 1.)
        birth_profile_id, birth_note = 'test:differential-birth-profile', 'test:authored-T1.5'
        supply_prefix, supply_note = 'test:finite-ridge-', 'test:explicit-ridge-birth'
        birth_history, sink_id = 'test:virgin-birth-history', 'test:finite-slab-receiver'
        pressure_ref_source = 'explicit constant Q1 decomposition only; no physical body omitted'
    else:
        rho_q = physics['density_q']
        rho_f, alpha_f, k_f, cp_f = map(float, (rho_q, physics['alpha_q'], physics['k_q'], physics['cp_q']))
        t_born_f, t_ref_f, t_range_k = physics['t_born_f'], physics['t_ref_f'], physics['t_range_k']
        mat_id, creep_id = physics['material_id'], physics['creep_law_id']
        boussinesq_id, boussinesq_note = physics['boussinesq_id'], physics['boussinesq_note']
        creep_a, creep_note = physics['creep_a'], physics['creep_note']
        plasticity_note, constitutive_note = physics['plasticity_note'], physics['constitutive_note']
        kappa_f = float(physics['k_q']/(rho_q*physics['cp_q']))
        diff_scales = DiffusiveScales(physics['diffusive_note'], source[4][0], kappa_f, physics['eta0_pa_s'],
                                      physics['diffusive_surface_t_k'], float(physics['delta_t_q']), bottom-top)
        mech_scales = RegionalMechanicsScales(source[4][0], physics['mech_velocity_m_s'])
        birth_profile_id, birth_note = physics['birth_profile_id'], physics['birth_note']
        supply_prefix, supply_note = physics['supply_prefix'], physics['supply_note']
        birth_history, sink_id = physics['birth_history'], physics['sink_id']
        pressure_ref_source = physics['pressure_ref_source']
    law = CreepLaw((dict(a=creep_a, n=1., energy_j_mol=1., volume_m3_mol=0., grain_exponent=0.),), creep_note)
    constitutive = R.radial_strength_source(source[1], sphere, volume_map,
        materials={mat_id: R.RadialPlasticity3D(0., 0., None, 1., (0., 1.), 1., 1., plasticity_note)},
        creep_laws={creep_id: law}, provenance=constitutive_note, budget=budget)
    material = BoussinesqMaterial(boussinesq_id, boussinesq_note,
        rho_f, cp_f, k_f, alpha_f, t_ref_f, 0., 0., t_range_k)
    # Explicit new admission: every real patch/layer is distinct, including
    # zero-native components. No previously saved layout is reordered/migrated.
    patches = {p.patch_id: p for p in sphere.material.support.patches}
    keys = sorted((p.patch_id, j) for p in patches.values()
                  for j in range(len(source[1].cohort(p.cohort_id).sublayers)))
    # These are explicit NEW birth declarations, not resampled inherited heat.
    # The fixture uses common shell cuts. Each ridge side needs one stock per band.
    depths = moving.cohorts[0].radial_depths_m
    born_layers = tuple(M.Sublayer(mat_id, 'crust', z1-z0, rho_f, alpha_f, k_f, cp_f, 0.,
                                  t_born_f, t_born_f, creep_id, 0.) for z0, z1 in pairwise(depths))
    column = M.BirthColumn(birth_profile_id, birth_note,
        born_layers, t_born_f, t_born_f, volume_convention='physical_radial_shell',
        reference_radius_m=radius_m, radial_depths_m=depths)
    shells = M.layer_geometry(column, budget=budget)
    weights = tuple(g.volume_per_area_m for g in shells)
    factor = sum(weights, Q(0))
    relative = M.declared_areal_heat(column, t_ref_f, budget=budget, shells=shells, weights=weights)
    booked_relative = tuple(Q(float(v)) for v in relative)
    # Match the per-layer binary64 booking used by finite_birth_stocks.
    booked_sum = sum(booked_relative, Q(0))
    # A two-plate world has only its transform: no ridge supply and no trench sink.
    supply_specs = [(ridge, side, Supply(ridge.boundary_id, side, supply_prefix+side,
        mat_id, supply_note, (('crust', float(rho_q*factor)),),
        (('crust', float(factor)),), float(booked_sum), birth_history, True))
        for ridge in sphere.network.boundaries if ridge.kind == 'ridge' for side in ('left', 'right')]
    supplies = tuple(supply for _, _, supply in supply_specs)
    capacity = len(keys)+len(supplies)*len(born_layers)
    birth_values = (weights, relative, booked_relative, booked_sum) if initial_finite_rows and supply_specs else None
    del shells, weights, relative, booked_relative, booked_sum
    pattern = {s: ('traction',)*3 if s == 'z0' else ('velocity',)*3 for s in SIDES}
    with threadpool_limits(1), PreparedRegionalEvolution3D(cells, source[4], material, None,
            diff_scales, mech_scales, pattern, composition_values=(0.,)*capacity,
            frame_id=source[2].region_id, vertical_datum='actual contained radial Cartesian box',
            include_viscous_heating=True, divergence_rtol=1e-10,
            max_velocity_correction_m_s=1e-8, max_relative_correction=1e-6,
            budget=budget, mechanics_method='direct', radial_constitutive=constitutive,
            pressure_reference_pa=np.full((nx+1)*(ny+1)*(nz+1), reference_pa),
            pressure_reference_source=pressure_ref_source,
            pressure_load_partition='full', max_components=capacity, pressure_space=pressure_space) as native:
        profile = ComponentRegistry.native_profile(native)
        rows = []
        for patch_id, j in keys:
            patch = patches[patch_id]; layer = source[1].cohort(patch.cohort_id).sublayers[j]
            rows.append(dict(lineage=dict(kind='initial-patch-layer', source_id=source[1].moving_id,
                patch_id=patch_id, sublayer=j), plate_id=sphere.network.face_plate(patch.face_id),
                material_id=layer.material_id, creep_law_id=layer.creep_law_id,
                composition_value=0., profile=profile))
        column_record = column.record() if supply_specs else None
        birth_plans = [] if initial_finite_rows else None
        ordinal_counts = {} if initial_finite_rows else None
        for ridge, side, supply in supply_specs:
            supply_record = supply.record()
            source_id = _birth_source_id(supply_record, column_record)
            plate = ridge.left_plate_id if side == 'left' else ridge.right_plate_id
            if initial_finite_rows:
                comp_start = len(rows)
                ord_start = ordinal_counts.get(supply.source, 0)
                ordinal_counts[supply.source] = ord_start+len(born_layers)
                birth_plans.append((supply, supply_record, ridge, plate, source_id, comp_start, ord_start))
            del supply_record
            for j, layer in enumerate(born_layers):
                rows.append(dict(lineage=dict(kind='finite-supply', source_id=source_id,
                    supply_id=supply.source, sublayer=j), plate_id=plate,
                    material_id=layer.material_id, creep_law_id=layer.creep_law_id,
                    composition_value=0., profile=profile))
        del ordinal_counts, supply_specs
        if not initial_finite_rows:
            column_record = None
        registry = ComponentRegistry(rows, budget=budget, max_components=capacity,
                                     initial_source_plate_ids=tuple(sorted(sphere.network.plate_ids)))
        del rows
        with O.PreparedRegionalOwner(native, sphere, source[1], source[2], plate_ids=plate_ids,
            creep_match=dict(creep_law_id=creep_id, law=law.record()),
            volume_map=volume_map,
            basal_side='z0', budget=budget, component_registry=registry,
            material_quadrature=material_quadrature, capture_birth=capture_birth) as owner, \
             PreparedRegionalCollar3D(native, volume_map, ((0, 0),)*3,
                budget=budget, component_registry=registry) as collar:
            initial_funding = fund(source, owner, collar, budget)
            mapped_rows = volume_map.record()['cell_sources']
            reservoirs = tuple(HaloReservoir('z0', (i, j), mapped_rows[(i*ny+j)*nz]['patch_id'],
                mapped_rows[(i*ny+j)*nz]['sublayer'], reservoir_depth_m) for i in range(nx) for j in range(ny))
            funding = carve_basal_inventory(initial_funding, *source[:2], collar, reservoirs,
                                           budget=budget, compartment_kind='reservoir')
            state = collar.initial_state_from_funding(funding, owner)
            sink_specs = tuple((trench, Sink(trench.boundary_id, ((sink_id, 1.),)))
                               for trench in sphere.network.boundaries if trench.kind == 'trench')
            sinks = tuple(sink for _, sink in sink_specs)
            extra = {}
            if initial_finite_rows:
                # Ridge swept area grows as R**2: 1 m**2 at the fixture's R=10, so seeded worlds keep the same headroom.
                funding_record = funding.descriptor()
                basal_stocks = funding_record['basal_inventory']['stocks']
                decoded_registry = funding_record['component_registry'] if birth_plans else None
                del funding_record
                # Hoisted outside the birth/export budget.reserve calls (not covered by those leases).
                names = (field_names(capacity, (k for k in state.fields.array_names if k.startswith('tracer:')))
                         if birth_plans or sink_specs else None)
                finite_rows = []
                if birth_plans:
                    reg_rows = decoded_registry['rows']
                    registry_width = _width(decoded_registry)
                    column_width = _width(column_record)
                    finite_area = (Q(radius_m)/10)**2
                    finite_area_width = _width(finite_area)
                    phase_volume = {'crust': factor}
                    weights, relative, booked_relative, booked_sum = birth_values
                    del birth_values
                    last = len(birth_plans)-1
                    for idx, (supply, supply_record, boundary, plate, source_id, comp_start, ord_start) in enumerate(birth_plans):
                        context = dict(sphere_state_id=sphere.state_id, network_id=sphere.network.network_id,
                            reference_radius_m=sphere.network.sphere.radius_m, boundary_id=boundary.boundary_id,
                            boundary_kind=boundary.kind, plate_id=plate)
                        selected = [(ord_start+j, comp_start+j, reg_rows[comp_start+j])
                                    for j in range(len(born_layers))]
                        if idx == last:
                            del reg_rows, decoded_registry
                        finite_rows += finite_birth_stocks(supply, supply_record, column, column_record,
                            source_context=context, finite_area_m2=finite_area, enthalpy_reference_k=t_ref_f,
                            budget=budget, source_id=source_id, selected=selected,
                            registry_width=registry_width, column_width=column_width,
                            finite_area_width=finite_area_width, weights=weights, relative=relative,
                            booked_relative=booked_relative, booked_sum=booked_sum,
                            phase_volume=phase_volume, names=names, material=profile['material'], row_count=capacity)
                        del selected, context
                    del weights, relative, booked_relative, booked_sum, phase_volume
                    del registry_width, column_width, finite_area, finite_area_width
                else:
                    del decoded_registry, birth_values
                del birth_plans, column_record
                for boundary, sink in sink_specs:
                    finite_rows += finite_export_stocks(sink, boundary, sphere=sphere, names=names, budget=budget)
                del names
                finite_rows += basal_stocks
                del basal_stocks
                if material_quadrature:
                    # Fresh B is each actual source's booked volume, including the
                    # empty export. Copy rows: immutable funding keeps its original
                    # physical fields, debits and geometry unchanged.
                    finite_rows = [dict(row, exact=dict(row['exact'],
                        material_quadrature_m3=row['volume_m3'])) for row in finite_rows]
                extra['finite_rows'] = finite_rows
                del finite_rows
            else:
                del birth_plans, birth_values, column_record
            del sink_specs
            yield dict(source=source, volume_map=volume_map, material=material, law=law,
                native=native, owner=owner, collar=collar, funding=funding, state=state,
                reservoirs=reservoirs, budget=budget, registry=registry, supplies=supplies,
                sinks=sinks, **extra, **(seeded or {}))
