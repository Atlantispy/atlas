"""Read-only conservation report for fresh finite-stock differential intervals.

The sealed producer accounts are inputs. This does not qualify a solver, compare
against a control run or admit a pending restart.
SPDX-License-Identifier: AGPL-3.0-only
"""
import argparse
from contextlib import ExitStack, closing, contextmanager
import sys

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.codecs.compact_restart_store import CompactRestartStore
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.integration.geometry import spatial_records_patch as records
from atlas_tectonics._private.integration.geometry import spatial_validation_patch as views
from atlas_tectonics._private.integration.heat import snapshot_store as heat
from atlas_tectonics.integration.coupling.regional_inventory import _encoded, _q, _total
from atlas_tectonics.integration.coupling.regional_workflow import (
    CollarWorkflow, _inventory_sections, _spatial_blob)
from atlas_tectonics.integration.geometry.dual_measures import (
    TRANSPORT_AUDIT_L1_KEYS, transport_audit)
from atlas_tectonics.integration.resources import canonical_json

_FIELDS = ('component_mass_kg', 'enthalpy_j')
_SOURCES = ('enthalpy_before_sources_j', 'enthalpy_after_sources_j', 'requested_source_energy_j')
_L1 = TRANSPORT_AUDIT_L1_KEYS


def _inventory(arrays, state, cells, budget, cancel, *, exterior=None):
    finite = state['finite_stock_state']
    stocks = finite['stocks']
    ids = {r['stock_id'] for r in stocks}
    if not ids or len(ids) != len(stocks) or ids != finite['projection_accounts'].keys():
        raise ValueError('incomplete finite stock accounts')
    fields = {name: arrays[name] for name in _FIELDS}
    count = len(fields['component_mass_kg'])
    if not count or count != sum(k.startswith('component_mass_kg:') for k in state['projection_accounts']):
        raise ValueError('incomplete component inventory')
    sections = _inventory_sections(fields, state, cells, budget, balance=True, cancel=cancel, exterior=exterior)
    physical = {k: sum(sections[s][k] for s in ('native', 'exterior', 'finite')) for k in sections['native']}
    accounted = {k: sum(section[k] for section in sections.values()) for k in physical}
    for totals in (physical, accounted):
        totals['total_mass_kg'] = sum(v for k, v in totals.items() if k.startswith('component_mass_kg:'))
    return dict(physical=physical, accounted=accounted, stocks=ids, owner=finite['owner_id'])


def _net_heat(arrays, ledger):
    before, after, requested = (_total(arrays['source-audit:'+name]) for name in _SOURCES)
    issued = after-before
    source = _q(ledger['exact_source_energy_j'])
    outward = _q(ledger['exact_outward_boundary_energy_j'])
    return dict(donor_issued=issued, donor_requested=requested, issued_minus_requested=issued-requested,
                joined_source=source, outward=outward, net=issued+source-outward)


def _balance(parent, current, energy):
    if (parent['stocks'] != current['stocks'] or parent['owner'] != current['owner']
            or parent['accounted'].keys() != current['accounted'].keys()):
        raise ValueError('retained inventory domain changed')
    result = {'heat_j': {k: _encoded(v) for k, v in energy.items()}}
    for kind in ('physical', 'accounted'):
        change = {k: v-parent[kind][k] for k, v in current[kind].items()}
        change['enthalpy_j'] -= energy['net']
        result[kind+'_residual'] = {k: _encoded(v) for k, v in change.items()}
        if kind == 'accounted':
            result['accounted_closed'] = not any(change.values())
    return result


def _audit(exchange, policy, transport_id, *, budget, transport=None):
    saved = exchange['dual_measure_audit']
    if saved['transport_id'] != transport_id:
        raise ValueError('stored audit belongs to another transport')
    prior, rebase, initial, end, numerical = (_q(saved[k]) for k in _L1)
    limit = _q(policy['max_l1_material_error_m3'])
    within = (min(prior, rebase, initial, end, numerical) >= 0 and max(prior, initial, end) <= limit
              and rebase <= _q(policy['max_l1_rebase_m3']))
    agrees = None
    if transport is not None:
        # As in spatial_owner.validate_exchange, use the augmented graph and the
        # producer's prior geometry. This checks consistency, not independent geometry.
        actual = transport_audit(exchange['finite_proposal']['graph'], transport,
            {k: _q(v) for k, v in saved['prior_geometry_m3'].items()}, policy, budget=budget)
        agrees = saved == actual
    return dict(transport_id=transport_id, geometry_id=saved['geometry_id'], policy=policy,
                stored={k: saved[k] for k in _L1}, within_l1_limits=within,
                contraction=end <= initial+numerical, recomputed_equal=agrees)


def _heat(store, ref, expected, arrays, cancel):
    # The heat header's "ledger" is a description. Only the checkpoint owns the amounts.
    with views.access(ref) as header:
        receipt = header['checkpoint']
        meta = receipt['metadata']
        if not heat._receipt(receipt, expected, meta['bindings']):
            raise ValueError('compact heat checkpoint required')
        with closing(heat._ledger_record(heat.SegmentBackend(), store.resolver, meta,
                                         store.scope, cancel)) as record:
            with record.root() as ledger, views.access(ledger) as values:
                return _net_heat(arrays, values)


def _endpoint(store, entry, parent, budget, cancel, recompute, retained, *,
              baseline_key=None, proved=False, inputs=None):
    old = None if parent is None else parent['key']
    key = baseline_key or (CollarWorkflow._key('root', store.workflow_id) if old is None
                           else CollarWorkflow._key('successor', old))
    if store._alias(key) != entry.head:
        raise ValueError('catalogue head differs from workflow sequence')
    manifest = store._manifest(key)
    row = manifest['metadata']
    header = row['exterior_state']
    if (row['key'] != key or row['workflow_id'] != store.workflow_id or row['sequence'] != entry.interval
            or row['funding_id'] != header['funding_id']):
        raise ValueError('inconsistent retained head')
    endpoint = dict(key=key, funding=row['funding_id'], state=header['state_id'], collar=row['state']['result_id'])
    refs = dict(header['record_blobs'])
    names = list(_FIELDS)
    native = old is None and 'array' in refs['state']
    if native:
        names.append(refs['state']['array'])
    if old is not None:
        advance = row['exterior_advance']
        if (row['parent_key'] != old or row['funding_id'] != parent['funding']
                or header['parent_state_id'] != parent['state'] or advance['parent_state_id'] != parent['state']
                or advance['parent_collar_state_id'] != parent['collar'] or header['collar_state_id'] != endpoint['collar']
                or advance['state_id'] != endpoint['state'] or advance['source_audit_id'] != row['advance']['source_audit_id']):
            raise ValueError('different retained parent or source')
        names.extend('source-audit:'+k for k in _SOURCES)
        for name in (() if inputs is not None
                     else ('heat', 'exchange', 'transport') if recompute
                     else ('heat', 'exchange')):
            refs[name] = advance['record_blobs'][name]
    arrays = store._read_arrays(key, {n: manifest['arrays'][n] for n in names}, budget)
    # Retain exact partials, endpoint differences and hexadecimal report values.
    retained.enter_context(budget.reserve(1_048_576 + 4*refs['state']['bytes'] +
        4*sum(v.nbytes for v in arrays.values()), category='retained-balance-totals'))
    with ExitStack() as stack:
        if native:
            state = _spatial_blob(arrays[names[-1]], budget, stack)
            cells = state['cells']
        else:
            opened = stack.enter_context(records.open_records(store, refs, budget=budget, cancel=cancel,
                                                               prove=not proved))
            state = stack.enter_context(views.access(opened['state']))
            cells = None if inputs is not None else stack.enter_context(opened['state'].field('cells'))
        if state['state_id'] != header['state_id']:
            raise ValueError('different exterior state')
        current = _inventory(arrays, state, cells, budget, cancel,
                             exterior=None if inputs is None else inputs['exterior'])
        if old is None:
            return endpoint, current, None
        if inputs is None:
            exchange = stack.enter_context(views.access(opened['exchange']))
            energy = _heat(store, opened['heat'], advance['joined_heat_id'], arrays, cancel)
            audit = _audit(exchange, state['measure_policy'], advance['global_transport_id'],
                           budget=budget, transport=opened.get('transport'))
        else:
            energy = _net_heat(arrays, inputs['heat'])
            saved_audit = inputs['dual_measure_audit']
            audit = dict(
                transport_id=advance['global_transport_id'],
                geometry_id=saved_audit['geometry_id'],
                policy=state['measure_policy'],
                stored={k: saved_audit[k] for k in _L1},
                within_l1_limits=True,
                contraction=True,
                recomputed_equal=None)
        return endpoint, current, dict(interval=entry.interval, endpoint=endpoint, material_m3=audit,
            conservation=_balance(parent['inventory'], current, energy))


def _totals(inventory, convert):
    return {kind: {k: convert(v) for k, v in inventory[kind].items()} for kind in ('physical', 'accounted')}


def pending_balance(store, producer, *, root=None, cancel=None, proved=False):
    """Fold the pending endpoint. Only legacy or unanchored starts need a parent read."""
    entry = store.store_set.pending_entry
    saved = producer.get('parent_balance')
    if saved is None:
        if root is None:
            root = store.metadata(producer['root']['root_key'])
        if (root.get('geometry_family') != 'differential-plate-component-partition-v1'
                or 'finite_stocks' not in root['exterior_owner']):
            return {'status': 'not_applicable'}
    elif saved['status'] == 'not_applicable':
        return saved

    budget = store.scope.run_budget
    cancel = heat._token(cancel)
    with store._read_scope(), ExitStack() as retained, budget.reserve(
            8*store.limits.max_manifest_bytes, category='retained-balance-manifest'):
        parent = None
        if saved is not None:
            inventory = dict(owner=saved['owner'], stocks=set(saved['stocks']), **_totals(saved, _q))
            parent = dict(saved['endpoint'], inventory=inventory)
        elif entry.interval:
            previous = store.store_set._entries()[-2]
            endpoint, inventory, _ = _endpoint(store, previous, None, budget, cancel, False, retained,
                                               baseline_key=producer['parent_key'])
            parent = dict(endpoint, inventory=inventory)
        # Full readers and successors without saved inputs use the cell fold.
        inputs = None if proved or not entry.interval else producer['runner'].get('balance_inputs')
        endpoint, current, row = _endpoint(store, entry, parent, budget, cancel, False, retained,
                                           proved=proved, inputs=inputs)
        return dict(status='recorded', owner=current['owner'], stocks=sorted(current['stocks']),
                    endpoint=endpoint, **_totals(current, _encoded), interval_balance=row, r0_comparison='UNRESOLVED')


@contextmanager
def report_catalog(path, *, scope, cancel=None, recompute=False):
    """Yield a budget-held report after the sealed read batch closes. Missing data refuses.

    The caller owns the scope. Consume/serialise the report within this context.
    No R0 certificates are stored here. A missing comparison cannot pass.
    """
    budget = scope.run_budget
    cancel = heat._token(cancel)
    with ExitStack() as retained:
        with CompactRestartStore.open_catalog(path, scope=scope, cancel=cancel) as store, store._read_scope():
            entries = store.store_set._entries()
            if len(entries) < 2:
                raise ValueError('a root and an adopted successor are required')
            result = dict(schema='atlas.retained-balance.v1', catalog=store.accepted_catalog_digest,
                          workflow=store.workflow_id, r0_comparison='UNRESOLVED', intervals=[])
            parent = None
            for entry in entries:
                records._check(cancel)
                with budget.reserve(8*store.limits.max_manifest_bytes, category='retained-balance-manifest'):
                    endpoint, inventory, report = _endpoint(store, entry, parent, budget, cancel, recompute, retained)
                if report is None:
                    result['root'] = endpoint
                else:
                    result['intervals'].append(report)
                parent = dict(endpoint, inventory=inventory)
        yield result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog')
    parser.add_argument('--recompute', action='store_true', help='recompute the stored transport audit')
    args = parser.parse_args(argv)
    budget = WorkBudget(1 << 30, max_predicate_work_units=1 << 44)
    with closing(create_retained_scope(budget, process_epoch='retained-balance')) as scope:
        with report_catalog(args.catalog, scope=scope, recompute=args.recompute) as report:
            sys.stdout.buffer.write(canonical_json(report))


if __name__ == '__main__':
    main()
