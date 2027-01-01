"""Private opt-in parallel route for the initial relative-error component queries.

enclose_initial_partition measures every exterior component of an initial
partition with one retained relative-error query (integration_dual_geometry.
measure_initial_component), serially. The queries are independent. A caller
that opens InitialParallel around the initial metrics lets workers of
the existing component session compute them ahead, in contiguous batches in
the serial order. Read-ahead starts only when a query is not a
measurement-cache hit: the parent measures that query itself while workers
take the ones after it. Positions the serial loop has passed (hits) are never
launched, and a batch it has passed is retired. At each serial position the parent still runs the unchanged
wrapper (reservation, accuracy and witness checks, its own diagnostics, the
measurement-store record) and substitutes only the DifferentialMeasure that a
source-bound worker issued for exactly that call.

The endpoint session binds sources, runtime and inputs and funds one envelope
per batch. Adoption follows worker exit or verified handback. A worker,
completion or adoption failure revokes the whole session. Before use, the adopted record also passes the query
checks a measurement-cache hit passes. A member without such an answer runs
the unchanged serial call at its own position, so every refusal and every
diagnostic is the parent's own. With no pass opened, active() is None and
the original code path runs.
SPDX-License-Identifier: AGPL-3.0-only
"""
import contextvars
from fractions import Fraction as Q
import time

from atlas_tectonics.integration.geometry import differential_geometry as G
from . import dispatch as P
from .selection import WIDTH_RECHECK_SECONDS, _public
from atlas_shared.machine import resources_monitor as MON
from atlas_shared.machine import resources_gate as RG
from atlas_tectonics.integration.geometry.component_volume_parallel import ComponentParallelSession, request_for

# Worker bound for this family: the host's cores less one (was eight, one per core on the
# eight-core PC, R1). The session bypasses ComponentParallelSession's own bound of two.
CHILD_BYTES = 128 << 20     # a worker's booking beside CHILD_BASELINE
BATCH_JOBS = 16
_ACTIVE: contextvars.ContextVar = contextvars.ContextVar('atlas_initial_parallel', default=None)


def active():
    """The pass the caller opened in this context, or None."""
    return _ACTIVE.get()


def initial_request(support, logical_cell_id, time_s, width, leaves, relative_error, *, session=None):
    """The endpoint request of a start-endpoint query plus its exact relative error."""
    width_text = session._width_text if session is not None and width == session.width else None
    request = request_for(support, logical_cell_id, 'start', time_s, width, leaves, _width_text=width_text)
    request['relative_error'] = (list(session._relative_text)
                                 if session is not None and relative_error == session._relative_error
                                 else G._qtext(Q(relative_error)))
    return request


def validated_initial_volume(record, request, fit):
    """Structural admission of one initial-query worker record, as for an endpoint record.

    The numbers are the source-bound child's output for this request; the
    parent's query checks (InitialParallel._certified) follow at adoption.
    """
    from atlas_tectonics.integration.parallel.binding import INITIAL_VOLUME_REQUEST_FIELDS
    from atlas_tectonics.integration.parallel.results import (VOLUME_POSES, VOLUME_RESULT_FIELDS, VOLUME_WITNESS_FIELDS,
        VOLUME_WITNESS_RULE, _same_request, _wall_scalar)
    fields = INITIAL_VOLUME_REQUEST_FIELDS | VOLUME_RESULT_FIELDS | {'relative_error_bound'}
    extra = record.keys()-fields
    if (not fields <= record.keys()
            or extra not in (set(), VOLUME_WITNESS_FIELDS, {VOLUME_POSES},
                            VOLUME_WITNESS_FIELDS | {VOLUME_POSES})):
        return False
    if not _same_request(record, request, INITIAL_VOLUME_REQUEST_FIELDS):
        return False
    work, leaves = record['work_units'], record['leaves']
    if (type(work) is not int or work < 0 or fit is not None and not fit.admits_work(work)
            or type(leaves) is not int or not 1 <= leaves <= record['max_leaves']
            or type(record['met']) is not bool):
        return False
    for key in ('lower_m3', 'upper_m3', 'positive_witness_m3', 'relative_error_bound'):
        value = record[key]
        if not _wall_scalar(value) or value[0].startswith('-'):
            return False
    if VOLUME_WITNESS_FIELDS <= extra:
        point = record['positive_witness_point_m']
        if (record['positive_witness_point_rule'] != VOLUME_WITNESS_RULE
                or type(point) is not list or len(point) != 3
                or not all(_wall_scalar(value) for value in point)):
            return False
    if VOLUME_POSES in extra:
        poses = record[VOLUME_POSES]
        if (type(poses) is not list or not all(type(level) is int for level in poses)
                or poses not in ([0, 16], [0, 16, 32]) or len(poses) > leaves):
            return False
    return True


def initial_ceiling():
    """The widest admission pool the resources setting allows on this machine."""
    machine = MON.reading(load=0)    # the ceiling counts cores, so no load sample
    return RG.pool_ceiling(machine, RG.setting(machine))


class InitialParallelSession(ComponentParallelSession):
    """The component session for start-endpoint queries with one exact relative error."""

    def __init__(self, *, workers=1, relative_error, keep_workers=False, support_headers=None, **kwargs):
        ceiling = initial_ceiling()
        if type(workers) is not int or not 1 <= workers <= ceiling:
            raise ValueError('one to %d initial workers required' % ceiling)
        if type(relative_error) not in (int, Q) or not 0 <= relative_error < 1:
            raise ValueError('explicit exact relative error below one required')
        # ComponentParallelSession's own initialisation, under this family's bound.
        self._read_ahead = None
        kwargs.setdefault('kind', 'volume')
        self._immediate_reuse = keep_workers
        P.BatchParallelSession.__init__(self, wall=False, workers=workers, keep_workers=keep_workers, **kwargs)
        self._relative_error = relative_error
        self._relative_text = G._qtext(Q(relative_error))
        self._support_headers = {} if support_headers is None else support_headers

    def _support_header(self, support):
        header = self._support_headers.get(support.support_id)
        return super()._support_header(support) if header is None else header

    def has_room(self, batches):
        """Room for one more: fewer than `batches` held, or no more booked than `batches` unfinished ones book."""
        return len(self.batches) < batches or self.can_hold_batch(
            ceiling=P.PARENT_STORAGE+batches*(self.child_bytes+P.CHILD_BASELINE))

    def close(self):
        try:
            super().close()
        finally:
            self._support_headers.clear()

    def member_request(self, support, key, endpoint, pair, *, kind=None, width_text=None):
        request = super().member_request(support, key, endpoint, pair, kind=kind, width_text=width_text)
        request['relative_error'] = self._relative_text
        return request


class InitialParallel:
    """Context-scoped opt-in around the initial metrics; see the module docstring.

    workers run at most `workers` batches of `batch_jobs` contiguous queries at
    once. Launched batches not yet fully claimed may book what `outstanding`
    unfinished ones do. One whose worker has moved on books its answers only, so
    more of those fit and a slow early batch does not stop later workers. Nothing
    here estimates or reorders: batches follow the serial order exactly.
    """

    def __init__(self, *, workers, budget, context, batch_jobs=BATCH_JOBS, outstanding=None,
                 child_bytes=CHILD_BYTES, predicate_units=1 << 34, timeout_seconds=1800, budget_fraction=1.0,
                 keep_workers=False):
        ceiling = initial_ceiling()
        if type(workers) is not int or not 1 <= workers <= ceiling:
            raise ValueError('one to %d initial workers required' % ceiling)
        outstanding = 3*workers if outstanding is None else outstanding
        self.workers, self.budget, self.context = workers, budget, context
        self.batch_jobs, self.outstanding = batch_jobs, outstanding
        self.options = dict(child_bytes=child_bytes, predicate_units=predicate_units,
                            timeout_seconds=timeout_seconds, budget_fraction=budget_fraction, keep_workers=keep_workers)
        self.session = self.token = None
        # Serial position of each (support, component); the lazy read-ahead; the next
        # position to launch; launched batches with the last position each holds.
        self.positions, self.jobs, self.cursor, self.held = None, None, 0, []
        # closing: a close was attempted; from then on nothing reaches the session but close().
        self.started = self.closed = self.closing = False
        # Paused after a funding refusal: wait for an in-flight batch to finish, or WIDTH_RECHECK_SECONDS when none is.
        self._retry_pending = self._retry_at = None
        self.report: dict = dict(workers=workers, batch_jobs=batch_jobs, outstanding=outstanding, opened=False,
                           batches=0, offered=0, unshipped=0, skipped=0, retired=0, adopted=0, serial=0,
                           refused=0, first_launch=None, note=None)

    def __enter__(self):
        self.token = _ACTIVE.set(self)
        return self

    def __exit__(self, kind, error, tb):
        try:
            self.close()
        finally:
            _ACTIVE.reset(self.token)
        return False

    def start(self, partition, *, budget, relative_error, max_width_m3, max_leaves):
        """Open the session for this partition's queries: self, or None for the serial route.

        Nothing is launched here: the first claim (the first query that is not a
        measurement-cache hit) starts the read-ahead after its own position.
        A second start in the same pass (a caller retrying after a failure)
        closes the first session and stays serial.
        """
        if self.closed or self.closing or budget is not self.budget:
            return None
        if self.started:
            self.report['note'] = 'second start: the earlier session is closed; serial'
            self.close()
            return None
        self.started = True
        try:
            # Identifiers only: no issued support is retained beyond the read-ahead window.
            positions, support_cells, headers, count = {}, [], {}, 0
            for support in partition.supports:
                row = support.record()
                sid = support.support_id
                cells = tuple(part['logical_cell_id'] for part in row['components'])
                for cell_id in cells:
                    positions[(sid, cell_id)] = count
                    count += 1
                support_cells.append(cells)
                headers[sid] = (row['interval_id'], row['start_time_s'], row['end_time_s'])
        except Exception as error:
            # Malformed input is the serial body's to refuse at its own position.
            self.report['note'] = 'positions: %s' % _public(error, limit=512)
            return None
        if len(positions) != count:
            # A repeated query would make "passed" ambiguous; stay serial.
            self.report['note'] = 'positions: repeated support and component'
            return None
        try:
            session = InitialParallelSession(budget=budget, max_width_m3=max_width_m3, max_leaves=max_leaves,
                                             workers=self.workers, relative_error=relative_error,
                                             support_headers=headers, **self.options)
        except Exception as error:
            self.report['note'] = 'session: %s' % _public(error, limit=512)
            return None
        context = self.context
        if not session.open(lambda: context):
            detail = session.plan.get('funding') or session.last_error or 'not opened'
            self.report['note'] = 'session: %s' % _public(detail, limit=512)
            return None
        self.session, self.positions = session, positions
        self.report['opened'] = True
        self.jobs = self._jobs(partition.supports, support_cells, lambda: self.cursor)
        # As the endpoint pass: the session's stop closes this decoding read-ahead first.
        session._read_ahead = self.jobs
        session.on_wait = self._fill
        return self

    @staticmethod
    def _jobs(supports, support_cells, cursor):
        index = 0
        for support_index, cells in enumerate(support_cells):
            end = index+len(cells)
            if end <= cursor():
                index = end
                continue
            support = supports[support_index]
            for cell_id in cells:
                yield index, support, cell_id
                index += 1

    def _fill(self):
        session = self.session
        if session is None or self.jobs is None or self.closed or self.closing:
            return
        if self._retry_pending is not None:
            if session.running() >= self._retry_pending:
                return
            self._retry_pending = None
        elif self._retry_at is not None:
            if time.monotonic() < self._retry_at:
                return
            self._retry_at = None
        try:
            while (self.jobs is not None and session.check() and session.running() < session.workers
                   and session.has_room(self.outstanding) and session.can_hold_batch()):
                taken, done = [], False
                while len(taken) < self.batch_jobs:
                    item = next(self.jobs, None)
                    if item is None:
                        done = True
                        break
                    if item[0] >= self.cursor:
                        # Positions before the cursor were passed by the serial loop.
                        taken.append(item)
                launched = True
                if taken:
                    self.cursor = taken[-1][0]+1
                    launched = self._launch(session, taken)
                if done:
                    self._stop_reading()
                elif not launched:
                    break
        except Exception as error:
            # Malformed or unsupported read-ahead is not a failure at an earlier
            # position: the serial body meets the same input at its own.
            self.report['note'] = 'read-ahead: %s' % _public(error, limit=512)
            self._stop_reading()

    def _launch(self, session, taken):
        # A support too large for the optional transport stays at its serial position.
        shipped = [(index, support, cell) for index, support, cell in taken if session.shippable(support)]
        self.report['unshipped'] += len(taken)-len(shipped)
        if not shipped:
            return True
        refused_before = session.stats.get('refused', 0)
        batch = session.launch([(support, cell, 'start', {}) for _, support, cell in shipped],
                               timeout=session.timeout)
        if batch is None:
            self.report['note'] = 'launch: %s' % _public(session.last_error or 'refused', limit=512)
            if session.stats.get('refused', 0) > refused_before:
                # Funding refusal leaves shipped positions serial and resumes future ones only.
                pending = session.running()
                if pending > 0:
                    self._retry_pending = pending
                else:
                    self._retry_at = time.monotonic()+WIDTH_RECHECK_SECONDS
                return False
            self._stop_reading()
            return False
        self.held.append((batch, shipped[-1][0]))
        if self.report['first_launch'] is None:
            self.report['first_launch'] = shipped[0][0]
        self.report['batches'] += 1
        self.report['offered'] += len(shipped)
        return True

    def _stop_reading(self):
        self._retry_pending = self._retry_at = None
        if self.jobs is not None:
            self.jobs.close()
            self.jobs = None
            if self.session is not None:
                self.session._read_ahead = None

    def _passed(self, position):
        """The serial loop is at `position`: earlier positions will not be claimed."""
        if self.jobs is not None and self.cursor <= position:
            # Not launched: the parent measures this one now while workers take the next.
            self.report['skipped'] += position-self.cursor
            self.cursor = position+1
        keep = []
        for batch, last in self.held:
            if last >= position:
                keep.append((batch, last))
            elif any(held is batch for held in self.session.batches):
                # Its unclaimed members were cache hits: stop and return it now.
                self.session.retire(batch)
                self.report['retired'] += 1
        self.held = keep

    def claim(self, support, logical_cell_id, record, *, max_width_m3, max_leaves, relative_error, budget, _return_record=False):
        """The adopted measure of exactly this query at its serial position, or None."""
        session = self.session
        if session is None or self.closed or self.closing or budget is not self.budget:
            return None
        position = self.positions.get((support.support_id, logical_cell_id))
        if position is None:
            self.report['serial'] += 1
            return None
        self._passed(position)
        self._fill()
        request = initial_request(support, logical_cell_id, record['start_time_s'],
                                  max_width_m3, max_leaves, relative_error, session=session)
        funded = session.claim(request, budget)
        self._fill()
        if funded is None:
            self.report['serial'] += 1
            return None
        # As the endpoint issuer: the validated token becomes the measure, taking over its charge.
        from atlas_tectonics.integration.parallel.results import adopt
        measure, funded = adopt(G.DifferentialMeasure, funded, budget), None
        query = measure.record()
        if not self._certified(query, max_width_m3, max_leaves, relative_error):
            # An unmet (or otherwise uncertified) answer: the serial call reports it; the rest stays serial.
            self.report['refused'] += 1
            self.report['note'] = 'adopted answer unmet or not a certified hit at %s; rest serial' % logical_cell_id
            measure = None
            self.close()
            return None
        self.report['adopted'] += 1
        return (measure, query) if _return_record else measure

    @staticmethod
    def _certified(query, width, max_leaves, relative_error):
        """Bounds, completion and witness checks on a validated adopted initial record.

        The seven request fields (support_id, logical_cell_id, endpoint, time_s,
        relative_error, max_width_m3, max_leaves) are already bound by
        initial_request(...) -> session.claim(request, budget) -> MeasureHint.claim_measure
        -> _validated -> validated_initial_volume (exact carried request) -> adopt().
        """
        W = G.W
        try:
            low, high = W._decode(query['lower_m3']), W._decode(query['upper_m3'])
            r, width = Q(relative_error), Q(width)
            error = (high-low)/low if low else Q(0)
            return bool(
                query['met'] is True
                and type(query['leaves']) is int and 1 <= query['leaves'] <= max_leaves
                and 0 <= low <= high and not (high > 0 and low == 0) and high-low <= width
                and W._decode(query['relative_error_bound']) == error and error <= r
                and (high == 0 or (0 < W._decode(query['positive_witness_m3']) <= low
                                   and query.get('positive_witness_point_m')
                                   and len(query['positive_witness_point_m']) == 3)))
        except (KeyError, TypeError, ValueError, ArithmeticError):
            return False

    def finish(self):
        """After the serial loop: return every optional admission now."""
        self.close()

    def close(self):
        if self.closed:
            return
        self.closing = True
        # As the endpoint pass: an unconfirmed (interrupted) stop keeps the session funded and
        # registered and this pass open, so only a retried close resumes that cleanup. The
        # pass is closed, and its session dropped, only after the session's close returns.
        session = self.session
        if session is not None:
            try:
                session.close()
            finally:
                # Scheduling observations for the caller's report; never part of a record.
                self.report.update(stats=dict(session.stats), cause=session.cause, log=list(session.log),
                                   seconds={k: round(v, 3) for k, v in session.seconds.items()},
                                   last_error=None if session.last_error is None else _public(session.last_error, limit=512))
                if session.stats.get('peak_child_rss'):
                    # The admission pool's largest worker peak sizes the next launch's pool.
                    MON.Timings().add(('admission', 'worker', 'peak'), session.stats['peak_child_rss'])
        self._stop_reading()
        self.positions, self.held, self.session = None, [], None
        self.closed = True
