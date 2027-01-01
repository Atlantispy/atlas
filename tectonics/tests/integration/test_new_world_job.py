"""Isolated lifecycle tests: no physical fixtures, random generation or UI."""
from concurrent.futures import CancelledError
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

TOOLS = Path(__file__).resolve().parents[2] / 'tools'
sys.path.insert(0, str(TOOLS))
import tectonics.tools.run.new_world_job as job


def identity(record):
    return hashlib.sha256(job._encoded(record)).hexdigest()


class FakeBackend:
    def __init__(self):
        self.version = 'original'
        self.preparations = self.owners = self.closed = 0
        self.checked = 0
        self.evaluated = []
        self.on_evaluate = None
        self.refuse_owner = False
        backend = self
        class PreparedEvolution:
            def __init__(self, initial, *, cancel=None):
                backend.owners += 1
                backend.check_initial(initial)
                self.initial, self.cancel = initial, cancel
            def __enter__(self):
                return self
            def __exit__(self, *_):
                backend.closed += 1
            def evaluate(self, elapsed_s):
                if self.cancel is not None and self.cancel.is_set():
                    raise CancelledError()
                backend.evaluated.append(elapsed_s)
                if backend.on_evaluate is not None:
                    backend.on_evaluate(elapsed_s)
                result = dict(initial_id=self.initial['initial_id'], elapsed_s=elapsed_s,
                              values=[value + elapsed_s for value in self.initial['sampled']])
                return dict(result, output_id=identity(result))
        self.PreparedEvolution = PreparedEvolution

    def source_binding(self):
        return dict(schema='fake-source', version=self.version)

    def check_initial(self, initial):
        self.checked += 1
        if self.refuse_owner:
            raise ValueError('missing native dependency at PRIVATE_PATH')
        record = {k:v for k,v in initial.items() if k != 'initial_id'}
        binding = initial.get('source_binding')     # the build that prepared it, which need not be this one
        if initial.get('initial_id') != identity(record) or type(binding) is not dict or not binding:
            raise ValueError('invalid saved initial')
        return initial

    def prepare(self, saved, options, *, cancel=None, _resolved_options=None):
        self.preparations += 1
        initial = dict(schema='fake-initial', max_elapsed_s=10., source_binding=self.source_binding(),
                       sampled=[1.,2.,3.], input_sha256=hashlib.sha256(saved).hexdigest(), options=options)
        return dict(initial, initial_id=identity(initial))


class NewWorldJobTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'original.atlas'
        self.source.write_bytes(b'original immutable atlas fixture bytes')
        self.jobs_root = self.root / 'jobs'
        self.jobs_root.mkdir()
        self.ident = '4' * 32
        self.directory = self.jobs_root / self.ident
        self.backend = FakeBackend()
        self.enterContext(mock.patch.object(job, '_backend', return_value=self.backend))
        self.load = self.enterContext(mock.patch.object(job, '_load_project', side_effect=lambda p: Path(p).read_bytes()))

    def submit(self, **changes):
        options = dict(options={'cells_across':6}, schedule_s=[0.,1.,2.], max_wall_seconds=300.)
        options.update(changes)
        return job.submit(self.jobs_root, self.ident, self.source, **options)

    def control(self, name):
        return json.loads((self.directory / name).read_bytes())

    def test_fresh_frozen_input_exact_outputs_and_read_without_producers(self):
        answer = self.submit()['job']
        self.assertEqual(answer['state'], 'completed')
        self.assertEqual((answer['computed_outputs'], answer['restored_outputs']), (3,0))
        self.assertEqual(self.backend.evaluated, [0.,1.,2.])
        self.assertEqual(self.backend.preparations, 1)
        self.assertEqual(self.load.call_args.args[0], self.directory / 'input.atlas')
        self.assertEqual((self.directory / 'input.atlas').read_bytes(), self.source.read_bytes())
        self.assertEqual(set(answer['timings']), {'prepare_s','physics_s','store_s','restore_s','elapsed_s'})
        self.assertTrue(all(value >= 0 for value in answer['timings'].values()))
        self.assertEqual(self.control('prefix.json'), dict(schema=job.PREFIX_SCHEMA, job_id=self.ident, **{
            name + '_sha256': hashlib.sha256((self.directory / (name + '.json')).read_bytes()).hexdigest()
            for name in ('request', 'initial')}))
        with mock.patch.object(self.backend, 'prepare', side_effect=AssertionError('no sampling')), \
             mock.patch.object(self.backend, 'PreparedEvolution', side_effect=AssertionError('no geometry rebuild')), \
             mock.patch.object(self.backend.PreparedEvolution, 'evaluate', side_effect=AssertionError('no physics')):
            saved = job.read_output(self.jobs_root, self.ident)
        self.assertEqual(saved['values'], [3.,4.,5.])
        self.assertEqual(self.backend.closed, self.backend.owners)

    def test_cli_selected_time_and_requested_schedule_without_new_physics(self):
        answer = self.submit()['job']
        self.assertEqual(answer['requested_elapsed_s'], [0.,1.,2.])
        before = list(self.backend.evaluated)
        for index in (0,1,2):
            response, code = job.response(['result','--root',str(self.jobs_root),
                '--job-id',self.ident,'--index',str(index)], io.BytesIO())
            self.assertEqual(code,0)
            self.assertEqual(response['result']['elapsed_s'],float(index))
        self.assertEqual(self.backend.evaluated,before)

    def test_cancelled_prefix_resume_only_computes_missing_and_matches_clean(self):
        def stop(elapsed):
            if elapsed == 1.:
                raise CancelledError()
        self.backend.on_evaluate = stop
        first = self.submit()['job']
        self.assertEqual(first['state'], 'cancelled')
        self.assertEqual(first['completed_outputs'], 1)
        retained = (self.directory / 'output-0000.json').read_bytes()
        self.assertFalse((self.directory / 'output-0001.json').exists())
        initial = (self.directory / 'initial.json').read_bytes()
        self.backend.on_evaluate = None
        self.backend.evaluated.clear()
        with mock.patch.object(job._Cancel, 'is_set', return_value=True):       # cancelled before restoring anything
            again = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual((again['state'], again['completed_outputs'], again['restored_outputs'], again['computed_outputs']),
                         ('cancelled', 1, 1, 0))
        with mock.patch.object(self.backend, 'prepare', side_effect=AssertionError('no resampling')):
            second = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual(second['state'], 'completed')
        self.assertEqual((second['computed_outputs'],second['restored_outputs']), (2,1))
        self.assertEqual(self.backend.evaluated, [1.,2.])
        self.assertEqual((self.directory / 'output-0000.json').read_bytes(), retained)
        self.assertEqual((self.directory / 'initial.json').read_bytes(), initial)
        resumed = job.read_output(self.jobs_root, self.ident)
        self.ident = '5' * 32
        self.submit()
        self.assertEqual(job.read_output(self.jobs_root, self.ident), resumed)

    def test_completed_resume_validates_native_closure_without_any_evaluation(self):
        self.submit()
        self.backend.evaluated.clear()
        with mock.patch.object(self.backend, 'prepare', side_effect=AssertionError('no resampling')), \
             mock.patch.object(self.backend, 'PreparedEvolution', side_effect=AssertionError('no geometry rebuild')):
            again = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual((again['computed_outputs'],again['restored_outputs']), (0,3))
        self.assertEqual(self.backend.evaluated, [])

    def test_bounded_partial_checkpoint_resumes_without_resampling(self):
        first = self.submit(max_new_outputs=1)['job']
        self.assertEqual(first['state'], 'partial')
        self.assertEqual(first['completed_outputs'], 1)
        request = (self.directory / 'request.json').read_bytes()
        self.backend.evaluated.clear()
        with mock.patch.object(self.backend, 'prepare', side_effect=AssertionError('no resampling')):
            second = job.resume(self.jobs_root, self.ident, max_new_outputs=1)['job']
        self.assertEqual(second['state'], 'partial')
        self.assertEqual((second['computed_outputs'],second['restored_outputs']), (1,1))
        self.assertEqual(self.backend.evaluated, [1.])
        self.assertEqual((self.directory / 'request.json').read_bytes(), request)
        final = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual(final['state'], 'completed')
        self.assertEqual((final['computed_outputs'],final['restored_outputs']), (1,2))

    def test_cancel_file_stops_actual_cooperative_token_without_publishing_output(self):
        def request_cancel(elapsed):
            if elapsed == 1.:
                job.cancel(self.jobs_root, self.ident)
        self.backend.on_evaluate = request_cancel
        ticks = [0.]
        def clock():
            ticks[0] += .11
            return ticks[0]
        with mock.patch.object(job, 'time', SimpleNamespace(perf_counter=clock)):
            result = self.submit()['job']
        self.assertEqual(result['state'], 'cancelled')
        self.assertEqual(result['error']['code'], 'CANCELLED')
        self.assertEqual(result['completed_outputs'], 1)
        self.assertTrue((self.directory / 'cancel-0001.json').exists())
        self.assertFalse((self.directory / 'output-0001.json').exists())

    def test_backend_refusal_codes_are_meaningful_and_path_free(self):
        for code in ('EVOLUTION_REFUSED', 'NATIVE_INPUT_REFUSED', 'SOURCE_MISMATCH'):
            with self.subTest(code=code):
                answer = job._safe(job.ContractError(code, 'PRIVATE_PATH'))
                self.assertEqual(answer['code'], code)
                self.assertNotIn('PRIVATE_PATH', answer['message'])

    def test_idempotent_submit_conflicting_options_schedule_or_input_never_overwrites(self):
        self.submit()
        original = (self.directory / 'request.json').read_bytes()
        self.submit()
        self.assertEqual(self.backend.preparations, 1)
        for change in (dict(options={'cells_across':7}), dict(schedule_s=[0.,2.,3.]),
                       dict(max_wall_seconds=100.)):
            with self.subTest(change=change), self.assertRaises(job.jobs.JobError):
                self.submit(**change)
        self.source.write_bytes(b'changed source')
        with self.assertRaises(job.jobs.JobError):
            self.submit()
        self.assertEqual((self.directory / 'request.json').read_bytes(), original)
        self.assertEqual((self.directory / 'input.atlas').read_bytes(), b'original immutable atlas fixture bytes')

    def test_cross_version_resume_continues_and_corruption_or_live_drift_refuse(self):
        def sources(version):
            return dict(job._sources(self.backend), evolution=dict(schema='fake-source', version=version))

        def use(ident, version='original'):
            self.ident, self.directory, self.backend.version = ident, self.jobs_root / ident, version
            self.backend.on_evaluate = None

        def resume(version, **limits):
            self.backend.version = version
            return job.resume(self.jobs_root, self.ident, **limits)['job']

        def saved(*names):
            return {name: (self.directory / name).read_bytes() for name in names}

        def restore(files):
            for name, body in files.items():
                (self.directory / name).write_bytes(body)

        with self.subTest('later builds continue a saved job; its files and each writer are kept'):
            first = self.submit(max_new_outputs=1)['job']
            self.assertNotIn('continued_sources', first)
            self.assertNotIn('continued_sources', self.control('status.json'))
            kept = saved('request.json', 'initial.json', 'output-0000.json')
            second = resume('changed', max_new_outputs=1)
            self.assertEqual((second['state'], second['completed_outputs'], second['continued_sources']),
                             ('partial', 2, sources('changed')))
            third = resume('third')
            self.assertEqual((third['state'], third['continued_sources']), ('completed', sources('third')))
            self.assertEqual(saved(*kept), kept)
            self.assertEqual([self.control(f'output-000{index}.json').get('continued_sources') for index in range(3)],
                             [None, sources('changed'), sources('third')])
            self.assertNotIn('prepared_sources', self.control('prefix.json'))
            answer, code = job.response(['result', '--root', str(self.jobs_root), '--job-id', self.ident,
                                         '--index', '0'], io.BytesIO())
            self.assertEqual((code, answer['continued_sources']), (0, sources('third')))    # the job's latest writer
            self.assertEqual(job.read_output(self.jobs_root, self.ident, 0)['values'], [1., 2., 3.])
            fourth = resume('fourth')           # a complete job: this build writes nothing and is not named
            self.assertEqual((fourth['restored_outputs'], fourth['continued_sources']), (3, sources('third')))

        with self.subTest('first prepared by another build, a stop before the status, and a return to the first build'):
            use('6' * 32)
            self.load.side_effect = PermissionError('temporary input refusal')
            self.assertEqual(self.submit()['job']['phase'], 'submitted')
            self.load.side_effect = lambda path: Path(path).read_bytes()
            request = saved('request.json')

            def stop(elapsed):
                raise CancelledError()
            self.backend.on_evaluate = stop
            prepared = resume('changed')
            self.assertEqual((prepared['state'], prepared['completed_outputs'], prepared['continued_sources']),
                             ('cancelled', 0, sources('changed')))
            self.assertEqual(self.control('prefix.json')['prepared_sources'], sources('changed'))
            self.assertEqual(self.control('initial.json')['source_binding']['version'], 'changed')
            self.assertEqual(saved('request.json'), request)
            self.backend.on_evaluate = None

            def unrecorded():
                # As a worker killed after committing and before recording: a running status without the label.
                stale = dict(self.control('status.json'), state='running')
                stale.pop('continued_sources', None)
                job._control(self.directory / 'status.json', stale)
                return job.status(self.jobs_root, self.ident)['job']
            self.assertEqual(unrecorded()['continued_sources'], sources('changed'))      # by the prefix alone
            resume('changed', max_new_outputs=1)
            self.assertEqual(unrecorded()['continued_sources'], sources('changed'))      # by the last output
            back = resume('original')
            self.assertEqual(back['state'], 'completed')
            self.assertNotIn('continued_sources', back)         # the latest writer is the request's build again
            self.assertEqual([self.control(f'output-000{index}.json').get('continued_sources') for index in range(3)],
                             [sources('changed'), None, None])

        for stopped in ('running', 'interrupted'):      # killed, or interrupted between saving an output and counting it
            with self.subTest('an output saved but not counted is kept and credited to its writer', state=stopped):
                use(('7' if stopped == 'running' else '8') * 32)
                self.submit(max_new_outputs=1)
                stale = dict(self.control('status.json'), state=stopped)
                resume('changed', max_new_outputs=1)
                kept = saved('prefix.json', 'output-0001.json')
                job._control(self.directory / 'status.json', stale)
                seen = job.status(self.jobs_root, self.ident)['job']
                self.assertEqual((seen['state'], seen['completed_outputs'], seen['computed_outputs'],
                                  seen['continued_sources']), ('interrupted', 2, 2, sources('changed')))
                evaluated = len(self.backend.evaluated)
                done = resume('third')
                self.assertEqual((done['state'], done['restored_outputs'], done['computed_outputs'],
                                  done['continued_sources']), ('completed', 2, 1, sources('third')))
                self.assertEqual(self.backend.evaluated[evaluated:], [2.])
                self.assertEqual(saved(*kept), kept)

    def test_failed_or_oversized_output_never_commits_partial_record(self):
        def fail(elapsed):
            if elapsed == 1.:
                raise OSError('PRIVATE_PATH')
        self.backend.on_evaluate = fail
        result = self.submit()['job']
        self.assertEqual(result['state'], 'failed')
        self.assertEqual(result['completed_outputs'], 1)
        self.assertNotIn('PRIVATE_PATH', json.dumps(result))
        self.assertFalse((self.directory / 'output-0001.json').exists())
        self.backend.on_evaluate = None
        with mock.patch.object(self.backend.PreparedEvolution, 'evaluate',
                return_value={'output_id':'a'*64,'payload':'x' * job.MAX_RECORD}):
            result = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual(result['error']['code'], 'OUTPUT_LIMIT')
        self.assertEqual(result['completed_outputs'], 1)
        self.assertFalse((self.directory / 'output-0001.json').exists())

    def test_process_locks_and_per_attempt_cancellation_are_reused(self):
        self.submit()
        with job.jobs._lock(self.jobs_root / 'active.lock'):
            with self.assertRaises(job.jobs.JobError):
                job.resume(self.jobs_root, self.ident)
        state = self.control('status.json')
        state['state'] = 'running'
        job._control(self.directory / 'status.json', state)
        with job.jobs._lock(self.directory / 'worker.lock'):
            answer = job.cancel(self.jobs_root, self.ident)
            self.assertTrue(answer['job']['worker_active'])
            self.assertTrue((self.directory / 'cancel-0001.json').exists())
        self.assertEqual(job.status(self.jobs_root, self.ident)['job']['state'], 'interrupted')
        answer = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual(answer['attempt'], 2)
        self.assertEqual(answer['state'], 'completed')

    def test_preparation_cancellation_and_deadline_do_not_resample_on_resume(self):
        with mock.patch.object(self.backend, 'prepare', side_effect=CancelledError()):
            result = self.submit()['job']
        self.assertEqual(result['state'], 'cancelled')
        self.assertFalse((self.directory / 'initial.json').exists())
        with mock.patch.object(self.backend, 'prepare', side_effect=AssertionError('no resampling')):
            result = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual(result['error']['code'], 'INITIAL_INCOMPLETE')
        self.ident = '6' * 32
        counter = [0.]
        def clock():
            counter[0] += 1.
            return counter[0]
        with mock.patch.object(job, 'time', SimpleNamespace(perf_counter=clock)):
            result = self.submit(max_wall_seconds=.5)['job']
        self.assertEqual(result['error']['code'], 'TIME_LIMIT')
        self.assertEqual(result['computed_outputs'], 0)

    def test_invalid_schedule_request_paths_and_cli_errors_are_bounded(self):
        for schedule in ([1.,2.], [0.,0.], [0.,float('nan')], [0.,True], []):
            with self.subTest(schedule=schedule), self.assertRaises(job.jobs.JobError):
                self.submit(schedule_s=schedule)
        self.assertFalse(self.directory.exists())
        for body in (b'{', b'{"options":{},"options":{}}', b' '*65537):
            record, code = job.response(['submit','--root',str(self.jobs_root),'--job-id',self.ident,
                                        '--file',str(self.source)], io.BytesIO(body))
            self.assertEqual(code, 2)
            self.assertNotIn(str(self.root), json.dumps(record))
        with self.assertRaises((ValueError,OSError)):
            job.submit(self.jobs_root, self.ident, '../unsafe.atlas', options={}, schedule_s=[0.])
        self.assertEqual(self.backend.preparations, 0)
        with mock.patch.object(job, '_load_project', side_effect=PermissionError()):
            self.submit(schedule_s=[0.,11.])
        result = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual(result['state'], 'failed')
        self.assertFalse((self.directory / 'initial.json').exists())


class SubmissionLimitTests(unittest.TestCase):
    """Staged submission, the Windows path budget and the prefix's own read limit (review infra-code-2/3/4)."""

    setUp, submit, control = NewWorldJobTests.setUp, NewWorldJobTests.submit, NewWorldJobTests.control
    MYR = 3.15576e13

    def test_a_transient_loader_failure_can_resume_before_preparation_started(self):
        self.load.side_effect = PermissionError('temporary input refusal')
        answer = self.submit()['job']
        self.assertEqual((answer['state'], answer['phase']), ('failed', 'submitted'))
        self.assertEqual(self.backend.preparations, 0)
        self.load.side_effect = lambda path: Path(path).read_bytes()
        resumed = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual((resumed['state'], resumed['attempt']), ('completed', 2))
        self.assertEqual(self.backend.preparations, 1)

    def test_hard_exit_after_claim_before_prepare_leaves_a_recoverable_first_attempt(self):
        # No exception cleanup: the child exits after its worker claim, while loading the frozen project.
        script = (
            "import os, sys; from pathlib import Path; "
            "sys.path.insert(0, sys.argv[1]); from test_new_world_job import FakeBackend, job; "
            "job._backend = FakeBackend; job._load_project = lambda path: os._exit(91); "
            "job.submit(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]), "
            "options={'cells_across':6}, schedule_s=[0.,1.,2.])"
        )
        child = subprocess.run([sys.executable, '-B', '-c', script, str(Path(__file__).parent),
                                str(self.jobs_root), self.ident, str(self.source)],
                               capture_output=True, text=True, timeout=30)
        self.assertEqual(child.returncode, 91, child.stderr)
        saved = self.control('status.json')
        self.assertEqual((saved['state'], saved['phase']), ('preparing', 'submitted'))
        self.assertFalse((self.directory / 'initial.json').exists())
        current = job.status(self.jobs_root, self.ident)['job']
        self.assertEqual((current['state'], current['worker_active']), ('interrupted', False))
        self.assertEqual(self.control('status.json'), saved)   # inspection does not rewrite the recovery marker
        resumed = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual((resumed['state'], resumed['attempt']), ('completed', 2))
        self.assertEqual(self.backend.preparations, 1)

    def test_preparation_boundary_is_durable_and_never_resamples_after_failure(self):
        def interrupted(*args, **kwargs):
            self.assertNotIn('phase', self.control('status.json'))
            raise KeyboardInterrupt()
        with mock.patch.object(self.backend, 'prepare', side_effect=interrupted) as prepare:
            answer = self.submit()['job']
            self.assertEqual(answer['state'], 'interrupted')
            self.assertNotIn('phase', answer)
            resumed = job.resume(self.jobs_root, self.ident)['job']
            self.assertEqual(resumed['error']['code'], 'INITIAL_INCOMPLETE')
            self.assertEqual(prepare.call_count, 1)

    def test_extreme_integer_schedule_and_wall_limit_refuse_before_publication(self):
        for changed in ({'schedule_s': [0, 10 ** 400]}, {'max_wall_seconds': 10 ** 400}):
            with self.subTest(changed=next(iter(changed))):
                with self.assertRaises(job.jobs.JobError) as raised:
                    self.submit(**changed)
                self.assertEqual(raised.exception.code, 'INVALID_REQUEST')
                body = dict(options={}, schedule_s=[0., 1.], max_wall_seconds=300.)
                body.update(changed)
                answer, code = job.response(['submit', '--root', str(self.jobs_root), '--job-id', self.ident,
                                            '--file', str(self.source)], io.BytesIO(json.dumps(body).encode()))
                self.assertEqual((code, answer['error']['code']), (2, 'INVALID_REQUEST'))
        self.assertEqual(list(self.jobs_root.iterdir()), [])
        self.assertEqual(self.backend.preparations, 0)

    def root_of(self, length):
        """A new jobs root whose absolute path is exactly ``length`` characters."""
        root = self.root / (str(length) + 'q' * (length - len(str(self.root)) - 1 - len(str(length))))
        self.assertEqual(len(str(root)), length)
        root.mkdir()
        return root

    def test_more_than_256_long_float_outputs_stay_readable_and_resumable(self):
        def prepare(saved, options, *, cancel=None, _resolved_options=None):
            initial = dict(schema='fake-initial', max_elapsed_s=1e16, source_binding=self.backend.source_binding(),
                           sampled=[1.], input_sha256=hashlib.sha256(saved).hexdigest(), options=options)
            return dict(initial, initial_id=identity(initial))
        schedule = [0.] + [index * self.MYR / 7 for index in range(1, 257)]
        with mock.patch.object(self.backend, 'prepare', side_effect=prepare):
            answer = self.submit(options={'cells_across': 6, 'max_elapsed_s': 1e16},
                                 schedule_s=schedule, max_new_outputs=200)['job']
        self.assertEqual((answer['state'], answer['completed_outputs']), ('partial', 200))
        prefix = (self.directory / 'prefix.json').read_bytes()
        resumed = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual((resumed['state'], resumed['restored_outputs'], resumed['computed_outputs']),
                         ('completed', 200, 57))
        self.assertEqual((self.directory / 'prefix.json').read_bytes(), prefix)
        for index in (0, 128, 256, -1):
            self.assertEqual(job.read_output(self.jobs_root, self.ident, index)['elapsed_s'], schedule[index])
        with self.assertRaises(job.jobs.JobError):
            job.read_output(self.jobs_root, self.ident, 257)

    def submitted(self, body):
        answer, code = job.response(['submit', '--root', str(self.jobs_root), '--job-id', self.ident,
                                     '--file', str(self.source), '--max-new-outputs', '1'], io.BytesIO(body))
        return answer['error']['code'] if code else answer['job']['state']

    def refusal(self, function, *args, **kwargs):
        with self.assertRaises(job.jobs.JobError) as raised:
            function(*args, **kwargs)
        return raised.exception.code

    @staticmethod
    def memory(available):
        return mock.patch.object(job, '_available_memory_bytes', return_value=available)

    def test_a_large_request_is_refused_before_it_is_decoded_or_copied(self):
        def body(schedule):
            return b'{"options":{},"max_wall_seconds":300,"schedule_s":[' + schedule + b']}'
        hollow = body(b','.join([b'{}'] * 350000))
        times = [index * 9 / 100000 for index in range(100000)]
        large = body(','.join(map(repr, times)).encode())
        self.directory.mkdir()
        (self.directory / 'request.json').write_bytes(hollow)
        with mock.patch.object(job.json, 'loads', side_effect=AssertionError('must not decode')):
            with self.memory(1 << 40):
                self.assertEqual(self.submitted(hollow), 'INVALID_REQUEST')
                self.assertEqual(self.refusal(job._request, self.directory, strict=True), 'INVALID_STATE')
            for available, expected in ((1 << 20, 'MEMORY_LIMIT'), (8 << 20, 'MEMORY_LIMIT'), (None, 'INVALID_REQUEST')):
                with self.subTest(available=available), self.memory(available):
                    self.assertEqual(self.submitted(large), expected)       # 1 MiB stops the read, 8 the decoding
                    self.assertEqual(self.refusal(self.submit, schedule_s=times), expected)
        self.assertEqual([p.name for p in self.directory.iterdir()], ['request.json'])
        (self.directory / 'request.json').unlink()
        self.directory.rmdir()
        # Where free memory isn't known, a request close to the old 64 KiB limit still runs.
        times = [index * 2 / 7001 for index in range(3300)]
        with self.memory(None):
            self.assertEqual(self.submitted(body(','.join(map(repr, times)).encode())), 'partial')
        self.assertTrue(60000 < (self.directory / 'request.json').stat().st_size <= 65536)

    def test_a_file_is_sized_before_it_is_read(self):
        path, reads, real = self.root / 'small.json', [], os.fdopen
        path.write_bytes(b'{}')

        @contextlib.contextmanager
        def opened(*args):
            with real(*args) as stream:
                yield SimpleNamespace(fileno=stream.fileno, read=lambda size: reads.append(size) or stream.read(size))
        with mock.patch.object(job.os, 'fdopen', opened):
            self.assertEqual(job._read(path, job.MAX_REQUEST_BYTES), b'{}')
            with self.assertRaises(MemoryError):
                job._read(path, job.MAX_REQUEST_BYTES, on_size=mock.Mock(side_effect=MemoryError))
        self.assertEqual(reads, [3])

    def test_what_a_request_may_hold_is_the_same_from_every_entrance(self):
        def body(**changed):
            return json.dumps(dict(dict(options={}, schedule_s=[0, 1], max_wall_seconds=300), **changed)).encode()
        for changed in (dict(schedule_s=[0, 1 << 256]), dict(options={'name': 'x' * 65536})):
            with self.subTest(changed=next(iter(changed))), self.memory(1 << 40):
                self.assertEqual(self.submitted(body(**changed)), 'INVALID_REQUEST')
                self.assertEqual(self.refusal(self.submit, **changed), 'INVALID_REQUEST')
        twice = body().replace(b'{"options"', b'{"\\u0073chedule_s": [0], "options"')
        self.assertEqual(json.loads(twice)['schedule_s'], [0, 1])
        self.assertEqual(self.submitted(twice), 'INVALID_REQUEST')
        # 1e2 is saved as 100.0: what is written must still fit what can be read back.
        times = b'0,' + b','.join(b'%de2' % index for index in range(1, 9000))
        with mock.patch.object(job, 'MAX_REQUEST_BYTES', 70000), self.memory(1 << 40):
            self.assertEqual(self.submitted(body().replace(b'0, 1', times)), 'OUTPUT_LIMIT')
        self.assertEqual(list(self.jobs_root.iterdir()), [])

    def test_a_reply_that_does_not_fit_in_memory_is_one_clean_error(self):
        output, encode = io.BytesIO(), job._canonical_json
        with (mock.patch.object(job, '_canonical_json', side_effect=[MemoryError, mock.DEFAULT], wraps=encode),
              mock.patch.object(job, 'response', return_value=(dict(status='ok'), 0)),
              mock.patch.object(job.sys, 'stdout', SimpleNamespace(buffer=output))):
            self.assertEqual(job.main([]), 2)
        self.assertEqual(json.loads(output.getvalue())['error']['code'], 'MEMORY_LIMIT')

    def test_free_memory_is_unknown_when_posix_does_not_say(self):
        with (mock.patch.object(job.os, 'name', 'posix'), mock.patch.object(job, 'open', create=True, side_effect=OSError),
              mock.patch.object(job.os, 'sysconf', create=True, return_value=-1)):
            self.assertIsNone(job._available_memory_bytes())

    def test_outputs_are_counted_past_four_digits(self):
        for index in (9999, 10000):
            (self.root / f'output-{index:04d}.json').touch()
        self.assertEqual(job._output_count(self.root, 9999), 10001)

    def test_a_poll_at_publication_cannot_wedge_a_new_world_job(self):
        # A result/status poll takes worker.lock the moment the job directory appears, however it appears.
        seen, held, release = [], threading.Event(), threading.Event()
        def poll():
            with job.jobs._lock(self.directory / 'worker.lock'):
                try:
                    seen.append(job._request(self.directory)[0]['job_id'] == self.ident)
                except Exception as exc:
                    seen.append(type(exc).__name__)
                held.set()
                release.wait(5)
        def appeared(path):
            if Path(path) == self.directory and not held.is_set():
                poller = threading.Thread(target=poll, daemon=True)
                poller.start()
                self.addCleanup(poller.join, 5)
                self.addCleanup(release.set)         # runs first: never leave the lock held after a failure
                self.assertTrue(held.wait(5))
                threading.Timer(.2, release.set).start()
        mkdir, rename = Path.mkdir, os.rename
        def made(path, *args, **kwargs):
            mkdir(path, *args, **kwargs)
            appeared(path)
        def renamed(source, target, *args, **kwargs):
            rename(source, target, *args, **kwargs)
            appeared(target)
        with mock.patch.object(Path, 'mkdir', made), mock.patch.object(os, 'rename', renamed):
            answer = self.submit()['job']
        self.assertEqual(seen, [True])
        self.assertEqual(answer['state'], 'completed')
        self.assertEqual(job.status(self.jobs_root, self.ident)['job']['state'], 'completed')

    def test_a_cancel_before_the_worker_starts_leaves_a_job_that_resume_starts(self):
        # Verifier findings: a cancel landing between publication and the worker's claim either vanished (lock free)
        # or, when a poll held the lock, stopped the job before preparation and left an ID that could never resume.
        for held_by_poll in (False, True):
            with self.subTest(held_by_poll=held_by_poll):
                self.ident = ('8' if held_by_poll else '7') * 32
                self.directory, seen, rename = self.jobs_root / self.ident, [], os.rename
                before = self.backend.preparations
                def published(source, target, *args, **kwargs):
                    rename(source, target, *args, **kwargs)
                    if Path(target) != self.directory or seen:
                        return
                    seen.append(job.status(self.jobs_root, self.ident)['job'])
                    with contextlib.ExitStack() as poll:
                        if held_by_poll:
                            poll.enter_context(job.jobs._lock(self.directory / 'worker.lock'))
                        seen.append(job.cancel(self.jobs_root, self.ident)['job'])
                with mock.patch.object(os, 'rename', published):
                    answer = self.submit()['job']
                waiting, cancelled = seen
                self.assertEqual((waiting['state'], waiting['phase'], waiting['worker_active']),
                                 ('preparing', 'submitted', False))
                self.assertEqual(cancelled['state'], 'preparing')
                self.assertTrue((self.directory / 'cancel-0001.json').is_file())
                self.assertEqual((answer['state'], answer['error']['code'], answer['phase']),
                                 ('cancelled', 'CANCELLED', 'submitted'))
                self.assertEqual(self.backend.preparations, before)
                self.assertFalse((self.directory / 'initial.json').exists())
                resumed = job.resume(self.jobs_root, self.ident)['job']
                self.assertEqual((resumed['state'], resumed['attempt'], resumed['computed_outputs']), ('completed', 2, 3))
                self.assertNotIn('phase', resumed)
                self.assertEqual(self.backend.preparations, before + 1)

    def test_a_lock_held_past_the_claim_leaves_a_new_world_job_that_resume_starts(self):
        # Verifier finding: the new-world counterpart of the W12 test. A refused first claim left 'interrupted' with
        # nothing prepared, and every resume refused INITIAL_INCOMPLETE.
        holder, rename = contextlib.ExitStack(), os.rename
        self.addCleanup(holder.close)
        def published(source, target, *args, **kwargs):
            rename(source, target, *args, **kwargs)
            if Path(target) == self.directory:
                holder.enter_context(job.jobs._lock(self.directory / 'worker.lock'))
        with mock.patch.object(os, 'rename', published), mock.patch.object(job.jobs.time, 'sleep') as sleep:
            with self.assertRaises(job.jobs.JobError) as raised:
                self.submit()
        self.assertEqual(raised.exception.code, 'RUN_BUSY')
        self.assertEqual(sleep.call_count, job.jobs.CLAIM_RETRIES - 1)
        holder.close()
        self.assertEqual(self.backend.preparations, 0)
        current = job.status(self.jobs_root, self.ident)['job']
        self.assertEqual((current['state'], current['phase'], current['attempt']), ('interrupted', 'submitted', 1))
        self.assertEqual(self.submit()['job']['state'], 'interrupted')      # the same submission, not a second one
        resumed = job.resume(self.jobs_root, self.ident)['job']
        self.assertEqual((resumed['state'], resumed['attempt'], resumed['computed_outputs']), ('completed', 2, 3))
        self.assertEqual(self.backend.preparations, 1)
        self.assertEqual(job.read_output(self.jobs_root, self.ident)['elapsed_s'], 2.)

    def test_path_budget_counts_the_longest_cancellation_temporary(self):
        # '.cancel-1000.json-<32 hex>' is 50 characters; with the separator it sets the 259-unit maximum.
        for extra, refused in ((0, False), (1, True)):
            with self.subTest(refused=refused):
                directory = self.jobs_root / ('d' * (259 - len(str(self.jobs_root)) - 1 - 33 - 51 + extra)) / self.ident
                self.assertEqual(len(str(directory)) + 51, 259 + extra)
                with mock.patch.object(job.os, 'name', 'nt'):
                    if refused:
                        with self.assertRaises(job.jobs.JobError) as raised:
                            job._path_budget(directory)
                        self.assertEqual(raised.exception.code, 'INVALID_PATH')
                    else:
                        job._path_budget(directory)

    @unittest.skipUnless(os.name == 'nt', 'the path budget applies to ordinary Windows paths')
    def test_a_windows_root_too_long_for_job_files_is_refused_before_anything_exists(self):
        root = self.root_of(195)
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                with self.assertRaises(job.jobs.JobError) as raised:
                    job.submit(root, self.ident, self.source, options={}, schedule_s=[0., 1.], max_wall_seconds=300.)
                self.assertEqual(raised.exception.code, 'INVALID_PATH')
        self.assertEqual(list(root.iterdir()), [])
        self.assertEqual(self.backend.preparations, 0)

    @unittest.skipUnless(os.name == 'nt', 'the path budget applies to ordinary Windows paths')
    def test_cancel_works_under_every_admitted_windows_root_length(self):
        ticks = [0.]
        def clock():
            ticks[0] += .11
            return ticks[0]
        for length in (175, 176, 177, 178):
            with self.subTest(length=length):
                root, requested = self.root_of(length), []
                def request_cancel(elapsed, root=root, requested=requested):
                    if elapsed == 1.:
                        try:
                            requested.append(job.cancel(root, self.ident)['job']['worker_active'])
                        except Exception as exc:
                            requested.append(job._safe(exc)['code'])
                self.backend.on_evaluate = request_cancel
                with mock.patch.object(job, 'time', SimpleNamespace(perf_counter=clock)):
                    try:
                        result = job.submit(root, self.ident, self.source, options={}, schedule_s=[0., 1., 2.],
                                            max_wall_seconds=300.)['job']
                    except job.jobs.JobError as exc:
                        # 1 + 32 + 1 + 50 characters below the root: 176 is the first refused length.
                        self.assertEqual((exc.code, length >= 176), ('INVALID_PATH', True))
                        self.assertEqual(list(root.iterdir()), [])
                        continue
                self.assertLess(length, 176)
                self.assertEqual(requested, [True])
                self.assertEqual((result['state'], result['error']['code']), ('cancelled', 'CANCELLED'))
                self.assertTrue((root / self.ident / 'cancel-0001.json').is_file())


if __name__ == '__main__':
    unittest.main()
