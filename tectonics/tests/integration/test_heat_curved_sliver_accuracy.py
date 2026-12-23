"""#123. Offline heat comparisons on differential shell meshes, with directed references."""
import argparse
from fractions import Fraction as Q
import json
import math
from time import perf_counter
import unittest
from unittest import mock

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.integration.heat import forward_kernel, heat_interval_spec
from atlas_tectonics.integration.coupling.regional_inventory import _q
from atlas_tectonics.integration.geometry import differential_mesh as M
from atlas_tectonics.integration.geometry.differential_mesh import _radial_interpolation_errors
from atlas_tectonics.integration.geometry.wall_measures import _decode
from atlas_tectonics.mechanics.pressure_midpoint_values import _add
if __package__ == 'integration':
    from fixtures.heat_fixtures import (
        add_transfers as _add_transfers, classes as _classes, errors as _errors,
        flags as _flags, outside as _outside, rate as _rate,
    )
    from fixtures.shell_heat_fixtures import (
        B, ZERO, affine as _affine, mid as _mid, point as _point,
        polynomials as _polynomials, quadratic as _quadratic,
        radial_cells as _radial_cells, radial_reference as _radial_reference, shell as _shell,
        shell_fixture as _fixture, shell_geometry as _geometry,
    )
else:
    from ..fixtures.heat_fixtures import (
        add_transfers as _add_transfers, classes as _classes, errors as _errors,
        flags as _flags, outside as _outside, rate as _rate,
    )
    from ..fixtures.shell_heat_fixtures import (
        B, ZERO, affine as _affine, mid as _mid, point as _point,
        polynomials as _polynomials, quadratic as _quadratic,
        radial_cells as _radial_cells, radial_reference as _radial_reference, shell as _shell,
        shell_fixture as _fixture, shell_geometry as _geometry,
    )


def _advance(geometry, old, capacity, dt, walls, budget):
    with forward_kernel.advance(geometry, old, capacity, dt, [0.]*len(old), walls,
                                conductivity=1., absolute_residual_target=heat_interval_spec.TARGET,
                                budget=budget) as owner:
        result, info = owner.value
        record = result.record()
        if info.get('route') == 'direct_hho_k2':
            effect = dict(branch=info['arm'], edited_faces=info['edited_faces'],
                          residual_max_j=float(_q(record['exact_cell_residual_max'])))
            return record, _flags(info), effect
        correction = info['correction']
        guard = correction['public_rounding_contraction']
        shifts = [abs(Q(t)-Q(e)/Q(c)) for t, e, c in
                  zip(record['temperature_k'], correction['full_candidate'], capacity, strict=True)]
        effect = dict(branch=correction['branch'], max_combined_shift_k=float(max(shifts)),
                      contraction=None if guard is None else str(guard['theta']),
                      residual_max_j=float(_q(record['exact_cell_residual_max'])))
        return record, _flags(info), effect


def _summary(rows, scale, uncertainty):
    errors = _errors([(key, err/scale, weight) for key, err, weight in rows],
                     None if uncertainty is None else uncertainty/scale)
    if rows:
        for key in ('maximum', 'rms'):
            errors[key] *= scale
    return errors


def _run(data, field, horizon, steps, budget, *, midpoint=False, trace='physical', reference=None):
    cells, faces, geometry, _ = data
    volumes = [_decode(c['volume_m3']) for c in cells]
    capacity = [float(_mid(_point(c['physical_volume_bounds_m3'])) if midpoint else v)
                for c, v in zip(cells, volumes, strict=True)]
    walls = {}
    radial = field in ('steady', 'mode')
    if radial:
        initial, end, energies, totals = reference
        scale_q = float(B/85**2)
    else:
        initial = end = [(c[field],)*2 for c in cells]
        duration = Q(horizon)
        energies = {fid: (f[field+'_power']*duration,)*2 for fid, f in faces.items()}
        scale_q = .01
    for fid, f in faces.items():
        if f['second'] is not None:
            continue
        if radial and f['role'] == 'symmetry':
            walls[fid] = ('power', 0.)
        else:
            wall = f[trace] if radial else 300+f[field]
            walls[fid] = ('temperature', wall)
    boundary_projection = max(float(abs(Q(float(t))-t)) for kind, t in walls.values() if kind == 'temperature')
    old = [float(_mid(t))*c for t, c in zip(initial, capacity, strict=True)]
    projection = max(float(abs(Q(e)/Q(c)-_mid(t))) for e, c, t in zip(old, capacity, initial, strict=True))
    total = dict.fromkeys(faces, Q(0))
    flags, effects = [], []
    for _ in range(steps):
        result, flag, effect = _advance(geometry, old, capacity, horizon/steps, walls, budget)
        flags.append(flag)
        effects.append(effect)
        _add_transfers(total, faces, result)
        old = result['enthalpy_j']
    eligible = len(faces)-sum(kind == 'power' for kind, _ in walls.values())
    label = _classes(flags, eligible, allow_mixed=True)
    errors = [(c['cell_id'], float(abs(Q(t)-_mid(ref))), float(v)) for c, t, ref, v in
              zip(cells, result['temperature_k'], end, volumes, strict=True)]
    fluxes = [(fid, float(abs(total[fid]-_mid(energies[fid])))/(horizon*f['area']), f['area'])
              for fid, f in faces.items()]
    ut = max(float((hi-lo)/2) for lo, hi in end)
    uq = max(float((hi-lo)/2)/(horizon*faces[k]['area']) for k, (lo, hi) in energies.items())
    adjacent = {f['first'] for f in faces.values() if f['second'] is None}
    row = dict(field=field, horizon=horizon, steps=steps, capacity='midpoint' if midpoint else 'flat',
               trace=trace if radial else 'face mean', scale_t=1., scale_q=scale_q,
               absolute_residual_target_j=heat_interval_spec.TARGET,
               projection=projection, boundary_projection=boundary_projection, uncertainty=ut,
               flux_uncertainty=uq, regime=label, flags=flags, combined_effect=effects,
               temperature=_summary(errors, 1., ut),
               boundary_temperature=_summary([errors[i] for i in sorted(adjacent)], 1., ut),
               flux=_summary(fluxes, scale_q, uq),
               boundary_flux=_summary([r for r in fluxes if faces[r[0]]['second'] is None], scale_q, uq),
               interior_flux=_summary([r for r in fluxes if faces[r[0]]['second'] is not None], scale_q, uq))
    if radial:
        row['sphere_totals_j'] = {role: dict(reference=float(_mid(pair)),
              delivered=float(sum(total[k] for k, f in faces.items() if f['role'] == role)))
              for role, pair in totals.items()}
        row['initial_uncertainty'] = max(float((hi-lo)/2) for lo, hi in initial)
    else:
        point = _affine if field == 'affine' else _quadratic
        row['metric_point_vs_mean_k'] = max(float(abs(300+point(_point(c['centroid_m']))-c[field]))
                                             for c in cells)
    row['attribution'] = 'unresolved' if label in ('mixed', 'guarded') else label
    return row


def _mesh_summary(data):
    cells, faces, _, knots = data
    lines = list(map(_point, knots))
    gaps = {}
    for role, radius in (('inner', 70), ('outer', 100)):
        points = [f['centre'] for f in faces.values() if f['role'] == role]
        gaps[role] = max(float(sum(_radial_interpolation_errors(lines, p)))/(radius+math.hypot(*p))
                         for p in points)
    return dict(cells=len(cells), faces=len(faces), plates=len({c['plate_id'] for c in cells}),
                strict_kernel_points=sum('volume_centroid_m' in c for c in cells),
                min_volume_m3=float(min(_decode(c['volume_m3']) for c in cells)),
                intervals=[len(k)-1 for k in lines], max_radial_gap_at_face_centres_m=gaps)


def measurements(data, budget):
    cells, faces = data[:2]
    _polynomials(cells, faces)
    for field in ('affine', 'quadratic'):
        for dt in (2.**-22, 1/64, 1024.):
            yield _run(data, field, dt, 1, budget)
    _radial_cells(cells, faces)
    steady = _radial_reference(cells, faces, 'steady', 1/64)
    for trace in ('physical', 'facet', 'centroid'):
        yield _run(data, 'steady', 1/64, 1, budget, trace=trace, reference=steady)
    mode = _radial_reference(cells, faces, 'mode', 9.)
    for midpoint in (False, True):
        prev = None
        for steps in (1, 2, 4, 8):
            row = _run(data, 'mode', 9., steps, budget, midpoint=midpoint, reference=mode)
            if prev:
                row['observed_doubling'] = {
                    k: _rate((prev, row), prev[k]['rms'], row[k]['rms'], flux=k == 'flux')
                    for k in ('temperature', 'flux')}
            yield row
            prev = row


class CurvedHeat(unittest.TestCase):
    def test_coarse_affine(self):
        budget = WorkBudget(1 << 30)
        data = _geometry(_fixture(2, False, budget), None, budget)
        row = next(measurements(data, budget))
        self.assertFalse(_outside(row))
        self.assertEqual(row['attribution'], 'direct_hho_k2')

    def test_radial_orientation(self):
        budget = WorkBudget(1 << 30)
        cells, faces, _, _ = _geometry(_fixture(2, True, budget), None, budget)
        _polynomials(cells, faces)
        _radial_cells(cells, faces)
        _, _, actual, reference = _radial_reference(cells, faces, 'steady', 1.)
        for role in ('inner', 'outer'):
            power = ZERO
            for key, f in faces.items():
                if f['role'] == role:
                    power = _add(power, actual[key])
            self.assertLessEqual(power[0], reference[role][0])
            self.assertGreaterEqual(power[1], reference[role][1])

    def test_pieces_without_a_cell_leave_no_hole(self):
        # #129. On this grid the split cuts off pieces that end inside the inner sphere, where they get no cell.
        budget = WorkBudget(1 << 30)
        cells, faces, _, _ = _geometry(_fixture(6, True, budget), Q(50, 3), budget)
        _polynomials(cells, faces)
        _radial_cells(cells, faces)   # raises unless the solid angle closes at both spheres

    def test_pieces_without_a_cell_are_placed_at_the_end(self):
        # The split turns by 1/10 rad over the interval. Turning its normal by hand must give the same lines.
        lines, angle = [Q(50*i, 3) for i in range(7)], 0.1
        c, s = Q(math.cos(angle)), Q(math.sin(angle))
        cases = (((3, -4, 0), Q(1, 10), 'end'), ((3*c+4*s, 3*s-4*c, 0), 0, 'start'))
        found = []
        for normal, spin, endpoint in cases:
            budget = WorkBudget(1 << 30)
            supports, _ = _shell(lines, (100, 0, 30), [normal], budget, spin=spin)
            # An empty closure books nothing, so no volume may be measured.
            with M.B._Arena(budget) as arena, mock.patch.object(M, 'ComponentVolumeQueries', side_effect=AssertionError):
                found.append(M._witness_grid(supports, [lines]*3, endpoint=endpoint, integration_width=Q(1),
                                             max_leaves=256, max_refinements=1, budget=budget, arena=arena,
                                             booked={}, pose_memo={})[0])
        turned, fixed = found
        self.assertEqual(list(map(len, turned)), list(map(len, fixed)))
        self.assertGreater(sum(map(len, turned)), 21)
        for a, b in zip(turned, fixed, strict=True):
            for x, y in zip(a, b, strict=True):
                self.assertAlmostEqual(float(x), float(y), places=12)


def _main():
    from atlas_tectonics._private.integration.heat import functionals_parallel
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split', action='store_true', help='Split the octant by 3x−4y=0.')
    parser.add_argument('--refine', type=Q, choices=tuple(map(Q, (25, 12.5, 10, 5, 2.5))),
                        help='One separately sized span on the fixed 25 m grid.')
    args = parser.parse_args()
    functionals_parallel.configure(workers=1)
    budget = WorkBudget(1 << 30)
    start = perf_counter()
    inputs = _fixture(4 if args.refine else 2, args.split, budget)
    data = _geometry(inputs, args.refine, budget)
    header = _mesh_summary(data)
    if header['plates'] != 1+int(args.split):
        raise ValueError('missing plate support')
    print(json.dumps(header), flush=True)
    outside = False
    for row in measurements(data, budget):
        print(json.dumps(dict(row, elapsed_s=perf_counter()-start,
                              peak_reserved_bytes=budget.peak_reserved_bytes)), flush=True)
        outside |= _outside(row)
    return int(outside)


if __name__ == '__main__':
    raise SystemExit(_main())
