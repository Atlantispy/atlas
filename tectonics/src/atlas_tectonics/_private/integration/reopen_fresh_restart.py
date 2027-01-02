"""Independent fresh-process reader of a route (1) sealed interval (Step 9(a), option B).

Sequential runs normally read records only for a root or an interval with
producer widths, regardless of profile. Legacy widthless intervals reopen with
proofs disabled to recover widths and evaluate the gate (reader_core='widths').
Full proof (reader_core='full') requires --full-core.

The runner (run_fresh_interval.py) sealed its interval file without promoting it,
after recording durably the head and identities it asserts (the runner record);
the sealed record followed the seal. In a new guarded process with the
pinned sources and the RSS, free memory and ledger limits selected by
the reader's start gate, this reader:

- validates the producer's run.json, guard records and both durable records
  store-free (``producer_inputs``);
- opens the accepted catalog plus EXACTLY that pending sealed file through
  IntervalStoreSet.open_pending, checking pending-file crash completion and
  binding the runner's head, identities and carried digests without re-hashing.
  The view never writes;
- the full reader prepares plans and funding and opens the pending head with
  proofs, using the saved spatial owner. It records the head's identities
  and widths. The records reader uses saved interval widths when available.
  Both evaluate the next width gate for intervals.

``--commit-interval`` validates the reader receipt after guarded success,
writes the verdict binding the pending view and promotes the sealed file.
An interval held for review after a pre-seal refusal can no longer be read
or adopted by this command. Width never blocks correct adoption:
the gate decides whether the NEXT interval may run (reviewer and owner).
"""
import argparse
from contextlib import ExitStack, nullcontext
import gc
import json
import os
import sys
from hashlib import sha256
from pathlib import Path


if __name__ == '__main__' and Path(__file__).resolve().parent.parts[-3:] == ('atlas_tectonics', '_private', 'integration'):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    __package__ = 'atlas_tectonics._private.integration'


from atlas_tectonics._private.integration import reopen_prepared_restart as RO
from atlas_shared.execution import profiling
from atlas_shared.execution.run_logging import emit
from atlas_shared.execution.save_points import durable_replace, flush_file
from atlas_tectonics._private.integration import run_fresh_interval as F
from atlas_tectonics._private.integration import run_prepared_restart as RUN
from atlas_tectonics._private.integration import start_gate as SG
from atlas_tectonics.integration.parallel.worker_bootstrap import bytecode_options
from atlas_tectonics._private.integration.interval_admission import admitted, protect_profile
from atlas_tectonics.integration.resources import is_sha256
from atlas_shared.machine import resources_monitor as MONITOR
from atlas_tectonics._private.integration.geometry import overlap_reader as OR
from atlas_tectonics._private.integration.geometry import reader_overlap_gate as OG
# Unit A: the shared width pass lives in width_gate, so the producer imports nothing of this reader.
from atlas_tectonics._private.integration.width_gate import (ROOT_RECORDS, _mesh, _native_records,  # noqa: F401
    _proved_records, _scanned, root_record_identities, successor_record_identities)

READER_SCHEMA = 'atlas.fresh-interval-reopen-result.v1'
ADOPTED_SCHEMA = 'atlas.fresh-interval-adopted.v1'
MODES = F.MODES
WORKLOAD_STATUS = {'root': 'PASS_ROOT_REOPENED_PENDING_FINALISE',
                   'interval': 'PASS_INTERVAL_REOPENED_PENDING_FINALISE'}
ADOPTED_STATUS = 'ADOPTED_AFTER_INDEPENDENT_READER'
CHECKS = {
    'root': frozenset(('pending_file_verified', 'root_record_identities', 'widths_recorded',
                       'retained_scope_released')),
    'interval': frozenset(('pending_file_verified', 'widths_recorded', 'width_gate_evaluated',
                           'retained_scope_released'))}
# Unit A (design duplicate-removal-r1 A-2): the records-only core runs no admission and opens no workflow.
RECORDS_CHECKS = {
    'root': CHECKS['root'],
    'interval': frozenset(('pending_file_verified', 'widths_adopted', 'widths_recorded', 'width_gate_evaluated',
                           'retained_scope_released'))}
ROOT_FIELDS = frozenset(('workflow_id', 'root_key', 'kind', 'sequence', 'inspect', 'producer_pid',
                         'root_metadata_sha256', 'store_limits', 'store_compression', 'execution_provenance',
                         'preparation_ids'))


class ReaderRefused(F.FreshRefused):
    pass


def require(condition, message):
    if not condition:
        raise ReaderRefused(message)


def reader_output(row, mode, interval=None):
    return F.mode_dir(row, 'reader', mode, F.interval_number(mode, interval))


adopted_path = F.adopted_path


def _said(errors):
    """An error list as text: each error's type and message."""
    return '; '.join(f"{e.get('type')}: {e.get('message')}" if type(e) is dict else repr(e) for e in errors)


def _producer_receipt(receipt, *, profile, mode, consumer_pid, interval=None):
    RO.require(receipt['errors'] == [], 'producer errors: '+_said(receipt['errors']))
    RO.require(receipt.get('status') == F.SEALED_STATUS[mode], f"producer status {receipt.get('status')!r}")
    RO.require(receipt.get('final_reserved_bytes') == 0,
               f"producer final_reserved_bytes {receipt.get('final_reserved_bytes')!r}")
    pid = receipt.get('pid')
    before = RO.validate_retained_accounting(receipt.get('compact_retained_before_close'), pid=pid)
    after = RO.validate_retained_accounting(receipt.get('compact_retained_after_close'), pid=pid)
    RO.require(RO.retained_release_agrees(before, after), 'producer compact retained scope was not released')
    identities = receipt.get('identities')
    require(type(identities) is dict and set(identities) == {'producer_identity', 'runtime_identity'} and
            identities['producer_identity'] == profile.sha256, 'producer identities differ from its profile')
    return pid


def validate_producer_receipt(receipt, *, profile, receipt_sha256, runner, sealed, guard_receipt, guard_control,
                              consumer_pid, mode, interval=None,
                              _runner_sha256=None):
    """Read the sealed producer outcome and its recorded head."""
    number = F.interval_number(mode, interval)
    pid = _producer_receipt(receipt, profile=profile, mode=mode, consumer_pid=consumer_pid,
                            interval=interval)
    RO._producer_limits(receipt)
    interval, entry = number, sealed['entry']
    runner_sha = sha256(F.canonical(runner)).hexdigest() if _runner_sha256 is None else _runner_sha256
    expected = {'root': runner['root']} if mode == 'root' else {'advanced_endpoint': runner['advanced_endpoint']}
    return dict(expected, mode=mode, interval=interval, receipt_sha256=receipt_sha256, producer_pid=pid,
                runner=runner, runner_sha256=runner_sha, sealed=sealed, entry=entry)


def _parent_evidence(directory, number):
    """The parent's widths and saved totals. A verdict from before totals were saved gives None: the parent's
    inventory is then read."""
    verdict = F.read_record(F.verdict_path(directory, number-1), schema=F.VERDICT_SCHEMA)
    return verdict['widths'], verdict.get('retained_balance')


def _load_parent_evidence(directory, producer):
    """Attach parent widths and saved totals after producer availability."""
    number = producer['interval']
    if number == 0:
        return
    producer['parent_widths'], producer['parent_balance'] = _parent_evidence(directory, number)


def producer_inputs(profile, *, sources, mode, receipt_sha256, consumer_pid, interval=None):
    """Store-free preflight using the pinned receipt, guard and durable records."""
    row = profile.record()
    number = F.interval_number(mode, interval)
    output, store_directory = F.mode_output(row, mode, interval), Path(row['store_directory'])
    receipt, receipt_pin = OR.read_json(RUN.ordinary(output/'run.json'), limit=RO.MAX_RECEIPT,
                                        pin=RUN._sha(receipt_sha256))
    guard, _ = OR.read_json(RUN.ordinary(output/'run.guard.json'), limit=RUN.MAX_CONFIG)
    control = RO._bounded_json(output/'run.guard-control.json')
    require(not (output/'run.guard-abort.json').exists() and not (output/'run.cancel').exists(),
            'producer was aborted or cancelled')
    pins = (receipt.get('runner_record'), receipt.get('sealed_awaiting_reader'))
    paths = (F.runner_record_path(store_directory, number), F.sealed_record_path(store_directory, number))
    records = []
    for path, pin, schema in zip(paths, pins, (F.RUNNER_RECORD_SCHEMA, F.SEALED_SCHEMA), strict=True):
        # RO.MAX_RECEIPT (64 MiB) covers long-run v1/gappy sealed entries; range format is tracked with interval_catalog.
        value, digest = OR.read_json(RUN.ordinary(path), limit=RO.MAX_RECEIPT, pin=RUN._sha(pin['sha256']))
        require(value.get('schema') == schema, schema+' record required: '+str(path))
        records.append((value, digest))
    (runner, runner_pin), (sealed, _) = records
    expected = validate_producer_receipt(receipt, profile=profile, receipt_sha256=receipt_pin, runner=runner,
        sealed=sealed, guard_receipt=guard, guard_control=control, consumer_pid=consumer_pid, mode=mode,
        interval=interval,
        _runner_sha256=runner_pin)
    expected['closed_graph_capture'] = receipt.get('closed_graph_capture')
    expected['run_settings'] = receipt.get('run_settings')      # absent in older receipts
    return expected


def _producer_inputs_retry(profile, **kwargs):
    """Retry the complete unchanged bounded, store-free producer preflight."""
    return OG._retry_sharing(lambda: producer_inputs(profile, **kwargs), 'producer input records')


def records_only(mode, producer, full_core):
    """Records-only by default; missing interval widths recover widths without proofs; full workflow proof requires --full-core."""
    return (not full_core
            and (mode == 'root' or 'widths' in producer['runner']))


def _require_balance(balance, interval):
    if interval and balance['status'] == 'recorded':
        row = balance.get('interval_balance') or {}
        require(row.get('conservation', {}).get('accounted_closed') is True,
                'retained accounted balance did not close')


def _record_balance(store, producer, record, guard, *, root=None, root_applies=None, proved=False):
    from atlas_tectonics._private.integration.retained_balance import pending_balance
    guard.phase('retained-balance')
    balance = pending_balance(store, producer, root=root, root_applies=root_applies,
                              cancel=guard.check, proved=proved)
    record['retained_balance'] = balance
    _require_balance(balance, producer['interval'] > 0)


def _records_only(CRS, *, catalog, scope, producer, mode, record, save, checks, guard):
    """Records-only core: open-pending checks pending-file crash completion;
    an interval adopts the producer's width table and carried retained_balance when present,
    the root scans its two native records; then the width gate."""
    from atlas_tectonics._private.codecs import interval_store_set as IS
    from atlas_tectonics._private.integration import width_gate as WG
    from atlas_tectonics._private.codecs.compact_contracts import SegmentRef
    entry, runner, sealed = producer['entry'], producer['runner'], producer['sealed']
    guard.phase('open-pending-sealed-interval')
    view = IS.IntervalStoreSet.open_pending(catalog, scope=scope,
        workflow_id=runner['workflow_id'], expected_catalog_digest=sealed['expected_catalog_digest'],
        expected_sha256=entry['file_sha256'], expected_logical_seal=entry['logical_seal'],
        head=SegmentRef.from_wire(runner['head']), producer_identity=runner['producer_identity'],
        runtime_identity=runner['runtime_identity'])
    try:
        store = CRS.CompactRestartStore(view, scope=scope, owns_resolver=True)
    except BaseException:
        view.close()
        raise
    with store:
        record.update(view_digest=view.catalog_digest, accepted_catalog_digest=view.accepted_catalog_digest)
        checks['pending_file_verified'] = True
        guard.phase('records-only-widths')
        if mode == 'root':
            ref = view._entry(0).head
            head = store.metadata(producer['root']['root_key'], ref=ref)
            state = head['exterior_state']
            table = WG.WidthTable(producer['interval'])
            record['root_record_identities'] = _native_records(store, head['key'], state['record_blobs'],
                                                               budget=scope.run_budget, table=table, ref=ref)
            checks['root_record_identities'] = True
        else:
            table = WG.WidthTable.from_wire(runner['widths'])
            checks['widths_adopted'] = True
        record['widths'] = table.wire()
        checks['widths_recorded'] = True
        if mode == 'interval':
            record['width_gate'] = WG.evaluate_gate(producer['parent_widths'], table)
            checks['width_gate_evaluated'] = True
        saved_balance = runner.get('retained_balance') if mode == 'interval' else None
        if saved_balance is not None:
            record['retained_balance'] = saved_balance
        else:
            _record_balance(store, producer, record, guard, root=head if mode == 'root' else None)
        record['reader_core'] = 'records'
        save()


def reopen_fresh_interval(profile, *, sources, guard, record, save, producer, mode, start_gate=None,
                          scope_state=None, full_core=False):
    """Fresh-process reader core; call under the live guard. ``start_gate``: the
    launcher's start_gate decision (encoded), admitted again here against this process's free memory."""
    require(type(profile) is F.FreshProfile and type(sources) is F.FreshSources and sources.profile is profile,
            'sources of this profile required')
    require(is_sha256(producer['receipt_sha256']), 'normal reader requires an exact producer receipt pin')
    row = profile.record()
    records = records_only(mode, producer, full_core)
    recover_widths = (not records and not full_core
                      and mode == 'interval'
                      and 'widths' not in producer['runner'])
    bound = {name: sources.module(name) for name in
             (('compact_restart_store',) if records else (F.DRIVER, *F.FRESH_MODULES))}
    CRS = bound['compact_restart_store']
    if not records:
        FRESH = bound[F.DRIVER]
    from atlas_tectonics._private.codecs import interval_store_set as IS
    from atlas_tectonics._private.integration import width_gate as WG
    from atlas_shared.execution.budgets import WorkBudget
    from atlas_tectonics._private.codecs.compact_contracts import SegmentRef
    if not records:
        m = F.composition(sources)
    record.update(RUN.interpreter_gate())
    output = guard.output.parent
    available = MONITOR.free_memory()
    admitted = SG.child_admit(start_gate, available)
    selected_limits = SG.guard_limits(admitted)
    guard.budget = budget = WorkBudget(selected_limits['logical_budget_bytes'], max_predicate_work_units=1 << 44,
                                       rss_cap_bytes=selected_limits['rss_bytes'])
    RUN._guard_boundary(sources, guard, budget, limits=selected_limits)
    record.update(guard_limits=selected_limits, start_gate=admitted,
                  memory_at_start={'available_bytes': available},
                  production_acceptance=False)                 # interpreter_gate recorded the launch environment
    store_directory = Path(row['store_directory'])
    catalog = store_directory/F.CATALOG
    checks = dict.fromkeys(RECORDS_CHECKS[mode] if records else CHECKS[mode], False)
    scope = RUN.new_retained_scope(budget)
    if scope_state is not None:
        scope_state['scope'] = scope
    try:
        if records:
            _load_parent_evidence(store_directory, producer)
            _records_only(CRS, catalog=catalog, scope=scope, producer=producer, mode=mode, record=record, save=save,
                          checks=checks, guard=guard)
            record['independent_checks'] = checks
            return budget
        with ExitStack() as contexts:
            # diag22: CollarWorkflow's cold restore resolves the private derived bridge in this scope.
            from atlas_tectonics._private.integration.heat import cold_bridge as COLD_BRIDGE
            contexts.enter_context(COLD_BRIDGE.selected())
            guard.phase('rebuild-fresh-admission')
            admission = FRESH.admission(m, budget=budget, artifacts=output, phase=guard.phase, start_state=False)
            a = contexts.enter_context(admission)
            guard.check(force=True)
            record['memory_before_open_pending'] = SG.child_admit(start_gate, MONITOR.free_memory())
            save()
            _load_parent_evidence(store_directory, producer)
            record['initial_admission'] = {'route': 'restored-from-root'}
            entry, runner, sealed = producer['entry'], producer['runner'], producer['sealed']
            guard.phase('open-pending-sealed-interval')
            view = IS.IntervalStoreSet.open_pending(catalog, scope=scope,
                workflow_id=runner['workflow_id'], expected_catalog_digest=sealed['expected_catalog_digest'],
                expected_sha256=entry['file_sha256'], expected_logical_seal=entry['logical_seal'],
                head=SegmentRef.from_wire(runner['head']), producer_identity=runner['producer_identity'],
                runtime_identity=runner['runtime_identity'])
            try:
                store = CRS.CompactRestartStore(view, scope=scope, owns_resolver=True)
            except BaseException:
                view.close()
                raise
            with store:
                record.update(view_digest=view.catalog_digest, accepted_catalog_digest=view.accepted_catalog_digest)
                checks['pending_file_verified'] = True
                from atlas_tectonics._private.codecs import compact_contracts
                compact_contracts.open_proofs = not recover_widths    # off for legacy width recovery
                guard.phase('independent-open-fresh-workflow')
                with (nullcontext(None) if recover_widths else WG.collect_proofs(store)) as proofs:
                    from atlas_tectonics._private.integration.retained_balance import balance_applies
                    saved_root = store.metadata(None, ref=view._entry(0).head)
                    root_applies = (balance_applies(None, saved_root)
                                    if mode == 'interval' and producer.get('parent_balance') is None else None)
                    with m.Workflow.open(
                            store, runner['workflow_id'], a.case['collar'], a.case['owner'], a.case['funding'],
                            budget=budget, head_key=None if mode == 'root' else producer['advanced_endpoint']['head'],
                            root=saved_root) as workflow:
                        del saved_root
                        table = WG.WidthTable(producer['interval'])
                        guard.phase('independent-record-identities-and-widths')
                        if mode == 'root':
                            record['root_record_identities'] = root_record_identities(workflow, table)
                            checks['root_record_identities'] = True
                        elif recover_widths:
                            # Width-only stream: zero _scanned SHA-256 hashing, size comparison or identity dicts.
                            _, mesh_scope = WG._successor_records(workflow, table, None, prove=False)
                            WG._mesh(workflow, mesh_scope, table, prove=False)
                        else:
                            record['record_identities'] = successor_record_identities(workflow, table, proofs)
                        if not recover_widths:
                            record['evidence'] = {'root' if mode == 'root' else 'endpoint': workflow.inspect()}
                        record['widths'] = table.wire()
                        checks['widths_recorded'] = True
                        if mode == 'interval':
                            record['width_gate'] = WG.evaluate_gate(producer['parent_widths'], table)
                            checks['width_gate_evaluated'] = True
                        # Reuse logical proofs only when proofs were collected.
                        _record_balance(store, producer, record, guard,
                                        root=workflow._head if mode == 'root' else None,
                                        root_applies=root_applies,
                                        proved=not recover_widths)
                        save()
                        del workflow
                record['compact_store_statistics'] = store.statistics()
        record['reader_core'] = 'widths' if recover_widths else 'full'
        record['independent_checks'] = checks
        return budget
    finally:
        active_error = sys.exception()
        record['retained_scope'] = {'before_close': RO.retained_accounting(scope)}
        record['retained_producer'] = {'before_close': RO.producer_accounting(scope)}
        # The workload owns the scope after an exception so it can first drop
        # the traceback's borrowed views, then close the same scope for real.
        if scope_state is None:  # a caller that passed scope_state closes the scope, after this frame is gone
            try:
                scope.close()
                record['retained_scope']['after_close'] = RO.retained_accounting(scope)
                record['retained_producer']['after_close'] = RO.producer_accounting(scope)
                require(record['retained_scope']['after_close']['retained_bytes'] == 0,
                        'fresh reader retained owners after scope closure')
                checks['retained_scope_released'] = True
            except BaseException as release_error:
                if active_error is None:
                    raise
                active_error.add_note('Retained scope finalisation also failed: '+repr(release_error))


def _workload_argv(profile, python, options, *, mode, producer_receipt_sha256, start_gate, interval=None,
                   run_profile=frozenset(), full_core=False):
    return [python, *options, '-s', '-P', str(Path(__file__).resolve()), '--workload', '--profile', str(profile.path), '--profile-sha256', profile.sha256,
            *profile.save_root_words(), '--mode', mode,
            '--producer-receipt-sha256', producer_receipt_sha256,
            *(['--full-core'] if full_core else []),
            *(['--interval', str(interval)] if interval is not None else []),
            *profiling.profile_words(run_profile),
            *([SG.ARGUMENT, SG.encode(start_gate)] if start_gate is not None else [])]


def _reader_error_detail(error):
    """Capture bounded source locations without retaining traceback frames."""
    result = F._error(error)
    trace = F.first_raised(error).__traceback__
    selected = []
    omitted = 0
    while trace is not None:
        code = trace.tb_frame.f_code
        if 'atlas_tectonics' in code.co_filename.replace('\\', '/'):
            if len(selected) == 32:
                selected.pop(0)
                omitted += 1
            selected.append({'file': code.co_filename, 'function': code.co_name, 'line': trace.tb_lineno})
        trace = trace.tb_next
    result['selected_frames'] = selected
    result['selected_frames_omitted'] = omitted
    return result


def _reader_error(error):
    """Never turn a reporting failure into a successful reader receipt."""
    try:
        return _reader_error_detail(error)
    except BaseException as reporting_error:
        return {'type': type(error).__name__, 'message': 'Error details unavailable',
                'reporting_error': type(reporting_error).__name__}


@protect_profile
def _workload(profile, *, mode, producer_receipt_sha256, start_gate=None, interval=None,
              full_core=False):
    sources = F.FreshSources(profile)
    number = F.interval_number(mode, interval)
    output = reader_output(profile.record(), mode, interval)/'reopen.json'
    record: dict = {'schema': READER_SCHEMA, 'status': 'STARTED', 'pid': os.getpid(), 'profile_sha256': profile.sha256,
                    'producer_receipt_sha256': producer_receipt_sha256, 'mode': mode, 'errors': [],
                    'production_acceptance': False, 'independent_process_reopen': True, 'review_only': False,
                    **({'interval': number} if number >= 2 else {})}
    guard = budget = None
    scope_state = {}
    # The supervisor has already claimed sidecars. Receipt creation is exclusive.
    with output.open('x', encoding='utf8') as stream:
        json.dump(record, stream)
    G = sources.module('private_heat_continuation_guard_r3')
    save = lambda durable=False: G._write(output, record, durable=durable)
    try:
        guard = G.ContinuationGuard(output, record, save, **SG.child_limits(start_gate))
        context = json.loads(os.environ[G.ENV])
        record['reader_guard_binding'] = {'job_name': context['job_name'], 'nonce': guard.nonce,
                                          'parent': guard.identity}
        producer = _producer_inputs_retry(profile, sources=sources, mode=mode, receipt_sha256=producer_receipt_sha256,
                                          consumer_pid=os.getpid(), interval=interval)
        budget = reopen_fresh_interval(profile, sources=sources, guard=guard, record=record, save=save,
            producer=producer, mode=mode, start_gate=start_gate, scope_state=scope_state, full_core=full_core)
        del producer
        record['status'] = 'VERIFYING_FINALISATION'
    except BaseException as error:  # noqa: BLE001 - every failure, guard aborts included, is recorded
        RUN._record_workload_failure(record, error, guard, save, format_error=_reader_error)
    finally:
        # Every post-work failure is retained; none may skip an acquired guard's close.
        try:
            RO.close_retained_scope(scope_state, record, label='fresh reader', format_error=_reader_error)
            RUN._settle_workload_resources(record, budget, guard, collect=False)
            if guard is not None:
                guard.check(force=True)
        except BaseException as error:  # noqa: BLE001 - retain accounting and verification failures
            record['errors'].append(_reader_error(error))
        finally:
            if guard is not None:
                try:
                    receipt = guard.close()
                    record['reader_process_proof'] = receipt['diagnostic_reader_close']
                    record['remaining_children'] = []
                except BaseException as error:  # noqa: BLE001 - preserve close and earlier failures
                    record['errors'].append(_reader_error(error))
            record['status'] = 'FAILED' if record['errors'] else WORKLOAD_STATUS[mode]
            save(durable=True)

    return 0 if not record['errors'] else 1


def validate_reopen_receipt(reopen, *, producer, mode, full_core=False):
    """Pure closed checks of the guarded reader result after its guardian exited."""
    core = reopen.get('reader_core')
    width_recovery = (mode == 'interval' and 'widths' not in producer['runner']
                      and not full_core)
    if core != 'records' or not records_only(mode, producer, full_core):
        require(core == 'full' or (width_recovery and core == 'widths'),
                'explicit full reader proof required')
        require(reopen.get('status') == WORKLOAD_STATUS[mode] and reopen['errors'] == [],
                'full reader proof failed' if core == 'full' else 'width recovery reader failed')
    else:
        RO.require(reopen.get('status') == WORKLOAD_STATUS[mode], f"reader status {reopen.get('status')!r}")
        RO.require(reopen['errors'] == [], 'reader errors: '+_said(reopen['errors']))
    RO.require(reopen.get('final_reserved_bytes') == 0,
               f"reader final_reserved_bytes {reopen.get('final_reserved_bytes')!r}")
    pid = reopen.get('pid')
    retained = reopen.get('retained_scope')
    for value in retained.values():
        RO.validate_retained_accounting(value, pid=pid)
    # review S-4: the bytes left after the close and the agreement of the two counts are how the reader ended
    RO.require(retained['after_close'].get('retained_bytes') == 0,
               f"reader retained_bytes after close {retained['after_close'].get('retained_bytes')!r}")
    RO.require(RO.retained_release_agrees(retained['before_close'], retained['after_close']),
               'independent compact retained scope release counts disagree')


def _reader_verdict(producer, reopen, reopen_receipt_sha256, status, core):
    gate = reopen.get('width_gate')
    return {'schema': F.VERDICT_SCHEMA, 'status': status, 'interval': producer['interval'],
               'entry': producer['entry'], 'runner_record_sha256': producer['runner_sha256'],
               'view_digest': reopen['view_digest'], 'accepted_catalog_digest': reopen['accepted_catalog_digest'],
               'producer_receipt_sha256': producer['receipt_sha256'], 'reopen_receipt_sha256': reopen_receipt_sha256,
               'reader_pid': reopen['pid'], 'widths': reopen['widths'], 'reader_core': core,
               'retained_balance': reopen['retained_balance'],
               **({} if gate is None else {'width_gate': gate})}


def _validate_adoption(interval, verdict, runner, sealed):
    runner_pin = verdict['runner_record_sha256']
    entry = sealed.get('entry')
    mode = 'root' if interval == 0 else 'interval'
    require(verdict.get('status') in F.VERDICT_PASS_STATUSES[mode] and verdict.get('interval') == interval and
            sealed.get('runner_record_sha256') == runner_pin and verdict.get('entry') == entry and
            'expected_catalog_digest' in sealed and 'accepted_catalog_digest' in verdict and
            sealed['expected_catalog_digest'] == verdict['accepted_catalog_digest'],
            'adoption requires one consistent runner record, sealed record and reader PASS')
    from atlas_tectonics._private.codecs.interval_catalog import CatalogEntry
    from atlas_tectonics._private.codecs.interval_store_set import pending_view_digest
    require(verdict.get('view_digest') == pending_view_digest(
        sealed['expected_catalog_digest'], CatalogEntry.from_wire(entry)),
        'adoption requires the pending view passed by the reader')
    require('review_only' not in runner and 'review_only' not in verdict, 'cannot adopt a review-only interval')


def park_retained_interval(store_directory, aside, interval, *, pins, parent_adopted_pin, scope,
                           assert_exclusive, save_disposition, crash_hook=None):
    """Park one accepted catalog tail in a home owned exclusively by the caller."""
    from atlas_tectonics._private.codecs import interval_catalog as IC
    from atlas_tectonics._private.codecs.interval_store_set import catalog_transient_charge
    directory, archive = IC.safe_path(store_directory), IC.safe_path(aside)
    live, saved_catalog = directory/F.CATALOG, archive/F.CATALOG
    adoption = F.adopted_path(directory, interval)
    adoption_leaf = IC.safe_path(adoption if adoption.exists() else archive/adoption.name, existing=True)
    entry = json.loads(adoption_leaf.read_bytes())['entry']
    expected_segment = f'interval-{interval:04d}.sqlite'
    filename = entry['filename']
    require(filename == expected_segment, 'protected interval has an invalid sealed file reference')
    segment = IC.relative_file(directory, expected_segment)
    with IC.publication_lock(live):
        assert_exclusive()
        image = saved_catalog if saved_catalog.exists() else live
        size = IC.file_token(image)[2]
        with scope.run_budget.reserve(catalog_transient_charge(size), category='retained-catalog-transition'):
            raw, previous = IC._read_catalog_image(image, expected_size=size)
            prefix = prefix_raw = None
            if interval:
                catalog = IC.Catalog.from_bytes(raw)
                prefix_raw = IC.Catalog(catalog.workflow_id, interval, catalog.entries[:-1],
                                        catalog.schema).to_bytes()
                prefix = IC.digest(prefix_raw)
            save_disposition({'interval': interval, 'before': previous, 'after': prefix,
                              'archive': str(archive), 'records': dict(pins), 'parent_adopted_sha256': parent_adopted_pin,
                              'interval_sha256': entry['file_sha256'], 'filename': expected_segment})
            active = previous if image == live else (IC._read_catalog_image(live)[1] if live.exists() else None)
            if active == previous:
                if prefix_raw is None:
                    assert_exclusive()
                    durable_replace(live, saved_catalog)
                    if crash_hook:
                        crash_hook('catalog_replaced')
                else:
                    if not saved_catalog.exists():
                        temporary = IC.safe_path(saved_catalog.with_suffix('.tmp'))
                        with temporary.open('wb') as stream:
                            stream.write(raw)
                            flush_file(stream)
                        durable_replace(temporary, saved_catalog)
                    IC._publish_checked_image(live, prefix_raw, crash_hook=crash_hook, precondition=assert_exclusive)
            for path in (F.verdict_path(directory, interval), F.runner_record_path(directory, interval),
                         F.sealed_record_path(directory, interval), adoption, segment):
                if path.exists():
                    durable_replace(path, archive/path.name)
    return prefix


def restore_retained_interval(store_directory, disposition, *, scope, assert_exclusive, save_disposition,
                              crash_hook=None):
    """Reinstate the named tail after its original predecessor has been established."""
    from atlas_tectonics._private.codecs import interval_catalog as IC
    from atlas_tectonics._private.codecs import interval_store_set as IS
    from atlas_tectonics._private.codecs.compact_contracts import SegmentRef
    directory = IC.safe_path(store_directory)
    archive = IC.safe_path(disposition['archive'])
    assert_exclusive()
    interval, pins = disposition['interval'], disposition['records']
    catalog = directory/F.CATALOG
    original_catalog = archive/F.CATALOG

    def location(path):
        parked = archive/path.name
        return IC.safe_path(path if os.path.lexists(path) else parked, existing=True)

    adoption = F.adopted_path(directory, interval)
    verdict_path = F.verdict_path(directory, interval)
    runner_path = F.runner_record_path(directory, interval)
    seal_path = F.sealed_record_path(directory, interval)
    sealed = json.loads(location(seal_path).read_bytes())
    runner = json.loads(location(runner_path).read_bytes())
    entry = sealed['entry']
    expected_segment = f'interval-{interval:04d}.sqlite'
    require(entry['filename'] == expected_segment and disposition['filename'] == expected_segment,
            'protected interval has an invalid sealed file reference')
    segment = IC.relative_file(directory, expected_segment)
    before = disposition['after']
    active = None
    if catalog.exists():
        size = IC.file_token(catalog)[2]
        with scope.run_budget.reserve(IS.catalog_transient_charge(size), category='retained-catalog-restoration'):
            active = IC._read_catalog_image(catalog, expected_size=size)[1]
    history_schema = None
    if before is None and active == before:
        size = IC.file_token(original_catalog)[2]
        with scope.run_budget.reserve(IS.catalog_transient_charge(size), category='retained-catalog-restoration'):
            history_schema = IC.Catalog.from_bytes(
                IC._read_catalog_image(original_catalog, expected_size=size)[0]).schema
    save_disposition(dict(disposition, restoring=True))
    assert_exclusive()
    if active == before:
        require(not adoption.exists(), 'protected restoration has a foreign adoption')
        for path in (runner_path, seal_path, verdict_path, segment):
            source = location(path)
            if source != path:
                durable_replace(source, path)
        stores = (IS.IntervalStoreSet.create_migration(catalog, workflow_id=runner['workflow_id'], scope=scope,
                                                       schema=history_schema)
                  if before is None else IS.IntervalStoreSet.open_catalog(catalog, scope=scope))
        try:
            stores.crash_hook = crash_hook
            stores.adopt_and_promote(expected_sha256=entry['file_sha256'],
                expected_logical_seal=entry['logical_seal'], head=SegmentRef.from_wire(runner['head']),
                producer_identity=runner['producer_identity'], runtime_identity=runner['runtime_identity'],
                expected_catalog_digest=before)
        finally:
            stores.close()
    source = location(adoption)
    if source != adoption:
        assert_exclusive()
        durable_replace(source, adoption)
    return pins[adoption.name]


def publish_closed_graph(row, mode, interval, *, capture_note):
    """After adoption: give the adopted attempt's staged closed-graph frame its final name.

    The producer's own durable record is the request: nothing in the adopting process selects it, so an adoption
    made later from another shell still publishes. A root adoption, or an interval whose output folder holds no
    staged frame, reads nothing more. The verdict pins the adopted producer's receipt, and that receipt names the
    frame its own attempt staged, a name no other attempt has. Only that file is published, and only if nothing
    holds the final name. Returns 'published', or None when there is nothing of this attempt to publish.
    """
    if mode != 'interval':
        return None
    import re
    from atlas_shared.execution import byte_frames
    output = F.mode_output(row, mode, interval)
    if not any(output.glob('closed-graph-*.staged-*')):
        return None
    note = capture_note
    if type(note) is not dict or note.get('written') is not True:
        return None
    staged, final = note.get('file'), note.get('publishes_as')
    require(type(staged) is str and type(final) is str and
            re.fullmatch(r'closed-graph-\d+\.staged-[0-9a-f]{16}\.json'+re.escape(byte_frames.SUFFIX), staged) and
            final == staged.split('.staged-')[0]+'.json'+byte_frames.SUFFIX, 'closed-graph capture names are not ordinary')
    if not (output/staged).exists():      # published before, or never kept: the final name alone proves neither
        return None
    byte_frames.publish(RUN.ordinary(output/staged), output/final)
    return 'published'


def _promote_and_adopt(profile, *, mode, verdict_sha256, interval, preloaded, closed_graph_capture, memory_limits):
    row = profile.record()
    store_directory, interval = Path(row['store_directory']), F.interval_number(mode, interval)
    path = adopted_path(store_directory, interval)
    done = path.exists()                  # S-4: the record written, the driver not told
    verdict, runner, sealed = preloaded
    status = ADOPTED_STATUS if verdict['status'] == F.READER_PASS[mode] else F.COMMIT_ADOPTED_STATUS
    entry = sealed['entry']
    from atlas_tectonics._private.codecs import interval_store_set as IS
    from atlas_shared.execution.budgets import WorkBudget
    from atlas_tectonics._private.codecs.compact_contracts import SegmentRef
    from atlas_tectonics._private.codecs.content_cache import create_retained_scope
    budget = WorkBudget(memory_limits['logical_budget_bytes'], rss_cap_bytes=memory_limits['rss_bytes'])
    scope = create_retained_scope(budget, process_epoch='fresh-adopt-'+str(os.getpid()))
    catalog = store_directory/F.CATALOG
    try:
        fresh = sealed['expected_catalog_digest'] is None and not done and not os.path.lexists(catalog)
        stores = (IS.IntervalStoreSet.create_migration(catalog, workflow_id=runner['workflow_id'], scope=scope)
                  if fresh else IS.IntervalStoreSet.open_catalog(catalog, scope=scope))
        try:
            promoted = ((done or stores.catalog_digest != sealed['expected_catalog_digest'])   # S-4: reopened,
                        and stores.head is not None and stores.head.to_wire() == entry)     # never retried
            stores.head if promoted else stores.adopt_and_promote(expected_sha256=entry['file_sha256'],
                expected_logical_seal=entry['logical_seal'], head=SegmentRef.from_wire(runner['head']),
                producer_identity=runner['producer_identity'], runtime_identity=runner['runtime_identity'],
                expected_catalog_digest=sealed['expected_catalog_digest'])
            catalog_digest = stores.catalog_digest
        finally:
            stores.close()
    finally:
        active_error = sys.exception()
        gc.collect()
        try:
            scope.close()
        except BaseException as release_error:
            if active_error is None:
                raise
            active_error.add_note('Adoption scope finalisation also failed: '+repr(release_error))
    value = {'schema': ADOPTED_SCHEMA, 'status': status, 'interval': interval, 'entry': entry,
             'catalog_digest': catalog_digest, 'catalog_sha256': catalog_digest,
             'verdict_sha256': verdict_sha256, 'runner_record_sha256': verdict['runner_record_sha256'],
             'adopter_pid': os.getpid()}
    if done:                              # S-4: equal but for adopter_pid; the same line again
        earlier, pin = F._hashed_record(path, schema=ADOPTED_SCHEMA)
        require(earlier.keys() == value.keys() and all(earlier[k] == value[k] for k in value if k != 'adopter_pid'),
                'S-4: the adoption record on disk is not this adoption: '+str(path))
    else:
        pin = F.write_durable(path, value)
    try:                                  # the adoption above stands whatever happens to the diagnostic frame
        graph = publish_closed_graph(row, mode, interval, capture_note=closed_graph_capture)
        if graph is not None:
            emit('INFO', f'closed-graph capture: {graph}')
    except Exception as error:
        emit('WARNING', 'closed-graph capture not published: '+repr(error)[:300])
    print(json.dumps({'status': status, 'adopted': str(path), 'sha256': pin}), flush=True)
    return 0


def _commit_interval(profile, *, mode, interval, producer_receipt_sha256, gate, full_core=False, run_profile=frozenset()):
    """A guard failure ends this invocation before any store publication."""
    sources = F.FreshSources(profile)
    row = profile.record()
    producer = _producer_inputs_retry(profile, sources=sources, mode=mode, receipt_sha256=producer_receipt_sha256,
                                      consumer_pid=os.getpid(), interval=interval)
    number = producer['interval']
    path = F.verdict_path(Path(row['store_directory']), number)
    if os.path.lexists(path):
        verdict, pin = F._hashed_record(path, schema=F.VERDICT_SCHEMA)
        require(type(verdict) is dict and verdict.get('schema') == F.VERDICT_SCHEMA
                and verdict.get('producer_receipt_sha256') == producer_receipt_sha256
                and verdict.get('runner_record_sha256') == producer['runner_sha256'],
                'issued reader verdict differs from this producer')
        if full_core:
            require(verdict.get('reader_core') == 'full', 'full-core requires a full reader verdict')
        _validate_adoption(number, verdict, producer['runner'], producer['sealed'])
        limits = SG.run_limits(gate)
        require(MONITOR.free_memory() >= limits['free_floor_bytes'], 'adoption free memory floor')
    else:
        G = sources.module('private_heat_continuation_guard_r3')
        argv = _workload_argv(profile, sys.executable, bytecode_options(protect_sources=True), mode=mode, interval=interval,
                              producer_receipt_sha256=producer_receipt_sha256, start_gate=gate,
                              full_core=full_core, run_profile=run_profile.intersection(('stacks',)))
        output = reader_output(row, mode, interval)
        RUN.ordinary(output.parent, directory=True)
        limits = SG.guard_limits(SG.admit(gate, MONITOR.free_memory()))
        output.mkdir(exist_ok=False)
        environment = RUN.launch_environment()
        for key in os.environ.keys() - environment.keys():
            del os.environ[key]
        os.environ.update(environment)
        destination = G._guarded_destination(row, output/'reopen.json', argv)
        rc = G.supervise(destination, argv, cwd=output, diagnostic_reader_integrity=True)
        if rc:
            return rc
        reopen, digest = OR.read_json(output/'reopen.json', limit=RO.MAX_RECEIPT)
        validate_reopen_receipt(reopen, producer=producer, mode=mode, full_core=full_core)
        differing = RUN.settings_differences(producer['run_settings'], reopen.get('run_settings'))
        if differing:
            emit('WARNING', f'run settings differ: {differing}')
        verdict = _reader_verdict(producer, reopen, digest, F.COMMIT_READER_PASS[mode], reopen.get('reader_core'))
        require(MONITOR.free_memory() >= limits['free_floor_bytes'], 'reader free memory floor')
        require(not (output/'reopen.cancel').exists(), 'reader was cancelled')
        pin = F.write_durable(path, verdict)
    return _promote_and_adopt(profile, mode=mode, interval=interval, verdict_sha256=pin,
                              preloaded=(verdict, producer['runner'], producer['sealed']),
                              closed_graph_capture=producer['closed_graph_capture'], memory_limits=limits)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--profile-sha256', required=True)
    parser.add_argument('--save-root', help='#126: where a shared or moved save now is')
    parser.add_argument('--mode', choices=MODES, required=True)
    parser.add_argument('--run-profile', default='off')
    parser.add_argument('--profile-tool', help=argparse.SUPPRESS)
    parser.add_argument('--interval', type=int, help='item 21: interval N >= 2 of the interval mode')
    parser.add_argument('--producer-receipt-sha256')
    parser.add_argument('--full-core', action='store_true', help='require an explicit full workflow proof')
    action = parser.add_mutually_exclusive_group()
    for name in ('--workload', '--commit-interval'):
        action.add_argument(name, action='store_true')
    parser.add_argument(SG.ARGUMENT, dest='start_gate', help='the launcher\'s start gate decision (--workload)')
    SG.add_arguments(parser)
    args = parser.parse_args(argv)
    run_profile = profiling.profile_selection(args.run_profile)
    require('tree' not in run_profile and args.profile_tool is None,
            'use the reader without tree profiling or --profile-tool (stacks is supported)')
    require(is_sha256(args.producer_receipt_sha256), 'normal reader requires an exact producer receipt pin')
    gate_args = args.booking_bytes is not None or args.booking_basis is not None
    # Decided before anything is read or made; a launch always needs one, a printed command only if asked.
    gate = (SG.decide(SG.stage_key(args.mode, F.interval_number(args.mode, args.interval)),
                      booking=(args.booking_bytes, args.booking_basis) if gate_args else None)
            if args.commit_interval or gate_args else None)
    profile = F.FreshProfile.read(args.profile, args.profile_sha256, args.save_root)
    with admitted((profile.record()['store_directory'],)):
        if args.commit_interval:
            return _commit_interval(profile, mode=args.mode, interval=args.interval,
                                    producer_receipt_sha256=args.producer_receipt_sha256, gate=gate,
                                    full_core=args.full_core, run_profile=run_profile)
        if args.workload:
            if profiling.stacks_enabled(run_profile):
                profiling.start_stacks(Path(profile.record()['output_directory']).parent/'profile-stacks',
                                       'reader-'+args.mode)
            return _workload(profile, mode=args.mode, producer_receipt_sha256=args.producer_receipt_sha256,
                             start_gate=args.start_gate, interval=args.interval, full_core=args.full_core)
        sources = F.FreshSources(profile)
        _producer_inputs_retry(profile, sources=sources, mode=args.mode, receipt_sha256=args.producer_receipt_sha256,
                               consumer_pid=os.getpid(), interval=args.interval)
        command = [sys.executable, *bytecode_options(protect_sources=True), '-s', '-P', str(Path(__file__).resolve()),
                   '--commit-interval', *(sys.argv[1:] if argv is None else argv)]
        print(json.dumps({'status': 'SOURCE_BOUND_COMMAND_ONLY_NOT_ADMISSION', 'command': command,
                          'production_acceptance': False}), flush=True)
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
