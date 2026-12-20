"""Regression coverage for the compiled 2D clip behind wall_measures._clip2. Fixture tests run W._clip2 with the switch unset (today's statements) and set (install()),
on the same inputs, and compares value, type and object. Child processes get this process's import path."""
from contextlib import contextmanager
from fractions import Fraction
import json
import os
import random
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest

from atlas_tectonics._exact_runtime import BACKEND
from atlas_tectonics.integration.geometry import volume as V, wall_measures as W
from atlas_shared.execution.budgets import WorkBudget

KERNEL = 'atlas_tectonics._private.integration.geometry.compiled_clip'
rng = random.Random(20261114)   # the trial's seed and generator (numba-clip-r3/test_clip_kernel.py)


def number(wide):
    top = (1 << rng.choice((8, 70, 200))) if wide else 12
    if rng.random() < 0.25:
        return rng.randint(-top, top)             # a plain int coordinate, as the callers pass
    return Fraction(rng.randint(-top, top), rng.randint(1, top))


def case():
    wide = rng.random() < 0.3
    poly = [(number(wide), number(wide)) for _ in range(rng.randint(1, 9))]
    if rng.random() < 0.3:
        poly.insert(rng.randrange(len(poly)), rng.choice(poly))
    if rng.random() < 0.4 and len(poly) >= 2:
        (x0, y0), (x1, y1) = rng.sample(poly, 2)
        a, b = y0-y1, x1-x0
        line = (a, b, -(a*x0+b*y0))
    else:
        line = (number(wide), number(wide), number(wide))
    return tuple(poly), tuple(Fraction(q) for q in line)


CASES = [case() for _ in range(4000)] + [((), (Fraction(1), Fraction(1), Fraction(1)))]


def today(poly, line, arena=None):
    saved, W._compiled_clip = W._compiled_clip, None
    try:
        return W._clip2(poly, line, arena)
    finally:
        W._compiled_clip = saved


def compiled(poly, line, arena=None):
    CLIP.install()
    try:
        return W._clip2(poly, line, arena)
    finally:
        W._compiled_clip = None


def match(test, poly, got, want):
    """Value, exact type and object: poly itself when today returns it; every vertex today keeps, the same object."""
    test.assertEqual(type(got), type(want))
    test.assertEqual(got is poly, want is poly)
    test.assertEqual(len(got), len(want))
    kept = {id(p) for p in poly}
    for g, w in zip(got, want, strict=True):
        test.assertEqual(type(g), type(w))
        test.assertEqual(g is w, id(w) in kept)
        for gq, wq in zip(g, w, strict=True):
            test.assertIs(type(gq), type(wq))
            test.assertEqual(gq, wq)


def child(code):
    run = subprocess.run([sys.executable, '-B', '-I', '-c', code], capture_output=True, text=True,
                         env={**os.environ, 'CC_PATH': os.pathsep.join(filter(None, sys.path))})
    if run.returncode:
        raise AssertionError(run.stderr[-1500:])
    return json.loads(run.stdout.strip().splitlines()[-1])


PRELUDE = 'import json, os, sys\nsys.path[:0] = os.environ["CC_PATH"].split(os.pathsep)\n'

if BACKEND == 'gmpy2':
    from atlas_tectonics._private.integration.geometry import compiled_clip as CLIP  # noqa: E402
else:
    CLIP = None         # the kernel refuses to import without the gmpy2 backend
W._compiled_clip = None


@unittest.skipUnless(CLIP is not None, 'compiled_clip requires gmpy2 exact arithmetic')
class Clip(unittest.TestCase):
    def test_synthetic(self):
        calls = {'taken': 0}
        wrapper = CLIP.compiled_clip

        def counted(poly, line):
            result = wrapper(poly, line)
            calls['taken'] += result is not None
            return result
        kinds = {'same': 0, 'empty': 0, 'cut': 0}
        for poly, line in CASES:
            want = today(poly, line)
            W._compiled_clip = counted
            try:
                got = W._clip2(poly, line)
            finally:
                W._compiled_clip = None
            match(self, poly, got, want)
            kinds['same' if want is poly else ('cut' if want else 'empty')] += 1
        self.assertGreater(min(kinds.values()), 100, kinds)
        self.assertEqual(calls['taken'], 4000)          # every case but the empty polygon went through the kernel
        ints = sum(type(q) is int for poly, _ in CASES for p in poly for q in p)
        self.assertGreater(ints, 1000)

    def test_ineligible(self):
        class Sub(Fraction):
            pass
        q = Fraction
        square = ((q(0), q(0)), (q(2), q(0)), (q(2), q(2)), (q(0), q(2)))
        cut = (q(1), q(0), q(-1))
        kinds = {
            'integer line': (square, (1, 0, -1)),
            'bool coordinate': (((True, q(0)),)+square[1:], cut),
            'Fraction subclass': (((Sub(0), q(0)),)+square[1:], cut),
            'vertex of three': (((q(0), q(0), q(0)),)+square[1:], cut),
            'list polygon': (list(square), cut),
            'empty polygon': ((), cut),
        }
        for name, (poly, line) in kinds.items():
            with self.subTest(name):
                self.assertIsNone(CLIP.compiled_clip(poly, line))
                try:
                    want = today(poly, line)
                except Exception as error:
                    want = error
                try:
                    got = compiled(poly, line)
                except Exception as error:
                    got = error
                if isinstance(want, Exception):
                    self.assertEqual((type(got), str(got)), (type(want), str(want)))
                else:
                    self.assertEqual(type(got), type(want))
                    self.assertEqual(got, want)
                    for g, w in zip(got, want, strict=True):
                        self.assertEqual([type(x) for x in g], [type(x) for x in w])

    def test_lease(self):
        original, log = V._work, []
        state = {'depth': 0, 'inside': []}

        @contextmanager
        def work(values, budget, **kwargs):
            log.append((len(values), tuple(values), budget is arena.resource, kwargs))
            with original(values, budget, **kwargs) as held:
                state['depth'] += 1
                try:
                    yield held
                finally:
                    state['depth'] -= 1
        wrapper = CLIP.compiled_clip

        def watched(poly, line):
            state['inside'].append(state['depth'])
            return wrapper(poly, line)
        arena = SimpleNamespace(resource=WorkBudget(1 << 40))
        V._work = work
        try:
            for poly, line in CASES[:300]:
                log.clear()
                want, want_log = today(poly, line, arena), list(log)
                log.clear()
                W._compiled_clip = watched
                try:
                    got = W._clip2(poly, line, arena)
                finally:
                    W._compiled_clip = None
                match(self, poly, got, want)
                self.assertEqual(log, want_log)
                self.assertEqual(len(log), 1)
        finally:
            V._work = original
        self.assertEqual(state['inside'], [1]*300)      # the kernel runs only inside the lease

    def _through(self, call):
        """call() with the switch unset, then installed behind a counting wrapper: same value, the wrapper reached."""
        want = call()
        wrapper, calls = CLIP.compiled_clip, []
        CLIP.install()
        self.assertIs(W._compiled_clip, CLIP.compiled_clip)
        self.assertEqual((W._clip2, W._line, W._integral), W._CHAIN_REFERENCE)   # no function replaced
        W._compiled_clip = lambda poly, line: calls.append(1) or wrapper(poly, line)
        try:
            got = call()
        finally:
            W._compiled_clip = None
        self.assertEqual(got, want)
        self.assertGreater(len(calls), 0)
        return got, want, calls

    def test_through_exterior_mesh(self):
        from atlas_tectonics.integration.coupling import exterior_mesh as E
        work = []
        arena = SimpleNamespace(resource=WorkBudget(1 << 40), work=work.append)
        q = Fraction
        a = ((q(0), q(0)), (q(4), q(0)), (q(4), q(4)), (q(0), 4))
        b = ((q(1, 3), q(-1)), (q(5), q(1, 7)), (q(3), q(5)), (q(-1), q(2)))
        got, want, calls = self._through(lambda: E._intersection(a, b, arena))
        match(self, a, got, want)
        self.assertEqual(work[:len(work)//2], work[len(work)//2:])   # the same work calls both times
        self.assertEqual(len(calls), 4)

    def test_through_exact_gmp(self):
        from atlas_tectonics.integration.geometry import exact_gmp as X
        q = Fraction
        square = ((q(0), q(0)), (q(2), q(0)), (q(2), q(2)), (q(0), q(2)))

        def call():   # a line with an int sends _Chain2.clip to W._clip2
            with X._Chain2(SimpleNamespace(resource=WorkBudget(1 << 40), work=lambda n: None)) as chain:
                return chain.exact(chain.clip(square, (1, q(0), q(-1))))
        self._through(call)

    def test_through_masked_native(self):
        from atlas_tectonics.integration.geometry import masked_native as M, differential_geometry as G
        q = Fraction
        face = ((q(0), q(0), q(1)), (q(1), q(0), q(0)), (q(0), q(1), q(0)), (q(0), q(0), q(1)),
                ((q(0), q(2)), (q(0), q(2))))
        saved = M._posed_box, M._cancel, G._boxed_constraint_line
        M._posed_box = lambda constraint, duration, arena, cache: (((q(1), q(0)),), q(0))
        M._cancel = lambda cancel: None
        G._boxed_constraint_line = lambda *args: (q(-1), q(1, 3), q(-5))   # clips the outer polygon to nothing
        arena = SimpleNamespace(resource=WorkBudget(1 << 40), work=lambda n: None, keep=lambda *a, **k: None)
        try:
            self._through(lambda: M._outer_stream_caps({'constraints': {'c': None}}, {'constraints': [('c', 1)]},
                                                        face, {}, q(1), arena, None))
        finally:
            M._posed_box, M._cancel, G._boxed_constraint_line = saved

    def test_through_differential_geometry(self):
        from atlas_tectonics.integration.geometry import differential_geometry as G
        q = Fraction
        face = ((q(0), q(0), q(1)), (q(1), q(0), q(0)), (q(0), q(1), q(0)), (q(0), q(0), q(1)))
        arena = SimpleNamespace(resource=WorkBudget(1 << 40), work=lambda n: None)
        saved = G._source_planes
        G._source_planes = lambda *args: ()
        try:
            self._through(lambda: G._wall_leaf(None, face, ((q(-1), q(1)), (q(0), q(1))), (q(0), q(1, 5), q(1, 7)),
                                                (), (), (), (), q(0), q(1), 0, arena,
                                                fixed_hemisphere=(q(1), q(0), q(0))))
        finally:
            G._source_planes = saved

    def test_threads(self):
        """Two threads clip polygons of one size, many times, at the shortest switch interval."""
        size = [c for c in CASES if len(c[0]) == 6][:200]
        wants = [today(poly, line) for poly, line in size]
        errors = []

        def worker(order):
            try:
                for _ in range(15):
                    for i in order:
                        poly, line = size[i]
                        got = CLIP.compiled_clip(poly, line)
                        if got != wants[i] or [type(x) for p in got for x in p] != \
                                [type(x) for p in wants[i] for x in p]:
                            errors.append(i)
            except Exception as error:
                errors.append(repr(error))
        old = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        try:
            threads = [threading.Thread(target=worker, args=(o,))
                       for o in (range(len(size)), range(len(size)-1, -1, -1))]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            sys.setswitchinterval(old)
        self.assertEqual(errors[:5], [])


class Route(unittest.TestCase):
    def test_default_not_loaded(self):
        """A process that never calls install() clips by today's statements and never loads the kernel (R-14)."""
        got = child(PRELUDE + '''
from fractions import Fraction as q
from atlas_tectonics.integration.geometry import wall_measures as W, masked_native, differential_geometry, exact_gmp
from atlas_tectonics.integration.coupling import exterior_mesh
from atlas_tectonics._private.integration import run_fresh_interval
r = W._clip2(((q(0), q(0)), (q(2), q(0)), (q(2), q(2))), (q(1), q(0), q(-1)))
print(json.dumps([W._compiled_clip is None, "%s" in sys.modules, str(r)]))''' % KERNEL)
        self.assertEqual(got[:2], [True, False])

    def test_route_installs(self):
        got = child(PRELUDE + '''
from atlas_tectonics._private.integration import run_fresh_interval as RFI
from atlas_tectonics.integration.geometry import wall_measures as W
s = RFI._compiled_clip_route()
kernel = sys.modules.get("%s")
print(json.dumps([s, kernel is not None, W._compiled_clip is (kernel.compiled_clip if kernel else None)]))''' % KERNEL)
        if BACKEND == 'python':
            self.assertEqual(got, [{'route': 'unavailable: Python exact arithmetic selected'}, False, True])
        else:
            self.assertEqual(got, [{'route': 'compiled:numba-gmp'}, True, True])

    @unittest.skipUnless(BACKEND == 'gmpy2', 'Only the native route attempts to load the compiled kernel')
    def test_route_unavailable(self):
        """Refused versions, a failed self-test and an unloadable module all leave the switch None (never a stop)."""
        got = child(PRELUDE + '''
import importlib.abc, importlib.util
from pathlib import Path
from atlas_tectonics._private.integration import run_fresh_interval as RFI
from atlas_tectonics.integration.geometry import wall_measures as W
import gmpy2
version, gmpy2.version = gmpy2.version, lambda: "0"   # the kernel's own version refusal
refused = RFI._compiled_clip_route()
gmpy2.version = version
origin = str(Path(RFI.__file__).parent/"geometry"/"compiled_clip.py")
text = Path(origin).read_text(encoding="utf-8").replace("if not _self_test():", "if not False:")


class SelfTestFails(importlib.abc.MetaPathFinder, importlib.abc.Loader):   # the kernel with its self-test failing
    def find_spec(self, name, path, target=None):
        return importlib.util.spec_from_loader(name, self, origin=origin) if name == "%s" else None

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        module.__file__ = origin
        exec(compile(text, origin, "exec"), module.__dict__)


sys.meta_path.insert(0, SelfTestFails())
failed = RFI._compiled_clip_route()
del sys.meta_path[0]
sys.modules["%s"] = None   # unloadable (NUMBA_DISABLE_JIT cannot be used: the 3D multigrid refuses it at import)
blocked = RFI._compiled_clip_route()
print(json.dumps([refused, blocked, W._compiled_clip is None, failed]))''' % (KERNEL, KERNEL))
        self.assertTrue(got[0]['route'].startswith('unavailable: ImportError: compiled clip is written only for'),
                        got[0])
        self.assertTrue(got[1]['route'].startswith('unavailable: ModuleNotFoundError: import of'), got[1])
        self.assertTrue(got[2])
        self.assertEqual(got[3]['route'], 'unavailable: ImportError: compiled clip self-test differs from the '
                         'reference statements')


if __name__ == '__main__':
    unittest.main(verbosity=2)
