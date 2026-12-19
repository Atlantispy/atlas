"""Development tools: parallel runner, impact selector and candidate verifier, on small synthetic trees.

Standard library only; nothing here imports or runs Atlas. The runner tests start a few worker processes of the
current interpreter on a throwaway tests folder.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location('dev_'+name, ROOT/'tools'/(name+'.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = load('run_tests_parallel')
impact = load('test_impact')
candidate = load('verify_candidate')


def git(cwd, *args):
    return subprocess.run(['git', '-c', 'core.autocrlf=false', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                           *args], cwd=str(cwd), check=True, capture_output=True, text=True).stdout


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(textwrap.dedent(text).encode())


class SlowRegistryTests(unittest.TestCase):
    TESTS = ['test_a.Slow.test_1', 'test_a.Slow.test_2', 'test_a.Fast.test_3', 'test_b.Heavy.test_4']

    def test_registered_tests_and_classes_are_omitted(self):
        kept, omitted = runner.quick_filter(self.TESTS, {'test_a.Slow.test_1': 70.0, 'test_b.Heavy': 90.0},
                                            ['test_*.py'])
        self.assertEqual(kept, ['test_a.Slow.test_2', 'test_a.Fast.test_3'])
        self.assertEqual(omitted, ['test_a.Slow.test_1', 'test_b.Heavy.test_4'])

    def test_a_stale_entry_in_scope_refuses_and_out_of_scope_is_ignored(self):
        with self.assertRaisesRegex(ValueError, 'stale.*test_a.Slow.test_gone'):
            runner.quick_filter(self.TESTS, {'test_a.Slow.test_gone': 70.0}, ['test_*.py'])
        kept, omitted = runner.quick_filter(self.TESTS, {'test_z.Other': 70.0}, ['test_a.py', 'test_b.py'])
        self.assertEqual((kept, omitted), (self.TESTS, []))

    def test_the_registry_is_read_from_verify_py_without_importing_it(self):
        with tempfile.TemporaryDirectory() as folder:
            write(Path(folder)/'tectonics'/'verify.py', '''
                raise SystemExit('must not be imported')
                SLOW_TESTS = MappingProxyType({
                    'test_a.Slow': 61.5,
                })
            ''')
            self.assertEqual(runner.load_slow_registry(folder), {'test_a.Slow': 61.5})
            Path(folder, 'slow.json').write_text('{"test_b.Heavy": 99}', encoding='utf-8')
            self.assertEqual(runner.load_slow_registry(folder, Path(folder, 'slow.json')), {'test_b.Heavy': 99.0})

    def test_default_patterns_are_the_trees_full_verification_discovery(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(runner.full_patterns(folder), ('test_*.py', 'check_native_transport.py'))  # fallback
            write(Path(folder)/'tectonics'/'verify.py', '''
                raise SystemExit('must not be imported')
                FULL_PATTERNS = ('test_*.py', 'check_native_transport.py', 'check_extra.py')
            ''')
            self.assertEqual(runner.full_patterns(folder),
                             ('test_*.py', 'check_native_transport.py', 'check_extra.py'))

    def test_a_default_run_includes_every_full_discovery_pattern(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'tree'
            (root/'tectonics'/'src').mkdir(parents=True)
            tests = root/'tectonics'/'tests'
            write(tests/'test_plain.py', 'import unittest\nclass A(unittest.TestCase):\n    def test_a(self):\n        pass\n')
            write(tests/'check_native_transport.py',
                  'import unittest\nclass N(unittest.TestCase):\n    def test_n(self):\n        pass\n')
            proc = subprocess.run([sys.executable, '-B', str(ROOT/'tools'/'run_tests_parallel.py'), '--root', str(root),
                                   '--python', sys.executable, '--run-dir', str(Path(folder)/'run')],
                                  capture_output=True, text=True)
            summary = json.loads((Path(folder)/'run'/'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(proc.returncode, 0, proc.stdout+proc.stderr)
            self.assertEqual(sorted(summary['tests']), ['check_native_transport.N.test_n', 'test_plain.A.test_a'])
            self.assertEqual(summary['patterns'], ['test_*.py', 'check_native_transport.py'])

    def test_workers_run_with_dash_b(self):
        # Process pools under test copy the worker's interpreter flags; the heat pool refuses without -B.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'tree'
            (root/'tectonics'/'src').mkdir(parents=True)
            write(root/'tectonics'/'tests'/'test_flag.py', 'import sys, unittest\nclass A(unittest.TestCase):\n'
                  '    def test_b(self):\n        self.assertTrue(sys.flags.dont_write_bytecode)\n')
            proc = subprocess.run([sys.executable, '-B', str(ROOT/'tools'/'run_tests_parallel.py'), '--root', str(root),
                                   '--python', sys.executable, '--run-dir', str(Path(folder)/'run')],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stdout+proc.stderr)

    def test_quick_defaults_share_one_verify_read_and_overrides_need_none(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'tree'
            (root/'tectonics'/'src').mkdir(parents=True)
            verify = root/'tectonics'/'verify.py'
            write(verify, '''
                raise SystemExit('must not be imported')
                FULL_PATTERNS = ('test_*.py', 'check_extra.py')
                SLOW_TESTS = MappingProxyType({'test_plain.A.test_a': 60})
            ''')
            tests = root/'tectonics'/'tests'
            write(tests/'test_plain.py', 'import unittest\nclass A(unittest.TestCase):\n    def test_a(self): pass\n')
            write(tests/'check_extra.py', 'import unittest\nclass B(unittest.TestCase):\n    def test_b(self): pass\n')
            override = Path(folder)/'slow.json'
            write(override, '{"check_extra.B.test_b": 90}')
            for name, flags, reads, kept, omitted in (
                ('defaults', [], 1, 'check_extra.B.test_b', 'test_plain.A.test_a'),
                ('overrides', ['--pattern', '*.py', '--slow-file', str(override)], 0,
                 'test_plain.A.test_a', 'check_extra.B.test_b'),
            ):
                for option in ('--ci', '--quick'):
                    with self.subTest(name=name, option=option):
                        output = Path(folder)/(name + option)
                        with patch.object(runner, '_read_verify_settings', wraps=runner._read_verify_settings) as read:
                            self.assertEqual(runner.main(['--root', str(root), option, '--workers', '1',
                                                          '--run-dir', str(output), *flags]), 0)
                        self.assertEqual(read.call_count, reads)
                        summary = json.loads((output/'summary.json').read_text(encoding='utf-8'))
                        self.assertTrue(summary['quick'])
                        self.assertEqual(list(summary['tests']), [kept])
                        self.assertEqual(summary['omitted_slow'], [omitted])

    def test_units_are_classes_unless_the_module_has_fixtures(self):
        units = runner.units_of(['m1.A.t1', 'm1.A.t2', 'm1.B.t3', 'm2.C.t4', 'm2.D.t5'], {'m2': True})
        self.assertEqual(units, {'m1.A': ['m1.A.t1', 'm1.A.t2'], 'm1.B': ['m1.B.t3'], 'm2': ['m2.C.t4', 'm2.D.t5']})


class ParallelRunnerTests(unittest.TestCase):
    """End to end on a throwaway tree: parallel and serial agree on every per-test outcome."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        root = Path(cls.folder.name)/'tree'
        (root/'tectonics'/'src').mkdir(parents=True)
        tests = root/'tectonics'/'tests'
        write(tests/'test_one.py', '''
            import os, sys, tempfile, unittest
            from pathlib import Path
            class Mixed(unittest.TestCase):
                def test_pass(self):
                    self.assertEqual(os.environ['OMP_NUM_THREADS'], '1')
                def test_fail(self):
                    self.assertEqual(1, 2)
                @unittest.skip('declared')
                def test_skip(self):
                    pass
                @unittest.expectedFailure
                def test_expected(self):
                    self.assertTrue(False)
                def test_subtests(self):
                    for i in range(3):
                        with self.subTest(i=i):
                            self.assertNotEqual(i, 1)
                            if i == 2:
                                log = Path(sys.stderr.name).read_text(encoding='utf-8')
                                self.assertIn('FAILURE: test_one.Mixed.test_subtests (i=1)', log)
                                self.assertIn('AssertionError: 1 == 1', log)
                def test_subtest_skip(self):
                    for i in range(2):
                        with self.subTest(i=i):
                            if i:
                                self.skipTest('declared')
            class Temp(unittest.TestCase):
                def test_private_temporary_folder(self):
                    self.assertTrue(os.path.basename(tempfile.gettempdir()).startswith('atw'))
        ''')
        write(tests/'test_two.py', '''
            import unittest
            STATE = []
            def setUpModule():
                STATE.append('module')
            class A(unittest.TestCase):
                def test_module_fixture_ran(self):
                    self.assertEqual(STATE, ['module'])
            class B(unittest.TestCase):
                @classmethod
                def setUpClass(cls):
                    raise RuntimeError('class fixture fails')
                def test_never(self):
                    pass
        ''')
        cls.root = root
        cls.runs = Path(cls.folder.name)/'runs'

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def run_tool(self, name, *extra):
        out = self.runs/name
        proc = subprocess.run([sys.executable, '-B', str(ROOT/'tools'/'run_tests_parallel.py'), '--root',
                               str(self.root), '--python', sys.executable, '--run-dir', str(out), '--workers', '3',
                               *extra], capture_output=True, text=True)
        return proc, json.loads((out/'summary.json').read_text(encoding='utf-8'))

    def test_parallel_matches_serial_and_records_every_outcome(self):
        parallel, first = self.run_tool('parallel')
        serial, second = self.run_tool('serial', '--serial')
        self.assertEqual(parallel.returncode, 1)              # one real failure and one fixture error
        self.assertFalse(first['passed'])
        outcomes = {k: v['outcome'] for k, v in first['tests'].items()}
        self.assertEqual(outcomes, {k: v['outcome'] for k, v in second['tests'].items()})
        self.assertEqual(outcomes['test_one.Mixed.test_pass'], 'success')
        self.assertEqual(outcomes['test_one.Mixed.test_fail'], 'failure')
        self.assertEqual(outcomes['test_one.Mixed.test_skip'], 'skipped')
        self.assertEqual(outcomes['test_one.Mixed.test_expected'], 'expected_failure')
        self.assertEqual(outcomes['test_one.Mixed.test_subtests'], 'failure')          # recorded, not lost
        self.assertEqual(outcomes['test_one.Mixed.test_subtests (i=1)'], 'failure')
        self.assertNotIn('test_one.Mixed.test_subtests (i=2)', outcomes)
        self.assertEqual(outcomes['test_one.Mixed.test_subtest_skip'], 'skipped')
        self.assertEqual(outcomes['test_one.Mixed.test_subtest_skip (i=1)'], 'skipped')
        self.assertEqual(outcomes['test_one.Temp.test_private_temporary_folder'], 'success')
        self.assertEqual(outcomes['test_two.A.test_module_fixture_ran'], 'success')
        self.assertIn('error', {outcomes[k] for k in outcomes if 'test_two.B' in k})
        self.assertEqual(sorted(first['units']), ['test_one.Mixed', 'test_one.Temp', 'test_two'])
        self.assertEqual(first['local_bytecode'], [])
        compared = subprocess.run([sys.executable, '-B', str(ROOT/'tools'/'run_tests_parallel.py'), '--compare',
                                   str(self.runs/'parallel'/'summary.json'), str(self.runs/'serial'/'summary.json')],
                                  capture_output=True, text=True)
        self.assertEqual(compared.returncode, 0, compared.stdout)

    def test_qualified_discovery_keeps_the_module_fixture_with_both_classes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'tree'
            (root/'tectonics'/'src').mkdir(parents=True)
            tests = root/'tectonics'/'tests'
            stage = tests/'integration'
            write(tests/'__init__.py', '')
            write(stage/'__init__.py', '')
            original = self.root/'tectonics'/'tests'
            write(stage/'test_one.py', (original/'test_one.py').read_text(encoding='utf-8'))
            write(stage/'test_two.py', (original/'test_two.py').read_text(encoding='utf-8') + r'''

def tearDownModule():
    with open('fixture-teardown.txt', 'a', encoding='utf-8') as stream:
        stream.write('closed\n')
''')
            out = Path(folder)/'run'
            proc = subprocess.run([sys.executable, '-B', str(ROOT/'tools'/'run_tests_parallel.py'), '--root',
                                   str(root), '--python', sys.executable, '--run-dir', str(out), '--workers', '2',
                                   '--only', 'tests.integration.test_one.Mixed.test_pass',
                                   '--only', 'tests.integration.test_two'], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1, proc.stdout+proc.stderr)
            summary = json.loads((out/'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(sorted(summary['units']), ['tests.integration.test_one.Mixed', 'tests.integration.test_two'])
            self.assertEqual(summary['tests']['tests.integration.test_one.Mixed.test_pass']['outcome'], 'success')
            self.assertEqual(summary['tests']['tests.integration.test_two.A.test_module_fixture_ran']['outcome'], 'success')
            self.assertEqual((root/'fixture-teardown.txt').read_text(encoding='utf-8'), 'closed\n')

    def test_local_bytecode_fails_the_run(self):
        pyc = self.root/'tectonics'/'tests'/'__pycache__'/'stale.cpython-312.pyc'
        pyc.parent.mkdir(exist_ok=True)
        pyc.write_bytes(b'')
        try:
            _, summary = self.run_tool('bytecode', '--only', 'test_two.A')
        finally:
            pyc.unlink()
            pyc.parent.rmdir()
        self.assertEqual(summary['counts']['success'], 1)
        self.assertFalse(summary['passed'])
        self.assertEqual(len(summary['local_bytecode']), 1)

    def test_a_cache_inside_the_tree_refuses(self):
        proc = subprocess.run([sys.executable, '-B', str(ROOT/'tools'/'run_tests_parallel.py'), '--root',
                               str(self.root), '--python', sys.executable, '--run-dir', str(self.runs/'refused'),
                               '--pycache', str(self.root/'tectonics'/'src'/'cache')], capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('outside src/tests', proc.stderr)


class SerialGroupTests(unittest.TestCase):
    def test_a_serial_unit_runs_alone_in_a_new_process_after_the_parallel_phase(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'tree'
            (root/'tectonics'/'src').mkdir(parents=True)
            tests = root/'tectonics'/'tests'
            write(tests/'shared_state.py', 'POLLUTED = []\n')
            write(tests/'test_order.py', '''
                import unittest
                import shared_state
                class A(unittest.TestCase):
                    def test_pollutes(self):
                        shared_state.POLLUTED.append(1)
                class B(unittest.TestCase):
                    def test_needs_a_clean_process(self):
                        self.assertEqual(shared_state.POLLUTED, [])
            ''')

            def run(name, *extra):
                proc = subprocess.run([sys.executable, '-B', str(ROOT/'tools'/'run_tests_parallel.py'), '--root',
                                       str(root), '--python', sys.executable, '--workers', '1', '--run-dir',
                                       str(Path(folder)/name), *extra], capture_output=True, text=True)
                summary = json.loads((Path(folder)/name/'summary.json').read_text(encoding='utf-8'))
                return summary['tests']['test_order.B.test_needs_a_clean_process']['outcome']
            self.assertEqual(run('shared'), 'failure')              # one worker: A runs first and pollutes
            # Both in the serial group: A still runs first, but B gets its own new process.
            self.assertEqual(run('serial', '--serial-unit', 'test_order.A', '--serial-unit', 'test_order.B'),
                             'success')


class TracerTests(unittest.TestCase):
    def test_a_fresh_traced_unit_records_execution_imports_and_data_reads(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()/'tree'    # the runner resolves its root; TEMP may be an 8.3 path
            (root/'tectonics'/'src').mkdir(parents=True)
            tests = root/'tectonics'/'tests'
            write(tests/'helper_mod.py', '''
                class K:
                    X = 1
                def used():
                    return 1
                def unused():
                    return 2
            ''')
            write(tests/'data.txt', 'payload\n')
            write(tests/'copied.txt', 'copied\n')
            (root/'listed').mkdir()
            write(tests/'test_traced.py', '''
                import os, shutil, tempfile, unittest
                import helper_mod
                HERE = os.path.dirname(os.path.abspath(__file__))
                class T(unittest.TestCase):
                    def test_a(self):
                        self.assertEqual(helper_mod.used(), 1)
                        with open(os.path.join(HERE, 'data.txt')) as f:
                            self.assertEqual(f.read(), 'payload\\n')
                        shutil.copy2(os.path.join(HERE, 'copied.txt'), tempfile.gettempdir())
                        os.listdir(os.path.join(HERE, '..', '..', 'listed'))
                        import importlib.metadata
                        list(importlib.metadata.distributions())        # lists every sys.path folder, names only
            ''')
            traces = Path(folder)/'traces'
            proc = subprocess.run([sys.executable, '-B', str(ROOT/'tools'/'run_tests_parallel.py'), '--root', str(root),
                                   '--python', sys.executable, '--run-dir', str(Path(folder)/'run'), '--fresh',
                                   '--trace-dir', str(traces)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stdout+proc.stderr)
            trace = json.loads((traces/'test_traced.T.json').read_text(encoding='utf-8'))
            norm = lambda paths: {os.path.normcase(p) for p in paths}
            helper, data = os.path.normcase(str(tests/'helper_mod.py')), os.path.normcase(str(tests/'data.txt'))
            self.assertIn(helper, norm(trace['modules']))                 # imported; class body counts as import
            self.assertIn(helper, norm(trace['executed']))                # used() ran
            functions = {f.split('::')[1] for f in trace['functions'] if os.path.normcase(f.split('::')[0]) == helper}
            self.assertEqual(functions, {'used'})                         # not unused(), not the class body K
            self.assertIn(data, norm(trace['opened']))
            self.assertNotIn(helper, norm(trace['opened']))               # compiling an import is not a data read
            self.assertEqual(trace['spawned'], [])
            self.assertIn(os.path.normcase(str(tests/'copied.txt')), norm(trace['copied']))   # copied in C
            scanned = norm(trace['scanned'])
            self.assertIn(os.path.normcase(str(root/'listed')), scanned)   # an explicit listing
            self.assertNotIn(os.path.normcase(str(tests)), scanned)        # the import system's search is not one


class SkeletonTests(unittest.TestCase):
    BASE = 'X = 1\n@deco\ndef f(a, b=2):\n    """doc"""\n    return a + b\nclass C:\n    k = 3\n    def m(self):\n        return 1\n'

    def test_body_only_changes(self):
        for new in (self.BASE.replace('return a + b', 'return a - b'),
                    self.BASE.replace('        return 1', '        x = 2\n        return x'),
                    self.BASE.replace('def m(self):\n', 'def m(self):\n\n')):
            with self.subTest(new=new):
                self.assertEqual(impact.change_kind(self.BASE.encode(), new.encode()), 'body')

    def test_structural_changes(self):
        for new in (self.BASE.replace('X = 1', 'X = 2'), self.BASE.replace('b=2', 'b=3'),
                    self.BASE.replace('@deco\n', ''), self.BASE.replace('    k = 3', '    k = 4'),
                    self.BASE.replace('"""doc"""', '"""other"""'),            # __doc__ is visible without a call
                    self.BASE.replace('return a + b', 'yield a + b'),          # now a generator function
                    self.BASE + 'def g():\n    pass\n', 'syntax error (\n'):
            with self.subTest(new=new):
                self.assertEqual(impact.change_kind(self.BASE.encode(), new.encode()), 'structural')

    def test_a_body_edit_that_parses_but_does_not_compile_is_caught(self):
        good = b'def f(x):\n    for i in x:\n        pass\n'
        bad = b'def f(x):\n    break\n'                 # parses; the compiler refuses 'break' outside a loop
        warns = b'def f(x):\n    return "\\d"\n'        # an invalid escape: a SyntaxWarning, an error here
        self.assertEqual(impact.change_kind(good, bad), 'body')
        self.assertEqual(impact.compiles(sys.executable, [('a.py', good), ('b.py', bad), ('c.py', warns)]),
                         [True, False, False])

    def test_code_observers_are_found_by_outermost_function(self):
        with tempfile.TemporaryDirectory() as folder:
            write(Path(folder)/'m.py', """
                import marshal
                def plain():
                    return 1
                def digest(f):
                    return marshal.dumps(f.__code__)
                class C:
                    def method(self):
                        def inner(g):
                            return g.__code__.co_consts
                        return inner
                    def other(self):
                        return 2
                if True:
                    def guarded(f):
                        return inspect.getsource(f)
                try:
                    pass
                except getattr(E, '__code__'):
                    pass
            """)
            write(Path(folder)/'n.py', 'X = [f.__code__ for f in ()]\ndef plain():\n    return 1\n')
            write(Path(folder)/'aliased.py', """
                import marshal as mm
                from inspect import getsource as gs
                import importlib
                def by_alias(code):
                    return mm.dumps(code)
                def by_imported_name(f):
                    return gs(f)
                def by_string(f):
                    return getattr(f, '__code__')
                def by_dynamic_import():
                    return importlib.import_module('dis')
                def by_frame():
                    return sys._getframe().f_lineno
                def by_inspect_stack():
                    return inspect.stack()
                def numpy_stack_is_not_introspection(np, x):
                    return np.stack(x)
                def plain():
                    return 1
            """)
            write(Path(folder)/'kern.py', 'import numba\ndef k():\n    return 1\n')
            write(Path(folder)/'broken.py', 'def (:\n')
            blobs = {'m.py': '', 'n.py': '', 'aliased.py': '', 'kern.py': '', 'broken.py': ''}
            self.assertEqual(impact._code_observers(folder, blobs), {
                'm.py': ['<module>', 'C.method', 'digest', 'guarded'],   # '<module>': the except clause
                'n.py': ['<module>'], 'broken.py': ['<module>'],          # unparsable: charged whole
                'aliased.py': ['by_alias', 'by_dynamic_import', 'by_frame', 'by_imported_name', 'by_inspect_stack',
                               'by_string']})
            self.assertEqual(impact._numba_files(folder, blobs), ['broken.py', 'kern.py'])


class ImpactSelectionTests(unittest.TestCase):
    """Selection rules on a small committed tree and a hand-written map (suite folder tectonics/tests)."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        root = self.root = Path(self.folder.name)
        write(root/'pkg'/'a.py', 'def f():\n    return 1\nCONST = 1\n')
        write(root/'pkg'/'b.py', 'def g():\n    return 2\n')
        write(root/'pkg'/'kern.py', 'from numba import njit\n@njit\ndef k():\n    return 3\n')
        write(root/'tectonics'/'tests'/'test_x.py', 'def test():\n    pass\n')
        write(root/'tests'/'test_root.py', 'def test():\n    pass\n')
        write(root/'tools'/'helper.py', 'def h():\n    return 1\n')
        write(root/'data'/'case.json', '{}\n')
        write(root/'data'/'unused.json', '{}\n')
        write(root/'listed'/'sized.json', '{}\n')
        write(root/'.gitattributes', '*.json text eol=lf\n')
        git(root, 'init', '-q')
        git(root, 'add', '-A')
        git(root, 'commit', '-q', '-m', 'base')
        self.base = git(root, 'rev-parse', 'HEAD').strip()
        unit = dict(tests=['t'], complete=True, skipped=False, executed=[], modules=['pkg/a.py', 'pkg/b.py'],
                    opened=[], identity_reads=[], scanned=[], spawned=False, numba=False, observes_code=False)
        self.map = dict(schema=impact.SCHEMA, commit=self.base, files=impact.tracked_blobs(root),
                        numba_files=impact._numba_files(root, impact.tracked_blobs(root)), units={
                            'test_x.Runs_a': dict(unit, executed=['pkg/a.py']),
                            'test_x.Imports_only': dict(unit),
                            'test_x.Opens_case': dict(unit, opened=['data/case.json']),
                            'test_x.Native': dict(unit, numba=True),
                            'test_x.Observes': dict(unit, modules=['pkg/a.py'], observes_code=True),
                            'test_x.Lists': dict(unit, modules=[], scanned=['listed', 'pkg']),
                            'test_y.Spawns': dict(unit, modules=[], spawned=True),
                            'test_y.Failed': dict(unit, modules=[], complete=False),
                            'test_y.Skips': dict(unit, modules=[], skipped=True),
                        })
        self.always = ['test_y.Failed', 'test_y.Skips', 'test_y.Spawns']

    def tearDown(self):
        self.folder.cleanup()

    def select(self, base, head=None, files=None, the_map=None):
        return impact.select(the_map or self.map, self.root, base, head, files, python=sys.executable)

    def change(self, path, text):
        git(self.root, 'reset', '-q', '--hard', self.base)                         # one change at a time
        write(self.root/path, text)
        git(self.root, 'add', '-A')
        git(self.root, 'commit', '-q', '-m', 'change')
        return self.select(self.base, git(self.root, 'rev-parse', 'HEAD').strip())

    def test_a_body_change_selects_executors_observers_folder_listers_and_the_always_selected(self):
        result = self.change('pkg/a.py', 'def f():\n    return 5\nCONST = 1\n')
        self.assertFalse(result['all'])
        self.assertEqual(result['reasons']['pkg/a.py']['kind'], 'body')
        self.assertEqual(result['units'], ['test_x.Lists', 'test_x.Observes', 'test_x.Runs_a'] + self.always)
        self.assertEqual(result['modules'], [])

    def test_a_nested_packaged_suite_names_modules_as_the_runner_does(self):
        """Units named tests.<folder>.<module>.<Class>: a changed test file and a structural hit give that module."""
        nested = 'tectonics/tests/sub/test_n.py'
        write(self.root/nested, 'def test():\n    pass\n')
        git(self.root, 'add', '-A')
        git(self.root, 'commit', '-q', '-m', 'nested')
        self.base = git(self.root, 'rev-parse', 'HEAD').strip()
        unit = dict(self.map['units']['test_x.Imports_only'])
        the_map = dict(self.map, commit=self.base, files=impact.tracked_blobs(self.root),
                       units={'tests.sub.test_n.A': dict(unit), 'tests.sub.test_n.B': dict(unit, modules=[])})
        write(self.root/nested, 'def test():\n    return 1\n')
        result = self.select(None, files=[nested], the_map=the_map)
        self.assertEqual((result['modules'], result['outside_scope']), (['tests.sub.test_n'], []))
        write(self.root/'pkg'/'a.py', 'def f():\n    return 1\nCONST = 2\n')              # structural: module level
        result = self.select(None, files=['pkg/a.py'], the_map=the_map)
        self.assertEqual((result['units'], result['modules']), (['tests.sub.test_n.A'], ['tests.sub.test_n']))
        self.assertEqual(impact.summarise(the_map, result)['selected_units'], 2)          # the whole module: A and B

    def test_a_body_change_that_does_not_compile_counts_as_structural(self):
        result = self.change('pkg/a.py', 'def f():\n    break\nCONST = 1\n')
        self.assertEqual(result['reasons']['pkg/a.py']['kind'], 'structural')
        self.assertIn('test_x.Imports_only', result['units'])

    def test_a_structural_change_selects_the_importers_and_their_whole_modules(self):
        result = self.change('pkg/a.py', 'def f():\n    return 1\nCONST = 2\n')
        self.assertEqual(result['units'], ['test_x.Imports_only', 'test_x.Lists', 'test_x.Native',
                                           'test_x.Observes', 'test_x.Opens_case', 'test_x.Runs_a'] + self.always)
        self.assertEqual(result['modules'], ['test_x'])

    def test_a_numba_file_change_selects_every_compiling_unit(self):
        result = self.change('pkg/kern.py', 'from numba import njit\n@njit\ndef k():\n    return 4\n')
        self.assertIn('test_x.Native', result['units'])
        self.assertNotIn('test_x.Runs_a', result['units'])

    def test_data_files(self):
        self.assertEqual(self.change('data/case.json', '{"a": 1}\n')['units'], ['test_x.Opens_case'] + self.always)
        self.assertEqual(self.change('listed/sized.json', '{"a": 12}\n')['units'], ['test_x.Lists'] + self.always)
        self.assertTrue(self.change('data/unused.json', '{"a": 1}\n')['all'])

    def test_git_attributes_select_everything(self):
        self.assertTrue(self.change('.gitattributes', '*.json text eol=crlf\n')['all'])

    def test_added_deleted_renamed_and_unknown_files_select_everything(self):
        self.assertTrue(self.change('pkg/new.py', 'x = 1\n')['all'])
        os.remove(self.root/'pkg'/'b.py')
        git(self.root, 'add', '-A')
        git(self.root, 'commit', '-q', '-m', 'delete')
        self.assertTrue(self.select(self.base, 'HEAD')['all'])

    def test_test_files_inside_and_outside_the_recorded_suite(self):
        result = self.change('tectonics/tests/test_x.py', 'def test():\n    assert True\n')
        self.assertIn('test_x', result['modules'])
        result = self.change('tests/test_root.py', 'def test():\n    assert True\n')
        self.assertEqual(result['outside_scope'], ['tests/test_root.py'])
        result = self.change('tools/helper.py', 'def h():\n    return 2\n')
        self.assertEqual(result['untouched'], ['tools/helper.py'])

    def test_a_map_from_another_tree_counts_the_difference_as_changed(self):
        stale = dict(self.map, files=dict(self.map['files'], **{'pkg/b.py': '0'*40}))
        result = self.select(self.base, self.base, the_map=stale)
        self.assertEqual(result['reasons']['pkg/b.py']['kind'], 'structural')
        self.assertIn('test_x.Imports_only', result['units'])
        missing = dict(self.map, files={k: v for k, v in self.map['files'].items() if k != 'pkg/b.py'})
        self.assertTrue(self.select(self.base, self.base, the_map=missing)['all'])

    def test_files_mode_compares_the_map_with_the_root_head(self):
        # The root's HEAD moved past the map's commit (b.py changed); the listed working-tree change is to a.py only.
        write(self.root/'pkg'/'b.py', 'def g():\n    return 3\n')
        git(self.root, 'commit', '-q', '-am', 'drift')
        write(self.root/'pkg'/'a.py', 'def f():\n    return 5\nCONST = 1\n')
        result = self.select(None, files=['pkg/a.py'])
        self.assertEqual(result['reasons']['pkg/b.py']['kind'], 'structural')
        self.assertIn('test_x.Imports_only', result['units'])
        write(self.root/'pkg'/'new.py', 'x = 1\n')
        self.assertTrue(self.select(None, files=['pkg/new.py'])['all'])           # untracked: added
        os.remove(self.root/'pkg'/'b.py')
        self.assertTrue(self.select(None, files=['pkg/b.py'])['all'])             # deleted

    def test_a_different_interpreter_or_environment_selects_everything(self):
        recorded = dict(self.map, fingerprint=impact.fingerprint(sys.executable, self.root))
        self.assertFalse(self.select(self.base, self.base, the_map=recorded)['all'])
        other = dict(recorded, fingerprint=dict(recorded['fingerprint'], version='another'))
        self.assertTrue(self.select(self.base, self.base, the_map=other)['all'])
        with self.assertRaises(ValueError):
            impact.select(recorded, self.root, self.base, self.base)              # no interpreter given

    def test_inherited_pythonpath_changes_imports_and_selects_everything(self):
        first, second = self.root/'env_a', self.root/'env_b'
        for folder, value in ((first, 1), (second, 2)):
            write(folder/'external_probe.py', 'VALUE = %d\n' % value)
        observed, fingerprints = [], []
        for folder in (first, second):
            with patch.dict(os.environ, {'PYTHONPATH': str(folder)}):
                fingerprints.append(impact.fingerprint(sys.executable, self.root))
                args = SimpleNamespace(root=self.root, src=self.root/'tectonics'/'src',
                                       pycache=self.root/'external-cache')
                proc = subprocess.run([sys.executable, '-B', '-c', 'import external_probe; print(external_probe.VALUE)'],
                                      env=runner._child_env(args, self.root), capture_output=True, text=True, check=True)
                observed.append(proc.stdout.strip())
        self.assertEqual(observed, ['1', '2'])
        self.assertNotEqual(fingerprints[0], fingerprints[1])
        with patch.dict(os.environ, {'PYTHONPATH': str(second)}):
            recorded = dict(self.map, fingerprint=fingerprints[0])
            self.assertTrue(self.select(self.base, self.base, the_map=recorded)['all'])


class ImpactRecordTests(unittest.TestCase):
    def test_a_traced_run_keeps_original_provenance_and_refuses_relabelling(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'tree'
            (root/'tectonics'/'src').mkdir(parents=True)
            test = root/'tectonics'/'tests'/'test_tiny.py'
            write(test, 'import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 1)\n')
            git(root, 'init', '-q')
            git(root, 'add', '-A')
            git(root, 'commit', '-q', '-m', 'fixture')
            args = SimpleNamespace(root=str(root), python=sys.executable, map=str(Path(folder)/'map.json'),
                                   from_run=None, run_dir=str(Path(folder)/'record'), workers=1, durations=None,
                                   exclude=None)
            self.assertEqual(impact.record(args), 0)
            original = json.loads(Path(args.map).read_text())
            self.assertEqual(set(original['provenance']), {'start'})
            self.assertEqual(original['provenance']['start']['source']['commit'], original['commit'])
            args.from_run = args.run_dir
            self.assertEqual(impact.record(args), 0)
            rebuilt = json.loads(Path(args.map).read_text())
            self.assertEqual(rebuilt['provenance'], original['provenance'])
            self.assertEqual(rebuilt['fingerprint'], original['fingerprint'])
            prior_pythonpath = os.environ.get('PYTHONPATH')
            try:
                os.environ['PYTHONPATH'] = str(Path(folder)/'different-import-path')
                with self.assertRaisesRegex(ValueError, 'runtime, environment'):
                    impact.record(args)
            finally:
                if prior_pythonpath is None:
                    os.environ.pop('PYTHONPATH', None)
                else:
                    os.environ['PYTHONPATH'] = prior_pythonpath
            summary_path = Path(args.run_dir)/'run'/'summary.json'
            summary = json.loads(summary_path.read_text())
            start = summary['provenance']['start']
            legacy = dict(before=start, after=start, unchanged=True)
            summary_path.write_text(json.dumps(dict(summary, provenance=legacy)))
            self.assertEqual(impact.record(args), 0)
            self.assertEqual(json.loads(Path(args.map).read_text())['provenance'], legacy)
            for provenance in (None, dict(legacy, unchanged=False), dict(legacy, after={})):
                summary_path.write_text(json.dumps(dict(summary, provenance=provenance)))
                with self.assertRaisesRegex(ValueError, 'source provenance'):
                    impact.record(args)
            summary_path.write_text(json.dumps(summary))
            write(test, test.read_text().replace('assertEqual(1, 1)', 'assertEqual(2, 2)'))
            git(root, 'commit', '-q', '-am', 'changed fixture')
            with self.assertRaisesRegex(ValueError, 'source provenance'):
                impact.record(args)
            self.assertEqual(json.loads(Path(args.map).read_text())['commit'], original['commit'])

    def test_an_excluded_unit_is_not_run_has_no_row_and_is_always_selected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'tree'
            (root/'tectonics'/'src').mkdir(parents=True)
            write(root/'tectonics'/'tests'/'test_tiny.py',
                  'import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n'
                  'class Slow(unittest.TestCase):\n    def test_never(self):\n        raise SystemExit(9)\n')
            git(root, 'init', '-q')
            git(root, 'add', '-A')
            git(root, 'commit', '-q', '-m', 'fixture')
            args = SimpleNamespace(root=str(root), python=sys.executable, map=str(Path(folder)/'map.json'),
                                   from_run=None, run_dir=str(Path(folder)/'record'), workers=1, durations=None,
                                   exclude=['test_tiny.Slow'])
            self.assertEqual(impact.record(args), 0)
            the_map = json.loads(Path(args.map).read_text())
            self.assertEqual(the_map['recorded_with']['excluded'], ['test_tiny.Slow.test_never'])
            self.assertEqual(the_map['recorded_with']['tests_selected'], 1)
            self.assertEqual(the_map['units']['test_tiny.Slow'], dict(tests=['test_tiny.Slow.test_never'],
                                                                      skipped=False, complete=False))
            self.assertTrue(the_map['units']['test_tiny.T']['complete'])
            self.assertIn('test_tiny.Slow', impact.select(the_map, root, None, files=[], python=sys.executable)['always'])

    def test_one_excluded_test_leaves_its_unit_incomplete(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'tree'
            (root/'tectonics'/'src').mkdir(parents=True)
            write(root/'tectonics'/'tests'/'test_tiny.py',
                  'import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n'
                  '    def test_other(self):\n        pass\n')
            git(root, 'init', '-q')
            git(root, 'add', '-A')
            git(root, 'commit', '-q', '-m', 'fixture')
            args = SimpleNamespace(root=str(root), python=sys.executable, map=str(Path(folder)/'map.json'),
                                   from_run=None, run_dir=str(Path(folder)/'record'), workers=1, durations=None,
                                   exclude=['test_tiny.T.test_ok'])
            self.assertEqual(impact.record(args), 0)
            the_map = json.loads(Path(args.map).read_text())
            self.assertEqual(the_map['recorded_with']['excluded'], ['test_tiny.T.test_ok'])
            self.assertFalse(the_map['units']['test_tiny.T']['complete'])
            self.assertIn('test_tiny.T', impact.select(the_map, root, None, files=[], python=sys.executable)['always'])

    def test_an_exclusion_that_matches_nothing_is_refused_at_the_start(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'tree'
            (root/'tectonics'/'src').mkdir(parents=True)
            write(root/'tectonics'/'tests'/'test_tiny.py',
                  'import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        raise SystemExit(9)\n')
            proc = subprocess.run([sys.executable, '-B', str(ROOT/'tools'/'run_tests_parallel.py'), '--root', str(root),
                                   '--python', sys.executable, '--run-dir', str(Path(folder)/'run'),
                                   '--exclude', 'test_tiny.Typo'], capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn('--exclude matches no test: test_tiny.Typo', proc.stdout+proc.stderr)
            self.assertFalse((Path(folder)/'run'/'results.jsonl').exists())


class CandidateVerifierTests(unittest.TestCase):
    def scheduling_fixture(self, folder):
        """Real guard and runner; disposable leaves expose their execution roots."""
        root = Path(folder)/'repo'
        write(root/'.gitattributes', '*.txt text eol=lf\ntectonics/binding.txt text eol=crlf\n')
        write(root/'value.txt', 'one\n')
        write(root/'tectonics'/'binding.txt', 'normalised\n')
        guard = root/'tools'/'check_before_commit.py'
        guard.parent.mkdir(parents=True, exist_ok=True)
        guard.write_bytes((ROOT/'tools'/'check_before_commit.py').read_bytes())
        marker = '''
            import json
            import os
            from pathlib import Path
            import sys

            def record(kind, **extra):
                with open(os.environ['ATLAS_TEST_MARKERS'], 'a', encoding='utf-8') as stream:
                    stream.write(json.dumps(dict(kind=kind, cwd=str(Path.cwd()),
                                                 source=str(Path(__file__).resolve()),
                                                 python=sys.executable, **extra)) + '\\n')
        '''
        write(root/'tectonics'/'src'/'scheduling_probe.py', marker)
        write(root/'shared'/'src'/'scheduling_shared.py', '')
        for name in ('check_public_paths',):
            write(root/'tools'/(name+'.py'), textwrap.dedent(marker) + f'\nrecord({name!r})\n')
        for name in ('test_public_paths',):
            write(root/'tests'/(name+'.py'), textwrap.dedent(marker) + f'''
import unittest
record('static_import', module={name!r})
class StaticLeaf(unittest.TestCase):
    def test_pass(self):
        record('static_test', module={name!r})
        self.assertNotEqual(os.environ.get('ATLAS_TEST_STATIC_FAIL'), {name!r})
''')
        write(root/'tests'/'test_remaining.py', textwrap.dedent(marker) + '''
import unittest
record('remaining_import')
if os.environ.get('ATLAS_TEST_ROOT_MODE') == 'import-error':
    raise ImportError('remaining module import sentinel')
class RemainingLeaf(unittest.TestCase):
    def test_remaining(self):
        record('remaining_test')
        self.assertNotEqual(os.environ.get('ATLAS_TEST_ROOT_MODE'), 'failure')
''')
        tests = root/'tectonics'/'tests'
        integration = tests/'integration'
        write(tests/'__init__.py', '')
        write(integration/'__init__.py', '')
        write(integration/'test_digest_line_endings.py', '''
            import os
            from pathlib import Path
            import unittest
            import scheduling_probe
            class DigestLeaf(unittest.TestCase):
                def test_binding_is_available(self):
                    data = (Path.cwd()/'tectonics'/'binding.txt').read_bytes()
                    scheduling_probe.record('evidence', binding=data.hex())
                    self.assertEqual(data.splitlines(), [b'normalised'])
                    self.assertEqual(int(os.environ.get('ATLAS_TEST_EVIDENCE_EXIT', '0')), 0)
        ''')
        write(integration/'test_i01_fixture.py', '''
            import os
            from pathlib import Path
            import unittest
            import scheduling_probe
            import scheduling_shared
            class NumericalLeaf(unittest.TestCase):
                def test_records_its_real_execution_context(self):
                    scheduling_probe.record('numerical', pythonpath=os.environ.get('PYTHONPATH'),
                                            imported=str(Path(scheduling_probe.__file__).resolve()),
                                            shared=str(Path(scheduling_shared.__file__).resolve()))
        ''')
        git(root, 'init', '-q')
        git(root, 'add', '-A')
        git(root, 'commit', '-q', '-m', 'fixture')
        base = git(root, 'rev-parse', 'HEAD').strip()
        write(root/'value.txt', 'two\n')
        patch_path = Path(folder)/'candidate.patch'
        patch_path.write_bytes(subprocess.run(['git', '-c', 'core.autocrlf=false', 'diff'], cwd=root,
                                             capture_output=True, check=True).stdout)
        git(root, 'reset', '-q', '--hard', base)
        return root, base, patch_path

    def run_scheduling_fixture(self, folder, fixture, name, *extra, evidence_exit=0, patch_path=None):
        root, base, original_patch = fixture
        work, markers = Path(folder)/name, Path(folder)/(name+'.jsonl')
        with patch.dict(os.environ, {'ATLAS_TEST_MARKERS': str(markers),
                                     'ATLAS_TEST_EVIDENCE_EXIT': str(evidence_exit), 'PYTHONPATH': ''}):
            code = candidate.main(['--repo', str(root), '--base', base, '--combined',
                                   str(patch_path or original_patch), '--python', sys.executable,
                                   '--workers', '1', '--work', str(work), *extra])
        summary = json.loads((work/'summary.json').read_text(encoding='utf-8'))
        records = [json.loads(line) for line in markers.read_text(encoding='utf-8').splitlines()] \
            if markers.exists() else []
        return code, summary, records

    def impact_scheduling_map(self, folder, fixture):
        root, base, _ = fixture
        path = Path(folder)/'impact-map.json'
        path.write_text(json.dumps(dict(schema=impact.SCHEMA, commit=base,
                                        files=impact.tracked_blobs(root), numba_files=[], units={})), encoding='utf-8')
        return path

    def test_impact_root_tests_reuse_successful_statics_and_skip_static_runs_them_in_full(self):
        with tempfile.TemporaryDirectory() as folder:
            fixture = self.scheduling_fixture(folder)
            impact_map = self.impact_scheduling_map(folder, fixture)
            modules = ['test_public_paths']
            for name, extra, expected_reuse in (('reuse', (), modules), ('skip', ('--skip-static',), [])):
                with self.subTest(case=name):
                    code, summary, records = self.run_scheduling_fixture(
                        folder, fixture, name, '--tier', 'impact', '--impact-map', str(impact_map), *extra)
                    self.assertEqual(code, 0, summary)
                    self.assertTrue(summary['completed'])
                    self.assertTrue(summary['passed'])
                    self.assertTrue(summary['steps']['root_tests']['passed'])
                    self.assertEqual(summary['steps']['root_tests']['reused_static_modules'], expected_reuse)
                    for kind in ('static_import', 'static_test'):
                        self.assertEqual(sorted(row['module'] for row in records if row['kind'] == kind),
                                         sorted(modules), records)
                    self.assertEqual(sum(row['kind'] == 'remaining_test' for row in records), 1, records)
                    if extra:
                        self.assertFalse(any(key.startswith('static:') for key in summary['steps']))

    def test_impact_root_failures_and_import_errors_remain_failures_and_static_failure_stops(self):
        with tempfile.TemporaryDirectory() as folder:
            fixture = self.scheduling_fixture(folder)
            impact_map = self.impact_scheduling_map(folder, fixture)
            for name, mode, static_fail in (('assertion', 'failure', ''),
                                             ('import', 'import-error', ''),
                                             ('static', '', 'test_public_paths')):
                with self.subTest(case=name), patch.dict(os.environ, {'ATLAS_TEST_ROOT_MODE': mode,
                                                                      'ATLAS_TEST_STATIC_FAIL': static_fail}):
                    code, summary, records = self.run_scheduling_fixture(
                        folder, fixture, name, '--tier', 'impact', '--impact-map', str(impact_map))
                    self.assertEqual(code, 1, summary)
                    self.assertTrue(summary['completed'])
                    self.assertFalse(summary['passed'])
                    if static_fail:
                        self.assertFalse(summary['steps']['static:test_public_paths']['passed'])
                        self.assertNotIn('root_tests', summary['steps'])
                        self.assertNotIn('tier', summary['steps'])
                        self.assertFalse(any(row['kind'] == 'remaining_import' for row in records), records)
                    else:
                        self.assertFalse(summary['steps']['root_tests']['passed'])
                        log = Path(summary['steps']['root_tests']['log']).read_text(encoding='utf-8')
                        self.assertIn('remaining module import sentinel' if mode == 'import-error'
                                      else 'AssertionError', log)

    def test_real_guard_checks_evidence_once_and_full_tier_keeps_both_numerical_contexts(self):
        with tempfile.TemporaryDirectory() as folder:
            fixture = self.scheduling_fixture(folder)
            code, summary, records = self.run_scheduling_fixture(folder, fixture, 'full', '--tier', 'full')
            self.assertEqual(code, 0, summary)
            self.assertTrue(summary['completed'])
            self.assertTrue(summary['passed'])
            self.assertTrue(summary['steps']['static:check_before_commit']['passed'])
            self.assertTrue(summary['steps']['tier']['passed'])
            evidence = [row for row in records if row['kind'] == 'evidence']
            numerical = [row for row in records if row['kind'] == 'numerical']
            canon = lambda path: Path(os.path.realpath(path))       # TEMP may be an 8.3 path; the runner resolves its root
            combined = canon(Path(folder)/'full'/'combined')
            guard_evidence = [row for row in evidence if canon(row['cwd']) != combined]
            self.assertEqual(len(guard_evidence), 1, records)
            export = canon(guard_evidence[0]['cwd'])
            self.assertNotEqual(export, combined)
            self.assertEqual(canon(guard_evidence[0]['source']).parents[2], export)
            self.assertEqual(bytes.fromhex(guard_evidence[0]['binding']), b'normalised\n')
            self.assertEqual({canon(row['cwd']) for row in evidence}, {export, combined})
            worker_evidence = next(row for row in evidence if canon(row['cwd']) == combined)
            self.assertEqual(bytes.fromhex(worker_evidence['binding']), b'normalised\r\n')
            self.assertEqual({canon(row['cwd']) for row in numerical}, {export, combined})
            self.assertEqual(len(numerical), 2, records)
            for row in numerical:
                self.assertEqual(Path(row['python']).resolve(), Path(sys.executable).resolve())
                self.assertEqual(canon(row['imported']).parent, canon(row['cwd'])/'tectonics'/'src')
                self.assertEqual(canon(row['shared']).parent, canon(row['cwd'])/'shared'/'src')
            guard_row = next(row for row in numerical if canon(row['cwd']) == export)
            self.assertEqual([canon(path) for path in guard_row['pythonpath'].split(os.pathsep)],
                             [export/'tectonics'/'src', export/'shared'/'src'])
            worker_row = next(row for row in numerical if canon(row['cwd']) == combined)
            self.assertEqual([canon(path) for path in worker_row['pythonpath'].split(os.pathsep)],
                             [combined/'tectonics'/'src', combined/'shared'/'src'])

    def test_evidence_failure_rejects_before_the_requested_tier(self):
        with tempfile.TemporaryDirectory() as folder:
            fixture = self.scheduling_fixture(folder)
            code, summary, records = self.run_scheduling_fixture(folder, fixture, 'failed', '--tier', 'full',
                                                                 evidence_exit=7)
            self.assertEqual(code, 1, summary)
            self.assertTrue(summary['completed'])
            self.assertFalse(summary['passed'])
            self.assertFalse(summary['steps']['static:check_before_commit']['passed'])
            self.assertNotIn('tier', summary['steps'])
            self.assertFalse((Path(folder)/'failed'/'tests').exists())
            self.assertEqual(sum(row['kind'] == 'evidence' for row in records), 1, records)
            numerical = [row for row in records if row['kind'] == 'numerical']
            self.assertEqual(len(numerical), 1, records)  # the guard still runs its remaining checks
            self.assertNotEqual(numerical[0]['cwd'], str(Path(folder)/'failed'/'combined'))

    def test_invalid_tree_or_patch_bytes_reject_before_statics_and_tier(self):
        with tempfile.TemporaryDirectory() as folder:
            fixture = self.scheduling_fixture(folder)
            crlf = Path(folder)/'crlf.patch'
            crlf.write_bytes(fixture[2].read_bytes().replace(b'+two\n', b'+two\r\n'))
            for name, extra, patch_path, failed_step in (
                    ('wrong-tree', ('--expect-tree', '0000000'), None, 'trees'),
                    ('crlf', (), crlf, 'bytes_and_paths')):
                with self.subTest(case=name):
                    code, summary, records = self.run_scheduling_fixture(
                        folder, fixture, name, '--tier', 'full', *extra, patch_path=patch_path)
                    self.assertEqual(code, 1, summary)
                    self.assertTrue(summary['completed'])
                    self.assertFalse(summary['passed'])
                    self.assertFalse(summary['steps'][failed_step]['passed'])
                    self.assertEqual(set(summary['steps']), {'trees', 'bytes_and_paths'})
                    self.assertEqual(records, [])
                    self.assertFalse((Path(folder)/name/'tests').exists())

    def test_none_and_skip_static_preserve_the_requested_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            fixture = self.scheduling_fixture(folder)
            canon = lambda path: Path(os.path.realpath(path))
            for name, extra, expected_evidence, expected_numerical, expected_tier in (
                    ('none', ('--tier', 'none'), 1, 1, False),
                    ('worker-only', ('--tier', 'full', '--skip-static'), 1, 1, True),
                    ('bytes-only', ('--tier', 'none', '--skip-static'), 0, 0, False)):
                with self.subTest(case=name):
                    code, summary, records = self.run_scheduling_fixture(folder, fixture, name, *extra)
                    self.assertEqual(code, 0, summary)
                    self.assertTrue(summary['completed'])
                    self.assertTrue(summary['passed'])
                    evidence = [row for row in records if row['kind'] == 'evidence']
                    self.assertEqual(len(evidence), expected_evidence, records)
                    combined = canon(Path(folder)/name/'combined')
                    if '--skip-static' in extra:
                        self.assertTrue(all(canon(row['cwd']) == combined for row in evidence), evidence)
                    else:
                        self.assertTrue(all(canon(row['cwd']) != combined for row in evidence), evidence)
                    self.assertEqual(sum(row['kind'] == 'numerical' for row in records), expected_numerical, records)
                    self.assertEqual('tier' in summary['steps'], expected_tier)
                    if '--skip-static' in extra:
                        self.assertFalse(any(name.startswith('static:') for name in summary['steps']))

    def test_missing_impact_map_refuses_before_creating_a_run(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)/'work'
            with self.assertRaises(SystemExit):
                candidate.main(['--repo', folder, '--base', 'HEAD', '--combined', 'unused.patch',
                                '--python', sys.executable, '--tier', 'impact', '--work', str(work)])
            self.assertFalse(work.exists())

    def test_an_interrupted_tier_leaves_an_incomplete_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/'repo'
            work = Path(folder)/'work'
            patch_path = Path(folder)/'candidate.patch'
            write(patch_path, 'diff --git a/x.py b/x.py\n')
            with patch.object(candidate.subprocess, 'run', return_value=Mock(returncode=0)), \
                    patch.object(candidate, 'git', return_value=''), \
                    patch.object(candidate, 'apply_all', return_value='same-tree'), \
                    patch.object(candidate, 'run_step', side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    candidate.main(['--repo', str(source), '--base', 'HEAD', '--combined', str(patch_path),
                                    '--python', sys.executable, '--tier', 'full', '--skip-static', '--work', str(work)])
            summary = json.loads((work/'summary.json').read_text())
            self.assertFalse(summary['completed'])
            self.assertFalse(summary['passed'])
            self.assertNotIn('tier', summary['steps'])

    def test_patch_paths_and_path_problems(self):
        data = b'diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\ndiff --git a/old.txt b/new.txt\n'
        self.assertEqual(candidate.patch_paths(data), ['x.py', 'old.txt', 'new.txt'])
        self.assertEqual(candidate.path_problems(['ok/x.py']), [])
        self.assertEqual(len(candidate.path_problems(['../x', '/abs', '.atlas-dev/n.md', 'C:/x'])), 4)

    def test_chain_and_combined_agree_and_disagreements_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'repo'
            write(root/'a.txt', 'one\n')
            git(root, 'init', '-q')
            git(root, 'add', '-A')
            git(root, 'commit', '-q', '-m', 'base')
            base = git(root, 'rev-parse', 'HEAD').strip()
            write(root/'a.txt', 'two\n')
            first = Path(folder)/'1.patch'
            first.write_bytes(subprocess.run(['git', 'diff'], cwd=root, capture_output=True, check=True).stdout)
            git(root, 'commit', '-q', '-am', 'two')
            write(root/'b.txt', 'new\n')
            git(root, 'add', '-A')
            second = Path(folder)/'2.patch'
            second.write_bytes(subprocess.run(['git', 'diff', '--cached'], cwd=root, capture_output=True,
                                              check=True).stdout)
            combined = Path(folder)/'c.patch'
            combined.write_bytes(subprocess.run(['git', 'diff', '--cached', base], cwd=root, capture_output=True,
                                                check=True).stdout)
            git(root, 'reset', '-q', '--hard', base)

            def verify(name, *patches, combined_patch=combined, expect=None):
                args = ['--repo', str(root), '--base', base, '--chain', *map(str, patches), '--combined',
                        str(combined_patch), '--python', sys.executable, '--tier', 'none', '--skip-static',
                        '--work', str(Path(folder)/name)]
                if expect:
                    args += ['--expect-tree', expect]
                code = candidate.main(args)
                return code, json.loads((Path(folder)/name/'summary.json').read_text(encoding='utf-8'))

            code, summary = verify('good', first, second)
            self.assertEqual(code, 0, summary)
            tree = summary['steps']['trees']['trees']['combined']
            self.assertEqual(summary['steps']['trees']['trees']['chain'], tree)
            self.assertEqual(summary['steps']['bytes_and_paths']['changed_paths'], ['a.txt', 'b.txt'])
            self.assertEqual(verify('expected', first, second, expect=tree[:8])[0], 0)
            self.assertEqual(verify('wrong-expectation', first, second, expect='0000000')[0], 1)
            code, summary = verify('short-chain', first)
            self.assertEqual(code, 1)
            self.assertFalse(summary['steps']['trees']['passed'])
            crlf = Path(folder)/'crlf.patch'
            crlf.write_bytes(combined.read_bytes().replace(b'new\n', b'new\r\n'))
            code, summary = verify('crlf', first, second, combined_patch=crlf)
            self.assertEqual(code, 1)
            self.assertTrue(any('CR byte' in p for p in summary['steps']['bytes_and_paths']['problems']))
            self.assertEqual(subprocess.run(['git', 'status', '--porcelain'], cwd=root, capture_output=True,
                                            text=True).stdout, '')          # the source repository is untouched
            with self.assertRaises(SystemExit):
                candidate.main(['--repo', str(root), '--base', base, '--combined', str(combined), '--python',
                                sys.executable, '--tier', 'none', '--work', str(root/'inside')])

    def test_binary_files_with_nul_and_cr_pass_while_text_files_with_cr_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'repo'
            write(root/'note.txt', 'one\n')
            git(root, 'init', '-q')
            git(root, 'add', '-A')
            git(root, 'commit', '-q', '-m', 'base')
            base = git(root, 'rev-parse', 'HEAD').strip()

            (root/'figure.png').write_bytes(b'\x89PNG\r\n\x1a\n\x00IHDR\r\npayload')
            git(root, 'add', '-A')
            binary_patch = Path(folder)/'binary.patch'
            binary_patch.write_bytes(subprocess.run(
                ['git', '-c', 'core.autocrlf=false', 'diff', '--cached', '--binary'],
                cwd=root, capture_output=True, check=True).stdout)
            git(root, 'reset', '-q', '--hard', base)
            git(root, 'clean', '-fdq')

            work_bin = Path(folder)/'binary-run'
            code = candidate.main(['--repo', str(root), '--base', base, '--combined', str(binary_patch),
                                   '--python', sys.executable, '--tier', 'none', '--skip-static',
                                   '--work', str(work_bin)])
            summary_bin = json.loads((work_bin/'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(code, 0, summary_bin)
            self.assertTrue(summary_bin['steps']['bytes_and_paths']['passed'], summary_bin)

            write(root/'note.txt', 'two\n')
            git(root, 'add', '-A')
            text_patch = Path(folder)/'text-crlf.patch'
            text_patch.write_bytes(subprocess.run(
                ['git', '-c', 'core.autocrlf=false', 'diff', '--cached'],
                cwd=root, capture_output=True, check=True).stdout.replace(b'+two\n', b'+two\r\n'))
            git(root, 'reset', '-q', '--hard', base)

            work_txt = Path(folder)/'text-run'
            code = candidate.main(['--repo', str(root), '--base', base, '--combined', str(text_patch),
                                   '--python', sys.executable, '--tier', 'none', '--skip-static',
                                   '--work', str(work_txt)])
            summary_txt = json.loads((work_txt/'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(code, 1, summary_txt)
            self.assertIn('CR byte in a changed file: note.txt', summary_txt['steps']['bytes_and_paths']['problems'])


if __name__ == '__main__':
    unittest.main()
