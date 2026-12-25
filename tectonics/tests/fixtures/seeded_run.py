"""Run a test class under PYTHONHASHSEED=0, which the saved-query stores need from interpreter start.

SPDX-License-Identifier: AGPL-3.0-only
"""
import json
import os
import subprocess
import sys
import unittest


def seeded(cls):
    """Decorate a test class: each of its tests reports its own outcome, whatever this interpreter's seed.

    Without the seed, the whole class runs once in a seeded child, also when only one of its tests is selected.
    """
    if os.environ.get('PYTHONHASHSEED') == '0' and sys.flags.hash_randomization == 0:
        return cls

    def set_up_class(case):
        env = dict(os.environ, PYTHONHASHSEED='0',
                   PYTHONPATH=os.pathsep.join(dict.fromkeys(p or os.getcwd() for p in sys.path)))
        done = subprocess.run([sys.executable, '-B', '-m', __name__, f'{cls.__module__}.{cls.__qualname__}'],
                              env=env, capture_output=True, text=True, timeout=600)
        case.outcomes = json.loads(done.stdout.splitlines()[-1]) if done.returncode == 0 else {}
        case.log = done.stderr[-4000:]
        if not case.outcomes.keys() <= set(names):    # a class or module set-up, teardown or cleanup error
            raise AssertionError(case.log)

    def outcome(name):
        def test(self):
            self.assertEqual(self.outcomes.get(name, 'did not run'), 'passed', self.log)
        return test

    names = unittest.defaultTestLoader.getTestCaseNames(cls)
    return type(cls.__name__, (unittest.TestCase,), dict({name: outcome(name) for name in names},
        __module__=cls.__module__, __qualname__=cls.__qualname__, setUpClass=classmethod(set_up_class)))


def _run(target):
    outcomes = {}

    class Result(unittest.TextTestResult):
        def addSuccess(self, test):
            super().addSuccess(test)
            outcomes[test._testMethodName] = 'passed'

    result = unittest.TextTestRunner(resultclass=Result).run(unittest.defaultTestLoader.loadTestsFromName(target))
    for test, detail in result.failures+result.errors+result.skipped:
        outcomes[getattr(getattr(test, 'test_case', test), '_testMethodName', str(test))] = detail
    print(json.dumps(outcomes))


if __name__ == '__main__':
    _run(sys.argv[1])
