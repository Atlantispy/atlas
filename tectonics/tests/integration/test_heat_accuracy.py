"""#123. Offline manufactured solutions through the delivered heat step, on uniform cells."""
from fractions import Fraction as Q
from itertools import pairwise
import json
import math
import unittest

import gmpy2 as gmp

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.codecs import mesh_tables
from atlas_tectonics._private.integration.heat import forward_kernel, heat_interval_spec
from atlas_tectonics.integration.coupling.regional_inventory import _q
from atlas_tectonics.integration.heat import mimetic_heat as MH

from .test_mpq_hot_paths import _sheared_grid


def _fixture(n, shear):
    budget = WorkBudget(1 << 30)
    grid = _sheared_grid(n, shear, indexed=True)
    grid['support_tables'] = {}
    meta, arrays = mesh_tables.pack_mesh(grid, support_writer=None, budget=budget)
    view = mesh_tables.CompactMesh(meta, arrays, support_reader=None,
                                   expected_geometry_id=meta['geometry_id'], budget=budget)
    geometry = MH.MimeticGeometry.from_compact(view, budget=budget)
    capacity = [float(MH._q(c['volume_m3'])) for c in grid['cells']]
    walls = {f['face_id']: ('temperature', 300.+float(MH._q(f['centroid_m'][1])))
             for f in grid['faces'] if shear and len(f['owners']) == 1}
    return grid, geometry, capacity, walls, budget


def _step(fixture, old, dt):
    _, geometry, capacity, walls, budget = fixture
    with forward_kernel.advance(geometry, old, capacity, dt, [0.]*len(old), walls,
                                conductivity=1., absolute_residual_target=heat_interval_spec.TARGET,
                                budget=budget) as owner:
        result, info = owner.value
        record = result.record()
        counts = info['small_cell_rule']
        flags = dict(no_fit=counts['faces_no_fit'], partial=counts['faces_blended_by_range'],
                     cut=counts['faces_cut_by_guard'], limited=info['limited_nonzero_faces'],
                     theta=str(info['stability']['scalar']) if 'scalar' in info['stability'] else None)
        return record, flags


def _reference(grid, n, shear, horizon):
    """End cell means and integrated outward transfers in first-owner order."""
    h = Q(1, n)
    if shear:
        initial = end = [300+(2*c['index'][1]+1)*h/2 for c in grid['cells']]
        uncertainty = 0.
    else:
        # On these two grids the only nontrivial sine is sqrt(1/2).
        def rational(x):
            return Q(*map(int, x.as_integer_ratio()))

        with gmp.context(precision=200):
            pi = gmp.const_pi()
            s = gmp.sqrt(.5)
            sine = (0, 1, 0) if n == 2 else (0, s, 1, s, 0)
            decay = gmp.exp(-pi*pi*horizon)
            averages = [n*(b-a)/pi for a, b in pairwise(sine)]
            start_x = [rational(300+a) for a in averages]
            end_x = [rational(300+a*decay) for a in averages]
            initial = [start_x[c['index'][0]] for c in grid['cells']]
            end = [end_x[c['index'][0]] for c in grid['cells']]
            transfers = [rational(x*(1-decay)/pi/n**2) for x in sine]
        uncertainty = 1e-12

    areas = (math.hypot(1, shear)/n**2, 1/n**2, 1/n**2)
    if shear:
        transfers = [a*Q(horizon)/n**2 for a in (shear, -1, 0)]
    faces = {}
    for i, cell in enumerate(grid['cells']):
        for slot, (fid, sign) in enumerate(cell['faces']):
            if fid in faces:
                faces[fid]['second'] = i
                continue
            axis = slot//2
            if shear:
                energy = sign*transfers[axis]
            else:
                energy = sign*transfers[cell['index'][0]+slot%2] if axis == 0 else 0
            faces[fid] = dict(first=i, second=None, area=areas[axis], energy=energy)
    return initial, end, faces, uncertainty


def _status(error, uncertainty):
    if uncertainty is None:
        return 'unverified'
    return 'within' if error+uncertainty <= .001 else 'outside'


def _errors(rows, uncertainty):
    """ID, absolute error, weight. Both manufactured scales are one in SI units."""
    if not rows:
        return 'unexercised'
    worst, peak, _ = max(rows, key=lambda r: r[1])
    rms = math.sqrt(math.fsum(w*e*e for _, e, w in rows)/math.fsum(w for _, _, w in rows))
    return dict(count=len(rows), rms=rms, maximum=peak, worst=worst,
                rms_status=_status(rms, uncertainty), max_status=_status(peak, uncertainty))


def _add_transfers(total, faces, record):
    if record['face_ids'] != list(faces):
        raise ValueError('physical face order changed')
    for fid, (i, j, amount) in zip(record['face_ids'], record['physical_faces'], strict=True):
        if (i, j) != (faces[fid]['first'], faces[fid]['second']):
            raise ValueError('physical face orientation changed')
        total[fid] += _q(amount)


def _classes(flags, eligible):
    # Each fixture has a single range class per horizon. Counts alone cannot locate mixed flags.
    step = flags[0]
    if any(other != step for other in flags[1:]):
        raise ValueError('face decisions changed between steps')
    counts = (step['no_fit'], step['partial'], eligible-step['no_fit']-step['partial'])
    if sorted(counts) != [0, 0, eligible] or step['cut'] or step['limited']:
        raise ValueError('mixed or flagged faces need individual labels')
    return ('unfitted', 'partial', 'full')[counts.index(eligible)]


def _compare(grid, capacity, reference, temperatures, total, horizon, flags, insulated):
    _, end, faces, uncertainty = reference
    cells = [(cell['cell_id'], float(abs(Q(t)-ref)), c)
             for cell, t, ref, c in zip(grid['cells'], temperatures, end, capacity, strict=True)]
    fluxes = [(fid, float(abs(total[fid]-f['energy']))/(horizon*f['area']), f['area'])
              for fid, f in faces.items()]
    boundary, interior, adjacent = [], [], set()
    for row in fluxes:
        face = faces[row[0]]
        if face['second'] is None:
            adjacent.add(face['first'])
            boundary.append(row)
        else:
            interior.append(row)
    eligible = interior if insulated else fluxes
    label = _classes(flags, len(eligible))
    groups = dict.fromkeys(('unfitted', 'partial', 'full', 'guard_cut', 'limited', 'power'), 'unexercised')
    all_flux = _errors(fluxes, uncertainty)
    wall_flux = _errors(boundary, uncertainty)
    inside = _errors(interior, uncertainty)
    groups[label] = inside if insulated else all_flux
    if insulated:
        groups['power'] = wall_flux
    return dict(temperature=_errors(cells, uncertainty),
                boundary_temperature=_errors([cells[i] for i in sorted(adjacent)], uncertainty),
                flux=all_flux, interior_flux=inside, boundary_flux=wall_flux, classes=groups)


def _measure(fixture, reference, horizon, steps):
    grid, _, capacity, walls, _ = fixture
    initial, _, faces, uncertainty = reference
    old = [float(t)*c for t, c in zip(initial, capacity, strict=True)]
    projection = max(abs(float(Q(e)/Q(c)-t)) for e, c, t in zip(old, capacity, initial, strict=True))
    total = dict.fromkeys(faces, Q(0))
    flags = []
    for _ in range(steps):
        record, observed = _step(fixture, old, horizon/steps)
        flags.append(observed)
        _add_transfers(total, faces, record)
        old = record['enthalpy_j']
    result = _compare(grid, capacity, reference, record['temperature_k'], total, horizon, flags, not walls)
    return dict(horizon=horizon, steps=steps, projection=projection, uncertainty=uncertainty,
                absolute_residual_target_j=heat_interval_spec.TARGET,
                flags=flags, **result)


def measurements():
    for n in (2, 4):
        for shear in (Q(1, 4), Q(0)):
            fixture = _fixture(n, shear)
            horizons = (1/64,)
            if shear:
                horizons = (2.**-22, 2.**-15, 1/64) if n == 2 else (2.**-22, 1/64)
            for horizon in horizons:
                reference = _reference(fixture[0], n, shear, horizon)
                for steps in ((1,) if shear else (1, 2)):
                    yield dict(n=n, shear=float(shear), **_measure(fixture, reference, horizon, steps))


class HeatAccuracyTests(unittest.TestCase):
    def test_controls_on_fitted_step(self):
        dt, shear = 2.**-22, Q(1, 4)
        fixture = _fixture(2, shear)
        grid, _, capacity, _, _ = fixture
        ref = _reference(grid, 2, shear, dt)
        initial, _, faces, _ = ref
        record, flags = _step(fixture, [float(t)/8 for t in initial], dt)
        self.assertEqual(_q(record['independently_supplied_absolute_residual_target']),
                         Q(heat_interval_spec.TARGET))
        total = dict.fromkeys(faces, Q(0))
        _add_transfers(total, faces, record)
        temperatures = record['temperature_k']

        def compare():
            return _compare(grid, capacity, ref, temperatures, total, dt, [flags], False)

        clean = compare()
        self.assertEqual(clean['classes']['full']['count'], 36)
        self.assertEqual(clean['interior_flux']['count']+clean['boundary_flux']['count'], 36)
        self.assertEqual(clean['flux']['max_status'], 'within')
        self.assertEqual(clean['temperature']['max_status'], 'within')
        fid = next(key for key, f in faces.items() if f['energy'] and f['second'] is not None)
        total[fid] *= -1
        temperatures[0] += .002
        changed = compare()
        self.assertEqual(changed['flux']['worst'], fid)
        self.assertEqual(changed['flux']['rms_status'], 'outside')
        self.assertEqual(changed['temperature']['rms_status'], 'within')
        self.assertEqual(changed['boundary_temperature']['max_status'], 'outside')
        face = record['physical_faces'][record['face_ids'].index(fid)]
        face[0], face[1] = face[1], face[0]
        with self.assertRaisesRegex(ValueError, 'face orientation'):
            _add_transfers(total, faces, record)
        face[0], face[1] = face[1], face[0]
        record['face_ids'].reverse()
        with self.assertRaisesRegex(ValueError, 'face order'):
            _add_transfers(total, faces, record)
        with self.assertRaisesRegex(ValueError, 'individual labels'):
            _classes([dict(flags, partial=1)], 36)

    def test_boundary_excludes_interior(self):
        grid = _sheared_grid(4, indexed=True)
        dt = 1/64
        reference = _reference(grid, 4, Q(1, 4), dt)
        _, end, faces, _ = reference
        total = {fid: f['energy'] for fid, f in faces.items()}
        temperatures = list(end)
        # Cell (1,1,1) is interior. Cell (0,1,1) touches only the lower x wall.
        temperatures[21] += Q(3, 1000)
        temperatures[5] += Q(2, 1000)
        flags = [dict(no_fit=len(faces), partial=0, cut=0, limited=0)]
        report = _compare(grid, [1/64]*64, reference, temperatures, total, dt, flags, False)
        self.assertEqual(report['temperature']['worst'], grid['cells'][21]['cell_id'])
        wall = report['boundary_temperature']
        self.assertEqual(wall['count'], 56)
        self.assertEqual(wall['worst'], grid['cells'][5]['cell_id'])
        self.assertEqual(wall['maximum'], .002)

    def test_report_separates_target_from_cosine_uncertainty(self):
        fixture = _fixture(2, Q(0))
        reference = _reference(fixture[0], 2, Q(0), 1/64)
        report = json.loads(json.dumps(_measure(fixture, reference, 1/64, 1)))
        self.assertEqual(report['absolute_residual_target_j'], heat_interval_spec.TARGET)
        self.assertEqual(report['uncertainty'], 1e-12)

    def test_reference_budget(self):
        self.assertEqual(_status(.001, 0), 'within')
        self.assertEqual(_status(.00099, .00002), 'outside')
        self.assertEqual(_status(0, None), 'unverified')


if __name__ == '__main__':
    outside = False
    for report in measurements():
        print(json.dumps(report), flush=True)
        outside |= any(report[key][stat] != 'within' for key, stat in (
            ('temperature', 'rms_status'), ('boundary_temperature', 'max_status'),
            ('flux', 'rms_status'), ('boundary_flux', 'max_status')))
    raise SystemExit(int(outside))
