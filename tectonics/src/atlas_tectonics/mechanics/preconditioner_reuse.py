"""Guarded, request-local velocity-preconditioner reuse; current physical operator.

SPDX-License-Identifier: AGPL-3.0-only
This is a numerical helper policy, never permission to solve stale equations.
No approximate reuse or decision history survives a nonlinear request. Cache-hit
telemetry is deliberately excluded from deterministic scientific provenance.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
import hashlib
import math
import numpy as np
from atlas_tectonics._validation import TectonicsError, scalar
from atlas_tectonics.materials.constitutive import _json

_METHOD = 'atlas.velocity-preconditioner-request-reuse.v2'
_REASONS = ('request_start', 'exact_match', 'age_limit', 'viscosity_change',
            'linear_work_growth', 'bounded_reuse', 'zero_rhs')


@dataclass(frozen=True, slots=True)
class PreconditionerReusePolicy:
    """Four-use assessed default; None on a plan preserves rebuild-on-change.

    A helper remains fixed inside each GMRES call. The pressure approximation
    and physical stress operator always use current coefficients. Only the
    supported Tosi plastic law activates changed-coefficient reuse; strain-
    independent laws bypass the extra work. Direct/prescribed/BF use is refused.
    """
    max_uses: int = 4
    maximum_log_change: float = math.log(2.0)
    iteration_growth: float = 1.5
    iteration_floor: int = 40

    def __post_init__(self):
        for key, lo, hi in (('maximum_log_change', 0., math.log(10.)),
                            ('iteration_growth', 1., 1000.)):
            v = scalar(getattr(self, key), key, positive=True)
            object.__setattr__(self, key, v)


def check_policy(policy, nonlinear_policy):
    if nonlinear_policy is None or nonlinear_policy.method != 'gmres':
        raise TectonicsError('preconditioner reuse requires GMRES variable mechanics')


def coefficient_key(op):
    return hashlib.sha256(op.eta_c.tobytes()+op.eta_v.tobytes()).hexdigest()


def request_bytes(cells, maximum_iterations):
    """Coefficient copies, logarithm scratch and bounded records; not an RSS cap."""
    return 64*cells+262144+2048*maximum_iterations


def _hash(value):
    return hashlib.sha256(_json(value)).hexdigest()


def _hex(value):
    pass


class _Request:
    """Private state allocated only under a request's WorkBudget reservation."""
    def __init__(self, policy):
        self.policy = policy
        self.c = self.v = None
        self.uses = 0
        self.build_iterations = self.last_iterations = None
        self.pending = None
        self.rows = []

    def decision(self, op, factor_key):
        current = coefficient_key(op)
        change = None
        if self.c is None:
            reason = 'request_start'
        elif factor_key == current:
            reason = 'exact_match'
        elif self.uses >= self.policy.max_uses:
            reason = 'age_limit'
        else:
            change = max(float(np.max(np.abs(np.log(op.eta_c)-np.log(self.c)))),
                         float(np.max(np.abs(np.log(op.eta_v)-np.log(self.v)))))
            if change > self.policy.maximum_log_change:
                reason = 'viscosity_change'
            elif (self.last_iterations is not None and self.build_iterations is not None and
                  self.last_iterations > max(self.policy.iteration_floor,
                      self.policy.iteration_growth*self.build_iterations)):
                reason = 'linear_work_growth'
            else:
                reason = 'bounded_reuse'
        return reason, current, change

    def selected(self, op, factor_key, decision):
        reason, current, change = decision
        if reason not in ('bounded_reuse', 'exact_match'):
            # This reset is logical, not contingent on an actual cache miss.
            # Identical requests therefore have identical decision provenance.
            self.c = op.eta_c.copy(); self.v = op.eta_v.copy()
            self.uses = 0; self.build_iterations = None
        self.uses += 1
        self.pending = dict(decision=reason, uses=self.uses,
            current_coefficient_sha256=current, factor_coefficient_sha256=factor_key,
            max_log_change_from_factor=change)

    def complete(self, op, iterations):
        if self.pending is None:
            self.rows.append(dict(decision='zero_rhs', iterations=iterations, uses=0,
                current_coefficient_sha256=None, factor_coefficient_sha256=None,
                max_log_change_from_factor=None))
            return
        if self.build_iterations is None:
            self.build_iterations = iterations
        self.last_iterations = iterations
        self.rows.append(dict(self.pending, iterations=iterations))
        self.pending = None


def summary(policy, active, iterations, rows):
    return dict(method=_METHOD, policy=asdict(policy), active=active,
                nonlinear_iterations=iterations, linear_calls=len(rows),
                decisions={reason:sum(r['decision']==reason for r in rows) for reason in _REASONS},
                history_sha256=_hash(rows))


def check_summary(record, iterations, expected_policy=None):
    try:
        p=PreconditionerReusePolicy(**record['policy'])
        _hex(record['history_sha256'])
        return p
    except (KeyError, TypeError, ValueError) as exc:
        raise TectonicsError('invalid preconditioner-reuse record') from exc


def check_history(record, rows, history, nonlinear_policy):
    p=PreconditionerReusePolicy(**record['policy'])
    for r in rows:
        reason=r['decision'];change=r['max_log_change_from_factor']
        if reason=='zero_rhs':
            continue
        current=r['current_coefficient_sha256'];factor=r['factor_coefficient_sha256']
        _hex(current);_hex(factor)
        if change is not None:scalar(change,'factor-origin viscosity change',nonnegative=True)
    summary(p,record['active'],len(history),rows)
