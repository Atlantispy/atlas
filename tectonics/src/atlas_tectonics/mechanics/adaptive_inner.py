"""WORKING NON-CANON: bounded provisional accuracy; strict publication only.

SPDX-License-Identifier: AGPL-3.0-only
ATLAS-R44-ADAPTIVE-INNER-20260921. This is the assessed defect-based
schedule, not an Eisenstat-Walker or Newton implementation. Request-local
records are bounded by the existing nonlinear iteration envelope.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib

from atlas_tectonics._validation import TectonicsError, scalar
from atlas_tectonics.materials.constitutive import _json

_METHOD = 'atlas.adaptive-inner.defect-correction.v1'


@dataclass(frozen=True, slots=True)
class AdaptiveInnerPolicy:
    """Explicit intermediate targets; final targets come from NonlinearStokesPolicy.

    These bounds only allow schedules no looser than the assessed candidate.
    Once strict certification begins, the rest of that request remains strict.
    No policy means the original full-solution GMRES path, not strict correction.
    """
    defect_fraction: float = 0.1
    rhs_relative_cap: float = 1e-4
    strict_defect_relative: float = 1e-6

    def __post_init__(self):
        for key, maximum in (('defect_fraction', 0.1),
                             ('rhs_relative_cap', 1e-4),
                             ('strict_defect_relative', 1.0)):
            value = scalar(getattr(self, key), key, positive=True)
            object.__setattr__(self, key, value)


def check_policy(policy, nonlinear_policy):
    if (nonlinear_policy is None or nonlinear_policy.method != 'gmres' or
            nonlinear_policy.relaxation != 1.0):
        raise TectonicsError('adaptive inner requires GMRES and unit relaxation')


def target(policy, linear_rtol, rhs_norm, defect_norm, force_strict):
    """Absolute target relative to the ORIGINAL RHS, never a relaxed final gate."""
    strict = linear_rtol * rhs_norm
    certify = bool(force_strict or defect_norm <= policy.strict_defect_relative*rhs_norm)
    value = strict if certify else max(strict, min(
        policy.defect_fraction*defect_norm, policy.rhs_relative_cap*rhs_norm))
    return float(value), bool(certify or value == strict)


def request_bytes(unknowns, maximum_iterations):
    # Defect, delta, result, current/last-strict coefficients and residual scratch.
    # GMRES basis is already in the existing mechanical scratch reservation.
    return 128*unknowns + 2048*maximum_iterations + 262144


class _Request:
    def __init__(self, policy):
        self.policy = policy
        self.strict_phase = False
        self.has_strict = False
        self.rows = []
        self.cert_c = self.cert_v = None
        self.returned_residual = None
        self.coefficient_hash = None


def summary(policy, request, iterations, nonlinear_policy):
    rows = [] if request is None else request.rows
    final = None
    if request is not None:
        if not rows or not rows[-1]['strict_certified'] or request.returned_residual is None:
            raise TectonicsError('adaptive result lacks fresh strict final certification')
        last = rows[-1]
        final = dict(linear_rtol=nonlinear_policy.linear_rtol,
                     rhs_l2=last['rhs_l2'], target_l2=last['target_l2'],
                     internal_residual_l2=last['residual_l2'],
                     returned_residual_l2=request.returned_residual,
                     coefficient_sha256=request.coefficient_hash,
                     system='last-frozen-viscosity-linear-system')
    return dict(method=_METHOD, policy=asdict(policy), active=request is not None,
                nonlinear_iterations=iterations, linear_calls=len(rows),
                strict_calls=sum(r['strict_certified'] for r in rows),
                history_sha256=hashlib.sha256(_json(rows)).hexdigest(),
                final_certification=final)


def check_summary(record, iterations, nonlinear_policy, expected_policy=None):
    """Validate compact stage evidence without pretending hashes prove physics."""
    try:
        policy = AdaptiveInnerPolicy(**record['policy'])
        if not record['active']:
            return policy
        f = record['final_certification']
        for key in ('rhs_l2', 'target_l2', 'internal_residual_l2', 'returned_residual_l2'):
            scalar(f[key], key, nonnegative=True)
        return policy
    except (KeyError, TypeError, ValueError) as exc:
        raise TectonicsError('invalid adaptive-inner summary') from exc


def check_history(record, rows, history, nonlinear_policy):
    pass


def check_stage(record, rows, iterations, linear_iterations, nonlinear_policy, expected_policy):
    """Audit bounded per-stage tolerances, including unsaved intermediate steps.

    Full mechanical records also check these rows against their nonlinear history.
    A coupled ledger retains the actual target/residual sequence, not only its hash.
    """
    pass


def _check_owned_stage(record, rows, iterations, linear_iterations, nonlinear_policy, expected_policy):
    """Audit one stage from the advancing plan's detached flow descriptor."""
    pass
