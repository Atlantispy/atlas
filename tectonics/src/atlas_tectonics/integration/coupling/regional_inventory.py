"""Named components and finite boundary stocks of a regional box.

Holds the registry that keeps each source's material separate, the finite
stocks that ridges supply and trenches receive, and the reservoir record.
SPDX-License-Identifier: AGPL-3.0-only
"""
from dataclasses import dataclass, field
from fractions import Fraction as Q
import hashlib
import json

import numpy as np

from atlas_tectonics._exact_runtime import selected
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration import material as M
from atlas_tectonics.integration.resources import _retain_result, select_budget
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.resources import canonical_json
from atlas_tectonics.integration.reuse import content_record
from atlas_tectonics.integration.geometry.volume import _encoded as _encoded


class InventoryRefused(TectonicsError):
    """Unfunded, overlapping, stale or exhausted regional boundary inventory."""


def _q(value, rational=Q):
    try:
        return rational(*(int(v, 16) if v.startswith(('0x', '-0x')) else int(v) for v in value))
    except (ValueError, ZeroDivisionError) as exc:
        raise InventoryRefused('invalid exact inventory rational') from exc


_lib = selected.library()
_MPQ = None if _lib is None else _lib.mpq


def _width(value):
    """Input widths without serialising/parsing caller-owned values first."""
    kind = type(value)
    if kind is str:
        return 64+len(value)*4
    # Saved rows are mostly text: measure it in place instead of calling once per string.
    if kind is dict:
        total = 128
        for k, v in value.items():
            total += 64+len(k)*4 if type(k) is str else _width(k)
            total += 64+len(v)*4 if type(v) is str else _width(v)
        return total
    if isinstance(value, (list, tuple)):          # also named tuples, such as contact_score.Term
        total = 64
        for v in value:
            total += 64+len(v)*4 if type(v) is str else _width(v)
        return total
    if kind is Q or (_MPQ is not None and kind is _MPQ):
        return 64+(abs(value.numerator).bit_length()+value.denominator.bit_length()+7)//8
    if kind is np.ndarray:
        return 128+value.nbytes
    return 64


def _project(q):
    try:
        value = float(q)
    except OverflowError as exc:
        raise InventoryRefused('inventory projection overflows') from exc
    return value


def _total(array):
    return sum((Q(float(v)) for v in np.asarray(array).flat), Q(0))


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class ComponentRegistry:
    """Fixed native component order, including explicitly absent finite supplies.

    The registry declares identity and constitutive compatibility, never stocks.
    Supply mass, heat and history must be funded by a separate finite inventory.
    Initial patch/layer components remain an unchanged sorted prefix.
    """
    _record: bytes = field(repr=False)
    _budget: object = field(repr=False, compare=False)

    def __init__(self, rows, *, budget, max_components=16, initial_source_plate_ids=()):
        if (type(max_components) is not int or max_components < 1 or
                type(budget) is not WorkBudget or type(rows) not in (tuple, list) or
                not 1 <= len(rows) <= max_components):
            raise InventoryRefused('explicit component capacity within transport admission and shared budget required')
        with budget.reserve(65536+4*_width(rows), category='regional-component-registry'):
            given, sources, supplies, _ = [], set(), set(), False
            for row in rows:
                lineage = row['lineage']
                initial = lineage['kind'] == 'initial-patch-layer'
                key = 'patch_id' if initial else 'supply_id'
                if initial:
                    sources.add((lineage[key], lineage['sublayer']))
                else:
                    identity = (lineage[key], lineage['sublayer'])
                    supplies.add(identity)
                try:
                    plain = json.loads(canonical_json(row))
                except (TypeError, ValueError) as exc:
                    raise InventoryRefused('component profile must be finite canonical data') from exc
                given.append(dict(component_id=hashlib.sha256(canonical_json(plain)).hexdigest(), **plain))
            record = dict(schema='atlas.regional-component-registry.v1', rows=given)
            if max_components != 16:
                record['max_components'] = max_components
            if initial_source_plate_ids:
                record['initial_source_plate_ids'] = list(initial_source_plate_ids)
            encoded = canonical_json(record)
            object.__setattr__(self, '_record', encoded)
            object.__setattr__(self, '_budget', budget)
            _retain_result(self, 8192+len(encoded), budget, 'regional-component-registry-retained')

    @property
    def registry_id(self):
        return hashlib.sha256(self._record).hexdigest()

    def record(self):
        return dict(registry_id=self.registry_id, **json.loads(self._record))

    @property
    def rows(self):
        return tuple(json.loads(self._record)['rows'])

    @property
    def source_keys(self):
        return tuple((r['lineage']['patch_id'], r['lineage']['sublayer']) for r in self.rows
                     if r['lineage']['kind'] == 'initial-patch-layer')

    @property
    def max_components(self):
        return json.loads(self._record).get('max_components', 16)

    @property
    def initial_source_plate_ids(self):
        return tuple(json.loads(self._record).get('initial_source_plate_ids', ()))

    def field_names(self, tracers):
        names = tuple(tracers)
        return tuple('component_mass_kg:'+str(i) for i in range(len(self.rows)))+('enthalpy_j',)+tuple(sorted(names))

    def layout_components(self):
        return [dict(component_id=r['component_id'], plate_id=r['plate_id'], lineage=r['lineage']) for r in self.rows]

    @staticmethod
    def native_profile(native):
        """Only radial source geometry is excluded; no constitutive term is dropped."""
        d = native.descriptor()
        r = d['rheology']
        if r['family'] == 'radial-3d-creep-plastic':
            r = {k: v for k, v in r.items() if k not in ('source', 'source_id')}
        return dict(material=d['material'], rheology=r)

    def validate_native(self, native, *, source_id=None):
        self.native_profile(native)

    @classmethod
    def from_record(cls, record, *, budget):
        with budget.reserve(65536+4*_width(record), category='regional-component-registry-restore'):
            rows = []
            for row in record['rows']:
                rows.append({k: v for k, v in row.items() if k != 'component_id'})
            result = cls(rows, budget=budget, max_components=record.get('max_components', 16),
                         initial_source_plate_ids=tuple(record.get('initial_source_plate_ids', ())))
            return result


def birth_source_id(supply, column):
    """Identity of actual author-supplied birth physics, not an old patch alias."""
    return hashlib.sha256(canonical_json(content_record(dict(supply=supply.record(), birth_column=column.record())))).hexdigest()


def finite_birth_stocks(registry, supply, column, *, native, sphere, finite_area_m2,
                        enthalpy_reference_k, budget):
    """Author one finite shell supply; never infer or replenish a mantle stock.

    Physical stocks use exact ideal shell volume and declared caloric fields.
    The independently booked Supply projection is a separate signed account.
    That numerical account is not transported, heated, or re-created each step.
    """
    boundary = sphere.network.boundary(supply.boundary_id)
    context = dict(sphere_state_id=sphere.state_id, network_id=sphere.network.network_id,
        reference_radius_m=sphere.network.sphere.radius_m, boundary_id=boundary.boundary_id,
        boundary_kind=boundary.kind,
        plate_id=boundary.left_plate_id if supply.side == 'left' else boundary.right_plate_id)
    return _finite_birth_stocks(registry, supply, column, native=native, source_context=context,
        finite_area_m2=finite_area_m2, enthalpy_reference_k=enthalpy_reference_k, budget=budget)


def _finite_birth_stocks(registry, supply, column, *, native, source_context, finite_area_m2,
                         enthalpy_reference_k, budget):
    plate = source_context['plate_id']
    source_id = birth_source_id(supply, column)
    rows = registry.rows
    selected = [(i, row) for i, row in enumerate(rows)
                if row['lineage']['kind'] == 'finite-supply' and row['lineage']['supply_id'] == supply.source]
    # Each layer's stock names every component twice, so that part grows with layers times components.
    with budget.reserve(131072+8*(_width(registry.record())+_width(column.record())+_width(finite_area_m2))
                        +512*len(selected)*len(rows),
                        category='regional-finite-birth-admission'):
        shells = M.layer_geometry(column, budget=budget)
        weights = tuple(g.volume_per_area_m for g in shells)
        relative = M.declared_areal_heat(column, enthalpy_reference_k, budget=budget)
        booked_relative = tuple(Q(float(v)) for v in relative)
        if (supply.enthalpy_per_area_j_m2 is None or
                supply.enthalpy_per_area_j_m2 != float(sum(booked_relative, Q(0)))):
            raise InventoryRefused('finite birth heat must declare the existing per-layer caloric projection exactly')
        # The scalar Supply can round the sum of per-layer booked heat once.
        # Keep that column-only numerical remainder ONCE, on the first row's
        # account, without changing any physical layer temperature or energy.
        column_roundoff = Q(supply.enthalpy_per_area_j_m2)-sum(booked_relative, Q(0))
        phases = {s.phase for s in column.sublayers}
        phase_volume = {p: sum((w for s, w in zip(column.sublayers, weights) if s.phase == p), Q(0)) for p in phases}
        declared_mass, declared_volume = dict(supply.mass_per_area_kg_m2), dict(supply.thickness_m)
        tracers = ('tracer:accumulated_strain_ii', 'tracer:damage', 'tracer:source_kappa')
        if native._rheology_family == 'radial-3d-creep-plastic':
            tracers += ('tracer:radial_plastic_kappa',)
        names = registry.field_names(tracers)
        material = native.descriptor()['material']
        result = []
        for j, ((component, registered), layer, weight, heat) in enumerate(zip(selected, column.sublayers, weights, relative)):
            area, rho, cp, reference = finite_area_m2, Q(layer.reference_density_kg_m3), Q(layer.heat_capacity_j_kg_k), Q(enthalpy_reference_k)
            volume, mass = area*weight, area*weight*rho
            absolute = area*heat+mass*cp*reference
            temperature = absolute/(mass*cp)
            if not Q(material['temperature_range_k'][0]) <= temperature <= Q(material['temperature_range_k'][1]):
                raise InventoryRefused('finite birth actual FV temperature exceeds the declared native material range')
            density_anomaly = (-rho*Q(material['expansion_per_k'])*(temperature-Q(material['reference_temperature_k']))
                +Q(material['composition_density_contrast_kg_m3'])*Q(registered['composition_value']))
            if abs(density_anomaly) > rho*Q(material['max_relative_density_anomaly']):
                raise InventoryRefused('finite birth exceeds the existing Boussinesq density envelope')
            fraction = weight/phase_volume[layer.phase]
            declared_v = area*Q(declared_volume[layer.phase])*fraction
            declared_m = area*Q(declared_mass[layer.phase])*fraction
            declared_relative = area*(booked_relative[j]+(column_roundoff if j == 0 else Q(0)))
            declared_absolute = declared_relative+declared_m*cp*reference
            fields = dict.fromkeys(names, Q(0)); fields['component_mass_kg:'+str(component)] = mass
            fields['enthalpy_j'] = absolute
            projection = dict.fromkeys(names, Q(0))
            projection['component_mass_kg:'+str(component)] = declared_m-mass
            projection['enthalpy_j'] = declared_absolute-absolute
            lineage = dict(kind='declared-finite-shell-birth', component_id=registered['component_id'],
                source_id=source_id, supply_id=supply.source, sublayer=j, plate_id=plate,
                source_context=source_context, reference_radius_m=column.reference_radius_m,
                finite_area_m2=_encoded(area), enthalpy_reference_k=enthalpy_reference_k,
                supply=supply.record(), birth_column=column.record(),
                physical_temperature_k=_encoded(temperature),
                declared=dict(volume_m3=_encoded(declared_v), mass_kg=_encoded(declared_m),
                              relative_heat_j=_encoded(declared_relative), absolute_heat_j=_encoded(declared_absolute)),
                admission_projection={k: _encoded(v) for k, v in projection.items()},
                admission_volume_projection_m3=_encoded(declared_v-volume),
                account_rule='declared source = physical finite stock + separate once-only admission projection',
                scalar_heat_roundoff_owner=(j == 0))
            ident = hashlib.sha256(canonical_json(dict(source=supply.source, sublayer=j))).hexdigest()
            result.append(dict(stock_id=ident, kind='source', lineage=lineage,
                               volume_m3=_encoded(volume), exact={k: _encoded(v) for k, v in fields.items()}))
        return result


def _finite_export_rows(sink, context, names):
    source_id = hashlib.sha256(canonical_json(content_record(dict(sink=sink.record(), source_context=context)))).hexdigest()
    result = []
    for destination, fraction, stock in sink.destinations:
        lineage = dict(kind='declared-finite-trench-export', source_id=source_id,
            source_context=context, sink=sink.record(), destination=destination,
            destination_fraction=_encoded(Q(fraction)), declared_stock_node=stock)
        identity = hashlib.sha256(canonical_json(content_record(dict(source_id=source_id, destination=destination, stock=stock)))).hexdigest()
        result.append(dict(stock_id=identity, kind='sink', lineage=lineage,
            volume_m3=_encoded(Q(0)), exact={k: _encoded(Q(0)) for k in names}))
    return result


def finite_export_stocks(registry, sink, *, native, sphere, funding, budget):
    """Declare empty carried receivers from an actual trench Sink partition.

    A destination's original stock-node flag is preserved, not converted into a
    W08 stock or a physical thermal cell. Only real certified exports can fill it.
    """
    funding.descriptor()
    boundary = sphere.network.boundary(sink.boundary_id)
    context = dict(sphere_state_id=sphere.state_id, network_id=sphere.network.network_id,
        reference_radius_m=sphere.network.sphere.radius_m, boundary_id=boundary.boundary_id,
        boundary_kind=boundary.kind, subducting_side=boundary.subducting_side,
        plate_id=boundary.left_plate_id if boundary.subducting_side == 'left' else boundary.right_plate_id)
    names = registry.field_names(k for k in funding.arrays() if k.startswith('tracer:'))
    with budget.reserve(65536+16*_width(sink.record())+2048*len(names)*len(sink.destinations),
                        category='regional-finite-export-admission'):
        return _finite_export_rows(sink, context, names)


@dataclass(frozen=True, slots=True)
class HaloReservoir:
    """An adjacent slab over exactly one native FV face; depth is exact metres.

    Tangential indices follow native x,y,z order with the normal axis removed.
    No corner extension or arbitrary translated reservoir is admissible.
    """
    side: str
    face_index: tuple
    patch_id: str
    sublayer: int
    depth_m: Q

    def record(self):
        return dict(side=self.side, face_index=list(self.face_index), patch_id=self.patch_id,
                    sublayer=self.sublayer, depth_m=_encoded(self.depth_m))

    @classmethod
    def from_record(cls, row, *, budget=None):
        with select_budget(budget).reserve(65536+64*_width(row), category='regional-halo-record-restore'):
            try:
                result = cls(row['side'], tuple(row['face_index']), row['patch_id'], row['sublayer'], _q(row['depth_m']))
            except (TypeError, ValueError, ZeroDivisionError) as exc:
                raise InventoryRefused('invalid exact halo reservoir record') from exc
            return result
