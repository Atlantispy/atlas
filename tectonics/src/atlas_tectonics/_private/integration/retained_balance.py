"""Conservation balances for live and saved finite-stock differential intervals.

The offline report reads sealed accounts. It does not qualify a solver, compare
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
from atlas_tectonics.integration.coupling.routing_views import _FailureOwner
from atlas_tectonics.integration.coupling.spatial_transport import (
    _add_profile, _exact_bits, _hex_pair_bits, _rational_encoding_storage,
    _rational_storage, _sum_profile_bits)
from atlas_tectonics.integration.resources import _retain_result, canonical_json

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


class _RetainedBalance(dict):
    __slots__ = ('__weakref__', 'retained_bytes')


def balance_applies(parent_balance, root_metadata):
    """Return whether a finite-stock differential balance applies to this interval."""
    if parent_balance is not None:
        return parent_balance['status'] != 'not_applicable'
    return (root_metadata.get('geometry_family') == 'differential-plate-component-partition-v1'
            and 'finite_stocks' in root_metadata['exterior_owner'])


def _parent_inventory(saved):
    return dict(owner=saved['owner'], stocks=set(saved['stocks']), **_totals(saved, _q))


def _saved_audit(saved, policy, transport_id):
    return dict(
        transport_id=transport_id,
        geometry_id=saved['geometry_id'],
        policy=policy,
        stored={k: saved[k] for k in _L1},
        within_l1_limits=True,
        contraction=True,
        recomputed_equal=None)


def _interval_row(interval, endpoint, audit, parent_inv, current, energy):
    return dict(interval=interval, endpoint=endpoint, material_m3=audit,
                conservation=_balance(parent_inv, current, energy))


def _retained_receipt(current, endpoint, row):
    return dict(status='recorded', owner=current['owner'], stocks=sorted(current['stocks']),
                endpoint=endpoint, **_totals(current, _encoded), interval_balance=row,
                r0_comparison='UNRESOLVED')


def _float_sum_bits(count):
    # Every finite binary64 value is an integer multiple of 2^-1074 with scaled magnitude < 2^2098.
    return 2098 + (max(1, count) - 1).bit_length(), 1075


def _balance_scratch_bytes(parent_balance, parent_inv, state, inputs, arrays):
    total = 1_048_576
    n_comp = len(arrays['component_mass_kg'])
    keys = tuple(f'component_mass_kg:{i}' for i in range(n_comp)) + ('enthalpy_j',)
    profiles = {k: [0, 1, 0] for k in keys}
    total_profile = [0, 1, 0]
    heat_profile = [0, 1, 0]

    def charge_pair(profile, pair):
        nonlocal total
        bits = _hex_pair_bits(pair)
        total += 256 + _rational_storage(bits)
        _add_profile(profile, bits)

    def charge_exact(profile, value):
        nonlocal total
        bits = _exact_bits(value)
        total += 256 + _rational_storage(bits)
        _add_profile(profile, bits)

    def scan_selected(values):
        for k in keys:
            if k in values:
                charge_pair(profiles[k], values[k])

    for i in range(n_comp):
        fbits = _float_sum_bits(arrays['component_mass_kg'][i].size)
        total += 256 + _rational_storage(fbits)
        _add_profile(profiles[keys[i]], fbits)
    enth_fbits = _float_sum_bits(arrays['enthalpy_j'].size)
    total += 256 + _rational_storage(enth_fbits)
    _add_profile(profiles['enthalpy_j'], enth_fbits)

    scan_selected(state['projection_accounts'])
    finite = state['finite_stock_state']
    for row in finite['stocks']:
        scan_selected(row['exact'])
        scan_selected(finite['projection_accounts'][row['stock_id']])
        admission = row['lineage'].get('admission_projection')
        if admission is not None:
            scan_selected(admission)
    scan_selected(inputs['exterior'])

    for i in range(n_comp):
        _add_profile(total_profile, _sum_profile_bits(profiles[keys[i]]))

    for name in _SOURCES:
        sfbits = _float_sum_bits(arrays['source-audit:'+name].size)
        total += 256 + _rational_storage(sfbits)
        _add_profile(heat_profile, sfbits)
    for name in ('exact_source_energy_j', 'exact_outward_boundary_energy_j'):
        charge_pair(heat_profile, inputs['heat'][name])
    heat_bits = _sum_profile_bits(heat_profile)
    _add_profile(profiles['enthalpy_j'], heat_bits)

    if parent_balance is not None:
        total += len(parent_balance['owner']) + sum(len(s) + 64 for s in parent_balance['stocks'])
        for kind in ('physical', 'accounted'):
            row = parent_balance[kind]
            for k in keys:
                charge_pair(profiles[k], row[k])
            charge_pair(total_profile, row['total_mass_kg'])
    else:
        total += len(parent_inv['owner']) + sum(len(s) + 64 for s in parent_inv['stocks'])
        for kind in ('physical', 'accounted'):
            row = parent_inv[kind]
            for k in keys:
                charge_exact(profiles[k], row[k])
            charge_exact(total_profile, row['total_mass_kg'])

    for k in keys:
        bits = _sum_profile_bits(profiles[k])
        # 6 sections + 2 parent + 2 current + 2 residual passes; 4 encoded result dicts.
        total += 12 * _rational_storage(bits) + 4 * _rational_encoding_storage(bits)
    total_bits = _sum_profile_bits(total_profile)
    # total_mass_kg is absent from sections: 2 parent + 2 current + 2 residual passes; 4 encoded result dicts.
    total += 6 * _rational_storage(total_bits) + 4 * _rational_encoding_storage(total_bits)
    # 6 live energy values in _net_heat + 6 encoded heat_j values in result.
    total += 6 * _rational_storage(heat_bits) + 6 * _rational_encoding_storage(heat_bits)
    return total


def _retained_result_bytes(result):
    def pairs(values):
        return sum(256 + _rational_encoding_storage(_hex_pair_bits(pair)) for pair in values.values())
    row = result['interval_balance']
    cons = row['conservation']
    audit = row['material_m3']
    geometry_id = audit['geometry_id']
    return (1024 + len(result['owner']) + sum(len(s) + 64 for s in result['stocks'])
            + sum(256 + len(str(v)) for v in result['endpoint'].values())
            + pairs(result['physical']) + pairs(result['accounted'])
            + pairs(cons['heat_j']) + pairs(cons['physical_residual']) + pairs(cons['accounted_residual'])
            + 256 + len(str(audit['transport_id']))
            + (64 + len(geometry_id) if type(geometry_id) is str else 0)
            + pairs(audit['stored'])
            + pairs(audit['policy']))


def finish_balance(parent_balance, *, interval, endpoint, transport_id, arrays, state, inputs, budget,
                   cancel=None, store=None, parent_key=None):
    """Close an applicable interval's retained balance from live producer values before sealing."""
    policy = state['measure_policy']
    saved_audit = inputs['dual_measure_audit']
    stack = ExitStack()
    try:
        parent_inv = None
        if parent_balance is None:
            with store._read_scope():
                previous = store.store_set._entries()[-1]
                stack.enter_context(budget.reserve(
                    8 * store.limits.max_manifest_bytes, category='retained-balance-manifest'))
                _, parent_inv, _ = _endpoint(store, previous, None, budget, heat._token(cancel), False,
                                             stack, baseline_key=parent_key, proved=True)
        scratch = _balance_scratch_bytes(parent_balance, parent_inv, state, inputs, arrays)
        stack.enter_context(budget.reserve(scratch, category='retained-balance-scratch'))
        if parent_inv is None:
            parent_inv = _parent_inventory(parent_balance)
        current = _inventory(arrays, state, None, budget, None, exterior=inputs['exterior'])
        energy = _net_heat(arrays, inputs['heat'])
        audit = _saved_audit(saved_audit, policy, transport_id)
        row = _interval_row(interval, endpoint, audit, parent_inv, current, energy)
        result = _RetainedBalance(_retained_receipt(current, endpoint, row))
        result_bytes = _retained_result_bytes(result)
        result.retained_bytes = result_bytes
        _retain_result(result, result_bytes, budget, 'retained-balance-result')
    except BaseException as error:
        _failure_owner = _FailureOwner(stack)
        error._retained_balance_owner = _failure_owner
        raise
    else:
        stack.close()
        return result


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
            audit = _saved_audit(inputs['dual_measure_audit'], state['measure_policy'],
                                 advance['global_transport_id'])
        return endpoint, current, _interval_row(entry.interval, endpoint, audit, parent['inventory'], current, energy)


def _totals(inventory, convert):
    return {kind: {k: convert(v) for k, v in inventory[kind].items()} for kind in ('physical', 'accounted')}


def pending_balance(store, producer, *, root=None, cancel=None, proved=False):
    """Fold the pending endpoint. Only legacy or unanchored starts need a parent read."""
    entry = store.store_set.pending_entry
    saved = producer.get('parent_balance')
    if saved is None and root is None:
        root = store.metadata(producer['root']['root_key'])
    if not balance_applies(saved, root):
        return saved if saved is not None else {'status': 'not_applicable'}

    budget = store.scope.run_budget
    cancel = heat._token(cancel)
    with store._read_scope(), ExitStack() as retained, budget.reserve(
            8*store.limits.max_manifest_bytes, category='retained-balance-manifest'):
        parent = None
        if saved is not None:
            inventory = _parent_inventory(saved)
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
        return _retained_receipt(current, endpoint, row)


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
