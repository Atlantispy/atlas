"""#91 Slice 2b: check_pool accepts a step whose heat calls were all restored from their saved LOW and HIGH views,
by the kernel's own record (f13_paths[*].predictor_saves.taken), and still stops an empty report without it."""
import hashlib
import importlib.util
import json
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'shared'/'src'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tectonics'/'src'))
from runs import iv1_chain  # noqa: E402

RUNS = Path(__file__).resolve().parents[1]/'tools'/'runs'
READER = {'__name__': 'r6'}
exec(compile((RUNS/'check3_receiving_diagnostic_r6.py').read_bytes(), 'r6', 'exec'), READER)
_spec = importlib.util.spec_from_file_location('heat_save_fixtures', Path(__file__).resolve().parents[1]
                                               / 'tectonics'/'tests'/'fixtures'/'heat_save_fixtures.py')
FIXTURES = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(FIXTURES)

TOTALS = dict(calls=0, faces=0, collected=0, in_caller=0, fallbacks=0, restarts=0)


def receipt(*taken, finish=None, live=False, faces=0):
    pool = dict(workers=7, totals=dict(TOTALS, faces=faces, collected=faces), calls=[], fallbacks=[],
                worker_problems=0, worker_events=[])
    if live:
        pool['totals']['calls'] = 1
    if finish is None:
        paths = [dict(face_rows_reused=0, predictor_saves=dict(taken=list(kinds))) for kinds in taken]
    else:
        paths = [dict(face_rows_reused=0, predictor_saves=dict(taken=list(kinds), finish_taken=list(fin)))
                 for kinds, fin in zip(taken, finish, strict=True)]
    return dict(heat_first_pass=pool, **({'f13_paths': paths} if paths else {}))


class RestoredPool(unittest.TestCase):
    def test_direct_has_no_reconstruction_even_with_a_wide_launch(self):
        direct = dict(route='direct_hho_k2', workers=1, face_rows_reused=0)
        case = receipt(['low-high'], [], finish=[[], ['issue']])
        case['f13_paths'].append(direct)
        pool = iv1_chain.check_pool(case, None)
        self.assertEqual((pool['workers'], pool['direct_workers'], pool['direct_calls'],
                          pool['restored_pairs'], pool['restored_issues']), (7, 1, 1, 1, 1))
        iv1_chain.restored_agrees(dict(result=dict(entries=0)), pool)
        with self.assertRaises(iv1_chain.ChainStop):
            iv1_chain.restored_agrees(dict(result=dict(entries=1)), pool)
        for change in (dict(workers=True), dict(workers=2), dict(route='unknown'),
                       dict(face_rows_reused=1), dict(predictor_saves=dict(taken=['low']))):
            with self.assertRaises(iv1_chain.ChainStop):
                iv1_chain.check_pool(dict(case, f13_paths=[dict(direct, **change)]), None)
        for name in ('calls', 'in_caller', 'fallbacks'):
            with self.assertRaises(iv1_chain.ChainStop):
                iv1_chain.check_pool(dict(case, heat_first_pass=dict(case['heat_first_pass'],
                    totals=dict(TOTALS, **{name: 1}))), None)

    def test_width_one_needs_a_complete_restore(self):
        for case in (receipt(['low-high']), receipt([], finish=[['issue']]),
                     receipt(['low-high'], [], finish=[[], ['issue']])):
            case['heat_first_pass']['workers'] = 1
            self.assertEqual(iv1_chain.check_pool(case, None)['calls_total'], 0)

        case = receipt(['low-high'])
        pool = case['heat_first_pass']
        pool['workers'] = 1
        for changes, reason in ((dict(fallbacks=['failed']), 'fell back'),
                                (dict(worker_problems=1), 'worker problems'),
                                (dict(workers=0), 'positive integer')):
            with self.assertRaisesRegex(iv1_chain.ChainStop, reason):
                iv1_chain.check_pool(dict(case, heat_first_pass=dict(pool, **changes)), None)
        with self.assertRaisesRegex(iv1_chain.ChainStop, 'not every heat call was restored.*freer host'):
            iv1_chain.check_pool(dict(receipt([]), heat_first_pass=pool), None)

    def test_every_call_restored_from_its_pair_or_issue_passes(self):
        found = iv1_chain.check_pool(receipt(['low-high']), None)
        self.assertEqual((found['calls_total'], found['restored_pairs'], found['restored_issues']), (0, 1, 0))
        issue_only = iv1_chain.check_pool(receipt([], finish=[['issue']]), None)
        self.assertEqual((issue_only['calls_total'], issue_only['restored_pairs'], issue_only['restored_issues']),
                         (0, 0, 1))
        mixed = iv1_chain.check_pool(receipt(['low-high'], [], finish=[['correction'], ['issue']]), None)
        self.assertEqual((mixed['calls_total'], mixed['restored_pairs'], mixed['restored_issues']), (0, 1, 1))

    def test_an_empty_report_without_the_record_stops(self):
        for case in (receipt(), receipt(['low']), receipt([]), receipt(['low-high'], ['low']),
                     receipt([], finish=[['correction']]), receipt([], finish=[['guard']]),
                     receipt(['low'], finish=[['issue']]),
                     receipt(['low-high'], live=True), receipt(['low-high'], faces=3),
                     receipt([], finish=[['issue']], live=True), receipt([], finish=[['issue']], faces=3),
                     dict(receipt(), f13_paths=[dict(face_rows_reused=0, predictor_saves=dict(
                         finish_taken=['issue']))]),
                     dict(receipt(), f13_paths=[dict(face_rows_reused=0, predictor_saves=dict(
                         taken=None, finish_taken=['issue']))]),
                     dict(receipt(), nested=dict(f13_paths=[dict(predictor_saves=dict(taken=['low-high']))])),
                     dict(receipt(), nested=dict(f13_paths=[dict(predictor_saves=dict(
                         taken=[], finish_taken=['issue']))]))):
            with self.assertRaises(iv1_chain.ChainStop):
                iv1_chain.check_pool(case, None)


class RestoredAgrees(unittest.TestCase):
    def test_entries_and_pool_agree_on_whether_heat_ran_live(self):
        for entries, calls, ok in ((0, 0, True), (2, 2, True), (0, 2, False), (2, 0, False), (None, 2, False),
                                   ('0', 0, False), (-1, 2, False), (False, 0, False), (0.0, 0, False)):
            run = lambda: iv1_chain.restored_agrees(dict(result=dict(entries=entries)), dict(calls_total=calls))
            if ok:
                run()
            else:
                self.assertRaises(iv1_chain.ChainStop, run)
        for checked, pool in (({}, dict(calls_total=0)), (dict(result=[]), dict(calls_total=0)),
                              (dict(result=dict(entries=0)), {}), (None, None)):
            self.assertRaises(iv1_chain.ChainStop, iv1_chain.restored_agrees, checked, pool)


class JoinedRestore(unittest.TestCase):
    """The bounded joined path, through the chain's own consumers: the kernel reopens its committed pair through the
    real loader (LOW, faces and HIGH not run); one receipt carrying that record goes through check_pool and through
    receive_check3 (captured pins, a 32-hex nonce, 0.25 s cadence, the guard's binding, the pinned reader r6 bytes),
    and restored_agrees binds the two. The same pool against a live journal (one entry) stops."""

    def _journal(self, path, rows):
        data = ''.join(json.dumps(dict(row, sequence=i), sort_keys=True)+'\n' for i, row in enumerate(rows)).encode()
        path.write_bytes(data)
        return dict(path=str(path), sha256=hashlib.sha256(data).hexdigest(), records=len(rows), complete=True,
                    schema=READER['SCHEMA'])

    def _received(self, folder, receipt, entries):
        def at(n):
            return dict(monotonic_ns=n, utc=f'2026-12-11T00:00:{n:02d}+00:00')
        run = folder/f'run-{entries}'
        run.mkdir()
        receipt_path = run/'run.json'
        art = iv1_chain.check3_artifacts(receipt_path)
        nonce, parent, heat = 'ab'*16, dict(pid=11, created_ticks=12), iv1_chain.CHECK3_PHASES[1]
        entry = [dict(kind='reconstruction-entry', call=1, minimum_bytes=READER['FLOOR'], passed=True, before=at(2),
                      physical=dict(counter='psutil.virtual_memory().available', units='bytes',
                                    value=READER['FLOOR'], time=at(2)),
                      forward_ledger=dict(counter='actual forward WorkBudget.available_bytes', units='bytes',
                                          value=READER['FLOOR'], time=at(2)))][:entries]
        producer = self._journal(art['producer_journal'], [
            dict(kind='header', schema=READER['SCHEMA'], binding=dict(nonce=nonce, parent=parent), clock=READER['CLOCK']),
            dict(kind='forward-begin', selected_heat_phases=list(iv1_chain.CHECK3_PHASES), time=at(1)), *entry,
            dict(kind='phase', name=heat, time=at(3)),
            dict(kind='phase', name='actual-heat-endpoint-committed', time=at(5)),
            dict(kind='reread-begin', bracket=1, operation='producer-re-read-after-publication', time=at(6)),
            dict(kind='reread-end', bracket=1, completed=True, time=at(7)),
            dict(kind='forward-end', complete=True, calls=entries, time=at(8)),
            dict(kind='footer', complete=True, time=at(9))])
        samples = self._journal(art['sample_journal'], [
            dict(kind='header', schema=READER['SCHEMA'], clock=READER['CLOCK'], binding=dict(
                nonce=nonce, configured_interval_seconds=.25, membership='same Windows job exact member handles; '
                'guardian excluded', metric='RESOURCE_DIAGNOSTICS.sample_job.process_tree_rss_bytes')),
            dict(kind='job-sample', sample=1, before_ns=3, after_ns=4, process_count=1, process_tree_rss_bytes=9,
                 members=[dict(parent, rss_bytes=9)]),
            dict(kind='footer', complete=True, time=at(10))])
        guard = dict(schema='atlas.private.continuation-guard.r3', nonce=nonce, parent=parent, guardian=dict(pid=10),
                     limits={}, ownership={}, status='STOPPED', workload_exit_confirmed=True, workload_exit_code=0,
                     cleanup=dict(remaining=[], action_errors=[]), check3_samples=samples, samples=1,
                     sample_interval=.25)
        art['guard'].write_text(json.dumps(guard), encoding='utf-8')
        receipt = dict(receipt, identities=dict(producer_identity='p'*64, runtime_identity='x'),
                       supervisor=dict(receipt=str(art['guard']), pid=10, limits={}, ownership={}),
                       check3_producer=producer)
        receipt_path.write_text(json.dumps(receipt), encoding='utf-8')
        captured = {str(f): hashlib.sha256(f.read_bytes()).hexdigest() for f in (receipt_path, *art.values())}
        binding = dict(reader=dict(path=str(RUNS/'check3_receiving_diagnostic_r6.py'), sha256=iv1_chain.CHECK3_READER_SHA),
                       heat_phases=list(iv1_chain.CHECK3_PHASES), clock=iv1_chain.CHECK3_CLOCK)
        # guard_within_receipt compares resource limits through the package's machine modules: not this boundary
        with mock.patch.object(iv1_chain, 'guard_within_receipt', lambda *_: None):
            return receipt, iv1_chain.receive_check3({}, binding, 'p'*64, receipt_path, receipt, captured,
                                                     execution_identity='x')

    def test_a_restored_step_passes_both_consumers(self):
        from atlas_tectonics._private.integration.heat import predictor_saves as SAVES
        with FIXTURES.faces_folder() as folder:
            FIXTURES.run_kernel_saves(SAVES.open_saves('call-a'))         # the pair is committed; then the restart
            saves = SAVES.open_saves('call-a')
            calls, _ = FIXTURES.run_kernel_saves(saves)
            self.assertEqual((calls['low'], calls['reconstruct'], calls['high']), (0, 0, 0))
            restored = dict(receipt(), f13_paths=[dict(predictor_saves=saves.record())])
            received, checked = self._received(folder, restored, 0)
            pool = iv1_chain.check_pool(received, None)
            iv1_chain.restored_agrees(checked, pool)
            self.assertEqual((checked['result']['entries'], pool['calls_total']), (0, 0))
            _, live = self._received(folder, restored, 1)
            self.assertRaises(iv1_chain.ChainStop, iv1_chain.restored_agrees, live, pool)

            issue_dir = folder/'issue'
            issue_dir.mkdir()
            issue_saves = SAVES.open_saves('call-issue')
            issue_saves.finish_taken.append('issue')
            issue_restored = dict(receipt(), f13_paths=[dict(face_rows_reused=0, predictor_saves=issue_saves.record())])
            received_i, checked_i = self._received(issue_dir, issue_restored, 0)
            pool_i = iv1_chain.check_pool(received_i, None)
            iv1_chain.restored_agrees(checked_i, pool_i)
            self.assertEqual((pool_i['restored_pairs'], pool_i['restored_issues']), (0, 1))
            _, live_i = self._received(issue_dir, issue_restored, 1)
            self.assertRaises(iv1_chain.ChainStop, iv1_chain.restored_agrees, live_i, pool_i)

class KeepsDefault(unittest.TestCase):
    def test_kept_unless_discarded_and_the_query_store_is_one_decision(self):
        from runs import chain_restart
        kept = chain_restart._parse_keeps(None)
        self.assertEqual({family for family, (keep, _) in kept.items() if keep}, set(chain_restart.KEEPS_FAMILIES))
        both = chain_restart._parse_keeps({'queries': [False, None], 'enclosure': [False, None]})
        self.assertEqual((both['queries'], both['heat_faces'][0]), ((False, None), True))
        for one in ('queries', 'enclosure'):        # they share the query store
            with self.assertRaises(chain_restart.RestartRefused):
                chain_restart._parse_keeps({one: [False, None]})



def saved_call(faces=5, **changes):
    return dict(dict(faces=faces, saved_faces=faces, collected=0, in_caller=0, processes=[], fallback=None,
                     restarted=False, workers=7, configured=7, strict=True, to_reconstruct=faces), **changes)


class RestoredFaces(unittest.TestCase):
    """#91 Slice 1A: a resumed call whose faces all came from its save starts no worker (the live Root to IV1
    resume test's first heat call: 11,386 faces saved, none collected)."""
    def pool(self, items, **totals):
        calls = items
        counted = dict(TOTALS, calls=len(calls), faces=sum(c['faces'] for c in calls if type(c) is dict),
                       collected=sum(c['collected'] for c in calls if type(c) is dict))
        return dict(heat_first_pass=dict(workers=7, totals=dict(counted, **totals), calls=calls, fallbacks=[],
                                         worker_problems=0, worker_events=[]))

    def test_width_one_refused_when_a_call_was_recorded(self):
        call = saved_call(configured=1, workers=0, saved_faces=0, in_caller=5,
                          fallback='the call is not metered or has fewer than two workers')
        case = self.pool([call], in_caller=5, fallbacks=1)
        case['heat_first_pass'].update(workers=1, fallbacks=[call])
        with self.assertRaisesRegex(iv1_chain.ChainStop, 'below two'):
            iv1_chain.check_pool(case, None)

    def test_a_call_taken_whole_from_its_save_passes(self):
        for case in (self.pool([saved_call()]),                                   # an earlier receipt: all kept
                     self.pool([saved_call()], saved_faces=5),
                     self.pool([saved_call()], calls=20, faces=40, collected=35, saved_faces=5)):   # evicted calls
            found = iv1_chain.check_pool(case, None)
            self.assertIsNone(found['largest_call_all_workers_computed'])

    def test_saved_faces_that_do_not_account_stop(self):
        for case in (self.pool([saved_call(collected=2)]), self.pool([saved_call(processes=[{}])]),
                     self.pool([saved_call()], calls=2), self.pool([saved_call(saved_faces='5')]),
                     self.pool([saved_call(saved_faces=-1)]), self.pool([saved_call(saved_faces=True)]),
                     self.pool([saved_call(saved_faces=6)]), self.pool([saved_call(faces=True)]),
                     self.pool([saved_call(saved_faces=3)]),                       # 2 faces neither saved nor collected
                     self.pool([saved_call(strict=False)]), self.pool([saved_call(configured=3)]),
                     self.pool([saved_call(second_fallback='x')]), self.pool([saved_call(to_reconstruct=0)]),
                     self.pool([saved_call()], saved_faces=4), self.pool([saved_call()], faces=6, collected=1),
                     self.pool([saved_call()], calls=20, faces=40, collected=35),  # evicted, saves uncounted
                     self.pool([saved_call()], calls=0), self.pool([saved_call(), 'call']),
                     self.pool([saved_call()], calls=20, faces=4, collected=0, saved_faces=4),   # kept above totals
                     self.pool([saved_call()], calls=20, faces=-1, collected=-6, saved_faces=5),
                     self.pool([saved_call(faces=6, saved_faces=5, collected=1, processes=['row'])])):
            with self.subTest(case=case['heat_first_pass']['calls']), self.assertRaises(iv1_chain.ChainStop):
                iv1_chain.check_pool(case, None)


if __name__ == '__main__':
    unittest.main()
