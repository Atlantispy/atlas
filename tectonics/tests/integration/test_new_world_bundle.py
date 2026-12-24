"""Synthetic portable lifecycle fixtures; no native physics or world generation.

The native loader/source/backend seams below are deliberately fake. Real native
completed/partial import and resume are covered by the owner's separate run.
"""
from contextlib import contextmanager
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import warnings
import zipfile

TOOLS = Path(__file__).resolve().parents[2] / 'tools'
sys.path.insert(0, str(TOOLS))
import tectonics.tools.run.new_world_bundle as bundle

job = bundle.job


def digest(value):
    return hashlib.sha256(job._encoded(value)).hexdigest()


class NewWorldBundleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.world_path = self.root / 'original.atlas'
        self.write_zip(self.world_path, [('project.json', b'{"synthetic":true}'),
                                        ('arrays.sqlite', b'synthetic database, not native')])
        self.world_bytes = self.world_path.read_bytes()
        self.world = SimpleNamespace(manifest=dict(project_id='1' * 64,
            atlas_id='2' * 64, structure_id='3' * 64, motion_id='4' * 64,
            plan={'plan_id': '5' * 64}, title='Synthetic portable fixture'))
        self.sources = {'adapters': {'synthetic': '6' * 64},
                        'evolution': {'adapters': {'synthetic': '6' * 64},
                                      'native_execution_id': '7' * 64}}
        self.backend = SimpleNamespace(SCHEMA='synthetic-initial.v1', OUTPUT_SCHEMA='synthetic-evolution-output.v1',
            METHOD='synthetic-no-physics', _digest=digest,
            check_initial=mock.Mock(side_effect=self.check_initial),
            prepare=mock.Mock(side_effect=AssertionError('must not sample or generate')),
            PreparedEvolution=mock.Mock(side_effect=AssertionError('must not restore physics owner')))
        self.loader = self.enterContext(mock.patch.object(bundle.projects, 'load_project',
                                                          side_effect=self.load_synthetic))
        self.enterContext(mock.patch.object(job, '_backend', return_value=self.backend))
        self.source_check = self.enterContext(mock.patch.object(job, '_sources',
                                             side_effect=lambda _: copy.deepcopy(self.sources)))
        self.jobs_root = self.root / 'jobs'
        self.jobs_root.mkdir()
        self.ident = 'a' * 32
        self.directory = self.make_job(self.ident, count=1, state='partial')
        self.archive = self.root / 'portable.atlas'

    @staticmethod
    def write_zip(path, entries, compression=zipfile.ZIP_STORED):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)  # Intentional duplicate-member fixture.
            with zipfile.ZipFile(path, 'w', compression=compression) as archive:
                for name, body in entries:
                    archive.writestr(name, body)

    def load_synthetic(self, path):
        self.assertEqual(Path(path).read_bytes(), self.world_bytes)
        return self.world

    def check_initial(self, initial):
        body = {k: v for k, v in initial.items() if k != 'initial_id'}
        if initial['initial_id'] != digest(body):       # as the evolution adapter refuses an altered definition
            raise bundle.ContractError('EVOLUTION_REFUSED', 'Stored initial state identity does not match.')
        # the build that prepared it, which need not be the one reading
        self.assertEqual(set(initial['source_binding']), {'adapters', 'native_execution_id'})

    def owner(self):
        """A stand-in physics owner."""
        fixture = self

        class Owner:
            def __init__(self, initial, *, cancel=None):
                self.initial = initial

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def evaluate(self, elapsed_s):
                native = self.initial['native_input']
                result = dict(schema=fixture.backend.OUTPUT_SCHEMA, method=fixture.backend.METHOD,
                    initial_id=self.initial['initial_id'], project_id=self.initial['project_id'],
                    elapsed_s=elapsed_s, time_s=native['epoch_time_s'] + elapsed_s, values=[0],
                    **{k: native[k] for k in ('frame_id', 'epoch_id', 'datum_id')})
                return dict(result, output_id=digest(result))
        return Owner

    def continue_job(self, jobs_root):
        """Resume with a stand-in owner (no physics): a saved job is continued by the build now loaded."""
        with mock.patch.object(self.backend, 'PreparedEvolution', self.owner()):
            return job.resume(jobs_root, self.ident)['job']

    def initial(self):
        initial = dict(schema=self.backend.SCHEMA, method=self.backend.METHOD, max_elapsed_s=2.,
            source_binding=copy.deepcopy(self.sources['evolution']),
            **{k: self.world.manifest[k] for k in ('project_id', 'atlas_id', 'structure_id', 'motion_id')},
            plan_id=self.world.manifest['plan']['plan_id'],
            native_input=dict(epoch_time_s=10., max_elapsed_s=2., frame_id='synthetic-frame',
                              epoch_id='synthetic-epoch', datum_id='synthetic-datum'),
            support=dict(method='dry-local-Airy-change-v1', elastic_rigidity_nm=0., fill_density_kg_m3=0.))
        return dict(initial, initial_id=digest(initial))

    def make_job(self, ident, *, count, state, error=None, schedule=(0., 1.), legacy=True):
        directory = self.jobs_root / ident
        directory.mkdir()
        (directory / 'input.atlas').write_bytes(self.world_bytes)
        request = dict(schema=job.REQUEST_SCHEMA, producer_id=job.PRODUCER, job_id=ident,
            input=dict(sha256=hashlib.sha256(self.world_bytes).hexdigest(), size_bytes=len(self.world_bytes)),
            options={'synthetic': True}, schedule_s=list(schedule), max_wall_seconds=30.,
            sources=copy.deepcopy(self.sources))
        request_body = job._encoded(request)
        (directory / 'request.json').write_bytes(request_body)
        initial = self.initial()
        initial_body = job._encoded(initial)
        (directory / 'initial.json').write_bytes(initial_body)
        prefix = dict(schema=job.LEGACY_PREFIX_SCHEMA if legacy else job.PREFIX_SCHEMA, job_id=ident,
            request_sha256=hashlib.sha256(request_body).hexdigest(),
            initial_sha256=hashlib.sha256(initial_body).hexdigest(), outputs=[])
        for index in range(count):
            result = dict(schema=self.backend.OUTPUT_SCHEMA, method=self.backend.METHOD,
                initial_id=initial['initial_id'], project_id=initial['project_id'],
                elapsed_s=schedule[index], time_s=10. + schedule[index], values=[index, index + 1],
                **{k: initial['native_input'][k] for k in ('frame_id', 'epoch_id', 'datum_id')})
            result['output_id'] = digest(result)
            result['accounted_workspace_peak_bytes'] = 0
            output = dict(schema=job.OUTPUT_SCHEMA, request_sha256=prefix['request_sha256'],
                initial_sha256=prefix['initial_sha256'], index=index,
                elapsed_s=schedule[index], result=result)
            body = job._encoded(output)
            name = f'output-{index:04d}.json'
            (directory / name).write_bytes(body)
            prefix['outputs'].append(dict(index=index, elapsed_s=schedule[index], file=name,
                size_bytes=len(body), sha256=hashlib.sha256(body).hexdigest(), output_id=result['output_id']))
        if not legacy:
            del prefix['outputs']
        job._control(directory / 'prefix.json', prefix)
        job._control(directory / 'status.json', dict(schema=job.SCHEMA, producer_id=job.PRODUCER,
            job_id=ident, state=state, attempt=7, completed_outputs=count, total_outputs=len(schedule),
            computed_outputs=count, restored_outputs=0, error=error,
            timings=dict(prepare_s=.1, physics_s=.2, store_s=.3, restore_s=.4, elapsed_s=1.)))
        return directory

    def save(self, path=None, **kwargs):
        return bundle.save_bundle(path or self.archive, self.world_path, jobs_root=self.jobs_root,
                                  job_ids=kwargs.pop('job_ids', [self.ident]), **kwargs)

    def entries(self):
        with zipfile.ZipFile(self.archive) as archive:
            return [(entry.filename, archive.read(entry)) for entry in archive.infolist()]

    def rewrite(self, name, changes, *, recalculate=False):
        entries = dict(self.entries())
        changes(entries)
        if recalculate:
            manifest = json.loads(entries['bundle.json'])
            for entry in [manifest['world']] + [e for item in manifest['jobs'] for e in item['files']]:
                entry.update(size_bytes=len(entries[entry['file']]),
                             sha256=hashlib.sha256(entries[entry['file']]).hexdigest())
            manifest.pop('bundle_id')
            manifest['bundle_id'] = hashlib.sha256(job._encoded(manifest, bundle.MAX_MANIFEST)).hexdigest()
            entries['bundle.json'] = job._encoded(manifest, bundle.MAX_MANIFEST)
        path = self.root / name
        self.write_zip(path, list(entries.items()))
        return path

    def assert_refused(self, code, function, *args, **kwargs):
        with self.assertRaises(Exception) as caught:
            function(*args, **kwargs)
        self.assertEqual(getattr(caught.exception, 'code', None), code)

    def test_completed_and_cancelled_roundtrip_preserves_bytes_deduplicates_and_never_runs(self):
        completed = self.make_job('b' * 32, count=2, state='completed')
        cancelled = self.make_job('c' * 32, count=1, state='cancelled',
            error={'code': 'TIME_LIMIT', 'message': job.MESSAGES['TIME_LIMIT']})
        for directory in (completed, cancelled):
            (directory / 'cancel-0007.json').write_bytes(b'not portable process state')
            (directory / 'output-0255.json').write_bytes(b'uncommitted orphan')
            (directory / '.owned.tmp').write_bytes(b'incomplete temporary')
        result = self.save(job_ids=[cancelled.name, completed.name])
        self.assertEqual((result['stored_world_copies'], result['avoided_frozen_world_copies']), (1, 2))
        expected = {'bundle.json', 'world.atlas'}
        for directory, count in ((completed, 2), (cancelled, 1)):
            expected.update(f'jobs/{directory.name}/{name}' for name in
                (*bundle.FIXED, *(f'output-{i:04d}.json' for i in range(count))))
        with zipfile.ZipFile(self.archive) as archive:
            self.assertEqual(set(archive.namelist()), expected)
            self.assertTrue(all(info.compress_type == zipfile.ZIP_STORED for info in archive.infolist()))
            self.assertEqual(archive.read('world.atlas'), self.world_bytes)
        before = self.archive.read_bytes()
        inspected = bundle.inspect_bundle(self.archive)
        target = self.root / 'restored'
        loaded = bundle.load_bundle(self.archive, target)
        self.assertEqual(inspected, loaded)
        self.assertFalse(loaded['generated_on_open'])
        self.assertEqual(loaded['bundle_id'], result['bundle_id'])
        self.assertEqual(self.archive.read_bytes(), before)
        self.assertEqual((target / 'world.atlas').read_bytes(), self.world_bytes)
        self.assertEqual(json.loads((target / 'ready.json').read_bytes()), loaded)
        for source, count in ((completed, 2), (cancelled, 1)):
            restored = target / 'jobs' / source.name
            names = {'input.atlas', *bundle.FIXED, *(f'output-{i:04d}.json' for i in range(count))}
            self.assertEqual({p.name for p in restored.iterdir()}, names)
            for name in names:
                self.assertEqual((restored / name).read_bytes(), (source / name).read_bytes())
        self.assertEqual([item['attempt'] for item in loaded['jobs']], [7, 7])
        self.assertEqual(loaded['jobs'][1]['error']['code'], 'TIME_LIMIT')
        self.backend.prepare.assert_not_called()
        self.backend.PreparedEvolution.assert_not_called()
        self.assertGreater(self.backend.check_initial.call_count, 0)

    def test_prepared_partial_and_empty_prefix_restore_without_status_normalisation(self):
        empty = self.make_job('d' * 32, count=0, state='cancelled',
            error={'code': 'CANCELLED', 'message': job.MESSAGES['CANCELLED']})
        self.save(job_ids=[self.ident, empty.name])
        target = self.root / 'partial-restore'
        result = bundle.load_bundle(self.archive, target)
        self.assertEqual([(x['state'], x['completed_outputs']) for x in result['jobs']],
                         [('partial', 1), ('cancelled', 0)])
        for source in (self.directory, empty):
            for name in bundle.FIXED:
                self.assertEqual((target / 'jobs' / source.name / name).read_bytes(),
                                 (source / name).read_bytes())

    def test_legacy_and_initial_only_bundle_loading_do_not_need_evolution_sources(self):
        with mock.patch.object(job, '_backend', side_effect=AssertionError('no evolution for initial-only')):
            legacy = bundle.inspect_bundle(self.world_path)
            loaded = bundle.load_bundle(self.world_path, self.root / 'legacy')
            self.assertEqual(legacy, loaded)
            self.assertEqual(loaded['kind'], 'initial-only')
            self.assertEqual(loaded['jobs'], [])
            self.assertEqual((self.root / 'legacy' / 'world.atlas').read_bytes(), self.world_bytes)
            bundle.save_bundle(self.archive, self.world_path)
            self.assertEqual(bundle.inspect_bundle(self.archive)['kind'], 'combined')
        self.source_check.assert_not_called()

    def test_existing_file_and_directory_refuse_without_replacing_originals(self):
        self.save()
        original = self.archive.read_bytes()
        self.assert_refused('FILE_EXISTS', self.save)
        self.assertEqual(self.archive.read_bytes(), original)
        target = self.root / 'existing'
        target.mkdir()
        (target / 'keep').write_bytes(b'old world remains')
        self.assert_refused('FILE_EXISTS', bundle.load_bundle, self.archive, target)
        self.assertEqual({p.name for p in target.iterdir()}, {'keep'})
        self.assertEqual((target / 'keep').read_bytes(), b'old world remains')

    def test_malformed_duplicate_traversal_compressed_and_missing_members_refuse(self):
        self.save()
        entries = self.entries()
        cases = {
            'duplicate': (entries + [entries[0]], zipfile.ZIP_STORED),
            'traversal': (entries + [('../escaped', b'never extract')], zipfile.ZIP_STORED),
            'unexpected': (entries + [('extra.json', b'{}')], zipfile.ZIP_STORED),
            'compressed': (entries, zipfile.ZIP_DEFLATED),
            'missing': ([e for e in entries if not e[0].endswith('output-0000.json')], zipfile.ZIP_STORED),
        }
        for name, (members, compression) in cases.items():
            with self.subTest(case=name):
                source = self.root / f'{name}.atlas'
                self.write_zip(source, members, compression)
                destination = self.root / f'{name}-restore'
                self.assert_refused('INVALID_BUNDLE', bundle.load_bundle, source, destination)
                self.assertFalse(destination.exists())
        malformed = self.root / 'malformed.atlas'
        malformed.write_bytes(b'not a zip archive')
        self.assert_refused('BUNDLE_LIMIT', bundle.inspect_bundle, malformed)
        self.assertFalse((self.root / 'escaped').exists())

    def test_outer_zip_parser_failures_are_structured_refusals_without_publication(self):
        self.save()
        original = self.archive.read_bytes()
        central = original.index(b'PK\x01\x02')
        local = original.index(b'PK\x03\x04')
        for kind in ('extract-version', 'utf8-name', 'patched-data', 'strong-encryption'):
            with self.subTest(kind=kind):
                damaged = bytearray(original)
                if kind == 'extract-version':
                    damaged[central + 6:central + 8] = (99).to_bytes(2, 'little')
                    damaged[local + 4:local + 6] = (99).to_bytes(2, 'little')
                else:
                    flag = {'utf8-name': 0x800, 'patched-data': 0x20, 'strong-encryption': 0x40}[kind]
                    for offset in (central + 8, local + 6):
                        flags = int.from_bytes(damaged[offset:offset + 2], 'little') | flag
                        damaged[offset:offset + 2] = flags.to_bytes(2, 'little')
                    if kind == 'utf8-name':
                        damaged[central + 46] = damaged[local + 30] = 0xff
                source, destination = self.root / f'{kind}.atlas', self.root / f'{kind}-loaded'
                source.write_bytes(damaged)
                self.loader.reset_mock()
                self.assert_refused('INVALID_BUNDLE', bundle.inspect_bundle, source)
                self.assert_refused('INVALID_BUNDLE', bundle.load_bundle, source, destination)
                answer, code = bundle.response(['inspect', '--file', str(source)], io.BytesIO())
                self.assertEqual((code, answer['error']['code']), (2, 'INVALID_BUNDLE'))
                self.assertNotIn(str(self.root), answer['error']['message'])
                self.assertFalse(destination.exists())
                self.assertEqual(source.read_bytes(), bytes(damaged))
                self.loader.assert_not_called()

    def test_oversized_control_member_is_refused_before_native_load(self):
        self.save()
        name = f'jobs/{self.ident}/status.json'
        path = self.rewrite('oversized.atlas', lambda entries: entries.__setitem__(name, b'x' * 65537),
                            recalculate=True)
        self.loader.reset_mock()
        self.assert_refused('BUNDLE_LIMIT', bundle.inspect_bundle, path)
        self.loader.assert_not_called()

    def test_archive_integrity_and_scientific_output_identity_are_both_checked(self):
        self.save()
        self.assert_saved_output_integrity_checks()

    def test_inspect_and_result_check_outputs_without_unpacking_them(self):
        ident, staged = 'b' * 32, []
        directory = self.make_job(ident, count=2, state='completed', legacy=False)
        self.save(job_ids=[ident])
        original = bundle.projects._temporary_directory

        @contextmanager
        def recorded(prefix):
            with original(prefix) as folder:
                yield folder
                staged.append({path.name for path in folder.rglob('*') if path.is_file()})
        with mock.patch.object(bundle.projects, '_temporary_directory', recorded):
            inspected = bundle.inspect_bundle(self.archive)
            selected = bundle.read_bundle_output(self.archive, ident, 0)
        self.assertEqual(staged, [{'world.atlas', *bundle.FIXED}] * 2)
        self.assertEqual(selected['result'], json.loads((directory / 'output-0000.json').read_bytes())['result'])
        self.assertEqual(inspected, bundle.load_bundle(self.archive, self.root / 'loaded'))

        # Damage to an output that wasn't asked for, which its scientific identity doesn't cover.
        name = f'jobs/{ident}/output-0001.json'
        body = dict(self.entries())[name]
        changed = body.replace(b'"accounted_workspace_peak_bytes":0', b'"accounted_workspace_peak_bytes":1')
        self.assertNotEqual(changed, body)
        bad_digest = self.rewrite('bad-digest.atlas', lambda entries: entries.update({name: changed}))
        bad_crc = self.root / 'bad-crc.atlas'
        bad_crc.write_bytes(self.archive.read_bytes().replace(body, changed))
        for damaged in (bad_digest, bad_crc):
            self.assert_refused('INVALID_BUNDLE', bundle.inspect_bundle, damaged)
            self.assert_refused('INVALID_BUNDLE', bundle.read_bundle_output, damaged, ident, 0)

    def assert_saved_output_integrity_checks(self):
        name = f'jobs/{self.ident}/output-0000.json'
        def corrupt(entries):
            output = json.loads(entries[name])
            output['result']['values'][0] = 99
            entries[name] = job._encoded(output)
        bad_digest = self.rewrite('bad-digest.atlas', corrupt)
        self.assert_refused('INVALID_BUNDLE', bundle.inspect_bundle, bad_digest)
        def forged_transport(entries):
            corrupt(entries)
            prefix_name = f'jobs/{self.ident}/prefix.json'
            prefix = json.loads(entries[prefix_name])
            prefix['outputs'][0].update(size_bytes=len(entries[name]),
                                       sha256=hashlib.sha256(entries[name]).hexdigest())
            entries[prefix_name] = job._encoded(prefix) + b'\n'
        # Transport hashes alone cannot bless an altered scientific result.
        forged = self.rewrite('forged-output.atlas', forged_transport, recalculate=True)
        self.assert_refused('INVALID_BUNDLE', bundle.inspect_bundle, forged)

    def test_busy_checkpoint_refuses_without_cancellation_or_output(self):
        before = (self.directory / 'status.json').read_bytes()
        with job.jobs._lock(self.directory / 'worker.lock'):
            self.assert_refused('RUN_BUSY', self.save)
        self.assertFalse(self.archive.exists())
        self.assertEqual((self.directory / 'status.json').read_bytes(), before)
        self.assertEqual(list(self.directory.glob('cancel-*.json')), [])

    def test_wrong_world_refuses_and_a_job_from_other_sources_saves_unchanged_and_continuable(self):
        self.save()
        original = self.archive.read_bytes()
        refused_path = self.root / 'refused.atlas'
        frozen = self.directory / 'input.atlas'
        frozen.write_bytes(b'a different frozen world')
        self.assert_refused('BUNDLE_WORLD_MISMATCH', self.save, refused_path)
        frozen.write_bytes(self.world_bytes)
        self.assertFalse(refused_path.exists())
        self.assertEqual(self.archive.read_bytes(), original)
        # A friend on another version passes the world on: same job bytes, and it can be continued there.
        self.sources['adapters']['synthetic'] = 'f' * 64
        self.backend.check_initial.reset_mock()
        passed_on = self.root / 'passed-on.atlas'
        answer = self.save(passed_on)
        saved_job = answer['jobs'][0]
        self.assertEqual((saved_job['continuation_compatible'], saved_job['continuation_refusal']), (True, None))
        self.assertNotIn('continued_sources', saved_job)        # nothing has been written by this build
        self.assertEqual(answer['current_sources'], self.sources)
        self.backend.check_initial.assert_called_once()
        with zipfile.ZipFile(passed_on) as resaved, zipfile.ZipFile(self.archive) as first:
            self.assertEqual(resaved.namelist(), first.namelist())
            self.assertEqual([resaved.read(n) for n in resaved.namelist()], [first.read(n) for n in first.namelist()])
        request, prefix = ((self.directory / name).read_bytes() for name in ('request.json', 'prefix.json'))
        continued = self.continue_job(self.jobs_root)
        self.assertEqual((continued['state'], continued['continued_sources']), ('completed', self.sources))
        self.assertEqual((self.directory / 'request.json').read_bytes(), request)
        # Saved again, the bundle reports the build that wrote its latest output. The old prefix is not rewritten,
        # so it lists one of the two outputs.
        again = self.save(self.root / 'continued.atlas')['jobs'][0]
        self.assertEqual((again['continued_sources'], again['completed_outputs'], len(again['output_ids'])),
                         (self.sources, 2, 2))
        self.assertEqual((self.directory / 'prefix.json').read_bytes(), prefix)
        self.assertEqual(bundle.load_bundle(self.root / 'continued.atlas', self.root / 'continued')['jobs'][0], again)

    def test_a_job_with_more_than_256_outputs_round_trips(self):
        schedule = [index / 128 for index in range(257)]
        self.make_job('b' * 32, count=257, state='completed', schedule=schedule, legacy=False)
        unknown = mock.patch.object(job, '_available_memory_bytes', return_value=None)
        with unknown, mock.patch.object(bundle, 'MAX_MEMBERS', 262):        # one fewer than it needs
            self.assert_refused('BUNDLE_LIMIT', self.save, job_ids=['b' * 32])
        with unknown, mock.patch.object(bundle, 'MAX_MEMBERS', 263):
            saved = self.save(job_ids=['b' * 32])
        self.assertEqual(bundle.inspect_bundle(self.archive)['jobs'], saved['jobs'])
        self.assertEqual((saved['jobs'][0]['completed_outputs'], len(set(saved['jobs'][0]['output_ids']))), (257, 257))
        for index in (0, 128, -1):
            self.assertEqual(bundle.read_bundle_output(self.archive, 'b' * 32, index)['result']['elapsed_s'],
                             schedule[index])
        self.assertEqual(bundle.load_bundle(self.archive, self.root / 'restored')['jobs'], saved['jobs'])

    def test_a_bundle_whose_manifest_is_too_large_is_not_saved(self):
        with (mock.patch.object(job, '_available_memory_bytes', return_value=None),
              mock.patch.object(bundle, 'MAX_MANIFEST', 500)):
            self.assert_refused('OUTPUT_LIMIT', self.save)
        self.assertFalse(self.archive.exists())

    LIMITS = ('MAX_DATA', 'MAX_MANIFEST', 'MAX_ARCHIVE', 'MAX_MEMBERS', 'MAX_DIRECTORY')

    def test_large_format_fields_round_trip_and_fixed_limits_apply_only_when_memory_is_unknown(self):
        schedule = [0, 1., *(index * 2 / 9001 for index in range(4501, 9001)), 2]       # past the fixed 64 KiB
        ident, new_archive = 'b' * 32, bundle._new_archive
        directory = self.make_job(ident, count=1, state='partial', schedule=schedule, legacy=False)
        self.assertGreater((directory / 'request.json').stat().st_size, 65536)

        def large_format(*args):        # what zipfile writes past 4 GiB or 65,535 files, on a small archive
            with mock.patch.object(zipfile, 'ZIP64_LIMIT', 200), mock.patch.object(zipfile, 'ZIP_FILECOUNT_LIMIT', 4):
                return new_archive(*args)
        with (mock.patch.object(job, '_available_memory_bytes', return_value=1 << 40),
              mock.patch.multiple(bundle, _new_archive=large_format, **dict.fromkeys(self.LIMITS, 1))):
            saved = self.save(job_ids=[ident])
            raw = self.archive.read_bytes()
            self.assertIn(b'PK\x06\x06', raw)           # the 64-bit end record
            self.assertEqual(raw[raw.rindex(b'PK\x01\x02'):][20:28], b'\xff' * 8)     # and a 64-bit file size
            target = self.root / 'restored'
            self.assertEqual(bundle.inspect_bundle(self.archive), bundle.load_bundle(self.archive, target))
        self.assertEqual(json.dumps(saved['jobs'][0]['requested_elapsed_s']), json.dumps(schedule))
        for name in (*bundle.FIXED, 'output-0000.json'):
            self.assertEqual((target / 'jobs' / ident / name).read_bytes(), (directory / name).read_bytes())
        self.assertEqual((target / 'world.atlas').read_bytes(), self.world_bytes)

        small, other = self.root / 'small.atlas', self.root / 'other.atlas'
        with mock.patch.object(job, '_available_memory_bytes', return_value=None):
            self.assert_refused('INVALID_PATH', self.save, other, job_ids=[ident])      # the 64 KiB request
            self.assert_refused('BUNDLE_LIMIT', bundle.inspect_bundle, self.archive)
            self.save(small)
            for limit, saving, reading in zip(self.LIMITS,
                    ('BUNDLE_LIMIT', 'OUTPUT_LIMIT', 'BUNDLE_LIMIT', 'BUNDLE_LIMIT', None),
                    ('BUNDLE_LIMIT', 'INVALID_BUNDLE', 'INVALID_PATH', 'BUNDLE_LIMIT', 'BUNDLE_LIMIT')):
                with self.subTest(limit=limit), mock.patch.object(bundle, limit, 1):
                    if saving:
                        self.assert_refused(saving, self.save, other)
                    self.assert_refused(reading, bundle.inspect_bundle, small)
        self.assertFalse(other.exists())

    def test_every_step_checks_the_memory_free_at_that_moment(self):
        target = self.root / 'restored'
        steps = ((self.save, self.archive, 4),          # file list, request, manifest, archive
                 (lambda: bundle.load_bundle(self.archive, target), target, 6))
        #                               directory, manifest's bytes, manifest, request, ready.json, undoing
        def run(function, readings):
            with mock.patch.object(job, '_available_memory_bytes', side_effect=readings) as reading:
                try:
                    function()
                finally:
                    self.assertEqual(list(readings), [])        # every reading was used
        with mock.patch.object(job, 'SMALL_REQUEST', 10):               # makes the fixture's request a large one
            for function, made, count in steps:
                for low in range(count):
                    with self.subTest(made=made.name, low=low):
                        self.assert_refused('MEMORY_LIMIT', run, function, iter([1 << 40] * (low + 1) + [1]))
                        self.assertFalse(made.exists())
                with mock.patch.multiple(bundle, **dict.fromkeys(self.LIMITS, 1)):      # later unknown: no fixed limits
                    run(function, iter([1 << 40] + [None] * count))
                self.assertTrue(made.exists())

    def test_a_false_or_oversized_file_list_is_refused_before_it_is_decoded(self):
        self.save()
        rows = self.root / 'rows.atlas'
        self.write_zip(rows, [(f'{index:x}', b'x') for index in range(200)])
        raw = bytearray(rows.read_bytes())
        raw[-14:-10] = b'\x01\0\x01\0'                 # the end record claims one entry
        rows.write_bytes(raw)
        with mock.patch.object(job, '_available_memory_bytes', return_value=100_000):
            self.assert_refused('MEMORY_LIMIT', bundle.inspect_bundle, rows)

        size, marks = bundle._manifest_bounds(len(self.entries()) - 1)
        padded = self.rewrite('padded.atlas', lambda entries: entries.update(
            {'bundle.json': entries['bundle.json'] + b' ' * size}))
        marked = self.rewrite('marked.atlas', lambda entries: entries.update({'bundle.json': b'[' * (marks + 1)}))
        with (mock.patch.object(json, 'loads') as decode,
              mock.patch.object(zipfile.ZipFile, 'read', autospec=True, side_effect=zipfile.ZipFile.read) as read):
            self.assert_refused('INVALID_BUNDLE', bundle.inspect_bundle, padded)
            read.assert_not_called()
            self.assert_refused('INVALID_BUNDLE', bundle.inspect_bundle, marked)
            read.assert_called_once()
            decode.assert_not_called()

        nested, depth = self.root / 'nested.atlas', 20_000
        body = b'[' * depth + b']' * depth
        with self.assertRaises(RecursionError):
            json.loads(body)
        self.write_zip(nested, [('bundle.json', body), *((f'{index:x}', b'x') for index in range(2000))])
        self.assertGreater(bundle._manifest_bounds(2000)[1], depth)
        self.assert_refused('INVALID_BUNDLE', bundle.inspect_bundle, nested)

    def test_a_reply_that_runs_out_of_memory_prints_one_error(self):
        output, encode = io.BytesIO(), job._canonical_json
        with (mock.patch.object(bundle, 'response', return_value=({}, 0)),
              mock.patch.object(job, '_canonical_json', side_effect=[MemoryError(), mock.DEFAULT], wraps=encode),
              mock.patch.object(bundle.sys, 'stdin', SimpleNamespace(buffer=io.BytesIO())),
              mock.patch.object(bundle.sys, 'stdout', SimpleNamespace(buffer=output))):
            self.assertEqual(bundle.main(['inspect']), 2)
        answer = json.loads(output.getvalue())
        self.assertEqual((output.getvalue().count(b'\n'), answer['schema'], answer['error']['code']),
                         (1, bundle.RESPONSE_SCHEMA, 'MEMORY_LIMIT'))

    def test_a_long_uneven_schedule_runs_saves_and_loads(self):
        # Past both limits this replaced: 150,000 values and a 2 MiB reply. Three outputs are enough.
        schedule = sorted([0, 1, 2, *(index * 2 / 150001 for index in range(1, 150001))])
        ident, exact = 'e' * 32, json.dumps(schedule)

        def command(action, *flags, body=b''):
            output = io.BytesIO()
            with (mock.patch.object(job.sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(body))),
                  mock.patch.object(job.sys, 'stdout', SimpleNamespace(buffer=output))):
                code = job.main([action, '--root', str(self.jobs_root), '--job-id', ident, *flags])
            answer = json.loads(output.getvalue())
            self.assertEqual(code, 0, answer.get('error'))
            return answer, len(output.getvalue())
        with (mock.patch.object(self.backend, 'prepare', side_effect=lambda *_, **__: self.initial()),
              mock.patch.object(self.backend, 'PreparedEvolution', self.owner())):
            answer, size = command('submit', '--file', str(self.world_path), '--max-new-outputs', '2',
                body=json.dumps(dict(options={}, schedule_s=schedule, max_wall_seconds=300.)).encode())
            self.assertGreater(size, 2 << 20)
            self.assertEqual((answer['job']['state'], answer['job']['completed_outputs']), ('partial', 2))
            self.assertEqual(json.dumps(answer['job']['requested_elapsed_s']), exact)       # int stays int
            resumed = command('resume', '--max-new-outputs', '1')[0]['job']
            self.assertEqual((resumed['restored_outputs'], resumed['computed_outputs']), (2, 1))
        self.assertEqual(json.dumps(command('status')[0]['job']['requested_elapsed_s']), exact)
        self.assertEqual(command('result', '--index', '2')[0]['result']['elapsed_s'], schedule[2])
        saved = self.save(job_ids=[ident])
        self.assertEqual(json.dumps(saved['jobs'][0]['requested_elapsed_s']), exact)
        target = self.root / 'restored'
        self.assertEqual(bundle.inspect_bundle(self.archive), bundle.load_bundle(self.archive, target))
        ready = (target / 'ready.json').read_bytes()
        self.assertGreater(len(ready), 2 << 20)
        self.assertEqual(json.dumps(json.loads(ready)['jobs'][0]['requested_elapsed_s']), exact)
        self.assertEqual((target / 'jobs' / ident / 'request.json').read_bytes(),
                         (self.jobs_root / ident / 'request.json').read_bytes())

    def test_a_saved_time_wider_than_256_bits_is_a_damaged_bundle(self):
        path = self.directory / 'request.json'
        saved = path.read_bytes()
        path.write_bytes(saved.replace(b'[0.0,1.0]', b'[0,%d]' % (1 << 256)))
        self.assertNotEqual(path.read_bytes(), saved)
        self.assert_refused('INVALID_STATE', job._request, self.directory, strict=True)
        self.assert_refused('INVALID_BUNDLE', self.save)

    def test_a_bundle_that_does_not_fit_in_memory_is_refused_as_that(self):
        self.save()
        target = self.root / 'restored'

        def refused(available):
            with mock.patch.object(job, '_available_memory_bytes', return_value=available):
                answer, code = bundle.response(['load', '--file', str(self.archive), '--directory', str(target)], None)
            self.assertEqual((code, target.exists()), (2, False))
            return answer['error']['code']
        self.assertEqual(refused(1), 'MEMORY_LIMIT')                    # ready.json
        with mock.patch.object(job, 'SMALL_REQUEST', 10):               # makes the fixture's request a large one
            self.assertEqual((refused(1), refused(None)), ('MEMORY_LIMIT', 'INVALID_BUNDLE'))
            with mock.patch.object(job, 'MAX_REQUEST_MARKS', 1):
                self.assertEqual(refused(1 << 40), 'INVALID_BUNDLE')
        with mock.patch.object(bundle.projects, 'load_project', side_effect=MemoryError):
            self.assertEqual(refused(1 << 40), 'MEMORY_LIMIT')

    def test_historical_jobs_are_viewable_loadable_and_continuable_without_repinning(self):
        self.save()
        original = self.archive.read_bytes()
        self.sources['evolution']['native_execution_id'] = 'f' * 64
        self.backend.check_initial.reset_mock()
        destination = self.root / 'incompatible'
        inspected = bundle.inspect_bundle(self.archive)
        loaded = bundle.load_bundle(self.archive, destination)
        self.assertEqual(inspected, loaded)
        saved_job = loaded['jobs'][0]
        self.assertEqual((saved_job['continuation_compatible'], saved_job['continuation_refusal']), (True, None))
        self.assertNotIn('continued_sources', saved_job)
        self.assertEqual(loaded['current_sources'], self.sources)       # the reading build, once for the bundle
        self.assertEqual((destination / 'world.atlas').read_bytes(), self.world_bytes)
        result = bundle.read_bundle_output(self.archive, self.ident)
        self.assertEqual(result['result'], json.loads((self.directory/'output-0000.json').read_bytes())['result'])
        self.assertFalse(result['generated_on_open'])
        answer, code = bundle.response(['result', '--file', str(self.archive), '--job', self.ident], io.BytesIO())
        self.assertEqual((answer['data'], code), (result, 0))
        for name in bundle.FIXED:
            self.assertEqual((destination/'jobs'/self.ident/name).read_bytes(), (self.directory/name).read_bytes())
        self.backend.check_initial.assert_called()
        self.backend.prepare.assert_not_called()
        self.backend.PreparedEvolution.assert_not_called()
        continued = self.continue_job(destination/'jobs')
        self.assertEqual((continued['state'], continued['continued_sources']), ('completed', self.sources))
        for name in ('request.json', 'initial.json', 'output-0000.json'):
            self.assertEqual((destination/'jobs'/self.ident/name).read_bytes(), (self.directory/name).read_bytes())
        self.assertEqual(json.loads((destination/'jobs'/self.ident/'output-0001.json').read_bytes())['continued_sources'],
                         self.sources)
        self.backend.prepare.assert_not_called()
        self.assertEqual(self.archive.read_bytes(), original)
        # A job that an earlier release refused for its sources keeps that recorded error and still loads.
        self.make_job('d' * 32, count=1, state='failed',
                      error={'code': 'SOURCE_MISMATCH', 'message': job.MESSAGES['SOURCE_MISMATCH']})
        self.assertEqual(self.save(self.root / 'refused-before.atlas', job_ids=['d' * 32])['jobs'][0]['error']['code'],
                         'SOURCE_MISMATCH')

    def test_historical_inspection_keeps_initial_and_output_integrity_checks(self):
        self.save()
        self.sources['evolution']['native_execution_id'] = 'f' * 64
        initial_name = f'jobs/{self.ident}/initial.json'
        prefix_name = f'jobs/{self.ident}/prefix.json'
        output_name = f'jobs/{self.ident}/output-0000.json'
        def initial_change(entries):
            initial = json.loads(entries[initial_name])
            initial['support']['fill_density_kg_m3'] = 1.
            entries[initial_name] = job._encoded(initial)
            prefix = json.loads(entries[prefix_name])
            prefix['initial_sha256'] = hashlib.sha256(entries[initial_name]).hexdigest()
            output = json.loads(entries[output_name])
            output['initial_sha256'] = prefix['initial_sha256']
            entries[output_name] = job._encoded(output)
            prefix['outputs'][0].update(size_bytes=len(entries[output_name]), sha256=hashlib.sha256(entries[output_name]).hexdigest())
            entries[prefix_name] = job._encoded(prefix) + b'\n'
        forged = self.rewrite('historical-forgery.atlas', initial_change, recalculate=True)
        self.assert_refused('INVALID_BUNDLE', bundle.inspect_bundle, forged)
        status_name = f'jobs/{self.ident}/status.json'
        for label, name, change in (
                ('an empty status label', status_name, lambda r: r.__setitem__('continued_sources', None)),
                ('a status label that is not a native record', status_name,
                 lambda r: r.__setitem__('continued_sources', dict(self.sources, evolution={'test': 'other'}))),
                ('an old list longer than the saved outputs', prefix_name,
                 lambda r: r['outputs'].append(dict(r['outputs'][0], index=1))),
                ('an old list with a false index', prefix_name, lambda r: r['outputs'][0].update(index=False)),
                ('an old list with a fractional size', prefix_name,
                 lambda r: r['outputs'][0].update(size_bytes=float(r['outputs'][0]['size_bytes']))),
                ('an old list with another digest', prefix_name, lambda r: r['outputs'][0].update(sha256='0' * 64)),
                ('a preparation label the initial state does not carry', prefix_name,
                 lambda r: r.__setitem__('prepared_sources', dict(self.sources, evolution=dict(
                     self.sources['evolution'], native_execution_id='e' * 64))))):
            def relabel(entries):
                record = json.loads(entries[name])
                change(record)
                entries[name] = job._encoded(record) + b'\n'
            with self.subTest(label=label):
                self.assert_refused('INVALID_BUNDLE', bundle.inspect_bundle,
                                    self.rewrite('relabelled.atlas', relabel, recalculate=True))
        # The same archive/scientific-result checks also run on the foreign-runtime path.
        self.assert_saved_output_integrity_checks()

    def test_symlinked_system_temp_root_works_but_caller_links_still_refuse(self):
        actual = self.root/'actual-temp'
        actual.mkdir()
        alias = self.root/'temp-link'
        try:
            if os.name == 'nt':
                subprocess.run(['cmd', '/c', 'mklink', '/J', str(alias), str(actual)],
                               capture_output=True, check=True)
            else:
                alias.symlink_to(actual, target_is_directory=True)
        except (OSError, subprocess.CalledProcessError) as exc:
            self.skipTest(f'OS cannot create a directory alias: {exc}')
        with mock.patch.object(bundle.projects.tempfile, 'gettempdir', return_value=str(alias)):
            self.save()
            inspected = bundle.inspect_bundle(self.archive)
            self.assertEqual(inspected, bundle.load_bundle(self.archive, self.root/'restored'))
        linked_archive = alias/'linked.atlas'
        (actual/'linked.atlas').write_bytes(self.archive.read_bytes())
        self.assert_refused('UNSAFE_PATH', bundle.inspect_bundle, linked_archive)
        self.assert_refused('UNSAFE_PATH', bundle.load_bundle, self.archive, alias/'restored')

    def test_stale_active_inconsistent_counts_and_incomplete_preparation_refuse(self):
        status_path = self.directory / 'status.json'
        original = json.loads(status_path.read_bytes())
        changes = [('UNSTABLE_JOB', {'state': 'running'}),
                   ('INVALID_BUNDLE', {'completed_outputs': 0}),
                   ('INVALID_BUNDLE', {'state': 'completed'}),
                   ('UNSTABLE_JOB', {'computed_outputs': 0, 'restored_outputs': 0})]
        for code, patch in changes:
            with self.subTest(change=patch):
                job._control(status_path, dict(original, **patch))
                before = status_path.read_bytes()
                self.assert_refused(code, self.save)
                self.assertEqual(status_path.read_bytes(), before)
                self.assertFalse(self.archive.exists())
        job._control(status_path, original)
        (self.directory / 'initial.json').unlink()
        self.assert_refused('INITIAL_INCOMPLETE', self.save)

    def test_publication_failure_cleans_only_new_owned_files(self):
        self.save()
        original_publish = bundle._publish_copy
        target = self.root / 'failed-restore'
        def fail_after_world(source, destination, limit):
            if destination.name == 'request.json':
                raise OSError('synthetic publication failure')
            return original_publish(source, destination, limit)
        with mock.patch.object(bundle, '_publish_copy', side_effect=fail_after_world):
            with self.assertRaises(OSError):
                bundle.load_bundle(self.archive, target)
        self.assertFalse(target.exists())
        self.assertEqual(self.world_path.read_bytes(), self.world_bytes)

    def test_cli_strict_inputs_and_path_free_errors(self):
        answer, code = bundle.response(['save', '--file', str(self.archive), '--world',
            str(self.world_path), '--root', str(self.jobs_root)],
            io.BytesIO(json.dumps({'job_ids': [self.ident]}).encode()))
        self.assertEqual((answer['schema'], answer['status'], code), (bundle.RESPONSE_SCHEMA, 'ok', 0))
        for argv, body in [(['inspect', '--file', str(self.archive), '--file', str(self.archive)], b''),
                           (['save', '--file', str(self.archive), '--world', str(self.world_path)],
                            b'{"job_ids":[],"job_ids":[]}'),
                           (['save', '--file', str(self.archive), '--world', str(self.world_path)],
                            b'x' * 65537), (['unsupported'], b'')]:
            with self.subTest(argv=argv, body_size=len(body)):
                failure, exit_code = bundle.response(argv, io.BytesIO(body))
                self.assertEqual((failure['status'], exit_code), ('error', 2))
                self.assertNotIn(str(self.root), json.dumps(failure))
        with mock.patch.object(bundle.projects, 'load_project',
                side_effect=bundle.ContractError('SOURCE_MISMATCH', 'PRIVATE_PATH')):
            failure, code = bundle.response(['inspect', '--file', str(self.archive)], io.BytesIO())
        self.assertEqual((failure['error']['code'], code), ('SOURCE_MISMATCH', 2))
        self.assertNotIn('PRIVATE_PATH', json.dumps(failure))


if __name__ == '__main__':
    unittest.main()
