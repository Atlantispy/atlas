"""Actual radial material fields consumed by isotropic full-3D rheology.

This is a same-time constitutive/mechanical adapter, not a plastic-history
transport law. Hydrostatic radial stress is never substituted for mean stress.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from fractions import Fraction
import math

import numpy as np

from atlas_tectonics.integration import _column as C
from atlas_tectonics.integration import _weakening as W
from atlas_tectonics.integration import material as M
from atlas_tectonics.integration.heat import patch_heat as H
from atlas_tectonics.integration import support as U
from . import regional_evolution as O
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.mechanics.anderson import AndersonPolicy, _propose, history_bytes
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
from atlas_tectonics.regional.execution3d import _array, _cancel
from atlas_tectonics.integration.resources import select_budget

SOURCE = 'atlas.radial-strength-source.v1'
RESPONSE = 'atlas.radial-strength-response.v1'
YIELD = 'atlas.drucker-prager-3d-middle-circumscribed.v1'
LOG_TOL = 1e-8                 # Existing regional constitutive same-state gate.
MAX_ITERATIONS = 32           # Existing regional evolution iteration ceiling.
POWER_LAW_MAX_ITERATIONS = 96
POWER_LAW_ANDERSON = AndersonPolicy(coefficient_l1_limit=40.0)
FAMILY = 'radial-3d-creep-plastic'
PLASTIC_HISTORY = 'radial_plastic_kappa'


class RadialStrengthRefused(TectonicsError):
    pass


def _name(value, label):
    if type(value) is not str or not value.strip() or len(value) > 1024:
        raise RadialStrengthRefused(label+' requires a bounded explicit name')
    return value


@dataclass(frozen=True, slots=True)
class CreepLaw:
    """The I01 creep mechanisms of one creep_law_id: one to four (a, n, energy, volume, grain exponent) records, a
    already in SI invariant convention (no second conversion; I01_COLUMN)."""
    mechanisms: tuple
    source: str

    def __post_init__(self):
        clean = []
        for item in self.mechanisms:
            clean.append(tuple(sorted((k, float(v)) for k, v in item.items())))
        object.__setattr__(self, 'mechanisms', tuple(clean))

    def dicts(self):
        return [dict(item) for item in self.mechanisms]

    def record(self):
        return dict(mechanisms=self.dicts(), source=self.source)


@dataclass(frozen=True, slots=True)
class RadialPlasticity3D:
    """Explicit 3D input convention, not converted/calibrated 2D parameters.

    ``plastic_viscosity_pa_s=None`` explicitly disables the plastic element.
    The interval is on Atlas raw engineering plastic kappa, not total strain.
    """
    cohesion_pa: float
    friction_rad: float
    plastic_viscosity_pa_s: float | None
    grain_m: float
    weakening_interval: tuple[float, float]
    cohesion_factor: float
    friction_factor: float
    provenance: str

    def __post_init__(self):
        for key in ('cohesion_pa', 'friction_rad', 'grain_m'):
            object.__setattr__(self, key, C.number(getattr(self, key), key,
                positive=key == 'grain_m', nonnegative=key != 'grain_m'))
        if self.plastic_viscosity_pa_s is not None:
            object.__setattr__(self, 'plastic_viscosity_pa_s', C.number(
                self.plastic_viscosity_pa_s, 'plastic viscosity', positive=True))
        law = W.WeakeningLaw(*self.weakening_interval, self.cohesion_factor, self.friction_factor)
        object.__setattr__(self, 'weakening_interval', (law.start, law.end))
        object.__setattr__(self, 'cohesion_factor', law.cohesion_factor)
        object.__setattr__(self, 'friction_factor', law.friction_factor)
        _name(self.provenance, '3D material provenance')

    def record(self):
        return dict(yield_convention=YIELD, **asdict(self))


@dataclass(frozen=True, eq=False, slots=True, init=False)
class RadialStrengthSource:
    _snapshot: RegionalMechanicalSnapshot
    _materials: tuple
    _creep: tuple
    _map: O.RegionalVolumeMap

    @property
    def source_id(self):
        return self._snapshot.result_id

    def descriptor(self):
        return self._snapshot.descriptor()

    def array(self, name):
        return self._snapshot.array(name)

    @property
    def array_names(self):
        return self._snapshot.array_names

    def bind(self, native):
        # Issuing and refreshing the source preserve this immutable map's source binding.
        return self._map.native_binding(native)


def radial_strength_source(moving, sphere, volume_map, *, materials, creep_laws,
                           provenance, budget=None):
    """Admit actual pure-cell source patches; never a face/piece-mean profile.

    The exact contained-cell map establishes positions. Temperature is the
    retained layer's physical FV value; radial depth varies at actual Gauss
    positions. No source geometry is flattened or stock invented here.
    """
    _name(provenance, 'constitutive source provenance')
    data = volume_map.record()
    cells = tuple(data['request']['cells']); n = math.prod(cells)
    resource = select_budget(budget)
    # Fields, geometry/ownership records and snapshot copies; exact physical
    # source arithmetic has a separate actual-width reservation below.
    with resource.reserve(65536+32768*n+8*len(volume_map._record), category='radial-strength-source'):
        patches = {p.patch_id: p for p in U.required(sphere.material).patches}
        fields, heat = dict(moving._physical_columns), dict(moving._patch_heat)
        selected = {row['patch_id'] for row in data['cell_sources']}
        column_data = {}
        for patch_id in selected:
            patch = patches[patch_id]; record = moving.cohort(patch.cohort_id)
            field = fields[patch_id]
            with resource.reserve(H.field_workspace({patch_id: field}), category='radial-strength-column'):
                if any(abs(q-patch.stock[0]*u) > b for q, u, b in zip(heat[patch_id], field[1], field[2])):
                    raise RadialStrengthRefused('retained physical source exceeds its caloric account allowance')
                geometry = M.layer_geometry(record, field[0], budget=resource)
                temperature = H.field_temperature(record, field, moving.enthalpy_reference_k, budget=resource)
                column_data[patch_id] = (record, geometry, temperature)
        keys, laws, creep, temperatures, history, pores, geometries, thermal = [], [], [], [], [], [], [], []
        for row in data['cell_sources']:
            record, geometry, temperature = column_data[row['patch_id']]
            j = row['sublayer']; layer = record.sublayers[j]
            keys.append(dict(row, material_id=layer.material_id, creep_law_id=layer.creep_law_id))
            laws.append(materials[layer.material_id]); creep.append(creep_laws[layer.creep_law_id])
            temperatures.append(temperature[j]); history.append(record.kappa[j]); pores.append(layer.pore_pressure_pa)
            geometries.append(geometry[j].record())
            thermal.append({k: getattr(layer, k) for k in ('reference_density_kg_m3', 'heat_capacity_j_kg_k',
                'conductivity_w_m_k', 'alpha_per_k', 'radiogenic_w_m3')})
        nodes, weights = np.polynomial.legendre.leggauss(3)
        ijk = np.indices(cells).reshape(3, -1).T
        ref = np.indices((3, 3, 3)).reshape(3, -1).T
        lengths = np.asarray(data['request']['lengths_m'])
        local = (ijk[:, None, :]+(nodes[ref][None, :, :]+1)/2)*(lengths/np.asarray(cells))
        embedded = data['embedding']
        basis = np.asarray([[float(Fraction(*map(int, q))) for q in row] for row in embedded['basis']])
        origin = np.asarray([float(Fraction(*map(int, q))) for q in embedded['origin_global_m']])
        positions = local@basis.T+origin
        radius = np.linalg.norm(positions, axis=-1)
        depth = sphere.network.sphere.radius_m-radius
        arrays = dict(temperature_k=np.repeat(np.asarray(temperatures)[:, None], 27, axis=1),
            plastic_kappa=np.repeat(np.asarray(history)[:, None], 27, axis=1),
            pore_pressure_pa=np.repeat(np.asarray(pores)[:, None], 27, axis=1),
            depth_m=depth, radius_m=radius, position_m=positions, local_position_m=local,
            quadrature_volume_m3=np.broadcast_to(np.prod(lengths/np.asarray(cells))*
                np.prod(weights[ref], axis=1)/8, (n, 27)))
        described = dict(schema=SOURCE, source=data['source'], volume_map_id=volume_map.volume_map_id,
            cells=list(cells), lengths_m=lengths.tolist(), frame_id=embedded['frame']['frame_id'],
            time_s=sphere.time_s, epoch_id=sphere.network.epoch_id, ownership=keys,
            layer_geometry=geometries, thermophysical=thermal,
            materials={k: v.record() for k, v in sorted(materials.items())},
            creep_laws={k: v.record() for k, v in sorted(creep_laws.items())}, provenance=provenance,
            temperature='actual retained source-layer FV temperature, no spatial averaging',
            history='source raw engineering plastic kappa; not total accumulated strain',
            pressure='actual full-stress mean supplied by the mechanics owner; no hydrostatic substitution',
            time_advanced=False)
        obj = object.__new__(RadialStrengthSource)
        for key, value in (('_snapshot', RegionalMechanicalSnapshot(described, arrays)),
                           ('_materials', tuple(laws)), ('_creep', tuple(creep)), ('_map', volume_map)):
            object.__setattr__(obj, key, value)
        return obj


def evaluate_radial_strength(source, strain_rate_s_1, physical_mean_pressure_pa, *, budget=None, cancel=None):
    """Isotropic 3D SI point response at actual pressure; no work is booked.

    The deviatoric symmetric tensor is objective. Any numerical volumetric
    rate is reported separately, not counted as plastic strain or heat.
    """
    n = len(source._materials)
    with select_budget(budget).reserve(65536+16384*n, category='radial-strength-evaluate'):
        fields = _evaluate_fields(source, strain_rate_s_1, physical_mean_pressure_pa, cancel=cancel)
        return RegionalMechanicalSnapshot(_response_descriptor(source), fields)


def _evaluate_fields(source, strain_rate_s_1, physical_mean_pressure_pa, *, trace=None, cancel=None):
    shape = (len(source._materials), 27)
    strain = _array(strain_rate_s_1, shape+(3, 3))
    pressure = _array(physical_mean_pressure_pa, shape, scalar_ok=True)
    if trace is None:
        trace = np.trace(strain, axis1=-2, axis2=-1)
    dev = strain-trace[..., None, None]*np.eye(3)/3
    rate = np.sqrt(.5*np.sum(dev*dev, axis=(-2, -1)))
    temperature, kappa, pore = (source.array(k) for k in ('temperature_k', 'plastic_kappa', 'pore_pressure_pa'))
    fields = {k: np.zeros(shape) for k in ('viscosity_pa_s', 'stress_ii_pa', 'yield_stress_pa',
        'creep_rate_ii_s_1', 'plastic_rate_ii_s_1', 'creep_power_w_m3', 'plastic_power_w_m3',
        'plastic_kappa_rate_s_1', 'constitutive_rate_relative_residual')}
    stress = np.zeros(shape+(3, 3))
    last_material = last_creep = None
    for cell, (material, creep) in enumerate(zip(source._materials, source._creep, strict=False)):
        if creep is not last_creep:
            mechanisms = tuple(C.Creep(**row) for row in creep.dicts())
            exponents = tuple(m.n for m in mechanisms)
            last_creep = creep
        if material is not last_material:
            weakening = W.WeakeningLaw(*material.weakening_interval, material.cohesion_factor,
                                       material.friction_factor)
            log_grain = math.log(material.grain_m)
            last_material = material
        for q in range(27):
            _cancel(cancel)
            t, p, e = float(temperature[cell, q]), float(pressure[cell, q]), float(rate[cell, q])
            lc, lf = weakening.factors(float(kappa[cell, q]))
            cohesion, phi = material.cohesion_pa*lc, material.friction_rad*lf
            y = 6*(cohesion*math.cos(phi)+max(p-float(pore[cell, q]), 0.)*math.sin(phi))/(
                math.sqrt(3)*(3+math.sin(phi)))
            coefficients = tuple(C.number(math.log(m.a)-m.grain_exponent*log_grain
                -(m.energy_j_mol+p*m.volume_m3_mol)/(C.R*t), 'creep coefficient') for m in mechanisms)
            law = C.LocalLaw(coefficients, exponents, y, material.plastic_viscosity_pa_s)
            reply = law.solve(e, cancel=cancel)
            s, ep, ec = reply['stress_pa'], reply['plastic_rate_s'], math.fsum(reply['creep_rates_s'])
            if e:
                eta = s/(2*e)
                stress[cell, q] = (s/e)*dev[cell, q]
            else:
                # Exact zero-rate tangent: superlinear mechanisms have zero
                # fluidity. No arbitrary minimum strain rate or viscosity cap.
                linear = [c for c, m in zip(coefficients, mechanisms) if m.n == 1.]
                if y == 0 and material.plastic_viscosity_pa_s is not None:
                    linear.append(-math.log(2*material.plastic_viscosity_pa_s))
                logfluid = float(np.logaddexp.reduce(linear))
                eta = math.exp(-math.log(2)-logfluid)
            if not math.isfinite(eta) or eta <= 0:
                raise RadialStrengthRefused('constitutive viscosity is not finite positive; no clipping')
            for key, value in dict(viscosity_pa_s=eta, stress_ii_pa=s, yield_stress_pa=y,
                    creep_rate_ii_s_1=ec, plastic_rate_ii_s_1=ep, creep_power_w_m3=2*s*ec,
                    plastic_power_w_m3=2*s*ep, plastic_kappa_rate_s_1=2*ep,
                    constitutive_rate_relative_residual=reply['rate_residual']).items():
                fields[key][cell, q] = value
    fields.update(strain_rate_ii_s_1=rate, volumetric_rate_s_1=trace,
        deviatoric_stress_pa=stress, physical_mean_pressure_pa=pressure,
        dissipation_w_m3=np.einsum('...ij,...ij->...', stress, dev))
    if any(not np.isfinite(v).all() for v in fields.values()):
        raise RadialStrengthRefused('constitutive response is outside finite binary64 support')
    return fields


def _response_descriptor(source):
    return dict(schema=RESPONSE, source_id=source.source_id,
            yield_convention=YIELD, pressure='actual mean stress, not radial hydrostatic pressure',
            history_rate='2*plastic invariant rate only; source history unchanged',
            heat='creep plus plastic partition of one deviatoric dissipation; no exterior work',
            time_advanced=False)


def native_descriptor(source):
    """A transported shared cell admits one actual law, never a mixture rule."""
    material, creep = source._materials[0].record(), source._creep[0].record()
    if (any(m.record() != material for m in source._materials) or
            any(c.record() != creep for c in source._creep) or
            np.any(source.array('pore_pressure_pa') != source.array('pore_pressure_pa')[0, 0])):
        raise RadialStrengthRefused('transported shared cells require identical material/creep/pore laws; no averaging')
    return dict(method='atlas.radial-3d-creep-plastic.v1', family=FAMILY, source_id=source.source_id,
        source=source.descriptor(), material=material, creep_law=creep,
        pore_pressure_pa=float(source.array('pore_pressure_pa')[0, 0]),
        history='(source_kappa + radial_plastic_kappa)/cell mass; engineering plastic only',
        pressure='full solved mean; full physical gravity and boundary traction; no hydrostatic subtraction')


def refresh_radial_strength(source, state, native_plan, *, budget=None):
    """Read actual owned current enthalpy and separate plastic tracers.

    The owning evolution plan already binds the source. The owner checks chain order.
    """
    n = len(source._materials)
    with select_budget(budget).reserve(65536+16384*n, category='radial-strength-refresh'):
        _, _, mass, temperature, _, _, _, histories = native_plan._fields(state)
        kappa = (histories['source_kappa']+histories[PLASTIC_HISTORY])/mass
        fields = {k: source.array(k) for k in source.array_names}
        fields['temperature_k'] = np.repeat(temperature.reshape(n, 1), 27, axis=1)
        fields['plastic_kappa'] = np.repeat(kappa.reshape(n, 1), 27, axis=1)
        fields['component_mass_kg'] = state.array('component_mass_kg')
        record = dict(source.descriptor(), initial_source_id=source.source_id,
            native_state_id=state.result_id, native_plan_id=native_plan.plan_id,
            time_s=state.descriptor()['time_s'],
            temperature='actual current native enthalpy/(mass*cp); shared-cell FV temperature',
            history='actual current (source_kappa+radial_plastic_kappa)/mass; never accumulated_strain_ii',
            ownership_scope='initial source labels identify components; current component masses own positions')
        result = object.__new__(RadialStrengthSource)
        for key, value in (('_snapshot', RegionalMechanicalSnapshot(record, fields)),
                           ('_materials', source._materials), ('_creep', source._creep), ('_map', source._map)):
            object.__setattr__(result, key, value)
        return result


@dataclass(frozen=True, slots=True)
class RadialStrengthResult:
    mechanics: RegionalMechanicalSnapshot
    constitutive: RegionalMechanicalSnapshot
    iterations: int
    constitutive_log_residual: float
    rescue: dict | None = None


def _iteration_policy(source) -> tuple[int, bool]:
    if any(m.plastic_viscosity_pa_s is not None for m in source._materials):
        return MAX_ITERATIONS, True
    if any(k == 'n' and v != 1.0
           for creep in source._creep for item in creep.mechanisms for k, v in item):
        return POWER_LAW_MAX_ITERATIONS, False
    return MAX_ITERATIONS, False


def max_iterations_for(source) -> int:
    return _iteration_policy(source)[0]


def _solve_attempt(plan, source, meta, body_force_n_m3, velocity_m_s, traction_pa, *,
        request, coupling, cancel, max_iters, accelerate, plain_exhausted=0) -> RadialStrengthResult | None:
    current = plan
    policy = POWER_LAW_ANDERSON
    try:
        n = len(source._materials)
        with ExitStack() as stack:
            stack.enter_context(plan._resource.reserve(
                65536+32768*n, category='radial-strength-mechanics'))
            if accelerate:
                stack.enter_context(plan._resource.reserve(
                    history_bytes(plan._eta.size, policy), category='anderson-history'))
                images, errors = [], []
                best_diff, last_was_anderson = math.inf, False
            for iteration in range(1, max_iters+1):
                if coupling is None:
                    solved = current.solve(body_force_n_m3, velocity_m_s, traction_pa, **request)
                else:
                    solved = current.solve_force_coupled(body_force_n_m3, velocity_m_s, traction_pa,
                        coupling['boundary_modes_m'], coupling['external_generalized_force_j'],
                        coupling['external_resistance_j_s'], coupling_source=coupling['source'],
                        pressure_reference_id=coupling['pressure_reference_id'],
                        **({} if 'natural_traction_binding' not in coupling else
                           {'natural_traction_binding': coupling['natural_traction_binding']}), **request)
                grad = solved.array('velocity_gradient_s_inv')
                strain = (grad+grad.swapaxes(-1, -2))/2
                del grad
                # Q1 pressure at precisely the mechanical Gauss points. Native
                # 2*eta*D includes a numerical trace; subtract it from p to get
                # -tr(sigma)/3, preserving the identical full stress tensor.
                if 'physical_pressure_q_pa' in solved.array_names:
                    pressure = solved.array('physical_pressure_q_pa').copy()
                else:
                    nodal = solved.array('physical_pressure_pa')
                    pressure = np.einsum('qa,ea->eq', current._mesh._shape_p,
                                         nodal[current._mesh.pressure_cells])
                    del nodal
                trace = np.trace(strain, axis1=-2, axis2=-1)
                pressure -= (2/3)*current._eta*trace
                with plan._resource.reserve(65536+16384*n, category='radial-strength-evaluate'):
                    fields = _evaluate_fields(source, strain, pressure, trace=trace, cancel=cancel)
                    eta = fields['viscosity_pa_s']
                    log_new = np.log(eta)
                    residual = log_new-np.log(current._eta)
                    difference = float(np.max(np.abs(residual)))
                    if difference <= LOG_TOL:
                        fields['native_viscosity_pa_s'] = current._eta
                        fields['numerical_volumetric_viscous_work_w_m3'] = (2/3)*current._eta*trace*trace
                        total_iterations = plain_exhausted+iteration
                        rescue = None if not plain_exhausted else dict(
                            trigger='iteration_exhaustion',
                            method='atlas.radial-anderson-fallback.v1',
                            failed_plain_iterations=plain_exhausted,
                            anderson_iterations=iteration,
                            total_iterations=total_iterations,
                            anderson_policy=asdict(policy))
                        descriptor = dict(_response_descriptor(source),
                            mechanical_result_id=solved.result_id, iterations=total_iterations,
                            constitutive_log_residual=difference, source=meta['source'],
                            volume_map_id=meta['volume_map_id'], numerical_trace='pressure corrected to -tr(sigma)/3; '
                            'numerical volumetric viscous work is separate, not plastic/creep heat')
                        if rescue is not None:
                            descriptor['constitutive_rescue'] = rescue
                        response = RegionalMechanicalSnapshot(descriptor, fields)
                        return RadialStrengthResult(solved, response, total_iterations, difference, rescue)
                if iteration == max_iters:
                    break
                next_eta = eta
                if accelerate:
                    degraded = last_was_anderson and difference > 2*best_diff
                    last_was_anderson = False
                    if degraded:
                        # Restart from this evaluated Picard image.
                        images.clear()
                        errors.clear()
                    else:
                        best_diff = min(best_diff, difference)
                        images.append(log_new.ravel())
                        errors.append(residual.ravel())
                        keep = policy.depth+1
                        del images[:-keep], errors[:-keep]
                        if len(images) >= max(2, policy.warmup_maps):
                            cand, _ = _propose(images, errors, log_new.size, policy)
                            if cand is not None:
                                with np.errstate(over='ignore', under='ignore', invalid='ignore'):
                                    cand_eta = np.exp(cand).reshape(eta.shape)
                                if np.isfinite(cand_eta).all() and np.all(cand_eta > 0.):
                                    next_eta = cand_eta
                                    last_was_anderson = True
                                else:
                                    images.clear()
                                    errors.clear()
                del fields, solved, strain, pressure, trace
                # The plan's owner declaration remains stable across iterations;
                # the actual current source is separately bound in the response.
                current = current.with_viscosity(next_eta, material_source=plan._definition['material_source'],
                                                cancel=cancel, release=current is not plan)
            return None
    finally:
        if current is not plan:
            current.close()


def solve_radial_strength(plan, source, body_force_n_m3, velocity_m_s, traction_pa, *,
        parent_state_id, epoch_id, time_s, force_source, boundary_source, coupling=None, cancel=None,
        hydrostatic_lift=None, residual_body_force_n_m3=None):
    """Full native momentum/pressure and current rheology at the same snapshot.

    The caller supplies ALL actual loads, including any reference gravity and
    normal traction. This adapter adds none. The original plan is not mutated;
    at most one changed-viscosity operator is retained, then released.
    """
    source.bind(plan)
    meta = source.descriptor()
    request = dict(parent_state_id=parent_state_id, epoch_id=epoch_id, time_s=time_s,
                   force_source=force_source, boundary_source=boundary_source, cancel=cancel)
    if hydrostatic_lift is not None or residual_body_force_n_m3 is not None:
        request.update(hydrostatic_lift=hydrostatic_lift, residual_body_force_n_m3=residual_body_force_n_m3)
    max_iters, has_plastic = _iteration_policy(source)
    result = _solve_attempt(plan, source, meta, body_force_n_m3, velocity_m_s, traction_pa,
        request=request, coupling=coupling, cancel=cancel,
        max_iters=max_iters, accelerate=max_iters != MAX_ITERATIONS)
    if result is None and has_plastic:
        result = _solve_attempt(plan, source, meta, body_force_n_m3, velocity_m_s, traction_pa,
            request=request, coupling=coupling, cancel=cancel,
            max_iters=MAX_ITERATIONS, accelerate=True, plain_exhausted=MAX_ITERATIONS)
    if result is None:
        raise RadialStrengthRefused('3D radial constitutive iteration did not converge%s; no history or heat booked'
                                    % (' in either the plain or the Anderson attempt' if has_plastic else ''))
    return result
