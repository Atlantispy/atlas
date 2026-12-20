"""Shared synthetic heat finish and save-point problem builders."""
from contextlib import ExitStack, contextmanager
from fractions import Fraction as Q
import os
from pathlib import Path
import tempfile
from unittest import mock


ORDER, INCIDENCE = [1, 0], [[(0, 1)], [(1, 1), (0, -1)]]       # canonical cell i is original cell ORDER[i]


def low_view():
    """Return a canonical two-cell LOW predictor finish view for save-point tests."""
    return {'energy': [Q(1, 3), Q(-7, 5)],
            'evidence': {'absolute_target_decimal': Q(1, 10**9),
                         'raw_outward_energy_decimal': [[(1, 1, Q(2, 7))], [(0, 1, Q(5, 11)), (1, -1, Q(-5, 11))]]}}


def high_view():
    """Return a matching two-cell HIGH predictor finish view for save-point tests."""
    low = low_view()
    low['energy'] = [Q(1, 4), Q(-3, 2)]
    low['evidence']['raw_outward_energy_decimal'][0][0] = (1, 1, Q(3, 7))
    return low


def exact_view(view):
    """A FINISH view's numbers as FINISH reads them (finish_arithmetic.rational), for comparing live and decoded."""
    from atlas_tectonics._private.integration.heat import finish_arithmetic as ARITHMETIC

    e = view['evidence']
    return (ARITHMETIC.rational(e['absolute_target_decimal']),
            [[(i, s, ARITHMETIC.rational(v)) for i, s, v in raw] for raw in e['raw_outward_energy_decimal']],
            [ARITHMETIC.rational(v) for v in view.get('energy', ())])


@contextmanager
def faces_folder():
    """Yield a temporary save folder bound to FACES_VARIABLE for the active call."""
    from atlas_tectonics._private.integration.heat.functionals_parallel import FACES_VARIABLE

    with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FACES_VARIABLE: folder}):
        yield Path(folder)


class Own:
    """Minimal ownership context manager for mocked heat kernel stage outputs."""

    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def close(self):
        pass


class Stop(RuntimeError):
    """Synthetic stage interruption used to test heat save recovery."""


@contextmanager
def patched(patches):
    """Enter and unwind a sequence of unittest.mock patchers in stack order."""
    with ExitStack() as stack:
        for patch in patches:
            stack.enter_context(patch)
        yield


def run_kernel_saves(saves, stop_at=None, *, finish=None):
    """Run forward_kernel._run with mocked stages and counters, returning (calls, seen)."""
    from atlas_shared.execution.budgets import WorkBudget
    from atlas_tectonics._private.integration.heat import forward_kernel as F

    calls = {'low': 0, 'reconstruct': 0, 'high': 0, 'finish': 0}
    seen = {}

    def counted(name, value):
        def stage(*_, **__):
            calls[name] += 1
            if stop_at == name:
                raise Stop(name)
            return Own(value() if callable(value) else value)
        return stage

    def default_finish(old, capacity, dt, source, normalized, face_ids, low, high, target, **_):
        seen.update(low=exact_view(low), high=exact_view(high))
        return Own(('result', {}))

    finish_cb = default_finish if finish is None else finish

    def run_finish(*args, **kwargs):
        calls['finish'] += 1
        return finish_cb(*args, **kwargs)

    assessment = Own(mock.create_autospec(F.ASSEMBLY.CertifiedAssembly, instance=True))
    assessment.rounded_system = lambda normalized, cancel: 'system'
    ordered = dict(prepared={'face_ids': ['f0', 'f1']}, payload='payload', old=[1.0, 2.0], capacity=[3.0, 4.0],
                   source=[0.0, 0.0], canonical_to_original=ORDER, original_incidence=INCIDENCE,
                   original_inputs=([1.0, 2.0], [3.0, 4.0], [0.0, 0.0]))
    patches = [
        mock.patch.object(F, '_direct_boundary', return_value=False),
        mock.patch.object(F.GEOMETRY, 'prepare', lambda *a, **k: Own({'prepared': {'boundary': {
            'f0': ('temperature', 1.0), 'f1': ('power', 0.0)}}})),
        mock.patch.object(F.ORDER, '_prepare_issued', lambda *a, **k: Own(ordered)),
        mock.patch.object(F.SMALL, 'shares', lambda *a, **k: {'exact_rows': None}),
        mock.patch.object(F.SMALL, 'apply', lambda system, *a, **k: (system, {})),
        mock.patch.object(F.METER, 'active', lambda *a, **k: None),
        mock.patch.object(F.LOW, 'solve', counted('low', low_view)),
        mock.patch.object(F.FUNCTIONS, 'reconstruct', counted('reconstruct', ([], {'census': {}}))),
        mock.patch.object(F.ASSEMBLY, 'assess', lambda *a, **k: assessment),
        mock.patch.object(F.LIFE, 'compact', lambda owner, **k: owner),
        mock.patch.object(F.LIFE, 'compact_assessment', lambda owner, *a, **k: owner),
        mock.patch.object(F.SPARSE, 'solve_rounded', counted('high', high_view)),
        mock.patch.object(F.FINISH, 'finish', run_finish),
        # the real views, without the owned workspace (whose custody needs the issued native objects)
        mock.patch.object(F.ORDER, '_finish_issued_inputs', lambda order_owner, low, high, **k: Own(dict(
            low=F.ORDER._finish_view(low.value, ORDER, INCIDENCE, None),
            high=F.ORDER._restore_high_without_energy(high.value, ORDER, INCIDENCE, None)))),
        mock.patch.object(F.SPARSE.P, 'OwnedSolve', lambda value, work: (work.__exit__(None, None, None), value)[1]),
    ]
    geometry = mock.Mock(_face_ids=['f0', 'f1'], _incidence=INCIDENCE)
    with patched(patches):
        try:
            F._run(geometry, [1.0, 2.0], [3.0, 4.0], 1.0, [0.0, 0.0], {}, Q(1), Q(1, 10**9),
                   WorkBudget(256 << 20), lambda: False, lambda name: None, None, saves=saves)
        except Stop:
            pass
    return calls, seen


def synthetic_problem(n, nf, *, closed=True, mode='complete'):
    """Build deterministic cell arrays and predictor views for heat finish tests."""
    old = [300.0 + (i % 11) * 4.0 for i in range(n)]
    cap = [1.0 + (i % 3) * 0.5 for i in range(n)]
    dt = 1.0
    src = [0.0] * n if closed else [0.25 * ((i % 5) - 2) for i in range(n)]
    low_flux = [Q(0)] * n
    low_raw, high_raw, face_ids = [], [], []
    boundary = {}
    for f in range(nf):
        i = f % n
        if not closed and f < 2:
            ql, qh = Q(1, 4), Q(1, 2)
            low_flux[i] -= ql
            low_raw.append([(i, 1, str(ql))])
            high_raw.append([(i, 1, str(qh))])
            prefix, wall = ('f_dir', ('temperature', 310.0)) if f == 0 else ('f_pow', ('power', 0.25))
            fid = f'{prefix}_{f}'
            boundary[fid] = wall
            face_ids.append(fid)
            continue
        j = (i + 1 + (f // n) % (n - 1)) % n
        diff = old[i] / cap[i] - old[j] / cap[j]
        ql = Q(int(round(diff * 100)), 100000)
        if mode == 'complete':
            qh = ql * 2
        elif mode == 'bisect':
            qh = -ql * 2
        elif mode == 'fct':
            qh = ql * 2000
        elif mode == 'theta_zero':
            qh = -ql * 50000
        else:
            raise ValueError(mode)
        low_flux[i] -= ql
        low_flux[j] += ql
        low_raw.append([(i, 1, str(ql)), (j, -1, str(-ql))])
        high_raw.append([(i, 1, str(qh)), (j, -1, str(-qh))])
        face_ids.append(f'f_{f}')
    q_dt = Q(dt)
    load_e = [Q(old[i]) + Q(src[i]) * q_dt for i in range(n)]
    low_e = [load_e[i] + low_flux[i] for i in range(n)]
    low = {
        'energy': [str(e) for e in low_e],
        'evidence': {'absolute_target_decimal': '1e-12', 'raw_outward_energy_decimal': low_raw},
    }
    high = {
        'energy': [str(e) for e in load_e],
        'evidence': {'absolute_target_decimal': '1e-12', 'raw_outward_energy_decimal': high_raw},
    }
    return old, cap, dt, src, boundary, face_ids, low, high
