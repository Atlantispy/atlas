"""Private opt-in endpoint batches through the existing owned worker machinery.

Only positive-witness absolute-error queries are eligible. No automatic policy,
physical receipt field, numerical body, source identity or shared scheduler is
changed here. Unsupported modes remain serial at the issuer's own position.
"""
from itertools import islice
import time

from . import differential_geometry as G
from atlas_tectonics.integration.parallel import dispatch as P
from atlas_tectonics.integration.geometry.component_volume_batch import ComponentVolumeQueries
from atlas_tectonics.integration.parallel.binding import VOLUME_SCHEMA


def request_for(support, logical_cell_id, endpoint, time_s, width, leaves, *, _width_text=None):
    return dict(schema=VOLUME_SCHEMA, support_id=support.support_id,
        logical_cell_id=logical_cell_id, endpoint=endpoint, time_s=time_s,
        max_width_m3=G._qtext(width) if _width_text is None else list(_width_text), max_leaves=leaves)


def component_answers(requests, inputs, new_ledger, room, observed, *, batch_seconds=None):
    """Same-support decode reuse under one exact child ledger, fresh query arenas.

    The expected empty-query baseline is derived from the unchanged issued
    support charge and the helper's explicit decoded-input reservation (plus
    queries.cache_reserved_bytes for its bounded owner-lifetime cache). It is
    not captured from an arbitrary post-query balance: leaked query leases
    cannot silently become an accepted baseline. Refused queries invalidate
    the owner; their parent retries serially for its own original diagnostic.
    """
    answers, support, ledger, queries = [], None, None, None
    identity, baseline = None, None

    def finish():
        nonlocal support, ledger, queries, identity, baseline
        if queries is not None:
            queries.__exit__(None, None, None)
        if ledger is not None:
            observed['peak'] = max(observed['peak'], ledger.statistics()['peak_reserved_bytes'])
        queries = support = ledger = identity = baseline = None

    try:
        for request in requests:
            try:
                if identity is not None and ledger.reserved_bytes != baseline + queries.cache_reserved_bytes:
                    # A retained query graph must not coexist with a freshly
                    # funded ledger under the same envelope. The parent can
                    # do all remaining members serially after this child exits.
                    answers.extend(['declined'] * (len(requests)-len(answers)))
                    return answers
                if answers and batch_seconds is not None and observed['body'] >= batch_seconds:
                    answers.extend(['returned'] * (len(requests)-len(answers)))
                    break
                if identity != request['support_id']:
                    begun = time.perf_counter()
                    try:
                        finish()
                        ledger = new_ledger()
                        support = P._support(inputs[request['support_id']], request['support_id'], ledger)
                        baseline = ledger.reserved_bytes + 4096 + support.decoded_capacity
                        queries = ComponentVolumeQueries(support, budget=ledger, _reuse_poses=True)
                        queries.__enter__()
                        identity = support.support_id
                    finally:
                        observed['support'] = observed.get('support', 0.0)+time.perf_counter()-begun
                begun = time.perf_counter()
                try:
                    # initpar r1 (T/ck/transforms/initpar_r1.py): the initial family carries its relative error.
                    relative = G.W._decode(request['relative_error']) if 'relative_error' in request else None
                    with G._defer_worker_measure_id():
                        raw = queries.measure(request['logical_cell_id'], endpoint=request['endpoint'],
                            max_width_m3=G.W._decode(request['max_width_m3']), max_leaves=request['max_leaves'],
                            positive_witness=True, relative_error=relative)._json
                except ValueError:
                    # body_seconds stays the answered calls' time; the refused call is still not completion time.
                    observed['refused'] = observed.get('refused', 0.0)+time.perf_counter()-begun
                    raise
                observed['body'] += time.perf_counter()-begun
                if len(raw) > P.MAX_RESULT or 2*len(raw)+256 > room:
                    answers.append('declined')
                else:
                    answers.append(raw)
                    room -= 2*len(raw)+256
            except ValueError:
                # A refused query can retain traceback-owned input/scratch.
                # Do not start another ledger while those frames may survive.
                answers.extend(['declined'] * (len(requests)-len(answers)))
                return answers
        return answers
    finally:
        finish()


class ComponentParallelSession(P.BatchParallelSession):
    """Existing bounded transfer, adoption, revocation and stop implementation."""
    _accepts_kind = True

    def __init__(self, *, workers=1, **kwargs):
        self._read_ahead = None
        kwargs.setdefault('kind', 'volume')
        super().__init__(wall=False, workers=workers, **kwargs)

    def _stop(self):
        # The iterator can retain one decoded support inside PARENT_STORAGE.
        # Revoke may come directly from a mandatory budget call, not from the
        # pass's close(): discard this graph BEFORE inherited storage release.
        # Child inputs/bindings remain owned by the unchanged batch lifecycle.
        if self._read_ahead is not None:
            try:
                self._read_ahead.close()
            except BaseException as failure:
                # A still-live iterator forbids inherited storage release, but
                # must not prevent any sibling from receiving its stop call.
                # This is only the non-releasing phase of the base contract.
                # Preserve its precedence: true uncertainty stays FAILED;
                # cancellation alone permits an explicit cleanup retry.
                self._stop_children(failure)
            self._read_ahead = None
        super()._stop()

    def member_request(self, support, key, endpoint, pair, *, kind=None, width_text=None):
        if kind not in (None, 'volume'):
            raise ValueError('ComponentParallelSession supports volume jobs only')
        _, _, start, end, _ = self._support_facts(support)
        time_s = start if endpoint == 'start' else end
        if width_text is None or width_text == self._width_text:
            return request_for(support, key, endpoint, time_s, self.width, self.leaves, _width_text=self._width_text)
        return request_for(support, key, endpoint, time_s, G.W._decode(width_text), self.leaves)


class EndpointBatchPass:
    """Explicit small lookahead; at most two batches, never the whole mesh.

    This is an opt-in prototype pass, not a new automatic-selection policy.
    Caller owns the actual strict context; this pass closes only its workers.
    No later pass shares an active endpoint session.
    """

    def __init__(self, *, session, context, batch_jobs=16):
        self.session, self.context = session, context
        self.batch_jobs, self.jobs = batch_jobs, None
        self.prepared = self.closed = False

    def prepare(self, supports, *, skip_start=None):
        self.prepared = True
        if not self.session.open(self.context):
            return

        def jobs():
            for support in supports:
                # Never call the mandatory routing-row projector ahead of its
                # serial position. This optional graph fits the existing
                # prepaid transport/decode envelope and dies with the iterator.
                if P.transport(support) is None:
                    return
                row = support.record()
                for part in row['components']:
                    for endpoint in ('start', 'end'):
                        if endpoint != 'start' or (part['parent_cell_id'] is not None and
                                (skip_start is None or not skip_start(support, part, row))):
                            yield support, part['logical_cell_id'], endpoint, {}
        self.jobs = jobs()
        self.session._read_ahead = self.jobs
        self._fill()

    def _fill(self):
        if self.jobs is None or self.closed:
            return
        # Completed but unclaimed batches still count: their receipt and
        # envelope remain funded. Thus polling cannot accumulate output history.
        for _ in range(self.session.workers):
            if (not self.session.check()
                    or len(self.session.batches) >= self.session.workers):
                return
            try:
                jobs = list(islice(self.jobs, self.batch_jobs))
            except Exception:
                # Malformed/unsupported speculative input is not a scientific
                # failure at an earlier position. Original validation follows.
                self.jobs.close()
                self.jobs = None
                return
            if not jobs:
                self.jobs.close()
                self.jobs = None
                return
            if self.session.launch(jobs, timeout=self.session.timeout) is None:
                # This bounded group stays serial. Stop read-ahead on any
                # admission refusal instead of repeatedly consuming the mesh.
                self.jobs.close()
                self.jobs = None
                return

    def claim(self, request, budget):
        if self.closed:
            return None
        result = self.session.claim(request, budget)
        self._fill()
        return result

    def close(self):
        if self.closed:
            return
        # An unconfirmed stop keeps the session funded and this pass open for
        # explicit cleanup. Its optional read-ahead graph is already discarded.
        self.session.close()
        if self.jobs is not None:
            self.jobs.close()
            self.jobs = None
        self.context = None
        self.closed = True
