"""Automatic selection of optional exact-interface and fixed-wall workers.

Scheduling only. The decision uses elapsed-time observations bound to the
current source, machine and numerical settings; a worker result still enters
only through the unchanged funded adoption after the serial prefix, so the
issued bytes are those of the serial path. Unknown, stale or cheap work stays
serial, and so does any plan whose predicted saving does not pay for the
worker start-up it costs.

The first decision is made from estimates and machine/ledger hints alone: no
lease, execution context, directory or support decode, so a serial answer
leaves the workflow ledger untouched. Only a plan that passes is funded, and
its candidates are then screened exactly before anything is launched. Nothing
here raises an Exception into the scientific path: every failure is a recorded
reason to stay serial. Policies, estimates, timings and decisions never enter
an issued record, a receipt row, a measure or any identity.

Both passes of the exterior router also carry a rolling batch schedule
(atlas_shared.execution.schedule). Its threshold is applied to the eligible work
expected in the whole pass, not to one lookahead window: the schedule reads a
bounded distance ahead, groups upcoming requests into cost-targeted batches
and gives each batch to one one-shot worker. Classes here supply its
estimates, its gates, its session and its report. The first lookahead for single-contact
dispatch also uses the shared cost model.
SPDX-License-Identifier: AGPL-3.0-only
"""
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass, fields, replace
from itertools import islice
import json
import math
import os
import re
from time import perf_counter, process_time

from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics._private.integration.parallel.interface_worker_selection import (
    ALE_CHILD_BYTES, PARENT_FIXED_EXTRA)
from . import dispatch as D
from . import profile as PF
from atlas_shared.execution import schedule as RB
from atlas_shared.execution import budgets as R
from atlas_shared.execution import profiling
from atlas_tectonics.integration.parallel.binding import BATCH_LIMIT
from atlas_shared.execution.owner import nodes_for
from atlas_tectonics.integration.parallel.results import MOMENTS, raw_capacity
from atlas_shared.machine import resources_monitor as MON
from atlas_shared.machine import resources_gate as RG

schedule = RB.schedule
_own = RB.own_estimate

DECISION_SCHEMA = 'atlas.interface-parallel-decision.v1'
MODES = ('auto', 'serial', 'off')
MAX_TIMEOUT_SECONDS = 1800.0
MAX_HORIZON = 1 << 16
SLOWEST = 16    # longest fixed-wall measures named in one call's report
OWN_WORK = 0.001    # seconds of a schedule's own work inside a contact's timing that spoil it as an observation
PERMANENT_GATES = frozenset({'psutil'})    # machine-gate refusals that no later look can pass: the open stops
_SCREENED = (('decided', 'an exact shortcut decides it'), ('refused', 'the exact screen was refused'),
             ('oversize', 'its support is too large for the worker transport'))
# Where something that reads like a file-system path starts: a drive, a word
# holding a backslash, a home-relative name or an absolute POSIX name. It is
# cut from there to the end of its line.
_PATHLIKE = r'(?:[A-Za-z]:[\\/]|\S*\\|~/|(?<![\w.<])/(?=[^\s/]+/)).*'


def _real(value, low, high=math.inf):
    # An integer beyond float range is refused here, not by an OverflowError from math.isfinite.
    if type(value) is int:
        return low <= value <= min(high, 1e300)
    return type(value) is float and math.isfinite(value) and low <= value <= high


def _whole(value, low, high=None):
    return type(value) is int and value >= low and (high is None or value <= high)


def _first(row):
    return row[0]


DEFAULT_BATCH_SECONDS = 20.0
DEFAULT_BATCH_JOBS = 512
DEFAULT_MINIMUM_SECONDS = 120.0
KEPT_INTERFACE_BATCH_SECONDS = 10.0
KEPT_END_VOLUME_BATCH_SECONDS = 4.0
KEPT_END_VOLUME_MINIMUM_SECONDS = 8.0
DEFAULT_HORIZON = 4096
KEPT_WALL_HORIZON = 16384
KEPT_WALL_BATCH_SECONDS = 4.0
RESCREEN_PER_STEP = 32     # waiting walls looked at again before each of the parent's own
# Trial fallback estimates used only when no sibling family has a measured figure.
_COLD_START_FALLBACK = 3.0
_WARM_START_FALLBACK = 0.5
_HAND_FALLBACK = 0.05
_FALLBACK_FAMILIES = ('endpoint-volume', 'wall', 'interface')


def _adaptive_default(policy):
    """True when kept rolling passes replace the default 120 s floor with adaptive pricing."""
    return policy.keep_workers and policy.minimum_seconds == DEFAULT_MINIMUM_SECONDS


def _batch_target(policy, family):
    # Explicit default values also select the family's kept-worker target.
    if policy.keep_workers and policy.batch_seconds == DEFAULT_BATCH_SECONDS:
        if family == 'interface':
            return KEPT_INTERFACE_BATCH_SECONDS
        if family == 'wall':
            return KEPT_WALL_BATCH_SECONDS
    return policy.batch_seconds


@dataclass(frozen=True, slots=True)
class InterfaceParallelPolicy:
    """Execution only: no field changes an equation, tolerance, record or result.

    mode 'auto' observes, estimates and dispatches when that is justified;
    'serial' observes and reports but never dispatches; 'off' is the previous
    code path with no selection machinery at all. minimum_seconds is the
    conservative serial seconds of eligible work the lookahead must hold;
    minimum_job_seconds an optional per-contact floor (120 restores the
    earlier rule). workers is 1 to 6 (rolling batches; the single-contact
    planner still dispatches at most 2). A class needs minimum_samples integrator
    observations before it yields an estimate. A worker's start, the
    parent's hand-over, a worker's slow-down against its estimate and the
    parent's own slow-down while a worker is alive are measured
    (machine_resources_monitor), and a plan must save benefit_ratio times the overhead
    it pays. child_bytes and
    predicate_units are the worker envelope, screen_bytes and screen_units the
    scratch of one exact screen. timeout_seconds is the ceiling of a plan's
    worker timeout, 4 times the high estimate plus the start-up and at least
    120 s; a contact whose worker is itself modelled to need longer than that
    (start-up plus its measured slow-down times its high estimate) is never dispatched.
    ram_reserve_bytes of physical memory must remain free, the parent keeps
    one free core beside its workers, and the optional envelope may use
    budget_fraction of what the budget has available. profile_path is an
    optional observation store outside the source tree; use_exact admits
    identical earlier requests.

    batch_seconds is the expected integrator seconds one worker batch of the
    rolling schedule is cut at; None leaves both passes to the single-contact
    rule alone. It is also the worker's time box for a wall, interface or end-only volume batch:
    past it the worker starts no further member and returns the rest, which
    the schedule sends out again or leaves to the parent. Kept interface workers use 10 seconds for the standard
    20-second setting, including an explicit 20. Kept wall workers use
    4 seconds for their standard 20-second setting, and kept end-only volume
    passes 4 seconds and 8 minimum seconds for their standard settings. On the
    other kept rolling passes the standard 120-second minimum_seconds,
    including an explicit 120, starts workers on the saving expected after
    their start and hand-over instead of on a fixed minimum. Other values, and
    keep_workers=False, keep the fixed minimum.
    batch_jobs bounds the requests of one batch and horizon the
    requests a pass may read ahead of its parent. The rolling schedule applies
    minimum_seconds to the eligible work it expects in the whole pass, and
    rates the parent's own stretches beside its workers. keep_workers keeps each batch worker for the session's
    life, one batch at a time; False is the one-shot worker.
    """
    mode: str = 'auto'
    minimum_seconds: float = DEFAULT_MINIMUM_SECONDS
    minimum_job_seconds: object = None
    workers: int = 2
    lookahead: int = 64
    minimum_samples: int = 5
    benefit_ratio: float = 1.0
    child_bytes: int = 512 << 20
    predicate_units: int = 1 << 34
    timeout_seconds: float = 1800.0
    ram_reserve_bytes: int = RG.RESERVE_BYTES
    budget_fraction: float = 0.5
    screen_bytes: int = 8 << 20
    screen_units: int = 65536
    profile_path: object = None
    use_exact: bool = True
    batch_seconds: object = DEFAULT_BATCH_SECONDS
    batch_jobs: int = DEFAULT_BATCH_JOBS
    horizon: int = DEFAULT_HORIZON
    keep_workers: bool = False
    stage: str | None = None
    parent_peaks: tuple[int, int] | None = None
    rss_cap_bytes: int | None = None
    phase_parent_peak_bytes: int | None = None

    def __post_init__(self):
        if (not _real(self.minimum_seconds, 0) or not _real(self.benefit_ratio, 0)
                or self.minimum_job_seconds is not None and not _real(self.minimum_job_seconds, 0)):
            raise ValueError('finite nonnegative timing policy required')
        if not _real(self.timeout_seconds, 0, MAX_TIMEOUT_SECONDS) or not self.timeout_seconds:
            raise ValueError('worker timeout must be positive and at most 1800 seconds')
        if not _real(self.budget_fraction, 0, 1) or not self.budget_fraction:
            raise ValueError('budget fraction must lie in (0, 1]')
        if (not _whole(self.workers, 1) or not _whole(self.lookahead, 1, D.SCAN_LIMIT)
                or not _whole(self.minimum_samples, 1)):
            raise ValueError('a positive worker count, a lookahead within the scan limit and a positive sample count '
                             'required')
        if (not _whole(self.child_bytes, 1) or not _whole(self.predicate_units, 1)
                or not _whole(self.ram_reserve_bytes, 0) or not _whole(self.screen_units, 1)
                or not _whole(self.screen_bytes, 1, D.PARENT_STORAGE//4)):
            raise ValueError('positive integer envelopes required; the screen scratch lies inside parent storage')
        if (self.batch_seconds is not None and (not _real(self.batch_seconds, 0) or not self.batch_seconds)
                or not _whole(self.batch_jobs, 1, BATCH_LIMIT)
                or not _whole(self.horizon, self.batch_jobs, MAX_HORIZON)):
            raise ValueError('a positive batch target or None, a batch within the binding limit and a '
                             'horizon of at least one batch required')
        if self.stage is not None and (type(self.stage) is not str or self.stage not in RG.STAGES):
            raise ValueError('stage must be None or one of ' + ', '.join(RG.STAGES))
        if self.parent_peaks is not None:
            if (type(self.parent_peaks) not in (tuple, list) or len(self.parent_peaks) != 2
                    or any(type(v) is not int or v < 0 for v in self.parent_peaks)):
                raise ValueError('parent_peaks must be a pair of nonnegative integers')
            if type(self.parent_peaks) is list:
                object.__setattr__(self, 'parent_peaks', tuple(self.parent_peaks))
        for field_name in ('rss_cap_bytes', 'phase_parent_peak_bytes'):
            value = getattr(self, field_name)
            if value is not None and not _whole(value, 0):
                raise ValueError(field_name+' must be a nonnegative integer or None')


DEFAULT_POLICY = InterfaceParallelPolicy()
ALE_DEFAULT_POLICY = replace(DEFAULT_POLICY, child_bytes=ALE_CHILD_BYTES)


def _root_budget_max(budget):
    while budget._parent is not None:
        budget = budget._parent
    return budget.max_bytes


def stage_worker_ceiling(chosen, cores, stage):
    """Maximum worker count for a stage given the machine setting and counted cores."""
    return (chosen['widths'].get(stage) or max(1, cores-1)) if chosen['mode'] == 'manual' else max(1, cores-1)


def _requested_workers(policy, chosen, cores):
    """The count admission starts from: the stage's own where the policy names one, else the policy's."""
    if policy.stage is not None and policy.mode == 'auto':
        return stage_worker_ceiling(chosen, cores, policy.stage)
    return policy.workers


def requested_workers(policy):
    """The count a pass asks its own gate for now, and whether it was set by hand (manual mode)."""
    machine = MON.reading(load=0)
    chosen = RG.setting(machine)
    return _requested_workers(policy, chosen, RG.run_cores(machine, chosen)[0]), chosen['mode'] == 'manual'


def unstarted(policy, admitted):
    """In set (manual) mode, the tail of a report that a pass started no workers; empty in adaptive mode."""
    requested, by_hand = requested_workers(policy)
    return '; %d of %d requested workers admitted, none started' % (admitted, requested) if by_hand else ''


def _structural_ceiling(policy, budget, machine, chosen):
    if policy.stage is None or policy.mode != 'auto':
        return policy.workers
    cores, _ = RG.run_cores(machine, chosen)
    ceiling = stage_worker_ceiling(chosen, cores, policy.stage)
    if policy.parent_peaks is not None:
        _, logical_peak = policy.parent_peaks
        one = policy.child_bytes+D.CHILD_BASELINE
        fixed = D.PARENT_STORAGE+8192+256*len(nodes_for((budget,)))
        free_bytes = max(0, _root_budget_max(budget)-logical_peak)
        ceiling = max(1, RG.step_down(ceiling, lambda n: fixed+n*(one+raw_capacity(0)) <= policy.budget_fraction*free_bytes))
    return ceiling


def _stored(rows):
    """(start, hand-over) stored in these dispatch rows: the medians of the worker starts and of the parents'
    hand-over seconds; None for a figure none is stored for."""
    starts = [row[0] for row in rows if row[0] is not None]
    hands = [row[4] for row in rows if len(row) == 5 and row[4] is not None]
    return (MON.median(starts) if starts else None), (MON.median(hands) if hands else None)


def _save_samples(store):
    """The machine's measured samples are saved beside the profile, when the profile is."""
    if store['path'] is not None:
        MON.save_store(os.path.dirname(store['path']))


def class_estimate(row, minimum_samples):
    """Conservative seconds of one class row, or None while it is unknown.

    low is the lower quartile (an order statistic, never interpolated above a
    sample), mid the median and high 1.25 times the maximum of the kept
    integrator seconds; share is the observed fraction of contacts that
    reached the integrator. A class seen at least minimum_samples times and
    only ever as an exact shortcut is known and costs nothing.
    """
    integrator, shortcut = row['integrator'], row['shortcut']
    seconds = sorted(sample[0] for sample in row['samples'])
    if integrator >= minimum_samples and len(seconds) >= min(minimum_samples, PF.MAX_SAMPLES):
        return dict(basis='class', low=seconds[(len(seconds)-1)//4], mid=MON.median(seconds),
                    high=1.25*seconds[-1], samples=integrator, share=integrator/(integrator+shortcut))
    if not integrator and shortcut >= minimum_samples:
        return dict(basis='class', low=0.0, mid=0.0, high=0.0, samples=shortcut, share=0.0)
    return None


def exact_estimate(row):
    """Estimate from one earlier observation of the identical request."""
    if row[0] != 'integrator':
        return dict(basis='exact-request', low=0.0, mid=0.0, high=0.0, samples=1, share=0.0)
    return dict(basis='exact-request', low=0.8*row[1], mid=row[1], high=1.25*row[1], samples=1, share=1.0)


def _public(text):
    """An error text as the decision record may carry it: bounded, and naming no path.

    A decision is printed and saved beside a run's artifacts, and a worker's
    stderr or an OSError names directories of this machine. The first line
    and, of a longer text such as a traceback, its last line are kept;
    whatever reads like a path is cut to the end of its line. The complete
    text stays where it was raised and on the session's ``last_error``.
    """
    lines = [line.strip() for line in str(text).splitlines() if line.strip()]
    if len(lines) > 2:
        lines = [lines[0], lines[-1]]
    # Each line is bounded before it is searched: more than the record keeps is never needed.
    return ' ... '.join(re.sub(_PATHLIKE, '<path>', line[:1000]) for line in lines)[:400]


def _text(error):
    return _public('%s: %s' % (type(error).__name__, error))


class _Observer:
    """Per-call timing observer of the ALE router: observation, never control.

    Every hook swallows its own Exception and switches the observer off after
    the first one. Hooks read ``measured``, the issued row, and never change
    it. A contact adopted from a worker, one that waited for a worker, and one
    timed beside a running worker are not serial observations.
    """
    def __init__(self, leaves, bucket, limit):
        self.session = self.components = self.boxes = self.error = self._offered = None
        self.walls = {}
        self._off = False
        self._leaves, self._bucket, self._limit = leaves, bucket, limit
        self._wall, self._routes, self._classes, self._exact, self._phases = [0, 0.0, 0, 0.0], {}, {}, [], {}
        self._slow, self._floor = [], 0.0
        self._window = [0, 0.0, 0, 0.0]
        self._calls = self._kept = self._adopted = self._declined = self._waits = 0
        self._contended = False
        self.instrumented = False
        self.beside = deque(maxlen=PF.MAX_SAMPLES)    # (class key, seconds) the parent ran beside a worker
        self._mark = perf_counter()

    def _fail(self, error):
        self._off, self.error = True, _text(error)

    def _sync_session(self):
        session = self.session
        if session is not None:
            self._adopted = session.stats['adopted']
            self._declined = session.stats['declined']
            self._waits = session.waits

    def mark(self, phase):
        """Close one phase of the enclosure: seconds since the previous mark."""
        if self._off:
            return
        try:
            now = perf_counter()
            self._phases[phase] = self._phases.get(phase, 0.0)+now-self._mark
            self._mark = now
            if phase == 'fixed-walls':
                self._sync_session()
        except Exception as error:
            self._fail(error)

    def part(self, name, seconds):
        """A named share of a phase, reported beside the phases; it is inside one, never added to them."""
        if not self._off:
            self._phases[name] = self._phases.get(name, 0.0)+seconds

    def lookahead(self, components, boxes, jobs=None):
        """The router's materialised views, and the contacts its lookahead offers.

        The views are read by the estimates and the classes. ``jobs`` is the
        router's own lazy lookahead, a second instance of what a session
        scans. Only its first ``limit`` contacts can be candidates of a later
        identical call, so only they keep an exact-request observation: the
        router also visits the large groups that the lookahead skips. Without
        it the first ``limit`` interface calls stand for them.
        """
        if self._off:
            return
        try:
            self.components, self.boxes = components, boxes
            if jobs is not None:
                self._offered = {(key, name, pair.get('other_logical_cell_id'))
                                 for _, key, name, pair in islice(jobs, self._limit)}
        except Exception as error:
            self._fail(error)

    def wall(self, measured, seconds):
        if self._off:
            return
        try:
            self.instrumented = self.instrumented or PF.instrumented()
            row = self._wall
            row[0] += 1
            row[1] += seconds
            row[2] += measured.get('work_units', 0)
            if seconds > row[3]:
                row[3] = seconds
            if seconds > self._floor:
                # The few longest walls of the call, named for the report only.
                slow = self._slow
                slow.append((seconds, measured.get('logical_cell_id'), measured.get('axis'), measured.get('end'),
                             measured.get('leaves'), measured.get('work_units', 0)))
                if len(slow) > SLOWEST:
                    slow.remove(min(slow, key=_first))
                if len(slow) == SLOWEST:
                    self._floor = min(slow, key=_first)[0]
        except Exception as error:
            self._fail(error)

    def begin_interface(self):
        """Remember workers and hooks present before a contact starts.

        A worker may finish during the contact: testing only afterwards would
        teach its slowed elapsed time as an uncontended serial observation.
        """
        if self._off:
            return
        try:
            self._contended = self.session is not None and self.session.busy()
            self.instrumented = self.instrumented or PF.instrumented()
        except Exception as error:
            self._fail(error)

    def interface(self, key, name, other, measured, seconds):
        rolling = self.__dict__.get('interface_batches')
        saves = self.__dict__.get('_endpoint_checkpoints')
        restored = saves is not None and saves.last_interface_completed is not None
        if restored:
            restored, saves.last_interface_completed = saves.last_interface_completed[1], None   # read once
        if restored and rolling is not None:
            # A contact restored from a save: the schedule passes it without a claim. This is the schedule's
            # progress and may return a worker, so it runs whether or not this observer still records, and
            # whatever it raises reaches the enclosure.
            rolling.checkpoint_consumed(key, name, other)
        if self._off:
            return
        try:
            self.instrumented = self.instrumented or PF.instrumented()
            if restored:
                # Its read time teaches nothing, here or in the store.
                self._contended = False
                self._sync_session()
                row = self._routes.get('checkpoint')
                if row is None:
                    row = self._routes['checkpoint'] = [0, 0.0, 0, 0.0]
                row[0] += 1
                row[1] += seconds
                row[2] += measured.get('work_units', 0)
                row[3] = max(row[3], seconds)
                self._calls += 1
                return
            integrator = self._integrator(measured)
            # This pass's rolling schedule learns what the parent itself just paid: estimates only.
            # It answers False when its own planning or launching ran inside this contact's timing.
            spoilt = rolling is not None and rolling.observed(key, other, integrator, seconds) is False
            route, clean, session = ('integrator' if integrator else 'shortcut',
                                     not (self._contended or spoilt), self.session)
            self._contended = False
            if session is not None:
                stats, waits = session.stats, session.waits
                if stats['adopted'] != self._adopted:
                    route, clean = 'adopted', False
                elif waits != self._waits or stats['declined'] != self._declined:
                    route, clean = 'waited', False
                elif clean and session.busy():
                    clean = False
                self._adopted, self._declined, self._waits = stats['adopted'], stats['declined'], waits
            work = measured.get('work_units', 0)
            row = self._routes.get(route)
            if row is None:
                row = self._routes[route] = [0, 0.0, 0, 0.0]
            row[0] += 1
            row[1] += seconds
            row[2] += work
            if seconds > row[3]:
                row[3] = seconds
            self._calls += 1
            offered = (self._calls <= self._limit if self._offered is None
                       else (key, name, other) in self._offered)
            if offered:
                # What the lookahead window really cost, whatever was predicted.
                window = self._window
                window[0] += 1
                window[1] += seconds
                window[2] += integrator
                if seconds > window[3]:
                    window[3] = seconds
            if route == 'integrator' and not clean and not spoilt and session is not None and self.components is not None:
                # A contact the parent ran while a worker was alive rates the parent's own slow-down.
                self.beside.append((self._class_key(self._class_token(key, name, other)), seconds))
            if not clean:
                return
            self._kept += 1
            if self.components is not None:
                token = self._class_token(key, name, other)
                held = self._classes.get(token)
                if held is None:
                    held = self._classes[token] = [0, 0, deque(maxlen=PF.MAX_SAMPLES)]
                if integrator:
                    held[1] += 1
                    held[2].append([seconds, work, measured['leaves']])
                else:
                    held[0] += 1
            if offered:
                # Only these can ever be lookahead candidates of a later call.
                self._keep_exact(key, name, other, measured, route, seconds, work)
        except Exception as error:
            self._fail(error)

    def collect(self):
        """This call's observation set for the store and its summary for the report."""
        components, slowest = self.components, []
        for seconds, cell, axis, end, leaves, work in sorted(self._slow, key=_first, reverse=True):
            try:
                voxel = list(components[cell][1]['voxel_index'])
            except Exception:
                voxel = None    # no routing view was offered for it
            slowest.append(dict(seconds=round(seconds, 6), logical_cell_id=cell, voxel_index=voxel, axis=axis,
                                end=end, leaves=leaves, work_units=work))
        self.components = self.boxes = None
        observed = PF.new_observations()
        for token, (shortcut, integrator, samples) in self._classes.items():
            observed['classes'][self._class_key(token)] = dict(
                shortcut=shortcut, integrator=integrator,
                samples=[[round(seconds, 6), work, leaves] for seconds, work, leaves in samples])
        for key, (route, seconds, work, leaves) in self._exact:
            observed['exact'][key] = [route, round(seconds, 6), work, leaves]
        for target, (count, seconds, work, longest) in [(observed['walls'], self._wall)]+[
                (observed['interfaces'].setdefault(route, PF.aggregate()), row) for route, row in self._routes.items()]:
            target.update(count=count, seconds=seconds, work_units=work, max_seconds=longest)
        contacts, seconds, integrator, longest = self._window
        # The store keeps the aggregate only; the report also names the longest walls.
        return observed, dict(interfaces=observed['interfaces'], walls=dict(observed['walls'], slowest=slowest),
            phases=dict(self._phases),
            lookahead_window=dict(contacts=contacts, seconds=seconds, integrator=integrator, max_seconds=longest),
            recorded=self._kept, discarded=self._calls-self._kept, observer_error=self.error)

    def _integrator(self, measured):
        # Only the integrator reports moments; every exact zero-area rule is a shortcut.
        return MOMENTS in measured

    def _class_token(self, key, name, other):
        return other is not None, PF.component_walls(self.components[key][1], self.boxes, self.walls)

    def _class_key(self, token):
        return PF.class_key(self._leaves, self._bucket, *token)

    def _keep_exact(self, key, name, other, measured, route, seconds, work):
        self._exact.append((PF.exact_key(measured['support_id'], key, name, measured.get('other_support_id'),
            other, measured['max_width_m3'], measured['max_leaves']),
            [route, seconds, work, measured.get('leaves', 1)]))


def _kept_rss(worker):
    """Resident bytes currently held by a kept worker, live from owned processes or last reported RSS."""
    if getattr(worker, 'exited', False) or getattr(worker, 'cancelled', False):
        return 0
    owned = getattr(worker, '_owned', None)
    if owned is not None:
        lock = getattr(worker, 'lock', None)
        if lock is None:
            items = tuple(owned.items())
        else:
            with lock:
                items = tuple(owned.items())
        if not items:
            return 0
        import psutil
        alive = getattr(worker, '_alive', None)
        total = 0
        for identity, proc in items:
            if alive is not None and not alive(identity, proc):
                continue
            try:
                total += proc.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        return total
    rss = getattr(worker, 'rss', None)
    return rss if type(rss) is int and rss > 0 else 0


class _Automatic:
    """One ALE call's selection: its session, observer, plan and decision record.

    It is also the session's planner. ``session`` and ``observer`` may each be
    None; ``finish()`` is called once, after the session is closed.
    """
    family = 'interface'

    def __init__(self):
        self.parent_exact_start = D._exact_counts()
        self.parent_cpu_start = process_time()
        self.session = self.shared_session = self.observer = self.policy = self.budget = None
        self.store = self.digest = self.code = self._context = self._owned = None
        self._rows, self._classes, self._exact, self._finished, self.workers = [], {}, False, False, 0
        self._times = MON.Timings()
        self.load_series = None
        # Whether every gate that does not depend on a profile passed: the rolling passes ask this.
        self.admitted = False
        self.lookahead, self.screen_bytes, self.screen_units = 0, 1, 1
        self.decision = dict(schema=DECISION_SCHEMA, mode=None, route='serial', reason=None, detail=None,
            policy=None, gates=[], binding=None, profile=None,
            lookahead=dict(scanned=0, known=0, unknown=0, cheap=0, eligible=0, expected_seconds=0.0,
                           eligible_seconds=0.0, candidates=[]),
            plan=dict(selected=[], workers=0, child_bytes=None, startup_seconds=None, serial_seconds=None,
                      saving=None, overhead=None, timeout_seconds=None),
            dispatch=dict(started=0, adopted=0, declined=0, refused=[], funding=None, jobs=[],
                          peak_child_rss=0, waits=0, last_error=None),
            observations=dict(interfaces={}, walls=dict(PF.aggregate(), slowest=[]), phases={}, recorded=0, discarded=0,
                              lookahead_window=dict(contacts=0, seconds=0.0, integrator=0, max_seconds=0.0),
                              observer_error=None),
            overhead_seconds=dict(binding=0.0, estimates=0.0, resources=0.0, screens=0.0, save=0.0), notes=[])

    @staticmethod
    def _counter_names():
        from atlas_tectonics.integration.geometry.exact_gmp import COUNT_NAMES
        return COUNT_NAMES

    def _serial(self, reason, detail):
        # The first reason stands; a later one is a consequence of it.
        if self.decision['reason'] is None:
            self.decision.update(reason=reason, detail=detail)
        else:
            self.decision['notes'].append('%s: %s' % (reason, detail))

    def _gate(self, name, value, passed):
        self.decision['gates'].append(dict(gate=name, value=value, passed=passed))
        return passed

    def _open(self, budget, max_width_m3, max_leaves, policy, context, *, shared=None, store=None):
        decision = self.decision
        if policy is None:
            policy = DEFAULT_POLICY
        if type(policy) is not InterfaceParallelPolicy:
            self._gate('policy', type(policy).__name__, False)
            return self._serial('invalid policy', 'parallel must be None or an InterfaceParallelPolicy')
        self.policy, self.budget, self._context = policy, budget, context
        decision['policy'] = {field.name: getattr(policy, field.name) for field in fields(policy)}
        if policy.profile_path is not None:
            decision['policy']['profile_path'] = os.fspath(policy.profile_path)
        decision['mode'] = policy.mode
        decision['plan'].update(workers=policy.workers, child_bytes=policy.child_bytes)
        self.lookahead, self.workers = policy.lookahead, policy.workers
        self.screen_bytes, self.screen_units = policy.screen_bytes, policy.screen_units
        if policy.mode == 'off':
            return self._serial('mode', 'selection is off: the previous serial path, unobserved')
        try:
            width = G.W._q(max_width_m3)
        except ValueError:
            width = None
        plain, wide, leafy = (type(budget) is R.WorkBudget, width is not None and width >= 0,
                              type(max_leaves) is int and max_leaves >= 1)
        if not (plain and wide and leafy):
            self._gate('settings', dict(plain_budget=plain, nonnegative_width=wide, positive_leaves=leafy), False)
            return self._serial('settings', 'a plain budget, a nonnegative width and a positive leaf limit are required')
        begun = perf_counter()
        self.leaves, self.width_text = max_leaves, G._qtext(width)
        self.bucket = PF.width_bucket(width)
        self.code = PF.loaded_digest(context) if shared is None else shared.code
        record = PF.current_binding(budget, code=self.code, family=self.family)
        self.digest = PF.binding_digest(record)
        decision['binding'] = dict(record, digest=self.digest, loaded_code=self.code, changed=False)
        self.store, note = PF.open_store(policy.profile_path) if store is None else (store, None)
        if self.store['path'] is not None:
            MON.use_store(os.path.dirname(self.store['path']))    # the machine's samples sit beside the profile
        decision['profile'] = dict(PF.summary(self.store, self.digest), read_error=note, save_error=None, saved=False)
        decision['overhead_seconds']['binding'] = perf_counter()-begun
        self.observer = self._new_observer(max_leaves, self.bucket, policy.lookahead)
        if not self._gate('source', dict(loaded=self.code, current=self.code), self.code is not None):
            return self._serial('source', 'the frozen package timing identity was unavailable at startup')
        if not self._gate('mode', policy.mode, policy.mode == 'auto'):
            return self._serial('mode', 'policy mode is serial: observed and reported, never dispatched')
        if not self._gate('instrumentation', record['instrumented'], not record['instrumented']):
            return self._serial('instrumentation', 'registered monitoring, trace or profile hooks have no safely '
                                'reusable timing identity: observed and reported, never used as a profile')
        if not self._gate('seed', record['seed'], record['seed'] == '0'):
            return self._serial('seed', 'the interpreter did not start with PYTHONHASHSEED=0, so no worker can be bound to it')
        if not self._gate('ledger', record['ledger'], record['ledger'] == 'predicate'):
            return self._serial('ledger', 'the legacy byte-charged work ledger cannot fund a worker')
        registered = any(node._revoker is not None for node in nodes_for((budget, budget._predicate_work)))
        if not self._gate('owner', registered, not registered):
            return self._serial('owner', 'another optional owner is registered on this budget ancestry')
        machine = MON.reading(load=0)    # the gate counts cores, so no load sample
        chosen = RG.setting(machine)
        cpus, _ = RG.run_cores(machine, chosen)
        if not self._gate('workers', dict(policy=policy.workers, host_cores=cpus), cpus >= 2):
            return self._serial('workers', 'one core cannot overlap a worker with its parent')
        self.admitted = True
        # Without a session the enclosure runs its unchanged serial calls: no
        # claim and no request is built per contact. So a profile that cannot
        # reach the threshold in ANY lookahead is decided here, before one exists.
        self._classes = PF.class_rows(self.store, self.digest)
        possible, known = self._possible()
        if not known:
            self._gate('profile', dict(possible_seconds=0.0), False)
            return self._serial('no compatible observations', self._unknown())
        if not self._gate('profile', dict(possible_seconds=possible), possible >= policy.minimum_seconds):
            return self._serial('eligible work below threshold',
                'no lookahead of %d contacts can hold more than %.3f s of known integrator work; threshold %.3f s'
                % (policy.lookahead, possible, policy.minimum_seconds))
        # D-j: above two workers the rolling interface batches own the interface pass; the
        # single-contact planner (at most two workers) would otherwise take it and attach
        # nothing beside itself. At one or two workers this is RC1's route unchanged.
        # A per-contact floor (minimum_job_seconds) is a single-contact rule the rolling schedule
        # does not apply, so a policy that sets one keeps RC1's route.
        ceiling = _structural_ceiling(policy, budget, machine, chosen)
        target = _batch_target(policy, self.family)
        if not self._gate('interface-route', dict(workers=ceiling, batch_seconds=target,
                                                  minimum_job_seconds=policy.minimum_job_seconds),
                          ceiling <= 2 or target is None
                          or policy.minimum_job_seconds is not None):
            return self._serial('rolling interface batches',
                'more than two workers: the single-contact planner is not opened, so the rolling '
                'interface batches own the interface pass')
        self.session = self._new_session(budget=budget, context=context, max_width_m3=max_width_m3,
            max_leaves=max_leaves, planner=self, child_bytes=policy.child_bytes,
            predicate_units=policy.predicate_units, timeout_seconds=policy.timeout_seconds)
        self.observer.session = self.session

    def _new_observer(self, leaves, bucket, lookahead):
        return _Observer(leaves, bucket, lookahead)

    def _new_session(self, **kwargs):
        return D.InterfaceParallelSession(**kwargs)

    def _candidate_class(self, key, name, pair):
        return PF.class_key(self.leaves, self.bucket, pair.get('other_logical_cell_id') is not None,
            PF.component_walls(self.observer.components[key][1], self.observer.boxes, self.observer.walls))

    def _candidate_exact(self, first, key, name, second, pair):
        return PF.exact_key(first, key, name, second, pair.get('other_logical_cell_id'), self.width_text, self.leaves)

    def _settings(self, key):
        return key.rsplit(',', 2)[0] == PF.class_key(self.leaves, self.bucket, True, 0).rsplit(',', 2)[0]

    def _possible(self):
        """Upper bound on the expected integrator seconds of any lookahead, and whether anything is known.

        Each contact contributes at most its own exact-request estimate or the
        largest class expectation of these numerical settings.
        """
        policy = self.policy
        found = [estimate for estimate in (class_estimate(row, policy.minimum_samples)
                 for key, row in self._classes.items() if self._settings(key)) if estimate is not None]
        most = max((estimate['share']*estimate['low'] for estimate in found), default=0.0)
        exact = PF.exact_rows(self.store, self.digest) if policy.use_exact else []
        self._exact = bool(exact)
        largest = sorted((exact_estimate(row)['low'] for row in exact), reverse=True)[:policy.lookahead]
        return sum(max(value, most) for value in largest)+(policy.lookahead-len(largest))*most, bool(found or exact)

    def candidates(self, scanned):
        """Stage 1 for the session: positions worth an exact screen, or none.

        Estimates and hints only: no lease, context, decode or directory. An
        empty answer is the recorded serial decision. Never raises an Exception.
        """
        try:
            return self._candidates(scanned)
        except Exception as error:
            self._serial('selection error', 'estimate failed: '+_text(error))
            return []

    def _candidates(self, scanned):
        begun = perf_counter()
        if not self._current_timing_binding():
            return []
        policy, observer, look = self.policy, self.observer, self.decision['lookahead']
        classes, exact = self._classes, self._exact
        estimates, identities, rows, expected = {}, {}, [], 0.0
        for index, (support, key, name, pair) in enumerate(scanned):
            other, found, label = pair.get('other_logical_cell_id'), None, None
            if observer.components is not None:
                label = self._candidate_class(key, name, pair)
            if exact:
                # One digest per distinct support of the lookahead, no decode.
                first, second = (None if item is None else identities.get(id(item)) or
                                 identities.setdefault(id(item), item.support_id)
                                 for item in (support, pair.get('other_support')))
                held = PF.exact_row(self.store, self.digest, self._candidate_exact(first, key, name, second, pair))
                found = None if held is None else exact_estimate(held)
            if found is None and label is not None:
                if label not in estimates:
                    estimates[label] = None if label not in classes else class_estimate(
                        classes[label], policy.minimum_samples)
                found = estimates[label]
            row = dict(index=index, paired=other is not None, basis=None, low=0.0, mid=0.0, high=0.0,
                       samples=0, share=None, screen=None, selected=False, why_not='no compatible observations')
            row['class'], row['class_digest'] = label, None if label is None else PF.class_digest(label)
            if found is not None:
                row.update(found, why_not=None if found['low'] > 0 else 'known exact shortcut')
                expected += found['share']*found['low']
            rows.append(row)
        self._rows = rows
        known = sum(row['basis'] is not None for row in rows)
        cheap = sum(row['basis'] is not None and not row['low'] for row in rows)
        look.update(scanned=len(rows), known=known, unknown=len(rows)-known, cheap=cheap,
                    expected_seconds=expected, candidates=rows)
        self.decision['overhead_seconds']['estimates'] = perf_counter()-begun
        wanted = [row['index'] for row in rows if row['low'] > 0]
        enough = bool(wanted) and expected >= policy.minimum_seconds
        self._gate('expected', dict(seconds=expected, scanned=len(rows), known=known,
                                    threshold_seconds=policy.minimum_seconds), enough)
        if not rows:
            self._serial('no candidates', 'the interface lookahead offered no contact')
        elif not known:
            self._serial('no compatible observations', self._unknown(
                () if observer.components is not None else ('no routing views were offered',)))
        elif not enough:
            self._serial('eligible work below threshold',
                'expected %.3f s of integrator work in %d known of %d scanned contacts; threshold %.3f s'
                % (expected, known, len(rows), policy.minimum_seconds))
        elif self._resources():
            return wanted
        return []

    def _unknown(self, parts=()):
        """Why nothing is known: what is stale, and what is merely not enough yet."""
        classes, stale, parts = self._classes, self.decision['profile']['stale_bindings'], list(parts)
        mine = [key for key in classes if self._settings(key)]
        if stale:
            parts.append('%d stale binding(s) ignored (other code, machine, seed, ledger or instrumentation)' % stale)
        if len(classes) > len(mine):
            parts.append('%d class(es) observed with other numerical settings are stale for this request'
                         % (len(classes)-len(mine)))
        if mine:
            parts.append('%d class(es) of these settings do not match or have fewer than %d integrator observations'
                         % (len(mine), self.policy.minimum_samples))
        return '; '.join(parts) or 'nothing is recorded under the current binding'

    def _resources(self, *, first_sample=False, retry_sample=False, load=None,
                   rss_cap_bytes=None, live_adapt=False, chosen=None):
        """Machine and ledger hints for the policy's workers, cut down until all fit; nothing is reserved.

        In set (manual) mode the processor load is recorded and never cuts the count; memory and the ledger do.
        ``load``: a load already measured (percent), used in place of a sample taken here."""
        begun = perf_counter()
        policy, budget = self.policy, self.budget
        try:
            try:
                import psutil  # noqa: F401  (the gate: a worker is watched and stopped through it)
            except ImportError:
                self._gate('psutil', False, False)
                self._serial('psutil', 'psutil is required to watch and stop a worker')
                return False
            machine = MON.reading(load)
            chosen = RG.setting(machine) if chosen is None else chosen
            self._last_chosen = chosen
            manual = chosen['mode'] == 'manual'
            if first_sample and not manual:
                self.load_series = MON.load_series(machine['load_percent'])
                machine = MON.reading(load=self.load_series['median_percent'])
            cores, _ = RG.run_cores(machine, chosen)
            requested = workers = _requested_workers(policy, chosen, cores)
            if retry_sample and not manual and RG.available_cores(machine, cores) < workers+1:
                series = MON.load_series(machine['load_percent'], count=3)
                machine = MON.reading(load=series['median_percent'])
            self.machine = machine
            self._last_manual = manual
            # Conservative on both counts. The sample is of logical CPUs, and
            # each busy one is taken to occupy a physical core of its own:
            # eight busy threads on eight cores read as half idle. And the
            # parent slept through the sample, so the core it will go on
            # using looked idle: workers need that many free cores beside it.
            logical, busy, load = machine['logical_cpus'], machine['busy_cores'], machine['load_percent']
            free = RG.available_cores(machine, cores)
            self._last_incomplete_rss = False
            self._limiting_resource = None
            rss_cap = rss_cap_bytes if rss_cap_bytes is not None else getattr(self, 'rss_cap_bytes', None)
            if policy.rss_cap_bytes is not None:
                rss_cap = policy.rss_cap_bytes if rss_cap is None else min(rss_cap, policy.rss_cap_bytes)
            if manual and chosen['memory_bytes'] is not None:
                rss_cap = chosen['memory_bytes'] if rss_cap is None else min(rss_cap, chosen['memory_bytes'])
            self._last_rss_cap = rss_cap
            rss = MON.process_rss()
            if rss is None:
                self._last_incomplete_rss = True
                self._last_room = None
                if live_adapt:
                    return False
                self._gate('memory', dict(available_bytes=machine['available_bytes'], per_worker_bytes=None,
                                          reserve_bytes=policy.ram_reserve_bytes, rss_cap_bytes=rss_cap,
                                          tree_rss_bytes=None, cap_room_bytes=None, workers=0), False)
                self._serial('memory', 'process tree memory could not be read completely')
                return False
            current_rss, tree_rss = rss
            one = policy.child_bytes+D.CHILD_BASELINE
            # Cold fallback bounds worker RSS above measured IV1/IV2 child peaks (175/378 MiB) without full CHILD_BASELINE.
            peak = self._times.peak((self.family, 'worker', 'peak')) or max(
                policy.child_bytes+(128 << 20), self._times.peak(('wall', 'worker', 'peak')) or 0)
            fixed = D.PARENT_STORAGE+PARENT_FIXED_EXTRA+256*len(nodes_for((budget,)))
            free_bytes, free_units = budget.available_bytes, budget._predicate_work.available_bytes
            shared = self.shared_session
            raw_kept = ()
            if shared is not None and shared.active():
                if getattr(shared, 'budget', None) is budget:
                    free_bytes += shared.held_bytes()
                    if free_units is not None:
                        free_units += shared.held_units()
                raw_kept = tuple(getattr(shared, 'kept', None) or ())
            kept = tuple((_kept_rss(w), getattr(w, 'batch', None) is None) for w in raw_kept)
            retiring_pending = any(getattr(w, '_retire', False) for w in raw_kept)
            dead_pending = any(getattr(w, 'exited', False) or getattr(w, 'cancelled', False) for w in raw_kept)
            exits_pending = retiring_pending or dead_pending
            os_parent_growth = 0
            if policy.parent_peaks is not None:
                real_peak, logical_peak = policy.parent_peaks
                os_parent_growth = max(0, real_peak-current_rss)
                # logical_peak (logical_budget_final.peak_reserved_bytes) is the parent interval's whole-budget peak
                # including prior pool reservations, retained conservatively as an upper bound against root max_bytes.
                free_bytes = min(free_bytes, max(0, _root_budget_max(budget)-logical_peak))
            phase_peak = getattr(self, 'phase_parent_peak_bytes', None)
            if phase_peak is None:
                phase_peak = policy.phase_parent_peak_bytes
            cap_parent_growth = 0 if (live_adapt or phase_peak is None) else max(0, phase_peak-current_rss)
            room = RG.resource_room(
                available_bytes=machine['available_bytes'],
                worker_bytes=peak,
                tree_rss_bytes=tree_rss,
                rss_cap_bytes=rss_cap,
                kept=kept,
                os_parent_growth_bytes=os_parent_growth,
                cap_parent_growth_bytes=cap_parent_growth,
                ram_reserve_bytes=policy.ram_reserve_bytes,
                exits_pending=exits_pending,
            )
            self._last_room = room
            self._last_kept_count = len(kept)
            self._last_dead_pending = dead_pending
            self._last_exits_pending = exits_pending
            self._last_free_cores = free
            self._last_cpu_ok = ((lambda n: cores > 1 and n <= RG.pool_ceiling(machine, chosen)) if manual
                                 else (lambda n: free >= n+1))
            self._last_budget_ok = lambda n: fixed+n*(one+raw_capacity(0)) <= policy.budget_fraction*free_bytes
            self._last_units_ok = lambda n: n*policy.predicate_units <= policy.budget_fraction*free_units
            self._limiting_resource = None
            if live_adapt:
                return True
            memory = max(0, room['os_base_bytes'])
            cpu = dict(physical_cores=cores, logical_cpus=logical, busy_cpus=round(busy, 2),
                       free_cores=round(free, 2), idle_cores=round(cores*(1-load/100), 2))
            none = ''
            if manual:
                cpu.update(requested_workers=requested, cpu_load_applied=False)
                none = '; 0 of %d requested workers admitted' % requested
            limits = (
                ('cpu', cpu, self._last_cpu_ok, 'the parent needs the one set core' if manual
                 else 'fewer free cores than the parent and its workers need'),
                ('memory', dict(available_bytes=memory, per_worker_bytes=peak,
                                reserve_bytes=policy.ram_reserve_bytes, rss_cap_bytes=rss_cap,
                                tree_rss_bytes=tree_rss, cap_room_bytes=room['cap_room_bytes']),
                 room['admit_open'], 'not enough free physical memory beside the reserve'),
                ('budget', dict(available_bytes=free_bytes, fixed_bytes=fixed, per_worker_bytes=one+raw_capacity(0)),
                 self._last_budget_ok,
                 'the optional envelope exceeds the allowed fraction of the available budget'),
                ('predicate units', dict(available_units=free_units, per_worker_units=policy.predicate_units),
                 self._last_units_ok,
                 'the worker unit envelope exceeds the allowed fraction of the available predicate units'))
            for name, value, fits, refusal in limits:
                before, workers = workers, RG.step_down(workers, fits, floor=1)
                if name == 'memory' and workers < before:
                    self._limiting_resource = room['admit_limiting'](before)
                if manual and 0 < workers < before:
                    note = '%s: %d of %d requested workers admitted' % (name, workers, requested)
                    if note not in self.decision['notes']:
                        self.decision['notes'].append(note)
                if not self._gate(name, dict(value, workers=workers), workers > 0):
                    if name == 'cpu' and not room['admit_open'](1):
                        self._limiting_resource = room['admit_limiting'](1)
                        self._gate('memory', dict(available_bytes=memory, per_worker_bytes=peak,
                                                  reserve_bytes=policy.ram_reserve_bytes,
                                                  rss_cap_bytes=rss_cap, tree_rss_bytes=tree_rss,
                                                  cap_room_bytes=room['cap_room_bytes'], workers=0), False)
                        self._serial('memory', 'not enough free physical memory beside the reserve'+none)
                        return False
                    self._serial(name, refusal+none)
                    return False
            self.workers = self.decision['plan']['workers'] = workers
            return True
        finally:
            self.decision['overhead_seconds']['resources'] = perf_counter()-begun

    def context(self):
        """The caller's strict context, or one created here and closed in finish()."""
        if self._context is None:
            from atlas_tectonics.integration.reuse import ExecutionContext
            self._context = self._owned = ExecutionContext('reference')
        return self._context

    def choose(self, screens):
        """Stage 2 for the session: positions to dispatch and their timeout.

        Eligible work is what the exact screen sent to the integrator. Never
        raises an Exception; an empty choice is the recorded serial decision.
        """
        try:
            return self._choose(screens)
        except Exception as error:
            self._serial('selection error', 'schedule failed: '+_text(error))
            return [], self.policy.timeout_seconds

    def _choose(self, screens):
        if not self._current_timing_binding():
            return [], self.policy.timeout_seconds
        policy, rows, plan = self.policy, self._rows, self.decision['plan']
        startup, transfer = (0.0 if seen is None else seen for seen in _stored(PF.dispatch_rows(self.store, self.digest)))
        contention, slowdown = (self._times.figure((self.family, kind, 'slowdown')) or 1.0 for kind in ('worker', 'parent'))
        reasons, costs, eligible, late, floored = dict(_SCREENED), [0.0]*len(rows), [], [], 0
        for row in rows:
            outcome = row['screen'] = screens.get(row['index'])
            if outcome != 'integrator':
                if row['low'] > 0:
                    row['why_not'] = reasons.get(outcome, 'not screened')
                continue
            # The parent pays for this contact whoever runs it.
            costs[row['index']] = row['low']
            # A worker the model itself expects to outlive its plan's timeout
            # would be stopped there, its sibling revoked with it and both
            # rerun serially: all cost, no saving. The right-hand side is a
            # lower bound on the timeout of any plan that holds this contact.
            if startup+contention*row['high'] > min(policy.timeout_seconds, max(120.0, 4*row['high']+startup)):
                row['why_not'] = 'cannot finish inside the worker timeout'
                late.append(row['index'])
            elif policy.minimum_job_seconds is None or row['low'] >= policy.minimum_job_seconds:
                eligible.append(row['index'])
            else:
                row['why_not'], floored = 'below the per-contact floor', floored+1
        seconds, held = sum((costs[index] for index in eligible), 0.0), sum((costs[index] for index in late), 0.0)
        sent, enough = len(eligible)+len(late)+floored, bool(eligible) and seconds >= policy.minimum_seconds
        self.decision['lookahead'].update(eligible=len(eligible), eligible_seconds=seconds)
        self._gate('eligible', dict(seconds=seconds, contacts=len(eligible), integrator_contacts=sent,
            beyond_timeout=len(late), below_floor=floored, threshold_seconds=policy.minimum_seconds), enough)
        if not enough:
            detail = ('%.3f s in %d eligible contact(s) of %d the exact screen sent to the integrator; threshold %.3f s'
                      % (seconds, len(eligible), sent, policy.minimum_seconds))
            if floored:
                detail += '; %d below the %.3f s per-contact floor' % (floored, policy.minimum_job_seconds)
            if late and seconds+held >= policy.minimum_seconds:
                # The work that would have justified workers is the work they could not finish.
                self._serial('worker timeout', '%d contact(s) holding %.3f s cannot finish inside the worker timeout '
                             'of at most %.3f s; %s' % (len(late), held, policy.timeout_seconds, detail))
            else:
                if late:
                    detail += '; %d cannot finish inside the worker timeout of at most %.3f s' % (
                        len(late), policy.timeout_seconds)
                self._serial('eligible work below threshold', detail)
            return [], policy.timeout_seconds
        # The single-contact planner's exhaustive search and its 2-thread dispatcher keep
        # their old bound; extra workers serve the rolling batches.
        found = schedule(costs, eligible, workers=min(self.workers, 2), startup=startup, transfer=transfer,
                         contention=contention, benefit_ratio=policy.benefit_ratio,
                         parent_slowdown=slowdown)
        selected = list(found['selected'])
        plan.update(workers=min(self.workers, 2), startup_seconds=startup, serial_seconds=found['serial_seconds'],
                    saving=found['saving'],
                    overhead=found['overhead'], selected=selected, timeout_seconds=None)
        for index in eligible:
            rows[index]['selected'] = index in selected
            if index not in selected:
                rows[index]['why_not'] = 'not in the best schedule'
        self._gate('benefit', dict(saving=found['saving'], overhead=found['overhead'], ratio=policy.benefit_ratio,
                                   considered=list(found['considered'])), bool(selected))
        if not selected:
            self._serial('predicted saving does not cover overheads',
                'best plan %s saves %.3f s for %.3f s of worker overhead; required ratio %.3f'
                % (list(found['considered']), found['saving'], found['overhead'], policy.benefit_ratio))
            return [], policy.timeout_seconds
        # Generous for a misprediction, yet far below the hard ceiling for ordinary plans.
        plan['timeout_seconds'] = min(policy.timeout_seconds,
                                      max(120.0, 4*max(rows[index]['high'] for index in selected)+startup))
        return selected, plan['timeout_seconds']

    def close(self):
        """Stop the rolling batch workers of either pass that are still open.

        The router closes each pass itself; this is for an enclosure that ends
        early. An unconfirmed worker shutdown propagates, as from a session.
        """
        observer = self.observer
        try:
            walls = None if observer is None else getattr(observer, 'wall_batches', None)
            if walls is not None:
                walls.close()
        finally:
            try:
                interfaces = None if observer is None else getattr(observer, 'interface_batches', None)
                if interfaces is not None:
                    interfaces.close()
            finally:
                shared = self.shared_session
                if shared is not None and not shared.closed:
                    shared.close()

    def finish(self):
        """Fold the observations, save the store and record the decision.

        Called once, after the session is closed. Never raises an Exception:
        a failure here is a note in the decision, never a failed enclosure.
        """
        if self._finished:
            return
        self._finished = True
        for step in (self._finish_session, self._finish_context, self._finish_observations, self._finish_walls,
                     self._finish_interfaces):
            try:
                step()
            except Exception as error:
                self.decision['notes'].append('%s: %s' % (step.__name__, _text(error)))
        try:
            self.decision['parent_cpu_seconds'] = process_time() - self.parent_cpu_start
            parent_counts = D._exact_counts_since(self.parent_exact_start)
            names = self._counter_names()
            self.decision['parent_filters'] = dict(zip(names, parent_counts or [0]*len(names)))
            PF.record_decision(self.decision)
        except Exception:
            pass
        for session in (self.session, self.shared_session):
            if session is not None and session.closed:
                # This object is the closed session's planner. Left in place, the
                # pair, the observer and any context created here would be cyclic
                # garbage after every funded enclosure, kept until a full collection.
                session.planner = None
        if self.observer is not None:
            self.observer._automatic = None

    def _finish_session(self):
        session, decision = self.session, self.decision
        if session is None:
            return
        stats, plan, report = session.stats, session.plan, decision['dispatch']
        # The complete text stays on the session: a worker's stderr names source files of this machine.
        last_error = None if session.last_error is None else _public(session.last_error)
        report.update(started=stats['started'], adopted=stats['adopted'], declined=stats['declined'],
            peak_child_rss=stats['peak_child_rss'], waits=session.waits, last_error=last_error,
            refused=list(plan.get('refused', ())), funding=plan.get('funding'))
        if plan.get('cleanup'):
            # Python does not try the removal again, so say what is left and where to look.
            decision['notes'].append('session directory not removed (an atlas-interfaces- folder of the '
                                     'temporary directory still holds files): %s' % _public(plan['cleanup']))
        lows = {row['index']: row['low'] for row in self._rows}
        for outcome in session.outcomes:
            total, body = outcome['total_seconds'], outcome['body_seconds']
            report['jobs'].append(dict(outcome, startup_seconds=None if total is None or body is None
                                       else max(0.0, total-body)))
            if body and lows.get(outcome['index'], 0) > 0:
                # A worker's slow-down: its body against the estimate it was sent at.
                self._times.add((self.family, 'worker', 'slowdown'), body/lows[outcome['index']])
        if stats['peak_child_rss']:
            self._times.add((self.family, 'worker', 'peak'), stats['peak_child_rss'])
        spent = low = 0.0
        for label, seconds in self.observer.beside:
            row = self._classes.get(label)
            found = None if row is None else class_estimate(row, self.policy.minimum_samples)
            if found is not None and found['low'] > 0:
                spent, low = spent+seconds, low+found['low']
        if spent > 0 and low > 0:
            # The parent's own slow-down while a worker is alive: its seconds against their estimates.
            self._times.add((self.family, 'parent', 'slowdown'), spent/low)
        decision['overhead_seconds']['screens'] = plan.get('screen_seconds', 0.0)
        if stats['started']:
            if decision['reason'] is not None:
                decision['notes'].append('%s: %s' % (decision['reason'], decision['detail']))
            decision.update(route='parallel', reason='selected', detail='%d worker(s) started, %d adopted, %d declined'
                            % (stats['started'], stats['adopted'], stats['declined']))
        elif decision['reason'] is not None:
            pass    # the planner's own serial decision stands
        elif not session.prepared:
            self._serial('not reached', 'the enclosure ended before its interface lookahead')
        elif plan.get('refused'):
            self._serial('worker funding refused', 'the optional worker envelope, baseline or result slot was refused')
        elif plan.get('funding'):
            self._serial('funding refused', plan['funding'])
        elif session.last_error:
            self._serial('session error', last_error)
        else:
            self._serial('not selected', 'no worker was started')

    def _finish_context(self):
        owned, self._owned = self._owned, None
        if owned is not None:
            # Every adoption was already verified against the live identity
            # at claim time; a failing close is recorded by finish().
            owned.close()

    def _current_timing_binding(self):
        """No plan may use timings after runtime or instrumentation changes."""
        record = PF.current_binding(self.budget, code=self.code, family=self.family)
        matches = (not record['instrumented'] and not self.observer.instrumented and
                   PF.binding_digest(record) == self.digest)
        if not matches:
            self._serial('timing binding changed', 'runtime or instrumentation changed during the call; '
                         'the timing profile is no longer compatible')
        return matches

    def _finish_observations(self):
        decision, observer = self.decision, self.observer
        if observer is None:
            return
        begun = perf_counter()
        observed, summary = observer.collect()
        decision['observations'].update(summary)
        for job in decision['dispatch']['jobs']:
            if job['total_seconds'] is not None:
                observed['dispatch'].append([job['startup_seconds'], job['body_seconds'], job['total_seconds'],
                                             job['adopted']] + ([] if job.get('parent_seconds') is None
                                                                else [job['parent_seconds']]))
        if not (observed['walls']['count'] or observed['interfaces'] or observed['dispatch']):
            return    # nothing was timed: nothing to fold or save
        timing_changed = False
        try:
            if self.code is not None:
                current = PF.current_binding(self.budget, code=self.code, family=self.family)
                timing_changed = (PF.binding_digest(current) != self.digest or current['instrumented'] or
                                  decision['binding']['instrumented'] or observer.instrumented)
        except Exception:
            timing_changed = True
        decision['overhead_seconds']['binding'] += perf_counter()-begun
        begun = perf_counter()
        if self.code is None or timing_changed:
            decision['binding']['timing_changed'] = timing_changed
            decision['observations'].update(recorded=0, discarded=summary['recorded']+summary['discarded'])
            decision['notes'].append('runtime or instrumentation changed or cannot be identified safely: '
                'its observations were discarded' if timing_changed else
                'frozen package timing identity was unavailable: its observations were discarded')
        else:
            PF.fold(self.store, self.digest, observed)
            error = PF.save(self.store)
            _save_samples(self.store)
            decision['profile'].update(PF.summary(self.store, self.digest), save_error=error,
                                       saved=error is None and self.store['path'] is not None)
        decision['overhead_seconds']['save'] = perf_counter()-begun

    def _finish_walls(self):
        controller = None if self.observer is None else getattr(self.observer, 'wall_batches', None)
        if controller is not None:
            controller.finish()

    def _finish_interfaces(self):
        controller = None if self.observer is None else getattr(self.observer, 'interface_batches', None)
        if controller is not None:
            controller.finish()


class _WallObserver(_Observer):
    """The same clean timing rules, for default rigid full-interval walls."""
    def _integrator(self, measured):
        # Zero-valued bounds or met=True alone prove no shortcut. These markers
        # are supplied only by the geometry issuer's exact prefix proofs.
        return not ('exact_zero_normal_flux' in measured or 'exact_zero_wall_measure' in measured)

    def _class_token(self, key, axis, end):
        return axis, end, PF.component_walls(self.components[key][1], self.boxes, self.walls)

    def _class_key(self, token):
        return PF.wall_class_key(self._leaves, self._bucket, *token)

    def _keep_exact(self, key, axis, end, measured, route, seconds, work):
        # Thousands of cheap walls must not evict the scattered expensive ones.
        # Classes still observe every clean wall; exact history remains bounded
        # by the same MAX_EXACT as interfaces and never invents an estimate.
        if route == 'integrator' and seconds >= self.exact_floor:
            self._exact.append((PF.wall_exact_key(measured['support_id'], key, axis, end,
                measured['max_width_m3'], measured['max_leaves']),
                [route, seconds, work, measured.get('leaves', 1)]))


class _AutomaticWalls(_Automatic):
    """One bounded wall batch, reusing the existing policy and funded planner."""
    family = 'wall'

    def __init__(self, batches):
        super().__init__()
        self.batches = batches

    def _new_observer(self, leaves, bucket, lookahead):
        observer = _WallObserver(leaves, bucket, lookahead)
        observer.exact_floor = RB.line(*_stored(PF.dispatch_rows(self.store, self.digest)))[0]
        return observer

    def _new_session(self, **kwargs):
        return D.WallParallelSession(**kwargs)

    def context(self):
        return self.batches.parent.context()

    def _settings(self, key):
        return key.rsplit(',', 3)[0] == PF.wall_class_key(self.leaves, self.bucket, 0, 0, 0).rsplit(',', 3)[0]

    def _candidate_class(self, key, axis, pair):
        return PF.wall_class_key(self.leaves, self.bucket, axis, pair['end'],
            PF.component_walls(self.observer.components[key][1], self.observer.boxes, self.observer.walls))

    def _candidate_exact(self, first, key, axis, second, pair):
        return PF.wall_exact_key(first, key, axis, pair['end'], self.width_text, self.leaves)

    def _current_timing_binding(self):
        if self.batches.instrumented or self.batches.parent.observer.instrumented:
            self._serial('timing binding changed', 'instrumentation was observed during an earlier wall batch')
            return False
        return super()._current_timing_binding()

    def finish(self):
        # The router has already confirmed shutdown. No source inventory, file
        # save or global decision entry per batch: the enclosure owns those.
        if self._finished:
            return
        self._finished = True
        try:
            self._finish_session()
            self.batches.collect(self)
        except Exception as error:
            self.batches.report['notes'].append(_text(error))
            del self.batches.report['notes'][:-PF.MAX_DECISIONS]
        finally:
            if self.session is not None and self.session.closed:
                self.session.planner = None


class _WallBatches:
    """Bounded wall history and one active session; never a whole-wall task list.

    Prior clean batches can inform later ones through a private profile copy.
    Their observations reach the real store only with a known frozen source key
    and compatible runtime. The root observer still reports the complete wall timings.
    """
    def __init__(self, parent):
        self.parent, self.active = parent, None
        self.components = self.boxes = None
        self.limit = parent.policy.lookahead
        self.record = PF.current_binding(parent.budget, code=parent.code, family='wall')
        self.digest = PF.binding_digest(self.record)
        self.store = parent.store
        self.working = PF.fork_store(self.store, self.digest)
        self.pending = PF.fork_store(self.store, self.digest, empty=True)
        self.instrumented = self.finished = False
        self.report = dict(family='wall', batches=0, contacts=0, started=0, adopted=0, declined=0,
            peak_child_rss=0, recorded=0, discarded=0, saved=False, reasons={}, recent=[], notes=[])

    def bind(self, components, boxes):
        self.components, self.boxes = components, boxes

    def prepare(self, jobs):
        """Offer the next at-most-lookahead jobs after closing the previous batch."""
        self.close_batch()
        jobs = list(islice(jobs, self.limit+1))
        if not jobs:
            return
        automatic = self.active = _AutomaticWalls(self)
        self.report['batches'] += 1
        self.report['contacts'] += len(jobs)
        parent = self.parent
        try:
            automatic._open(parent.budget, G.W._decode(parent.width_text), parent.leaves,
                            parent.policy, parent._context, shared=parent, store=self.working)
            if automatic.observer is not None:
                automatic.observer.lookahead(self.components, self.boxes)
            if automatic.session is not None:
                automatic.session.prepare(iter(jobs))
        except Exception as error:
            automatic._serial('selection error', _text(error))
            # A partially opened session still owns its shutdown. It stays on
            # active until close_batch confirms that every child has stopped.

    def claim(self, request, budget):
        session = None if self.active is None else self.active.session
        return None if session is None else session.claim(request, budget)

    def begin_wall(self):
        observer = None if self.active is None else self.active.observer
        if observer is not None:
            observer.begin_interface()

    def wall(self, key, axis, end, measured, seconds):
        observer = None if self.active is None else self.active.observer
        if observer is not None:
            observer.interface(key, axis, end, measured, seconds)

    def close_batch(self):
        automatic = self.active
        if automatic is None:
            return
        # Never swallow an unconfirmed worker shutdown or release funding first.
        if automatic.session is not None:
            automatic.session.close()
        automatic.finish()
        self.active = None

    def close(self):
        """End of the wall pass: with one session per window this is the last window's close."""
        self.close_batch()

    def collect(self, automatic):
        report, decision, observer = self.report, automatic.decision, automatic.observer
        if observer is not None:
            observed, summary = observer.collect()
            decision['observations'].update(summary)
            self.instrumented = self.instrumented or observer.instrumented
            valid = (self.parent.code is not None and not self.instrumented and
                     automatic._current_timing_binding())
            if valid:
                for job in decision['dispatch']['jobs']:
                    if job['total_seconds'] is not None:
                        observed['dispatch'].append([job['startup_seconds'], job['body_seconds'],
                                                     job['total_seconds'], job['adopted']]
                                                    + ([] if job.get('parent_seconds') is None
                                                       else [job['parent_seconds']]))
                PF.fold(self.working, self.digest, observed)
                PF.fold(self.pending, self.digest, observed)
                report['recorded'] += summary['recorded']
                report['discarded'] += summary['discarded']
            else:
                report['discarded'] += summary['recorded']+summary['discarded']
        dispatch = decision['dispatch']
        for name in ('started', 'adopted', 'declined'):
            report[name] += dispatch[name]
        report['peak_child_rss'] = max(report['peak_child_rss'], dispatch['peak_child_rss'])
        reason = decision['reason'] or 'not selected'
        report['reasons'][reason] = report['reasons'].get(reason, 0)+1
        # Eight bounded lookaheads, not a report that grows with world history.
        report['recent'].append(decision)
        del report['recent'][:-PF.MAX_DECISIONS]

    def finish(self):
        if self.finished:
            return
        self.close_batch()
        self.finished = True
        parent, report = self.parent, self.report
        binding = parent.decision['binding']
        valid = (parent.code is not None and not binding.get('timing_changed') and
                 not self.instrumented and not self.record['instrumented'] and
                 PF.binding_digest(PF.current_binding(parent.budget, code=parent.code, family='wall')) == self.digest)
        if valid and self.pending['bindings']:
            PF.fold(self.store, self.digest, PF.entry_observations(self.pending, self.digest))
            error = PF.save(self.store)
            _save_samples(self.store)
            report.update(saved=error is None and self.store['path'] is not None, save_error=error)
        elif self.pending['bindings']:
            report['discarded'] += report['recorded']
            report['recorded'] = 0
            report['notes'].append('wall observations discarded for unavailable timing identity or runtime/instrumentation change')
        report['profile'] = PF.summary(self.store, self.digest)
        parent.decision['wall_parallel'] = report
        if report['started']:
            parent.decision['interface_route'] = {name: parent.decision[name] for name in ('route', 'reason', 'detail')}
            parent.decision.update(route='parallel', reason='wall batches selected',
                detail='%d wall worker(s) started, %d adopted, %d declined across %d batches' % (
                    report['started'], report['adopted'], report['declined'], report['batches']))
        self.components = self.boxes = self.parent = None


WIDTH_RECHECK_SECONDS = 30.0    # between a pass's looks at whether its worker limit can rise


class _RollingSchedule(RB.Schedule):
    """Schedule whose unmeasured start/hand overheads use a non-persistent fallback."""

    def _fallback(self, field, default):
        seen = [
            value
            for family in _FALLBACK_FAMILIES
            if family != self.family
            and (value := self._times.figure((family, self._kind, field))) is not None
        ]
        return max(seen) if seen else default

    def _price(self, session):
        start, hand = super()._price(session)
        if start is not None and hand is not None:
            return start, hand
        fallback_start = (
            start if start is not None
            else self._fallback(
                'start',
                _WARM_START_FALLBACK if self._kind == 'kept' else _COLD_START_FALLBACK,
            )
        )
        fallback_hand = (
            hand if hand is not None
            else self._fallback('hand', _HAND_FALLBACK)
        )
        self.startup, self.transfer = fallback_start, fallback_hand
        self.worth = self.ratio * (fallback_start + fallback_hand)
        # Return original (start, hand) so _dispatch_pending keeps its existing lead-time rule.
        return start, hand


class _Rolling:
    """One pass's rolling batch schedule: its estimates, gates, session and report.

    Estimates are transient and belong to this pass alone. They start from the
    class rows and identical requests of the stored binding and then also take
    what the parent itself pays in this pass, uncontended or not: a pass whose
    workers are busy must still learn the classes it meets. A request that a
    worker answered is counted in its class without a timing, so that the
    share of a class that reaches the integrator stays that of all its
    requests and not only of those the parent ran. None of that is stored.
    The store is taught only by the observers and their clean-timing rules,
    exactly as without a schedule.
    """
    family, adoption = None, 1.0

    def __init__(self, parent, *, timed=True):
        policy = self.policy = parent.policy
        end_only = timed and self.family == 'endpoint-volume' and policy.keep_workers
        adaptive = _adaptive_default(policy) and not end_only    # that pass has its own measured minimum
        self.batch_target = _batch_target(policy, self.family)
        self.batch_jobs = policy.batch_jobs
        self.batch_minimum = 0.0 if adaptive else policy.minimum_seconds
        if end_only:
            if self.batch_target == DEFAULT_BATCH_SECONDS:
                self.batch_target = KEPT_END_VOLUME_BATCH_SECONDS
            if self.batch_minimum == DEFAULT_MINIMUM_SECONDS:
                self.batch_minimum = KEPT_END_VOLUME_MINIMUM_SECONDS
        self.cutoff = self.batch_target if timed else None
        self.parent, self.session, self.schedule = parent, None, None
        self.pass_key = self.family
        self.components = self.boxes = None
        self.record = PF.current_binding(parent.budget, code=parent.code, family=self.family)
        self.digest = PF.binding_digest(self.record)
        self.rows, self.labels, self.cache, self.walls = {}, {}, {}, {}
        self.ceiling = None    # the line the cached class estimates were made with
        self.stored = _stored(PF.dispatch_rows(parent.store, self.digest))
        schedule_horizon = (KEPT_WALL_HORIZON if self.family == 'wall' and policy.keep_workers
                            and policy.horizon == DEFAULT_HORIZON else policy.horizon)
        self.identities, self.total, self.closed, self.finished = {}, 0, False, False
        # Two supports for each request in sight: a plan never empties the cache under its own feet.
        self.cached = 2*schedule_horizon+64
        self.workers, self.gates, self.notes = policy.workers, [], []
        self.first_machine_check, self.machine_checks, self._width_mark = None, 0, None
        self._rss_cap_bytes = getattr(parent, 'rss_cap_bytes', None)
        if self._rss_cap_bytes is None:
            self._rss_cap_bytes = policy.rss_cap_bytes
        self._phase_parent_peak_bytes = getattr(parent, 'phase_parent_peak_bytes', None)
        if self._phase_parent_peak_bytes is None:
            self._phase_parent_peak_bytes = policy.phase_parent_peak_bytes
        self._open_rss_cap = self._rss_cap_bytes
        self._open_manual = False
        self._limiting_resource = None
        self._incomplete_rss = False
        self._adapt_probe = None
        self._chosen = None
        self._last_state = 'fit'
        self.cuts = []    # set mode: what cut the last look's admitted count, for the pass that opens on it
        self._ceiling = self.workers
        self.exact = policy.use_exact and bool(PF.exact_rows(parent.store, self.digest))
        self.prefix = [0, 0.0]    # exact-prefix count and seconds: the parent's own shortcuts
        self._mark = None
        try:
            self._seed()
        except Exception as error:
            self.notes.append('stored estimates unreadable: '+_text(error))
        self.reason = self._admission()
        if self.reason is None:
            if policy.stage is not None and policy.mode == 'auto':
                machine = MON.reading(load=0)
                chosen = RG.setting(machine)
                self.workers = _structural_ceiling(policy, parent.budget, machine, chosen)
            self._ceiling = self.workers
            kept_callback = (
                self._kept_session
                if self.family == 'wall' or (adaptive and self.family == 'interface')
                else None
            )
            schedule_cls = _RollingSchedule if adaptive else RB.Schedule
            self.schedule = schedule_cls(session=self._open, estimate=self._expect, beyond=self._beyond,
                gate=self._current, shippable=self._shippable, weigh=self._weigh,
                capacity=D.MAX_BATCH_INPUT, adoption=self.adoption,
                share=self._share,
                cutoff_seconds=self.cutoff,
                reversible_pause=self.family == 'endpoint-volume',
                fill=getattr(self, '_fill', None),
                kept_session=kept_callback,
                window_stride=getattr(self, 'limit', 0) if self.family == 'wall' else 0,
                adapt=self._adapt,
                workers=self.workers, batch_seconds=self.batch_target, batch_jobs=self.batch_jobs,
                horizon=schedule_horizon, minimum_seconds=self.batch_minimum,
                family=self.family, benefit_ratio=policy.benefit_ratio,
                timeout_seconds=policy.timeout_seconds)
        self._recorder, self._log = profiling.current(), None
        if self._recorder is not None:
            self._log = self._recorder.channel()
            self._log_start(schedule_horizon)

    def _log_start(self, horizon):
        """What this pass's decisions start from: its settings, its overheads and each class as seeded."""
        log, schedule, times = self._log, self.schedule, None
        if schedule is not None:
            schedule.log = log
            times = {' '.join(key): schedule._times.figure(key) for family in _FALLBACK_FAMILIES
                     for key in ((family, 'new', 'start'), (family, 'new', 'hand'), (family, 'kept', 'start'),
                                 (family, 'kept', 'hand'), (family, 'worker', 'slowdown'))}
        log('pass', dict(family=self.family, binding=self.digest, reason=self.reason and self.reason[0],
            workers=self.workers, batch_seconds=self.batch_target, batch_jobs=self.batch_jobs, horizon=horizon,
            minimum_seconds=self.batch_minimum, minimum_samples=self.policy.minimum_samples,
            lookahead=self.policy.lookahead, benefit_ratio=self.policy.benefit_ratio, adoption=self.adoption,
            exact=self.exact, prefix=self.prefix, stored=self.stored, times=times))
        for borrowed, rows in ((False, self.rows), (True, getattr(self, 'borrowed', {}))):
            for label, (shortcut, integrator, samples) in rows.items():
                log('class', self._recorder.text(label), shortcut, integrator, [round(1e6*s) for s in samples], borrowed)

    def _admission(self):
        """Why this pass may not schedule at all, or None. The profile-free gates of the enclosure."""
        parent = self.parent
        if self.batch_target is None:
            return 'batches off', 'policy batch_seconds is None: the single-contact rule alone'
        if not parent.admitted:
            return 'enclosure gate', 'the enclosure decided %s before any profile was read' % (
                parent.decision['reason'] or 'serial')
        if self.record['instrumented'] or parent.observer is None or parent.observer.instrumented:
            return 'instrumentation', 'registered monitoring, trace or profile hooks: observed, never scheduled'
        return None

    def _seed(self):
        """Class rows of these numerical settings under the stored binding, and its typical exact prefix.

        Returns the binding's detached class rows, for a subclass that reads more of them."""
        classes = PF.class_rows(self.parent.store, self.digest)
        for key, row in classes.items():
            if self._settings(key):
                self.rows[key] = [row['shortcut'], row['integrator'],
                                  deque((sample[0] for sample in row['samples']), maxlen=PF.MAX_SAMPLES)]
        held = PF.entry_observations(self.parent.store, self.digest)['interfaces'].get('shortcut')
        if held and held['count']:
            self.prefix = [held['count'], held['seconds']]
        return classes

    def _line(self):
        """This pass's line: measured in the run, else stored; a pass with no schedule has the stored line."""
        return RB.line(*self.stored) if self.schedule is None else self.schedule.line(*self.stored)

    def _expect_ceiling(self):
        ceiling = self._line()[1] if self.exact and self.total <= self.policy.lookahead else None
        if ceiling != self.ceiling:
            self.cache.clear()    # the class estimates are made again when the line moves
            self.ceiling = ceiling
        return ceiling

    def _expect(self, label):
        ceiling = self._expect_ceiling()
        if label not in self.cache:
            row = self.rows.get(label)
            # Requests at least as long as a worker's fixed cost are remembered one by one:
            # the class describes the others.
            self.cache[label] = None if row is None else RB.expectation(
                row[0], row[1], row[2], self.policy.minimum_samples,
                ceiling=ceiling)
        return self.cache[label]

    def _share(self, label):
        row = self.rows.get(label)
        if row is None:
            return None
        total = row[0]+row[1]
        return row[1]/total if total else None

    def _learn(self, label, integrator, seconds):
        row = self.rows.get(label)
        if row is None:
            if len(self.rows) >= PF.MAX_CLASSES:
                return
            row = self.rows[label] = [0, 0, deque(maxlen=PF.MAX_SAMPLES)]
        if integrator:
            row[1] += 1
            if seconds is not None:
                row[2].append(seconds)
        else:
            row[0] += 1
            if seconds is not None:
                self.prefix[0] += 1
                self.prefix[1] += seconds
        self.cache.pop(label, None)

    def _typical_prefix(self):
        return self.prefix[1]/self.prefix[0] if self.prefix[0] else 0.0

    def _facts(self, support):
        """[support, its id, its transport weight once asked for] per distinct support of the pass."""
        if getattr(support, '_compact_ref', None) is not None:
            # A temporary native support of a compact partition: keep its handle.
            from atlas_tectonics._private.integration.geometry.partition_routing_patch import rolling_facts
            return rolling_facts(self, support)
        found = self.identities.get(id(support))
        if found is None or found[0] is not support:
            if len(self.identities) >= self.cached:
                self.identities.clear()
            found = self.identities[id(support)] = [support, support.support_id, False]
        return found

    def _identity(self, support):
        """One digest per distinct support of the pass, no decode."""
        return self._facts(support)[1]

    def _weight(self, support):
        """(support id, encoded bytes) of a support the optional transport takes, else None."""
        found = self._facts(support)
        if found[2] is False:
            found[2] = D.transport(support)
        return found[2]

    def _shippable(self, job):
        other = job[3].get('other_support')
        return self._weight(job[0]) is not None and (other is None or self._weight(other) is not None)

    def _weigh(self, job):
        other = job[3].get('other_support')
        return (self._weight(job[0]),) if other is None else (self._weight(job[0]), self._weight(other))

    def _beyond(self):
        return 0

    def _current(self):
        """Per launch: the timing binding still stands and nothing instruments the parent."""
        parent = self.parent
        record = PF.current_binding(parent.budget, code=parent.code, family=self.family)
        if record['instrumented'] or parent.observer.instrumented or PF.binding_digest(record) != self.digest:
            return 'timing binding changed', 'runtime or instrumentation changed during the pass'
        return None

    def _add_note(self, text):
        self.notes.append(text)
        if len(self.notes) > PF.MAX_DECISIONS:
            del self.notes[:-PF.MAX_DECISIONS]

    def _machine(self, load=None):
        """The unfunded machine and ledger gates of the single-contact planner, for this pass."""
        probe = _Automatic()
        probe.family = self.family    # its memory gate reads this pass's measured peaks
        probe.policy, probe.budget = self.policy, self.parent.budget
        probe.shared_session = getattr(self.parent, 'shared_session', None)
        probe.phase_parent_peak_bytes = self._phase_parent_peak_bytes
        probe.workers = self.policy.workers
        first = self.first_machine_check is None
        admitted = probe._resources(first_sample=first and load is None, retry_sample=not first and load is None,
                                    load=load, rss_cap_bytes=self._rss_cap_bytes)
        self._open_rss_cap = getattr(probe, '_last_rss_cap', self._rss_cap_bytes)
        self._open_manual = getattr(probe, '_last_manual', False)
        self._limiting_resource = getattr(probe, '_limiting_resource', None)
        self._incomplete_rss = getattr(probe, '_last_incomplete_rss', False)
        if admitted:
            self._chosen = getattr(probe, '_last_chosen', None)
        self.gates = probe.decision['gates']
        # Keep the first admission and its sample together; retries report their current gates separately.
        self.machine_checks += 1
        machine = getattr(probe, 'machine', None)
        if self.first_machine_check is None and machine is not None:
            self.first_machine_check = dict(workers=probe.workers if admitted else 0, admitted=admitted,
                gates=list(self.gates), load_series=probe.load_series)
        self.workers, self.cuts = probe.workers if admitted else 0, probe.decision['notes']
        return None if admitted else (probe.decision['reason'], probe.decision['detail'])

    def _batch_spec(self):
        return self.family, self.parent.width_text, self.cutoff

    def _refused(self, refusal):
        """A machine-gate refusal of the first open: RB.LATER to look again, or None if it can never pass.

        Repeated refusals by the same gate keep one note (the latest), so the
        bounded report keeps the pass's earlier notes.
        """
        note = '%s: %s' % refusal
        if self.notes and self.notes[-1].startswith(refusal[0]+': '):
            self.notes[-1] = note
        else:
            self._add_note(note)
        return None if refusal[0] in PERMANENT_GATES else RB.LATER

    def _log_workers(self, workers, source, state, limiting_resource=None):
        if self._log is not None:
            self._log('workers', workers, source, state, limiting_resource)

    def _open(self):
        """The schedule's first batch is worth starting: live machine gates, then the shared session.

        Machine gates are momentary hints (nothing is reserved), so their refusal
        defers the open (RB.LATER), retiring surplus idle workers on a memory
        refusal while keeping warm workers across transient CPU deferrals; a
        refused session or its funding still stops.
        """
        parent, policy = self.parent, self.policy
        shared = getattr(parent, 'shared_session', None)
        try:
            refusal = self._machine()
        except Exception as error:    # unavailable readings defer the optional open, never stop the interval
            note = 'open: '+_text(error)
            if not self.notes or self.notes[-1] != note:
                self._add_note(note)
            return RB.LATER
        if refusal is not None:
            if refusal[0] == 'memory' and not self._incomplete_rss:
                if shared is not None and shared.active():
                    shared.admit_workers(0)
                if self.schedule is not None and self._last_state != 'zero_optional':
                    limit = self._limiting_resource or 'available_ram'
                    self._last_state = 'zero_optional'
                    # Keep retry capacity on self.schedule.workers while recording zero observed admission.
                    self.schedule.note_pressure(limiting_resource=limit, admitted=0)
                    self._log_workers(0, 'pressure_shrink', 'zero_optional', limit)
            return self._refused(refusal)
        self.notes.extend(self.cuts)
        kind, width_text, batch_seconds = self._batch_spec()
        if shared is None:
            shared = D.BatchParallelSession(budget=parent.budget, max_width_m3=G.W._decode(width_text),
                max_leaves=parent.leaves, wall=False, workers=self.workers,
                child_bytes=policy.child_bytes, predicate_units=policy.predicate_units,
                timeout_seconds=policy.timeout_seconds, budget_fraction=policy.budget_fraction,
                keep_workers=policy.keep_workers, batch_seconds=None, kind=kind,
                forward_installed_leaf_cache=policy.keep_workers and self.batch_target is not None)
            if not shared.open(parent.context):
                self.session = None
                self.notes.append('session: %s' % (shared.plan.get('funding') or _public(shared.last_error or 'not opened'))
                                  + unstarted(policy, self.workers))
                return None
            parent.shared_session = shared
            observer = getattr(parent, 'observer', None)
            if observer is not None:
                observer.session = shared
                if hasattr(observer, '_sync_session'):
                    observer._sync_session()
        elif not shared.active():
            reason, detail = shared.ended()
            self.session = None
            self.notes.append('session: %s' % _public(detail or reason)+unstarted(policy, self.workers))
            return None
        else:
            shared.admit_workers(self.workers)
        session = shared.pass_view(self.pass_key, kind=kind, width_text=width_text, batch_seconds=batch_seconds)
        if self._rss_cap_bytes is None:
            self._rss_cap_bytes = self._open_rss_cap
        cut_by_memory = self.workers < self._ceiling and self._limiting_resource is not None
        self._last_state = 'shrink' if cut_by_memory else 'fit'
        self.schedule.set_workers(self.workers, limiting_resource=self._limiting_resource if cut_by_memory else None,
                                  pressure=cut_by_memory, throttled=cut_by_memory)
        self._log_workers(self.workers, 'set_mode_admission' if self._open_manual else 'adaptive_admission',
                          self._last_state, self._limiting_resource if cut_by_memory else None)
        # Known to this pass before it launches anything: its close retires unreached batches.
        self.session = session
        self._attached(shared)
        self._width_mark = MON.tree_mark()    # keep armed even at ceiling so mid-pass shrinks fire
        return session

    def _attached(self, session):
        pass

    def _kept_session(self):
        shared = getattr(self.parent, 'shared_session', None)
        return shared if shared is not None and shared.active() else None

    def _widen(self):
        """Periodic entry point for symmetric mid-pass width adaptation (keeps _widen seam for existing callers)."""
        self._adapt(before_launch=False)

    def _adapt(self, *, before_launch=False):
        """Symmetric mid-pass adaptation: shrink immediately before launch, raise +1 only after WIDTH_RECHECK_SECONDS.

        Returns False only when an incomplete/failed reading defers a new launch without altering live workers.
        """
        mark, schedule = self._width_mark, self.schedule
        if (self.session is None or self.closed or schedule is None or schedule.stopped is not None
                or not getattr(self.session, 'keep', False)):
            return None
        now_clock = perf_counter()
        elapsed = 0.0 if mark is None else now_clock-mark[0]
        recheck = mark is not None and elapsed >= WIDTH_RECHECK_SECONDS
        if not before_launch and not recheck:
            return None
        held = self.workers
        action = None
        try:
            if not self.session.active():    # ended: nothing to adapt, and no more looks
                self._width_mark = None
                return None
            load = None
            if recheck:
                now = self._width_mark = MON.tree_mark()
                load = MON.others_load(mark, now)
                if load is None and not before_launch:    # not read whole: keep limit and start from this mark
                    return None
            # Avoid the 50 ms cpu_percent sleep on pre-launch shrink checks; widening requires recheck + load.
            can_widen = recheck and load is not None
            probe = self._adapt_probe
            if probe is None:
                probe = self._adapt_probe = _Automatic()
            probe.family = self.family
            probe.policy, probe.budget = self.policy, self.parent.budget
            probe.shared_session = getattr(self.parent, 'shared_session', None)
            probe.phase_parent_peak_bytes = self._phase_parent_peak_bytes
            probe.workers = held
            if not probe._resources(first_sample=False, retry_sample=False,
                                    load=0.0 if load is None else load,
                                    rss_cap_bytes=self._rss_cap_bytes, live_adapt=True,
                                    chosen=self._chosen):
                note = 'width: process tree memory could not be read completely'
                if not self.notes or self.notes[-1] != note:
                    self._add_note(note)
                return False
            if self._chosen is None:
                self._chosen = getattr(probe, '_last_chosen', None)
            room = probe._last_room
            live_n = probe._last_kept_count
            dead_pending = probe._last_dead_pending
            exits_pending = probe._last_exits_pending
            budget_ok = probe._last_budget_ok
            units_ok = probe._last_units_ok
            manual = probe._last_manual
            free = probe._last_free_cores
            self.machine_checks += 1
            # Avoid raising past manual pool_ceiling (oscillating raise -> shrink) or adaptive free-core margin.
            cpu_widen_ok = probe._last_cpu_ok(held+1) if manual else free >= held+2
            target, state, limit = room['shrink_target'](live_n)
            if state in ('shrink', 'zero_optional', 'parent_pressure'):
                action = ('shrink', min(held, target), state, limit)
            elif state == 'saturated':
                if held > live_n:
                    limit = room['admit_limiting'](min(held, live_n+1))
                    action = ('shrink', live_n, 'zero_optional' if live_n == 0 else 'saturated', limit)
                elif (can_widen and held < live_n and not dead_pending and held < self._ceiling
                      and cpu_widen_ok and budget_ok(held+1) and units_ok(held+1)):
                    # Raising held <= live_n cancels _retire without spawning a new worker.
                    action = ('recover', held+1, 'recover', None)
                else:
                    self._last_state = 'saturated'
                    return None
            elif held > live_n:
                cap_open = RG.step_down(
                    held,
                    lambda n: probe._last_cpu_ok(n) and room['admit_open'](n) and budget_ok(n) and units_ok(n),
                    floor=1,
                )
                if cap_open < held:
                    new_workers = max(live_n, cap_open)
                    limit = room['admit_limiting'](cap_open+1) if not room['admit_open'](cap_open+1) else None
                    action = ('shrink', new_workers, 'zero_optional' if new_workers == 0 else 'shrink', limit)
            elif (can_widen and held < self._ceiling and not dead_pending
                  and (not exits_pending or held < live_n)
                  and cpu_widen_ok and budget_ok(held+1) and units_ok(held+1)
                  and (held < live_n or room['admit_open'](held+1))):
                action = ('recover', held+1, 'recover', None)
            if action is None:
                self._last_state = state
                return None
        except Exception as error:    # incomplete look defers new starts while keeping _width_mark armed
            note = 'width: '+_text(error)
            if not self.notes or self.notes[-1] != note:
                self._add_note(note)
            return False
        # Apply session transitions outside except so an unconfirmed worker stop propagates.
        kind, new_workers, state, limit = action
        if kind == 'shrink':
            is_pressure = limit is not None
            if new_workers < held or (is_pressure and state in ('zero_optional', 'parent_pressure') and state != self._last_state):
                self.workers = new_workers
                if is_pressure:
                    self._limiting_resource = limit
                self._last_state = state
                schedule.set_workers(new_workers, limiting_resource=limit, pressure=is_pressure)
                self.session.admit_workers(new_workers)
                self._add_note('width: lowered from %d to %d workers (%s%s)' % (
                    held, new_workers, state, ', '+limit if is_pressure else ''))
                self._log_workers(new_workers, 'pressure_shrink' if is_pressure else 'width_shrink', state, limit)
        elif kind == 'recover':
            self.workers = new_workers
            self._last_state = 'fit' if new_workers >= self._ceiling else 'recover'
            self.session.admit_workers(new_workers)
            schedule.set_workers(new_workers, pressure=False, throttled=new_workers < self._ceiling)
            self._add_note('width: raised from %d to %d workers' % (held, new_workers))
            self._log_workers(new_workers, 'pressure_recover', 'recover', None)
        return None

    def _begin(self):
        session = self.session
        if session is not None:
            self._mark = session.stats['adopted'], session.stats['declined'], session.waits

    def _paid(self, label, integrator, seconds):
        """The request the parent just finished: what the pass's estimates and its schedule learn of it."""
        if self._log is not None:
            self._log_piece(label, integrator, seconds)
        if self._own():
            # The parent ran it itself: its stretch is rated against the estimate it had, then learned.
            if self.schedule is not None:
                self.schedule.ran(seconds, integrator=integrator)
            self._learn(label, integrator, seconds)
        elif self._adopted():
            self._learn(label, integrator, None)

    def _log_piece(self, label, integrator, seconds):
        """One consumed request, before the schedule books it. Its microseconds are always the parent's.

        'not rated' is one whose claim waited or was declined first: its time is no clean measurement."""
        schedule, text, head, at, reason = self.schedule, self._recorder.text, None, None, None
        who = 'parent' if self._own() else 'worker' if self._adopted() else 'not rated'
        if schedule is not None:
            head, at = schedule._head, schedule.at
            if who != 'worker':
                reason = text(schedule._why or 'not planned')
        exact = None if head is None or head[4] is None else round(1e6*head[4][0])
        self._log('piece', at, text(label), integrator, who, round(1e6*seconds), reason, exact,
                  head is not None and head[7])
        self._recorder.flush(profiling.ROW_BYTES)

    def _own(self):
        """Whether the parent itself computed the request it just finished."""
        session, mark = self.session, self._mark
        return session is None or mark is None or mark == (
            session.stats['adopted'], session.stats['declined'], session.waits)

    def _adopted(self):
        """Whether the request the parent just finished is a worker's result, adopted."""
        session, mark = self.session, self._mark
        return (session is not None and mark is not None and
                (session.stats['adopted'], session.stats['declined']) == (mark[0]+1, mark[1]))

    def claim(self, request, budget):
        session = self.session
        return None if session is None else session.claim(request, budget)

    def close(self):
        """End of the pass: retire this pass's unreached batches without closing the shared session.

        May be called again. After an interrupt or an unconfirmed shutdown, the
        enclosure's own close retries retirement and closes the shared session:
        nothing here is marked done before it is done.
        """
        self.closed = True      # nothing more is scheduled
        # The weights name issued supports: a closed pass keeps none alive.
        self.identities.clear()
        if self.schedule is not None:
            self.schedule.stop_planning()
        shared = getattr(self.parent, 'shared_session', None)
        if shared is not None and not shared.closed and self.session is not None:
            # An unconfirmed worker shutdown propagates from here; shared_session stays open.
            shared.retire_pass(self.pass_key)
            observer = getattr(self.parent, 'observer', None)
            if (self.family != 'interface' and observer is not None
                    and observer.session is shared and hasattr(observer, '_sync_session')):
                observer._sync_session()
        elif self.session is not None and not self.session.closed:
            # Standalone pass without parent.shared_session retains direct close.
            self.session.close()
        if self.schedule is not None:
            self.schedule.close()
        if shared is not None and self.session is not None:
            shared.clear_pass_callbacks(self.pass_key)

    def summary(self):
        """The pass's bounded report; called once, after close()."""
        session, schedule = self.session, self.schedule
        report = dict(family=self.family, binding=self.digest, workers=self.workers, gates=self.gates,
            first_machine_check=self.first_machine_check, machine_checks=self.machine_checks,
            notes=[_public(note) for note in self.notes[-PF.MAX_DECISIONS:]], prefix_seconds=self._typical_prefix(),
            classes=len(self.rows), exact=self.exact, offered=self.total,
            route='serial', reason=None if self.reason is None else self.reason[0],
            detail=None if self.reason is None else self.reason[1], schedule=None,
            started=0, jobs=0, results=0, decided=0, adopted=0, declined=0, refused=0, waits=0,
            peak_child_rss=0, peak_child_ledger=0, last_error=None, batches=[],
            worker_batches_reporting=0, worker_batches_total=0, worker_filters=None, worker_phase_seconds=None)
        if schedule is not None:
            planned = schedule.report()
            if planned['stopped'] == 'session not opened' and self.notes:
                planned['detail'] = self.notes[-1]      # which gate, lease or owner refused
            # A stop reason may quote a worker's error, which names directories of this machine.
            planned['detail'] = None if planned['detail'] is None else _public(planned['detail'])
            report.update(schedule=planned, route=planned['route'], reason=planned['reason'], detail=planned['detail'])
        if session is not None:
            stats = session.stats
            finished, reporting, sums = session.worker_exact
            names = _Automatic._counter_names()
            report.update(worker_phase_seconds=dict(getattr(session, 'worker_phases', None) or {}) or None)
            report.update(worker_batches_reporting=reporting, worker_batches_total=finished,
                          worker_filters=dict(zip(names, sums or [0]*len(names))) if reporting else None)
            report.update(started=stats['started'], jobs=stats['jobs'], results=stats['results'],
                decided=stats['decided'], adopted=stats['adopted'], declined=stats['declined'],
                refused=stats['refused'], waits=session.waits, peak_child_rss=stats['peak_child_rss'],
                last_error=None if session.last_error is None else _public(session.last_error),
                batches=list(session.rows), batch_rows_missing=stats['retired']-len(session.rows),
                recycled=stats.get('recycled', 0), recycle_seconds=session.seconds['recycle'],
                claim_wait_process_cpu_seconds=session.wait_cpu, peak_child_ledger=stats['peak_child_ledger'])
            if session.batch_seconds is not None:
                report.update(batch_seconds=session.batch_seconds, returned=stats['returned'], extra_batches=schedule.totals.get('extra_batches', 0),
                              leaf_route_missing_adopted=stats['leaf_route_missing_adopted'])
            if session.plan.get('cleanup'):
                report['notes'].append('session directory not removed: %s' % _public(session.plan['cleanup']))
        return report

    def _promote(self, report, label):
        """A pass that started workers is the enclosure's route unless it failed with zero settled."""
        decision = self.parent.decision
        # Both passes' batch workers in one place: 'dispatch' counts the single-contact route only.
        total = decision.setdefault('batch_workers', dict(started=0, jobs=0, results=0, decided=0, adopted=0,
            declined=0, refused=0, peak_child_rss=0, peak_child_ledger=0,
            parent_seconds=dict(planning=0.0, launch=0.0, receive=0.0, adopt=0.0, waited=0.0, recycle=0.0)))
        for name in ('started', 'jobs', 'results', 'decided', 'adopted', 'declined', 'refused'):
            total[name] += report[name]
        for name in ('peak_child_rss', 'peak_child_ledger'):
            total[name] = max(total[name], report[name])
        planned = report['schedule'] or {}
        total['parent_seconds']['planning'] += planned.get('planning_seconds') or 0.0
        for name, seconds in (planned.get('parent_seconds') or {}).items():
            total['parent_seconds'][name] += seconds
        if report['started']:
            detail = '%d %s worker(s) started for %d request(s): %d adopted, %d declined' % (
                report['started'], self.family, report['jobs'], report['adopted'], report['declined'])
            if not (report['adopted'] or report['decided']):
                worker_stop = planned.get('stopped') == 'worker failure'
                if worker_stop or any(row.get('failed') for row in report.get('batches') or ()):
                    failure_detail = (planned.get('detail') if worker_stop else None) or report.get('last_error')
                    if failure_detail:
                        detail = '%s; last_error: %s' % (detail, failure_detail)
                    if decision['route'] == 'parallel':
                        decision['detail'] = '%s; %s' % (decision['detail'], detail)
                    else:
                        decision.setdefault('interface_route',
                                            {name: decision[name] for name in ('route', 'reason', 'detail')})
                        decision.update(route='serial', reason='%s worker failure' % self.family, detail=detail)
                    return
            if decision['reason'] == 'wall batches selected':
                label, detail = 'wall and interface batches selected', '%s; %s' % (decision['detail'], detail)
            else:
                decision['interface_route'] = {name: decision[name] for name in ('route', 'reason', 'detail')}
            decision.update(route='parallel', reason=label, detail=detail)


MAX_SCREEN_VERDICT_BYTES = 8 << 20


class _ScreenVerdicts:
    """One rolling pass owns the leases until lookup, replacement or shutdown."""

    def __init__(self, report):
        self.entries = {}
        self.used = 0
        self.report = report
        report.update(stored=0, consumed=0, headroom_fallback=0, cap_declined=0,
                      cleared_unused=0, overwritten=0, outstanding=0)

    def pop(self, key):
        entry = self.entries.pop(key, None)
        if entry is not None:
            size, lease, value = entry
            lease.close()
            self.used -= size
            self.report['outstanding'] -= 1
            return value

    def store(self, budget, label, key, zero_flux, payload, work, peak, seconds):
        if self.pop(key) is not None:
            self.report['overwritten'] += 1
        size = 512 + (len(payload) if payload is not None else 0)
        if len(self.entries) < KEPT_WALL_HORIZON and self.used+size <= MAX_SCREEN_VERDICT_BYTES:
            with ExitStack() as lease:
                if lease.enter_context(budget.try_reserve(size, category='wall-screen-verdicts')):
                    value = label, zero_flux, payload, work, peak, seconds
                    self.entries[key] = size, lease.pop_all(), value
                    self.used += size
                    self.report['stored'] += 1
                    self.report['outstanding'] += 1
                    return
        self.report['cap_declined'] += 1

    def clear(self):
        self.report['cleared_unused'] += len(self.entries)
        for _, lease, _ in self.entries.values():
            lease.close()
        self.entries.clear()
        self.used = self.report['outstanding'] = 0


class _RollingWalls(_Rolling):
    """The wall pass. One observer per router window keeps the clean-timing rules of the store."""
    family = 'wall'

    def __init__(self, parent):
        self.limit = min(parent.policy.lookahead, parent.policy.horizon)
        self._pinned = False    # the wall at the frontier has not been counted as reached yet
        super().__init__(parent)
        # Dense windows track policy.horizon (not schedule.horizon, which widens to KEPT_WALL_HORIZON
        # for kept workers) so the maximum buffered raw-event budget stays bounded by policy.horizon.
        self.ahead = parent.policy.horizon//self.limit
        self.store = parent.store
        self.pending = PF.fork_store(self.store, self.digest, empty=True)
        self.window = None
        self.instrumented = False
        self.seen = [0, 0, None]    # components and queries offered so far, and the last component
        self.report = dict(family='wall', batches=0, contacts=0, started=0, adopted=0, declined=0,
            peak_child_rss=0, recorded=0, discarded=0, saved=False, reasons={}, recent=[], notes=[],
            batch_seconds=self.batch_target, batch_jobs=self.batch_jobs, minimum_seconds=self.batch_minimum,
            screen={'screened': 0, 'decided': 0, 'supports': 0, 'seconds': 0.0, 'saved': 0.0, 'off': False})
        self.width = None    # the decoded width, once a pass
        self._screen_cache = [None]     # the last screened support's decode: a support's walls come together
        self._class_screen = {}
        self._screen_verdicts = _ScreenVerdicts(self.report['screen'])
        self._late = []     # positions still to screen, nearest last: offered before their class had an estimate
        self._pull = None

    def _fill(self):
        if self._pull is not None:
            self._pull()

    def _settings(self, key):
        return key.rsplit(',', 3)[0] == PF.wall_class_key(self.parent.leaves, self.parent.bucket, 0, 0, 0).rsplit(',', 3)[0]

    def bind(self, components, boxes):
        self.components, self.boxes = components, boxes

    def _label(self, key, axis, end):
        token = axis, end, PF.component_walls(self.components[key][1], self.boxes, self.walls)
        label = self.labels.get(token)
        if label is None:
            label = self.labels[token] = PF.wall_class_key(self.parent.leaves, self.parent.bucket, *token)
        return label

    def _beyond(self):
        components, queries, _ = self.seen
        left = len(self.components)-components
        return left*queries/components if components and left > 0 else 0

    def hungry(self):
        schedule = self.schedule
        return (not self.closed and schedule is not None
                and len(schedule.ahead)+self.limit <= schedule.horizon and schedule.hungry())

    def offer(self, events):
        """One later router window, metadata only: its queries join the lookahead in order."""
        schedule, seen = self.schedule, self.seen
        if schedule is None or self.closed or schedule.stopped is not None:
            return
        try:
            prefix = self._typical_prefix()
            for event in events:
                if 'error' in event:
                    break
                key = event['key']
                if key != seen[2]:
                    seen[0], seen[2] = seen[0]+1, key
                if not event['query']:
                    continue
                seen[1] += 1
                self.total += 1
                support, axis, end = event['support'], event['axis'], event['end']
                exact = None
                if self.exact:
                    held = PF.exact_row(self.store, self.digest, PF.wall_exact_key(
                        self._identity(support), key, axis, end, self.parent.width_text, self.parent.leaves))
                    if held is not None:
                        exact = (held[1], 1.25*held[1]) if held[0] == 'integrator' else (0.0, 0.0)
                job, label = (support, key, axis, dict(end=end)), self._label(key, axis, end)
                verdict = self._screen(schedule, job, label) if exact is None else None
                if verdict == 'decided':
                    exact = (0.0, 0.0)
                schedule.offer(job, prefix, label, exact, screened=verdict == 'integrator')
        except Exception as error:
            schedule._stop('schedule error', _text(error))
        if schedule.stopped is not None:
            self._clear_screen()

    def _clear_screen(self):
        self._late.clear()
        self._screen_verdicts.clear()
        D.WallParallelSession.clear_screen(self._screen_cache)

    def _learn(self, label, integrator, seconds):
        # Only a timed full calculation can give a class its estimate, and only a running schedule can use it.
        live = integrator and seconds is not None and self.schedule is not None and self.schedule.stopped is None
        before = self._expect(label) if live else None
        super()._learn(label, integrator, seconds)
        if not live or before is not None and before[0] > 0:
            return
        now = self._expect(label)
        if now is not None and now[0] > 0:
            waiting = (at for at, entry in enumerate(self.schedule.ahead, self.schedule.position) if entry[3] == label)
            self._late = sorted({*self._late, *waiting}, reverse=True)

    def _look_again(self):
        """Screen the nearest waiting walls, booking each answer as Schedule.offer would have."""
        schedule, late = self.schedule, self._late
        for _ in range(min(len(late), RESCREEN_PER_STEP)):
            at = late.pop()-schedule.position
            if at <= 0:
                continue    # passed, or the parent's next: a screen cannot pay for itself there
            entry = schedule.ahead[at]
            if entry[2] is not None or entry[4] is not None or entry[6] or entry[7]:
                continue
            verdict = self._screen(schedule, entry[0], entry[3])
            if verdict == 'decided':
                entry[4] = 0.0, 0.0
            elif verdict == 'integrator':
                entry[7], entry[5] = True, self._expect(entry[3])[0]/self._share(entry[3])
                schedule._sight += entry[5]     # it added nothing when offered
                schedule._tail_sight = None
                schedule.wake()

    @property
    def screen_consumer(self):
        return self.take_screened if self._screen_verdicts.entries else None

    def take_screened(self, key):
        entry = self._screen_verdicts.pop(key)
        if entry is None:
            return None
        label, zero_flux, payload, work, peak, seconds = entry
        screen = self.report['screen']

        def settle(consumed):
            if consumed:
                screen['consumed'] += 1
                stats = self._class_screen[label]
                stats[1] += seconds
                if stats[0] < 512 or stats[1] > 0:
                    screen['off'] = False
            else:
                screen['headroom_fallback'] += 1

        return zero_flux, payload, work, peak, settle

    def _screen(self, schedule, job, label):
        """Screen only classes for which the lookahead proof pays.

        Only exact zero proofs can displace the parent's prefix. Unresolved walls still pay twice, but the look
        has found the scheduler a full calculation, so the class is credited with the price it now carries.
        """
        screen = self.report['screen']
        found = schedule._estimate(label)
        if found is None or found[0] <= 0 or not self._shippable(job):
            return None    # no estimate, no screen: such a wall stays with the parent
        stats = self._class_screen.get(label)
        if stats is None:
            stats = self._class_screen[label] = [0, 0.0]
        if stats[0] >= 512 and stats[1] <= 0:
            return None
        parent, policy = self.parent, self.parent.policy
        begun = perf_counter()
        if self.width is None:
            self.width = G.W._decode(parent.width_text)    # once a pass
        request = D._wall_request(*job, self.width, parent.leaves)
        # The session's own screen reads nothing of its session, and none may be open yet. One decode of a
        # support serves its consecutive walls: issuing the handle for each was most of a screen's cost.
        cache = self._screen_cache
        same = cache[0] is not None and cache[0][0] is job[0]       # a boolean: no entry is held across the call
        carry = []
        outcome = D.WallParallelSession._screen(None, job[0], None, request,
            scratch_bytes=policy.screen_bytes, scratch_units=policy.screen_units, _cache=cache, _width=self.width,
            _carry_out=carry)
        if carry and outcome == 'decided':
            self._screen_verdicts.store(parent.budget, label, *carry[0])
        # A support counts when its entry is made, not at each retry of one that could not be read yet.
        screen['supports'] += not same and cache[0] is not None and cache[0][0] is job[0]
        elapsed = perf_counter()-begun
        screen['seconds'] += elapsed
        screen['screened'] += 1
        saved = found[0]*schedule.scale if outcome == 'decided' else 0.0
        screen['decided'] += outcome == 'decided'
        screen['saved'] += saved
        stats[0] += 1
        stats[1] += (found[0]/schedule._share(label)*schedule.scale if outcome == 'integrator' else saved)-elapsed
        if stats[0] >= 512 and stats[1] <= 0:
            if all(other[0] >= 512 and other[1] <= 0 for other in self._class_screen.values()):
                screen['off'] = True    # every class screened so far has stopped screening
                D.WallParallelSession.clear_screen(cache)
        else:
            screen['off'] = False
        return outcome

    def prepare(self, jobs):
        """The router enters a window: its clean timings are observed as one bounded set."""
        self.close_batch()
        jobs = list(islice(jobs, self.limit+1))
        if not jobs:
            return
        self.report['batches'] += 1
        self.report['contacts'] += len(jobs)
        observer = self.window = _WallObserver(self.parent.leaves, self.parent.bucket, self.limit)
        observer.exact_floor = self._line()[0]
        shared = getattr(self.parent, 'shared_session', None)
        self._follow(observer, shared if shared is not None and shared.active() else self.session)
        observer.lookahead(self.components, self.boxes)

    @staticmethod
    def _follow(observer, session):
        """A window's observer joins a session of the whole pass: it counts from where that session is.

        Counting from zero, the first wall of every window after the first
        adoption or wait would be filed as adopted or waited.
        """
        observer.session = session
        if session is not None:
            observer._adopted, observer._declined = session.stats['adopted'], session.stats['declined']
            observer._waits = session.waits

    def _attached(self, session):
        if self.window is not None:
            self._follow(self.window, session)

    def _reach(self):
        if self._pinned:
            self._pinned = False
            self.schedule.reached()

    def begin_wall(self):
        schedule = self.schedule
        if schedule is not None:
            self._reach()    # a wall that never came back through wall()
            # As _RollingInterfaces.claim: a timed batch may hand this very row back while its claim
            # waits, so it stays the frontier until the wall is done. Counted as reached now, advance()
            # would retire the batch that ends at it and release the next row to the parent.
            self._pinned = self.batch_target is not None
            if not self._pinned:
                schedule.reached()
            if self._late and schedule.stopped is None:
                try:
                    self._look_again()
                except Exception as error:
                    schedule._stop('schedule error', _text(error))
                    self._clear_screen()
            self._widen()
            schedule.advance()
            if schedule.stopped is not None:
                self._late.clear()
        self._begin()
        if self.window is not None:
            self.window.begin_interface()

    def wall(self, key, axis, end, measured, seconds):
        if self.window is not None:
            self.window.interface(key, axis, end, measured, seconds)
        if self.schedule is not None:
            self._reach()    # outside the guard: an unconfirmed worker stop propagates, as from begin_wall
            try:
                self._paid(self._label(key, axis, end), not ('exact_zero_normal_flux' in measured
                           or 'exact_zero_wall_measure' in measured), seconds)
            except Exception as error:
                self.schedule._stop('schedule error', _text(error))
                self._clear_screen()

    def close_batch(self):
        """The router leaves a window: fold its clean observations. Workers keep running."""
        observer, self.window = self.window, None
        if observer is None:
            return
        report = self.report
        try:
            observed, summary = observer.collect()
            self.instrumented = self.instrumented or observer.instrumented
            if self.parent.code is not None and not self.instrumented:
                PF.fold(self.pending, self.digest, observed)
                report['recorded'] += summary['recorded']
                report['discarded'] += summary['discarded']
            else:
                report['discarded'] += summary['recorded']+summary['discarded']
        except Exception as error:
            report['notes'].append(_text(error))
            del report['notes'][:-PF.MAX_DECISIONS]

    def close(self):
        self._pull = None
        self._pinned = False
        self._clear_screen()
        self.close_batch()
        super().close()

    def finish(self):
        """Commit the pass's clean observations after the enclosure's source and runtime checks."""
        if self.finished:
            return
        self.finished = True
        try:
            self.close()
        except Exception as error:
            # The router and the enclosure already closed this pass; this is a second attempt only.
            self.notes.append('close: '+_text(error))
        parent, report = self.parent, self.report
        binding = parent.decision['binding']
        valid = (parent.code is not None and not binding.get('timing_changed') and
                 not self.instrumented and not self.record['instrumented'] and
                 PF.binding_digest(PF.current_binding(parent.budget, code=parent.code, family='wall')) == self.digest)
        if valid and self.pending['bindings']:
            PF.fold(self.store, self.digest, PF.entry_observations(self.pending, self.digest))
            error = PF.save(self.store)
            _save_samples(self.store)
            report.update(saved=error is None and self.store['path'] is not None, save_error=error)
        elif self.pending['bindings']:
            report['discarded'] += report['recorded']
            report['recorded'] = 0
            report['notes'].append('wall observations discarded for unavailable timing identity or runtime/instrumentation change')
        report['profile'] = PF.summary(self.store, self.digest)
        rolling = self.summary()
        for name in ('started', 'adopted', 'declined', 'peak_child_rss'):
            report[name] = rolling[name]
        # 'batches' keeps its earlier meaning, the router's windows; the workers are under 'rolling'.
        report['windows'], report['rolling'] = report['batches'], rolling
        report['reasons'] = dict((rolling['schedule'] or {}).get('reasons') or
                                 {rolling['reason'] or 'not selected': 1})
        parent.decision['wall_parallel'] = report
        self._promote(rolling, 'wall batches selected')
        self.components = self.boxes = self.parent = self.session = self.schedule = None


class _RollingInterfaces(_Rolling):
    """The moving-interface pass. The enclosure's own observer keeps the store's clean-timing rules."""
    family, adoption = 'interface', 0.0

    def __init__(self, parent, jobs):
        self.order, self.jobs, self.left = deque(), None, 0
        self.borrowed = {}
        self._spent = 0.0       # the schedule's own seconds inside the contact being timed
        self.checkpoint_hits = 0    # contacts the parent restored from a save, listed or not
        super().__init__(parent)
        observer = parent.observer
        if observer is not None and observer.session is not None and hasattr(observer, '_sync_session'):
            observer._sync_session()
        self.components, self.boxes = observer.components, observer.boxes
        if self.schedule is not None and self.components is None:
            self.schedule, self.reason = None, ('no routing views', 'the router offered no views to label contacts')
        if self.schedule is not None:
            # One instance of the lazy lookahead is only counted, a second is read as the parent moves.
            self.left = sum(1 for _ in jobs(True))
            self.jobs = jobs()
            self._fill()

    def _settings(self, key):
        return key.rsplit(',', 2)[0] == PF.class_key(self.parent.leaves, self.parent.bucket, True, 0).rsplit(',', 2)[0]

    def _class_parts(self, key):
        try:
            parts = json.loads(key)
        except ValueError:
            return None
        if (type(parts) is list and len(parts) == 4
                and parts[0] == self.parent.leaves and type(parts[1]) is int
                and type(parts[2]) is bool and type(parts[3]) is int):
            return parts[1], PF.class_key(self.parent.leaves, self.parent.bucket, parts[2], parts[3])
        return None

    def _seed(self):
        self.borrowed = {}
        classes = super()._seed()
        target = getattr(self.parent, 'bucket', None)
        if type(target) is not int:
            return
        min_s = self.policy.minimum_samples
        fallback = {}
        for key, row in classes.items():
            parsed = self._class_parts(key)
            if parsed is None:
                continue
            bucket, label = parsed
            if bucket == target:
                continue
            if not ((row['integrator'] >= min_s and len(row['samples']) >= min(min_s, row['integrator']))
                    or (not row['integrator'] and row['shortcut'] >= min_s)):
                continue
            distance = (abs(bucket-target), bucket <= target, bucket)
            held = fallback.get(label)
            if held is None or distance < held[0]:
                fallback[label] = distance, row
        for label, (_, row) in fallback.items():
            self.borrowed[label] = [row['shortcut'], row['integrator'],
                                    deque((sample[0] for sample in row['samples']), maxlen=PF.MAX_SAMPLES)]

    def _expect(self, label):
        ceiling = self._expect_ceiling()
        if label in self.cache:
            found = self.cache[label]
        else:
            for rows in (self.rows, self.borrowed):
                row = rows.get(label)
                found = None if row is None else RB.expectation(
                    row[0], row[1], row[2], self.policy.minimum_samples, ceiling=ceiling)
                if found is not None:
                    found = *found, row[0]/(row[0]+row[1])
                    break
            self.cache[label] = found
        if found is None:
            return None
        # An answered shortcut saves the parent its seconds too, but the schedule drops a request whose offered
        # prefix outweighs its expectation.
        # shortcut: they are added to the expectation, until atlas-shared prices a prefix that adoption saves whole.
        prefix = self._typical_prefix()
        return found[0]+found[2]*prefix, max(found[1], 1.25*prefix)

    def _share(self, label):
        row = self.rows.get(label)
        total = 0 if row is None else row[0]+row[1]
        if not total:
            row = self.borrowed.get(label)
            total = 0 if row is None else row[0]+row[1]
        return row[1]/total if total else None

    def _label(self, key, paired):
        token = paired, PF.component_walls(self.components[key][1], self.boxes, self.walls)
        label = self.labels.get(token)
        if label is None:
            label = self.labels[token] = PF.class_key(self.parent.leaves, self.parent.bucket, *token)
        return label

    def _beyond(self):
        return self.left

    def _fill(self):
        """Read the lazy lookahead only as far as the schedule asks; never past its horizon."""
        schedule, jobs = self.schedule, self.jobs
        if schedule is None or jobs is None:
            return
        try:
            while schedule.hungry():
                job = next(jobs, None)
                if job is None:
                    self.jobs, self.left = None, 0
                    return
                self.left -= 1
                self.total += 1
                support, key, name, pair = job
                other = pair.get('other_logical_cell_id')
                exact = None
                if self.exact:
                    held = PF.exact_row(self.parent.store, self.digest, PF.exact_key(
                        self._identity(support), key, name,
                        None if pair.get('other_support') is None else self._identity(pair['other_support']),
                        other, self.parent.width_text, self.parent.leaves))
                    if held is not None:
                        seconds = held[1] if held[0] == 'integrator' else self._typical_prefix()
                        exact = seconds, 1.25*seconds
                self.order.append((key, name, other))
                schedule.offer(job, 0.0, self._label(key, other is not None), exact)
        except Exception as error:
            schedule._stop('schedule error', _text(error))

    def checkpoint_consumed(self, key, name, other):
        """From the enclosure's observer: the parent restored this contact from a save and claimed nothing."""
        self._spent = 0.0
        self.checkpoint_hits += 1
        schedule = self.schedule
        if schedule is None or self.closed:
            return
        if self.order and self.order[0] == (key, name, other):
            self.order.popleft()
            schedule.checkpoint_consumed()
            self._fill()
        else:
            schedule.unlisted()

    def _attached(self, session):
        # The opening span was chosen before admission. Price its launch against the visible pool we got.
        if _adaptive_default(self.policy):
            self.schedule._price(session)
        # The enclosure's observer must not teach the store a timing taken beside these workers.
        if self.parent.observer.session is not session:
            self.parent.observer.session = session
            if hasattr(self.parent.observer, '_sync_session'):
                self.parent.observer._sync_session()

    def claim(self, request, budget):
        """The issuer's seam for every contact: where the parent is, then its funded result if any."""
        schedule = self.schedule
        pinned = False
        if schedule is not None and not self.closed:
            begun = perf_counter()
            order = self.order
            if order and order[0] == (request['logical_cell_id'], request['constraint_name'],
                                      request['other_logical_cell_id']):
                # IF-1 must be able to reassign this exact frontier row while claim waits.
                pinned = self.family == 'interface' and self.policy.batch_seconds is not None
                if not pinned:
                    order.popleft()
                    schedule.reached()
            else:
                schedule.unlisted()
            self._widen()
            self._fill()
            schedule.advance()
            # This seam lies inside the contact's timing: a plan, a launch or the opening of the
            # session made here is the schedule's work, not the contact's.
            self._spent = perf_counter()-begun
        self._begin()
        claim_begun = perf_counter()
        result = super().claim(request, budget)
        if result is None and self.session is not None:
            self._spent += perf_counter()-claim_begun
        if pinned:
            begun = perf_counter()
            self.order.popleft()
            schedule.reached()
            self._fill()
            schedule.advance()
            self._spent += perf_counter()-begun
        return result

    def observed(self, key, other, integrator, seconds):
        """From the enclosure's observer, after each contact: what the parent itself just paid.

        False when the schedule's own work ran inside this contact's timing:
        the pass then learns the contact without those seconds, and the
        observer keeps the timing out of the store.
        """
        spent, self._spent = self._spent, 0.0
        clean = spent < OWN_WORK
        if self.schedule is not None and not self.closed:
            self._paid(self._label(key, other is not None), integrator, seconds if clean else max(0.0, seconds-spent))
        return clean

    def finish(self):
        if self.finished:
            return
        self.finished = True
        try:
            self.close()
        except Exception as error:
            self.notes.append('close: '+_text(error))
        rolling = self.summary()
        rolling['checkpoint_hits'] = self.checkpoint_hits
        self.parent.decision['interface_batches'] = rolling
        self._promote(rolling, 'interface batches selected')
        self.components = self.boxes = self.parent = self.session = self.schedule = self.jobs = None


def open_wall_batches(observer, components, boxes):
    """Lazily attach wall scheduling to the ordinary automatic enclosure only."""
    parent = getattr(observer, '_automatic', None)
    if parent is None:
        return None
    controller = getattr(observer, 'wall_batches', None)
    if controller is None:
        try:
            rolling = parent.policy is not None and parent.policy.batch_seconds is not None
            controller = observer.wall_batches = (_RollingWalls if rolling else _WallBatches)(parent)
        except Exception as error:
            parent.decision['notes'].append('wall selection unavailable: '+_text(error))
            return None
    controller.bind(components, boxes)
    return controller


def open_interface_batches(observer, session, jobs):
    """Attach the rolling interface pass, or None. ``jobs()`` gives a fresh lazy lookahead;
    ``jobs(True)`` gives one that is only counted and may yield anything.

    A single-contact session that the enclosure opened and that is still open
    after its one prepare owns this pass, and nothing is attached beside it:
    the budget has room for one optional owner. One that decided serial there
    has closed, and leaves the pass to the batches. Never raises an Exception.
    """
    parent = getattr(observer, '_automatic', None)
    if (parent is None or session is not None and not getattr(session, 'closed', False)
            or parent.policy is None or parent.policy.batch_seconds is None):
        return None
    try:
        controller = observer.interface_batches = _RollingInterfaces(parent, jobs)
    except Exception as error:
        parent.decision['notes'].append('interface batches unavailable: '+_text(error))
        return None
    return controller


def open_automatic(*, budget, max_width_m3, max_leaves, policy=None, context=None):
    """Selection for one ALE call: ``.session``, ``.observer`` and ``.finish()``.

    Either part may be None: no interface session leaves that pass serial;
    the observer lazily attaches bounded wall sessions to the wall pass. No
    observer means nothing is timed. ``context`` is the caller's strict
    reference ExecutionContext, if it holds one. Never raises an Exception:
    whatever goes wrong here is a recorded reason to stay serial.
    """
    automatic = _Automatic()
    try:
        automatic._open(budget, max_width_m3, max_leaves, ALE_DEFAULT_POLICY if policy is None else policy, context)
        if automatic.observer is not None:
            automatic.observer._automatic = automatic
    except Exception as error:
        automatic.session = automatic.observer = None
        automatic._serial('selection error', _text(error))
    return automatic


def last_decision():
    """Detached copy of this process's most recent selection decision, or None."""
    return PF.last_decision()


def decisions():
    """Detached copies of this process's last decisions, oldest first (at most eight)."""
    return PF.decisions()
