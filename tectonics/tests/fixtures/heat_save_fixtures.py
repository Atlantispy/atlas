"""Shared synthetic heat finish and save-point problem builders."""
from fractions import Fraction as Q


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
