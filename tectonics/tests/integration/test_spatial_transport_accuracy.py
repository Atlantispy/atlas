"""Fixed-topology one-dimensional transport, including exact finite-stock accounts."""
import argparse
from contextlib import nullcontext
from decimal import localcontext
from fractions import Fraction as Q
import json
import math
from time import perf_counter
import unittest
from unittest import mock

import numpy as np

from threadpoolctl import threadpool_limits

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.coupling import spatial_transport as ST
from atlas_tectonics.integration.coupling.spatial_ale import _stock_physical_key
from atlas_tectonics.integration.coupling.spatial_reservoir import PreparedFiniteStocks
from atlas_tectonics.integration.coupling.spatial_transport import PreparedSpatialTransport
from atlas_tectonics.integration.geometry import dual_measures as DM
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
if __package__ == 'integration':
    from fixtures.differential_fixtures import SEEDED, assert_seeded_run
else:
    from ..fixtures.differential_fixtures import SEEDED, assert_seeded_run


# The ramp travels as signed enthalpy. Report its positive normalised profile.
_INLET = {'cosine': 0, 'step': 1, 'enthalpy_j': -1}
_NONNEGATIVE = ('cosine', 'step')


def _primitive(name, x):
    if name == 'cosine':
        y = min(.4, max(0., x-.1))
        return y/2-math.sin(5*math.pi*y)/(10*math.pi)
    if name == 'step':
        return min(x, 0)
    y = min(Q(3, 10), max(0, x-Q(1, 10)))
    return -(min(x, Q(1, 10))+y-y*y*Q(5, 3))


def _means(name, n, shift=0):
    edges = [_primitive(name, Q(i, n)-shift) for i in range(n+1)]
    return [float((b-a)*n) for a, b in zip(edges, edges[1:], strict=False)]


def _width(values):
    def position(level):
        for i, (a, b) in enumerate(zip(values, values[1:], strict=False)):
            if a >= level >= b and a > b:
                return (i+.5+(a-level)/(a-b))/len(values)
    left, right = position(.9), position(.1)
    return None if left is None or right is None else right-left


def _advance(graph, stocks, budget, *, stock_keys=None, equivariant=False):
    bounds = {k: sum(map(abs, v))/10**10 for k, v in stocks.items()}
    with PreparedSpatialTransport(graph, budget=budget, stock_keys=stock_keys) as operator:
        if operator._equivariant != equivariant:
            raise AssertionError('unexpected physical ordering route')
        return operator.advance(stocks, state_id='chain', source_stage_id='flow',
                                max_projection_errors=bounds, nonnegative_fields=_NONNEGATIVE)


def _inventory(key, side, volume):
    inlet = key == 'src'
    return dict(stock_id=key, kind='source' if inlet else 'sink',
                lineage=dict(kind='finite-basal-reservoir', reservoir=dict(side=side)),
                volume_m3=_enc(volume),
                exact={k: _enc(volume*v if inlet else 0) for k, v in _INLET.items()})


def _raw(graph, src, sink, q, ordered):
    cells = list(graph['cells'])
    first, last = cells[0]['cell_id'], cells[-1]['cell_id']
    for key, index, v, delta in (('src', 0, src, -q), ('snk', len(cells)+1, sink, q)):
        cells.append(dict(cell_id=key, kind='collar', index=index if ordered else None,
                          start_volume_m3=_enc(v), end_volume_m3=_enc(v+delta)))
    edges = graph['transfers']+[
        dict(face_id='in', donor='src', receiver=first, volume_m3=_enc(q)),
        dict(face_id='out', donor=last, receiver='snk', volume_m3=_enc(q))]
    balance = {c['cell_id']: _q(c['start_volume_m3'])-_q(c['end_volume_m3']) for c in cells}
    for edge in edges:
        balance[edge['donor']] -= _q(edge['volume_m3'])
        balance[edge['receiver']] += _q(edge['volume_m3'])
    if any(balance.values()):
        raise AssertionError('raw chain violates geometric conservation')
    return dict(cells=cells, transfers=edges)


def _case(n, steps, nu, route='ordered'):
    budget = WorkBudget(256 << 20)
    volume = Q(1, n**3)
    q = volume*nu
    ids = [str(i) for i in range(n)]
    graph = dict(cells=[dict(cell_id=k, kind='collar', index=i+1, start_volume_m3=_enc(volume),
                             end_volume_m3=_enc(volume)) for i, k in enumerate(ids)],
                 transfers=[dict(face_id=k, donor=k, receiver=j, volume_m3=_enc(q))
                            for k, j in zip(ids, ids[1:], strict=False)])
    finite = route == 'finite'
    exact = {k: _means(k, n) for k in _INLET}
    stocks = {k: [Q(c)*volume for c in values] for k, values in exact.items()}
    keys = None
    if finite:
        inventory = [_inventory('src', 'x0', steps*q), _inventory('snk', 'x1', Q(0))]
        keys = {'finite-stock:'+row['stock_id']: _stock_physical_key(row['lineage']) for row in inventory}
        exchanges = [dict(stock_id=k, physical_cell_id=i, direction=d, face_id=f,
                          volume_m3=_enc(q), physical_certificate_id='analytic chain')
                     for k, i, d, f in [('src', ids[0], 'supply', 'in'), ('snk', ids[-1], 'export', 'out')]]
    else:
        for k, values in stocks.items():
            values.extend([steps*q*_INLET[k], Q(0)])
    diagnostics = {k: dict(max_discrete=0., minimum=1., maximum=0., inlet=0., outflow=0.,
                           discrete_outflow=0., max_account=0., refinements=0, bounded=True) for k in _INLET}
    iterations = 0
    r = float(nu)
    with (PreparedFiniteStocks('chain', inventory, field_names=tuple(_INLET),
                               nonnegative_fields=_NONNEGATIVE, budget=budget) if finite else nullcontext()) as owner:
        if finite:
            state = owner.initial()
        for s in range(steps):
            if finite:
                proposal = owner.prepare(state, graph, stocks, exchanges,
                                         source_stage_id='flow', transport_parent_id='chain')
                augmented, old = proposal._transport_inputs()
            else:
                augmented, old = _raw(graph, (steps-s)*q, s*q, q, route == 'ordered'), stocks
            result = _advance(augmented, old, budget, stock_keys=keys,
                              equivariant=route == 'equivariant')
            record = result.record()
            if finite:
                successor = owner.finish_record(proposal, result, _result_record=record)
                state = owner.restore(successor)
            iterations += record['krylov_iterations']
            at = {k: i for i, k in enumerate(record['cell_ids'])}
            faces = augmented['transfers']
            indices = [(at[f['donor']], at[f['receiver']]) for f in faces]
            ports = {f['face_id']: j for j, f in enumerate(faces) if f['face_id'] in ('in', 'out')}
            for name, d in diagnostics.items():
                new = list(map(_q, record['exact_stocks'][name]))
                moved = list(map(_q, record['exact_face_transfers'][name]))
                accounts = [a-b for a, b in zip(old[name], new, strict=True)]
                for (i, j), value in zip(indices, moved, strict=True):
                    accounts[i] -= value
                    accounts[j] += value
                if accounts != list(map(_q, record['exact_projection_accounts'][name])):
                    raise AssertionError('unaccounted local stock change')
                d['max_account'] = max(d['max_account'], float(max(map(abs, accounts))))
                d['refinements'] += record['field_errors'][name].get('componentwise_refinements', 0)
                d['inlet'] += float(moved[ports['in']])
                d['outflow'] += float(moved[ports['out']])
                values = [new[at[k]] for k in ids]
                stocks[name] = values if finite else values+[new[at['src']], new[at['snk']]]
                previous = _INLET[name]
                for i, a in enumerate(exact[name]):
                    exact[name][i] = previous = (a+r*previous)/(1+r)
                d['discrete_outflow'] += float(q)*previous
                sign = -1 if name == 'enthalpy_j' else 1
                d['bounded'] &= all(0 <= sign*v <= volume for v in values)
                profile = [sign*float(v/volume) for v in values]
                d['minimum'] = min(d['minimum'], min(profile))
                d['maximum'] = max(d['maximum'], max(profile))
                d['max_discrete'] = max(d['max_discrete'], max(abs(a-sign*b) for a, b in
                                                               zip(profile, exact[name], strict=True)))
                if s+1 == steps:
                    travel = steps*nu/n
                    errors = [a-sign*b for a, b in zip(profile, _means(name, n, travel), strict=True)]
                    d.update(mae=math.fsum(map(abs, errors))/n,
                             rms=math.sqrt(math.fsum(v*v for v in errors)/n),
                             ideal_inlet=float(steps*q)*_INLET[name],
                             continuum_outflow=float((_primitive(name, 1)-_primitive(name, 1-travel))/n**2),
                             first=profile[0])
                    if name != 'cosine':
                        d['width_10_90'] = _width(profile)
    step = diagnostics['step']
    step['first_expected'] = 1-(1+r)**(-steps)
    return dict(n=n, steps=steps, nu=r, travel=float(steps*nu/n), route=route,
                front_on_grid=steps*nu <= n and (steps*nu).denominator == 1,
                fields=diagnostics, iterations=iterations, peak_reserved_bytes=budget.peak_reserved_bytes)


def _passed(row):
    return all(d['max_discrete'] <= 1e-12 for d in row['fields'].values())


class Chain(unittest.TestCase):
    def test_routes(self):
        with threadpool_limits(1):
            for route in ('ordered', 'equivariant', 'finite'):
                with self.subTest(route=route):
                    row = _case(16, 2, Q(1), route)
                    self.assertTrue(_passed(row), row)
                    self.assertAlmostEqual(row['fields']['step']['first'], .75, delta=1e-12)


def _mesh_pt(coords):
    return [_enc(Q(v)) for v in coords]


def _make_mesh(cell_specs, face_pairs):
    """Build an atlas.source-bound-exterior-thermal-mesh.v1 dict for tests."""
    cells = []
    for spec in cell_specs:
        cid = spec['cell_id']
        row = dict(
            cell_id=cid,
            logical_cell_id=spec.get('logical_cell_id', cid),
            kind=spec.get('kind', 'exterior'),
            volume_m3=_enc(Q(spec.get('volume_m3', 1))),
            centroid_m=_mesh_pt(spec['centroid_m']),
            faces=[],
        )
        if 'volume_centroid_m' in spec:
            row['volume_centroid_m'] = _mesh_pt(spec['volume_centroid_m'])
        if 'metric_point_kind' in spec:
            row['metric_point_kind'] = spec['metric_point_kind']
        cells.append(row)
    by_id = {c['cell_id']: c for c in cells}
    faces = []
    for idx, (a, b) in enumerate(face_pairs):
        fid = f'mesh-face-{idx}'
        faces.append(dict(
            face_id=fid,
            owners=[a, b],
            kind='interior',
            centroid_m=_mesh_pt((0, 0, 0)),
            area_vector_m2=_mesh_pt((1, 0, 0)),
            vertices_m=[],
        ))
        by_id[a]['faces'].append([fid, 1])
        by_id[b]['faces'].append([fid, -1])
    return dict(schema='atlas.source-bound-exterior-thermal-mesh.v1', cells=cells, faces=faces)


def _step_offset(values, n, target_pos):
    for i, (a, b) in enumerate(zip(values, values[1:], strict=False)):
        if a >= .5 >= b and a > b:
            return (i + .5 + (a - .5) / (a - b)) / n - target_pos
    return math.nan


def _run_chain_plm(field_name, n, steps, nu, stop_steps=()):
    """Fixed-geometry multi-step PLM run on a straight chain with constant inlet."""
    budget = WorkBudget(256 << 20)
    volume = Q(1, n**3)
    h = Q(1, n)
    q = volume * nu
    ids = [str(i) for i in range(n)]
    inlet_val = _INLET[field_name]
    total_src = steps * q
    # src holds fixed V_start=1, V_end=1-q and receives constant inlet_val*V_src each step.
    cells = [dict(cell_id=k, kind='collar', index=i + 1,
                  start_volume_m3=_enc(volume), end_volume_m3=_enc(volume))
             for i, k in enumerate(ids)]
    cells.append(dict(cell_id='src', kind='inventory', index=0,
                      start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1) - q)))
    cells.append(dict(cell_id='snk', kind='inventory', index=n + 1,
                      start_volume_m3=_enc(Q(0)), end_volume_m3=_enc(q)))
    transfers = [
        dict(face_id='in', donor='src', receiver=ids[0], volume_m3=_enc(q)),
        dict(face_id='out', donor=ids[-1], receiver='snk', volume_m3=_enc(q)),
    ]
    tgeom = {}
    mesh_cells = [dict(cell_id=k, kind='collar', volume_m3=volume,
                       centroid_m=((Q(i) + Q(1, 2)) * h, Q(0), Q(0)))
                  for i, k in enumerate(ids)]
    mesh_faces = [(ids[i], ids[i + 1]) for i in range(n - 1)]
    for i in range(n - 1):
        fid = f'f-{i}'
        xf = (Q(i + 1) * h, Q(0), Q(0))
        transfers.append(dict(face_id=fid, donor=ids[i], receiver=ids[i + 1], volume_m3=_enc(q)))
        tgeom[fid] = dict(
            kind='collar_box',
            uniform_normal_velocity=True,
            face_centre_m=[_enc(c) for c in xf],
            displacement_m=[_enc(nu * h), _enc(0), _enc(0)],
            face_bounds_m=[[_enc(xf[0]), _enc(-h), _enc(-h)], [_enc(xf[0]), _enc(h), _enc(h)]],
        )
    graph = dict(cells=cells, transfers=transfers)
    mesh = _make_mesh(mesh_cells, mesh_faces)
    init_profile = _means(field_name, n)
    cur = [Q(c) * volume for c in init_profile]
    bound = {field_name: max(Q(1), total_src) / 10**9}
    max_f_nb = max_f_db = max_s_nb = max_s_db = 0
    max_f_bytes = 0
    max_abs_signed = Q(0)
    max_abs_sum = Q(0)
    stops = {}
    with PreparedSpatialTransport(
        graph, budget=budget, method='conservative-plm',
        start_mesh=mesh, transfer_geometry=tgeom,
    ) as op:
        for s in range(1, steps + 1):
            old = {field_name: cur + [Q(inlet_val), Q(0)]}
            res = op.advance(old, state_id=f's{s}', source_stage_id='flow',
                             max_projection_errors=bound, nonnegative_fields=(field_name,))
            rec = res.record()
            fe = rec['field_errors'][field_name]
            max_f_nb = max(max_f_nb, fe['max_transfer_bits'][0])
            max_f_db = max(max_f_db, fe['max_transfer_bits'][1])
            max_s_nb = max(max_s_nb, fe['max_stock_bits'][0])
            max_s_db = max(max_s_db, fe['max_stock_bits'][1])
            max_f_bytes = max(max_f_bytes, fe['encoded_transfer_bytes_est'])
            max_abs_signed = max(max_abs_signed, abs(_q(fe['signed_total_projection'])))
            max_abs_sum = max(max_abs_sum, _q(fe['sum_absolute_local_and_binary_residual']))
            new_all = list(map(_q, rec['exact_stocks'][field_name]))
            cur = new_all[:n]
            if s in stop_steps or s == steps:
                travel = s * nu / n
                profile = [float(v / volume) for v in cur]
                ref = _means(field_name, n, travel)
                errs = [a - b for a, b in zip(profile, ref, strict=True)]
                ref_norm = math.sqrt(math.fsum(r * r for r in ref))
                l2_rel = math.sqrt(math.fsum(e * e for e in errs)) / ref_norm
                span = max(ref) - min(ref)
                linf_rel = max(map(abs, errs)) / span
                swept = float(travel * n)
                l1_swept = math.fsum(map(abs, errs)) / swept
                overshoot = max(0., max(profile) - max(ref), min(ref) - min(profile))
                exact_min = min(cur)
                exact_max = max(cur)
                stops[s] = dict(
                    travel=float(travel),
                    l2_rel=l2_rel,
                    linf_rel=linf_rel,
                    l1_over_swept=l1_swept,
                    offset_over_travel=(_step_offset(profile, n, float(travel)) / float(travel)
                                        if field_name == 'step' else None),
                    width_10_90=_width(profile) if field_name == 'step' else None,
                    overshoot=overshoot,
                    exact_in_unit=exact_min >= 0 and exact_max <= volume,
                    max_transfer_bits=[max_f_nb, max_f_db],
                    max_stock_bits=[max_s_nb, max_s_db],
                    max_encoded_transfer_bytes_est=max_f_bytes,
                    max_abs_signed_residual=float(max_abs_signed),
                    max_abs_sum_residual=float(max_abs_sum),
                    peak_reserved_bytes=budget.peak_reserved_bytes,
                )
    return stops


def _plm_chain_measurements():
    """Manual long-chain PLM measurements (T1 cosine N=160/320, T3 sharp step N=320)."""
    r160 = _run_chain_plm('cosine', 160, 1600, Q(1, 50))[1600]
    r320 = _run_chain_plm('cosine', 320, 3200, Q(1, 50))[3200]
    order = math.log2(r160['l2_rel'] / r320['l2_rel'])
    print('T1_COSINE_160', json.dumps(r160), flush=True)
    print('T1_COSINE_320', json.dumps(dict(r320, l2_order=order)), flush=True)
    if not (r160['exact_in_unit'] and r320['exact_in_unit']):
        raise AssertionError('cosine bell left exact unit interval')
    if r160['overshoot'] != 0.0 or r320['overshoot'] != 0.0:
        raise AssertionError('cosine bell overshot')
    if r320['l2_rel'] > 0.0012 or r320['linf_rel'] > 0.0030:
        raise AssertionError(f'cosine bell exceeded error limits: {r320}')
    stops = _run_chain_plm('step', 320, 3200, Q(1, 50), stop_steps=(1600, 3200))
    for label, step_no in (('L_trav_0.1', 1600), ('L_trav_0.2', 3200)):
        row = stops[step_no]
        print(f'T3_{label}', json.dumps(row), flush=True)
        if row['overshoot'] != 0.0 or not row['exact_in_unit']:
            raise AssertionError(f'sharp step failed bounds at {label}: {row}')


class Stage1PLM(unittest.TestCase):
    def test_t1_scalar_limiter(self):
        with threadpool_limits(1):
            # Exact (0, 1, 6) scalar limiter check at nu = 1/2, B = 53.
            nu = Q(1, 2)
            cells = [
                dict(cell_id='0', kind='collar', index=1, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='1', kind='collar', index=2, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='2', kind='collar', index=3, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='src', kind='inventory', index=0, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1, 2))),
                dict(cell_id='snk', kind='inventory', index=4, start_volume_m3=_enc(Q(0)), end_volume_m3=_enc(Q(1, 2))),
            ]
            transfers = [
                dict(face_id='in', donor='src', receiver='0', volume_m3=_enc(nu)),
                dict(face_id='01', donor='0', receiver='1', volume_m3=_enc(nu)),
                dict(face_id='12', donor='1', receiver='2', volume_m3=_enc(nu)),
                dict(face_id='out', donor='2', receiver='snk', volume_m3=_enc(nu)),
            ]
            mesh = _make_mesh(
                [dict(cell_id=str(i), kind='collar', volume_m3=Q(1), centroid_m=(Q(i), Q(0), Q(0))) for i in range(3)],
                [('0', '1'), ('1', '2')],
            )
            tgeom = {
                fid: dict(
                    kind='collar_box', uniform_normal_velocity=True,
                    face_centre_m=[_enc(Q(i) + Q(1, 2)), _enc(0), _enc(0)],
                    displacement_m=[_enc(nu), _enc(0), _enc(0)],
                    face_bounds_m=[[_enc(Q(i) + Q(1, 2)), _enc(-1), _enc(-1)], [_enc(Q(i) + Q(1, 2)), _enc(1), _enc(1)]],
                )
                for i, fid in enumerate(('01', '12'))
            }
            budget = WorkBudget(64 << 20)
            with PreparedSpatialTransport(
                dict(cells=cells, transfers=transfers), budget=budget,
                method='conservative-plm', start_mesh=mesh, transfer_geometry=tgeom,
            ) as op:
                res = op.advance(
                    {'c': [Q(0), Q(1), Q(6), Q(0), Q(0)]},
                    state_id='lim', source_stage_id='flow',
                    max_projection_errors={'c': Q(1, 10**12)}, nonnegative_fields=('c',),
                )
            rec = res.record()
            self.assertEqual(rec['schema'], 'atlas.spatial-conservative-transport.v2')
            self.assertEqual(rec['geometry_binding']['limiter_bits'], 53)
            moved_12 = _q(rec['exact_face_transfers']['c'][2])
            swept_c = moved_12 / nu
            rem_c = (Q(1) - moved_12) / (Q(1) - nu)
            theta_q = Q((1 << 54) - 1, 3 * (1 << 53))
            self.assertNotEqual(theta_q, Q(2, 3))
            self.assertEqual(Q(3) * theta_q, Q(2) - Q(1, 1 << 53))
            self.assertEqual(swept_c, Q(3, 2) - Q(1, 1 << 55))
            self.assertEqual(rem_c, Q(1, 2) + Q(1, 1 << 55))
            self.assertEqual(float(swept_c), 1.5)
            self.assertEqual(float(rem_c), 0.5)
            print('T1_SCALAR_LIMITER', json.dumps(dict(
                theta_num=str(theta_q.numerator), theta_den=str(theta_q.denominator),
                swept_exact=str(swept_c), remainder_exact=str(rem_c),
                swept_binary64=float(swept_c), remainder_binary64=float(rem_c),
            )), flush=True)

    def test_gl3_uneven_heat(self):
        """Rounding the heat densities moves the answer by rounding only, loses no heat and books little more."""
        heat, n, volume, q = 'enthalpy_j', 24, Q(1, 3), Q(1, 7)
        ids = [f'c{i:02d}' for i in range(n)]
        cells = [dict(cell_id=k, kind='collar', index=i, start_volume_m3=_enc(volume),
                      end_volume_m3=_enc(volume - q*(i == 0) + q*(i == n-1))) for i, k in enumerate(ids)]
        pairs = list(zip(ids[:-1], ids[1:], strict=True))
        transfers = [dict(face_id=a+b, donor=a, receiver=b, volume_m3=_enc(q)) for a, b in pairs]
        mesh = _make_mesh([dict(cell_id=k, kind='collar', volume_m3=volume, centroid_m=(Q(i), Q(0), Q(0)))
                           for i, k in enumerate(ids)], pairs)
        geometry = {a+b: dict(kind='collar_box', uniform_normal_velocity=True, face_centre_m=_mesh_pt((x, 0, 0)),
                              displacement_m=_mesh_pt((Q(1, 5), 0, 0)),
                              face_bounds_m=[_mesh_pt((x, -1, -1)), _mesh_pt((x, 1, 1))])
                    for i, (a, b) in enumerate(pairs) for x in [Q(2*i+1, 2)]}
        stock = [Q(1000 + 7919*i % 997, 3 + i % 11) for i in range(n)]
        moved, peak = {}, {}

        def advance(method, stock, bound=Q(1, 10**9)):
            budget = WorkBudget(64 << 20)
            with threadpool_limits(1), PreparedSpatialTransport(
                dict(cells=cells, transfers=transfers), budget=budget, method=method, start_mesh=mesh,
                transfer_geometry=geometry,
            ) as op:
                return op.advance({heat: stock}, state_id='s', source_stage_id='flow',
                                  max_projection_errors={heat: bound}, nonnegative_fields=(heat,)).record(), budget
        for method in ('conservative-plm', 'conservative-plm-gl3'):
            rec, budget = advance(method, stock)
            after, rounding = (list(map(_q, rec[key][heat])) for key in ('exact_stocks', 'exact_projection_accounts'))
            self.assertEqual(sum(after) + sum(rounding), sum(stock))
            moved[method] = list(map(_q, rec['exact_face_transfers'][heat]))
            peak[method] = budget.peak_reserved_bytes
        plain, gl3 = moved.values()
        self.assertNotEqual(gl3, plain)
        for a, b in zip(gl3, plain, strict=True):
            self.assertLess(abs(a/b - 1), Q(1, 10**15))
        self.assertLess(peak['conservative-plm-gl3'], peak['conservative-plm'] + 4096*n)
        with self.assertRaisesRegex(TectonicsError, 'exceeds declared bound'):
            advance('conservative-plm-gl3', stock, Q(1, 10**15))
        same, _ = advance('conservative-plm-gl3', [Q(1, 7)*volume]*n)       # one density no binary number holds
        self.assertLessEqual(set(map(_q, same['exact_face_transfers'][heat])), {ST._short(Q(1, 7)*q, up) for up in (True, False)})
        # A cell that starts empty mixes what crosses it. What leaves and what stays have the mix's one rounded density.
        kept = Q(1, 7919)
        cells[0]['end_volume_m3'], cells[13]['end_volume_m3'] = _enc(volume - q*3/2), _enc(volume + q/2 - kept)
        cells[12].update(start_volume_m3=_enc(Q(0)), end_volume_m3=_enc(kept))
        transfers[12]['volume_m3'] = _enc(q*3/2 - kept)
        transfers.append(dict(face_id='second', donor='c00', receiver='c12', volume_m3=_enc(q/2)))
        stock[12] = Q(0)
        rec, _ = advance('conservative-plm-gl3', stock)
        after, rounding = (list(map(_q, rec[key][heat])) for key in ('exact_stocks', 'exact_projection_accounts'))
        self.assertEqual(sum(after) + sum(rounding), sum(stock))
        amounts = list(map(_q, rec['exact_face_transfers'][heat]))
        mixed, density = (amounts[11] + amounts[-1])/(q*3/2), after[12]/kept
        self.assertNotEqual(density, mixed)
        self.assertEqual(density, Q(float(mixed)))
        self.assertIn(amounts[12], [ST._short(density*(q*3/2 - kept), up) for up in (True, False)])

    def test_gl3_specific_enthalpy_pass(self):
        """With components present, GL3 limits h = H/M separately using Pass 1's moved mass M_f."""
        heat = 'enthalpy_j'
        b_name = ST._QUADRATURE_FIELD
        c0, c1, c2 = 'component_mass_kg:0', 'component_mass_kg:1', 'component_mass_kg:2'

        def run_step(method, cells, transfers, mesh, tgeom, stocks, bound=Q(1, 10**6)):
            budget = WorkBudget(64 << 20)
            nonneg = tuple(k for k in stocks if k != heat)
            with threadpool_limits(1), PreparedSpatialTransport(
                dict(cells=cells, transfers=transfers), budget=budget, method=method,
                start_mesh=mesh, transfer_geometry=tgeom,
            ) as op:
                rec = op.advance(
                    stocks, state_id='sh', source_stage_id='flow',
                    max_projection_errors=dict.fromkeys(stocks, bound),
                    nonnegative_fields=nonneg,
                ).record()
            self.assertEqual(budget.reserved_bytes, 0)
            return rec, budget

        # 1. Three-rock density jump at B = 1, V_rem = 3/4: uniform non-dyadic h and smooth linear h.
        f = Q(1, 4)
        cells = [
            dict(cell_id='src', kind='inventory', index=0, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1) - f)),
            dict(cell_id='0', kind='collar', index=1, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
            dict(cell_id='1', kind='collar', index=2, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
            dict(cell_id='2', kind='collar', index=3, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
            dict(cell_id='snk', kind='inventory', index=4, start_volume_m3=_enc(Q(0)), end_volume_m3=_enc(f)),
        ]
        pairs = [('src', '0', 'in'), ('0', '1', '01'), ('1', '2', '12'), ('2', 'snk', 'out')]
        transfers = [dict(face_id=fid, donor=a, receiver=b, volume_m3=_enc(f)) for a, b, fid in pairs]
        mesh = _make_mesh(
            [dict(cell_id=str(i), kind='collar', volume_m3=Q(1), centroid_m=(Q(i) + Q(1, 2), Q(0), Q(0)))
             for i in range(3)],
            [('0', '1'), ('1', '2')],
        )
        tgeom = {
            fid: dict(
                kind='collar_box', uniform_normal_velocity=True,
                face_centre_m=_mesh_pt((Q(i + 1), 0, 0)),
                displacement_m=_mesh_pt((f, 0, 0)),
                face_bounds_m=[_mesh_pt((Q(i + 1), -1, -1)), _mesh_pt((Q(i + 1), 1, 1))],
            )
            for i, fid in enumerate(('01', '12'))
        }
        rhos = [Q(2600), Q(2900), Q(3300)]
        for h_vals in (
            [Q(1000, 3)] * 3,
            [Q(600), Q(800), Q(1000)],
        ):
            stocks = {
                c0: [Q(0), rhos[0], Q(0), Q(0), Q(0)],
                c1: [Q(0), Q(0), rhos[1], Q(0), Q(0)],
                c2: [Q(0), Q(0), Q(0), rhos[2], Q(0)],
                heat: [Q(0), rhos[0] * h_vals[0], rhos[1] * h_vals[1], rhos[2] * h_vals[2], Q(0)],
                b_name: [Q(1), Q(1), Q(1), Q(1), Q(0)],
            }
            rec_gl3, _ = run_step('conservative-plm-gl3', cells, transfers, mesh, tgeom, stocks, Q(1, 10**6))
            rec_plm, _ = run_step('conservative-plm', cells, transfers, mesh, tgeom, stocks, Q(1, 10**6))
            self.assertIn('specific-enthalpy', rec_gl3['geometry_binding']['limiter'])
            self.assertNotIn('specific-enthalpy', rec_plm['geometry_binding']['limiter'])
            # Exact total heat conservation (post-_short) and signed projection bound.
            for rec in (rec_gl3, rec_plm):
                after = list(map(_q, rec['exact_stocks'][heat]))
                res_acc = list(map(_q, rec['exact_projection_accounts'][heat]))
                self.assertEqual(sum(after) + sum(res_acc), sum(stocks[heat]))
                self.assertLessEqual(abs(_q(rec['field_errors'][heat]['signed_total_projection'])), Q(1, 10**6))
            at = {k: i for i, k in enumerate(rec_gl3['cell_ids'])}
            fi_12 = 2
            m12_gl3 = sum(_q(rec_gl3['exact_face_transfers'][ck][fi_12]) for ck in (c0, c1, c2))
            h12_gl3 = _q(rec_gl3['exact_face_transfers'][heat][fi_12]) / m12_gl3
            m12_plm = sum(_q(rec_plm['exact_face_transfers'][ck][fi_12]) for ck in (c0, c1, c2))
            h12_plm = _q(rec_plm['exact_face_transfers'][heat][fi_12]) / m12_plm
            # Midpoint of swept slab for donor 1 (x in [1.75, 2.0]) is x = 1.875.
            h_target = h_vals[1] + (h_vals[2] - h_vals[1]) * Q(3, 8)
            self.assertLess(abs(h12_gl3 - h_target), Q(1, 10**35) * h_vals[1])
            if h_vals[0] == h_vals[1]:
                # Uniform non-dyadic h skips heat_density rounding completely (residual only from Step 5 binary64).
                self.assertEqual(rec_gl3['exact_face_transfers'][heat][fi_12],
                                 _enc(ST._short(m12_gl3 * h_vals[1],
                                                _q(rec_gl3['exact_projection_accounts'][heat][at['2']])
                                                >= _q(rec_gl3['exact_projection_accounts'][heat][at['1']]))))
            else:
                # Smooth linear h improves strictly over coupled conservative-plm (which stayed upwind at h_vals[1]).
                self.assertAlmostEqual(float(h12_plm), float(h_vals[1]), places=12)
                self.assertAlmostEqual(float(h12_gl3), float(h_target), places=12)
            # Audit stays valid under Pass 1 decoupling.
            policy = {k: _enc(Q(1, 10**3)) for k in ('max_relative_material_error', 'max_l1_material_error_m3',
                                                     'max_relative_rebase', 'max_l1_rebase_m3')}
            DM._transport_audit(dict(cells=cells, transfers=transfers), rec_gl3,
                                {c['cell_id']: _q(c['start_volume_m3']) for c in cells}, policy)

        # 2. Pass 1 decoupling lets theta_m rise when enthalpy_j was previously the tightest limit.
        d_cells = [
            dict(cell_id='n0', kind='collar', index=0, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
            dict(cell_id='d1', kind='collar', index=1, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(3, 4))),
            dict(cell_id='n2', kind='collar', index=2, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(5, 4))),
        ]
        d_transfers = [dict(face_id='f12', donor='d1', receiver='n2', volume_m3=_enc(Q(1, 4)))]
        d_mesh = _make_mesh(
            [dict(cell_id='n0', kind='collar', volume_m3=Q(1), centroid_m=(Q(0), Q(0), Q(0))),
             dict(cell_id='d1', kind='collar', volume_m3=Q(1), centroid_m=(Q(1), Q(0), Q(0))),
             dict(cell_id='n2', kind='collar', volume_m3=Q(1), centroid_m=(Q(2), Q(0), Q(0)))],
            [('n0', 'd1'), ('d1', 'n2')],
        )
        d_tgeom = {'f12': dict(kind='collar_box', uniform_normal_velocity=True,
                               face_centre_m=_mesh_pt((Q(3, 2), 0, 0)), displacement_m=_mesh_pt((Q(1, 4), 0, 0)),
                               face_bounds_m=[_mesh_pt((Q(3, 2), -1, -1)), _mesh_pt((Q(3, 2), 1, 1))])}
        # Mass rises linearly (1, 2, 3) while enthalpy peaks at d1 (forces coupled theta_m = 0).
        d_stocks = {
            c0: [Q(1), Q(2), Q(3)],
            heat: [Q(10), Q(50), Q(20)],
            'tracer:t': [Q(1), Q(2), Q(3)],
            b_name: [Q(1), Q(1), Q(1)],
        }
        rec_dec, _ = run_step('conservative-plm-gl3', d_cells, d_transfers, d_mesh, d_tgeom, d_stocks, Q(1, 10**6))
        rec_cpl, _ = run_step('conservative-plm', d_cells, d_transfers, d_mesh, d_tgeom, d_stocks, Q(1, 10**6))
        self.assertEqual(_q(rec_cpl['exact_face_transfers'][c0][0]), Q(1, 2))
        self.assertGreater(_q(rec_dec['exact_face_transfers'][c0][0]), Q(1, 2))
        self.assertEqual(_q(rec_dec['exact_face_transfers'][heat][0]),
                         ST._short(_q(rec_dec['exact_face_transfers'][c0][0]) * Q(25),
                                   _q(rec_dec['exact_projection_accounts'][heat][rec_dec['cell_ids'].index('n2')])
                                   >= _q(rec_dec['exact_projection_accounts'][heat][rec_dec['cell_ids'].index('d1')])))

        # 3. Vacuum neighbour + stray enthalpy, V_rem = 0 M_f-weighted recentering, and M_rem = 0 with V_rem > 0.
        v_cells = [
            dict(cell_id='l', kind='collar', index=0, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(3, 2))),
            dict(cell_id='d', kind='collar', index=1, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(0))),
            dict(cell_id='r', kind='collar', index=2, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(3, 2))),
            dict(cell_id='vac', kind='collar', index=3, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1, 2))),
            dict(cell_id='vsnk', kind='collar', index=4, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(3, 2))),
        ]
        v_transfers = [
            dict(face_id='fl', donor='d', receiver='l', volume_m3=_enc(Q(1, 2))),
            dict(face_id='fr', donor='d', receiver='r', volume_m3=_enc(Q(1, 2))),
            dict(face_id='fv', donor='vac', receiver='vsnk', volume_m3=_enc(Q(1, 2))),
        ]
        v_mesh = _make_mesh(
            [dict(cell_id='l', kind='collar', volume_m3=Q(1), centroid_m=(Q(-1), 0, 0)),
             dict(cell_id='d', kind='collar', volume_m3=Q(1), centroid_m=(Q(0), 0, 0)),
             dict(cell_id='r', kind='collar', volume_m3=Q(1), centroid_m=(Q(1), 0, 0)),
             dict(cell_id='vac', kind='collar', volume_m3=Q(1), centroid_m=(Q(10), 0, 0)),
             dict(cell_id='vsnk', kind='collar', volume_m3=Q(1), centroid_m=(Q(11), 0, 0))],
            [('l', 'd'), ('d', 'r'), ('vac', 'vsnk')],
        )
        v_tgeom = {
            'fl': dict(kind='collar_box', uniform_normal_velocity=True, face_centre_m=_mesh_pt((Q(-1, 2), 0, 0)),
                       displacement_m=_mesh_pt((Q(-1, 2), 0, 0)),
                       face_bounds_m=[_mesh_pt((Q(-1, 2), -1, -1)), _mesh_pt((Q(-1, 2), 1, 1))]),
            'fr': dict(kind='collar_box', uniform_normal_velocity=True, face_centre_m=_mesh_pt((Q(1, 2), 0, 0)),
                       displacement_m=_mesh_pt((Q(1, 2), 0, 0)),
                       face_bounds_m=[_mesh_pt((Q(1, 2), -1, -1)), _mesh_pt((Q(1, 2), 1, 1))]),
            'fv': dict(kind='collar_box', uniform_normal_velocity=True, face_centre_m=_mesh_pt((Q(21, 2), 0, 0)),
                       displacement_m=_mesh_pt((Q(1, 2), 0, 0)),
                       face_bounds_m=[_mesh_pt((Q(21, 2), -1, -1)), _mesh_pt((Q(21, 2), 1, 1))]),
        }
        v_stocks = {
            c0: [Q(1), Q(2), Q(4), Q(0), Q(1)],
            heat: [Q(100), Q(400), Q(1600), Q(7), Q(300)],
        }
        rec_v, _ = run_step('conservative-plm-gl3', v_cells, v_transfers, v_mesh, v_tgeom, v_stocks, Q(1, 10**6))
        after_v = list(map(_q, rec_v['exact_stocks'][heat]))
        res_v = list(map(_q, rec_v['exact_projection_accounts'][heat]))
        self.assertEqual(sum(after_v) + sum(res_v), sum(v_stocks[heat]))
        at_v = {k: i for i, k in enumerate(rec_v['cell_ids'])}
        # V_rem == 0 on d: moved heat equals donor start heat (exact) and stray vacuum heat conserved.
        self.assertEqual(_q(rec_v['exact_face_transfers'][heat][0]) + _q(rec_v['exact_face_transfers'][heat][1]),
                         Q(400))
        self.assertEqual(_q(rec_v['exact_face_transfers'][heat][2]), Q(7, 2))
        # Half of the stray vacuum heat stays on vac with zero mass.
        self.assertEqual(_q(rec_v['exact_stocks'][c0][at_v['vac']]), Q(0))
        self.assertEqual(_q(rec_v['exact_stocks'][heat][at_v['vac']]), Q(7, 2))
        # M_rem == 0 with V_rem > 0 and nonzero r_h (f=2/3, disp=0 -> swept=unswept=1/2, theta_m=1 empties m).
        mr_cells = [
            dict(cell_id='a', kind='collar', index=0, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
            dict(cell_id='m', kind='collar', index=1, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1, 3))),
            dict(cell_id='b', kind='collar', index=2, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(5, 3))),
        ]
        mr_transfers = [dict(face_id='fm', donor='m', receiver='b', volume_m3=_enc(Q(2, 3)))]
        mr_mesh = _make_mesh(
            [dict(cell_id='a', kind='collar', volume_m3=Q(1), centroid_m=(Q(-1), 0, 0)),
             dict(cell_id='m', kind='collar', volume_m3=Q(1), centroid_m=(Q(0), 0, 0)),
             dict(cell_id='b', kind='collar', volume_m3=Q(1), centroid_m=(Q(1), 0, 0))],
            [('a', 'm'), ('m', 'b')],
        )
        mr_tgeom = {'fm': dict(kind='collar_box', uniform_normal_velocity=True,
                               face_centre_m=_mesh_pt((Q(1, 2), 0, 0)), displacement_m=_mesh_pt((0, 0, 0)),
                               face_bounds_m=[_mesh_pt((Q(1, 2), -1, -1)), _mesh_pt((Q(1, 2), 1, 1))])}
        # M_rem == 0 with V_rem > 0, all M_j > 0, and nonzero r_h (c1=[1,0,1] gives g1=0 and M_a=1>0, while
        # c0=[0,1,2] with f=2/3, disp=0 gives theta_m=1 and M_f=1=M_m so theta_h must be forced to 0).
        mr_stocks = {c0: [Q(0), Q(1), Q(2)], c1: [Q(1), Q(0), Q(1)], heat: [Q(10), Q(20), Q(120)]}
        rec_mr, _ = run_step('conservative-plm-gl3', mr_cells, mr_transfers, mr_mesh, mr_tgeom, mr_stocks, Q(1, 10**6))
        after_mr = list(map(_q, rec_mr['exact_stocks'][heat]))
        res_mr = list(map(_q, rec_mr['exact_projection_accounts'][heat]))
        self.assertEqual(sum(after_mr) + sum(res_mr), sum(mr_stocks[heat]))
        # Donor m must stay massless and hold zero heat when theta_m empties it (theta_h forced to 0).
        at_mr = {k: i for i, k in enumerate(rec_mr['cell_ids'])}
        self.assertEqual(_q(rec_mr['exact_stocks'][c0][at_mr['m']]), Q(0))
        self.assertEqual(_q(rec_mr['exact_stocks'][c1][at_mr['m']]), Q(0))
        self.assertEqual(_q(rec_mr['exact_stocks'][heat][at_mr['m']]), Q(0))
        self.assertEqual(_q(rec_mr['exact_face_transfers'][heat][0]), Q(20))
        # Remainder limits (tighten_h(m_rem * ...)): donor h stays within [0, 10] near the bound
        # (2^-52 low / 10 high with the 53-bit theta floor; -1 / 11 without the remainder limits).
        for rm_h, rm_near in (([Q(0), Q(1), Q(10)], Q(0)), ([Q(10), Q(9), Q(0)], Q(10))):
            rm_stocks = {c0: [Q(1), Q(1), Q(1)], heat: rm_h}
            rec_rm, _ = run_step('conservative-plm-gl3', mr_cells, mr_transfers, mr_mesh, mr_tgeom, rm_stocks, Q(1, 10**6))
            after_rm = list(map(_q, rec_rm['exact_stocks'][heat]))
            res_rm = list(map(_q, rec_rm['exact_projection_accounts'][heat]))
            self.assertEqual(sum(after_rm) + sum(res_rm), sum(rm_stocks[heat]))
            at_rm = {k: i for i, k in enumerate(rec_rm['cell_ids'])}
            h_m_end = _q(rec_rm['exact_stocks'][heat][at_rm['m']]) / _q(rec_rm['exact_stocks'][c0][at_rm['m']])
            self.assertGreaterEqual(h_m_end, Q(0))
            self.assertLessEqual(h_m_end, Q(10))
            self.assertLess(abs(h_m_end - rm_near), Q(1, 10**15))

        # 4. Transit cell with M_avail > 0 and nonuniform h conserves heat and stays within [min h, max h].
        tr_cells = [
            dict(cell_id='s0', kind='collar', index=0, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1, 2))),
            dict(cell_id='s1', kind='collar', index=1, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1, 2))),
            dict(cell_id='tr', kind='collar', index=2, start_volume_m3=_enc(Q(1, 4)), end_volume_m3=_enc(Q(1, 4))),
            dict(cell_id='sn', kind='collar', index=3, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(2))),
        ]
        tr_transfers = [
            dict(face_id='f0', donor='s0', receiver='tr', volume_m3=_enc(Q(1, 2))),
            dict(face_id='f1', donor='s1', receiver='tr', volume_m3=_enc(Q(1, 2))),
            dict(face_id='fo', donor='tr', receiver='sn', volume_m3=_enc(Q(1))),
        ]
        tr_mesh = _make_mesh(
            [dict(cell_id=k, kind='collar', volume_m3=Q(1), centroid_m=(Q(i), 0, 0))
             for i, k in enumerate(('s0', 's1', 'tr', 'sn'))],
            [('s0', 'tr'), ('s1', 'tr'), ('tr', 'sn')],
        )
        tr_tgeom = {
            fid: dict(kind='collar_box', uniform_normal_velocity=True,
                      face_centre_m=_mesh_pt((Q(i, 2), 0, 0)), displacement_m=_mesh_pt((Q(1, 4), 0, 0)),
                      face_bounds_m=[_mesh_pt((Q(i, 2), -1, -1)), _mesh_pt((Q(i, 2), 1, 1))])
            for i, fid in enumerate(('f0', 'f1', 'fo'))
        }
        tr_stocks = {c0: [Q(2), Q(6), Q(1), Q(4)], heat: [Q(200), Q(1800), Q(150), Q(800)]}
        rec_tr, _ = run_step('conservative-plm-gl3', tr_cells, tr_transfers, tr_mesh, tr_tgeom, tr_stocks, Q(1, 10**6))
        after_tr = list(map(_q, rec_tr['exact_stocks'][heat]))
        res_tr = list(map(_q, rec_tr['exact_projection_accounts'][heat]))
        self.assertEqual(sum(after_tr) + sum(res_tr), sum(tr_stocks[heat]))
        h_tr_out = _q(rec_tr['exact_face_transfers'][heat][2]) / _q(rec_tr['exact_face_transfers'][c0][2])
        self.assertGreaterEqual(h_tr_out, Q(100))
        self.assertLessEqual(h_tr_out, Q(300))

    def test_moved_amounts_stop_the_accounts_growing(self):
        for value in (Q(0), Q(1, 3), Q(-7, 3), Q(5, 2**140*3), Q(2**200+1, 7), Q(3, 8), Q(2**127+1, 2**90)):
            for kind in {Q, ST._MPQ or Q}:
                near, up, down = (_q(_enc(ST._short(kind(value.numerator, value.denominator), way))) for way in (None, True, False))
                self.assertTrue(down <= value <= up and down <= near <= up)
                self.assertLessEqual(up-down, abs(value)/2**128)
                self.assertEqual(near.denominator & (near.denominator-1), 0)
        self.assertEqual(ST._short(Q(3, 8)), Q(3, 8))

        def step(volumes, ends, flows, stocks, allowed):
            graph = dict(cells=[dict(cell_id=str(i), kind='collar', index=i, start_volume_m3=_enc(a), end_volume_m3=_enc(b))
                                for i, (a, b) in enumerate(zip(volumes, ends, strict=True))],
                         transfers=[dict(face_id='%d-%d' % (i, j), donor=str(i), receiver=str(j), volume_m3=_enc(v))
                                    for i, j, v in flows])
            with PreparedSpatialTransport(graph, budget=WorkBudget(64 << 20)) as op:
                rec = op.advance(stocks, state_id='s', source_stage_id='flow', nonnegative_fields=tuple(stocks),
                                 max_projection_errors=dict.fromkeys(stocks, allowed)).record()
            at = [rec['cell_ids'].index(str(i)) for i in range(len(volumes))]
            return graph, rec, {k: [_q(rec['exact_stocks'][k][i]) for i in at] for k in stocks}, {
                k: [_q(rec['exact_projection_accounts'][k][i]) for i in at] for k in stocks}

        # A source that empties into two moving cells. Each cell's account is added up over six intervals.
        volumes, stocks = [Q(9), Q(1), Q(1)], {'enthalpy_j': [Q(27), Q(2), Q(5)]}
        totals = [Q(0)]*3
        for turn in range(6):
            a, b, c = Q(1, 7+2*turn), Q(2, 9+4*turn), Q(1, 31+6*turn)
            ends = [volumes[0]-a-b if turn < 5 else Q(0), volumes[1]+a-c, volumes[2]+b+c]
            if turn == 5:
                a, b = Q(1, 3), volumes[0]-Q(1, 3)
                ends = [Q(0), volumes[1]+a-c, volumes[2]+b+c]
            _, _, stocks, account = step(volumes, ends, [(0, 1, a), (0, 2, b), (1, 2, c)], stocks, Q(1, 10**9))
            totals = [x+y for x, y in zip(totals, account['enthalpy_j'], strict=True)]
            volumes = ends
            # An account and its stock add up to what the cell began with and what moved: binary numbers only.
            for x, y in zip(totals, stocks['enthalpy_j'], strict=True):
                self.assertEqual((x+y).denominator & ((x+y).denominator-1), 0)
            self.assertEqual(sum(stocks['enthalpy_j'])+sum(totals), 34)
        self.assertEqual(stocks['enthalpy_j'][0], 0)

        # A donor at exactly 1 feeds one cell that ends too full and one that ends too empty.
        e, field = Q(1, 2**40), ST._QUADRATURE_FIELD
        starts, ends = [Q(3)+Q(1, 7)+Q(1, 3), Q(2)-Q(1, 7), Q(2)-Q(1, 3)], [Q(3), Q(2), Q(2)]
        policy = dict(max_relative_material_error=_enc(Q(1, 10**6)), max_l1_material_error_m3=_enc(Q(1, 10**3)),
                      max_relative_rebase=_enc(Q(1, 10**6)), max_l1_rebase_m3=_enc(Q(1, 10**3)))
        for tilt in (0, e, -e):
            for wrong in (False, True) if not tilt else (False,):
                short = ST._short
                with mock.patch.object(ST, '_short', (lambda v, up=None, short=short: short(v)) if wrong else short):
                    graph, rec, _, _ = step(starts, ends, [(0, 1, Q(1, 7)), (0, 2, Q(1, 3))],
                                            {field: [starts[0]*(1+tilt), starts[1]*(1+e), starts[2]*(1-e)]}, Q(1, 10**9))
                with self.assertRaisesRegex(TectonicsError, 'L1 contraction') if wrong else nullcontext():      # to the nearest fails
                    DM._transport_audit(graph, rec, {str(i): v for i, v in enumerate(starts)}, policy)

    def test_higher_order_accounts_stop_growing(self):
        field, heat = ST._QUADRATURE_FIELD, 'enthalpy_j'

        def step(method, centres, pairs, flows, starts, ends, stocks, allowed=Q(1, 10**9)):
            ids = [str(i) for i in range(len(starts))]
            graph = dict(cells=[dict(cell_id=k, kind='collar', index=i, start_volume_m3=_enc(starts[i]), end_volume_m3=_enc(ends[i]))
                                for i, k in enumerate(ids)],
                         transfers=[dict(face_id='%d-%d' % p, donor=ids[p[0]], receiver=ids[p[1]], volume_m3=_enc(v))
                                    for p, v in zip(pairs, flows, strict=True)])
            mesh = _make_mesh([dict(cell_id=k, kind='collar', volume_m3=starts[i], centroid_m=centres[i]) for i, k in enumerate(ids)],
                              [(ids[i], ids[j]) for i, j in pairs])
            geometry = {}
            for (i, j), v in zip(pairs, flows, strict=True):
                a, b = centres[i], centres[j]
                geometry['%d-%d' % (i, j)] = dict(
                    kind='collar_box', uniform_normal_velocity=True, face_centre_m=_mesh_pt([(x+y)/2 for x, y in zip(a, b, strict=True)]),
                    displacement_m=_mesh_pt([(y-x)*v for x, y in zip(a, b, strict=True)]),
                    face_bounds_m=[_mesh_pt([side(x, y) for x, y in zip(a, b, strict=True)]) for side in (min, max)])
            with threadpool_limits(1), PreparedSpatialTransport(
                graph, budget=WorkBudget(64 << 20), method=method, start_mesh=mesh, transfer_geometry=geometry,
            ) as op:
                rec = op.advance(stocks, state_id='s', source_stage_id='flow', nonnegative_fields=(field,),
                                 max_projection_errors=dict.fromkeys(stocks, allowed)).record()
            at = [rec['cell_ids'].index(k) for k in ids]
            return graph, rec, *({k: [_q(rec[key][k][i]) for i in at] for k in stocks}
                                 for key in ('exact_stocks', 'exact_projection_accounts'))

        square = [(Q(0), Q(0), Q(0)), (Q(1), Q(0), Q(0)), (Q(1), Q(1), Q(0)), (Q(0), Q(1), Q(0))]
        ring, one = [(0, 1), (1, 2), (2, 3), (3, 0)], [Q(1)]*4

        def exact(value, up=None):
            return value

        for method in ('conservative-plm', 'conservative-plm-gl3'):
            stocks, totals = {heat: [Q(3), Q(5, 2), Q(7, 8), Q(4)], field: list(one)}, [Q(0)]*4
            for turn in range(4):
                flows = [Q(1, 7+2*turn)]*4
                with mock.patch.object(ST, '_short', exact):
                    _, _, unrounded, _ = step(method, square, ring, flows, one, one, stocks)
                _, rec, stocks, account = step(method, square, ring, flows, one, one, stocks)
                self.assertEqual(stocks, unrounded)                                             # contents don't change
                totals = [x+y for x, y in zip(totals, account[heat], strict=True)]
                self.assertEqual(sum(stocks[heat])+sum(totals), Q(83, 8))
                for x in totals:
                    self.assertEqual(x.denominator & (x.denominator-1), 0)
                amounts = list(map(_q, rec['exact_face_transfers'][heat]))
                self.assertEqual(rec['field_errors'][heat]['max_transfer_bits'],
                                 [max(v.numerator.bit_length() for v in amounts), max(v.denominator.bit_length() for v in amounts)])

            # The material check has nothing to spare here. Rounding the other way would fail it.
            a, b, tiny = Q(1, 3), Q(1, 7), Q(1, 2**135)
            starts, ends = [3+a+b, 2-a, 2-b], [Q(3), Q(2), Q(2)]
            fork = [starts[0], 2*(1+Q(1, 2**53)+tiny)-a, 2*(1-Q(1, 2**54)-tiny)-b]
            policy = {k: _enc(Q(1, 2)) for k in ('max_relative_material_error', 'max_l1_material_error_m3',
                                                 'max_relative_rebase', 'max_l1_rebase_m3')}
            short = ST._short
            for rule, fails in ((exact, False), (short, False), (lambda v, up=None: short(v, not up), True)):
                with mock.patch.object(ST, '_short', rule):
                    graph, rec, _, _ = step(method, square[:3], [(0, 1), (0, 2)], [a, b], starts, ends, {field: fork})
                with self.assertRaisesRegex(TectonicsError, 'L1 contraction') if fails else nullcontext():
                    DM._transport_audit(graph, rec, {str(i): v for i, v in enumerate(starts)}, policy)

    def test_t2_three_sector_ring(self):
        with threadpool_limits(1):
            def run_ring(order_ids, reverse=False):
                nu = Q(1, 2)
                seq = (order_ids[0], order_ids[2], order_ids[1]) if reverse else tuple(order_ids)
                cells = [dict(cell_id=k, kind='collar', index=i,
                              start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1)))
                         for i, k in enumerate(order_ids)]
                transfers = [
                    dict(face_id=f'e{i}', donor=seq[i], receiver=seq[(i + 1) % 3], volume_m3=_enc(nu))
                    for i in range(3)
                ]
                coords = {order_ids[0]: (Q(0), Q(0), Q(0)),
                          order_ids[1]: (Q(1), Q(0), Q(0)),
                          order_ids[2]: (Q(1, 2), Q(1), Q(0))}
                mesh = _make_mesh(
                    [dict(cell_id=k, kind='collar', volume_m3=Q(1), centroid_m=coords[k]) for k in order_ids],
                    [(seq[i], seq[(i + 1) % 3]) for i in range(3)],
                )
                tgeom = {}
                for i in range(3):
                    a, b = coords[seq[i]], coords[seq[(i + 1) % 3]]
                    mid = tuple((a[d] + b[d]) / 2 for d in range(3))
                    tgeom[f'e{i}'] = dict(
                        kind='collar_box', uniform_normal_velocity=True,
                        face_centre_m=[_enc(c) for c in mid],
                        displacement_m=[_enc((b[d] - a[d]) * nu) for d in range(3)],
                        face_bounds_m=[[_enc(min(a[d], b[d])) for d in range(3)],
                                       [_enc(max(a[d], b[d])) for d in range(3)]],
                    )
                budget = WorkBudget(64 << 20)
                with PreparedSpatialTransport(
                    dict(cells=cells, transfers=transfers), budget=budget,
                    method='conservative-plm', start_mesh=mesh, transfer_geometry=tgeom,
                ) as op:
                    res = op.advance(
                        {'c': [Q(1), Q(0), Q(0)]}, state_id='ring', source_stage_id='flow',
                        max_projection_errors={'c': Q(1, 10**12)}, nonnegative_fields=('c',),
                    )
                rec = res.record()
                arr = res.arrays()['stock:c']
                at = {k: i for i, k in enumerate(rec['cell_ids'])}
                return {label: (_q(rec['exact_stocks']['c'][at[k]]), float(arr[at[k]]))
                        for label, k in zip(('A', 'B', 'C'), order_ids, strict=True)}

            fwd = run_ring(('A', 'B', 'C'), reverse=False)
            rev = run_ring(('A', 'B', 'C'), reverse=True)
            ren = run_ring(('cell_2', 'cell_0', 'cell_1'), reverse=False)
            self.assertEqual(fwd['C'], (Q(0), 0.0))
            self.assertEqual(rev['B'], (Q(0), 0.0))
            self.assertEqual(ren, fwd)
            swapped = dict(A=rev['A'], B=rev['C'], C=rev['B'])
            self.assertEqual(swapped, fwd)
            self.assertEqual(fwd['A'], (Q(1, 2), 0.5))
            self.assertEqual(fwd['B'], (Q(1, 2), 0.5))
            print('T2_RING', json.dumps(dict(
                fwd={k: [str(v[0]), v[1]] for k, v in fwd.items()},
                rev={k: [str(v[0]), v[1]] for k, v in rev.items()},
                renumbered_matches_fwd=(ren == fwd),
                reversed_swapped_matches_fwd=(swapped == fwd),
            )), flush=True)

    def test_t4_mixture_option_a_vacuum_and_audit(self):
        from atlas_tectonics.integration.geometry.dual_measures import B_NAME, policy_record, transport_audit
        with threadpool_limits(1):
            # Subcase A: feasible +d/-d (V_start=1, F1=1/4, F2=1/2, V_rem=1/4, c_i=1/2, [0,1], d1=+1/2, d2=-1/2).
            # Plus non-binary64 exact initial data (1/3) on tracer, constant b=1 check, and vacuum donor/neighbour.
            cells = [
                dict(cell_id='n0', kind='collar', index=0, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(3, 2))),
                dict(cell_id='d1', kind='collar', index=1, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1, 4))),
                dict(cell_id='n2', kind='collar', index=2, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(5, 4))),
                dict(cell_id='vac', kind='collar', index=3, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1, 2))),
                dict(cell_id='vsnk', kind='collar', index=4, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(3, 2))),
            ]
            transfers = [
                dict(face_id='f1', donor='d1', receiver='n2', volume_m3=_enc(Q(1, 4))),
                dict(face_id='f2', donor='d1', receiver='n0', volume_m3=_enc(Q(1, 2))),
                dict(face_id='fv', donor='vac', receiver='vsnk', volume_m3=_enc(Q(1, 2))),
            ]
            mesh = _make_mesh(
                [
                    dict(cell_id='n0', kind='collar', volume_m3=Q(1), centroid_m=(Q(-1), Q(0), Q(0))),
                    dict(cell_id='d1', kind='collar', volume_m3=Q(1), centroid_m=(Q(0), Q(0), Q(0))),
                    dict(cell_id='n2', kind='collar', volume_m3=Q(1), centroid_m=(Q(1), Q(0), Q(0))),
                    dict(cell_id='vac', kind='collar', volume_m3=Q(1), centroid_m=(Q(10), Q(0), Q(0))),
                    dict(cell_id='vsnk', kind='collar', volume_m3=Q(1), centroid_m=(Q(11), Q(0), Q(0))),
                ],
                [('n0', 'd1'), ('d1', 'n2'), ('vac', 'vsnk')],
            )
            tgeom = {
                'f1': dict(kind='collar_box', uniform_normal_velocity=True,
                           face_centre_m=[_enc(1), _enc(0), _enc(0)],
                           displacement_m=[_enc(0), _enc(0), _enc(0)],
                           face_bounds_m=[[_enc(1), _enc(-1), _enc(-1)], [_enc(1), _enc(1), _enc(1)]]),
                'f2': dict(kind='collar_box', uniform_normal_velocity=True,
                           face_centre_m=[_enc(-1), _enc(0), _enc(0)],
                           displacement_m=[_enc(0), _enc(0), _enc(0)],
                           face_bounds_m=[[_enc(-1), _enc(-1), _enc(-1)], [_enc(-1), _enc(1), _enc(1)]]),
                'fv': dict(kind='collar_box', uniform_normal_velocity=True,
                           face_centre_m=[_enc(Q(21, 2)), _enc(0), _enc(0)],
                           displacement_m=[_enc(0), _enc(0), _enc(0)],
                           face_bounds_m=[[_enc(Q(21, 2)), _enc(-1), _enc(-1)], [_enc(Q(21, 2)), _enc(1), _enc(1)]]),
            }
            # Include another neighbour on vac with distinct b to prove Option A runs on vacuum donor (M_i=0).
            mesh['cells'].append(dict(cell_id='vb', logical_cell_id='vb', kind='collar',
                                      volume_m3=_enc(Q(1)), centroid_m=_mesh_pt((Q(9), Q(0), Q(0))), faces=[]))
            cells.append(dict(cell_id='vb', kind='collar', index=5, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))))
            mesh['faces'].append(dict(face_id='mvb', owners=['vb', 'vac'], kind='interior',
                                      centroid_m=_mesh_pt((0, 0, 0)), area_vector_m2=_mesh_pt((1, 0, 0)), vertices_m=[]))
            # Coupled mixture: component_mass_kg:0..2, enthalpy_j, material_quadrature_m3, tracer:age.
            # Notice on d1: M_0=0, M_1=1/2, M_2=1 -> c_m0 = 1/2 (d1=+1/2, d2=-1/2, c_rem=1 exact!).
            stocks = {
                'component_mass_kg:0': [Q(0), Q(1, 2), Q(1), Q(0), Q(2), Q(0)],
                'component_mass_kg:1': [Q(1), Q(1, 2), Q(0), Q(0), Q(1), Q(0)],
                'component_mass_kg:2': [Q(0), Q(0), Q(0), Q(0), Q(0), Q(0)],
                'enthalpy_j': [Q(1, 3), Q(1, 2), Q(2, 3), Q(0), Q(3), Q(0)],
                B_NAME: [Q(1), Q(1), Q(1), Q(1), Q(1), Q(1)],
                'tracer:age': [Q(1, 3), Q(1, 2), Q(2, 3), Q(0), Q(3), Q(0)],
            }
            bounds = {k: Q(1, 10) for k in stocks}
            budget = WorkBudget(64 << 20)
            graph = dict(cells=cells, transfers=transfers)
            with PreparedSpatialTransport(
                graph, budget=budget, method='conservative-plm', start_mesh=mesh, transfer_geometry=tgeom,
            ) as op:
                res = op.advance(stocks, state_id='mix', source_stage_id='flow',
                                 max_projection_errors=bounds, nonnegative_fields=tuple(stocks))
            rec = res.record()
            # Pre-rounding flux balance 0/1 and rounding-only accounts on every field.
            at = {k: i for i, k in enumerate(rec['cell_ids'])}
            for name in stocks:
                old = list(map(_q, rec['exact_input_stocks'][name]))
                new = list(map(_q, rec['exact_stocks'][name]))
                mv = list(map(_q, rec['exact_face_transfers'][name]))
                res_acc = list(map(_q, rec['exact_projection_accounts'][name]))
                in_s = [Q(0)] * len(old)
                out_s = [Q(0)] * len(old)
                for fi, tr in enumerate(transfers):
                    out_s[at[tr['donor']]] += mv[fi]
                    in_s[at[tr['receiver']]] += mv[fi]
                for i, c in enumerate(cells):
                    new_exact = old[i] + in_s[i] - out_s[i]
                    v_end = _q(c['end_volume_m3'])
                    expected_new = v_end * Q(float(new_exact / v_end)) if v_end > 0 else Q(0)
                    self.assertEqual(new[i], expected_new)
                    self.assertEqual(res_acc[i], new_exact - new[i])
            # Exact feasible +d/-d check on d1 for component_mass_kg:0: c_rem == 1!
            f1_m0 = _q(rec['exact_face_transfers']['component_mass_kg:0'][0])
            f2_m0 = _q(rec['exact_face_transfers']['component_mass_kg:0'][1])
            d1_rem_c0 = (Q(1, 2) - f1_m0 - f2_m0) / Q(1, 4)
            self.assertEqual(f1_m0 / Q(1, 4), Q(1))
            self.assertEqual(f2_m0 / Q(1, 2), Q(0))
            self.assertEqual(d1_rem_c0, Q(1))
            # Pre-projection specific ratio bounds on d1 faces (exact mass total must stay nonnegative).
            for fi in (0, 1):
                m_sum = sum(_q(rec['exact_face_transfers'][f'component_mass_kg:{k}'][fi]) for k in range(3))
                self.assertGreaterEqual(m_sum, Q(0))
                if m_sum > 0:
                    ratio = _q(rec['exact_face_transfers']['tracer:age'][fi]) / m_sum
                    self.assertGreaterEqual(ratio, Q(1, 3))
                    self.assertLessEqual(ratio, Q(2, 3))
            # Constant extensive tracer and constant component with varying mass: lower margin 0 must force theta=0.
            cm_cells = [
                dict(cell_id='m_l', kind='collar', index=0, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='m_m', kind='collar', index=1, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1, 2))),
                dict(cell_id='m_r', kind='collar', index=2, start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(3, 2))),
            ]
            cm_transfers = [dict(face_id='cm_f', donor='m_m', receiver='m_r', volume_m3=_enc(Q(1, 2)))]
            cm_mesh = _make_mesh(
                [dict(cell_id='m_l', kind='collar', volume_m3=Q(1), centroid_m=(Q(-1), Q(0), Q(0))),
                 dict(cell_id='m_m', kind='collar', volume_m3=Q(1), centroid_m=(Q(0), Q(0), Q(0))),
                 dict(cell_id='m_r', kind='collar', volume_m3=Q(1), centroid_m=(Q(1), Q(0), Q(0)))],
                [('m_l', 'm_m'), ('m_m', 'm_r')],
            )
            cm_tgeom = {
                'cm_f': dict(kind='collar_box', uniform_normal_velocity=True,
                             face_centre_m=[_enc(Q(1, 2)), _enc(0), _enc(0)],
                             displacement_m=[_enc(Q(1, 2)), _enc(0), _enc(0)],
                             face_bounds_m=[[_enc(Q(1, 2)), _enc(-1), _enc(-1)], [_enc(Q(1, 2)), _enc(1), _enc(1)]]),
            }
            cm_graph = dict(cells=cm_cells, transfers=cm_transfers)
            cm_stocks = {
                'component_mass_kg:0': [Q(1), Q(3), Q(5)],
                'component_mass_kg:1': [Q(4), Q(3), Q(1)],
                'tracer:const': [Q(1), Q(1), Q(1)],
                B_NAME: [Q(1), Q(1), Q(1)],
            }
            with PreparedSpatialTransport(
                cm_graph, budget=budget, method='conservative-plm', start_mesh=cm_mesh, transfer_geometry=cm_tgeom,
            ) as cm_op:
                cm_res = cm_op.advance(cm_stocks, state_id='cm_tr', source_stage_id='flow',
                                       max_projection_errors={k: Q(1, 10**12) for k in cm_stocks},
                                       nonnegative_fields=tuple(cm_stocks))
                cm_rec = cm_res.record()
                cm_c0 = _q(cm_rec['exact_face_transfers']['component_mass_kg:0'][0])
                cm_c1 = _q(cm_rec['exact_face_transfers']['component_mass_kg:1'][0])
                cm_tr = _q(cm_rec['exact_face_transfers']['tracer:const'][0])
                self.assertEqual(cm_c0, Q(3, 2))
                self.assertEqual(cm_c1, Q(3, 2))
                self.assertEqual(cm_tr, Q(1, 2))
                self.assertGreaterEqual(cm_tr / (cm_c0 + cm_c1), Q(1, 6))
                cc_stocks = {
                    'component_mass_kg:0': [Q(1), Q(1), Q(1)],
                    'component_mass_kg:1': [Q(1), Q(3), Q(5)],
                    'component_mass_kg:2': [Q(4), Q(3), Q(1)],
                    B_NAME: [Q(1), Q(1), Q(1)],
                }
                cc_res = cm_op.advance(cc_stocks, state_id='cm_cc', source_stage_id='flow',
                                       max_projection_errors={k: Q(1, 10**12) for k in cc_stocks},
                                       nonnegative_fields=tuple(cc_stocks))
                cc_rec = cc_res.record()
                cc_m = [_q(cc_rec['exact_face_transfers'][f'component_mass_kg:{k}'][0]) for k in range(3)]
                self.assertEqual(cc_m, [Q(1, 2), Q(3, 2), Q(3, 2)])
                self.assertGreaterEqual(cc_m[0] / sum(cc_m), Q(1, 7))
            # Constant b=1 must leave whole-vector zero_effective_correction < 1.0 and no_usable_slope == 0.
            self.assertEqual(rec['zero_effective_correction_volume_share'][B_NAME], 1.0)
            self.assertLess(rec['zero_effective_correction_volume_share_all_fields'], 1.0)
            self.assertEqual(rec['first_order_fallback_transfers']['no_usable_slope'], 0)
            self.assertEqual(rec['option_a_limited_cells']['total'], 0)
            # Vacuum donor vac (M_i=0) emits zero mass and no 0/0.
            self.assertEqual(_q(rec['exact_face_transfers']['component_mass_kg:0'][2]), Q(0))
            self.assertEqual(_q(rec['exact_face_transfers']['component_mass_kg:1'][2]), Q(0))

            # Subcase B: vacuum donor (M_i=0, V_start>0) with non-constant b around e_i=0 -> Option A MUST stay active!
            vac_stocks = {
                'component_mass_kg:0': [Q(0), Q(0), Q(0), Q(0), Q(0), Q(0)],
                B_NAME: [Q(1), Q(1), Q(1), Q(1), Q(11, 10), Q(9, 10)],
            }
            with PreparedSpatialTransport(
                graph, budget=budget, method='conservative-plm', start_mesh=mesh, transfer_geometry=tgeom,
            ) as op:
                vac_res = op.advance(vac_stocks, state_id='vac', source_stage_id='flow',
                                     max_projection_errors={k: Q(1, 10) for k in vac_stocks},
                                     nonnegative_fields=tuple(vac_stocks))
            vac_rec = vac_res.record()
            # vac has e_i=0 between vb (9/10) and vsnk (11/10): Option A keeps b_fv == 1/2 (not raised!).
            self.assertEqual(_q(vac_rec['exact_face_transfers'][B_NAME][2]), Q(1, 2))
            self.assertGreaterEqual(vac_rec['option_a_limited_cells']['e_zero'], 1)

            # Subcase C: 4-ring rational b = [9/10, 1, 11/10, 1], F = 1/2 + actual dual_measures.transport_audit.
            r_ids = ['r0', 'r1', 'r2', 'r3']
            r_cells = [dict(cell_id=k, kind='collar', index=i,
                            start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1)))
                       for i, k in enumerate(r_ids)]
            r_coords = [(Q(0), Q(0), Q(0)), (Q(1), Q(0), Q(0)), (Q(1), Q(1), Q(0)), (Q(0), Q(1), Q(0))]
            r_transfers = [dict(face_id=f'rf{i}', donor=r_ids[i], receiver=r_ids[(i + 1) % 4],
                                volume_m3=_enc(Q(1, 2))) for i in range(4)]
            r_mesh = _make_mesh(
                [dict(cell_id=r_ids[i], kind='collar', volume_m3=Q(1), centroid_m=r_coords[i]) for i in range(4)],
                [(r_ids[i], r_ids[(i + 1) % 4]) for i in range(4)],
            )
            r_tgeom = {}
            for i in range(4):
                a, b = r_coords[i], r_coords[(i + 1) % 4]
                mid = tuple((a[d] + b[d]) / 2 for d in range(3))
                r_tgeom[f'rf{i}'] = dict(
                    kind='collar_box', uniform_normal_velocity=True,
                    face_centre_m=[_enc(c) for c in mid],
                    displacement_m=[_enc((b[d] - a[d]) * Q(1, 2)) for d in range(3)],
                    face_bounds_m=[[_enc(min(a[d], b[d])) for d in range(3)],
                                   [_enc(max(a[d], b[d])) for d in range(3)]],
                )
            r_graph = dict(cells=r_cells, transfers=r_transfers)
            b_init = [Q(9, 10), Q(1), Q(11, 10), Q(1)]
            with PreparedSpatialTransport(
                r_graph, budget=budget, method='conservative-plm', start_mesh=r_mesh, transfer_geometry=r_tgeom,
            ) as op:
                r_res = op.advance({B_NAME: b_init}, state_id='r4', source_stage_id='flow',
                                   max_projection_errors={B_NAME: Q(1, 10**12)}, nonnegative_fields=(B_NAME,))
            r_rec = r_res.record()
            # Pre-projection exact new_exact == (19/20, 19/20, 21/20, 21/20) -> exact L1 == 1/5!
            mv_b = list(map(_q, r_rec['exact_face_transfers'][B_NAME]))
            pre_b = [b_init[i] + mv_b[(i - 1) % 4] - mv_b[i] for i in range(4)]
            for got, want in zip(pre_b, (Q(19, 20), Q(19, 20), Q(21, 20), Q(21, 20)), strict=True):
                self.assertLessEqual(abs(got - want), Q(1, 2**127))         # two booked amounts of about 1/2
            self.assertEqual(r_rec['option_a_limited_cells']['e_zero'], 2)
            self.assertEqual(r_rec['option_a_limited_cells']['total'], 2)
            # Actual dual_measures.py:97-139 audit passes post-projection.
            policy = policy_record(dict(
                initial_relative_error=Q(1, 2), max_initial_width_m3=Q(1),
                max_relative_material_error=Q(1, 2), max_l1_material_error_m3=Q(1),
                max_relative_rebase=Q(0), max_l1_rebase_m3=Q(0),
            ))
            prior_g = {k: Q(1) for k in r_ids}
            audit = transport_audit(r_graph, r_rec, prior_g, policy, budget=budget)
            end_l1 = _q(audit['end_l1_m3'])
            inp_l1 = _q(audit['input_l1_m3'])
            num_l1 = _q(audit['numerical_l1_m3'])
            self.assertLessEqual(end_l1, inp_l1 + num_l1)
            self.assertGreater(end_l1, Q(1, 5))
            # v1 remains untouched.
            with PreparedSpatialTransport(r_graph, budget=budget) as v1_op:
                v1_res = v1_op.advance({B_NAME: b_init}, state_id='v1', source_stage_id='flow',
                                       max_projection_errors={B_NAME: Q(1, 10**9)}, nonnegative_fields=(B_NAME,))
            self.assertEqual(v1_res.record()['schema'], 'atlas.spatial-implicit-transport.v1')
            print('T4_MIXTURE_OPTION_A', json.dumps(dict(
                d1_rem_c0=str(d1_rem_c0),
                const_tracer_flux_c0=str(cm_c0),
                const_tracer_ratio=str(cm_tr / (cm_c0 + cm_c1)),
                const_comp_ratio=str(cc_m[0] / sum(cc_m)),
                vac_opt_a_e_zero=vac_rec['option_a_limited_cells']['e_zero'],
                ring_pre_l1=str(Q(1, 5)),
                ring_end_l1=float(end_l1),
                ring_numerical_l1=float(num_l1),
                ring_opt_a_cells=r_rec['option_a_limited_cells'],
                ring_opt_a_share=r_rec['option_a_limited_volume_share'],
                v1_schema=v1_res.record()['schema'],
            )), flush=True)

    def test_t5_cut_cell_patch_ports_moments_and_cycles(self):
        with threadpool_limits(1):
            budget = WorkBudget(64 << 20)
            # A. Pure translation linear reproduction + 1 flowing / 1 non-flowing mesh neighbour + volume_centroid_m.
            t_cells = [
                dict(cell_id='left', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='mid', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(3, 4))),
                dict(cell_id='right', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='sink', kind='inventory', start_volume_m3=_enc(Q(0)), end_volume_m3=_enc(Q(1, 4))),
            ]
            t_transfers = [
                dict(face_id='mr', donor='mid', receiver='right', volume_m3=_enc(Q(1, 4))),
                dict(face_id='rs', donor='right', receiver='sink', volume_m3=_enc(Q(1, 4))),
            ]
            t_mesh = _make_mesh(
                [
                    dict(cell_id='left', kind='exterior', volume_m3=Q(1), centroid_m=(Q(-1), Q(0), Q(0))),
                    # Kernel-substituted centroid_m is deliberately wrong (99); volume_centroid_m is true (0).
                    dict(cell_id='mid', kind='exterior', volume_m3=Q(1), centroid_m=(Q(99), Q(0), Q(0)),
                         volume_centroid_m=(Q(0), Q(0), Q(0)), metric_point_kind='strict kernel point; not the volume centroid'),
                    dict(cell_id='right', kind='exterior', volume_m3=Q(1), centroid_m=(Q(1), Q(0), Q(0))),
                ],
                [('left', 'mid'), ('mid', 'right')],
            )
            def quad_x(x_val):
                return [_mesh_pt((x_val, Q(-1), Q(-1))), _mesh_pt((x_val, Q(1), Q(-1))),
                        _mesh_pt((x_val, Q(1), Q(1))), _mesh_pt((x_val, Q(-1), Q(1)))]
            t_tgeom = {
                'mr': dict(
                    kind='fixed_wall',
                    u_n_enclosure=[_enc(1), _enc(1)],
                    flux_denominator_enclosure=[_enc(1), _enc(1)],
                    weighted_moment=[_enc(Q(1, 2)), _enc(0), _enc(0)],
                    displacement_m=[_enc(Q(1, 4)), _enc(0), _enc(0)],
                    face_vertices_m=quad_x(Q(1, 2)),
                ),
            }
            with PreparedSpatialTransport(
                dict(cells=t_cells, transfers=t_transfers), budget=budget,
                method='conservative-plm', start_mesh=t_mesh, transfer_geometry=t_tgeom,
            ) as op:
                lin_res = op.advance({'c': [Q(0), Q(1), Q(2), Q(0)]}, state_id='lin', source_stage_id='flow',
                                     max_projection_errors={'c': Q(1, 10**12)}, nonnegative_fields=('c',))
                lin_id_1 = lin_res.result_id
            lin_rec = lin_res.record()
            # Linear c(x)=1+x at x_swept = 1/2 - 1/8 = 3/8 -> exact flux (1/4)*(11/8) = 11/32.
            self.assertEqual(_q(lin_rec['exact_face_transfers']['c'][0]), Q(11, 32))
            self.assertEqual(lin_rec['geometry_binding']['centre_kind_counts']['volume_centroid'], 1)
            # Constant field & absent route.
            with PreparedSpatialTransport(
                dict(cells=t_cells[:3], transfers=[]), budget=budget,
                method='conservative-plm', start_mesh=t_mesh, transfer_geometry={},
            ) as op:
                abs_res = op.advance({'c': [Q(3), Q(3), Q(3)]}, state_id='abs', source_stage_id='flow',
                                     max_projection_errors={'c': Q(0)}, nonnegative_fields=('c',))
            self.assertEqual(list(map(_q, abs_res.record()['exact_stocks']['c'])), [Q(3), Q(3), Q(3)])

            # A2. Listed plate cell (identity_start_cells) beside an unlisted collar cell.
            ic_cells = [
                dict(cell_id='p0_next', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='col0', kind='collar', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(3, 4))),
                dict(cell_id='col1', kind='collar', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(5, 4))),
            ]
            ic_graph = dict(
                cells=ic_cells,
                transfers=[dict(face_id='c01', donor='col0', receiver='col1', volume_m3=_enc(Q(1, 4)))],
                identity_start_cells=[dict(parent_cell_id='p0', cell_id='p0_next')],
            )
            ic_mesh = _make_mesh(
                [
                    dict(cell_id='p0_mesh', logical_cell_id='p0', kind='exterior', centroid_m=(Q(0), Q(0), Q(0))),
                    dict(cell_id='col0', logical_cell_id='col0', kind='collar', centroid_m=(Q(1), Q(0), Q(0))),
                    dict(cell_id='col1', logical_cell_id='col1', kind='collar', centroid_m=(Q(2), Q(0), Q(0))),
                ],
                [('p0_mesh', 'col0'), ('col0', 'col1')],
            )
            ic_tgeom = {
                'c01': dict(
                    kind='collar_box', uniform_normal_velocity=True,
                    face_centre_m=[_enc(Q(3, 2)), _enc(0), _enc(0)],
                    displacement_m=[_enc(Q(1, 4)), _enc(0), _enc(0)],
                    face_bounds_m=[[_enc(Q(3, 2)), _enc(-1), _enc(-1)], [_enc(Q(3, 2)), _enc(1), _enc(1)]],
                ),
            }
            with PreparedSpatialTransport(
                ic_graph, budget=budget, method='conservative-plm',
                start_mesh=ic_mesh, transfer_geometry=ic_tgeom,
            ) as ic_op:
                p0_idx = ic_op._keys.index('p0_next')
                col0_idx = ic_op._keys.index('col0')
                self.assertIn(p0_idx, ic_op._plm['stencils'][col0_idx][0])
                self.assertIn(col0_idx, ic_op._plm['stencils'][p0_idx][0])
                ic_res = ic_op.advance({'c': [Q(0), Q(1), Q(2)]}, state_id='ic', source_stage_id='flow',
                                       max_projection_errors={'c': Q(1, 10**12)}, nonnegative_fields=('c',))
            ic_rec = ic_res.record()
            self.assertEqual(ic_rec['first_order_fallback_transfers']['missing_start_centre'], 0)
            self.assertEqual(_q(ic_rec['exact_face_transfers']['c'][0]), Q(11, 32))

            # B. Moment checks: u_n=1+x accepted at 5/9 vs u_n=x fallback, non-positive denom,
            #    out-of-face, off-plane triangle point, out-of-triangle in-plane point, and strict errors.
            def moment_case(spec):
                m_cells = [
                    dict(cell_id='l', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                    dict(cell_id='c', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(3, 4))),
                    dict(cell_id='r', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(5, 4))),
                ]
                m_mesh = _make_mesh(
                    [dict(cell_id='l', kind='exterior', centroid_m=(Q(-1), Q(0), Q(0))),
                     dict(cell_id='c', kind='exterior', centroid_m=(Q(0), Q(0), Q(0))),
                     dict(cell_id='r', kind='exterior', centroid_m=(Q(1), Q(0), Q(0)))],
                    [('l', 'c'), ('c', 'r')],
                )
                with PreparedSpatialTransport(
                    dict(cells=m_cells, transfers=[dict(face_id='f', donor='c', receiver='r', volume_m3=_enc(Q(1, 4)))]),
                    budget=budget, method='conservative-plm', start_mesh=m_mesh, transfer_geometry={'f': spec},
                ) as op:
                    r = op.advance({'c': [Q(0), Q(1), Q(2)]}, state_id='m', source_stage_id='flow',
                                   max_projection_errors={'c': Q(1, 10**9)}, nonnegative_fields=('c',))
                return r.record()

            base_bounds = [[_enc(0), _enc(0), _enc(0)], [_enc(1), _enc(1), _enc(0)]]
            base_quad = [_mesh_pt((0, 0, 0)), _mesh_pt((1, 0, 0)), _mesh_pt((1, 1, 0)), _mesh_pt((0, 1, 0))]
            rec_1px = moment_case(dict(
                kind='fixed_wall', u_n_enclosure=[_enc(1), _enc(2)],
                flux_denominator_enclosure=[_enc(Q(3, 2)), _enc(Q(3, 2))],
                weighted_moment=[_enc(Q(5, 6)), _enc(Q(3, 4)), _enc(0)],
                displacement_m=[_enc(0), _enc(0), _enc(0)], face_vertices_m=base_quad,
            ))
            self.assertEqual(rec_1px['first_order_fallback_transfers']['no_directed_flux_moment'], 0)
            # Linear c(x)=1+x at x_f=5/9 -> 1 + 5/9 = 14/9.
            self.assertAlmostEqual(float(_q(rec_1px['exact_face_transfers']['c'][0]) / Q(1, 4)), 14.0 / 9.0, places=15)

            rec_x = moment_case(dict(
                kind='fixed_wall', u_n_enclosure=[_enc(0), _enc(1)],
                flux_denominator_enclosure=[_enc(Q(1, 2)), _enc(Q(1, 2))],
                weighted_moment=[_enc(Q(1, 3)), _enc(Q(1, 4)), _enc(0)],
                displacement_m=[_enc(0), _enc(0), _enc(0)], face_vertices_m=base_quad,
            ))
            self.assertEqual(rec_x['first_order_fallback_transfers']['no_directed_flux_moment'], 1)
            self.assertEqual(_q(rec_x['exact_face_transfers']['c'][0]), Q(1, 4))

            rec_nonpos = moment_case(dict(
                kind='fixed_wall', u_n_enclosure=[_enc(1), _enc(2)],
                flux_denominator_enclosure=[_enc(0), _enc(Q(3, 2))],
                weighted_moment=[_enc(Q(5, 6)), _enc(Q(3, 4)), _enc(0)],
                displacement_m=[_enc(0), _enc(0), _enc(0)], face_vertices_m=base_quad,
            ))
            self.assertEqual(rec_nonpos['first_order_fallback_transfers']['no_directed_flux_moment'], 1)

            rec_oof = moment_case(dict(
                kind='fixed_wall', u_n_enclosure=[_enc(1), _enc(2)],
                flux_denominator_enclosure=[_enc(Q(3, 2)), _enc(Q(3, 2))],
                weighted_moment=[_enc(Q(15, 8)), _enc(Q(3, 4)), _enc(0)],
                displacement_m=[_enc(0), _enc(0), _enc(0)], face_vertices_m=base_quad,
            ))
            self.assertEqual(rec_oof['first_order_fallback_transfers']['no_directed_flux_moment'], 1)

            rec_off_plane = moment_case(dict(
                kind='fixed_wall', u_n_enclosure=[_enc(1), _enc(1)],
                flux_denominator_enclosure=[_enc(1), _enc(1)],
                weighted_moment=[_enc(Q(1, 4)), _enc(Q(1, 4)), _enc(Q(1, 2))],
                displacement_m=[_enc(0), _enc(0), _enc(0)],
                face_vertices_m=[_mesh_pt((0, 0, 0)), _mesh_pt((1, 0, 1)), _mesh_pt((0, 1, 0))],
                face_bounds_m=[[_enc(0), _enc(0), _enc(0)], [_enc(1), _enc(1), _enc(1)]],
            ))
            self.assertEqual(rec_off_plane['first_order_fallback_transfers']['no_directed_flux_moment'], 1)
            self.assertEqual(_q(rec_off_plane['exact_face_transfers']['c'][0]), Q(1, 4))

            rec_out_tri = moment_case(dict(
                kind='fixed_wall', u_n_enclosure=[_enc(1), _enc(1)],
                flux_denominator_enclosure=[_enc(1), _enc(1)],
                weighted_moment=[_enc(Q(3, 4)), _enc(Q(3, 4)), _enc(0)],
                displacement_m=[_enc(0), _enc(0), _enc(0)],
                face_vertices_m=[_mesh_pt((0, 0, 0)), _mesh_pt((1, 0, 0)), _mesh_pt((0, 1, 0))],
                face_bounds_m=base_bounds,
            ))
            self.assertEqual(rec_out_tri['first_order_fallback_transfers']['no_directed_flux_moment'], 1)
            self.assertEqual(_q(rec_out_tri['exact_face_transfers']['c'][0]), Q(1, 4))

            with self.assertRaises(TectonicsError):
                moment_case(dict(
                    kind='fixed_wall', u_n_enclosure=[_enc(2), _enc(1)],
                    flux_denominator_enclosure=[_enc(1), _enc(1)],
                    weighted_moment=[_enc(Q(1, 2)), _enc(Q(1, 2)), _enc(0)],
                    displacement_m=[_enc(0), _enc(0), _enc(0)], face_vertices_m=base_quad,
                ))
            with self.assertRaises(TectonicsError):
                moment_case(dict(
                    kind='fixed_wall', u_n_enclosure=[_enc(1), _enc(1)],
                    flux_denominator_enclosure=[_enc(1), _enc(1)],
                    weighted_moment=[_enc(Q(1, 4)), _enc(Q(1, 4)), _enc(0)],
                    displacement_m=[_enc(0), _enc(0), _enc(0)],
                    face_vertices_m=[_mesh_pt((0, 0, 0)), _mesh_pt((1, 0, 0)),
                                     _mesh_pt((0, 1, 0)), _mesh_pt((0, 0, 1))],
                ))

            # C. All 5 fallback reasons + V_end=0 + V_rem=0 with inflow (mixed + 1-eligible) +
            #    inactive zero-volume node next to zero-start zero-outflow receiver +
            #    positive-start nu=250 transit (excluded from S(i)) + algebraic port (V_start=V_end=0, V_out>0).
            p_cells = [
                dict(cell_id='n_left', kind='exterior', start_volume_m3=_enc(Q(250)), end_volume_m3=_enc(Q(0))),
                dict(cell_id='mix_rem0', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='one_elig', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(0))),
                dict(cell_id='empty_end0', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(0))),
                dict(cell_id='res_pos', kind='inventory', start_volume_m3=_enc(Q(2)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='no_centre', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1, 2))),
                dict(cell_id='isolated', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1, 2))),
                dict(cell_id='inactive0', kind='exterior', start_volume_m3=_enc(Q(0)), end_volume_m3=_enc(Q(0))),
                dict(cell_id='recv0', kind='exterior', start_volume_m3=_enc(Q(0)), end_volume_m3=_enc(Q(4))),
                dict(cell_id='port0', kind='algebraic-port', start_volume_m3=_enc(Q(0)), end_volume_m3=_enc(Q(0))),
                dict(cell_id='tr250', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='tr_snk', kind='exterior', start_volume_m3=_enc(Q(0)), end_volume_m3=_enc(Q(250))),
            ]
            p_transfers = [
                dict(face_id='f_res_port', donor='res_pos', receiver='port0', volume_m3=_enc(Q(1))),
                dict(face_id='f_port_recv', donor='port0', receiver='recv0', volume_m3=_enc(Q(1))),
                dict(face_id='f_emp_mix', donor='empty_end0', receiver='mix_rem0', volume_m3=_enc(Q(1))),
                dict(face_id='f_mix_mi', donor='mix_rem0', receiver='recv0', volume_m3=_enc(Q(1, 2))),
                dict(face_id='f_mix_e1', donor='mix_rem0', receiver='recv0', volume_m3=_enc(Q(1, 4))),
                dict(face_id='f_mix_e2', donor='mix_rem0', receiver='recv0', volume_m3=_enc(Q(1, 4))),
                dict(face_id='f_one_elig', donor='one_elig', receiver='recv0', volume_m3=_enc(Q(1))),
                dict(face_id='f_nocentre', donor='no_centre', receiver='recv0', volume_m3=_enc(Q(1, 2))),
                dict(face_id='f_iso', donor='isolated', receiver='recv0', volume_m3=_enc(Q(1, 2))),
                dict(face_id='f_in_tr', donor='n_left', receiver='tr250', volume_m3=_enc(Q(250))),
                dict(face_id='f_out_tr', donor='tr250', receiver='tr_snk', volume_m3=_enc(Q(250))),
            ]
            # Verify GCL on p_cells / p_transfers:
            bal = {c['cell_id']: _q(c['start_volume_m3']) - _q(c['end_volume_m3']) for c in p_cells}
            for tr in p_transfers:
                bal[tr['donor']] -= _q(tr['volume_m3'])
                bal[tr['receiver']] += _q(tr['volume_m3'])
            self.assertFalse(any(bal.values()), bal)
            p_mesh = _make_mesh(
                [
                    dict(cell_id='n_left', kind='exterior', centroid_m=(Q(-1), Q(0), Q(0))),
                    dict(cell_id='mix_rem0', kind='exterior', centroid_m=(Q(0), Q(0), Q(0))),
                    dict(cell_id='one_elig', kind='exterior', centroid_m=(Q(1), Q(0), Q(0))),
                    dict(cell_id='empty_end0', kind='exterior', centroid_m=(Q(2), Q(0), Q(0))),
                    dict(cell_id='isolated', kind='exterior', centroid_m=(Q(50), Q(0), Q(0))),
                    dict(cell_id='tr250', kind='exterior', centroid_m=(Q(-2), Q(0), Q(0))),
                    dict(cell_id='inactive0', kind='exterior', centroid_m=(Q(100), Q(0), Q(0))),
                    dict(cell_id='recv0', kind='exterior', centroid_m=(Q(101), Q(0), Q(0))),
                ],
                [('n_left', 'mix_rem0'), ('mix_rem0', 'one_elig'), ('one_elig', 'empty_end0'),
                 ('n_left', 'tr250'), ('inactive0', 'recv0')],
            )
            p_tgeom = {
                'f_mix_mi': dict(kind='moving_interface'),
                'f_mix_e1': dict(kind='fixed_wall', u_n_enclosure=[_enc(1), _enc(1)],
                                 flux_denominator_enclosure=[_enc(1), _enc(1)],
                                 weighted_moment=[_enc(Q(1, 2)), _enc(0), _enc(0)],
                                 displacement_m=[_enc(0), _enc(0), _enc(0)],
                                 face_vertices_m=quad_x(Q(1, 2))),
                'f_mix_e2': dict(kind='fixed_wall', u_n_enclosure=[_enc(1), _enc(1)],
                                 flux_denominator_enclosure=[_enc(1), _enc(1)],
                                 weighted_moment=[_enc(Q(-1, 2)), _enc(0), _enc(0)],
                                 displacement_m=[_enc(0), _enc(0), _enc(0)],
                                 face_vertices_m=quad_x(Q(-1, 2))),
                'f_one_elig': dict(kind='fixed_wall', u_n_enclosure=[_enc(1), _enc(1)],
                                   flux_denominator_enclosure=[_enc(1), _enc(1)],
                                   weighted_moment=[_enc(Q(3, 2)), _enc(0), _enc(0)],
                                   displacement_m=[_enc(0), _enc(0), _enc(0)],
                                   face_vertices_m=quad_x(Q(3, 2))),
                'f_emp_mix': dict(kind='fixed_wall', u_n_enclosure=[_enc(0), _enc(1)],
                                  flux_denominator_enclosure=[_enc(1), _enc(1)],
                                  weighted_moment=[_enc(2), _enc(0), _enc(0)],
                                  displacement_m=[_enc(0), _enc(0), _enc(0)],
                                  face_vertices_m=quad_x(Q(2))),
            }
            p_stocks = {
                'c': [Q(250), Q(10), Q(2), Q(3), Q(14), Q(5), Q(7), Q(0), Q(0), Q(0), Q(100), Q(0)],
            }
            with PreparedSpatialTransport(
                dict(cells=p_cells, transfers=p_transfers), budget=budget,
                method='conservative-plm', start_mesh=p_mesh, transfer_geometry=p_tgeom,
            ) as op:
                # Verify S(n_left) excluded positive-start transit neighbour tr250.
                nl_idx = op._keys.index('n_left')
                tr_idx = op._keys.index('tr250')
                self.assertNotIn(tr_idx, op._plm['stencils'][nl_idx][0])
                p_res = op.advance(p_stocks, state_id='patch', source_stage_id='flow',
                                   max_projection_errors={'c': Q(1, 10**6)}, nonnegative_fields=('c',))
            p_rec = p_res.record()
            fb = p_rec['first_order_fallback_transfers']
            for reason in ('moving_interface', 'no_directed_flux_moment', 'missing_start_centre',
                           'reservoir', 'no_usable_slope'):
                self.assertGreaterEqual(fb[reason], 1, fb)
            # Fallback face f_mix_mi stays strictly donor upwind (1/2 * 10 = 5), never contaminated by recentering.
            self.assertEqual(_q(p_rec['exact_face_transfers']['c'][3]), Q(5))
            # 1-eligible V_rem=0 cell one_elig sets correction 0 -> flux = 1 * 2 = 2.
            self.assertEqual(_q(p_rec['exact_face_transfers']['c'][6]), Q(2))
            # Algebraic port port0 emitted exact res_pos upwind (1 * 7 = 7) without evaluating old/V_start.
            self.assertEqual(_q(p_rec['exact_face_transfers']['c'][0]), Q(7))
            self.assertEqual(_q(p_rec['exact_face_transfers']['c'][1]), Q(7))
            # Positive-start nu=250 transit tr250: avail_stock = 100 + 250*1 = 350, avail_vol = 251.
            self.assertIn(_q(p_rec['exact_face_transfers']['c'][10]), [ST._short(Q(250) * Q(350, 251), up) for up in (True, False)])
            # Inactive node emits nothing (0), zero-start receiver recv0 accumulates all inflows and rounds once.
            pat = {k: i for i, k in enumerate(p_rec['cell_ids'])}
            self.assertEqual(_q(p_rec['exact_stocks']['c'][pat['inactive0']]), Q(0))
            self.assertGreater(_q(p_rec['exact_stocks']['c'][pat['recv0']]), Q(0))
            self.assertIn('recv0', p_rec['cell_ids'])
            self.assertEqual(len(p_rec['exact_projection_accounts']['c']), len(p_cells))
            # Missing restart centre (start_mesh=None) triggers deterministic missing_start_centre fallback.
            with PreparedSpatialTransport(
                dict(cells=t_cells, transfers=t_transfers), budget=budget,
                method='conservative-plm', start_mesh=None, transfer_geometry=t_tgeom,
            ) as op_no_mesh:
                nm_res = op_no_mesh.advance({'c': [Q(0), Q(1), Q(2), Q(0)]}, state_id='nm', source_stage_id='flow',
                                            max_projection_errors={'c': Q(1, 10**12)}, nonnegative_fields=('c',))
            nm_rec = nm_res.record()
            self.assertTrue(nm_rec['geometry_binding']['start_centres_missing'])
            self.assertGreaterEqual(nm_rec['first_order_fallback_transfers']['missing_start_centre'], 1)
            self.assertNotEqual(nm_res.result_id, lin_id_1)
            self.assertNotIn('separation_threshold', json.dumps(lin_rec['geometry_binding']).lower())

            # D. Cyclic V_out > V_start with a downstream acyclic cell blocked by the cycle.
            cyc_cells = [
                dict(cell_id='cy_a', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='cy_b', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(0))),
                dict(cell_id='blk_c', kind='exterior', start_volume_m3=_enc(Q(0)), end_volume_m3=_enc(Q(0))),
                dict(cell_id='snk_d', kind='exterior', start_volume_m3=_enc(Q(0)), end_volume_m3=_enc(Q(1))),
            ]
            cyc_transfers = [
                dict(face_id='ab', donor='cy_a', receiver='cy_b', volume_m3=_enc(Q(2))),
                dict(face_id='ba', donor='cy_b', receiver='cy_a', volume_m3=_enc(Q(2))),
                dict(face_id='bc', donor='cy_b', receiver='blk_c', volume_m3=_enc(Q(1))),
                dict(face_id='cd', donor='blk_c', receiver='snk_d', volume_m3=_enc(Q(1))),
            ]
            with self.assertRaises(TectonicsError) as ctx:
                PreparedSpatialTransport(
                    dict(cells=cyc_cells, transfers=cyc_transfers), budget=budget, method='conservative-plm',
                )
            msg = str(ctx.exception)
            self.assertIn("cycle_members=['cy_a', 'cy_b']", msg)
            self.assertIn("blocked_cells=['blk_c']", msg)

            # E. v1 restart fixture reads cleanly.
            with PreparedSpatialTransport(dict(cells=t_cells, transfers=t_transfers), budget=budget) as v1_op:
                v1_res = v1_op.advance({'c': [Q(0), Q(1), Q(2), Q(0)]}, state_id='v1r', source_stage_id='flow',
                                       max_projection_errors={'c': Q(1, 10**9)}, nonnegative_fields=('c',))
            self.assertEqual(v1_res.record()['schema'], 'atlas.spatial-implicit-transport.v1')
            print('T5_PATCH', json.dumps(dict(
                lin_flux_11_32=str(_q(lin_rec['exact_face_transfers']['c'][0])),
                collar_flux_11_32=str(_q(ic_rec['exact_face_transfers']['c'][0])),
                collar_missing_centres=ic_rec['first_order_fallback_transfers']['missing_start_centre'],
                u_1px_flux=float(_q(rec_1px['exact_face_transfers']['c'][0]) / Q(1, 4)),
                off_plane_fallback=rec_off_plane['first_order_fallback_transfers']['no_directed_flux_moment'],
                out_tri_fallback=rec_out_tri['first_order_fallback_transfers']['no_directed_flux_moment'],
                fallbacks=fb,
                fallback_shares=p_rec['first_order_fallback_volume_share'],
                zero_corr_share=p_rec['zero_effective_correction_volume_share'],
                cycle_error=msg,
                v1_restart_schema=v1_res.record()['schema'],
            )), flush=True)


class Stage2Wiring(unittest.TestCase):
    def _make_support(self, support_id, logical_cell_id, *, omega, dt, top_r, bot_r, constraints):
        from types import SimpleNamespace
        from atlas_tectonics.integration.geometry import volume as V
        from atlas_tectonics.integration.geometry.differential_geometry import _store_vec
        from atlas_tectonics.integration.resources import canonical_json
        voxel = V.CartesianCell(
            (Q(-10), Q(-10), Q(-10)),
            (Q(10), Q(10), Q(10)),
            (Q(0), Q(0), Q(0)),
            ((Q(1), Q(0), Q(0)), (Q(0), Q(1), Q(0)), (Q(0), Q(0), Q(1))),
            budget=WorkBudget(1 << 20),
        ).record()
        record = dict(
            support_id=support_id,
            material_angular_velocity_rad_s=_store_vec(omega),
            duration_s=_enc(Q(dt)),
            radial_layer=dict(radius_m=_enc(Q(top_r)), top_depth_m=_enc(Q(0)),
                              bottom_depth_m=_enc(Q(top_r) - Q(bot_r))),
            voxel=voxel,
            constraints=constraints,
            components=[dict(logical_cell_id=logical_cell_id,
                             constraints=[[name, sign] for name, sign in
                                          ((k, 1) for k in sorted(constraints))])],
        )
        return SimpleNamespace(support_id=support_id, _json=canonical_json(record),
                               record=lambda r=record: r)

    def _fixed_receipt(self, *, support_id, logical_cell_id, origin, eu, ev, normal, bounds,
                       out_bounds, in_bounds, axis=2, end=1, extra=None):
        from atlas_tectonics.integration.geometry.differential_geometry import _store_vec
        rec = dict(
            kind='component-fixed-voxel-face',
            support_id=support_id,
            logical_cell_id=logical_cell_id,
            axis=axis,
            end=end,
            outward_volume_bounds_m3=[_enc(Q(out_bounds[0])), _enc(Q(out_bounds[1]))],
            inward_volume_bounds_m3=[_enc(Q(in_bounds[0])), _enc(Q(in_bounds[1]))],
            face=dict(
                origin_m=_store_vec(origin),
                tangent_u=_store_vec(eu),
                tangent_v=_store_vec(ev),
                outward_normal=_store_vec(normal),
                coordinate_bounds_m=[[_enc(Q(lo)), _enc(Q(hi))] for lo, hi in bounds],
            ),
        )
        if extra:
            rec.update(extra)
        return rec

    def test_stage2_shell_cut_midpoint_two_way_and_signs(self):
        from types import SimpleNamespace
        from atlas_tectonics.integration.coupling import spatial_owner as SO
        from atlas_tectonics.integration.geometry import circular_moments as CM
        from atlas_tectonics.integration.geometry import differential_geometry as G
        from atlas_tectonics.integration.geometry import volume_bounds as B
        from atlas_tectonics.integration.geometry import wall_measures as W
        with threadpool_limits(1):
            budget = WorkBudget(64 << 20)
            # 1. Analytic disk & quarter-annulus scalar moment checks (including (0, 0) inside polygon).
            sq_disk = ((Q(-2), Q(-2)), (Q(2), Q(-2)), (Q(2), Q(2)), (Q(-2), Q(2)))
            m0, mx, my, mxx, mxy, myy = CM.disk_annular_moments_scalar(sq_disk, Q(1), Q(0))
            self.assertAlmostEqual(float(m0), math.pi, places=15)
            self.assertAlmostEqual(float(mx), 0.0, places=15)
            self.assertAlmostEqual(float(my), 0.0, places=15)
            self.assertAlmostEqual(float(mxx), math.pi / 4.0, places=15)
            self.assertAlmostEqual(float(myy), math.pi / 4.0, places=15)
            self.assertAlmostEqual(float(mxy), 0.0, places=15)

            q_unit = ((Q(0), Q(0)), (Q(1), Q(0)), (Q(1), Q(1)), (Q(0), Q(1)))
            qm0, qmx, qmy, qmxx, qmxy, qmyy = CM.disk_annular_moments_scalar(q_unit, Q(1), Q(1, 4))
            self.assertAlmostEqual(float(qm0), 3.0 * math.pi / 16.0, places=15)
            self.assertAlmostEqual(float(qmx), 7.0 / 24.0, places=15)
            self.assertAlmostEqual(float(qmy), 7.0 / 24.0, places=15)
            self.assertAlmostEqual(float(qmxx), 15.0 * math.pi / 256.0, places=15)
            self.assertAlmostEqual(float(qmyy), 15.0 * math.pi / 256.0, places=15)
            self.assertAlmostEqual(float(qmxy), 15.0 / 128.0, places=15)

            # 2. Live provider + PreparedSpatialTransport covering:
            #    - shell-cut u_n=0 edge accepted (outward s=+1 and inward s=-1)
            #    - moving-cut position and crossing time from the clipped strip
            #    - two-way velocity skip (W._one_way truthy dict, query_count == 0, no KeyError)
            #    - native-contact normal_polynomial skip (query_count == 0)
            #    - moving receipt -> fallback_counts['moving_interface']
            #    - zero integrated flux and a retained face outside its receipt bounds
            omega_rot = (Q(0), Q(-1), Q(0))
            n0_mc = (Q(math.sin(0.5)), Q(1), Q(math.cos(0.5)))
            sup_shell = self._make_support(
                'sup-shell', 'c_donor', omega=omega_rot, dt=Q(1), top_r=Q(1), bot_r=Q(1, 2), constraints={},
            )
            sup_in = self._make_support(
                'sup-in', 'c_recv', omega=omega_rot, dt=Q(1), top_r=Q(1), bot_r=Q(1, 2), constraints={},
            )
            sup_mc = self._make_support(
                'sup-mc', 'c_donor', omega=omega_rot, dt=Q(1), top_r=Q(10), bot_r=Q(0),
                constraints={'cut': dict(kind='rotated-normal', normal=[_enc(v) for v in n0_mc],
                                         angular_velocity_rad_s=[_enc(v) for v in omega_rot])},
            )
            sup_empty = self._make_support(
                'sup-empty', 'c_donor', omega=omega_rot, dt=Q(1), top_r=Q(10), bot_r=Q(0),
                constraints={'out': dict(kind='fixed-plane', normal=[_enc(0), _enc(1), _enc(0)], offset=_enc(5))},
            )
            sup_fzero = self._make_support(
                'sup-fzero', 'c_donor', omega=(Q(0), Q(0), Q(0)), dt=Q(1), top_r=Q(10), bot_r=Q(0), constraints={},
            )
            part = SimpleNamespace(supports=(sup_shell, sup_in, sup_mc, sup_empty, sup_fzero))
            # Verify W._one_way returns a non-empty truthy dict on the two-way face.
            tw_face = ((Q(0), Q(0), Q(0)), (Q(1), Q(0), Q(0)), (Q(0), Q(1), Q(0)),
                       (Q(0), Q(0), Q(1)), ((Q(-1), Q(1)), (Q(0), Q(1))))
            tw_ow = W._one_way(W._wall_velocities(tw_face, omega_rot), tw_face[4])
            self.assertIsInstance(tw_ow, dict)
            self.assertTrue(bool(tw_ow))
            self.assertEqual(tw_ow, {-1: False, 1: False})

            receipts = {
                'cert_out': self._fixed_receipt(
                    support_id='sup-shell', logical_cell_id='c_donor',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(0), Q(1)), (Q(0), Q(1))),
                    out_bounds=(Q(7, 24), Q(7, 24)), in_bounds=(Q(0), Q(0)),
                ),
                'cert_in': self._fixed_receipt(
                    support_id='sup-in', logical_cell_id='c_recv',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(0), Q(1), Q(0)), ev=(Q(1), Q(0), Q(0)),
                    normal=(Q(0), Q(0), Q(-1)), bounds=((Q(0), Q(1)), (Q(0), Q(1))),
                    out_bounds=(Q(0), Q(0)), in_bounds=(Q(7, 24), Q(7, 24)),
                ),
                'cert_mc': self._fixed_receipt(
                    support_id='sup-mc', logical_cell_id='c_donor',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(1), Q(2)), (Q(-1), Q(1))),
                    out_bounds=(Q(3, 2) - Q(1, 10**15), Q(3, 2) + Q(1, 10**15)), in_bounds=(Q(0), Q(0)),
                ),
                'cert_tw': self._fixed_receipt(
                    support_id='sup-shell', logical_cell_id='c_donor',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(-1), Q(1)), (Q(0), Q(1))),
                    out_bounds=(Q(1, 2), Q(1, 2)), in_bounds=(Q(1, 2), Q(1, 2)),
                ),
                'cert_np': self._fixed_receipt(
                    support_id='sup-shell', logical_cell_id='c_donor',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(0), Q(1)), (Q(0), Q(1))),
                    out_bounds=(Q(7, 24), Q(7, 24)), in_bounds=(Q(0), Q(0)),
                    extra={'normal_polynomial': [[0, 0, _enc(1)]]},
                ),
                'cert_mv': dict(kind='component-moving-radial-interface'),
                'cert_emp': self._fixed_receipt(
                    support_id='sup-empty', logical_cell_id='c_donor',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(1), Q(2)), (Q(0), Q(1))),
                    out_bounds=(Q(1), Q(1)), in_bounds=(Q(0), Q(0)),
                ),
                'cert_fzero': self._fixed_receipt(
                    support_id='sup-fzero', logical_cell_id='c_donor',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(1), Q(2)), (Q(0), Q(1))),
                    out_bounds=(Q(1), Q(1)), in_bounds=(Q(0), Q(0)),
                ),
                # Same moving cut as cert_mc on a shorter strip. The last node is empty.
                # First half gives 3/16. For y in [0, 1/4] the remaining duration is asin(y/x),
                # between y/x and 1.04 y/x. Thus total lies in [7/32, 11/50].
                'cert_mm': self._fixed_receipt(
                    support_id='sup-mc', logical_cell_id='c_donor',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(1), Q(2)), (Q(0), Q(1, 4))),
                    out_bounds=(Q(7, 32), Q(11, 50)), in_bounds=(Q(0), Q(0)),
                ),
            }
            receipts['cert_in'].pop('axis')
            receipts['cert_in'].pop('end')
            transfers = [
                dict(face_id=fid, donor='c_donor', receiver='c_recv', volume_m3=_enc(Q(1, 16)),
                     physical_certificate_id=cid)
                for fid, cid in (
                    ('f_out', 'cert_out'), ('f_in', 'cert_in'), ('f_mc', 'cert_mc'),
                    ('f_tw', 'cert_tw'), ('f_np', 'cert_np'), ('f_mv', 'cert_mv'),
                    ('f_emp', 'cert_emp'), ('f_fzero', 'cert_fzero'), ('f_mm', 'cert_mm'),
                )
            ]
            cells = [
                dict(cell_id='c_nbr', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                dict(cell_id='c_donor', kind='exterior', start_volume_m3=_enc(Q(1)),
                     end_volume_m3=_enc(Q(1) - Q(9, 16))),
                dict(cell_id='c_recv', kind='exterior', start_volume_m3=_enc(Q(1)),
                     end_volume_m3=_enc(Q(1) + Q(9, 16))),
            ]
            graph = dict(cells=cells, transfers=transfers, physical_measure_receipts=receipts)
            mesh = _make_mesh(
                [dict(cell_id='c_nbr', kind='exterior', centroid_m=(Q(-1), Q(0), Q(0))),
                 dict(cell_id='c_donor', kind='exterior', centroid_m=(Q(0), Q(0), Q(0))),
                 dict(cell_id='c_recv', kind='exterior', centroid_m=(Q(1), Q(0), Q(0)))],
                [('c_nbr', 'c_donor'), ('c_donor', 'c_recv')],
            )
            seen_specs = {}
            orig_moments = CM.disk_annular_moments_scalar
            query_calls = []

            def spy_moments(*args, **kwargs):
                query_calls.append(args[0])
                return orig_moments(*args, **kwargs)

            def provider(needed_transfers):
                for fi, fid, spec, reason in SO._plm_geometry_provider(
                    graph, needed_transfers, differential_partition=part, volume_tolerance=Q(1, 1000), budget=budget,
                    gl3=True,
                ):
                    if spec is not None:
                        seen_specs[fid] = spec
                    yield fi, fid, spec, reason

            # Also verify zero moment queries on two-way and native-contact alone.
            with mock.patch.object(CM, 'disk_annular_moments_scalar', side_effect=spy_moments):
                skip_only = list(SO._plm_geometry_provider(
                    graph,
                    [(3, 'f_tw', 'cert_tw', 'c_donor', 'c_recv'),
                     (4, 'f_np', 'cert_np', 'c_donor', 'c_recv')],
                    differential_partition=part, volume_tolerance=Q(1, 1000), budget=budget, gl3=True,
                ))
            self.assertEqual(len(query_calls), 0)
            self.assertEqual([(x[1], x[2], x[3]) for x in skip_only],
                             [('f_tw', None, 'two_way_velocity'), ('f_np', None, 'native_contact')])

            with PreparedSpatialTransport(
                graph, budget=budget, method='conservative-plm-gl3', start_mesh=mesh,
                transfer_geometry_provider=provider,
            ) as op:
                res = op.advance({'c': [Q(0), Q(1), Q(2)]}, state_id='s2t1', source_stage_id='flow',
                                 max_projection_errors={'c': Q(1, 10**9)}, nonnegative_fields=('c',))
            rec = res.record()
            fb = rec['first_order_fallback_transfers']
            sub = rec['first_order_fallback_subcounts']
            self.assertEqual(fb['moving_interface'], 1)
            self.assertEqual(sub['two_way_velocity'], 1)
            self.assertEqual(sub['native_contact'], 1)
            self.assertEqual(sub['midpoint_empty'], 2)
            self.assertEqual(sub['midpoint_flux_mismatch'], 0)
            self.assertEqual(fb['no_directed_flux_moment'], 4)
            self.assertNotIn('opposite_volume_enclosure', seen_specs['f_out'])
            # Three times over the whole step put 13/48 through f_mm, 24% too much. Shorter panels agree with
            # its limits, and with the centre of the exact flow: the integral of x (1/2 + asin(y/x)).
            y, w = np.polynomial.legendre.leggauss(40)
            x, y, w = 1.5 + y[:, None]/2, (y + 1)/8, np.outer(w, w)
            flow = w*x*(0.5 + np.arcsin(y/x))
            self.assertAlmostEqual(float(_q(seen_specs['f_mm']['midpoint_uv'][1])), (flow*y).sum()/flow.sum(), places=6)
            self.assertNotIn('flux_denominator_enclosure', seen_specs['f_out'])
            # Limits 10% higher: no number of panels agrees, so the face goes to first order.
            wrong = dict(receipts['cert_mm'], outward_volume_bounds_m3=[_enc(Q(77, 320)), _enc(Q(121, 500))])
            # A run that allows 20% between two volume calculations takes it.
            for tolerance, reason in (Q(1, 1000), 'midpoint_flux_mismatch'), (Q(1, 5), None):
                self.assertEqual([x[3] for x in SO._plm_geometry_provider(
                    dict(graph, physical_measure_receipts=dict(receipts, cert_mm=wrong)),
                    [(8, 'f_mm', 'cert_mm', 'c_donor', 'c_recv')], differential_partition=part,
                    volume_tolerance=tolerance, budget=budget, gl3=True,
                )], [reason])

            # The caller's decimal precision doesn't reach the sample times, and the outer two are a symmetric pair.
            times = []
            for precision in (10, 28, 90):
                with localcontext() as context, mock.patch.object(G, '_eval_decoded_constraint',
                                                                  wraps=G._eval_decoded_constraint) as sample:
                    context.prec = precision
                    self.assertEqual(len(list(provider([(2, 'f_mc', 'cert_mc', 'c_donor', 'c_recv')]))), 1)
                times.append(sorted({c.args[1] for c in sample.call_args_list}))
            self.assertEqual(times[0], times[1])
            self.assertEqual(times[1], times[2])
            self.assertLess(abs(times[0][0]+times[0][-1]-1), Q(1, 10**75))

            # The inward chart swaps the tangents. The same physical flux weights x = u or x = v.
            expected_x = 45.0 * math.pi / 224.0
            expected_y = 45.0 / 112.0
            for fid, x_axis in (('f_out', 0), ('f_in', 1)):
                uv = [_q(v) for v in seen_specs[fid]['midpoint_uv']]
                self.assertAlmostEqual(float(uv[x_axis]), expected_x, places=14)
                self.assertAlmostEqual(float(uv[1 - x_axis]), expected_y, places=14)

            # Integrate x over 1 <= x <= 2, x sin(t - 1/2) <= y <= 1 at the symmetric nodes.
            mc_uv = [float(_q(v)) for v in seen_specs['f_mc']['midpoint_uv']]
            h = math.sqrt(3 / 5) / 2
            self.assertAlmostEqual(mc_uv[1], 0.5 - 1.25 * (5 / 9) * math.sin(h)**2, places=12)
            t_mean = Q(0.5 - (14 / 9) * (5 / 9) * h * math.sin(h))
            self.assertAlmostEqual(mc_uv[1], 0.5 - 1.25 * (1.0 - math.sin(1.0)) / 2.0, places=4)

            # Displacement check: componentwise-negated omega, unpacked (x_start, rot_radius), omega==0 -> exact zero.
            mc_xf = (Q(float(mc_uv[0])), Q(float(mc_uv[1])), Q(0))
            disp_q = tuple(_q(v) for v in seen_specs['f_mc']['displacement_m'])
            with B._Arena(budget) as arena:
                x_start, rot_radius = W._rotated_normal(
                    mc_xf, tuple(-q for q in omega_rot), t_mean, t_mean, level=10, arena=arena,
                )
                zero_start, zero_rad = W._rotated_normal(mc_xf, (Q(0), Q(0), Q(0)), Q(1), Q(1), level=10, arena=arena)
            disp_analytic = (
                float(mc_xf[0]) * (1.0 - math.cos(t_mean)),
                0.0,
                float(mc_xf[0]) * math.sin(t_mean),
            )
            err_norm = math.sqrt(sum((float(disp_q[k]) - disp_analytic[k]) ** 2 for k in range(3)))
            self.assertLessEqual(err_norm, float(rot_radius) + 1e-15)
            for k in range(3):
                self.assertAlmostEqual(float(mc_xf[k] - x_start[k]), float(disp_q[k]), places=14)
            self.assertEqual(tuple(mc_xf[k] - zero_start[k] for k in range(3)), (Q(0), Q(0), Q(0)))
            self.assertEqual(zero_rad, Q(0))
            print('STAGE2_T1', json.dumps(dict(
                shell_uv=[round(expected_x, 12), round(expected_y, 12)],
                mc_y_c=mc_uv[1],
                mc_time_avg_ref=round(0.5 - 1.25 * (1.0 - math.sin(1.0)) / 2.0, 6),
                disp_err=err_norm,
                fb=fb,
                sub=sub,
            )), flush=True)

    def test_stage2_segmented_replay_parity_and_sparse_receipts(self):
        from contextlib import closing, nullcontext
        from pathlib import Path
        import tempfile
        from types import SimpleNamespace
        from atlas_tectonics._private.codecs import mesh_tables as M
        from atlas_tectonics._private.codecs.compact_contracts import proofs
        from atlas_tectonics._private.codecs.compact_store import CompactMeshStoreV3
        from atlas_tectonics._private.codecs.content_cache import ChargeSpec, create_retained_scope
        from atlas_tectonics._private.codecs.interval_store_set import IntervalStoreSet
        from atlas_tectonics._private.integration.geometry import live_spatial_patch as LSP
        from atlas_tectonics.integration.coupling import spatial_ale as SALE
        from atlas_tectonics.integration.coupling import spatial_owner as SO
        from atlas_tectonics.integration.coupling import spatial_transport as ST
        from atlas_tectonics.integration.geometry import differential_geometry as G
        from atlas_tectonics.integration.resources import canonical_json
        with threadpool_limits(1):
            budget = WorkBudget(1 << 28)
            # 1. Segmented CompactMeshStoreV3 parity vs dict mesh (zero iter_legacy_json / _json(start_mesh)).
            id0, id1, id2, id3 = ('1' * 64), ('2' * 64), ('3' * 64), ('4' * 64)
            dict_mesh = _make_mesh(
                [
                    dict(cell_id=id0, logical_cell_id=id0, kind='exterior',
                         volume_m3=Q(1), centroid_m=(Q(99), Q(0), Q(0)),
                         volume_centroid_m=(Q(0), Q(0), Q(0)),
                         metric_point_kind='strict kernel point; not the volume centroid'),
                    dict(cell_id=id1, logical_cell_id=id1, kind='exterior',
                         volume_m3=Q(1), centroid_m=(Q(1), Q(0), Q(0))),
                    dict(cell_id=id2, logical_cell_id=id2, kind='exterior',
                         volume_m3=Q(1), centroid_m=(Q(2), Q(0), Q(0)),
                         metric_point_kind='surrogate'),
                    dict(cell_id=id3, logical_cell_id=id3, kind='collar',
                         volume_m3=Q(1), centroid_m=(Q(-1), Q(0), Q(0))),
                ],
                [(id3, id0), (id0, id1), (id1, id2)],
            )
            # Replace synthetic face_ids with 64-hex IDs required by pack_mesh.
            for idx, face in enumerate(dict_mesh['faces']):
                new_fid = f'{idx + 10:064x}'
                old_fid = face['face_id']
                face['face_id'] = new_fid
                for cell in dict_mesh['cells']:
                    cell['faces'] = [[new_fid if f == old_fid else f, s] for f, s in cell['faces']]
            dict_mesh['support_tables'] = {}
            dict_mesh_id = __import__('hashlib').sha256(canonical_json(dict_mesh)).hexdigest()
            meta, arrays = M.pack_mesh(dict_mesh, support_writer=None, budget=budget)
            graph = dict(
                cells=[
                    dict(cell_id=id3, kind='collar', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                    dict(cell_id=id0, kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(3, 4))),
                    dict(cell_id=id1, kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(5, 4))),
                    dict(cell_id=id2, kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                ],
                transfers=[dict(face_id='f01', donor=id0, receiver=id1, volume_m3=_enc(Q(1, 4)))],
            )
            tgeom = {
                'f01': dict(
                    kind='fixed_wall', u_n_enclosure=[_enc(1), _enc(1)],
                    flux_denominator_enclosure=[_enc(1), _enc(1)],
                    weighted_moment=[_enc(Q(1, 2)), _enc(0), _enc(0)],
                    displacement_m=[_enc(Q(1, 4)), _enc(0), _enc(0)],
                    face_vertices_m=[_mesh_pt((Q(1, 2), Q(-1), Q(-1))), _mesh_pt((Q(1, 2), Q(1), Q(-1))),
                                     _mesh_pt((Q(1, 2), Q(1), Q(1))), _mesh_pt((Q(1, 2), Q(-1), Q(1)))],
                ),
            }
            with (tempfile.TemporaryDirectory() as folder, proofs(False),
                  closing(create_retained_scope(budget, process_epoch='s2-t2')) as scope,
                  closing(IntervalStoreSet.create_migration(str(Path(folder) / 'catalog.json'),
                                                            workflow_id='a' * 64, scope=scope)) as stores,
                  closing(stores.begin_interval(None, producer_identity='b' * 64, runtime_identity='c' * 64)) as store,
                  closing(scope.reserve(ChargeSpec('empty-sup', 64)).commit(None)) as sup_tok):
                source = SimpleNamespace(binding=SimpleNamespace(to_wire=lambda: {}), _owner=sup_tok,
                                         _partition=SimpleNamespace(record=SimpleNamespace(_read_batch=nullcontext)))
                codec = CompactMeshStoreV3(store, scope=scope, support_source=source)
                view = M.CompactMesh(meta, arrays, support_reader=None, expected_geometry_id=meta['geometry_id'],
                                     budget=budget, scope=scope)
                del arrays
                ref = codec.publish(view, producer='d' * 64)
                view.close()
                del view
                with closing(codec.open(ref, expected_geometry_id=meta['geometry_id'])) as cold:
                    self.assertIs(type(cold._arrays['int.bytes']), M.SegmentColumn)
                    keys = {c['cell_id']: i for i, c in enumerate(graph['cells'])}
                    orig_json = ST._json
                    with mock.patch.object(M.CompactMesh, 'iter_legacy_json',
                                           side_effect=AssertionError('must not call iter_legacy_json')), \
                         mock.patch.object(ST, '_json',
                                           side_effect=lambda v: (_ for _ in ()).throw(AssertionError('must not _json start_mesh'))
                                           if v is cold else orig_json(v)), \
                         mock.patch.object(M.SegmentColumn, '_flat_value',
                                           side_effect=AssertionError('must not call _flat_value')):
                        d_info = ST._read_start_mesh(dict_mesh, graph, keys, Q, start_mesh_id=dict_mesh_id, budget=budget)
                        c_info = ST._read_start_mesh(cold, graph, keys, Q, start_mesh_id=dict_mesh_id, budget=budget)
                        self.assertEqual(c_info, d_info)
                        with PreparedSpatialTransport(
                            graph, budget=budget, method='conservative-plm',
                            start_mesh=dict_mesh, start_mesh_id=dict_mesh_id, transfer_geometry=tgeom,
                        ) as d_op, PreparedSpatialTransport(
                            graph, budget=budget, method='conservative-plm',
                            start_mesh=cold, start_mesh_id=dict_mesh_id, transfer_geometry=tgeom,
                        ) as c_op:
                            stocks = {'c': [Q(0), Q(1), Q(2), Q(3)]}
                            d_res = d_op.advance(stocks, state_id='st', source_stage_id='src',
                                                 max_projection_errors={'c': Q(1, 10**9)}, nonnegative_fields=('c',))
                            c_res = c_op.advance(stocks, state_id='st', source_stage_id='src',
                                                 max_projection_errors={'c': Q(1, 10**9)}, nonnegative_fields=('c',))
                    self.assertEqual(c_res.result_id, d_res.result_id)
                    self.assertEqual(c_res.record()['geometry_binding'], d_res.record()['geometry_binding'])
                    self.assertEqual(c_res.record()['geometry_binding']['start_mesh_id'], dict_mesh_id)
                    self.assertNotIn('start_mesh_source', c_res.record()['geometry_binding'])
                    del d_res, c_res

            # 2. ReceiptSpan shared union scan (both call orders), interleaved A, B, A supports,
            #    compact view.support_index vs plain tuple, and O(1) live spec.
            omega = (Q(0), Q(-1), Q(0))
            sup_a = self._make_support('sup_A', 'd', omega=omega, dt=Q(1), top_r=Q(1), bot_r=Q(1, 2), constraints={})
            sup_b = self._make_support('sup_B', 'd', omega=omega, dt=Q(1), top_r=Q(1), bot_r=Q(1, 2), constraints={})
            receipts = {
                'r_a1': self._fixed_receipt(
                    support_id='sup_A', logical_cell_id='d',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(0), Q(1)), (Q(0), Q(1))),
                    out_bounds=(Q(7, 24), Q(7, 24)), in_bounds=(Q(0), Q(0)),
                ),
                'r_b': self._fixed_receipt(
                    support_id='sup_B', logical_cell_id='d',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(0), Q(1)), (Q(0), Q(1))),
                    out_bounds=(Q(7, 24), Q(7, 24)), in_bounds=(Q(0), Q(0)),
                ),
                'r_a2': self._fixed_receipt(
                    support_id='sup_A', logical_cell_id='d',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(0), Q(1)), (Q(0), Q(1))),
                    out_bounds=(Q(7, 24), Q(7, 24)), in_bounds=(Q(0), Q(0)),
                ),
                'r_mv': dict(kind='component-moving-radial-interface'),
                'r_np': self._fixed_receipt(
                    support_id='sup_A', logical_cell_id='d',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(0), Q(1)), (Q(0), Q(1))),
                    out_bounds=(Q(7, 24), Q(7, 24)), in_bounds=(Q(0), Q(0)),
                    extra={'normal_polynomial': [[0, 0, _enc(1)]]},
                ),
                'r_exp': self._fixed_receipt(
                    support_id='sup_B', logical_cell_id='d',
                    origin=(Q(0), Q(0), Q(0)), eu=(Q(1), Q(0), Q(0)), ev=(Q(0), Q(1), Q(0)),
                    normal=(Q(0), Q(0), Q(1)), bounds=((Q(0), Q(1)), (Q(0), Q(1))),
                    out_bounds=(Q(7, 24), Q(7, 24)), in_bounds=(Q(0), Q(0)),
                ),
            }
            payload = canonical_json(receipts)
            base_transfers = [
                dict(face_id='fa1', donor='d', receiver='r', volume_m3=_enc(Q(1, 16)), physical_certificate_id='r_a1'),
                dict(face_id='fb1', donor='d', receiver='r', volume_m3=_enc(Q(1, 16)), physical_certificate_id='r_b'),
                dict(face_id='fa2', donor='d', receiver='r', volume_m3=_enc(Q(1, 16)), physical_certificate_id='r_a2'),
                dict(face_id='fmv', donor='d', receiver='r', volume_m3=_enc(Q(1, 16)), physical_certificate_id='r_mv'),
                dict(face_id='fnp', donor='d', receiver='r', volume_m3=_enc(Q(1, 16)), physical_certificate_id='r_np'),
                dict(face_id='fexp', donor='d', receiver='r', volume_m3=_enc(Q(1, 16)), physical_certificate_id='r_exp'),
            ]
            span_keys = {}
            for surface_first in (True, False):
                with __import__('contextlib').ExitStack() as held:
                    rs = LSP.ReceiptSpan(payload, 0, len(payload), budget, held)
                    rec = dict(
                        cells=[
                            dict(cell_id='l', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                            dict(cell_id='d', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(5, 8))),
                            dict(cell_id='r', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(11, 8))),
                        ],
                        transfers=base_transfers,
                        physical_measure_receipts=rs,
                    )
                    with mock.patch.object(LSP.ReceiptSpan, 'materialize',
                                           side_effect=AssertionError('must not materialize ReceiptSpan')):
                        if surface_first:
                            skey = SALE._read_surface_key(rec, base_transfers[0])
                            self.assertIsNotNone(skey)
                            rf_mv = rs.receipt_fields(rec, 'r_mv', SO._PLM_RECEIPT_NAMES, face_names=SO._PLM_FACE_NAMES)
                            rf_np = rs.receipt_fields(rec, 'r_np', SO._PLM_RECEIPT_NAMES, face_names=SO._PLM_FACE_NAMES)
                        else:
                            rf_mv = rs.receipt_fields(rec, 'r_mv', SO._PLM_RECEIPT_NAMES, face_names=SO._PLM_FACE_NAMES)
                            rf_np = rs.receipt_fields(rec, 'r_np', SO._PLM_RECEIPT_NAMES, face_names=SO._PLM_FACE_NAMES)
                            skey = SALE._read_surface_key(rec, base_transfers[0])
                            self.assertIsNotNone(skey)
                        self.assertEqual(rf_mv, {'kind': 'component-moving-radial-interface'})
                        self.assertEqual(rf_np, {'has_normal_polynomial': True})
                        span_keys[surface_first] = set(rs.spans)
            self.assertEqual(span_keys[True], set(receipts))
            self.assertEqual(span_keys[False], set(receipts))

            # Compare real compact _Object/_Rows (RecordRef + view.support_index) vs
            # real issued sparse ReceiptSpan (shared_read + record_access + issued_identity + plain tuple),
            # keeping both materialize guards active across each entire call.
            from atlas_tectonics._private.codecs.record_tables import RecordCodec
            receipts['r_a2'].pop('axis')
            receipts['r_a2'].pop('end')

            class _CompactSupports:
                def __init__(self, items):
                    self._items = tuple(items)
                    idx = {s.support_id: i for i, s in enumerate(self._items)}
                    self.view = SimpleNamespace(support_index=lambda sid: idx.get(sid))
                def __len__(self):
                    return len(self._items)
                def __getitem__(self, i):
                    return self._items[i]

            m_s2 = _make_mesh(
                [dict(cell_id='l', kind='exterior', centroid_m=(Q(-1), Q(0), Q(0))),
                 dict(cell_id='d', kind='exterior', centroid_m=(Q(0), Q(0), Q(0))),
                 dict(cell_id='r', kind='exterior', centroid_m=(Q(1), Q(0), Q(0)))],
                [('l', 'd'), ('d', 'r')],
            )
            rec_s2_dict = dict(
                schema='atlas.spatial-ale-graph.v1',
                start_time_s=_enc(Q(0)),
                end_time_s=_enc(Q(1)),
                cells=[
                    dict(cell_id='l', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1))),
                    dict(cell_id='d', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(5, 8))),
                    dict(cell_id='r', kind='exterior', start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(11, 8))),
                ],
                transfers=base_transfers,
                physical_measure_receipts=receipts,
            )
            results = []
            midpoint_counts = []
            with proofs(False), closing(create_retained_scope(budget, process_epoch='s2-t2-graph')) as gscope:
                for use_compact in (True, False):
                    part = SimpleNamespace(
                        supports=(_CompactSupports((sup_a, sup_b)) if use_compact else (sup_a, sup_b)),
                    )
                    with __import__('contextlib').ExitStack() as call_stack, \
                         mock.patch.object(LSP.ReceiptSpan, 'materialize',
                                           side_effect=AssertionError('must not materialize ReceiptSpan')), \
                         mock.patch.object(LSP, 'materialize_receipts_record',
                                           side_effect=AssertionError('must not call materialize_receipts_record')), \
                         mock.patch.object(G, '_support_component', wraps=G._support_component) as sc_spy:
                        if use_compact:
                            packed = RecordCodec().pack_record(
                                rec_s2_dict, record_schema='atlas.spatial-working-record.v1',
                                scope=gscope, check=lambda: None,
                            )
                            ref = packed.root()
                            call_stack.callback(ref.close)
                            rec_s2 = LSP._Object(ref, call_stack)
                            self.assertIs(type(rec_s2['transfers']), LSP.VALIDATION._Rows)
                            self.assertIs(type(rec_s2['cells']), LSP.VALIDATION._Rows)
                            self.assertEqual(len(rec_s2['transfers']), 6)
                        else:
                            graph_holder = SALE._issue(SALE.SpatialALEGraph, rec_s2_dict, budget)
                            call_stack.enter_context(LSP.shared_read(graph_holder))
                            rec_s2 = call_stack.enter_context(LSP.record_access(graph_holder))
                            self.assertIs(type(rec_s2['physical_measure_receipts']), LSP.ReceiptSpan)
                            call_stack.enter_context(LSP.issued_identity(rec_s2, graph_holder.geometry_id))
                        with PreparedSpatialTransport(
                            rec_s2, budget=budget, method='conservative-plm', start_mesh=m_s2,
                            transfer_geometry_provider=lambda nt, g=rec_s2, p=part: SO._plm_geometry_provider(
                                g, nt, differential_partition=p, volume_tolerance=Q(1, 1000), budget=budget,
                            ),
                        ) as op:
                            self.assertEqual(sc_spy.call_count, 4)  # r_a1, r_b, r_a2, r_exp
                            midpoint_counts.append(len(op._plm['face_offsets']))
                            res = op.advance({'c': [Q(0), Q(1), Q(2)]}, state_id='s2t2', source_stage_id='flow',
                                             max_projection_errors={'c': Q(1, 10**9)}, nonnegative_fields=('c',))
                        results.append((res.result_id, res.record()))
                        del res, rec_s2
                        if use_compact:
                            del packed, ref
                        else:
                            del graph_holder
            self.assertEqual(midpoint_counts, [4, 4])
            self.assertEqual(results[0][0], results[1][0])
            self.assertEqual(results[0][1]['first_order_fallback_transfers']['moving_interface'], 1)
            self.assertEqual(results[0][1]['first_order_fallback_subcounts']['native_contact'], 1)
            self.assertEqual(budget.reserved_bytes, 0)
            print('STAGE2_T2', json.dumps(dict(
                compact_rows_issued_sparse_result_id_match=True,
                midpoint_counts=midpoint_counts,
                span_union_size=len(span_keys[True]),
                fb=results[0][1]['first_order_fallback_transfers'],
                sub=results[0][1]['first_order_fallback_subcounts'],
            )), flush=True)

    def test_stage2_driver_transport_method_threading(self):
        from contextlib import contextmanager, nullcontext
        from pathlib import Path
        import tempfile
        from types import SimpleNamespace
        from atlas_tectonics._private.integration import fresh_interval_driver as FID
        from atlas_tectonics._private.integration.geometry import runtime_spatial_fixture as RSF
        from atlas_tectonics._private.integration.heat.heat_interval_spec import POLICY
        # Part 1: intercept admission in create_root, reopen_root, and advance_first_interval.
        seen_calls = []

        @contextmanager
        def fake_admission(*args, **kwargs):
            seen_calls.append(kwargs.get('transport_method'))
            raise StopIteration('intercepted')

        dummy_m = SimpleNamespace(
            J=SimpleNamespace(I=SimpleNamespace(F=SimpleNamespace(
                FUNCTIONS=SimpleNamespace(PARALLEL=SimpleNamespace(strict=lambda: '')),
            ))),
        )
        dummy_guard = SimpleNamespace(check3=SimpleNamespace(forward=lambda *a, **kw: nullcontext()))
        with mock.patch.object(FID, '_seed_pinned'), \
             mock.patch.object(FID, 'initial_admission_workers', return_value=0), \
             mock.patch.object(FID, 'admission', side_effect=fake_admission), \
             mock.patch.object(FID, '_stages', return_value=()), \
             mock.patch.object(FID, '_ticks', return_value=()), \
             mock.patch.object(FID, 'pool_widths', return_value={'widths': {}}), \
             mock.patch.object(FID, 'samples_saved', return_value=nullcontext()), \
             mock.patch('atlas_tectonics._private.codecs.compact_restart_patch.require_capture_route'), \
             mock.patch('atlas_shared.machine.resources_monitor.launch_load', return_value=0):
            legacy = SimpleNamespace(metadata=lambda key: {'exterior_owner': None})
            saved = SimpleNamespace(metadata=lambda key: {'exterior_owner': {
                'schema': 'atlas.spatial-exterior-owner.v1', 'method': 'conservative-plm'}})
            advance = dict(guard=dummy_guard, record={}, save=lambda: None, query_checkpoints=None, finish=None)
            for fn, extra in (
                (FID.create_root, dict(open_store=None, finish_root=None)),
                (FID.reopen_root, dict(store=legacy, expected_root={'root_key': 'root'})),
                (FID.advance_first_interval, dict(store=legacy, expected_root={'root_key': 'root'}, **advance)),
            ):
                for kw in ({}, {'transport_method': 'conservative-plm'}):
                    with self.assertRaises(StopIteration):
                        fn(dummy_m, budget=None, artifacts=Path('.'), phase=lambda *_: None, **extra, **kw)
            for fn, extra in (
                (FID.reopen_root, dict(store=saved, expected_root={'root_key': 'root'})),
                (FID.advance_first_interval, dict(store=None, expected_root={'transport_method': 'conservative-plm-gl3'},
                                                  **advance)),
                (FID.advance_successor_interval, dict(store=legacy, expected_root={'root_key': 'root'},
                                                      lineage=None, **advance)),
            ):
                with self.assertRaises(StopIteration):
                    fn(dummy_m, budget=None, artifacts=Path('.'), phase=lambda *_: None, **extra)
        self.assertEqual(seen_calls, ['implicit-upwind', 'conservative-plm'] * 3 + [
            'conservative-plm', 'conservative-plm-gl3', 'implicit-upwind',
        ])

        # Part 2: drive REAL fresh_interval_driver.admission wrapper with stand-ins down to initial_spatial_owner.
        owner_calls = []

        @contextmanager
        def fake_owner(*args, **kwargs):
            owner_calls.append(kwargs.get('transport_method'))
            yield SimpleNamespace()

        stub_case = dict(collar=None, funding=None)
        stub_m = SimpleNamespace(
            J=SimpleNamespace(
                METHOD='hybrid-mimetic',
                I=SimpleNamespace(F=SimpleNamespace(FUNCTIONS=SimpleNamespace(PARALLEL=SimpleNamespace(
                    configure=lambda workers=None: 0,
                    chosen_again=lambda fn: nullcontext(),
                )))),
            ),
            D=SimpleNamespace(POLICY={}),
            ExecutionContext=lambda name: nullcontext(),
            radial_differential_fixture=lambda **kw: contextmanager(lambda: (yield stub_case))(),
            ArrayStore=lambda *a, **kw: contextmanager(lambda: (yield SimpleNamespace(statistics=lambda: {})))(),
            StoreLimits=lambda **kw: kw,
            Compression=lambda **kw: kw,
            spatial=SimpleNamespace(
                initial_partition=lambda *a, **kw: (None, None),
                initial_metrics=lambda *a, **kw: (None, None),
                initial_spatial_owner=fake_owner,
            ),
        )
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(FID, 'heat_workers', return_value=0):
            for kw in ({}, {'transport_method': 'conservative-plm'}):
                with FID.admission(stub_m, budget=None, artifacts=Path(td), phase=lambda *_: None, **kw):
                    pass
        self.assertEqual(owner_calls, ['implicit-upwind', 'conservative-plm'])

        # Confirm runtime_spatial_fixture.initial_spatial_owner forwards method=transport_method.
        import numpy as np
        fwd_methods = []
        fake_funding = SimpleNamespace(
            descriptor=lambda: dict(component_keys=[], excluded_static_cells=[]),
            arrays=lambda: {'enthalpy_j': np.zeros(0)},
            exterior_remainder=lambda: (),
        )
        fake_case = dict(budget=None, funding=fake_funding, collar=None,
                         registry=SimpleNamespace(registry_id='r', rows=()), finite_rows=(),
                         state=SimpleNamespace(fields=SimpleNamespace(array=lambda name: np.zeros(0))))
        @contextmanager
        def fake_pso(*args, **kwargs):
            fwd_methods.append(kwargs.get('method'))
            yield SimpleNamespace()
        with mock.patch.object(RSF, 'PreparedFiniteStocks', side_effect=lambda *a, **kw: nullcontext()), \
             mock.patch.object(RSF, 'PreparedSpatialOwner', side_effect=fake_pso):
            for kw in ({}, {'transport_method': 'conservative-plm'}):
                with RSF.initial_spatial_owner(fake_case, None, None, None, measure_policy=POLICY, **kw):
                    pass
        self.assertEqual(fwd_methods, ['implicit-upwind', 'conservative-plm'])
        print('STAGE2_T3A', json.dumps(dict(wrapper_calls=seen_calls, admission_calls=owner_calls,
                                            fixture_calls=fwd_methods)), flush=True)


@unittest.skipUnless(SEEDED, 'the checkpoint store needs PYTHONHASHSEED=0 from interpreter start; run by the test below')
class Stage2Saves(unittest.TestCase):
    def test_stage2_save_restore_wiring_and_identity(self):
        from pathlib import Path
        import tempfile
        from types import SimpleNamespace
        import numpy as np
        from atlas_tectonics._private.codecs.compact_contracts import proofs, proving
        from atlas_tectonics._private.integration.heat.heat_interval_spec import POLICY
        from atlas_tectonics.integration import endpoint_checkpoints as EC
        from atlas_tectonics.integration.coupling import spatial_ale as SALE
        from atlas_tectonics.integration.coupling.spatial_owner import PreparedSpatialOwner
        from atlas_tectonics.integration.geometry.dual_measures import B_NAME
        with threadpool_limits(1), tempfile.TemporaryDirectory() as td:
            budget = WorkBudget(64 << 20)
            funding = SimpleNamespace(
                funding_id='1' * 64,
                descriptor=lambda: dict(
                    source=dict(kind='synthetic'), time_s=0.0,
                    component_keys=[['p', 0]], native_initial_state_id='2' * 64,
                ),
                exterior_remainder=lambda: [dict(
                    patch_id='p', sublayer=0,
                    stocks=dict(volume_m3=_enc(Q(1)), mass_kg=_enc(Q(1)),
                                enthalpy_j=_enc(Q(0)), source_kappa_mass_kg=_enc(Q(0))),
                )],
                arrays=lambda: {'tracer:source_kappa': np.zeros(1), 'component_mass_kg': np.zeros((1, 0))},
            )
            collar = SimpleNamespace(
                plan_id='3' * 64,
                _native=SimpleNamespace(_material=SimpleNamespace(
                    conductivity_w_m_k=1.0, heat_capacity_j_kg_k=1.0, density_kg_m3=1.0,
                )),
            )
            init_bounds = SimpleNamespace(
                bounds_id='4' * 64,
                record=lambda: dict(
                    grid_id='5' * 64, start_support_id='6' * 64, prior_trajectory_id='7' * 64,
                    trajectory={'segments': []},
                    cells=[dict(kind='exterior', cell_id='e0', source_key=['p', 0],
                                start_volume_bounds_m3=[_enc(Q(1)), _enc(Q(1))])],
                ),
            )
            mesh_rec = dict(
                schema='atlas.source-bound-exterior-thermal-mesh.v1',
                cells=[dict(cell_id='e0', logical_cell_id='e0', kind='exterior',
                            volume_m3=_enc(Q(1)), centroid_m=_mesh_pt((0, 0, 0)), faces=[])],
                faces=[],
            )
            init_mesh = SimpleNamespace(geometry_id='8' * 64, record=lambda: mesh_rec)
            flow_stage = SimpleNamespace(
                result_id='9' * 64,
                inventory=SimpleNamespace(array_names=(), array=lambda k: np.zeros(0)),
            )
            closed_graph = SALE._issue(
                SALE.SpatialALEGraph,
                dict(schema='atlas.spatial-ale-graph.v1',
                     start_time_s=_enc(Q(0)), end_time_s=_enc(Q(1)),
                     cells=[dict(kind='exterior', cell_id='e0', source_key=['p', 0],
                                 start_volume_m3=_enc(Q(1)), end_volume_m3=_enc(Q(1)))],
                     transfers=[]),
                budget,
            )
            errs = {'component_mass_kg:0': Q(1, 10**9), 'enthalpy_j': Q(1, 10**9),
                    'tracer:source_kappa': Q(1, 10**9), B_NAME: Q(1, 10**9)}
            ctx_a = SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
            ctx_b = SimpleNamespace(identity='b' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
            save_dir = Path(td) / 'ckpt'
            save_dir.mkdir()
            with proofs(False):
                self.assertFalse(proving())
                owner_v2 = PreparedSpatialOwner(
                    funding, collar, init_bounds, init_mesh,
                    method='conservative-plm', max_projection_errors=errs, budget=budget, measure_policy=POLICY,
                )
                owner_v1 = PreparedSpatialOwner(
                    funding, collar, init_bounds, init_mesh,
                    method='implicit-upwind', max_projection_errors=errs, budget=budget, measure_policy=POLICY,
                )
                self.assertNotEqual(owner_v2.owner_id, owner_v1.owner_id)
                with EC.EndpointCheckpoints(save_dir, context=ctx_a, budget=budget) as s1:
                    step_saved = owner_v2.transport(
                        owner_v2.initial_state, flow_stage, closed_graph, endpoint_checkpoints=s1,
                    )
                    self.assertEqual(s1.transport['status'], 'saved')
                self.assertEqual(step_saved.result.record()['schema'], 'atlas.spatial-conservative-transport.v2')
                self.assertEqual(step_saved.result.record()['geometry_binding']['start_mesh_id'], init_mesh.geometry_id)
                with EC.EndpointCheckpoints(save_dir, context=ctx_b, budget=budget) as s2:
                    with mock.patch.object(PreparedSpatialTransport, 'advance',
                                           side_effect=AssertionError('must restore without advancing')):
                        step_restored = owner_v2.transport(
                            owner_v2.initial_state, flow_stage, closed_graph, endpoint_checkpoints=s2,
                        )
                    self.assertEqual(s2.transport['status'], 'restored')
                self.assertEqual(step_restored.result_id, step_saved.result_id)
                self.assertEqual(step_restored.result.record()['schema'], 'atlas.spatial-conservative-transport.v2')
                # Default v1 owner produces v1 schema and misses v2 checkpoint cleanly.
                with EC.EndpointCheckpoints(save_dir, context=ctx_b, budget=budget) as s_v1:
                    step_v1 = owner_v1.transport(
                        owner_v1.initial_state, flow_stage, closed_graph, endpoint_checkpoints=s_v1,
                    )
                    self.assertEqual(s_v1.transport['status'], 'saved')
                self.assertEqual(step_v1.result.record()['schema'], 'atlas.spatial-implicit-transport.v1')
                self.assertNotEqual(step_v1.result_id, step_saved.result_id)
                owner_v2.close()
                owner_v1.close()
            print('STAGE2_T3B', json.dumps(dict(
                v2_schema=step_saved.result.record()['schema'],
                v1_schema=step_v1.result.record()['schema'],
                owner_ids_distinct=True,
                cross_method_miss=True,
                zero_transfers_only=True,
            )), flush=True)


class Stage2SavesWiring(unittest.TestCase):
    @unittest.skipIf(SEEDED, 'already seeded')
    def test_seeded_run(self):
        assert_seeded_run(self, f'{__name__}.Stage2Saves', 1)


def measurements(wide=False):
    for route in ('ordered', 'equivariant', 'finite'):
        yield 'routes', 16, 2, Q(1), route
    for n in ((20, 40, 80, 160, 320) if wide else (20, 40, 80)):
        yield 'space', n, n//5, Q(1), 'ordered'
    for n in (32, 64):
        for steps in (1, 2, 4, 8, 16, 32):
            yield 'time', n, steps, Q(n, 5*steps), 'ordered'
    for nu in (Q(1, 10000), Q(7, 2000), Q(1), Q(250)):
        yield 'single', 16, 1, nu, 'ordered'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refine', action='store_true', help='Include 160 and 320 cells.')
    parser.add_argument('--plm-chains', action='store_true', help='Run long PLM cosine and sharp-step chains.')
    args = parser.parse_args()
    passed = True
    prev = None
    with threadpool_limits(1):
        if args.plm_chains:
            _plm_chain_measurements()
            raise SystemExit(0)
        for study, n, steps, nu, route in measurements(args.refine):
            start = perf_counter()
            try:
                row = _case(n, steps, nu, route)
                if study == 'space' and prev:
                    for key, d in row['fields'].items():
                        d['ratios'] = {m: prev[key][m]/d[m] for m in ('mae', 'rms') if d[m]}
                passed &= _passed(row)
                prev = row['fields'] if study == 'space' else None
            except TectonicsError as exc:
                row = dict(n=n, steps=steps, nu=float(nu), route=route, refusal=str(exc))
                prev = None
                passed = False
            print(json.dumps(dict(row, study=study, elapsed_s=perf_counter()-start)), flush=True)
    raise SystemExit(int(not passed))
