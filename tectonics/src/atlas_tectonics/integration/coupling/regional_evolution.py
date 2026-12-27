"""Source-bound, independently retained Cartesian regional material owner.

This deliberately narrow port does not return a sheared 3-D field as a rigid
spherical column. Selected source columns are dormant while this owner exists.
The caller must enforce the reservation at its global evolution/return boundary.
SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

from fractions import Fraction
import hashlib
import json
import math
from typing import Any

import numpy as np

from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration import bridges as B
from atlas_tectonics.integration import material as M
from atlas_tectonics.integration import support as U
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.regional.execution3d import PreparedRegionalStokes3D
from atlas_tectonics.regional.execution3d import _digest_array
from atlas_tectonics.mechanics.stokes_execution import _factored_scale
from atlas_tectonics.integration.resources import canonical_json
from atlas_tectonics.integration.resources import json_sha256
from atlas_tectonics.integration.reuse import content_record


class RegionalOwnerRefused(TectonicsError):
    """Unsupported material, map, reservation or checkpoint; never homogenise."""


def _exact(q):
    return [str(q.numerator), str(q.denominator)]


def _source_binding(sphere, moving):
    return dict(sphere_state_id=sphere.state_id, network_id=sphere.network.network_id,
                material_id=sphere.material.material_id, moving_id=moving.moving_id)


class RegionalVolumeMap:
    """Source-bound pure Cartesian cells inside explicitly radial material.

    This is an exact containment certificate for the retained cone geometry,
    not exact spherical area measurement. The immutable record keeps the
    existing area enclosure separately from booked inventories. No clipped
    mixed cell, fitted map, arbitrary share or historical conversion is used.
    """

    __slots__ = ('_record', 'volume_map_id')

    def __setattr__(self, name, value):
        raise RegionalOwnerRefused('regional volume maps are immutable')

    def __init__(self, sphere, moving, footprint, *, cells, lengths_m,
                 origin_local_m, cell_sources, map_source, budget):
        lengths, origin = tuple(float(v) for v in lengths_m), tuple(float(v) for v in origin_local_m)
        count = math.prod(cells)
        support = U.required(sphere.material)
        field = dict(moving._physical_columns)
        # One described row for each layer of each mapped patch: measured at 6.8 to 7.5 KiB on the Earth-scale world.
        layer_rows = sum(len(field[patch_id][0]) for patch_id in {patch_id for patch_id, _ in cell_sources})
        amount = 65536+32768*count+16384*layer_rows+4*support.workspace_bytes()
        with budget.reserve(amount, category='regional-volume-map'), U.geometry_workspace(budget):
            frame, projection, _, _, _ = B._charted(sphere.network, footprint)
            basis = tuple(tuple(Fraction(float(v)) for v in row) for row in frame.basis)
            if (any(v not in (-1, 0, 1) for row in basis for v in row) or
                    any(sum(abs(v) for v in row) != 1 for row in basis) or
                    any(sum(abs(basis[i][j]) for i in range(3)) != 1 for j in range(3))):
                raise RegionalOwnerRefused('this exact contained-box route requires an actual signed-permutation frame')
            frame_origin = tuple(Fraction(float(v)) for v in frame.origin_m)
            global_origin = tuple(frame_origin[i]+sum((basis[i][j]*Fraction(origin[j]) for j in range(3)), Fraction(0))
                                  for i in range(3))
            spacing = tuple(Fraction(v)/n for v, n in zip(lengths, cells))
            patches = {p.patch_id: p for p in support.patches if p.face_id in footprint.face_ids}
            layers, area, rows, used, mapped_cells = {}, {}, [], {}, {}
            V.RadialLayer(sphere.network.sphere.radius_m,
                                     footprint.depth_top_m, footprint.depth_bottom_m, budget=budget)
            for flat, (patch_id, layer_index) in enumerate(cell_sources):
                patch = patches[patch_id]
                record = moving.cohort(patch.cohort_id)
                if patch_id not in layers:
                    layers[patch_id] = M.layer_geometry(record, field[patch_id][0], budget=budget)
                    lo, hi = U.area_interval_sr(patch.cells)
                    radius2 = Fraction(sphere.network.sphere.radius_m)**2
                    area[patch_id] = lo*radius2, hi*radius2
                index = np.unravel_index(flat, cells)
                lower = tuple(int(i)*h for i, h in zip(index, spacing))
                upper = tuple((int(i)+1)*h for i, h in zip(index, spacing))
                cell = V.CartesianCell(lower, upper, origin_m=global_origin, basis=basis, budget=budget)
                layer = layers[patch_id][layer_index]
                used[(patch_id, layer_index)] = used.get((patch_id, layer_index), Fraction(0))+cell.volume_m3
                mapped_cells.setdefault((patch_id, layer_index), []).append(flat)
                rows.append(dict(cell=cell.record(), patch_id=patch_id, sublayer=layer_index,
                    face_id=patch.face_id, cohort_id=patch.cohort_id,
                    plate_id=sphere.network.face_plate(patch.face_id)))
            source_rows = []
            for patch_id in sorted(layers):
                patch, record = patches[patch_id], moving.cohort(patches[patch_id].cohort_id)
                lower_area, upper_area = area[patch_id]
                for j, layer in enumerate(layers[patch_id]):
                    debit = used.get((patch_id, j), Fraction(0))
                    bounds = tuple(a*layer.volume_per_area_m for a in area[patch_id])
                    if debit > bounds[0]:
                        raise RegionalOwnerRefused('contained cell debit is not certified below the source volume lower enclosure')
                    source_rows.append(dict(patch_id=patch_id, sublayer=j, radial_layer=layer.record(),
                        retained_area_enclosure_m2=[_exact(lower_area), _exact(upper_area)],
                        booked_area_m2=_exact(patch.stock[0]),
                        booked_area_allowance_m2=patch.area_allowance_m2,
                        geometry_volume_enclosure_m3=[_exact(v) for v in bounds],
                        ideal_box_volume_m3=_exact(debit),
                        remainder_geometry=dict(operation='source radial cone layer minus disjoint native cells',
                            source_patch_id=patch_id, source_layer_id=layer.layer_id,
                            excluded_cell_indices=mapped_cells.get((patch_id, j), [])),
                        remainder_volume_enclosure_m3=[_exact(v-debit) for v in bounds]))
            request = dict(footprint=footprint.record(), cells=list(cells), lengths_m=list(lengths),
                origin_local_m=list(origin), cell_sources=[list(row) for row in cell_sources], map_source=map_source)
            embedding = dict(sphere=sphere.network.sphere.descriptor(), frame=frame.descriptor(),
                basis=[[_exact(v) for v in row] for row in basis],
                frame_origin_m=[_exact(v) for v in frame_origin], origin_local_m=list(origin),
                origin_global_m=[_exact(v) for v in global_origin], cells=list(cells), lengths_m=list(lengths),
                spacing_m=[_exact(v) for v in spacing])
            described = dict(schema='atlas.regional-volume-map.v1', source=_source_binding(sphere, moving),
                request=request, embedding=embedding, cell_sources=rows, source_layers=source_rows,
                source_volume_convention=V.PHYSICAL_RADIAL_SHELL,
                geometry='exact signed-permutation affine boxes; exact containment in retained cones or proved '
                         'convex unions, and radial layers',
                area_scope='existing directed area enclosure and atan premise; booked area is not exact geometric area',
                disjointness='regular native grid cells have disjoint interiors by construction',
                projection=B._plain(projection))
            encoded = canonical_json(described)
            object.__setattr__(self, '_record', encoded)
            object.__setattr__(self, 'volume_map_id', hashlib.sha256(encoded).hexdigest())

    def record(self):
        return dict(volume_map_id=self.volume_map_id, **json.loads(self._record))

    def native_binding(self, native):
        """Require the actual scaled Q2 node path to reproduce this exact box."""
        return self._bind_native(native)

    def _bind_native(self, native, mapped=None):
        cells = native._cells if type(native) is PreparedRegionalStokes3D else native.cells
        count = math.prod(2*n+1 for n in cells)
        with native._resource.reserve(65536+4*len(self._record)+512*count, category='regional-physical-node-binding'):
            data = self.record() if mapped is None else mapped
            embedding = data['embedding']
            definition = native.descriptor()
            return self._native_binding(native, definition, data, embedding)

    def _native_binding(self, native, definition, data, embedding):
        mechanical = type(native) is PreparedRegionalStokes3D
        scale = native._scales.length_m if mechanical else native._ms.length_m
        dimensions = _factored_scale(np.asarray(embedding['lengths_m']), (), (scale,), 'scaled box')
        axes = []
        for j, n in enumerate(embedding['cells']):
            axis = _factored_scale(np.arange(2*n+1)*(dimensions[j]/n/2),
                                  (scale,), (), 'coordinates')
            axes.append(axis)
        points = np.stack(np.meshgrid(*axes, indexing='ij'), axis=-1).reshape(-1, 3)
        if mechanical and not np.array_equal(points, native.coordinates('velocity')):
            raise RegionalOwnerRefused('actual mechanical velocity nodes differ from the contained native grid')
        basis = np.asarray([[float(Fraction(*map(int, q))) for q in row] for row in embedding['basis']])
        origin = np.asarray(embedding['origin_local_m'])
        frame_origin = np.asarray([float(Fraction(*map(int, q))) for q in embedding['frame_origin_m']])
        actual = (points+origin)@basis.T+frame_origin
        return dict(schema='atlas.regional-owner-physical-binding.v1', volume_map_id=self.volume_map_id,
            source=data['source'], source_volume_convention=V.PHYSICAL_RADIAL_SHELL,
            embedding=embedding, native_plan_id=definition['material_source'] if mechanical else native.plan_id,
            physical_points_sha256=_digest_array(actual),
            cell_sources=[{k: row[k] for k in ('patch_id', 'sublayer', 'face_id', 'cohort_id', 'plate_id')}
                          for row in data['cell_sources']])


class PreparedRegionalOwner:
    """Admit one region's starting material from its source columns.

    It issues the native starting fields and the identity that later records
    carry. It does not step them: the collar workflow does. Native plan lifetime
    belongs to the caller, and the work is booked against the same budget.
    Pure initial cells and source-bound material laws are required.
    """

    def __init__(self, native_plan, sphere, moving, footprint, *,
                 plate_ids, creep_match, budget, volume_map,
                 component_registry=None, basal_side=None, material_quadrature=False, capture_birth=False):
        self._guard = None
        self._material_quadrature = material_quadrature
        self._birth_temperatures = {} if capture_birth else None
        self._basal_side = basal_side
        self._registry = component_registry
        # Charge geometry serialisation before making decimal strings/copies.
        # Whole source-support accounting is conservative; immutable source arrays
        # remain the caller's, not copied into an unbounded regional cache.
        amount = 65536+16384*math.prod(native_plan.cells)+3*U.required(sphere.material).workspace_bytes()
        # Additional source labels retain distinct masses; they are not merged
        # into an old slot. Four array-construction copies scale with the actual
        # admitted workload while the caller's WorkBudget remains unchanged.
        amount += 32*max(0, len(native_plan._composition)-16)*math.prod(native_plan.cells)
        amount += 4*len(volume_map._record)
        self._guard = budget.reserve(amount, category='regional-owner-retained')
        self._guard.__enter__()
        try:
            mapped = volume_map.record()
            keys = (tuple(sorted({(row['patch_id'], row['sublayer']) for row in mapped['cell_sources']}))
                    if self._registry is None else self._registry.source_keys)
            # The plan describes every source layer before it is hashed: 34 to 37 KiB each on the Earth-scale world.
            source_rows = len(mapped['source_layers']) if self._registry is None else len(keys)
            with budget.reserve(49152*source_rows, category='regional-owner-description'):
                self._prepare_radial(native_plan, sphere, moving, footprint, volume_map, mapped, keys,
                                     plate_ids=plate_ids, creep_match=creep_match, budget=budget)
        except BaseException:
            self.close()
            raise

    def _prepare_radial(self, native, sphere, moving, footprint, volume_map, mapped, keys, *,
                        plate_ids, creep_match, budget):
        definition = native.descriptor()
        radial = definition['rheology']['family'] == 'radial-3d-creep-plastic'
        binding = volume_map._bind_native(native, mapped)
        rows = mapped['cell_sources']
        source_plates = (() if self._registry is None else self._registry.initial_source_plate_ids)
        patch_ids = tuple(sorted({p for p, _ in keys}))
        patches = {p.patch_id: p for p in U.required(sphere.material).patches if p.patch_id in patch_ids}
        field, heat = dict(moving._physical_columns), dict(moving._patch_heat)
        mat, reference = native._material, Fraction(moving.enthalpy_reference_k)
        rho, cp = Fraction(mat.density_kg_m3), Fraction(mat.heat_capacity_j_kg_k)
        source, geometry, memory = {}, {}, {}
        temperature = {} if self._birth_temperatures is None else self._birth_temperatures
        source_geometry = {(row['patch_id'], row['sublayer']): row for row in mapped['source_layers']}
        additional_geometry = []
        component_index = {key: i for i, key in enumerate(keys)}
        for patch_id in patch_ids:
            patch, record = patches[patch_id], moving.cohort(patches[patch_id].cohort_id)
            heights, areal, _ = field[patch_id]
            layers = M.layer_geometry(record, heights, budget=budget)
            if (patch_id, 0) not in source_geometry:
                # These actual source patches contain no native cell. Their
                # entire retained cone/layer is reserved, not assigned invented
                # box intersections. The material support already owns each
                # actual patch; measured area uncertainty remains explicit.
                with U.geometry_workspace(budget):
                    area = tuple(q*Fraction(sphere.network.sphere.radius_m)**2
                                 for q in U.area_interval_sr(patch.cells))
                for j, shell in enumerate(layers):
                    bounds = tuple(q*shell.volume_per_area_m for q in area)
                    item = dict(patch_id=patch_id, sublayer=j, radial_layer=shell.record(),
                        retained_area_enclosure_m2=[_exact(q) for q in area],
                        booked_area_m2=_exact(patch.stock[0]), booked_area_allowance_m2=patch.area_allowance_m2,
                        geometry_volume_enclosure_m3=[_exact(q) for q in bounds],
                        ideal_box_volume_m3=_exact(Fraction(0)),
                        remainder_geometry=dict(operation='source radial cone layer minus disjoint native cells',
                            source_patch_id=patch_id, source_layer_id=shell.layer_id, excluded_cell_indices=[]),
                        remainder_volume_enclosure_m3=[_exact(q) for q in bounds])
                    source_geometry[patch_id, j] = item
                    additional_geometry.append(item)
            phase_weights = M.phase_volume_per_area(record, heights, budget=budget)
            for j, (layer, shell) in enumerate(zip(record.sublayers, layers)):
                key = patch_id, j
                phase = sphere.material.phases.index(layer.phase)
                factor = shell.volume_per_area_m
                share = factor/phase_weights[layer.phase]
                mass = patch.stock[1+phase]*share
                volume = patch.stock[1+len(sphere.material.phases)+phase]*share
                relative = heat[patch_id][j]
                source[key] = (volume, mass, relative, relative+mass*cp*reference,
                               mass*Fraction(record.kappa[j]))
                geometry[key] = shell
                # The retained state is an explicit layer FV-constant caloric
                # field. No original unresolved linear radial profile is used
                # as a scalar box average.
                temperature[key] = reference+areal[j]/(rho*cp*factor)
                memory[key] = Fraction(record.kappa[j])
        shape = native.cells
        masses = np.zeros((len(native._composition), *shape)); enthalpy = np.zeros(shape); kappa = np.zeros(shape)
        ideal = {key: [Fraction(0)]*5 for key in source}
        projected = {key: [Fraction(0)]*5 for key in source}
        spacing = [Fraction(*map(int, q)) for q in mapped['embedding']['spacing_m']]
        cell_volume = math.prod(spacing)
        for flat, row in enumerate(rows):
            key = row['patch_id'], row['sublayer']; component = component_index[key]
            cell = np.unravel_index(flat, shape)
            exact_mass = rho*cell_volume
            exact_relative = exact_mass*cp*(temperature[key]-reference)
            exact = (cell_volume, exact_mass, exact_relative,
                     exact_relative+exact_mass*cp*reference, exact_mass*memory[key])
            stored_mass = native._mass
            stored_heat = float(temperature[key])*(native._mass*mat.heat_capacity_j_kg_k)
            stored_kappa = float(memory[key])*native._mass
            if (not all(math.isfinite(v) for v in (stored_mass, stored_heat, stored_kappa)) or
                    stored_mass <= 0 or stored_heat <= 0 or (memory[key] != 0 and stored_kappa == 0)):
                raise RegionalOwnerRefused('native field projection overflows or erases a physical inventory')
            represented = (Fraction(native._volume), Fraction(stored_mass),
                Fraction(stored_heat)-Fraction(stored_mass)*cp*reference,
                Fraction(stored_heat), Fraction(stored_kappa))
            for j in range(5):
                ideal[key][j] += exact[j]
                projected[key][j] += represented[j]
            masses[(component, *cell)] = stored_mass
            enthalpy[cell], kappa[cell] = stored_heat, stored_kappa
        names = ('volume_m3', 'mass_kg', 'relative_heat_j', 'absolute_heat_j', 'source_kappa_mass_kg')
        residuals, remainders, accounts = [], [], []
        for key in sorted(source):
            outside = [a-b for a, b in zip(source[key], ideal[key])]
            if any(outside[j] < 0 for j in (0, 1, 3, 4)):
                raise RegionalOwnerRefused('actual source inventory cannot fund the ideal contained cells and positive remainder')
            component = component_index.get(key)
            residual = [a-b for a, b in zip(ideal[key], projected[key])]
            common = dict(patch_id=key[0], sublayer=key[1], component=component)
            remainders.append(dict(**common, geometry=source_geometry[key]['remainder_geometry'],
                geometry_volume_enclosure_m3=source_geometry[key]['remainder_volume_enclosure_m3'],
                stocks={name: _exact(q) for name, q in zip(names, outside)},
                physical_temperature_k=_exact(temperature[key]), source_kappa=_exact(memory[key])))
            residuals.append(dict(**common, **{name: _exact(q) for name, q in zip(names, residual)}))
            accounts.append(dict(**common, source={name: _exact(q) for name, q in zip(names, source[key])},
                ideal_debit={name: _exact(q) for name, q in zip(names, ideal[key])},
                native_projection={name: _exact(q) for name, q in zip(names, projected[key])}))
        layout = dict(schema='atlas.regional-owner-layout.v1', region_id=footprint.region_id,
            cells=list(native.cells), lengths_m=list(native.lengths_m), plate_ids=list(plate_ids),
            components=[dict(patch_id=p, sublayer=j, plate_id=sphere.network.face_plate(patches[p].face_id)) for p, j in keys],
            native_plan_id=native.plan_id, transfer_id=volume_map.volume_map_id)
        if self._registry is not None:
            layout.update(schema='atlas.regional-owner-layout.v2',
                          components=self._registry.layout_components(), component_registry=self._registry.record())
            if source_plates:
                layout['initial_source_plate_ids'] = list(source_plates)
        reservation = dict(schema='atlas.regional-source-reservation.v2', source=_source_binding(sphere, moving),
            patch_ids=list(patch_ids), region_id=footprint.region_id,
            status='native cells and explicit outside-box shell remainder owned here; full source columns dormant')
        base: dict[str, Any] = dict(schema='atlas.regional-owner-plan.v3', layout=layout,
            transfer=dict(source=mapped['request']['map_source'], volume_map_id=volume_map.volume_map_id),
            volume_map=mapped, physical_geometry_binding=binding,
            extract=B.extract(sphere, footprint).record(), creep_match=creep_match, reservation=reservation,
            native_plan=definition, source_enthalpy_reference_k=moving.enthalpy_reference_k,
            admission_accounts=accounts, source_minus_native_projection=residuals, physical_remainder=remainders,
            accounting='source = native + physical shell-minus-box remainder + ideal-minus-native projection',
            projection_scope='numerical signed account, never rock or heating',
            geometric_scope='certified pure contained Cartesian cells; measured source area retains its declared enclosure',
            remainder_scope='dormant source fields, not an evolved or resampled exterior reservoir',
            boundary_scope='closed material walls; finite open-boundary funding and shared global clock not yet implemented')
        if self._material_quadrature:
            base['material_quadrature'] = True
        if self._registry is not None:
            base['component_registry'] = self._registry.record()
        if additional_geometry:
            base['additional_source_layers'] = additional_geometry
        if source_plates:
            reservation['initial_source_plate_ids'] = list(source_plates)
        if self._basal_side is not None:
            base['basal_side'] = self._basal_side
            base['boundary_scope'] = ('natural normal basal traction; admission only; complete-grid mechanics '
                                      'and actual carved finite basal inventories required for continuation')
        object.__setattr__(self, 'owner_id', json_sha256(content_record(base)))
        self._layout = canonical_json(layout)
        fields = dict(component_mass_kg=masses, enthalpy_j=enthalpy,
            **{'tracer:damage': np.zeros(shape), 'tracer:accumulated_strain_ii': np.zeros(shape),
               'tracer:source_kappa': kappa})
        if self._material_quadrature:
            fields['material_quadrature_m3'] = np.sum(masses, axis=0)/mat.density_kg_m3
        if radial:
            fields['tracer:radial_plastic_kappa'] = np.zeros(shape)
        state = native._state(fields, moving.time_s, self.owner_id, None)
        native._fields(state)
        self.native_state = state

    def layout(self):
        return json.loads(self._layout)

    def close(self):
        if self._guard is not None:
            self._guard.__exit__(None, None, None)
            self._guard = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
