"""Small pending-store and reader fixtures for the fresh route. No solver.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import closing, nullcontext, redirect_stdout
import ctypes
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_shared.execution.save_points import relocate_profile
from atlas_tectonics._private.codecs import compact_contracts, compact_restart_store, interval_store_set
from atlas_tectonics._private.integration import reopen_fresh_restart as reader, width_gate
from atlas_tectonics._private.integration.heat import heat_interval_spec as spec
from atlas_tectonics.integration.coupling.regional_workflow import CollarWorkflow

F = reader.F
_IDS = dict(producer_identity='2'*64, runtime_identity='3'*64)
_WORKFLOW = '1'*64


class MovedSaveTests(unittest.TestCase):
    def test_a_moved_save_finds_its_historical_inputs_from_another_package(self):
        pin = '4'*64
        raw = json.dumps(dict(
            historical_relative='old', historical_native_relative='old/native-r1',
            reviewed_original=dict(metadata_sources=[[name, pin] for name in 'abc'],
                                   evidence=[[name, pin] for name in 'abcde'], database_name='d', database_sha256=pin),
            initial_cache=dict(relative_to_original_source_directory='c', sha256=pin))).encode()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/'now/ac').mkdir(parents=True)
            (root/'site').mkdir()
            (root/'now/ac/inputs.json').write_bytes(raw)
            row = dict(workspace=str(root/'was'), native_root='native',
                       historical_inputs=dict(path='ac/inputs.json', sha256=sha256(raw).hexdigest()))
            moved = relocate_profile(row, str(root/'was'), str(root/'now'), str(root/'site/native'))
            load, site, inputs = reader.RUN.load_historical_inputs, Path(moved['workspace']), moved['historical_inputs']
            got = load(site, inputs, str(root/'now'))
            self.assertEqual((got.path, got.workspace, got.path_as_given),
                             (root/'now/ac/inputs.json', root/'site', inputs['path']))
            with self.assertRaisesRegex(reader.RUN.RestartRefused, 'SHA-256 mismatch'):
                load(site, dict(inputs, sha256=pin), str(root/'now'))
            # Only the moved save's own file goes by a full path; any other stays inside the workspace.
            for path, at in ((inputs['path'], None), (inputs['path'], str(root/'site')),
                             ('../now/ac/inputs.json', None), ('../now/ac/inputs.json', str(root/'now')),
                             (str(root/'site/../now/ac/inputs.json'), str(root/'now'))):
                with self.subTest(path=path, save_root=at), self.assertRaisesRegex(
                        reader.RUN.RestartRefused, 'Invalid historical input|escapes its folder'):
                    load(site, dict(inputs, path=path), at)
            # Escaped absolute, UNC, extended-length and ADS paths refuse before plain_path probes them.
            from atlas_tectonics._private.integration import historical_input_contract as hic
            probed = []
            real_plain = hic.plain_path
            def spy(target, *, directory=None):
                probed.append(str(target))
                return real_plain(target, directory=directory)
            with patch.object(hic, 'plain_path', side_effect=spy):
                for bad in ('C:foo', r'\\server\share\inputs.json', r'\\?\C:\save\inputs.json',
                            str(root/'now/ac/inputs.json')+':stream', str(root/'site/inputs.json')):
                    probed.clear()
                    with self.subTest(bad=bad), self.assertRaisesRegex(
                            reader.RUN.RestartRefused, 'Invalid historical input|escapes its folder'):
                        load(site, dict(inputs, path=bad), str(root/'now'))
                    self.assertFalse(any(p.startswith(bad) for p in probed), (bad, probed))
            # A save root below a junction, 8.3 short name, or UNC share still opens (a junction root stays refused).
            import os
            if os.name == 'nt':
                import subprocess
                link = root/'junction'
                made = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(root)],
                                      capture_output=True, text=True)
                self.assertEqual(made.returncode, 0, made.stdout + made.stderr)
                try:
                    below = link/'now'
                    j_moved = relocate_profile(row, str(root/'was'), str(below), str(root/'site/native'))
                    j_got = load(site, j_moved['historical_inputs'], str(below))
                    self.assertEqual(j_got.path, root/'now/ac/inputs.json')
                    self.assertEqual(j_got.path_as_given, j_moved['historical_inputs']['path'])
                    # Resolved-spelling catalogue path inside a differently-spelled save root (e.g. 8.3 short name).
                    r_got = load(site, inputs, str(below))
                    self.assertEqual(r_got.path, root/'now/ac/inputs.json')
                finally:
                    os.rmdir(link)
                drive, tail = os.path.splitdrive(str(root/'now'))
                if len(drive) == 2 and drive[1] == ':':
                    unc = rf'\\localhost\{drive[0]}${tail}'
                    if Path(unc).is_dir():
                        u_moved = relocate_profile(row, str(root/'was'), unc, str(root/'site/native'))
                        u_got = load(site, u_moved['historical_inputs'], unc)
                        self.assertEqual(u_got.path_as_given, u_moved['historical_inputs']['path'])


def _scope():
    return closing(reader.RUN.new_retained_scope(WorkBudget(512 << 20)))


def _profile(status=F.DIAGNOSTIC, **fields):
    return F.FreshProfile(Path('profile.json'), _IDS['producer_identity'],
                          F.canonical(dict(qualification_status=status, **fields)))


class FreshReaderTests(unittest.TestCase):
    def test_pending_view_refuses_adopted_root_and_stale_successor_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)/'store'
            directory.mkdir()
            path = directory/F.CATALOG
            with _scope() as scope, compact_restart_store.CompactRestartStore.create_migration(
                    path, scope=scope, workflow_id=_WORKFLOW, query_quota_bytes=0, **_IDS) as store:
                store.put('4'*64, {'x': np.ones(1)}, {})
                root = store.seal_and_promote('4'*64)
                store.start_next_interval(query_quota_bytes=0, **_IDS)
                store.put('5'*64, {'x': np.zeros(1)}, {})
                heads = []
                sealed = store.seal_pending('5'*64, record_head=heads.append)

            def pending(entry, head, digest):
                return closing(interval_store_set.IntervalStoreSet.open_pending(
                    path, scope=scope, workflow_id=_WORKFLOW, **_IDS,
                    expected_catalog_digest=digest, expected_sha256=entry['file_sha256'],
                    expected_logical_seal=entry['logical_seal'], head=head))

            with _scope() as scope:
                with self.assertRaisesRegex(compact_contracts.ContractError, 'absent catalog'), pending(
                        root.to_wire(), root.head, None):
                    self.fail('adopted root reopened')
                entry = sealed['entry']
                head = compact_contracts.SegmentRef.from_wire(heads[0])
                with self.assertRaisesRegex(compact_contracts.ContractError, 'stale expected'), pending(
                        entry, head, '0'*64):
                    self.fail('stale prefix accepted')
                with pending(entry, head, sealed['expected_catalog_digest']) as view:
                    self.assertEqual(view.pending_entry.head, head)

    def test_guarded_command_carries_the_request_to_the_child_and_finaliser(self):
        pin = 'a'*64
        words = ['--profile', 'profile.json', '--profile-sha256', pin, '--mode', 'root',
                 '--producer-receipt-sha256', pin]
        with tempfile.TemporaryDirectory() as tmp:
            profile = _profile(store_directory=str(Path(tmp)/'store'), output_directory=tmp,
                               modules={'private_heat_continuation_guard_r3': 'guard.py'})
            with (patch.object(F.FreshProfile, 'read', return_value=profile),
                  patch.object(F, 'FreshSources', return_value=NS(path=Path)),
                  patch.object(reader, '_producer_inputs_retry'), patch.object(reader, '_workload') as child,
                  patch.object(reader, 'finalise') as finalise):
                for options in ([], ['--full-core']):
                    with redirect_stdout(StringIO()) as output:
                        self.assertEqual(reader.main(words+options), 0)
                    command = json.loads(output.getvalue())['command']
                    reader.main(command[command.index('--workload'):])
                    self.assertIs(child.call_args.kwargs['full_core'], bool(options))
                    reader.main(words+options+['--finalise', '--reopen-receipt-sha256', pin,
                                '--guard-receipt-sha256', pin, '--guard-control-sha256', pin])
                    self.assertIs(finalise.call_args.kwargs['full_core'], bool(options))

    def test_routing(self):
        for mode in ('root', 'interval'):
            producer = dict(review=False, runner={'widths': {}})
            row = _profile().record()
            self.assertTrue(reader.records_only(mode, producer, row, False))
            self.assertFalse(reader.records_only(mode, producer, row, True))
            self.assertFalse(reader.records_only(mode, producer, _profile('REVIEWED').record(), False))
        self.assertFalse(reader.records_only('interval', dict(producer, review=True), row, False))
        self.assertFalse(reader.records_only('interval', dict(producer, runner={}), row, False))

    def test_successor_compares_ids_and_six_groups(self):
        values = {'x': np.ones(1)}
        snap = NS(_fields=[('x', (1,), values['x'].tobytes())], result_id='n', descriptor=lambda: {'time_s': 1})
        state = NS(result_id='c', native_state=snap, fields=snap, arrays=lambda: values)
        head = dict(exterior_advance=dict(joined_heat_id='h'), state=dict(fields=dict(time_s=1)), funding_id='f',
                    differential_geometry=dict(interval_id='i', start_time_s=['0x0','0x1'], end_time_s=['0x1','0x1']),
                    differential_partition=dict(partition_id='p'))
        workflow = NS(_head=head, state=state, exterior_state=NS(state_id='e', time_s=1, _snapshot=snap),
                      source_audit=snap, differential_interval=NS(interval_id='i'),
                      differential_partition=NS(partition_id='p'), _funding=NS(funding_id='f'))
        store = NS(metadata=lambda _: dict(funding_id='f', state=dict(fields=dict(time_s=0))))
        groups = {k: spec.snapshots(snap) for k in ('native', 'collar', 'exterior', 'source_audit')}
        groups.update(full_collar=spec.arrays(values), spatial_audit=spec.arrays(values))
        endpoint = dict(collar_result_id='c', native_result_id='n', exterior_state_id='e',
                        source_audit_id='n', joined_heat_id='h', array_records=groups)
        producer = dict(parent_key='root', interval=1, completed_endpoint=endpoint)
        def read():
            return reader._successor(workflow, store, producer, D=spec, W=None)
        with patch.object(reader.RO, 'spatial_audit_arrays', return_value=values):
            self.assertEqual(read()['endpoint']['collar_result_id'], 'c')
            with patch.dict(endpoint, exterior_state_id='wrong'), self.assertRaisesRegex(reader.ReaderRefused, 'identities'):
                read()
            for key, rows in groups.items():
                with self.subTest(group=key), patch.dict(rows[0], sha256='0'*64), self.assertRaisesRegex(
                        reader.ReaderRefused, 'array groups'):
                    read()

    def test_full_receipt_cannot_record_past_a_failed_proof(self):
        with _scope() as scope:
            before = reader.RO.retained_accounting(scope)
        retained = dict(before_close=before, after_close=reader.RO.retained_accounting(scope))
        identities = {name: dict(sha256='1'*64, nbytes=1) for name in (
            'state', 'partition', 'mesh', 'exchange', 'graph', 'transport', 'heat', 'certification', 'differential')}
        for mode, review in (('root', False), ('interval', False), ('interval', True)):
            checks = dict.fromkeys(reader.REVIEW_CHECKS if review else reader.CHECKS[mode], True)
            producer = dict(review=review, runner=dict(record_identities=identities, widths={}))
            receipt = dict(reader_core='full', independent_checks=checks, status=reader.WORKLOAD_STATUS[mode],
                           retained_balance={'status': 'not_applicable'},
                           errors=[], final_reserved_bytes=0, record_identities=identities, retained_scope=retained)
            def validate(**changes):
                reader.validate_reopen_receipt(dict(receipt, **changes), guard_receipt={}, guard_control={},
                    profile=_profile(), producer=producer, mode=mode, recorded=[], full_core=True)
            with patch.object(ctypes, 'windll', NS(kernel32=NS(GetSystemDirectoryW=lambda *_: 1)), create=True):
                validate()
                for change in (dict(reader_core='records'), dict(independent_checks=dict(checks, store_unchanged=False)),
                               dict(status='FAILED', errors=[dict(type='ProofFailure', message='failed')])):
                    with self.assertRaises(reader.ReaderRefused):
                        validate(**change)
                del receipt['reader_core']
                with self.assertRaises(reader.ReaderRefused):
                    validate()
                del checks['store_unchanged']
                with self.assertRaises(reader.ReaderRefused):
                    validate(reader_core='full')

    def _read_pending_root(self, record, method=None):
        with tempfile.TemporaryDirectory() as tmp, compact_contracts.proofs(False):
            directory = Path(tmp)/'store'
            directory.mkdir()
            profile = _profile(store_directory=str(directory), output_directory=tmp, advance_driver={'sha256': 'a'*64})
            runner = dict(workflow_id=_WORKFLOW, **_IDS)
            key = CollarWorkflow._key('root', _WORKFLOW)
            with _scope() as scope, compact_restart_store.CompactRestartStore.create_migration(
                    directory/F.CATALOG, scope=scope, **runner) as store:
                store.put(key, {'x': np.ones(1)}, {})
                sealed = store.seal_pending(key, record_head=lambda ref: runner.update(head=ref))
            producer = dict(runner=runner, sealed=sealed, entry=sealed['entry'], interval=0, review=False,
                            receipt_sha256='a'*64, root=dict(preparation_ids={}))
            if method is not None:
                producer['root']['transport_method'] = method
            def refuse(*_):
                self.assertTrue(compact_contracts.proving())
                self.assertIsNotNone(width_gate.current_proofs())
                raise reader.ReaderRefused('fixture proof failed')
            case = dict(collar=None, owner=None, funding=None)
            admission = NS(case=case, owner=None, initial_parallel=None)

            def admit(*args, **kwargs):
                self.assertEqual(kwargs['transport_method'], method or 'implicit-upwind')
                return nullcontext(admission)

            driver = NS(admission=admit, preparation_ids=lambda *_: {},
                        published_root=lambda *_: {'inspect': {}})
            sources = object.__new__(F.FreshSources)
            sources.profile = profile
            sources.module = lambda name: compact_restart_store if name == 'compact_restart_store' else driver
            guard = NS(output=Path(tmp)/'out.json', phase=lambda _: None, check=lambda **kw: None)
            with (patch.object(CollarWorkflow, '_exterior_inputs', side_effect=refuse),
                  patch.object(F, 'composition', return_value=NS(Workflow=CollarWorkflow)),
                  patch.object(reader.RUN, '_guard_boundary'), patch.object(reader.SG, 'child_admit', return_value={'gate_bytes': 1})):
                budget = reader.reopen_fresh_interval(profile, sources=sources, guard=guard, record=record,
                    save=lambda: None, producer=producer, mode='root', full_core=True)
            return profile, producer, budget

    def test_pending_root_reaches_proving_open_and_propagates_failure(self):
        record = {}
        with self.assertRaisesRegex(reader.ReaderRefused, 'fixture proof failed'):
            self._read_pending_root(record)
        self.assertNotIn('independent_checks', record)
        self.assertNotIn('reader_core', record)

    def test_full_root_emits_an_accepted_receipt(self):
        record = {}
        with (patch.object(CollarWorkflow, 'open', return_value=nullcontext(NS(_head={}))),
              patch.object(reader, 'root_record_identities', return_value={})):
            profile, producer, budget = self._read_pending_root(record, 'conservative-plm')
        self.assertEqual(record['reader_core'], 'full')
        self.assertEqual(record['retained_balance'], {'status': 'not_applicable'})
        record.update(status=reader.WORKLOAD_STATUS['root'], errors=[], final_reserved_bytes=budget.reserved_bytes, pid=1)
        pin = producer['receipt_sha256']
        producer.update(runner_sha256=pin, run_settings=None)
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)/'store'
            store.mkdir()
            profile = _profile(store_directory=str(store), output_directory=tmp)
            reader.reader_output(profile.record(), 'root').mkdir()
            with (patch.object(ctypes, 'windll', NS(kernel32=NS(GetSystemDirectoryW=lambda *_: 1)), create=True),
                  patch.object(F, 'FreshSources'), patch.object(reader, '_producer_inputs_retry', return_value=producer),
                  patch.object(reader.OR, 'read_json', side_effect=[(record, pin), ({}, pin), ({}, pin)]),
                  redirect_stdout(StringIO()) as output):
                code = reader.finalise(profile, mode='root', producer_receipt_sha256=pin, full_core=True,
                    reopen_receipt_sha256=pin, guard_receipt_sha256=pin, guard_control_sha256=pin)
            self.assertEqual(code, 0, output.getvalue())
            verdict = F.read_record(F.verdict_path(store, 0), schema=F.VERDICT_SCHEMA,
                                    expected_sha256=json.loads(output.getvalue())['verdict_sha256'])
            self.assertEqual(verdict['retained_balance'], record['retained_balance'])

    def test_recording_finaliser_refuses_unclosed_records_balance(self):
        pin = 'a'*64
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)/'store'
            store.mkdir()
            profile = _profile(store_directory=str(store), output_directory=tmp)
            reader.reader_output(profile.record(), 'interval').mkdir()
            producer = dict(review=False, runner={'widths': {}}, interval=1, entry={}, runner_sha256=pin,
                            run_settings=None)
            with _scope() as scope:
                before = reader.RO.retained_accounting(scope)
            receipt = dict(reader_core='records', status='FAILED', errors=[{'message': 'imbalance'}],
                           retained_balance=dict(status='recorded', interval_balance=dict(
                               conservation=dict(accounted_closed=False))),
                           independent_checks=dict.fromkeys(reader.RECORDS_CHECKS['interval'], True),
                           retained_scope=dict(before_close=before, after_close=reader.RO.retained_accounting(scope)),
                           final_reserved_bytes=0, pid=1, widths={}, view_digest=pin, accepted_catalog_digest=pin)
            with (patch.object(ctypes, 'windll', NS(kernel32=NS(GetSystemDirectoryW=lambda *_: 1)), create=True),
                  patch.object(F, 'FreshSources', return_value=NS(profile=profile)),
                  patch.object(reader, '_producer_inputs_retry', return_value=producer),
                  patch.object(reader.OR, 'read_json', side_effect=[(receipt, pin), ({}, pin), ({}, pin)]),
                  redirect_stdout(StringIO()) as output):
                code = reader.finalise(profile, mode='interval', producer_receipt_sha256=pin,
                    reopen_receipt_sha256=pin, guard_receipt_sha256=pin, guard_control_sha256=pin,
                    record_failed_prior=True)
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(output.getvalue())['errors'][0]['message'],
                             'retained accounted balance did not close')
            self.assertFalse(F.verdict_path(store, 1).exists())

    def test_overlap_finalise_refuses_records_only(self):
        pin = 'a'*64
        with tempfile.TemporaryDirectory() as tmp:
            profile = _profile(store_directory=str(Path(tmp)/'store'), output_directory=tmp)
            reader.reader_output(profile.record(), 'root').mkdir()
            reads = [({'reader_core': 'records'}, pin), ({}, pin), ({}, pin)]
            with (patch.object(F, 'FreshSources'), patch.object(reader.OR, 'read_json', side_effect=reads),
                  patch.object(reader, '_producer_inputs_retry', return_value={'review': False}),
                  redirect_stdout(StringIO()) as output):
                status = reader.finalise(profile, mode='root', producer_receipt_sha256=pin,
                    reopen_receipt_sha256=pin, guard_receipt_sha256=pin, guard_control_sha256=pin,
                    overlap_gate_sha256=pin)
            self.assertEqual(status, 1)
            result = json.loads(output.getvalue())
            self.assertIsNone(result['verdict_sha256'])
            self.assertEqual(result['errors'][0]['message'], 'explicit full reader proof required')
