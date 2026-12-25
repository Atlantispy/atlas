"""A diagnostic seed failure is a miss, not a refusal (REUSE-MISS-SEED-ROUTE-PLAN-r1 and its S-1 addendum, review
conditions C-1 to C-3): run B starts unseeded, anchored to run A's records; the copy target is moved aside, never
deleted; a cancel and every non-diagnostic failure still refuse; interval 2's gate accepts only an anchored miss."""
import contextlib
import io
import os
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest import mock

from atlas_tectonics._private.integration import run_fresh_interval as F
from atlas_tectonics._private.integration.heat.continuation_guard import GuardAborted

R, V, A, X, RS, SS, PROFILE = ('%x' % n * 64 for n in range(1, 8))
VERDICT, ADOPTED = {'verdict': 'PASS'}, {'adopted': 0}


class _Stop(Exception):
    pass


class SealedLineage(unittest.TestCase):
    def test_a_long_run_reads_only_its_parent_and_the_root(self):
        """Also when the parent's record is from before dev718 and links every earlier interval."""
        with tempfile.TemporaryDirectory() as folder:
            store, pin, lineage, links = Path(folder), None, None, []

            def save(path, value):
                path(store, k).write_bytes(F.canonical(value))
                return sha256(F.canonical(value)).hexdigest()
            for k in range(6):
                if k >= 2:
                    with mock.patch.object(F, 'root_anchor', return_value='anchor') as anchor, \
                            mock.patch.object(F, '_read_record', side_effect=F._read_record) as read:
                        found = F.sealed_lineage(store, k, pin)
                    lineage = found['lineage']
                    self.assertEqual(lineage['records'], [links[0], links[-1]])
                    self.assertEqual((lineage['interval'], lineage['head_key'], lineage['root_key'], lineage['catalog_digest']),
                                     (k-1, 'head%d' % (k-1), 'root', 'digest%d' % (k-1)))
                    self.assertEqual((found['root_runner']['workflow_id'], found['parent_sealed']['entry']), ('w', k-1))
                    self.assertEqual((read.call_count, anchor.call_count, found['parent_producer']),
                                     (8, 1, 'anchor') if k == 2 else (5, 0, None))
                runner = {'schema': F.RUNNER_RECORD_SCHEMA, 'workflow_id': 'w', 'root': {'root_key': 'root'},
                          'advanced_endpoint': {'head': 'head%d' % k}}
                if lineage is not None:
                    runner['lineage'] = dict(lineage, records=list(links)) if k == 4 else lineage
                links.append({'interval': k, 'runner_sha256': save(F.runner_record_path, runner),
                              'sealed_sha256': save(F.sealed_record_path, {'schema': F.SEALED_SCHEMA, 'entry': k}),
                              'verdict_sha256': save(F.verdict_path, {'schema': F.VERDICT_SCHEMA, 'k': k})})
                pin = save(F.adopted_path, {'schema': F.ADOPTED_SCHEMA, 'catalog_digest': 'digest%d' % k,
                                            'catalog_sha256': 'file%d' % k})
                links[-1]['adopted_sha256'] = pin

    def test_review_adopted_parent_carries_approval_sha_without_rereading_approval(self):
        with tempfile.TemporaryDirectory() as folder:
            store, approval_sha = Path(folder), 'a' * 64
            def save(path, value):
                raw = F.canonical(value)
                path(store, k).write_bytes(raw)
                return sha256(raw).hexdigest()
            k = 0
            save(F.runner_record_path, {'schema': F.RUNNER_RECORD_SCHEMA, 'workflow_id': 'w',
                                        'root': {'root_key': 'root'}, 'advanced_endpoint': {'head': 'h0'}})
            save(F.sealed_record_path, {'schema': F.SEALED_SCHEMA, 'entry': 0})
            save(F.verdict_path, {'schema': F.VERDICT_SCHEMA, 'k': 0})
            save(F.adopted_path, {'schema': F.ADOPTED_SCHEMA, 'catalog_digest': 'd0', 'catalog_sha256': 'f0'})
            k = 1
            runner_sha = save(F.runner_record_path, {'schema': F.RUNNER_RECORD_SCHEMA, 'workflow_id': 'w',
                                                     'root': {'root_key': 'root'}, 'advanced_endpoint': {'head': 'h1'}})
            save(F.sealed_record_path, {'schema': F.SEALED_SCHEMA, 'entry': 1})
            verdict_sha = save(F.verdict_path, {'schema': F.VERDICT_SCHEMA, 'k': 1})
            pin = save(F.adopted_path, {'schema': F.ADOPTED_SCHEMA, 'catalog_digest': 'd1', 'catalog_sha256': 'f1',
                                        'review_approval_sha256': approval_sha})
            with mock.patch.object(F, 'root_anchor', return_value='anchor'), \
                    mock.patch.object(F, 'review_approval', side_effect=AssertionError('must not re-read')):
                found = F.sealed_lineage(store, 2, pin)
            parent_link = found['lineage']['records'][-1]
            self.assertEqual(parent_link['runner_sha256'], runner_sha)
            self.assertEqual(parent_link['verdict_sha256'], verdict_sha)
            self.assertEqual(parent_link['review_approval_sha256'], approval_sha)
            self.assertNotIn('diagnosis_sha256', parent_link)

    def test_read_record_skips_canonical_reencode_while_review_approval_keeps_it(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder)
            pretty = b'{\n  "schema": "' + F.ADOPTED_SCHEMA.encode() + b'",\n  "ok": true\n}\n'
            path = F.adopted_path(store, 1)
            path.write_bytes(pretty)
            self.assertEqual(F.read_record(path, schema=F.ADOPTED_SCHEMA,
                                           expected_sha256=sha256(pretty).hexdigest())['ok'], True)
            with self.assertRaisesRegex(F.FreshRefused, 'recorded SHA-256'):
                F.read_record(path, schema=F.ADOPTED_SCHEMA, expected_sha256='0' * 64)
            approval_raw = b'{\n  "schema": "' + F.REVIEW_APPROVAL_SCHEMA.encode() + b'"\n}\n'
            approval = F.approval_path(store, 1)
            approval.write_bytes(approval_raw)
            with self.assertRaisesRegex(F.FreshRefused, 'canonical'):
                F.review_approval(store, 1, sha256(approval_raw).hexdigest(),
                                  entry={'file_sha256': '0' * 64}, verdict_sha256='1' * 64)
            base_approval = {'schema': F.REVIEW_APPROVAL_SCHEMA, 'interval': 1, 'file_sha256': '0' * 64,
                             'verdict_sha256': '1' * 64, 'approver': F.REVIEW_APPROVERS[0],
                             'approved_at': '2026-12-25T00:00:00Z'}
            for bad_diag in (None, 'text', {}, {'sha256': 'short'}):
                value = dict(base_approval) if bad_diag is None else dict(base_approval, diagnosis=bad_diag)
                raw = F.canonical(value)
                approval.write_bytes(raw)
                with self.assertRaisesRegex(F.FreshRefused, 'written diagnosis'):
                    F.review_approval(store, 1, sha256(raw).hexdigest(),
                                      entry={'file_sha256': '0' * 64}, verdict_sha256='1' * 64)
            good = dict(base_approval, diagnosis={'sha256': '2' * 64})
            good_raw = F.canonical(good)
            approval.write_bytes(good_raw)
            self.assertEqual(F.review_approval(store, 1, sha256(good_raw).hexdigest(),
                                               entry={'file_sha256': '0' * 64}, verdict_sha256='1' * 64), good)


class MoveAside(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.target = Path(folder.name)/F.MEASUREMENT_STORE

    def test_store_and_side_files_move_together(self):   # C-1; kills "sidecars left"
        self.target.write_bytes(b'store')
        Path(str(self.target)+'-wal').write_bytes(b'wal')
        moved = F._move_aside(self.target)
        self.assertEqual([Path(m['from']).name for m in moved], [F.MEASUREMENT_STORE, F.MEASUREMENT_STORE+'-wal'])
        self.assertEqual({Path(m['to']).name.split('.aside-')[1] for m in moved}.__len__(), 1)   # one stamp
        self.assertEqual(sorted(p.name for p in self.target.parent.iterdir()), sorted(Path(m['to']).name for m in moved))
        self.assertEqual(Path(moved[1]['to']).read_bytes(), b'wal')   # renamed, not deleted

    def test_a_taken_name_gets_a_counter(self):
        self.target.write_bytes(b'one')
        first = F._move_aside(self.target)
        self.target.write_bytes(b'two')
        with mock.patch.object(F.time, 'strftime', lambda *a: Path(first[0]['to']).name.split('.aside-')[1]):
            second = F._move_aside(self.target)
        self.assertTrue(second[0]['to'].endswith('-1'))
        self.assertEqual(Path(first[0]['to']).read_bytes(), b'one')

    def test_nothing_there_moves_nothing(self):
        self.assertEqual(F._move_aside(self.target), [])

    def test_a_failed_rename_puts_back_and_refuses(self):   # C-1: all or none
        self.target.write_bytes(b'store')
        Path(str(self.target)+'-journal').write_bytes(b'journal')
        real, calls = os.replace, []

        def replace(a, b):
            calls.append(a)
            if len(calls) == 2:
                raise OSError('locked')
            real(a, b)
        with mock.patch.object(F.os, 'replace', replace), self.assertRaises(F.FreshRefused):
            F._move_aside(self.target)
        self.assertEqual(sorted(p.name for p in self.target.parent.iterdir()),
                         [F.MEASUREMENT_STORE, F.MEASUREMENT_STORE+'-journal'])


class SeedFailure(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.target = Path(folder.name)/F.MEASUREMENT_STORE
        self.target.write_bytes(b'partial')
        self.seed = {'receipt_sha256': R, 'store_sha256': X}

    def failure(self, error, diagnostic, capture=lambda *a: (X, VERDICT, ADOPTED)):
        with mock.patch.object(F, '_root_capture', capture):
            return F._seed_failure(self.seed, error, diagnostic, self.target, receipt_path=Path('root/run.json'),
                                   store_directory='store', root_runner={})

    def test_diagnostic_failure_is_an_anchored_miss(self):
        record = self.failure(F.FreshRefused('store pin differs'), True)
        self.assertEqual(record['status'], F.SEED_MISS)
        self.assertEqual(record['miss']['message'], 'store pin differs')
        self.assertEqual(record['receipt'], {'path': str(Path('root/run.json')), 'sha256': R})
        self.assertEqual(record, {**record, **F._anchor(Path('root/run.json'), R, VERDICT, ADOPTED)})
        self.assertFalse(self.target.exists())   # kills "partial copy left"

    def test_unreadable_run_a_records_leave_no_anchor(self):
        def capture(*a):
            raise FileNotFoundError('verdict')
        record = self.failure(ValueError('x'), True, capture)
        self.assertEqual(record['status'], F.SEED_MISS)
        self.assertNotIn('verdict_sha256', record)
        self.assertEqual(record['anchor_missing']['type'], 'FileNotFoundError')

    def test_cancel_and_non_diagnostic_still_refuse(self):   # C-3
        for error, diagnostic in ((GuardAborted('guard'), True), (F.CancelledError(), True), (ValueError('x'), False)):
            with self.subTest(type(error).__name__, diagnostic=diagnostic):
                record = self.failure(error, diagnostic)
                self.assertEqual(record['status'], 'REFUSED_BEFORE_ADMISSION')
                self.assertTrue(self.target.exists())


class IntervalTwoGate(unittest.TestCase):
    def gate(self, diagnostic=True, recorded=None, *, saved_profile=PROFILE, digest=X, **changes):
        reused = {'schema': F.SEED_SCHEMA, 'status': F.SEED_MISS, 'receipt': {'sha256': R},
                  'verdict_sha256': V, 'adopted_sha256': A}
        receipt = {'schema': F.RESULT_SCHEMA, 'mode': 'interval', 'interval': 1, 'profile_sha256': saved_profile,
                   'runner_record': {'sha256': RS}, 'sealed_awaiting_reader': {'sha256': SS},
                   'production_acceptance': False, 'final_reserved_bytes': 0,
                   'status': F.SEALED_STATUS['interval'], 'errors': [], 'reused_initial_cache': reused}
        for key, value in changes.items():
            (reused if key in reused or key == 'drop' else receipt)[key] = value
        reused.pop(reused.pop('drop', None), None)
        chain = [{'verdict': {'producer_receipt_sha256': R}, 'link': {'verdict_sha256': V, 'adopted_sha256': A}},
                 {'verdict': {'producer_receipt_sha256': X}, 'link': {'runner_sha256': RS, 'sealed_sha256': SS},
                  'adopted': {}}]
        from atlas_tectonics._private.integration.geometry import overlap_reader
        with mock.patch.object(F.RUN, 'ordinary', side_effect=lambda path: path), \
                mock.patch.object(overlap_reader, 'read_json', return_value=(receipt, digest)):
            return F.root_anchor(chain, {'output': 'one', 'profile_sha256': PROFILE, 'diagnostic': diagnostic}, recorded)

    def test_anchored_miss_passes(self):
        binding, receipt = self.gate()
        self.assertEqual(binding['profile_sha256'], receipt['profile_sha256'])

    def test_diagnostic_anchor_preserves_the_earlier_profile_and_requires_verdict_pin(self):
        prior = 'f' * 64
        binding, receipt = self.gate(saved_profile=prior)
        self.assertEqual(binding['profile_sha256'], prior)
        self.assertEqual(binding['sha256'], X)
        self.assertEqual(receipt['profile_sha256'], prior)
        with self.assertRaises(F.FreshRefused):
            self.gate(diagnostic=False, saved_profile=prior)
        with self.assertRaisesRegex(F.FreshRefused, 'differs from its adopted verdict'):
            self.gate(saved_profile=prior, digest='0' * 64)

    def test_refusals(self):
        for name, kwargs in (('interval 1 errors', {'errors': [{'type': 'E'}]}),):   # C-2
            with self.subTest(name), self.assertRaises(F.FreshRefused):
                self.gate(**kwargs)


class SeedEnvironment(unittest.TestCase):
    def call(self, diagnostic):
        class Profile:
            def record(self):
                raise _Stop

        class Sources:
            profile = Profile()
        out = io.StringIO()
        with mock.patch.object(F, 'FreshProfile', Profile), mock.patch.object(F, 'FreshSources', Sources), \
                mock.patch.object(F, 'diagnostic_tree', lambda sources: diagnostic), \
                mock.patch.dict(F.os.environ, {F.SEED_ENVIRONMENT: 'anything'}), contextlib.redirect_stderr(out):
            F.run_fresh_interval(Sources.profile, sources=Sources(), guard=None, record={}, save=None, mode='interval')
        return out.getvalue()

    def test_diagnostic_tree_prints_and_carries_on(self):
        with self.assertRaises(_Stop):
            self.call(True)

    def test_other_trees_refuse(self):
        with self.assertRaises(F.FreshRefused):
            self.call(False)


if __name__ == '__main__':
    unittest.main()
