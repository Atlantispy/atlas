"""Fixed-topology one-dimensional transport, including exact finite-stock accounts."""
import argparse
from contextlib import nullcontext
from fractions import Fraction as Q
import json
import math
from time import perf_counter
import unittest

from threadpoolctl import threadpool_limits

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.coupling.spatial_ale import _stock_physical_key
from atlas_tectonics.integration.coupling.spatial_reservoir import PreparedFiniteStocks
from atlas_tectonics.integration.coupling.spatial_transport import PreparedSpatialTransport
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q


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
    args = parser.parse_args()
    passed = True
    prev = None
    with threadpool_limits(1):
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
