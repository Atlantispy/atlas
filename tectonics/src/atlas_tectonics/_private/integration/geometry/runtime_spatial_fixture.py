from contextlib import contextmanager

from fractions import Fraction as Q

from atlas_tectonics.integration.geometry import differential_geometry as G

from atlas_tectonics.integration.geometry import volume as V, wall_measures as W

from atlas_tectonics.integration.geometry.dual_measures import B_NAME, policy_record

from atlas_tectonics.integration.coupling.spatial_owner import PreparedSpatialOwner

from atlas_tectonics.integration.coupling.spatial_reservoir import PreparedFiniteStocks

def initial_partition(case, *, max_components):
    sphere, budget = case['source'][0], case['budget']
    current = G.prepare_current_geometry(sphere.network, budget=budget)
    cells = case['collar'].cell_geometries()
    excluded = tuple(V.CartesianCell.from_record(r, budget=budget)
                     for r in case['funding'].descriptor()['excluded_static_cells'])
    base = cells[0]; radius = Q(sphere.network.sphere.radius_m)
    offset = tuple(sum(base.basis[k][j]*base.origin_m[k] for k in range(3)) for j in range(3))
    # Include the actual sphere origin for the piecewise-affine squared-radius
    # thermal metric. This is grid choice, never a change of physical support.
    lines = tuple(tuple(sorted({-radius-offset[j], -offset[j], radius-offset[j],
        *(q for c in (*cells, *excluded) for q in (c.lower_m[j], c.upper_m[j]))})) for j in range(3))
    partition = G.prepare_differential_partition(case['funding'], sphere, current, case['collar'],
        grid_lines=lines, max_components=max_components, budget=budget)
    return current, partition

def projection_allowances(totals, created_tracers=()):
    """Transport projection bound of every field from its pre-solve inventory.

    Same pre-solve extensive numerical projection contract as the retained
    common-rigid workflow. Not a physical-geometry or motion tolerance. Each
    bound is 1e-10 of the field's pre-solve inventory, hence zero for a field
    with none, which an all-zero field meets exactly.

    The one exception is a tracer the caller names in ``created_tracers`` and
    whose pre-solve inventory is zero. A history tracer is carried as tracer
    times mass, so its reference is the inventory of a unit tracer on the
    same material, the total mass: declared before any solve, never from a
    residual. The two force-selected joined controls (actuated and transform)
    name accumulated strain, the tracer their source stage creates; damage
    and plastic strain keep the exact zero they meet. This is a declared
    change of ONE numerical acceptance limit of those two controls, and of
    their owner identity, which hashes the allowances. The mass reference is
    loose against the inventory actually transported, so the joined helper
    also holds each named tracer to 1e-10 of its transported input after
    every accepted advance; it reads the names from the case.
    """
    created = tuple(created_tracers)
    mass = sum((q for k, q in totals.items() if k.startswith('component_mass_kg:')), Q(0))
    return {k: (mass if k in created and not q else q)/Q(10**10) for k, q in totals.items()}

@contextmanager
def initial_spatial_owner(case, partition, bounds, mesh, *, measure_policy, created_tracers=(),
                          heat_method='hybrid-mimetic', transport_method='implicit-upwind', s8_footprints=None):
    budget, funding = case['budget'], case['funding']
    policy_record(measure_policy)  # All six limits exist before owner preparation.
    arrays = funding.arrays()
    count = len(case['registry'].rows)
    names = tuple('component_mass_kg:'+str(i) for i in range(count))
    names += ('enthalpy_j',)+tuple(sorted(k for k in arrays if k.startswith('tracer:')))
    names += (B_NAME,)
    positive = tuple(k for k in names if k != 'enthalpy_j')
    totals = {k: Q(0) for k in names}
    for i in range(count):
        totals['component_mass_kg:'+str(i)] = sum((abs(Q(float(v))) for v in arrays['component_mass_kg'][i].flat), Q(0))
    for name in names:
        if not name.startswith('component_mass_kg:') and name != B_NAME:
            totals[name] += sum((abs(Q(float(v))) for v in arrays[name].flat), Q(0))
    totals[B_NAME] = sum((abs(Q(float(v))) for v in case['state'].fields.array(B_NAME).flat), Q(0))
    keys = tuple(map(tuple, funding.descriptor()['component_keys']))
    for row in funding.exterior_remainder():
        at = keys.index((row['patch_id'], row['sublayer'])); stock = row['stocks']
        totals['component_mass_kg:'+str(at)] += abs(W._decode(stock['mass_kg']))
        totals['enthalpy_j'] += abs(W._decode(stock['enthalpy_j']))
        totals['tracer:source_kappa'] += abs(W._decode(stock['source_kappa_mass_kg']))
        totals[B_NAME] += abs(W._decode(stock['volume_m3']))
    for row in case['finite_rows']:
        for name in names:
            totals[name] += abs(W._decode(row['exact'][name]))
    errors = projection_allowances(totals, created_tracers)
    case['created_tracers'] = tuple(created_tracers)
    birth = None
    if s8_footprints is not None:
        from atlas_tectonics._private.integration.heat import contact_history
        # 'moving' asks for the start world's own ridges and trenches, whose layers move with the plates.
        # `moving_contacts` says what that takes.
        birth = contact_history.source_table(case), (
            contact_history.moving_contacts(case) if s8_footprints == 'moving' else s8_footprints)
    with PreparedFiniteStocks(case['registry'].registry_id, case['finite_rows'],
            field_names=names, nonnegative_fields=positive, budget=budget) as finite, \
         PreparedSpatialOwner(funding, case['collar'], bounds, mesh, method=transport_method,
            max_projection_errors=errors, finite_stocks=finite, budget=budget,
            measure_policy=measure_policy, heat_method=heat_method, s8_birth=birth) as owner:
        yield owner
