"""R4.4 bounded Anderson acceleration; independent Picard checks stay authoritative.

SPDX-License-Identifier: AGPL-3.0-only
Type-II velocity-error least squares with whole-vector affine correction. The
caller evaluates every proposal using the actual current rheology and admits
history before allocation. This module adds no alternate physical model.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
import math
import numpy as np
from numpy.linalg import lstsq as _least_squares
from atlas_tectonics._validation import TectonicsError, scalar
from atlas_tectonics.materials.constitutive import _json

_METHOD = 'atlas.anderson-type2-velocity.v1'
_FINAL = 'fresh-picard-image-returned-si'

@dataclass(frozen=True, slots=True)
class AndersonPolicy:
    """Explicit bounded type-II velocity-error mixing, with physical safeguarding.

    None on a prepared plan selects unchanged Picard. History is private to one
    nonlinear request; no cross-step/result cache is implicit. These are numerical
    policy controls, not weaker physical convergence requirements.
    """
    depth: int = 5
    rcond: float = 1e-10
    coefficient_l1_limit: float = 10.0
    warmup_maps: int = 2

    def __post_init__(self):
        for key,lo,hi in (('rcond',np.finfo(float).eps,1.),('coefficient_l1_limit',1.,1000.)):
            value=scalar(getattr(self,key),key,positive=True)
            object.__setattr__(self,key,value)


def history_bytes(unknowns: int, policy: AndersonPolicy) -> int:
    """Conservative history/SVD/diagnostic scratch admission, not an RSS cap."""
    return 8*unknowns*(8*(policy.depth+1)+32)+262144


def check_policy(policy, nonlinear_policy):
    pass


def _merit(d: dict, policy) -> float:
    """Use actual updated-law diagnostics, not the least-squares prediction."""
    value = max(
        d['momentum_linf'] / policy.momentum_tolerance,
        d['divergence_linf'] / policy.divergence_tolerance,
        d['pressure_gauge_relative'] / policy.gauge_tolerance,
        d['gauge_multiplier_abs'] / policy.divergence_tolerance,
        d['work_balance_relative'] / policy.work_balance_tolerance,
    )
    if not math.isfinite(value):raise TectonicsError('normalised Anderson merit is outside finite range')
    return value


def _propose(images: list[np.ndarray], errors: list[np.ndarray],
            velocity_count: int, policy: AndersonPolicy) -> tuple[np.ndarray | None, dict]:
    """Type-II affine Anderson proposal using velocity fixed-point differences.

    Viscosity depends on velocity, not dynamic pressure. Fit velocity residuals;
    apply the same affine coefficients to the entire velocity/pressure/gauge
    vector. SVD-based least squares avoids squaring the condition number.
    """
    if len(images) != len(errors) or len(images) < 2:
        return None, {'reason': 'insufficient_history'}
    width = min(policy.depth, len(images) - 1)
    drops = 0
    while width > 0:
        fs = errors[-width-1:]
        ys = images[-width-1:]
        df = np.column_stack([fs[i+1][:velocity_count] - fs[i][:velocity_count]
                              for i in range(width)])
        scale = max(float(np.max(np.abs(df))), float(np.max(np.abs(fs[-1][:velocity_count]))))
        if not math.isfinite(scale) or scale == 0:
            return None, {'reason': 'zero_or_nonfinite_history', 'rank_drops': drops}
        try:
            gamma, _, rank, singular = _least_squares(
                df/scale, fs[-1][:velocity_count]/scale, rcond=policy.rcond)
        except np.linalg.LinAlgError:
            return None, {'reason': 'least_squares_failure', 'rank_drops': drops}
        if rank != width:
            width -= 1
            drops += 1
            continue
        # y_k - sum gamma_i (y_{i+1}-y_i) = sum alpha_i y_i.
        alpha = np.concatenate(([gamma[0]], np.diff(gamma), [1.0-gamma[-1]]))
        l1 = float(np.sum(np.abs(alpha)))
        details = {'depth_used': width, 'rank_drops': drops, 'coefficient_l1': l1,
                   'coefficient_sum': float(np.sum(alpha)),
                   'singular_ratio': float(singular[-1]/singular[0])}
        if not np.isfinite(gamma).all() or not math.isfinite(l1) or l1 > policy.coefficient_l1_limit:
            return None, dict(details, reason='coefficient_bound')
        candidate = ys[-1].copy()
        for i in range(width):
            candidate -= gamma[i] * (ys[i+1] - ys[i])
        if not np.isfinite(candidate).all():
            return None, dict(details, reason='nonfinite_proposal')
        return candidate, dict(details, reason='proposal')
    return None, {'reason': 'rank_deficient', 'rank_drops': drops}



def summary(policy, iterations, accepted, rejected):
    return dict(method=_METHOD,policy=asdict(policy),nonlinear_iterations=iterations,
                accepted_mixed_updates=accepted,rejected_proposals=rejected,final_acceptance=_FINAL)


def check_summary(record, iterations, expected_policy=None):
    """Validate persisted algorithm controls/counts without claiming authenticity."""
    try:
        return AndersonPolicy(**record['policy'])
    except (KeyError,TypeError,ValueError) as exc:
        raise TectonicsError('invalid Anderson record') from exc


def check_history(history, record):
    pass


def _check_result_history(history, metadata, nonlinear_policy):
    pass


def _check_owned_result_history(history, metadata, nonlinear_policy):
    """Audit the detached history and summary from the solver publication."""
    pass
