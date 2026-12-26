from contextlib import contextmanager
from dataclasses import asdict
from fractions import Fraction
from itertools import pairwise
import math

import numpy as np

from atlas_shared.errors import AtlasError
from atlas_tectonics.planet.coordinates import SphericalFrame
from atlas_tectonics.planet.planetary_generation import (PartitionCandidateError, PartitionGenerationError,
    PlanetPartitionSettings, generate_planetary_partition)

from atlas_tectonics._fixtures.tests import i03_fixtures as F

from atlas_tectonics.integration.geometry import sphere as S
from atlas_tectonics.integration import material as M
from atlas_tectonics.integration.resources import json_sha256

from atlas_tectonics.integration import bridges as B
from atlas_tectonics.integration.coupling import regional_evolution as O

from atlas_tectonics.integration.geometry import volume as V

def physical_source(budget):
    """Fresh shell source, not conversion of an old prism or saved history."""
    network = F.three_plates(sphere=F.sphere(radius=10.), time_s=0.,
        longitudes_deg=(-240., -180., -120., -60., 0., 60.))
    shell = V.RadialLayer(10., 0., 3., budget=budget)
    factor = shell.volume_per_area_m
    density = 1.1
    material = F.material(network, phases=('crust',), basis=None,
        mass_per_area_kg_m2={'crust': float(Fraction(density)*factor)},
        thickness_m={'crust': float(factor)})
    sphere = S.initial_sphere(network, material)
    records = []
    for cohort in material.cohorts:
        temperature = 1.25 if cohort.cohort_id == 'inherited-A' else 1.75
        layer = M.Sublayer('synthetic', 'crust', 3., density, 0., .1, 1., 0., temperature,
                           temperature, 'test:constant-creep', 0.)
        records.append(M.CohortRecord(cohort.cohort_id, 'test:physical-profile', 'test:thermal', (layer,),
            1., None, None, (.3,), M.BondRecord(cohort.cohort_id, False, 'UNKNOWN'),
            volume_convention=V.PHYSICAL_RADIAL_SHELL, reference_radius_m=10., radial_depths_m=(0., 3.)))
    moving = M.declare_moving(sphere, tuple(records), enthalpy_reference_k=1., budget=budget)
    faces = ('s03-b02', 's04-b02')
    footprint = B.Footprint('test:regional-owner', faces, 0., 0., 0., 0., 3., '3d')
    patches = {p.face_id: p for p in sphere.material.support.patches}
    sources = tuple((patches[faces[x]].patch_id, 0) for x in range(2) for _ in range(4))
    return sphere, moving, footprint, sources, (1., 1., 1.), (-.5, .25, -2.)

def physical_map(fixture, budget, **changes):
    sphere, moving, footprint, sources, lengths, origin = fixture
    values = dict(cells=(2, 2, 2), lengths_m=lengths, origin_local_m=origin,
                  cell_sources=sources, map_source='test:contained-radial-box', budget=budget)
    values.update(changes)
    return O.RegionalVolumeMap(sphere, moving, footprint, **values)


# Seeded worlds (design seeded-world-iv-chain-r3 section 4.1): the generator chooses the plate layout; the builder
# aligns it so the collar box sits at +X across one boundary, then builds the same kind of network as the fixture.
_BOX_LATITUDES = (-45., -20., 20., 45.)
_MAX_PANEL_DEG = 40.


class SeededWorldRefused(ValueError, AtlasError):
    """A seeded world that fails a geometry check before any mechanics run."""


def _sector_spans(sites):
    """(pole, [(site, west_deg, east_deg)]) for three Voronoi sites, longitudes about the triple point."""
    s = np.asarray(sites, dtype=float)
    pole = np.cross(s[1]-s[0], s[2]-s[0])
    pole /= np.linalg.norm(pole)
    if pole @ s[0] < 0:
        pole = -pole
    east = np.cross(pole, s[0] if abs(pole @ s[0]) < .9 else np.eye(3)[int(np.argmin(np.abs(pole)))])
    east /= np.linalg.norm(east)
    north = np.cross(pole, east)
    # The sites are equidistant from the triple point, so each boundary meridian bisects two site azimuths.
    azimuth = sorted((math.degrees(math.atan2(p @ north, p @ east)) % 360., i) for i, p in enumerate(s))
    rows = []
    for k, (a, i) in enumerate(azimuth):
        before, after = azimuth[k-1][0], azimuth[(k+1) % 3][0]
        west = a - ((a-before) % 360.)/2
        rows.append((i, west, a + ((after-a) % 360.)/2))
    return rows


def _panel_count(span_deg):
    return max(1, math.ceil(span_deg/_MAX_PANEL_DEG - 1e-12))


def _panels(west, east):
    count = _panel_count(east-west)
    return [west + (east-west)*k/count for k in range(count)]


def _active_sectors(sites):
    """(left, right, far, left width, right width, room) for three sites; None if they are collinear.

    The active meridian is the boundary whose two neighbouring sectors are widest on both sides; room is the
    narrower panel either side of it (rad), which bounds the collar box.
    """
    s = np.asarray(sites, dtype=float)
    if np.linalg.norm(np.cross(s[1]-s[0], s[2]-s[0])) < 1e-10:
        return None  # the partition refuses these itself
    spans = _sector_spans(s)
    widths = {i: east-west for i, west, east in spans}
    order = [i for i, _, _ in spans]
    k = max(range(3), key=lambda k: (min(widths[order[k]], widths[order[(k+1) % 3]]), -k))
    left, right, far = order[k], order[(k+1) % 3], order[(k+2) % 3]
    lw, rw = widths[left], widths[right]
    return left, right, far, lw, rw, math.radians(min(lw/_panel_count(lw), rw/_panel_count(rw)))


def _three_plate_network(atlas, radius):
    generation = atlas.descriptor()['source_bindings']['partition_generation']
    ids = generation['site_ids']
    left, right, far, lw, rw, room = _active_sectors(generation['site_directions'])
    west, east, rest = _panels(-lw, 0.), _panels(0., rw), _panels(rw, 360.-lw)
    meridians = west + east + rest
    owners = [ids[left]]*len(west) + [ids[right]]*len(east) + [ids[far]]*len(rest)
    trench, transform = len(west), len(west) + len(east)
    kinds = {0: dict(kind=S.RIDGE, accretion_fraction=.5), trench: dict(kind=S.TRENCH, subducting_side='left'),
             transform: dict(kind=S.TRANSFORM)}
    network = F.sector_world(longitudes_deg=tuple(meridians), latitudes_deg=_BOX_LATITUDES, plates=tuple(owners),
                             kinds=kinds, sphere=F.sphere(radius=radius), time_s=0.)
    faces = ('s%02d-b01' % (trench-1), 's%02d-b01' % trench)
    # The box lies across the two panels either side of the trench, so the narrower panel bounds it.
    return network, faces, (ids[left], ids[right]), (ids[left], ids[right], ids[far]), room


def _two_plate_network(atlas, radius):
    north_id, south_id = atlas.plate_ids
    d = math.radians
    vertices = {'pole+': (0., 0., 1.), 'pole-': (0., 0., -1.), 'e1': (0., 1., 0.), 'e2': (-1., 0., 0.),
                'e3': (0., -1., 0.)}
    for tag, lon, lat in (('p_se', -20., 0.), ('p_ne', 20., 0.), ('n_se', -20., 20.), ('n_ne', 20., 20.),
                          ('s_se', -20., -20.), ('s_ne', 20., -20.)):
        vertices[tag] = (math.cos(d(lat))*math.cos(d(lon)), math.cos(d(lat))*math.sin(d(lon)), math.sin(d(lat)))
    rings = (('f_n_box', north_id, ('p_se', 'p_ne', 'n_ne', 'n_se')), ('f_n_w', north_id, ('e3', 'p_se', 'n_se', 'pole+')),
             ('f_n_e', north_id, ('p_ne', 'e1', 'pole+', 'n_ne')), ('f_n_top', north_id, ('n_se', 'n_ne', 'pole+')),
             ('f_n_back1', north_id, ('e1', 'e2', 'pole+')), ('f_n_back2', north_id, ('e2', 'e3', 'pole+')),
             ('f_s_box', south_id, ('s_se', 's_ne', 'p_ne', 'p_se')), ('f_s_w', south_id, ('pole-', 's_se', 'p_se', 'e3')),
             ('f_s_e', south_id, ('s_ne', 'pole-', 'e1', 'p_ne')), ('f_s_bot', south_id, ('s_ne', 's_se', 'pole-')),
             ('f_s_back1', south_id, ('pole-', 'e2', 'e1')), ('f_s_back2', south_id, ('pole-', 'e3', 'e2')))
    faces = tuple(S.Face(*ring) for ring in rings)
    plates = tuple(S.Plate(p, F.IDENTITY) for p in (north_id, south_id))
    boundary = S.Boundary('boundary-equator', S.TRANSFORM, north_id, south_id, ('p_se', 'p_ne', 'e1', 'e2', 'e3'),
                          F.origin(), closed=True, carrier_side='left')
    network = S.build_network(F.sphere(radius=radius), vertices, faces, plates, (boundary,),
                              epoch_id='seeded-world-epoch', time_s=0.)
    return network, ('f_s_box', 'f_n_box'), (south_id, north_id), (north_id, south_id), d(20.)


@contextmanager
def seeded_physical_source(world, budget, *, alpha_per_k=0., provenance=None,
                           density_kg_m3=1.1, k_w_m_k=.1, heat_capacity_j_kg_k=1.,
                           temperatures_k=(1.25, 1.75), enthalpy_reference_k=1.,
                           material_id='synthetic', creep_law_id='test:constant-creep',
                           profile_id='test:physical-profile', thermal_id='test:thermal',
                           region_id='test:regional-owner', thermal_profiles=None):
    """The fixture's source tuple for a validated seeded ``world``, after the checks that need the generated world.

    Yields ``(source, layout)``: ``source`` has ``physical_source``'s shape, and ``layout`` carries the grid,
    radius, depths, the two plates either side of the box (west/south first), the reservoir depth, and the
    plates and shell geometry its ForceControl names. The cell-source mapping stays charged to ``budget`` while
    the context is open. ``alpha_per_k`` is the cohorts' declared expansivity (the producer's is .02).
    A ``provenance`` dict receives ``partition_attempt``: the deterministic (seed, attempt) candidate accepted.

    Seed-independent geometry is refused before any partition is drawn. A 3-plate candidate whose active
    sectors are narrower than the box is rejected and the next (seed, attempt) candidate drawn, up to 4096;
    every returned world still passes the post-build check, so no invalid seed reaches mechanics (#114).
    """
    radius, plates = world['radius_m'], world['plate_count']
    top, bottom = world['depth_range_m']
    lx, ly, lz = world['lengths_m']
    nx, ny, nz = world['collar_cells']
    if (nx if plates == 3 else ny) % 2:
        raise SeededWorldRefused('collar_cells across the plate boundary must be even: each cell is funded from one '
                                 'surface patch, so a cell straddling the boundary cannot be funded correctly')
    if float(radius - bottom) >= radius:
        raise SeededWorldRefused('depth_range_m bottom is too small to resolve at this radius in binary64')
    across, along = (lx, ly) if plates == 3 else (ly, lx)
    half = math.asin(min(1., (across/2)/(radius-bottom)))

    def narrow(room):
        return SeededWorldRefused(f"seed {world['seed']} produced a narrow {plates}-plate sector ({room:.6g} rad) "
                                  f'narrower than the collar box half-span ({half:.6g} rad); reduce lengths_m or choose another seed')
    # No candidate can be wider than one full panel (3 plates) or the fixed 20-degree band (2 plates).
    if not half < math.radians(_MAX_PANEL_DEG if plates == 3 else 20.):
        raise narrow(math.radians(_MAX_PANEL_DEG if plates == 3 else 20.))
    if not math.asin(min(1., (along/2)/(radius-bottom))) < math.radians(20.):
        raise SeededWorldRefused('the collar box is wider than its 40-degree panel; reduce lengths_m')
    origin = (-lx/2, -ly/2, -(top+bottom)/2 - lz/2)
    # Checked exactly on the binary64 box the volume map builds (it converts lengths and origin to float).
    r, t_, b_ = map(Fraction, (radius, top, bottom))
    (ox, oy, oz), qy, qz = map(Fraction, origin), Fraction(ly), Fraction(lz)
    reserve = qz/nz/4  # r3 section 3: the seeded basal reservoir depth, used for construction too
    # Both seeded tables use the same cuts. The whole box and reserve must fit the deepest band.
    depths = thermal_profiles[0].depths_m if thermal_profiles else (top, bottom)
    cell_layer = len(depths)-2
    if not (oz - reserve > -b_ and (r+oz+qz)**2 + ox**2 + oy**2 < (r-Fraction(depths[cell_layer]))**2):
        raise SeededWorldRefused('the collar box and its basal reservoir do not fit inside the radial shell')

    def wide_enough(directions):
        sectors = _active_sectors(directions)
        if sectors is not None and not sectors[-1] > half:
            raise PartitionCandidateError('narrow-3-plate-sector')
    try:
        atlas = generate_planetary_partition(SphericalFrame(radius, 'seeded-world-frame'),
                                             PlanetPartitionSettings(plates, world['seed'], max_attempts=4096),
                                             budget=budget, candidate_check=wide_enough if plates == 3 else None)
    except PartitionGenerationError as error:
        raise SeededWorldRefused(f"seed {world['seed']} produced no valid {plates}-plate partition: {error}") from None
    if provenance is not None:
        generation = atlas.descriptor()['source_bindings']['partition_generation']['generation']
        provenance['partition_attempt'] = generation['accepted_attempt']
    build = _three_plate_network if plates == 3 else _two_plate_network
    network, faces, pair, control_plates, room = build(atlas, radius)
    if not room > half:  # the final authority on the built world; raises, never retries
        raise narrow(room)
    shell = V.RadialLayer(radius, top, bottom, budget=budget)
    factor = shell.volume_per_area_m
    density = density_kg_m3
    material = F.material(network, phases=('crust',), basis=None,
        mass_per_area_kg_m2={'crust': float(Fraction(density)*factor)}, thickness_m={'crust': float(factor)})
    sphere = S.initial_sphere(network, material)
    profiles = []
    for side, temperature in enumerate(temperatures_k):
        if thermal_profiles:
            table = thermal_profiles[side]
            identity, provenance_id, knots = json_sha256(asdict(table)), table.source_id, table.temperatures_k
        else:
            identity, provenance_id, knots = profile_id, thermal_id, (temperature, temperature)
        layers = tuple(M.Sublayer(material_id, 'crust', z1-z0, density, alpha_per_k, k_w_m_k,
                                 heat_capacity_j_kg_k, 0., t0, t1, creep_law_id, 0.)
                       for (z0, z1), (t0, t1) in zip(pairwise(depths), pairwise(knots), strict=True))
        profiles.append((identity, provenance_id, layers))
    records = []
    for cohort in material.cohorts:
        identity, provenance_id, layers = profiles[0 if cohort.cohort_id == 'inherited-'+pair[0] else 1]
        records.append(M.CohortRecord(cohort.cohort_id, identity, provenance_id, layers,
            enthalpy_reference_k, None, None, (.3,)*len(layers), M.BondRecord(cohort.cohort_id, False, 'UNKNOWN'),
            volume_convention=V.PHYSICAL_RADIAL_SHELL, reference_radius_m=radius, radial_depths_m=depths))
    moving = M.declare_moving(sphere, tuple(records), enthalpy_reference_k=enthalpy_reference_k, budget=budget)
    footprint = B.Footprint(region_id, faces, 0., 0., 0., top, bottom, '3d')
    patches = {p.face_id: p for p in sphere.material.support.patches}
    split = (lambda i, j: (i+.5)*lx/nx - lx/2 < 0) if plates == 3 else (lambda i, j: (j+.5)*ly/ny - ly/2 < 0)
    # Cells are ordered x, then y, then z; each takes the face on its own side of the boundary.
    with budget.reserve(4096 + 128*nx*ny*nz, category='seeded-cell-sources'):
        sources = tuple((patches[faces[0 if split(i, j) else 1]].patch_id, cell_layer)
                        for i in range(nx) for j in range(ny) for _ in range(nz))
        layout = dict(cells=(nx, ny, nz), radius_m=radius, depth_range_m=(top, bottom), plate_ids=pair,
                      reservoir_depth_m=reserve, control_plates=control_plates,
                      control_shell=(r, t_, b_, qy, r+oz, r+oz+qz))
        yield (sphere, moving, footprint, sources, (lx, ly, lz), origin), layout
