from contextlib import contextmanager

from dataclasses import replace

from fractions import Fraction as Q

import gzip

import math

import json

import numpy as np

from threadpoolctl import threadpool_limits

from atlas_tectonics._private.regional import runtime_regional_source as F

from atlas_tectonics._private.integration.runtime_collar_funding import fund

from atlas_tectonics.integration import material as M

from atlas_tectonics.integration.coupling import radial_strength as R

from atlas_tectonics.integration.coupling import regional_evolution as O

from atlas_tectonics.materials.constitutive import BoussinesqMaterial, DiffusiveScales

from atlas_tectonics.integration.coupling.basal_inventory import carve_basal_inventory

from atlas_tectonics.integration.coupling.regional_inventory import (HaloReservoir, ComponentRegistry,
    birth_source_id, finite_birth_stocks, finite_export_stocks)

from atlas_tectonics.integration.transfer import Supply, Sink

from atlas_tectonics.integration.coupling.strength import CreepLaw

from atlas_tectonics.regional.collar3d import PreparedRegionalCollar3D

from atlas_tectonics.regional.evolution3d import PreparedRegionalEvolution3D

from atlas_tectonics.regional.execution import RegionalMechanicsScales

from atlas_tectonics.regional.execution3d import SIDES

from atlas_shared.execution.budgets import WorkBudget

from atlas_tectonics._fixtures.tests.i04_differential_modes import ForceControl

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
                                material_quadrature=False):
    """Prepare a fresh source; dual admission is explicit, never a save migration."""
    budget = WorkBudget(256 << 20) if budget is None else budget
    original = list(F.physical_source(budget))
    original[-1] = (-.5, 1., -2.)
    yield from _build_differential_fixture(original, budget=budget, reference_pa=reference_pa,
        pressure_space=pressure_space, material_quadrature=material_quadrature)


@contextmanager
def differential_fixture_for_world(world, *, budget=None, reference_pa=0., pressure_space='q1',
                                   material_quadrature=False):
    """The fixture's preparation on a validated seeded world instead of the fixed radial-differential source."""
    budget = WorkBudget(256 << 20) if budget is None else budget
    with F.seeded_physical_source(world, budget, alpha_per_k=.02) as (source, layout):
        yield from _seeded_fixture(world, source, layout, budget=budget, reference_pa=reference_pa,
                                   pressure_space=pressure_space, material_quadrature=material_quadrature)


def _seeded_fixture(world, source, layout, **options):
    control = ForceControl('seeded-coaxial' if world['plate_count'] == 3 else 'seeded-transform',
                           layout.pop('control_plates'), layout.pop('control_shell'))
    radius, (top, bottom) = Q(world['radius_m']), map(Q, world['depth_range_m'])
    # Design r3 section 4.2: domain bounds from the shell's exact lower volume, proposed pending owner sign-off.
    shell = 4*Q(314159, 100000)/3*((radius-top)**3-(radius-bottom)**3)
    span_cap = radius/10
    seeded = dict(force_control=control, ale_volume_error_m3=shell/100,
        # Thermal-only facet span cap at both mesh endpoints (#114: R/10, approved for Step 3 only); the fixture has none.
        max_thermal_span_m=span_cap,
        initial_metrics=dict(physical_volume_error_m3=shell/1000, thermal_volume_error_m3=shell/100,
                             max_thermal_span_m=span_cap),
        measure_policy_widths=dict(max_initial_width_m3=shell/1000, max_l1_material_error_m3=shell/100,
                                   max_l1_rebase_m3=shell/1000),
        radial_layer=(world['radius_m'], *world['depth_range_m']),
        radial_datum=(world['radius_m'], _below(radius-bottom)))
    yield from _build_differential_fixture(list(source), seeded=seeded, **options, **layout)


def _below(value):
    """The largest binary64 not above ``value``: the support sphere must not reach into the shell."""
    rounded = float(value)
    return rounded if Q(rounded) <= value else math.nextafter(rounded, -math.inf)


def _build_differential_fixture(original, *, budget, reference_pa, pressure_space, material_quadrature,
                                cells=(2, 2, 2), radius_m=10., depth_range_m=(0., 3.), plate_ids=('A', 'B'),
                                reservoir_depth_m=Q(1, 4), seeded=None):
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
    law = CreepLaw((dict(a=.5, n=1., energy_j_mol=1., volume_m3_mol=0., grain_exponent=0.),),
                   'synthetic already-SI n1 Arrhenius law, not calibrated lithosphere')
    constitutive = R.radial_strength_source(source[1], sphere, volume_map,
        materials={'synthetic': R.RadialPlasticity3D(0., 0., None, 1., (0., 1.), 1., 1.,
            'explicit creep-only synthetic verification material')},
        creep_laws={'test:constant-creep': law},
        provenance='fresh source-wide thermal density and current radial geometry', budget=budget)
    material = BoussinesqMaterial('test:differential-radial', 'same source-wide declared material',
        1.1, 1., .1, .02, 1., 0., 0., (1., 2.))
    # Explicit new admission: every real patch/layer is distinct, including
    # zero-native components. No previously saved layout is reordered/migrated.
    patches = {p.patch_id: p for p in sphere.material.support.patches}
    keys = sorted((p.patch_id, j) for p in patches.values()
                  for j in range(len(source[1].cohort(p.cohort_id).sublayers)))
    ridges = [b for b in sphere.network.boundaries if b.kind == 'ridge']
    # These are explicit NEW birth declarations, not resampled inherited heat.
    # Two finite one-square-metre reservoirs at T=1.5 K have virgin history.
    born_layer = M.Sublayer('synthetic', 'crust', bottom-top, 1.1, .02, .1, 1., 0.,
                            1.5, 1.5, 'test:constant-creep', 0.)
    column = M.BirthColumn('test:differential-birth-profile', 'test:authored-T1.5',
        (born_layer,), 1.5, 1.5, volume_convention='physical_radial_shell',
        reference_radius_m=radius_m, radial_depths_m=(top, bottom))
    factor = M.volume_per_area(column, budget=budget)[0]
    heat = M.declared_areal_heat(column, 1., budget=budget)[0]
    # A two-plate world has only its transform: no ridge supply and no trench sink.
    supplies = tuple(Supply(ridge.boundary_id, side, 'test:finite-ridge-'+side,
        'synthetic', 'test:explicit-ridge-birth', (('crust', float(Q(1.1)*factor)),),
        (('crust', float(factor)),), float(heat), 'test:virgin-birth-history', True)
        for ridge in ridges for side in ('left', 'right'))
    capacity = len(keys)+len(supplies)
    pattern = {s: ('traction',)*3 if s == 'z0' else ('velocity',)*3 for s in SIDES}
    with threadpool_limits(1), PreparedRegionalEvolution3D(cells, source[4], material, None,
            DiffusiveScales('synthetic SI scales', 1., 1., 1., 1., 1., 1.),
            RegionalMechanicsScales(1., 1.), pattern, composition_values=(0.,)*capacity,
            frame_id=source[2].region_id, vertical_datum='actual contained radial Cartesian box',
            include_viscous_heating=True, divergence_rtol=1e-10,
            max_velocity_correction_m_s=1e-8, max_relative_correction=1e-6,
            budget=budget, mechanics_method='direct', radial_constitutive=constitutive,
            pressure_reference_pa=np.full((nx+1)*(ny+1)*(nz+1), reference_pa),
            pressure_reference_source='explicit constant Q1 decomposition only; no physical body omitted',
            pressure_load_partition='full', max_components=capacity, pressure_space=pressure_space) as native:
        profile = ComponentRegistry.native_profile(native)
        rows = []
        for patch_id, j in keys:
            patch = patches[patch_id]; layer = source[1].cohort(patch.cohort_id).sublayers[j]
            rows.append(dict(lineage=dict(kind='initial-patch-layer', source_id=source[1].moving_id,
                patch_id=patch_id, sublayer=j), plate_id=sphere.network.face_plate(patch.face_id),
                material_id=layer.material_id, creep_law_id=layer.creep_law_id,
                composition_value=0., profile=profile))
        for supply in supplies:
            rows.append(dict(lineage=dict(kind='finite-supply', source_id=birth_source_id(supply, column),
                supply_id=supply.source, sublayer=0),
                plate_id=ridges[0].left_plate_id if supply.side == 'left' else ridges[0].right_plate_id,
                material_id=born_layer.material_id, creep_law_id=born_layer.creep_law_id,
                composition_value=0., profile=profile))
        registry = ComponentRegistry(rows, budget=budget, max_components=capacity,
                                     initial_source_plate_ids=tuple(sorted(sphere.network.plate_ids)))
        with O.PreparedRegionalOwner(native, sphere, source[1], source[2], plate_ids=plate_ids,
            creep_match=dict(creep_law_id='test:constant-creep', law=law.record()),
            map_source=volume_map.record()['request']['map_source'], volume_map=volume_map,
            basal_side='z0', budget=budget, component_registry=registry,
            material_quadrature=material_quadrature) as owner, \
             PreparedRegionalCollar3D(native, volume_map, ((0, 0),)*3,
                mechanics_scope='complete-grid', budget=budget, component_registry=registry) as collar:
            initial_funding = fund(source, owner, collar, budget)
            mapped_rows = volume_map.record()['cell_sources']
            reservoirs = tuple(HaloReservoir('z0', (i, j), mapped_rows[(i*ny+j)*nz]['patch_id'],
                mapped_rows[(i*ny+j)*nz]['sublayer'], reservoir_depth_m) for i in range(nx) for j in range(ny))
            funding = carve_basal_inventory(initial_funding, *source[:2], collar, reservoirs,
                                           budget=budget, compartment_kind='reservoir')
            state = collar.initial_state_from_funding(funding, owner)
            # Ridge swept area grows as R**2: 1 m**2 at the fixture's R=10, so seeded worlds keep the same headroom.
            finite_rows = [r for supply in supplies for r in finite_birth_stocks(registry, supply, column,
                native=native, sphere=sphere, finite_area_m2=(Q(radius_m)/10)**2, enthalpy_reference_k=1., budget=budget)]
            sinks = tuple(Sink(trench.boundary_id, (('test:finite-slab-receiver', 1.),))
                          for trench in sphere.network.boundaries if trench.kind == 'trench')
            for sink in sinks:
                finite_rows += finite_export_stocks(registry, sink, native=native, sphere=sphere,
                                                   funding=funding, budget=budget)
            finite_rows += funding.descriptor()['basal_inventory']['stocks']
            if material_quadrature:
                # Fresh B is each actual source's booked volume, including the
                # empty export. Copy rows: immutable funding keeps its original
                # physical fields, debits and geometry unchanged.
                finite_rows = [dict(row, exact=dict(row['exact'],
                    material_quadrature_m3=row['volume_m3'])) for row in finite_rows]
            yield dict(source=source, volume_map=volume_map, material=material, law=law,
                native=native, owner=owner, collar=collar, funding=funding, state=state,
                reservoirs=reservoirs, budget=budget, registry=registry, supplies=supplies,
                birth_columns={s.source: column for s in supplies}, sinks=sinks, finite_rows=finite_rows,
                **(seeded or {}))
