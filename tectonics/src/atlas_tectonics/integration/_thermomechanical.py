"""I02.2a package owner of one force-balanced thermomechanical stage. WORKING NON-CANON.

The motion root at a supplied preparation and history, with column heat taken once from that same solved state;
exact rest for zero drive; scalar stage diagnostics and the balanced steady-reference throughput. External drag
dissipation is never column heat. Moved without change from tools/check_i01_thermomechanical_motion.py, which
re-exports these same objects and keeps its fixed-geometry evolution, oracles, deterministic test deadline, case
loading and campaign.
SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

import math
import time

import numpy as np

from atlas_tectonics.integration.heat import _heat as heat
from . import _motion as motion
from . import _weakening as weakening

REST = dict(rate=0., velocity_m_s=0., x=None, force=0., drive_power_w_m=0., drag_power_w_m=0., creep_power_w_m=0.,
            plastic_power_w_m=0., work=0., creep_work=0., plastic_work=0., heat=0., stored=0., force_relative=0.,
            power_relative=0., evaluations=0, iterations=0)


def expired(deadline):
    return deadline is not None and time.perf_counter() > deadline


def ratio(residual, scale):
    """|residual|/|scale|. A zero account (rest) reports its absolute residual, which must then be zero."""
    return abs(residual)/abs(scale) if scale else abs(residual)


def departure(theta0, size):
    theta = np.asarray(theta0)
    return theta.astype(float)


# ----------------------------------------------------------------------------- one force-balanced stage

def stage(prep, law, kappa, drive, fractions, *, warm=None, deadline=None):
    """Solve F = D v + F_column(v/width, kappa) at this preparation, then take heat from that same state.

    heat.deposit uses the stress and rates from motion.solve to give W/m^2 per control volume,
    including quadrature width. Zero drive gives exact rest, zero source and zero history rate.
    ``warm`` is an initial guess only.
    """
    root = motion.solve(prep, law, kappa, drive, warm=warm, deadline=deadline)
    if root["rate"] == 0:
        zero = weakening.frozen(np.zeros(prep.size))
        return dict(REST, source=zero, kdot=zero, plastic_rate=zero)
    solved = heat.deposit(prep, root, fractions)
    return {name: solved[name] for name in (*REST, "source", "kdot", "plastic_rate")}


def note(stats, s):
    """Scalar diagnostics of one committed stage; no per-stage history is retained."""
    stats["max_force_relative"] = max(stats["max_force_relative"], s["force_relative"])
    stats["max_power_relative"] = max(stats["max_power_relative"], s["power_relative"])
    stats["min_source_w_m2"] = min(stats["min_source_w_m2"], float(np.min(s["source"])))
    stats["min_dissipation_w_m"] = min(stats["min_dissipation_w_m"], s["drag_power_w_m"], s["creep_power_w_m"],
                                       s["plastic_power_w_m"])
    stats["evaluations"] += s["evaluations"]
    stats["iterations"] += s["iterations"]
    stats["stages"] += 1


def reference_throughput(thermal, elapsed):
    """Balanced steady-reference fluxes (radiogenic throughput), reported apart from the departure accounts."""
    top, bottom = thermal.boundary_temperature
    g_top, g_bot = thermal.boundary_conductance
    out = g_top*(float(thermal.steady_k[0])-top) if top is not None else 0.
    into = g_bot*(bottom-float(thermal.steady_k[-1])) if bottom is not None else 0.
    radiogenic = math.fsum(thermal.radiogenic)
    return dict(surface_outflow_w_m2=out, basal_inflow_w_m2=into, radiogenic_w_m2=radiogenic,
                balance_relative=ratio(out-into-radiogenic, abs(out)+abs(into)+abs(radiogenic)), elapsed_s=elapsed,
                surface_outflow_j_m2=out*elapsed, basal_inflow_j_m2=into*elapsed, radiogenic_j_m2=radiogenic*elapsed)
