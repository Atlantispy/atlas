"""Cost models for single contacts and rolling worker batches.

The single-contact planner selects the paying set of eligible jobs
from conservative serial costs and measured worker overheads.

A rolling schedule looks a bounded distance ahead of the parent in
the router's own order, groups upcoming requests into batches of a target
expected cost and gives each batch to one one-shot worker of a batch session.
It never computes, validates or adopts anything: the session and the issuer
do that, at the parent's serial position, exactly as without a schedule.

What it decides, from estimates alone:

* whether enough eligible work is expected in this pass at all. The threshold
  is applied once, before the first worker is started, to the work in sight
  plus the work beyond the lookahead at the rate seen in it;
* which requests the parent keeps: unknown ones, known exact shortcuts,
  requests that cannot be shipped, and everything in front of a batch. A
  batch begins where the parent, running everything before it itself, would
  arrive no earlier than the batch's worker finishes; so parent and workers
  all compute, and nobody stands waiting;
* where a batch ends: at the target seconds, the job limit or the transport
  capacity, before a request that would carry it more than a quarter past
  the target, and before a batch that is already held. Past its target a
  batch grows only while the parent would still arrive after it, and never
  beyond twice the target;
* whether a batch pays: the seconds by which it brings the parent forward
  must cover a worker's fixed cost, and half of what the best batch in sight
  would bring. When no batch can be cut that the parent would not wait for,
  the one that brings the parent furthest forward is taken if it pays, wait
  included: a large request on an otherwise idle worker, for instance.

Finished batches correct it, and so does the parent: the realised seconds of
each batch, and of each stretch of the target seconds that the parent itself
ran, rescale the class expectations within fixed bounds. The seconds of an
identical earlier request are never rescaled. When the seconds the finished
batches took off the parent stay below what the parent spent on them, the
schedule stops for the rest of its pass. A batch that ran for more than twice
what its classes had ever suggested is a surprise and is left out of that
verdict, wait and work alike: whoever had run it would have been busy as
long, and it says nothing about whether batches pay. A failed worker, an
inactive session or a failed gate also stops the schedule. A stopped schedule
is never restarted and nothing is retried. The one exception comes before any
batch: a first session that only the machine and ledger gates refused (free cores,
memory, budget or predicate units at that moment) is looked for again, at growing
intervals of the schedule's clock and a bounded number of times, while the
parent goes on serially; a late session only changes which later requests are
offered to workers, never the parent's order or what it adopts.

An Exception of the schedule's own steps (its estimates, its plan, its gate,
its books) is a recorded reason to stop. What its session raises is not: the
session keeps its failures to itself except a worker that could not be
confirmed stopped, and that one must reach the caller.

Bounds: at most ``horizon`` requests ahead, ``workers`` running batches,
twice as many held batches (four times for a kept endpoint session, and for
timed hand-backs a quarter of the horizon if that is more, while it can fund
one more), ``batch_jobs`` requests and ``capacity`` encoded
bytes in one batch, and a fixed number of rows in its report. Estimates,
seconds and decisions never enter an issued record, a receipt row, a measure
or any identity.
SPDX-License-Identifier: AGPL-3.0-only
"""
from collections import deque
from itertools import combinations
from time import perf_counter

from atlas_shared.machine.resources_monitor import Timings

HANDBACK_MAX_SCALE = 32.0
SCALE = (0.25, 2.0)  # bounds of that rescaling
HANDBACK_MIN_SCALE = 0.5  # hand-back floor: the class estimate is already the lower quartile
PROBATION = 3        # finished batches before the realised saving may stop the schedule
REPLAN = 64          # requests the parent passes before a declined plan is looked at again
BACKOFF = 4          # a plan declined again and again is looked at this many times less often
RECENT = 8           # launched batches named in the report
OVERSHOOT = 1.25     # below its target a batch takes no request that would carry it further than this
GROW = 2.0           # past its target a batch grows no further than this, and only while nobody would wait
PARTIAL = 0.5        # share of the target a batch needs before it is cut while more may still be offered
RATED = 0.1          # share of the target of class-estimated work a batch needs to rate its class estimates
PREFERRED = 0.5      # a batch nobody waits for is started only if it brings this share of the best in sight
DEFER = 5.0          # seconds before a first session the machine gates refused is looked for again
DEFER_MAX = 30.0     # the interval doubles up to this
DEFERRALS = 48       # refused first opens before the pass stops looking (about 23 minutes)
LATER = object()     # what session() returns when only the machine gates refused: open again later
_FAILED = object()   # a guarded step of the schedule's own raised, and the schedule has stopped


def _own(clock, work, alive, slowdown):
    """When the parent finishes ``work`` seconds of its own contacts begun at ``clock``.

    Until ``alive``, when the last worker of the plan ends, the parent runs
    ``slowdown`` times slower: the threads that watch its workers share its
    interpreter.
    """
    if clock >= alive or slowdown == 1:
        return clock+work
    fits = (alive-clock)/slowdown
    return clock+work*slowdown if work <= fits else alive+(work-fits)


own_estimate = _own


def schedule(costs, eligible, *, workers, startup, transfer, contention, benefit_ratio, parent_slowdown=1.0):
    """Best set of at most ``workers`` eligible positions to dispatch; pure.

    costs are conservative serial seconds in router order, zero for unknown
    work. The parent walks the list from time zero. The k-th launched job is
    launched at k*transfer and its worker finishes startup+contention*cost
    later; the parent adopts it on reaching its position, at the later of the
    two times plus transfer. Every other position costs the parent its own
    seconds, parent_slowdown times as many while any worker of the plan is
    still alive (1 models an unaffected parent). Only one prepare exists, so
    a job at the head of the queue can never be worth a worker: the parent
    would only wait for it.

    A set pays when its saving is positive and at least benefit_ratio times
    the overhead it costs, len(set)*(startup+transfer). ``selected`` is the
    paying set with the largest saving (fewer jobs, then earlier ones, on a
    tie), so a second job that adds too little never costs the first its
    worker. ``considered`` is the set with the largest saving whether or not
    it pays; ``saving`` and ``overhead`` describe the selected set, or the
    considered one when nothing is selected.
    """
    prefix = [0.0]
    for cost in costs:
        prefix.append(prefix[-1]+cost)
    serial, best, chosen, worth, selected = prefix[-1], 0.0, (), 0.0, ()
    # Rounding may neither turn a saving of exactly nothing into a gain nor
    # let a larger set displace an equal smaller one.
    noise = 1e-9*max(1.0, serial)
    sizes = range(1, min(workers, len(eligible))+1)
    ordered = sorted(eligible) if sizes else ()
    for size in sizes:
        for positions in combinations(ordered, size):
            ends = [order*transfer+startup+contention*costs[position] for order, position in enumerate(positions)]
            alive, clock, done = max(ends), 0.0, 0
            for position, end in zip(positions, ends, strict=True):
                clock = _own(clock, prefix[position]-prefix[done], alive, parent_slowdown)
                clock = max(clock, end)+transfer
                done = position+1
            # Work behind the last dispatched position costs the same either
            # way, so it is left out and cannot cancel against the total.
            saving = prefix[done]-clock
            if not chosen or saving > best+noise:
                best, chosen = saving, positions
            if (saving > noise and saving >= benefit_ratio*size*(startup+transfer)
                    and (not selected or saving > worth+noise)):
                worth, selected = saving, positions
    return dict(selected=selected, considered=chosen, serial_seconds=serial,
                saving=worth if selected else best, overhead=len(selected or chosen)*(startup+transfer))


def expectation(shortcut, integrator, samples, minimum_samples, ceiling=None):
    """(expected integrator seconds, high seconds) of one contact of a class, or None while unknown.

    The expectation is the observed share of contacts that reached the
    integrator times the mean of the kept integrator seconds; the high value
    is 1.25 times the largest of them. A class seen at least minimum_samples
    times and only ever as an exact shortcut is known and costs nothing.
    Contacts counted without a timing change the share, never the mean.

    With a ceiling, the mean is that of the kept seconds below it. Requests
    at least that long are remembered one by one where they can be; a few of
    them among sixteen samples would otherwise price every contact of their
    class as a large one, which the cheap many are not.
    """
    if integrator >= minimum_samples and len(samples) >= min(minimum_samples, integrator):
        usual = samples if ceiling is None else [seconds for seconds in samples if seconds < ceiling] or samples
        return integrator/(integrator+shortcut)*sum(usual)/len(usual), 1.25*max(samples)
    if not integrator and shortcut >= minimum_samples:
        return 0.0, 0.0
    return None


def line(start, hand):
    """(floor, ceiling) between requests remembered one by one and those a class describes: a new worker's measured
    start plus the hand-over. While no start is measured, nothing is kept one by one and a class has no ceiling."""
    return (float('inf'), None) if start is None else (start+(hand or 0.0),)*2


class _Window:
    """Requests that one worker would take, in order, from one first request on."""
    __slots__ = ('rows', 'start', 'count', 'cost', 'prefix', 'adopted_prefix', 'shortcut_prefix',
                 'high', 'size', 'shared')

    def __init__(self, rows):
        # rows: every request a worker may take, as
        # (entry, index, expected, prefix, adopted_prefix, shortcut_prefix, high, arrival, sizes)
        self.rows, self.start, self.count = rows, 0, 0
        self.cost = self.prefix = self.adopted_prefix = self.shortcut_prefix = self.high = 0.0
        self.size, self.shared = 0, {}

    def first(self):
        """When the parent reaches the window's first request, running everything before it itself."""
        return self.rows[self.start][7]

    def added(self, sizes):
        shared, total = self.shared, 0
        for identity, amount in sizes:
            if identity not in shared:
                total += amount
        return total

    def add(self):
        """Take the newest row."""
        if not self.count:
            self.start = len(self.rows)-1
        _, _, expected, prefix, adopted_prefix, shortcut_prefix, high, _, sizes = self.rows[-1]
        self.count += 1
        self.cost += expected
        self.prefix += prefix
        self.adopted_prefix += adopted_prefix
        self.shortcut_prefix += shortcut_prefix
        self.high += high
        for identity, amount in sizes:
            held = self.shared.get(identity, 0)
            if not held:
                self.size += amount
            self.shared[identity] = held+1

    def drop(self):
        """The parent keeps the first request after all."""
        _, _, expected, prefix, adopted_prefix, shortcut_prefix, high, _, sizes = self.rows[self.start]
        self.start += 1
        self.count -= 1
        if not self.count:
            self.cost = self.prefix = self.adopted_prefix = self.shortcut_prefix = self.high = 0.0
            self.size = 0
            self.shared.clear()
            return
        self.cost -= expected
        self.prefix -= prefix
        self.adopted_prefix -= adopted_prefix
        self.shortcut_prefix -= shortcut_prefix
        self.high -= high
        for identity, amount in sizes:
            self.shared[identity] -= 1
            if not self.shared[identity]:
                del self.shared[identity]
                self.size -= amount

    def span(self):
        return (self.start, self.count, self.cost, self.prefix,
                self.adopted_prefix, self.shortcut_prefix, self.high, self.first())


class Schedule:
    """One pass's rolling schedule over the requests its router offers, in order.

    ``session()`` returns an opened batch session, or None when none could be
    opened; it is called when the first batch is worth starting. It may return
    LATER instead when only the machine gates refused: it is then called again
    once a deferral interval has passed and a batch is still worth starting.
    ``estimate(label)`` returns the (expected, high) seconds of a class, or
    None while it is unknown. ``beyond()`` estimates how many requests follow
    the lookahead. ``gate()``, if given, returns None or the (reason, detail)
    that ends the schedule. ``shippable(job)``, if given, says whether a
    request fits the optional transport, and ``weigh(job)`` names what it
    would ship as (identity, encoded bytes) pairs, of which one batch holds
    at most ``capacity`` bytes. ``adoption`` is the share of a request's
    exact prefix the parent still pays when a worker answers it; at ``0.0``
    the parent adopts every shipped item directly, so avoided time is
    ``expected`` (plus any unshared shortcut prefix) without ``/ s`` scaling.
    No method raises an Exception of its own: a failure here is a recorded
    reason to stop. ``advance`` and ``reached`` let through what the session
    raises, which is an unconfirmed worker shutdown and nothing else.
    """
    def __init__(self, *, session, estimate, beyond, workers, batch_seconds, batch_jobs, horizon,
                 minimum_seconds, benefit_ratio,
                 timeout_seconds, family=None, gate=None, shippable=None, weigh=None, capacity=None, adoption=1.0,
                 share=None, cutoff_seconds=None, fill=None, replan=REPLAN, clock=perf_counter,
                 reversible_pause=False, kept_session=None, window_stride=0, adapt=None):
        self._open, self._estimate, self._beyond, self._gate = session, estimate, beyond, gate
        self._shippable = (lambda job: True) if shippable is None else shippable
        self._weigh = (lambda job: ()) if weigh is None else weigh
        self._share = (lambda label: None) if share is None else share
        self._fill = fill
        self._adapt = adapt
        self._kept_session = kept_session
        self._full_window = max(1, horizon-window_stride)
        self.capacity, self.cutoff = capacity, cutoff_seconds
        self.reversible_pause = bool(reversible_pause)    # pause, not stop, without timed handbacks
        self.workers, self.target, self.limit, self.horizon = workers, batch_seconds, batch_jobs, horizon
        self.minimum, self.family = minimum_seconds, family
        self.timeout = timeout_seconds
        # 2b: a plan's start, hand-over and worth are those measured for the worker it would use (_price).
        self.ratio, self._kind = benefit_ratio, 'new'
        self._times, self._kinds = Timings(), {}
        self.startup = self.transfer = self.worth = 0.0
        self.adoption, self.replan, self.clock = adoption, replan, clock
        self.session = None
        # ahead: [job, prefix seconds, held batch or None, class label, exact estimate or None,
        #         seconds in sight, whether it must stay with the parent, whether it was screened]
        self.ahead, self.live = deque(), deque()
        self.pending = deque()    # IF-1: references to already-offered rows, never a second offer
        self.position = self.offered = 0
        self.closed, self._closing, self.stopped, self.engaged = False, False, None, False
        self._paused = False
        self._pauses = self._pause_stretches = self._probation_judged = 0
        self._pause_realized = 0.0
        self._uses_on_finish = False
        self.reason = self.detail = None
        self._rescale()
        self._stretch, self._head = [0.0, 0.0], None
        self._plans, self._captured, self._spans, self._ready = {}, set(), {}, deque()
        self._probation_avoided = self._probation_spent = self._attributed_overhead = 0.0
        self._sight, self._tail_sight, self._free, self._wanted = 0.0, 0.0, 0, 0
        self._again, self._declined = None, 0
        self._retry, self._deferrals = None, 0
        self.totals = dict(batches=0, jobs=0, expected_seconds=0.0, avoided_seconds=0.0, finished=0,
                           longest_lookahead=0, projected_seconds=None, plans=0, planning_seconds=0.0,
                           stretches=0, waited_seconds=0.0, judged=0, surprises=0,
                           checkpoint_consumed=0, checkpoint_speculated=0, checkpoint_excluded_batches=0)
        self.reasons, self.recent = {}, deque(maxlen=RECENT)
        # Requests the parent ran itself, with their seconds, by the reason that stood when it took each one.
        self.parent_reasons, self._standing, self._why = {}, None, None
        self.at = None     # the offered position the parent is on, None for a request that was never offered
        self.log = None    # write(kind, *values) of an optional diagnostic record, or None
        self.pressure_events = 0
        self.min_admitted_workers = workers
        self.last_limiting_resource = None
        self.throttled_seconds = 0.0
        self._throttled_since = None

    def offer(self, job, prefix, label, exact=None, *, screened=False):
        """One upcoming request, in router order.

        ``prefix`` is the parent's typical exact-prefix seconds for it,
        ``label`` its class and ``exact`` the (expected, high) seconds of an
        identical earlier request, if one is known. A screened integrator uses
        the class's conditional body time and continues to learn its scale.
        """
        found = exact if exact is not None else self._estimate(label)
        sight = 0.0 if found is None else found[0]
        if screened and exact is None:
            share = self._share(label)
            if share:
                sight /= share
        if screened and self._again is not None and self._again[5] is not None and sight >= self.target:
            self._again = None
        self.ahead.append([job, prefix, None, label, exact, sight, False, screened])
        self._sight += sight
        if self._tail_sight is not None:
            self._tail_sight += sight
        self._free += 1
        self.offered += 1
        if len(self.ahead) > self.totals['longest_lookahead']:
            self.totals['longest_lookahead'] = len(self.ahead)

    def _tail_sight_seconds(self):
        if self._tail_sight is None:
            tail = 0.0
            for entry in reversed(self.ahead):
                if entry[2] is not None:
                    break
                tail += entry[5]
            self._tail_sight = tail
        return self._tail_sight

    def hungry(self):
        """Whether the router should show more: never beyond the horizon, nor beyond a round of work.

        A round is the target seconds for the parent and for each worker, and
        at least two unassigned requests for each of them: a request that is
        a batch of its own must not hide the ones behind it, and the tail
        behind the last held batch keeps at least one target in sight. A plan
        that found too little behind the parent's own stretch asks for as much again.
        """
        lanes = self.workers+1
        return (not self.closed and not self._closing and self.stopped is None
                and len(self.ahead) < (min(self.horizon, max(self.replan, 2*lanes)) if self._paused else self.horizon)
                and (self.offered < self._wanted or self._sight*self.scale < lanes*self.target
                     or self._free < 2*lanes or self._tail_sight_seconds()*self.scale < self.target))

    def _pass_span(self, passed):
        passed['batch'] = None
        passed['passed'] = True
        completed = passed.pop('completed', None)
        if completed is not None:
            self._spans.pop(passed['index'], None)
            self._ready.append((passed['index'], passed, completed))

    def reached(self):
        """The parent is about to run its next offered request; whether no batch holds it.

        Batches wholly behind the parent are returned to their session.
        """
        kept, self._head = True, None
        if self.stopped is not None:
            self._why = self.stopped
        elif not self.ahead:
            self._why = 'nothing ahead'
        if self.ahead:
            entry = self.ahead.popleft()
            if entry[2] is None:
                self._sight -= entry[5]
                self._free -= 1
                self._head = entry
                if self.stopped is None:
                    self._why = ('lead-time frontier' if entry[6] == 'lead-time frontier' else
                                 'batch not bound' if entry[6] else self._standing or 'not planned')
            else:
                kept, self._head = False, entry
                if self.stopped is None:
                    self._why = 'batch handed back'
            if not self.ahead:
                self._tail_sight = 0.0
            elif entry[2] is not None:
                if not ((self.live and self.live[-1]['last'] > self.position)
                        or (self.pending and self.pending[-1][1] > self.position)):
                    self._tail_sight = max(0.0, self._sight)
        position = self.at = self.position
        self.position += 1
        while self.live and self.live[0]['last'] < position:
            passed = self.live.popleft()
            if self.session is not None:
                # Stops a worker nobody will ask; an unconfirmed stop propagates from the session.
                self.session.retire(passed['batch'])
            self._pass_span(passed)
        if not self.ahead:
            self._tail_sight = 0.0
        elif not self.live and not self.pending:
            self._tail_sight = max(0.0, self._sight)
        return kept

    def checkpoint_consumed(self):
        """The next offered query was restored at its native serial position.

        Never claim/adopt/wait for its worker answer or learn its read time.
        Retire a batch only when every position it covers has been consumed;
        partial batches remain owned for their still-needed later members.
        """
        entry = self.ahead[0] if self.ahead else None
        held = None if entry is None else entry[2]
        pos = self.position
        self.totals['checkpoint_consumed'] += 1
        if self.log is not None:
            self.log('restored', pos)
        if held is not None and held['last'] >= pos:
            self.totals['checkpoint_speculated'] += 1
            if not held.get('checkpoint_excluded', False):
                # Aggregate worker time cannot separate a cached member from
                # its uncached siblings. Exclude this whole batch from rate
                # and avoided-time learning; actual worker costs remain costs.
                held['checkpoint_excluded'] = True
                self.totals['checkpoint_excluded_batches'] += 1
        self.reached()
        self.unlisted()     # no parent numerical sample for a restored query
        if self.session is not None:
            while self.pending and self.pending[0][1] < self.position:
                self.session.discard_returned(self.pending.popleft()[3])
        while self.live and self.live[0]['last'] < self.position:
            passed = self.live[0]
            if self.session is not None:
                # Existing retirement confirms stop before returning funding.
                # A failed stop propagates and retains this batch for close.
                self.session.retire(passed['batch'])
            self.live.popleft()
            self._pass_span(passed)

    def unlisted(self):
        """The parent is about to run a request that was never offered: nothing is learned of it."""
        self._head, self._why, self.at = None, 'never offered', None

    def ran(self, seconds, *, integrator=None):
        """The parent itself ran the request it last reached, which no batch held.

        Every stretch of the target seconds that it runs so is rated as a
        finished batch is: realised against expected. A pass whose workers
        went through a poor region learns from its own requests when the work
        becomes worth a worker again.
        """
        entry, self._head = self._head, None
        why, self._why = self._why or 'not planned', None
        booked = self.parent_reasons.setdefault(why, [0, 0.0])
        booked[0] += 1
        booked[1] += seconds
        paused_stretch = False
        if self._paused and entry is not None and not self.closed:
            self._pause_realized += max(0.0, seconds-entry[1])
            if self._pause_realized >= self.target:
                paused_stretch = True
                self._pause_stretches += 1
                self._price(self.session)
                cooldown = 1 << min(4, self._pauses-1)
                if self._pause_stretches >= cooldown and self._pause_realized >= self.worth:
                    self._paused = False
                    self._probation_judged = 0
                    self._probation_avoided = self._probation_spent = 0.0
                    self._standing = self._again = None
                self._pause_realized = 0.0
        again = self._again
        if again is not None and entry is not None and again[5] is not None:
            # A declined plan sleeps through cheap shortcuts, but a rated stretch of real work wakes it.
            spent = again[5]+max(0.0, seconds-entry[1])
            self._again = None if spent >= RATED*self.target else (*again[:5], spent)
        if entry is None or self.closed or entry[4] is not None:
            return      # nothing reached, or a request remembered one by one: it says nothing of its class
        found = self._estimate(entry[3])
        if found is None or found[0] <= 0:
            return
        share = self._share(entry[3]) if self.family == 'wall' else None
        if integrator is False and share is not None and share < 0.75 and not entry[7]:
            return
        held = self._stretch
        held[0] += max(0.0, seconds-entry[1])
        held[1] += found[0]/share if share and (entry[7] or (share < 0.75 and integrator is True)) else found[0]
        if held[1] >= self.target or (paused_stretch and max(held[1], held[1]*self.scale) >= RATED*self.target):
            ratio = (HANDBACK_MAX_SCALE if self._cutoff() is not None and held[0] >= HANDBACK_MAX_SCALE*held[1]
                     else held[0]/held[1])
            self._times.add((self.family, 'worker', 'slowdown'), ratio)
            held[0] = held[1] = 0.0
            self.totals['stretches'] += 1
            self._rescale()

    def _figure(self, kind, figure, stored=None):
        """A figure measured for this kind of worker: this pass's, else the run's earlier passes', else the stored
        one given; None while there is none."""
        return self._times.figure((self.family, kind, figure), None if stored is None else (stored,))

    def line(self, start=None, hand=None):
        """This pass's line for a new worker (module line), from its measured start and hand-over; start and hand
        are the stored figures, taken only where nothing is measured in the run."""
        return line(self._figure('new', 'start', start), self._figure('new', 'hand', hand))

    def _idle(self, session):
        """Whether a kept worker is idle: the condition for the kept price."""
        if session is None and self._kept_session is not None:
            session = self._kept_session()
        return session is not None and getattr(session, 'keep', False) and any(
            worker.batch is None for worker in getattr(session, 'kept', ()))

    def _price(self, session):
        """2b: this plan's overhead and worth, by whether a kept worker is idle."""
        self._kind = 'kept' if self._idle(session) else 'new'
        # Nothing is charged for a start or a hand-over until one is measured.
        start, hand = (self._figure(self._kind, name) for name in ('start', 'hand'))
        self.startup, self.transfer = start or 0.0, hand or 0.0
        self.worth = self.ratio*(self.startup+self.transfer)
        return start, hand

    def _cutoff(self):
        return self.cutoff if self.cutoff is not None else getattr(self.session, 'batch_seconds', None)

    def _pausable(self):
        return self._cutoff() is not None or self.reversible_pause

    def _price_member(self, entry, base=None):
        """(plain, exact, pref, high, expected, avoided, adopted_pref, shortcut_pref) for one entry."""
        given = entry[4] is not None
        if base is None:
            found = entry[4] if given else self._estimate(entry[3])
            if found is None:
                return None
            plain = 0.0 if given else found[0]
            if entry[7]:
                share = self._share(entry[3])
                if share:
                    plain /= share
            exact = found[0] if given else 0.0
            pref, high = entry[1], found[1]
        else:
            plain, exact, pref, high = base[:4]
        expected = exact if given else plain*self.scale
        s = (1.0 if expected > 0 else 0.0) if given or entry[7] else self._share(entry[3])
        adopted_pref = 0.0 if s is None else s*pref
        shortcut_pref = 0.0 if s is None else (1.0-s)*pref
        avoided = 0.0 if expected <= 0 else (
            expected+shortcut_pref if self.adoption == 0.0
            else expected+pref*(1.0-self.adoption) if (s is None or given)
            else (expected/s if s > 0 else 0.0)+pref*(1.0-self.adoption))
        return plain, exact, pref, high, expected, avoided, adopted_pref, shortcut_pref

    def _batch_fits(self, count, size, added, cost, body_prefix, expected, prefix, job_limit, *, now=None, first=None):
        """Whether one request fits a batch after count queued members (and at count=0 for caps)."""
        if count >= job_limit:
            return False
        if self.capacity is not None and size+added > self.capacity:
            return False
        if not count:
            return True
        cutoff = self._cutoff()
        if cutoff is not None:
            return (cost+body_prefix)+(expected+prefix) <= cutoff
        grown = cost+expected
        if cost < self.target and grown <= OVERSHOOT*self.target:
            return True
        if now is None or first is None:
            return False
        # Past its target a batch grows only while the parent would still arrive after it.
        return grown <= GROW*self.target and now+self.startup+grown+body_prefix+prefix <= first

    def _rescale(self):
        figure = self._times.figure((self.family, 'worker', 'slowdown'))
        minimum, maximum = SCALE if self._cutoff() is None else (HANDBACK_MIN_SCALE, HANDBACK_MAX_SCALE)
        if self.family == 'wall':
            minimum = HANDBACK_MIN_SCALE
        self.scale = 1.0 if figure is None else min(maximum, max(minimum, figure))

    def _on_wait(self):
        if self._fill is not None:
            if self.family == 'wall':
                self._fill()    # advances the physical router; its input and resource errors must propagate
            else:
                self._guard(self._fill)
        self.advance()

    def advance(self):
        """Start whatever is worth starting now. Cheap when nothing changed since it last looked.

        The session's own calls (check, launch) are made outside every guard:
        whatever they raise is a worker that could not be confirmed stopped.
        """
        if self.closed or self._closing:
            return
        session = self.session
        handback = session is not None and getattr(session, 'batch_seconds', None) is not None
        settled = False     # the session was checked and settled, and nothing was started since
        if handback:
            if not session.check():
                return self._stop(*session.ended())
            if self._guard(self._cuts, session) is _FAILED:
                return self._recover(session, 'hand-back scheduling failed', self.detail)
            self._retire_passed(session)
            if self._guard(self._settle, session) is _FAILED:
                return self._recover(session, 'hand-back accounting failed', self.detail)
            if self.stopped is not None or self._paused:
                self._release_pending(session, permanent=self.stopped is not None)
                return
            # Nothing was started since that settle unless the owed rows went out as a batch.
            started = self.totals['batches']
            if self.pending and not self._dispatch_pending(session, settled=True):
                return
            settled = self.totals['batches'] == started
        if self.stopped is not None:
            return
        if session is None and self._retry is not None and self.clock() < self._retry:
            return      # the machine gates refused the first session: nothing can start before the retry
        # A kept endpoint session's check may receive a finished batch, which frees its worker: it is made
        # before the count of running workers. Every other family keeps the count's early return first.
        # A paused schedule without handbacks still settles what it launched, and starts nothing new.
        early = (session is not None and not handback and (
            self._paused or self.family == 'endpoint-volume' and getattr(session, 'keep', False)))
        if early and not self._checked(session):
            return
        if self._paused:
            return
        running = 0 if session is None else session.running()
        if self._sleeping(session, running):
            return
        if session is not None and not handback and not early and not self._checked(session):
            return
        if self._paused:
            return      # that check may itself have paused the schedule
        # Pre-submit adapt runs outside _guard so an unconfirmed worker stop propagates.
        room = room_workers = None
        if session is not None and self._adapt is not None:
            if running < self.workers and self.ahead:
                room, room_workers = self._has_room(session, handback), self.workers
                can_launch = bool(room)
            else:
                can_launch = False
            if self._adapt(before_launch=can_launch) is False:
                if self.stopped is not None or self._paused:
                    if handback:
                        self._release_pending(session, permanent=self.stopped is not None)
                    return
                if can_launch:
                    self._later(session, False, running)
                    return
            elif self.stopped is not None or self._paused:
                if handback:
                    self._release_pending(session, permanent=self.stopped is not None)
                return
        if self.workers == 0 and running == 0 and session is not None and self.pending:
            self._release_pending(session, permanent='lead-time frontier')
            self._again = None
        adapted = True
        while running < self.workers:
            if handback and settled:
                settled = False     # the first turn only: every figure above is still the session's
            elif handback:
                room = room_workers = None
                # A previous launch may already be done but still own its kept worker.
                if not session.check():
                    return self._stop(*session.ended())
                if self._guard(self._cuts, session) is _FAILED:
                    return self._recover(session, 'hand-back scheduling failed', self.detail)
                self._retire_passed(session)
                if self._guard(self._settle, session) is _FAILED:
                    return self._recover(session, 'hand-back accounting failed', self.detail)
                if self.stopped is not None or self._paused:
                    self._release_pending(session, permanent=self.stopped is not None)
                    return
                if self.pending and not self._dispatch_pending(session, settled=True):
                    return
                if self.stopped is not None:
                    return
                running = session.running()
                if running >= self.workers:
                    break
            elif not adapted:
                room = room_workers = None
            if not adapted and session is not None and self._adapt is not None:
                room, room_workers = self._has_room(session, handback), self.workers
                can_launch = bool(room)
                if self._adapt(before_launch=can_launch) is False:
                    if self.stopped is not None or self._paused:
                        if handback:
                            self._release_pending(session, permanent=self.stopped is not None)
                        return
                    if can_launch:
                        self._later(session, False, running)
                        return
                elif self.stopped is not None or self._paused:
                    if handback:
                        self._release_pending(session, permanent=self.stopped is not None)
                    return
                if self.workers == 0 and running == 0 and session is not None and self.pending:
                    self._release_pending(session, permanent='lead-time frontier')
                    self._again = None
                if running >= self.workers:
                    break
            adapted = False
            job_limit = room if room is not None and room_workers == self.workers else self._has_room(session, handback)
            room = room_workers = None
            if not job_limit:
                break
            self.totals['plans'] += 1
            begun = self.clock()
            chosen = self._guard(self._choose, begun, job_limit)
            if chosen is _FAILED:
                return
            self.totals['planning_seconds'] += self.clock()-begun
            if chosen is None:
                return self._later(session, True, running)
            members, cost, prefix, high, finish, first, last = chosen
            if self._gate is not None:
                refusal = self._guard(self._gate)
                if refusal is _FAILED:
                    return
                if refusal is not None:
                    return self._stop(*refusal)
            if session is None:
                session = self._open()    # outside _guard so unconfirmed worker stops propagate
                if session is LATER:
                    return self._defer()
                self.session = session
                if session is None:
                    return self._stop('session not opened', 'the optional session, its storage or its owner was refused')
                session.on_wait = self._on_wait
                if hasattr(session, 'on_finish'):
                    session.on_finish = self._on_finish
                    self._uses_on_finish = True
                handback = getattr(session, 'batch_seconds', None) is not None
            timeout = min(self.timeout, max(120.0, self.startup+4*max(1.0, self.scale)*high))
            refused = session.stats['refused']
            batch = session.launch([entry[0] for entry in members], timeout)
            if batch is None:
                if not session.active():
                    return self._stop(*session.ended())
                if session.stats['refused'] == refused:
                    # Nothing was refused funding: this request list cannot be bound. Its
                    # requests stay with the parent, and what follows them is looked at again.
                    for entry in members:
                        entry[6] = True
                    self._note('batch not bound', str(session.last_error)[:200])
                    continue
                # Looked at again as soon as the session holds less: waiting longer teaches nothing.
                self._note('worker funding refused', 'the envelope, baseline or transport of a batch was refused')
                return self._later(session, False, running)
            if self._guard(self._launched, batch, members, cost, prefix, finish, first, last, timeout) is _FAILED:
                return
            running += 1
        # Every worker is busy, or as much is held as may be: looked at again when that changes.
        self._standing = 'every worker busy' if running >= self.workers else 'as much held as may be'
        self._later(session, False, running)

    def _guard(self, step, *operands):
        """One step of the schedule's own: its Exception is a recorded reason to stop, never raised."""
        try:
            return step(*operands)
        except Exception as error:
            self._stop('schedule error', '%s: %s' % (type(error).__name__, error))
            return _FAILED

    def _launched(self, batch, members, cost, prefix, finish, first, last, timeout, *,
                  returned=False, positions=None, contributions=None):
        """The schedule's books for a batch its session has just started."""
        held = dict(batch=batch, first=self.position+first, last=self.position+last, estimate=finish,
                    index=batch['index'])
        self._spans[batch['index']] = held
        if returned and any(entry[2].get('checkpoint_excluded', False) for entry in members):
            held['checkpoint_excluded'] = True
            self.totals['checkpoint_excluded_batches'] += 1
        # What of its expected seconds came from class estimates, unscaled, and what from identical requests.
        self._kinds[batch['index']] = self._kind
        if contributions is None:
            priced = [self._price_member(entry) for entry in members]
            batch['avoided_estimates'] = tuple(0.0 if item is None else item[5] for item in priced)
            self._plans[batch['index']] = (
                sum(0.0 if item is None else item[0] for item in priced),
                sum(0.0 if item is None else item[1] for item in priced),
                prefix, cost)
        else:
            batch['avoided_estimates'] = tuple(row[5] for row in contributions)
            self._plans[batch['index']] = (sum(row[0] for row in contributions),
                sum(row[1] for row in contributions), prefix, cost)
        timed = getattr(self.session, 'batch_seconds', None) is not None
        if positions is None and (timed or self.log is not None):
            # A chosen batch can leave holes: positions are those of the actual rows.
            offsets = {id(entry): self.position+index for index, entry in enumerate(self.ahead)}
            positions = [offsets[id(entry)] for entry in members]
        if self.log is not None:
            runs, end = [], 0    # skipped, taken, skipped, taken... from position 0: short for any batch
            for at in positions:
                if runs and at == end:
                    runs[-1] += 1
                else:
                    runs += [at-end, 1]
                end = at+1
            self.log('batch', batch['index'], returned, runs)
            batch['log'] = self.log    # the session adds the worker's times when it finishes the batch
        if timed:
            if contributions is None:
                contributions = [
                    (0.0, 0.0, entry[1], 0.0, 0.0, 0.0) if item is None else item[:6]
                    for entry, item in zip(members, priced, strict=True)]
            rows = [(entry, position, contribution, token)
                for entry, position, contribution, token in
                zip(members, positions, contributions, batch['tokens'], strict=True)]
            batch['schedule'] = held, rows
        for entry in members:
            entry[2] = held
            if not returned:
                self._sight -= entry[5]
                self._free -= 1
        self._tail_sight = None
        # live is kept in order of 'last' (a cut re-sorts it): the new batch goes after its equals, as a sort would put it.
        at = len(self.live)
        while at and self.live[at-1]['last'] > held['last']:
            at -= 1
        self.live.insert(at, held)
        self.engaged, self._declined = True, 0
        self.totals['batches'] += 1
        self.totals['jobs'] += len(members)
        self.totals['expected_seconds'] += cost
        if returned:
            self.totals['extra_batches'] = self.totals.get('extra_batches', 0)+1
        self.recent.append(dict(index=batch['index'], first=held['first'], last=held['last'],
                                jobs=len(members), expected_seconds=round(cost, 3), timeout_seconds=timeout))

    def _cuts(self, session):
        """Keep an accepted prefix on its fit; give its unstarted rows priority without re-offering them."""
        cuts = session.take_handbacks()
        for held, last, rows in cuts:
            held['last'] = last
            plan = self._plans.get(held['index'])
            if plan is not None:
                self._plans[held['index']] = (
                    max(0.0, plan[0]-sum(r[2][0] for r in rows)),
                    max(0.0, plan[1]-sum(r[2][1] for r in rows)),
                    max(0.0, plan[2]-sum(r[2][2] for r in rows)),
                    max(0.0, plan[3]-sum(r[2][4] for r in rows)),
                )
            self.pending.extend(rows)
        if cuts:
            self._tail_sight = None
            self.pending = deque(sorted(self.pending, key=lambda row: row[1]))
            self.live = deque(sorted(self.live, key=lambda row: row['last']))
            self._again = None
        while self.pending and (self.pending[0][1] < self.position or (
                self.pending[0][1] == self.position and self.pending[0][3] not in session.returned)):
            session.discard_returned(self.pending.popleft()[3])

    def _retire_passed(self, session):
        # This calls a resource owner: an unconfirmed stop must bypass scheduler error/retry.
        # Peek and retire before forgetting the span, retaining it if termination fails.
        while self.live and self.live[0]['last'] < self.position:
            passed = self.live[0]
            session.retire(passed['batch'])
            self.live.popleft()
            self._pass_span(passed)
            self._again = None

    def _checked(self, session):
        # A worker that failed is noticed here, before anything further is started.
        if not session.check():
            self._stop(*session.ended())
            return False
        return self._guard(self._settle, session) is not _FAILED and self.stopped is None

    def _has_room(self, session, handback):
        if session is None:
            return self.limit
        held = len(session.batches)
        if not handback:
            if self.family == 'endpoint-volume' and getattr(session, 'keep', False):
                # Received batches wait for the parent's claims with their workers already free: twice as many
                # may be held as elsewhere, while the session can fund one more.
                return self.limit if held < 4*self.workers and (not held or session.can_hold_batch()) else 0
            return self.limit if held < 2*self.workers else 0
        total_left = sum(batch['left'] for batch in session.batches)
        available = max(2*self.workers*self.limit, self.horizon)-total_left
        # Finished timed batches wait for the parent with their workers free and one envelope between them:
        # the session's funding and the answers still owed bound them long before this count does.
        if (available <= 0 or held >= max(4*self.workers, self.horizon//4)
                or (held and not session.can_hold_batch())):
            return 0
        if total_left and available < min(self.limit, max(1, self.limit//8)):
            return 0    # a sliver beside held answers: wait for a batch's worth to drain
        return min(self.limit, available)

    def note_pressure(self, *, limiting_resource=None, admitted=None):
        """Record pressure without altering retry capacity (used on refused first opens)."""
        if admitted is not None and admitted < self.min_admitted_workers:
            self.min_admitted_workers = admitted
        self.pressure_events += 1
        if limiting_resource is not None:
            self.last_limiting_resource = limiting_resource
        if self._throttled_since is None:
            self._throttled_since = self.clock()

    def set_workers(self, workers, *, limiting_resource=None, pressure=False, throttled=None):
        """Apply a live worker limit (>= 0). Raising clears stale deferral; shrinking takes effect immediately."""
        workers = max(0, int(workers))
        previous = self.workers
        self.workers = workers
        if workers < self.min_admitted_workers:
            self.min_admitted_workers = workers
        if workers > previous:
            self._again = None
        if pressure:
            self.note_pressure(limiting_resource=limiting_resource)
        elif throttled is False or (throttled is None and workers > previous):
            if self._throttled_since is not None:
                self.throttled_seconds += max(0.0, self.clock()-self._throttled_since)
                self._throttled_since = None

    def widen(self, workers):
        """A higher worker limit mid-pass: a plan that found every worker busy is worth making again."""
        if workers > self.workers:
            self.set_workers(workers)

    def wake(self):
        """New timing evidence mid-pass: plan again on the next advance instead of sleeping out a backoff."""
        self._again = None

    def _sleeping(self, session, running):
        if self._again is None:
            return False
        position, offered, ran, kept, answers, _ = self._again
        if self.position < position and self.offered < offered and running >= ran:
            batches = session.batches if session is not None else ()
            if len(batches) >= kept and (not answers or sum(b['left'] for b in batches) >= answers):
                return True
        self._again = None
        return False

    def _release_row(self, session, marker):
        entry, position, _, token = self.pending.popleft()
        session.discard_returned(token)
        if position >= self.position and entry[2] is not None:
            entry[2], entry[6] = None, marker
            self._sight += entry[5]
            self._tail_sight = None
            self._free += 1

    def _release_pending(self, session, permanent):
        while self.pending:
            self._release_row(session, permanent)

    def _trim_frontier(self, session, lead):
        """Leave to the parent the owed rows it reaches before a worker could return each of them alone.

        ``lead``: the seconds a new batch takes to start and hand over.
        Returns the seconds until the parent reaches the first owed row that is kept, or None.
        """
        now = arrival = self.clock()
        for position, entry in enumerate(self.ahead, self.position):
            if not self.pending:
                break
            if position == self.pending[0][1]:
                price = self._price_member(entry, self.pending[0][2])
                if position > self.position and arrival-now >= lead+entry[1]+(price[4] if price else 0.0):
                    return arrival-now
                self._release_row(session, 'lead-time frontier')
                self._again = None
            held = entry[2]
            if held is None:
                price = self._price_member(entry)
                arrival += entry[1]+(price[4] if price else 0.0)
            else:
                if held['batch'] is not None and not session.done(held['batch']):
                    arrival = max(arrival, held['estimate'])
                arrival += entry[1]*self.adoption

    def _dispatch_pending(self, session, *, settled=False):
        """Normal new batch funding for the earliest owed rows, within the same running/held bounds.

        ``settled``: the caller has just checked and settled the session, so the first turn does not repeat it.
        """
        while self.pending:
            if settled:
                settled = False
            else:
                if not session.check():
                    self._stop(*session.ended())
                    return False
                if self._guard(self._cuts, session) is _FAILED:
                    return self._recover(session, 'hand-back scheduling failed', self.detail)
                self._retire_passed(session)
                if self._guard(self._settle, session) is _FAILED:
                    return self._recover(session, 'hand-back accounting failed', self.detail)
                if self._paused or self.stopped is not None:
                    self._release_pending(session, permanent=self.stopped is not None)
                    return False
            while self.pending and self.pending[0][1] <= self.position:
                self._release_row(session, 'lead-time frontier')
                self._again = None
            if not self.pending:
                break
            running = session.running()
            if self.workers == 0 and running == 0:
                self._release_pending(session, permanent='lead-time frontier')
                self._again = None
                self._standing = 'every worker busy'
                self._later(session, False, running)
                return False
            if self._sleeping(session, running):
                return False
            job_limit = self._has_room(session, True) if running < self.workers else 0
            if self._adapt is not None:
                can_launch = job_limit > 0
                prev_workers = self.workers
                if self._adapt(before_launch=can_launch) is False:
                    if self.stopped is not None or self._paused:
                        self._release_pending(session, permanent=self.stopped is not None)
                        return False
                    if can_launch:
                        self._later(session, False, running)
                        return False
                elif self.stopped is not None or self._paused:
                    self._release_pending(session, permanent=self.stopped is not None)
                    return False
                if self.workers == 0 and running == 0:
                    self._release_pending(session, permanent='lead-time frontier')
                    self._again = None
                    self._standing = 'every worker busy'
                    self._later(session, False, running)
                    return False
                if self.workers != prev_workers:
                    job_limit = self._has_room(session, True) if running < self.workers else 0
            if not job_limit:
                self._standing = 'every worker busy' if running >= self.workers else 'as much held as may be'
                self._later(session, False, running)
                return False
            if self._gate is not None:
                refusal = self._guard(self._gate)
                if refusal is _FAILED:
                    return self._recover(session, 'hand-back gate failed', self.detail)
                if refusal is not None:
                    return self._recover(session, *refusal)
            start, hand = self._price(session)
            if start is None:
                start = 0.0 if self._kind == 'new' else (self._figure('new', 'start') or 0.0)
            if hand is None:
                hand = 0.0 if self._kind == 'new' else (self._figure('new', 'hand') or 0.0)
            lead = start+hand
            reach = self._trim_frontier(session, lead)
            if not self.pending:
                break
            # A batch of owed rows is back before the parent reaches its first row, or is that row alone.
            chosen, contributions, shared, size, cost, prefix_sum = [], [], set(), 0, 0.0, 0.0
            short = False
            try:
                for row in self.pending:
                    entry = row[0]
                    sizes = self._weigh(entry[0])
                    added = sum(amount for identity, amount in sizes if identity not in shared)
                    plain, exact, pref, high, expected, avoided, _, _ = self._price_member(entry, row[2])
                    if not self._batch_fits(len(chosen), size, added, cost, prefix_sum, expected, pref, job_limit):
                        break
                    if chosen and reach is not None and lead+cost+prefix_sum+expected+pref > reach:
                        short = True
                        break
                    chosen.append(row)
                    contributions.append((plain, exact, pref, high, expected, avoided))
                    size += added
                    cost += expected
                    prefix_sum += pref
                    shared.update(identity for identity, _ in sizes)
            except Exception as error:
                return self._recover(session, 'hand-back transport failed', str(error))
            if len(chosen) == job_limit < min(self.limit, len(self.pending)) and cost < PARTIAL*self.target:
                self._standing = 'as much held as may be'
                self._later(session, False, running)
                return False
            if not chosen:
                return self._recover(session, 'hand-back transport refused', 'the owed head cannot fit one batch')
            if short and reach is not None and cost-max(0.0, lead+cost+prefix_sum-reach)-self.transfer < self.worth:
                # A reach-cut fragment does not pay its hand-over: the parent runs its head.
                self._release_row(session, 'lead-time frontier')
                self._again = None
                continue
            members = [row[0] for row in chosen]
            prefix, high = prefix_sum, sum(row[3] for row in contributions)    # cost was summed as they were chosen
            timeout = min(self.timeout, max(120.0, self.startup+4*max(1.0, self.scale)*high))
            refused = session.stats['refused']
            batch = session.launch([entry[0] for entry in members], timeout)
            if batch is None:
                if session.active() and session.batches and refused != session.stats['refused']:
                    self._note('worker funding refused', 'waiting for held batch funding')
                    self._later(session, False, running)
                    return False
                if not session.active():
                    self._stop(*session.ended())
                    return False
                return self._recover(session, 'hand-back dispatch refused', session.last_error or
                                     'the existing worker or funding admission refused')
            for _ in chosen:
                self.pending.popleft()
            finish = self.clock()+self.startup+cost+prefix
            if self._guard(lambda: self._launched(batch, members, cost, prefix, finish,
                    chosen[0][1]-self.position, chosen[-1][1]-self.position, timeout,
                    returned=True, positions=[row[1] for row in chosen],
                    contributions=contributions)) is _FAILED:
                return self._recover(session, 'hand-back accounting failed', self.detail)
            self._again = None
        return True

    def _recover(self, session, reason, detail):
        """A real refusal cannot turn an owed return into a decline: use existing whole-session recovery."""
        self._stop(reason, detail)
        session.cause = session.cause or reason
        session.last_error = '' if detail is None else str(detail)[:4096]
        session.owner.revoke()    # confirmed-stop failures propagate, with all funding retained
        self.pending.clear()
        return False

    def _fits(self, window, now, expected, prefix, sizes, job_limit):
        """Whether the window may take one more request."""
        return self._batch_fits(window.count, window.size, window.added(sizes), window.cost,
                                window.prefix, expected, prefix, job_limit, now=now,
                                first=window.first() if window.count else None)

    def _choose(self, now, job_limit):
        """The next batch as (entries, expected, prefix, high, finish, first, last), or None with a note.

        One walk along the lookahead beside the parent's own arrival, taken as
        if it ran everything that no batch holds yet. A window slides along
        the requests a worker may take: it grows while it can, and where it
        cannot, it is one candidate batch; then its first request is left to
        the parent and it moves on. The earliest candidate that the parent would
        not wait for is started, if it pays and brings at least half of what
        the best candidate would. Otherwise the candidate that brings the parent
        furthest forward is, if that pays; while the router still has more to
        show for a window that is too small to judge, that second choice waits
        for it except for wall spans that cannot grow any further.
        """
        session = self.session
        self._price(session)
        rows, spans, gates = [], [], []
        window, arrival, seen = _Window(rows), now, None
        sight, known, unassigned = 0.0, 0, 0
        for index, entry in enumerate(self.ahead):
            job, prefix, held = entry[0], entry[1], entry[2]
            if held is not None:
                # A batch never reaches across one that is already held.
                while window.count:
                    spans.append(window.span())
                    window.drop()
                if held is not seen:
                    seen = held
                    if held['batch'] is not None and not session.done(held['batch']):
                        # Still running: (its first request ahead, the parent's arrival there, its finish).
                        gates.append((index, arrival, held['estimate']))
                arrival = max(arrival, held['estimate'])+prefix*self.adoption
                continue
            unassigned += 1
            priced = self._price_member(entry)
            if priced is None:
                arrival += prefix
                continue
            _, _, _, high, expected, _, adopted_pref, shortcut_pref = priced
            known += 1
            sight += expected
            if expected > shortcut_pref and not entry[6] and self._shippable(job):
                sizes = self._weigh(job)
                while window.count and not self._fits(window, now, expected, prefix, sizes, job_limit):
                    spans.append(window.span())
                    window.drop()
                if self._fits(window, now, expected, prefix, sizes, job_limit):
                    rows.append((entry, index, expected, prefix, adopted_pref, shortcut_pref, high, arrival, sizes))
                    window.add()
            arrival += prefix+expected
        projected = sight+self._beyond()*(sight/unassigned if unassigned else 0.0)
        if not self.engaged:
            self.totals['projected_seconds'] = projected
        if not known:
            return self._note('no compatible observations', 'no request in the lookahead has an estimate')
        if not self.engaged and self._kind == 'new' and projected < self.minimum:
            return self._note('eligible work below threshold',
                'expected %.3f s of eligible work in this pass (%.3f s in a lookahead of %d); threshold %.3f s'
                % (projected, sight, len(self.ahead), self.minimum))
        starved = (window.count and window.cost < PARTIAL*self.target
                   and len(self.ahead) < self._full_window and self._beyond() > 0)
        if not starved:
            if self.family == 'wall':
                self._wanted = 0
            # Nothing more will be offered behind this window, or it is worth cutting as it stands.
            while window.count:
                spans.append(window.span())
                window.drop()
        elif self.family == 'wall' and window.count == job_limit:
            # The full span is closed even without a following request. Its shorter
            # suffixes can still grow, so leave them for the next router window.
            spans.append(window.span())
        best = short = None
        rated = []
        for span in spans:
            start, count, cost, prefix, adopted_pref, shortcut_pref, high, first = span
            if cost <= shortcut_pref:
                continue
            finish = now+self.startup+cost+prefix
            wait = max(0.0, finish-first)
            # What the parent would have paid for these requests itself, less what it still pays.
            gain = cost+adopted_pref*(1.0-self.adoption)-wait
            last = rows[start+count-1][1]
            for index, reached, estimate in gates:
                if index > last:
                    # A batch in front of one still running only helps as far as that one lets it.
                    gain = max(reached, estimate)-max(reached-gain, estimate)
            value = gain-self.transfer
            if value < self.worth:
                if short is None or value > short[0]:
                    short = value, count, cost
                continue
            if not wait and (self.family != 'wall' or first-finish >= 0.25*cost):
                rated.append((value, span, finish, last))
            if best is None or value > best[0]:
                best = value, span, finish, last
        chosen = None
        if best is not None:
            # A small batch that nobody waits for must not take the worker a far better one needs.
            enough = PREFERRED*min(best[0], self.target)
            chosen = next((found[1:] for found in rated if found[0] >= enough), None)
            # A growing wall tail cannot extend any of the spans already scored.
            if chosen is None and (not starved or self.family == 'wall'):
                chosen = best[1:]
        if chosen is not None:
            (start, count, cost, prefix, _, _, high, _), finish, last = chosen
            if (self._cutoff() is not None and self._beyond() > 0
                    and len(self.ahead) < self._full_window
                    and cost < min(0.25*self.target, max(self.worth, 0.5))):
                starved = True
            else:
                return [row[0] for row in rows[start:start+count]], cost, prefix, high, finish, rows[start][1], last
        if starved:
            # The router is asked for as much again as the lookahead holds, and at least one of its windows.
            self._wanted = self.offered+max(REPLAN, len(self.ahead))
            return self._note('lookahead still growing', 'too little lies behind the parent\'s own work to cut a batch yet')
        if short is not None:
            return self._note('predicted saving does not cover overheads',
                'the best batch, %d request(s) expecting %.3f s, would bring the parent %.3f s forward; '
                'a worker must bring %.3f s' % (short[1], short[2], short[0], self.worth))
        return self._note('nothing to dispatch', 'no known request ahead is expected to need a worker')

    def _worker_telemetry(self, index, row):
        body, total, kind = row['body_seconds'], row.get('total_seconds'), self._kinds.pop(index, None)
        if kind is not None and body is not None and total is not None:
            self._times.add((self.family, kind, 'start'), max(0.0, total-body))
        if row.get('peak_rss'):
            self._times.add((self.family, 'worker', 'peak'), row['peak_rss'])
        if kind is not None and row.get('receive_seconds') is not None:
            # A batch never received gives no hand-over.
            self._times.add((self.family, kind, 'hand'), (row.get('start_seconds') or 0.0)+row['receive_seconds'])

    def _rate_prefix(self, plan, body, returned):
        plain, known, prefix, launch = plan
        if body is None:
            return False
        excess = max(0.0, body-known-prefix)
        expected = max(plain, launch-known)
        rated = plain > 0 and (expected >= RATED*self.target
                              or (returned and excess >= PARTIAL*min(self.target, self._cutoff())))
        if rated:
            sample = HANDBACK_MAX_SCALE if excess >= HANDBACK_MAX_SCALE*plain else excess/plain
            self._times.add((self.family, 'worker', 'slowdown'), sample)
        if returned:
            return excess > SCALE[1]*max(expected, RATED*self.target)
        return rated and excess > SCALE[1]*expected

    def _capture_row(self, row, session):
        """Capture one finished session log row once, holding it until its span is passed."""
        index = row['index']
        held = self._spans.get(index)
        if held is not None and 'completed' in held:
            return
        self.totals['finished'] += 1
        body = row['body_seconds']
        if index in self._kinds:
            self._worker_telemetry(index, row)
        # A wait is charged with its own batch: one for a batch still held is not yet set against it.
        self.totals['waited_seconds'] += row['waited_seconds']
        if 'overhead_seconds' in row:
            overhead = row['overhead_seconds']
            self._attributed_overhead += overhead
        else:
            non_waited = 0.0 if session is None else sum(seconds for name, seconds in session.seconds.items() if name != 'waited')
            overhead = max(0.0, non_waited-self._attributed_overhead)
            self._attributed_overhead += overhead
        compact = (body, row['waited_seconds'], row.get('avoided_seconds', 0.0), overhead, bool(row.get('returned')))
        if held is not None and not held.get('passed', False) and not self.closed:
            held['completed'] = compact
        else:
            self._spans.pop(index, None)
            self._ready.append((index, held, compact))

    def _drain_ready(self):
        """Settle every ready completed batch into schedule totals and rescale expectations."""
        settled = False
        while self._ready:
            settled = True
            index, held, (body, waited, avoided, overhead, returned) = self._ready.popleft()
            plan = self._plans.pop(index, (0.0, 0.0, 0.0, 0.0))
            plain, known, prefix, _ = plan
            if held is not None and held.get('checkpoint_excluded', False):
                self.totals['judged'] += 1
                continue
            self.totals['avoided_seconds'] += avoided
            if self._cutoff() is not None:
                if held is not None and 'prefix_surprise' in held:
                    surprise = held['prefix_surprise']
                else:
                    surprise = self._rate_prefix(plan, body, returned)
            elif returned:
                surprise = body is not None and max(0.0, body-known-prefix) > SCALE[1]*max(plain, RATED*self.target)
            elif body is not None and plain >= RATED*self.target:
                ratio = max(0.0, body-known-prefix)/plain
                self._times.add((self.family, 'worker', 'slowdown'), ratio)
                surprise = ratio > SCALE[1]
            else:
                surprise = False
            if surprise:
                self.totals['surprises'] += 1
                continue
            self.totals['judged'] += 1
            self._probation_judged += 1
            self._probation_avoided += avoided
            self._probation_spent += waited+overhead
        if settled:
            self._rescale()
            if self._pausable():
                if (self.stopped is None and not self._paused and self._probation_judged >= PROBATION
                        and self._probation_avoided < self._probation_spent):
                    self._paused = True
                    self._pauses += 1
                    self._pause_realized = self._pause_stretches = 0
                    self._again = None
                    self._note('batches are not paying', 'pausing new dispatch until a profitable parent stretch')
                    if self.pending:
                        self._release_pending(self.session, permanent=False)
            elif self.totals['judged'] >= PROBATION and self._probation_avoided < self._probation_spent:
                self._stop('batches are not paying', '%d finished batch(es) took %.3f s off the parent and cost it %.3f s'
                           % (self.totals['judged'], self._probation_avoided, self._probation_spent))

    def _on_finish(self, row):
        if self._guard(self._capture_row, row, self.session) is not _FAILED and self.closed:
            self._guard(self._drain_ready)

    def _settle(self, session):
        """Fold newly finished batches: realised seconds rescale expectations and may stop the schedule."""
        if self._cutoff() is not None:
            timings = session.take_timings()
            for row in timings:
                index = row['index']
                if index in self._kinds:
                    self._worker_telemetry(index, row)
                held = self._spans.get(index)
                if held is not None and not held.get('checkpoint_excluded'):
                    held['prefix_surprise'] = self._rate_prefix(self._plans[index], row['body_seconds'], row['returned'])
            if timings:
                self._rescale()
        if not self._uses_on_finish:
            self._captured &= {row['index'] for row in session.log}
            for row in session.log:
                index = row['index']
                if index not in self._captured:
                    self._captured.add(index)
                    self._capture_row(row, session)
        self._drain_ready()

    def _defer(self):
        """Only the machine gates refused the first session: look again later, a bounded number of times."""
        self._deferrals += 1
        if self._deferrals > DEFERRALS:
            return self._stop('session not opened', 'the machine gates refused all %d first opens of this pass'
                              % self._deferrals)
        self._retry = self.clock()+min(DEFER_MAX, DEFER*2**(self._deferrals-1))
        self._note('session deferred', 'the machine gates refused a first session (%d so far); the parent '
                   'goes on serially and it is looked for again later' % self._deferrals)
        return None

    def _note(self, reason, detail):
        self.reason, self.detail = reason, detail
        self.reasons[reason] = self.reasons.get(reason, 0)+1
        self._standing = reason
        return None

    def _later(self, session, declined, running):
        """Look again when the parent has moved on, more was offered, a worker is free or less is held.

        ``running`` is what this look believed was running, its own launches
        included: a worker that exited while another was being launched then
        counts as a change, and is not read back as the state to wait on.
        """
        step = self.replan
        offered = self.offered+step
        if declined and self.offered < self._wanted:
            offered = self._wanted      # what the plan asked the router for
        elif declined:
            # A plan declined again and again is looked at less and less often.
            self._declined += 1
            step *= min(BACKOFF, self._declined)
            offered = self.offered+step
        batches = session.batches if session is not None else ()
        answers, timed = 0, self._cutoff() is not None
        if timed and not declined and running < self.workers:
            # Blocked on held answers: look again once a batch's worth of them has drained.
            total_left = sum(b['left'] for b in batches)
            drain = min(self.limit, max(1, self.limit//8), max(1, total_left//4))
            answers = max(1, total_left-drain+1) if total_left else 0
        # Only a declined timed hand-back plan wakes on the parent's own costly work.
        wake_on_work = declined and (timed or self.family == 'wall')
        self._again = self.position+step, offered, running, len(batches), answers, 0.0 if wake_on_work else None

    def _stop(self, reason, detail):
        if self.stopped is None:
            self.stopped, self.reason = reason, reason
            self._release_pending(self.session, permanent=True)
            self.detail = None if detail is None else str(detail)[:4096]
            self.reasons[reason] = self.reasons.get(reason, 0)+1

    def stop_planning(self):
        """Stop planning or starting new batches while leaving open-batch settlement intact."""
        self._closing = True

    def close(self):
        """End of the pass: nothing more is planned. The owner closes the session itself."""
        if self.closed:
            return
        self.closed = True
        self._closing = True
        if self.session is None and self._deferrals and self.stopped is None:
            # Ended while a deferred first open was pending: as before deferral, no session was opened.
            self._stop('session not opened', 'the pass ended before a deferred first session opened '
                       '(%d machine-gate refusal(s))' % self._deferrals)
        for index, span in list(self._spans.items()):
            span['batch'] = None
            span['passed'] = True
            completed = span.pop('completed', None)
            if completed is not None:
                self._spans.pop(index, None)
                self._ready.append((index, span, completed))
        try:
            if self.session is not None:
                self._settle(self.session)
            else:
                self._drain_ready()
        except Exception:
            pass
        if not self._uses_on_finish:
            self._spans.clear()
            self._plans.clear()
        self._captured.clear()
        self.ahead.clear()
        self._tail_sight = 0.0
        self.live.clear()
        self.pending.clear()
        self._head = None

    def report(self):
        started, session = self.totals['batches'], self.session
        return dict(route='parallel' if started else 'serial',
                    reason='selected' if started and self.stopped is None else self.reason,
                    detail=self.detail, stopped=self.stopped, batches=started, jobs=self.totals['jobs'],
                    checkpoint_consumed=self.totals['checkpoint_consumed'],
                    checkpoint_speculated=self.totals['checkpoint_speculated'],
                    checkpoint_excluded_batches=self.totals['checkpoint_excluded_batches'],
                    finished=self.totals['finished'], plans=self.totals['plans'],
                    planning_seconds=self.totals['planning_seconds'], scale=self.scale,
                    stretches=self.totals['stretches'], surprises=self.totals['surprises'],
                    expected_seconds=self.totals['expected_seconds'],
                    projected_seconds=self.totals['projected_seconds'],
                    avoided_seconds=self.totals['avoided_seconds'],
                    parent_seconds=None if session is None else dict(session.seconds),
                    longest_lookahead=self.totals['longest_lookahead'], reasons=dict(self.reasons),
                    parent_reasons={reason: list(pair) for reason, pair in self.parent_reasons.items()},
                    recent=list(self.recent),
                    pressure_events=self.pressure_events,
                    min_admitted_workers=self.min_admitted_workers,
                    last_limiting_resource=self.last_limiting_resource,
                    throttled_seconds=self.throttled_seconds+(
                        0.0 if self._throttled_since is None else max(0.0, self.clock()-self._throttled_since)),
                    **(dict(paused=self._paused, pauses=self._pauses, logical_offered=self.offered, returned=session.stats['returned'],
                            extra_batches=self.totals.get('extra_batches', 0))
                       if session is not None and getattr(session, 'batch_seconds', None) is not None
                       else {'paused': self._paused, 'pauses': self._pauses} if self.reversible_pause else {}))
