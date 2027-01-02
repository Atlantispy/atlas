"""Sealed-lineage reads and external review-approval checks for adopted intervals."""
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest import mock

from atlas_tectonics._private.integration import run_fresh_interval as F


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
                    with mock.patch.object(F.RUN, 'file_hash', wraps=F.RUN.file_hash) as hashed, \
                            mock.patch.object(F, '_hashed_record', wraps=F._hashed_record) as hrec, \
                            mock.patch.object(F, '_read_record', wraps=F._read_record) as read:
                        found = F.sealed_lineage(store, k, pin)
                    lineage = found['lineage']
                    self.assertEqual(lineage['records'], [links[0], links[-1]])
                    self.assertEqual((lineage['interval'], lineage['head_key'], lineage['root_key'], lineage['catalog_digest']),
                                     (k-1, 'head%d' % (k-1), 'root', 'digest%d' % (k-1)))
                    self.assertEqual(found['root_runner']['workflow_id'], 'w')
                    self.assertEqual((read.call_count, hrec.call_count, hashed.call_count),
                                     (5, 2, 2) if k == 2 else (4, 1, 1))
                    if k == 2:
                        self.assertNotIn(F.verdict_path(store, 0), [call.args[0] for call in read.call_args_list])
                runner = {'schema': F.RUNNER_RECORD_SCHEMA, 'workflow_id': 'w', 'root': {'root_key': 'root'},
                          'advanced_endpoint': {'head': 'head%d' % k}}
                if lineage is not None:
                    runner['lineage'] = dict(lineage, records=list(links)) if k == 4 else lineage
                link = {'interval': k, 'runner_sha256': save(F.runner_record_path, runner),
                        'sealed_sha256': save(F.sealed_record_path, {'schema': F.SEALED_SCHEMA, 'entry': k}),
                        'verdict_sha256': save(F.verdict_path, {'schema': F.VERDICT_SCHEMA, 'k': k})}
                pin = save(F.adopted_path, {'schema': F.ADOPTED_SCHEMA, 'catalog_digest': 'digest%d' % k,
                                            'catalog_sha256': 'file%d' % k,
                                            'runner_record_sha256': link['runner_sha256'],
                                            'verdict_sha256': link['verdict_sha256']})
                link['adopted_sha256'] = pin
                links.append(link)

    def test_review_adopted_parent_carries_approval_sha_without_rereading_approval(self):
        with tempfile.TemporaryDirectory() as folder:
            store, approval_sha = Path(folder), 'a' * 64
            def save(path, value):
                raw = F.canonical(value)
                path(store, k).write_bytes(raw)
                return sha256(raw).hexdigest()
            k = 0
            runner_sha = save(F.runner_record_path, {'schema': F.RUNNER_RECORD_SCHEMA, 'workflow_id': 'w',
                                                     'root': {'root_key': 'root'}, 'advanced_endpoint': {'head': 'h0'}})
            save(F.sealed_record_path, {'schema': F.SEALED_SCHEMA, 'entry': 0})
            verdict_sha = save(F.verdict_path, {'schema': F.VERDICT_SCHEMA, 'k': 0})
            save(F.adopted_path, {'schema': F.ADOPTED_SCHEMA, 'catalog_digest': 'd0', 'catalog_sha256': 'f0',
                                  'runner_record_sha256': runner_sha, 'verdict_sha256': verdict_sha})
            k = 1
            runner_sha = save(F.runner_record_path, {'schema': F.RUNNER_RECORD_SCHEMA, 'workflow_id': 'w',
                                                     'root': {'root_key': 'root'}, 'advanced_endpoint': {'head': 'h1'}})
            save(F.sealed_record_path, {'schema': F.SEALED_SCHEMA, 'entry': 1})
            verdict_sha = save(F.verdict_path, {'schema': F.VERDICT_SCHEMA, 'k': 1})
            pin = save(F.adopted_path, {'schema': F.ADOPTED_SCHEMA, 'catalog_digest': 'd1', 'catalog_sha256': 'f1',
                                        'runner_record_sha256': runner_sha, 'verdict_sha256': verdict_sha,
                                        'review_approval_sha256': approval_sha})
            with mock.patch.object(F, 'review_approval', side_effect=AssertionError('must not re-read')):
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


if __name__ == '__main__':
    unittest.main()
