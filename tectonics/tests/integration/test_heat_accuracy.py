"""#123. Offline manufactured solutions through the delivered heat step, on uniform cells."""
import argparse
from contextlib import contextmanager
from fractions import Fraction as Q
from itertools import pairwise
import json
import math
import unittest
from unittest import mock

import gmpy2 as gmp

from atlas_shared.execution.budgets import WorkBudget, _drop_preserved_workspaces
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


def _flags(info):
    if info.get('route') == 'direct_hho_k2':
        return {k: info[k] for k in ('route', 'arm', 'edited_faces', 'moving_misses')}
    counts = info['small_cell_rule']
    return dict(no_fit=counts['faces_no_fit'], partial=counts['faces_blended_by_range'],
                cut=counts['faces_cut_by_guard'], limited=info['limited_nonzero_faces'],
                theta=str(info['stability']['scalar']) if 'scalar' in info['stability'] else None)


def _step(fixture, old, dt):
    _, geometry, capacity, walls, budget = fixture
    with forward_kernel.advance(geometry, old, capacity, dt, [0.]*len(old), walls,
                                conductivity=1., absolute_residual_target=heat_interval_spec.TARGET,
                                budget=budget) as owner:
        result, info = owner.value
        return result.record(), info


def _reference(grid, n, shear, horizon):
    """End cell means and integrated outward transfers in first-owner order."""
    h = Q(1, n)
    if shear:
        initial = end = [300+(2*c['index'][1]+1)*h/2 for c in grid['cells']]
        uncertainty = 0.
    else:
        def rational(x):
            return Q(*map(int, x.as_integer_ratio()))

        with gmp.context(precision=200):
            pi = gmp.const_pi()
            if n in (2, 4):  # Preserve the original rounded ordinates exactly.
                s = gmp.sqrt(.5)
                sine = (0, 1, 0) if n == 2 else (0, s, 1, s, 0)
            else:
                sine = [0, *(gmp.sin(k*pi/n) for k in range(1, n)), 0]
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


def _classes(flags, eligible, *, allow_mixed=False):
    # Counts alone cannot locate mixed flags. The study can still report global errors.
    step = flags[0]
    if step.get('route') == 'direct_hho_k2':
        if all(f.get('arm') == 'passthrough' and not f['edited_faces'] for f in flags):
            return 'direct_hho_k2'
        return 'inward'
    if any(other != step for other in flags[1:]):
        if allow_mixed:
            return 'mixed'
        raise ValueError('face decisions changed between steps')
    counts = (step['no_fit'], step['partial'], eligible-step['no_fit']-step['partial'])
    if sorted(counts) != [0, 0, eligible] or step['cut'] or step['limited']:
        if allow_mixed:
            return 'mixed'
        raise ValueError('mixed or flagged faces need individual labels')
    if allow_mixed and step['theta'] not in (None, '1'):
        return 'guarded'
    return ('unfitted', 'partial', 'full')[counts.index(eligible)]


def _compare(grid, capacity, reference, temperatures, total, horizon, flags, insulated, *, allow_mixed=False):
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
    label = _classes(flags, len(eligible), allow_mixed=allow_mixed)
    groups = dict.fromkeys(('unfitted', 'partial', 'full', 'guard_cut', 'limited', 'power'), 'unexercised')
    all_flux = _errors(fluxes, uncertainty)
    wall_flux = _errors(boundary, uncertainty)
    inside = _errors(interior, uncertainty)
    if label in ('mixed', 'guarded'):
        groups = {label: 'unattributed'}
    else:
        groups[label] = inside if insulated else all_flux
    if insulated:
        groups['power'] = wall_flux
    result = dict(temperature=_errors(cells, uncertainty),
                  boundary_temperature=_errors([cells[i] for i in sorted(adjacent)], uncertainty),
                  flux=all_flux, interior_flux=inside, boundary_flux=wall_flux, classes=groups)
    if allow_mixed:
        result['regime'] = label
    return result


def _measure(fixture, reference, horizon, steps, *, study=False):
    grid, _, capacity, walls, _ = fixture
    initial, _, faces, uncertainty = reference
    old = [float(t)*c for t, c in zip(initial, capacity, strict=True)]
    projection = max(abs(float(Q(e)/Q(c)-t)) for e, c, t in zip(old, capacity, initial, strict=True))
    total = dict.fromkeys(faces, Q(0))
    flags = []
    for _ in range(steps):
        record, observed = _step(fixture, old, horizon/steps)
        flags.append(_flags(observed))
        _add_transfers(total, faces, record)
        old = record['enthalpy_j']
    temperatures = record['temperature_k']
    result = _compare(grid, capacity, reference, temperatures, total, horizon, flags, not walls,
                      allow_mixed=study)
    report = dict(horizon=horizon, steps=steps, projection=projection, uncertainty=uncertainty,
                  absolute_residual_target_j=heat_interval_spec.TARGET, flags=flags, **result)
    if study:
        return report, (temperatures, [float(total[fid])/(horizon*f['area']) for fid, f in faces.items()])
    return report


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


def _unfitted_discrete_check(n, reference, case, fields):
    """Compare every delivered value with the insulated two-point mode at finite M."""
    if case['regime'] != 'unfitted' or case['uncertainty'] is None:
        return dict(attribution='unresolved')
    horizon, steps = case['horizon'], case['steps']
    angle = math.pi/(2*n)
    sinc = math.sin(angle)/angle
    lam = (2*n*math.sin(angle))**2
    a = math.exp(-horizon*math.pi**2)
    b = math.exp(-steps*math.log1p(horizon*lam/steps))
    c = math.exp(-horizon*lam)

    initial, _, faces, _ = reference
    temperatures, fluxes = fields
    t_error = max(abs(t-(300+b*float(x-300))) for t, x in zip(temperatures, initial, strict=True))
    # The continuous integral contains the same signed sine and area factor.
    ratio = (1-b)/((1-a)*horizon)
    flux_error = max(abs(q-ratio*float(f['energy'])/f['area'])
                     for q, f in zip(fluxes, faces.values(), strict=True))
    result = dict(max_abs_diff_vs_discrete_t_k=t_error, max_abs_diff_vs_discrete_flux_w_m2=flux_error,
                  attribution='unresolved')
    if max(t_error, flux_error) > 1e-12:
        return result

    def norms(decay_error):
        t = abs(decay_error)*sinc
        q = abs(decay_error)/(math.pi*horizon)
        return dict(temperature_rms=t/math.sqrt(2), boundary_temperature_max=t*math.cos(angle),
                    flux_rms=q*math.sqrt(n/(6*(n+1))), interior_flux_rms=q*math.sqrt(n/(6*(n-1))),
                    interior_flux_max=q)  # All grids in the study have a face at x=1/2.

    result.update(attribution='two_point', discrete_decomposition=dict(
        spatial=norms(c-a), temporal=norms(b-c), total=norms(b-a)))
    return result


def _rms_difference(left, right):
    # Within each orthogonal grid all capacities are equal and all face areas are equal.
    return math.sqrt(math.fsum(float(a-b)**2 for a, b in zip(left, right, strict=True))/len(left))


def _rate(cases, coarse, fine, *, flux=False, relative=False):
    regimes = {row['regime'] for row in cases}
    if len(regimes) != 1:
        reason = 'regime change'
    elif cases[0]['regime'] not in ('unfitted', 'full', 'direct_hho_k2'):
        reason = cases[0]['regime']
    elif any(row['uncertainty'] is None for row in cases):
        reason = 'unverified'
    else:
        if flux:
            floor = max(1e-12, *(row.get('flux_uncertainty', row['uncertainty']) for row in cases))
        else:
            floor = max(1e-13, *(max(row['projection'], row['uncertainty']) for row in cases))
        # The floor has units of K, so apply it before dividing by the exact change.
        errors = [row['temperature']['rms'] for row in cases] if relative else (coarse, fine)
        if min(errors) > floor:
            return dict(rate=math.log2(coarse/fine))
        reason = 'zero or noise floor'
    return dict(rate=None, suppressed_reason=reason)


def _spatial_rates(left, right):
    pair = (left, right)
    rates = {}
    for name, stat in (('temperature', 'rms'), ('boundary_temperature', 'maximum'),
                       ('flux', 'rms'), ('interior_flux', 'rms'), ('interior_flux', 'maximum')):
        rates[name+'_'+stat] = _rate(pair, left[name][stat], right[name][stat], flux='flux' in name)
    if 'relative_temperature_change' in left:
        rates['relative_temperature_change'] = _rate(
            pair, left['relative_temperature_change'], right['relative_temperature_change'], relative=True)
    return dict(n=[left['n'], right['n']], horizon=left['horizon'], steps=left['steps'], **rates)


def cosine_convergence_study(*, fitted_n8=False):
    """Apparent orders on matched grids and horizons. Only the previous fields stay live."""
    cases, discrete, temporal, spatial = [], [], [], []
    by_grid = {}
    for n, counts in ((2, (1, 2, 4, 8, 16, 32)), (4, (1, 2, 4, 8, 16, 32, 64)), (8, (16, 32))):
        fixture = _fixture(n, Q(0))
        schedules = [(1/64, counts)]
        if n < 8 or fitted_n8:
            schedules.append((2.**-22, (1,)))
        if n == 4:
            schedules.append((2.**-13, (1,)))
        for horizon, ladder in schedules:
            reference = _reference(fixture[0], n, Q(0), horizon)
            previous = None
            for steps in ladder:
                case, fields = _measure(fixture, reference, horizon, steps, study=True)
                key = dict(n=n, horizon=horizon, steps=steps)
                case.update(n=n, shear=0.)
                if horizon == 2.**-22:
                    change = _rms_difference(reference[1], reference[0])
                    case['relative_temperature_change'] = case['temperature']['rms']/change
                    for metric in ('temperature', 'boundary_temperature'):
                        for status in ('rms_status', 'max_status'):
                            case[metric][status] = 'diagnostic'
                discrete.append(key | _unfitted_discrete_check(n, reference, case, fields))
                if previous is not None:
                    diff = [_rms_difference(x, y) for x, y in zip(previous, fields, strict=True)]
                    case['difference_from_coarser_time_grid'] = dict(temperature_k=diff[0], flux_w_m2=diff[1])
                    if steps >= 4*ladder[0]:
                        triple = (cases[-2], cases[-1], case)
                        last = cases[-1]['difference_from_coarser_time_grid']
                        temporal.append(dict(n=n, horizon=horizon, steps=[steps//4, steps//2, steps],
                                             temperature=_rate(triple, last['temperature_k'], diff[0]),
                                             flux=_rate(triple, last['flux_w_m2'], diff[1], flux=True)))
                previous = fields
                if steps in (16, 32) or horizon == 2.**-22:
                    left = by_grid.get((n//2, horizon, steps))
                    if left is not None:
                        spatial.append(_spatial_rates(left, case))
                    by_grid[n, horizon, steps] = case
                cases.append(case)
    return dict(cases=cases, discrete_checks=discrete, temporal_rates=temporal, spatial_rates=spatial)


def _outside(report):
    return any(report[key][stat] not in ('within', 'diagnostic') for key, stat in (
        ('temperature', 'rms_status'), ('boundary_temperature', 'max_status'),
        ('flux', 'rms_status'), ('boundary_flux', 'max_status')))


class HeatAccuracyTests(unittest.TestCase):
    def test_direct_step_meters_high_and_inward_work(self):
        from atlas_tectonics._private.integration.heat import hho_k2_finish, hho_k2_solver

        fixture = _fixture(2, Q(0))
        budget = fixture[-1]
        meter = forward_kernel.METER
        if not (meter.supported(budget) and meter.fits(budget)):
            self.skipTest('requires a supported heat process meter that fits the fixture budget')
        entry = budget.reserved_bytes
        burst = meter.burst
        charges = []

        @contextmanager
        def tracked(caller, count):
            with burst(caller, count):
                active = meter.active(caller, forward_kernel.METER_POLICY)
                if active is not None:
                    self.assertIs(caller, budget)
                    self.assertEqual(len(active.bursts), 1)
                    charges.append(active.bursts[0][0])
                yield

        class LimitReached(Exception):
            pass

        def stop_at_limit(*args):
            raise LimitReached

        # Stop inside the real inward reservation, before numerical steering.
        with mock.patch.object(meter, 'burst', tracked), \
                mock.patch.object(hho_k2_solver, 'splu', wraps=hho_k2_solver.splu) as factor, \
                mock.patch.object(hho_k2_finish._Finish, '_limited', stop_at_limit):
            try:
                _step(fixture, [50.]+[37.5]*7, 2.**-12)
            except LimitReached as error:
                _drop_preserved_workspaces(error)
            else:
                self.fail('hot corner did not reach inward limiting')
        self.assertTrue(meter.settle(budget, forward_kernel.METER_POLICY))
        # Twelve interior faces, six modes each, five coupled faces per row.
        rows = 12*6
        nnz = rows*5*6
        # Eight cells, twelve pairs. Charge incidence and its sorting workspace together.
        cells, pairs = 8, 12
        incidence = 8*(cells+1) + 8*pairs + 8*cells + 48*pairs
        # Two squares per pair, pivots, inverse, null candidate and pair offsets.
        build = 2*pairs*6**2*8 + (4+4+8)*rows + 16*pairs + 65536 + (16 << 20)
        packed = 8*rows  # One retained mode per pair.
        # Six faces a cell: assembled blocks of width 10+6*6, local factors of length 10+6*3.
        assembled = 8*cells*46**2
        local_blocks = 12*cells*28 + 8*cells*28**2
        correction = 8*pairs*6**2
        coarse = factor.call_args.args[0]
        # Each resident sparse store is charged once when committed and once when filled.
        self.assertEqual(charges, [assembled, 4*nnz, 4*nnz, local_blocks, 8*nnz, 8*nnz, correction,
                                   incidence, build, packed,
                                   128*coarse.nnz+1024*coarse.shape[0], 384*8**2+65536*8])
        self.assertEqual(budget.reserved_bytes, entry)
        del fixture
        self.assertEqual(budget.reserved_bytes, 0)

    def test_hot_corner_issues_at_300_k(self):
        fixture = _fixture(2, Q(0))
        budget = fixture[-1]
        entry = budget.reserved_bytes
        record, info = _step(fixture, [50.]+[37.5]*7, 2.**-12)
        self.assertEqual((info['route'], info['arm']), ('direct_hho_k2', 'issued_F'))
        self.assertGreater(info['edited_faces'], 0)
        self.assertTrue(info['issued_1A'] and info['active_ok'])
        self.assertEqual(info['decay'], [True]*3)
        self.assertTrue(record['exact_bounds_pass'] and record['projected_public_bounds_pass'])
        self.assertEqual(budget.reserved_bytes, entry)
        del fixture
        self.assertEqual(budget.reserved_bytes, 0)

    def test_temperature_wall_low_refusal_stops_before_issue(self):
        from atlas_tectonics._private.integration.heat import finish_issue_owned
        fixture = _fixture(2, Q(1, 4))
        budget = fixture[-1]
        entry = budget.reserved_bytes
        refusal = ValueError('LOW ledger admission')
        with mock.patch.object(forward_kernel.LOW, 'solve', side_effect=refusal) as low, \
                mock.patch.object(finish_issue_owned, 'issue', side_effect=AssertionError) as issue:
            try:
                _step(fixture, [37.5]*8, 2.**-22)
            except ValueError as error:
                self.assertIs(error, refusal)
                _drop_preserved_workspaces(error)
            else:
                self.fail('accepted a refused LOW')
            low.assert_called_once()
            issue.assert_not_called()
            low.reset_mock(side_effect=True)
        del low, refusal
        self.assertTrue(forward_kernel.METER.settle(budget, forward_kernel.METER_POLICY))
        self.assertEqual(budget.reserved_bytes, entry)
        del fixture
        self.assertEqual(budget.reserved_bytes, 0)

    def test_controls_on_fitted_step(self):
        dt, shear = 2.**-22, Q(1, 4)
        fixture = _fixture(2, shear)
        grid, _, capacity, _, _ = fixture
        ref = _reference(grid, 2, shear, dt)
        initial, _, faces, _ = ref
        record, info = _step(fixture, [float(t)/8 for t in initial], dt)
        flags = _flags(info)
        self.assertEqual(_q(record['independently_supplied_absolute_residual_target']),
                         Q(heat_interval_spec.TARGET))
        total = dict.fromkeys(faces, Q(0))
        _add_transfers(total, faces, record)
        temperatures = record['temperature_k']

        def compare():
            return _compare(grid, capacity, ref, temperatures, total, dt, [flags], False)

        clean = compare()
        self.assertEqual(clean['classes']['direct_hho_k2']['count'], 36)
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
            _classes([dict(no_fit=0, partial=1, cut=0, limited=0)], 36)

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

    def test_cosine_reference_arbitrary_n(self):
        # One line of cells with just the x faces suffices for the reference.
        for n in (2, 3, 4, 5, 6, 8):
            grid = dict(cells=[dict(index=(i, 0, 0), faces=[(i, -1), (i+1, 1)]) for i in range(n)])
            start, end, faces, _ = _reference(grid, n, Q(0), 1/64)
            energy = [f['energy'] for f in faces.values()]
            self.assertEqual((energy[0], energy[-1]), (0, 0))
            for i in range(n):
                self.assertLess(abs(end[i]+end[-1-i]-600), 1e-50)
                self.assertLess(abs(energy[i]-energy[n-i]), 1e-50)
            with gmp.context(precision=200):
                pi = gmp.const_pi()
                decay = gmp.exp(-pi*pi/64)
                if n in (2, 4):
                    s = gmp.sqrt(.5)
                    old = (0, 1, 0) if n == 2 else (0, s, 1, s, 0)
                    means = [n*(b-a)/pi for a, b in pairwise(old)]
                    self.assertEqual(start, [300+a for a in means])
                    self.assertEqual(end, [300+a*decay for a in means])
                    self.assertEqual(energy, [x*(1-decay)/pi/n**2 for x in old])
                if n in (6, 8):
                    ordinate = .5 if n == 6 else gmp.sqrt(2-gmp.sqrt(2))/2
                    self.assertLess(abs(energy[1]*pi*n**2/(1-decay)-ordinate), 1e-50)

    def test_discrete_unfitted_closed_form(self):
        fixture = _fixture(2, Q(0))
        ref = _reference(fixture[0], 2, Q(0), 1/64)
        for steps in (1, 2):
            # The two-point eigenmode checks the legacy operator only.
            with mock.patch.object(forward_kernel, '_direct_boundary', return_value=False):
                row, fields = _measure(fixture, ref, 1/64, steps, study=True)
            result = _unfitted_discrete_check(2, ref, row, fields)
            self.assertEqual(result['attribution'], 'two_point')
            total = result['discrete_decomposition']['total']
            for metric in ('temperature', 'flux', 'interior_flux'):
                self.assertAlmostEqual(total[metric+'_rms'], row[metric]['rms'], delta=1e-12)
        fields[1][:] = [-q for q in fields[1]]
        self.assertEqual(_unfitted_discrete_check(2, ref, row, fields)['attribution'], 'unresolved')

    def test_rate_suppression_and_mixed_controls(self):
        flag = dict(no_fit=12, partial=0, cut=0, limited=0, theta='1')
        row = dict(regime='unfitted', projection=1e-14, uncertainty=1e-12)
        pair = [row, row]
        self.assertEqual(_rate(pair, 4, 1)['rate'], 2)
        self.assertIsNone(_rate(pair, 0, 0)['rate'])
        self.assertIsNone(_rate(pair, 1, 1e-13, flux=True)['rate'])
        self.assertIsNone(_rate([row, dict(row, uncertainty=None)], 1, .5)['rate'])
        self.assertIsNone(_rate([row, row, dict(row, regime='full')], 1, .5)['rate'])
        for changes in (dict(no_fit=0, partial=12), dict(theta='1/2'), dict(no_fit=6, partial=6),
                        dict(cut=1), dict(limited=1)):
            label = _classes([dict(flag, **changes)], 12, allow_mixed=True)
            self.assertIsNone(_rate([dict(row, regime=label)]*2, 1, .5)['rate'])
        grid = _sheared_grid(2, Q(0), indexed=True)
        ref = _reference(grid, 2, Q(0), 1/64)
        args = (grid, [1/8]*8, ref, ref[1], {k: v['energy'] for k, v in ref[2].items()},
                1/64, [dict(flag, no_fit=6, partial=6)], True)
        with self.assertRaisesRegex(ValueError, 'individual labels'):
            _compare(*args)
        mixed = _compare(*args, allow_mixed=True)
        self.assertEqual(mixed['classes']['mixed'], 'unattributed')
        self.assertEqual(mixed['flux']['rms'], 0)

    def test_reference_budget(self):
        self.assertEqual(_status(.001, 0), 'within')
        self.assertEqual(_status(.00099, .00002), 'outside')
        self.assertEqual(_status(0, None), 'unverified')


def _main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--convergence', action='store_true', help='Run the cosine refinement study.')
    parser.add_argument('--fitted-n8', action='store_true', help='Include the expensive 512-cell fitted step.')
    args = parser.parse_args()
    if args.fitted_n8 and not args.convergence:
        parser.error('--fitted-n8 requires --convergence')
    if args.convergence:
        from atlas_tectonics._private.integration.heat import functionals_parallel
        functionals_parallel.configure(workers=1)
        study = cosine_convergence_study(fitted_n8=args.fitted_n8)
        print(json.dumps(study), flush=True)
        return int(any(map(_outside, study['cases'])))
    outside = False
    for report in measurements():
        print(json.dumps(report), flush=True)
        outside |= _outside(report)
    return int(outside)


if __name__ == '__main__':
    raise SystemExit(_main())
