"""I02.2a package owner of the I01 evolving-weakening column response. WORKING NON-CANON.

A laterally uniform, coaxial plane-strain column: per-point creep/plasticity coefficients prepared through the column
kernel, the ASPECT-form weakening law on raw engineering plastic history, and the vectorised safeguarded stress solve
with its force/work sums. Moved without change from tools/check_i01_weakening.py, which re-exports these same objects
and keeps its own rate/force evolution, envelopes, oracles, case loading and campaign. No localisation, rupture,
necking or breakup.
SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import time

import numpy as np

from . import _column as column

LITHOSTATIC, SUPPLIED = "lithostatic_vertical", "supplied_mean"
COMMON_LAYER_KEYS = {"name", "thickness_m", "temperature_k", "pore_pressure_pa", "grain_m",
                     "cohesion_pa", "friction_rad", "plastic_viscosity_pa_s", "creep"}
LAYER_KEYS = {LITHOSTATIC: COMMON_LAYER_KEYS | {"density_kg_m3"},
              SUPPLIED: COMMON_LAYER_KEYS | {"mean_pressure_pa"}}
CREEP_KEYS = {"a", "n", "energy_j_mol", "volume_m3_mol", "grain_exponent"}
TOL = column.POLICY["rate_relative_tolerance"]
number = column.number


def positive(value, name):
    return number(value, name, positive=True)


def check_deadline(deadline):
    if deadline is not None and time.perf_counter() > deadline:
        raise RuntimeError("cooperative time budget exhausted; nothing further committed")


# ----------------------------------------------------------------------------- inputs

@dataclass(frozen=True)
class WeakeningLaw:
    """ASPECT-form linear interval law on raw engineering plastic shear.

    lambda = 1 - (1 - f) clip((kappa - start)/(end - start), 0, 1);
    C = C0 lambda_C, phi = phi0 lambda_phi. Factors of 1 switch weakening off exactly.
    """
    start: float
    end: float
    cohesion_factor: float
    friction_factor: float

    def __post_init__(self):
        for key in ("start", "end", "cohesion_factor", "friction_factor"):
            object.__setattr__(self, key, number(getattr(self, key), key, nonnegative=True))
        if not self.start < self.end:
            raise ValueError("weakening interval end must exceed its start")
        if not (0 < self.cohesion_factor <= 1 and 0 < self.friction_factor <= 1):
            raise ValueError("weakening factors must lie in (0, 1]; no strengthening or zero strength")

    @classmethod
    def from_spec(cls, spec):
        interval = spec["interval_engineering"]
        return cls(interval[0], interval[1], spec["cohesion_factor"], spec["friction_factor"])

    def factors(self, kappa):
        fraction = np.clip((kappa-self.start)/(self.end-self.start), 0., 1.)
        return 1.-(1.-self.cohesion_factor)*fraction, 1.-(1.-self.friction_factor)*fraction

    def certify(self, prep):
        """Yield must be non-increasing in history for every admissible effective pressure.

        dY/du at P_eff=0 is worst: require phi0 (1-f_phi) tan(phi0) <= 1-f_C where C0 > 0.
        """
        risky = prep.plastic & (prep.cohesion_pa > 0) & (
            prep.friction_rad*(1.-self.friction_factor)*np.tan(prep.friction_rad) > 1.-self.cohesion_factor)
        if np.any(risky):
            raise ValueError("weakening law can raise near-surface yield; history monotonicity not certified")
        return True


def validate_creep(law):
    return column.Creep(**law)


def validate_layers(layers, closure):
    if closure not in LAYER_KEYS:
        raise ValueError("unsupported pressure closure")
    for layer in layers:
        if closure == LITHOSTATIC:
            positive(layer["density_kg_m3"], "density")
    return layers


def fingerprint(layers, order, closure, gravity):
    text = json.dumps(dict(layers=layers, order=order, closure=closure, gravity=gravity),
                      sort_keys=True, allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def frozen(values, dtype=float):
    out = np.asarray(values, dtype=dtype)
    # A flag on an owning array can be reversed, invalidating fingerprint reuse.
    return np.frombuffer(out.tobytes(), dtype=out.dtype).reshape(out.shape)


@dataclass(frozen=True, eq=False)
class PreparedColumn:
    """Immutable per-point coefficients; valid only while its fingerprinted inputs are unchanged."""
    closure: str
    order: int
    fingerprint: str
    thickness_m: float
    layer: np.ndarray
    depth_m: np.ndarray
    weight: np.ndarray
    temperature_k: np.ndarray
    reference_pa: np.ndarray        # lithostatic vertical stress, or supplied mean pressure
    pore_pa: np.ndarray
    density: np.ndarray
    cohesion_pa: np.ndarray
    friction_rad: np.ndarray
    log_c: np.ndarray               # kernel coefficients at reference_pa, padded with -inf
    exponent: np.ndarray
    volume: np.ndarray
    volume_rt: np.ndarray           # V/(R T) for the lithostatic pressure feedback, else 0
    active: np.ndarray
    eta: np.ndarray                 # plastic viscosity; 1 where no plastic branch
    plastic: np.ndarray
    layer_inputs: tuple

    @property
    def size(self):
        return int(self.weight.size)


def prepare(layers, order, *, closure, gravity=None):
    """Prepare through the read-only column kernel: identical quadrature and creep coefficients."""
    g = positive(gravity, "gravity") if closure == LITHOSTATIC else None
    kernel_layers, top = [], 0.
    for layer in layers:
        k = {key: layer[key] for key in COMMON_LAYER_KEYS - {"name"}}
        if closure == LITHOSTATIC:
            bottom = top+number(layer["density_kg_m3"], "density")*g*number(layer["thickness_m"], "thickness")
            k["mean_pressure_pa"] = [top, bottom]
            top = bottom
        else:
            k["mean_pressure_pa"] = layer["mean_pressure_pa"]
        kernel_layers.append(k)
    kernel = column.Column(kernel_layers, order)
    nodes, _ = np.polynomial.legendre.leggauss(order)
    width = max(len(layer["creep"]) for layer in layers)
    rows, index, depth_top, inputs = [], 0, 0., []
    for li, (layer, k) in enumerate(zip(layers, kernel_layers)):
        t0, t1 = (number(v, "temperature", positive=True) for v in k["temperature_k"])
        p0, p1 = (number(v, "pressure", nonnegative=True) for v in k["mean_pressure_pa"])
        w0, w1 = (number(v, "pore pressure", nonnegative=True) for v in k["pore_pressure_pa"])
        c0, phi = number(k["cohesion_pa"], "cohesion"), number(k["friction_rad"], "friction")
        h = number(k["thickness_m"], "thickness")
        mechanisms = tuple(column.Creep(**law) for law in k["creep"])
        eta = k["plastic_viscosity_pa_s"]
        inputs.append((mechanisms, number(k["grain_m"], "grain"), None if eta is None else float(eta)))
        for node in nodes:
            weight, law = kernel.points[index]
            index += 1
            f = (float(node)+1)/2
            t, p, pore = t0*(1-f)+t1*f, p0*(1-f)+p1*f, w0*(1-f)+w1*f
            pad = width-len(mechanisms)
            volumes = [m.volume_m3_mol for m in mechanisms]+[0.]*pad
            rows.append(dict(
                layer=li, depth=depth_top+f*h, weight=weight, t=t, p=p, pore=pore,
                rho=float(layer["density_kg_m3"]) if closure == LITHOSTATIC else math.nan,
                c0=c0, phi=phi, log_c=list(law.log_coefficients)+[-math.inf]*pad,
                n=list(law.exponents)+[1.]*pad, volume=volumes,
                vrt=[v/(column.R*t) if closure == LITHOSTATIC else 0. for v in volumes],
                active=[True]*len(mechanisms)+[False]*pad,
                eta=1. if law.plastic_viscosity_pa_s is None else law.plastic_viscosity_pa_s,
                plastic=law.plastic_viscosity_pa_s is not None))
        depth_top += h
    col = lambda key, dtype=float: frozen([r[key] for r in rows], dtype)
    return PreparedColumn(
        closure=closure, order=order, fingerprint=fingerprint(layers, order, closure, g),
        thickness_m=kernel.thickness_m, layer=col("layer", int), depth_m=col("depth"), weight=col("weight"),
        temperature_k=col("t"), reference_pa=col("p"), pore_pa=col("pore"), density=col("rho"),
        cohesion_pa=col("c0"), friction_rad=col("phi"), log_c=col("log_c"), exponent=col("n"),
        volume=col("volume"), volume_rt=col("vrt"), active=col("active", bool), eta=col("eta"),
        plastic=col("plastic", bool), layer_inputs=tuple(inputs))


def history_array(prep, kappa):
    kappa = np.asarray(kappa)
    return np.asarray(kappa, dtype=float)


# ----------------------------------------------------------------------------- constitutive response

def _evaluate(prep, x, le, sign, cc, sp, inv, *, stress=None, base=None):
    """Scaled total rate/e and its log-stress derivative at every point; no clipping.

    ``base`` may carry the caller's already computed reference_pa-pore_pa (the same elementwise subtraction).
    """
    s = np.exp(x) if stress is None else stress
    expo = prep.log_c+prep.exponent*x[:, None]-le
    litho = prep.closure == LITHOSTATIC
    if litho:
        expo = expo+sign*prep.volume_rt*s[:, None]
    if np.any(expo[prep.active] > 700.):
        raise ValueError("stress outside bounded representable support")
    scaled = np.exp(expo)                                  # padded mechanisms give exp(-inf)=0
    creep = scaled.sum(axis=1)
    slope = prep.exponent+sign*prep.volume_rt*s[:, None] if litho else prep.exponent
    dcreep = (scaled*slope).sum(axis=1)
    if base is None:
        base = prep.reference_pa-prep.pore_pa
    if litho:
        effective = base-sign*s
        y = cc+np.maximum(effective, 0.)*sp
        dy = np.where(effective > 0, -sign*sp, 0.)
    else:
        y = cc+np.maximum(base, 0.)*sp
        dy = 0.
    over = s-y
    yielding = prep.plastic & (over > 0)
    plastic = np.where(yielding, over*inv, 0.)
    dplastic = np.where(yielding, s*(1.-dy)*inv, 0.)
    return dict(s=s, creep=creep, plastic=plastic, total=creep+plastic, derivative=dcreep+dplastic,
                yield_pa=y)


def _refine_stress(prep, x, lo, hi, out, le, sign, cc, sp, inv, remaining, base=None):
    """Finish a stalled log root in stress, within the original bracket and iteration budget.

    Adjacent log-stress floats can map to stresses tens of stress ulps apart. Near a plastic yield surface that
    spacing can exceed the fixed rate tolerance even though a stress inside the bracket resolves the same root.
    Evaluate the same law at that stress directly; log(stress) is still used for the creep powers.

    At slow rates one step of the stress itself moves the plastic rate by more than TOL. The root then lies between two
    neighbouring stresses, and the upper one, which yields, is the answer to the last digit. Its overstress s - Y has
    lost its digits, so the plastic rate is what creep leaves of the total. Any other point must meet TOL.
    """
    lo, hi, stress = np.exp(lo), np.exp(hi), out["s"]
    for used in range(1, remaining+1):
        residual = out["total"]-1.
        open_ = np.abs(residual) > TOL
        hi = np.where(open_ & (residual > 0), stress, hi)
        lo = np.where(open_ & (residual <= 0), stress, lo)
        settled = open_ & (np.nextafter(lo, hi) >= hi) & (out["plastic"] > 0) & (residual > 0)
        if np.all(settled | ~open_):
            out["plastic"] = np.where(settled, np.maximum(1.-out["creep"], 0.), out["plastic"])
            return x, out, used
        # A step or a midpoint may round back to the same stress. Try the neighbouring stress in the required direction;
        # unlike the log neighbour it may still satisfy TOL. If even stress cannot move, keep the explicit refusal.
        beside = np.nextafter(stress, np.where(residual > 0, lo, hi))
        trial = stress-residual*stress/out["derivative"]
        # Below yield the slope is creep's alone and says nothing about a plastic root: go to the yield stress.
        trial = np.where(prep.plastic & (residual <= 0) & (out["plastic"] == 0),
                         np.nextafter(out["yield_pa"], np.inf), trial)
        trial = np.where(trial == stress, beside, trial)
        candidate = np.where((trial > lo) & (trial < hi), trial, lo+(hi-lo)/2)
        candidate = np.where(open_ & (candidate == stress), beside, candidate)
        candidate = np.where(settled, stress, candidate)
        if np.any(open_ & ~settled & (candidate == stress)):
            raise ValueError("stress resolution exhausted before convergence")
        stress = np.where(open_, candidate, stress)
        x = np.where(open_, np.log(stress), x)
        out = _evaluate(prep, x, le, sign, cc, sp, inv, stress=stress, base=base)
        if np.all(np.abs(out["total"]-1.) <= TOL):
            return x, out, used
    raise ValueError("vectorised creep/plasticity solve did not converge")


def _yield_terms(prep, factors):
    """Weakened cohesion cc and friction sine sp of the yield surface Y = cc + max(P_eff, 0) sp."""
    lam_c, lam_f = factors
    friction = prep.friction_rad*lam_f
    return prep.cohesion_pa*lam_c*np.cos(friction), np.sin(friction)


def _plastic_inv(prep, le):
    """Inverse plastic viscosity scaled by the rate e = exp(le); zero where no point yields."""
    return np.where(prep.plastic, np.exp(-math.log(2)-np.log(prep.eta)-le), 0.)


def _yield_bounds(prep, le, cc, sp):
    """inv, the initial log-stress bracket (lo, hi) and base = reference_pa-pore_pa; caller sets np.errstate."""
    inv = _plastic_inv(prep, le)
    hi = np.where(prep.active, (le-prep.log_c)/prep.exponent, np.inf).min(axis=1)
    base = prep.reference_pa-prep.pore_pa
    y0 = cc+np.maximum(base, 0.)*sp
    plastic_bound = np.logaddexp(math.log(2)+np.log(prep.eta)+le, np.log(y0))
    hi = np.where(prep.plastic, np.minimum(hi, plastic_bound), hi)
    lo = hi-np.log(prep.active.sum(axis=1)+prep.plastic)
    if not (np.all(np.isfinite(lo)) and np.all(np.isfinite(hi)) and lo.min() > -700 and hi.max() < 700):
        raise ValueError("stress outside bounded representable support")
    return inv, lo, hi, base


def _bracket(prep, lo, hi, le, sign, cc, sp, inv, base):
    """The log-stress bracket (lo, hi) of the root, from the kernel's own; caller sets np.errstate.

    Compression (sign < 0) raises the pressure with the stress, so a creep mechanism with an activation volume is
    fastest at s = n R T/(-sign V) and slows beyond it. The root is below the first such crest if the rate is reached
    there. If no stress up to the plastic limit lets creep carry the rate, the point yields: it has one root, between
    the crest and that limit. Anything else could have several roots and is refused.
    """
    rise = -sign*prep.volume_rt
    peak = np.where(prep.active & (rise > 0), prep.exponent/rise, np.inf)
    crest = np.log(peak.min(axis=1))-1e-12
    hi = np.minimum(hi, crest)
    lo = np.minimum(lo, hi)
    for _ in range(64):
        short = _evaluate(prep, hi, le, sign, cc, sp, inv, base=base)["total"] < 1.
        if not np.any(short & (hi < crest)):
            break
        hi = np.where(short, np.minimum(hi+math.log(2), crest), hi)
    else:
        raise ValueError("no upper stress bracket within the supported range")
    if short.any():
        hardening = 1.+min(sign, 0.)*sp                        # d(s - Y)/ds
        limit = (cc+np.maximum(base, 0.)*sp+1./inv)/hardening*(1.+1e-14)
        fastest = np.minimum(peak, limit[:, None])
        creep = np.exp(prep.log_c+prep.exponent*np.log(fastest)-le-rise*fastest)
        yields = prep.plastic & (creep.sum(axis=1) < 1.) & ((creep*rise).sum(axis=1) < inv*hardening)
        if not np.all(yields | ~short):
            raise ValueError("creep rate is not monotone in stress under the compressive pressure closure")
        lo, hi = np.where(short, hi, lo), np.where(short, np.log(limit), hi)
    for _ in range(64):
        long = _evaluate(prep, lo, le, sign, cc, sp, inv, base=base)["total"] > 1.
        if not long.any():
            return lo, hi
        lo = np.where(long, lo-math.log(2), lo)
    raise ValueError("no lower stress bracket within the supported range")


def stresses(prep, factors, rate, guess=None):
    """Vectorised safeguarded Newton in log stress, one independent root per material point."""
    rate = number(rate, "signed axial rate")
    if rate == 0:
        raise ValueError("a nonzero axial rate is required")
    e, sign = abs(rate), math.copysign(1., rate)
    le = math.log(e)
    cc, sp = _yield_terms(prep, factors)
    with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
        inv, lo, hi, base = _yield_bounds(prep, le, cc, sp)
        lo, hi = _bracket(prep, lo, hi, le, sign, cc, sp, inv, base)
        x = hi.copy() if guess is None else np.where((guess > lo) & (guess < hi), guess, hi)
        done = np.zeros(prep.size, dtype=bool)
        for iteration in range(column.POLICY["iterations"]):
            out = _evaluate(prep, x, le, sign, cc, sp, inv, base=base)
            residual = out["total"]-1.
            done |= np.abs(residual) <= TOL
            if done.all():
                break
            open_ = ~done
            hi = np.where(open_ & (residual > 0), x, hi)
            lo = np.where(open_ & (residual <= 0), x, lo)
            trial = x-np.log(out["total"])/(out["derivative"]/out["total"])
            candidate = np.where((trial > lo) & (trial < hi), trial, (lo+hi)/2)
            if np.any(open_ & (candidate == x)):
                x, out, extra = _refine_stress(prep, x, lo, hi, out, le, sign, cc, sp, inv,
                                                column.POLICY["iterations"]-iteration-1, base=base)
                iteration += extra
                break
            x = np.where(open_, candidate, x)
        else:
            raise ValueError("vectorised creep/plasticity solve did not converge")
    s = out["s"]
    tangent = s/(e*out["derivative"])
    if not np.all(np.isfinite(tangent) & (tangent > 0)):
        raise ValueError("constitutive tangent not representable")
    return dict(x=x, stress=s, creep_rate=e*out["creep"], plastic_rate=e*out["plastic"],
                yield_pa=out["yield_pa"], tangent=tangent, iterations=iteration+1)


def respond(prep, law, kappa, rate, guess=None):
    """Column resistance for a supplied state and signed axial rate a.

    F = sign(a) 2 sum(w s) [N/m]; W = a F = creep + plastic [W/m^2];
    dF/da = 2 sum(w ds/de) > 0; kdot = 2 e_p [1/s], engineering plastic shear.
    """
    kappa = history_array(prep, kappa)
    local = stresses(prep, law.factors(kappa), rate, guess)
    w, s = prep.weight, local["stress"]
    force = math.copysign(math.fsum(2*w*s), rate)
    work = force*rate
    creep_work = math.fsum(2*w*s*local["creep_rate"])
    plastic_work = math.fsum(2*w*s*local["plastic_rate"])
    residual = abs(creep_work+plastic_work-work)/work
    return dict(rate=rate, force=force, dforce=math.fsum(2*w*local["tangent"]), work=work,
                creep_work=creep_work, plastic_work=plastic_work, work_residual=residual,
                stress=s, x=local["x"], kdot=2*local["plastic_rate"], plastic_rate=local["plastic_rate"],
                yield_pa=local["yield_pa"], iterations=local["iterations"])
