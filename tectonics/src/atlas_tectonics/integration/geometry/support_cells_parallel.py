"""One ordered mesh pass. Only supports with material to pose travel to kept workers."""
from collections import deque
from concurrent.futures import CancelledError
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import pickle
import time

from atlas_shared.exact.accounting import keep_bytes_from_payload
from atlas_shared.execution import budgets as R
from atlas_shared.execution.owner import nodes_for
from atlas_shared.execution.run_logging import emit
from atlas_tectonics.integration.coupling.regional_inventory import _width
from atlas_tectonics.integration.parallel import dispatch as D, selection as S
from atlas_tectonics.integration.parallel.binding import (
    SUPPORT_CELLS_SCHEMA, _batch_worker_complete, canonical, interpreter_seed)
from atlas_tectonics.integration.parallel.results import SlotLease
from . import differential_mesh as M, volume as V, volume_bounds as B


MIN_BOOKED_SUPPORTS = 64
BATCH_SUPPORTS = 16
BATCH_BOOKED_COMPONENTS = 24
MAX_AHEAD_SUPPORTS = 2048
SUPPORT_CELLS_CHILD_BYTES = 128 << 20


def _answer(request, inputs, meta, options, ledger, stream, *, precompute=False):
    identity = request['support_id']
    support = D._support(inputs[identity], identity, ledger)
    booked, measures = meta[str(request['at'])]
    if booked is not None:
        booked = {key: M.W._decode(value) for key, value in booked.items()}
    measures = {(identity, key, options['endpoint']): value for key, value in measures.items()}
    missed = []
    with B._Arena(ledger) as arena:
        sink = None
        if precompute:
            sink = arena.stack.enter_context(B._resident()._NativeRetained(arena))
            sink.decoded_bytes = 0
        cells = M._support_cells(support, budget=ledger, arena=arena, booked=booked,
                                 measures=measures, unbooked=missed, _precomputed=sink, **options)
        # Each member has its own arena. Leave the budget-bound voxel in the parent.
        if sink is not None and cells:
            pieces, metrics = [], []
            prior = None
            width = _width(missed)+256
            for key, entry, info, _, radial, error in cells:
                # Consecutive tiles of one component share the entire metadata dict.
                if info is not prior:
                    width += _width(info)
                    prior = info
                width += 128 + _width(radial) + _width(error)
                pieces.append((key, info, radial, error))
                metrics.append(entry)
            decoded = keep_bytes_from_payload(0, width)
            with ledger.reserve(65536 + decoded + sink.decoded_bytes, category='support-cell-reply'):
                head = pickle.dumps((pieces, missed, arena.work_units), protocol=5)
                raw = pickle.dumps(metrics, protocol=5)
                offset = stream.tell()
                stream.write(head)
                stream.write(raw)
                return canonical(dict(offset=offset, length=len(head), decoded_bytes=decoded,
                                      metrics_length=len(raw), metrics_decoded=sink.decoded_bytes))
        pieces = [(key, poly, info, radial, error) for key, poly, info, _, radial, error in cells]
        payload = pieces, missed, arena.work_units
        # Count rational payloads at the shared retained rate. _width also
        # includes each container and reference, covering codec temporaries.
        decoded = keep_bytes_from_payload(0, _width(payload))
        with ledger.reserve(65536 + decoded, category='support-cell-reply'):
            raw = pickle.dumps(payload, protocol=5)
            offset = stream.tell()
            stream.write(raw)
            return canonical(dict(offset=offset, length=len(raw), decoded_bytes=decoded))


_kept = None


def worker_batch(directory, requests, inputs, record, observed):
    """Only this dedicated kept process reads the parent's private startup bundle."""
    global _kept
    directory = Path(directory)
    if _kept is None:
        _kept = pickle.loads(b''.join(D._read_input(directory, name) for name in record['shared_inputs']))
    meta = json.loads(D._read_input(directory, requests[0]['meta_id']))

    def run(new_ledger):
        ledger = new_ledger()
        answers = []
        begun = time.perf_counter()
        with (directory/'answers.bin').open('xb') as stream:
            for request in requests:
                try:
                    answers.append(_answer(request, inputs, meta, ledger=ledger, stream=stream, **_kept))
                except CancelledError:
                    raise
                except V.VolumeError:
                    answers.extend(['declined'] * (len(requests)-len(answers)))
                    break
                except R.MemoryLimitError:
                    answers.append('declined')
        observed['body'] = time.perf_counter()-begun
        observed['peak'] = ledger.peak_reserved_bytes
        return answers

    receipt = _batch_worker_complete(record, requests=requests, run=run, _echo_binding=False)
    with (directory/'result.json').open('xb') as stream:
        stream.write(receipt)


class SupportCellsSession(D.BatchParallelSession):
    _reuse_tokens = True
    pending = None

    def __init__(self, policy, workers, budget, raw, kept):
        super().__init__(budget=budget, max_width_m3=0, max_leaves=1, wall=False, kind='volume',
            keep_workers=True, workers=workers, child_bytes=policy.child_bytes-kept,
            predicate_units=policy.predicate_units, timeout_seconds=policy.timeout_seconds,
            budget_fraction=policy.budget_fraction)
        self._baseline_bytes = D.CHILD_BASELINE + kept
        chunks = [raw[i:i+D.MAX_INPUT] for i in range(0, len(raw), D.MAX_INPUT)]
        self.names = [hashlib.sha256(chunk).hexdigest() for chunk in chunks]
        self.chunks = dict(zip(self.names, chunks, strict=True))

    def _binding_fields(self, worker):
        return dict(shared_inputs=self.names)

    def _bind_jobs(self, jobs, **kwargs):
        meta = b'{' + b','.join(row.meta for row in jobs) + b'}'
        name = hashlib.sha256(meta).hexdigest()
        inputs = dict(self.chunks)
        inputs[name] = meta
        requests = []
        for row in jobs:
            inputs[row.identity] = row.raw
            row.request = dict(schema=SUPPORT_CELLS_SCHEMA, at=row.at, support_id=row.identity, meta_id=name)
            requests.append(row.request)
        return requests, list(map(canonical, requests)), inputs

    def _adopt(self, batch, index, request, budget, answer):
        meta = json.loads(answer)
        length = meta['length']
        extra = meta.get('metrics_length', 0)
        # The caller owns this even if _finish is interrupted before claim returns.
        self.pending = SlotLease.attempt(R, budget, length + extra + meta['decoded_bytes'] + 65536)
        if self.pending is None:
            return None
        try:
            with (Path(batch['path'])/'answers.bin').open('rb') as stream:
                stream.seek(meta['offset'])
                raw = stream.read(length)
                metrics = stream.read(extra) if extra else b''
            if len(raw) != length or len(metrics) != extra:
                raise OSError('short support-cell reply')
            result = pickle.loads(raw)
            if extra:
                result += (metrics, meta['metrics_decoded'], meta['decoded_bytes'])
        except (OSError, pickle.UnpicklingError, EOFError, MemoryError) as exc:
            self.last_error = str(exc)
            return None
        self._record_stat(None, 'adopted')
        batch['adopted'] += 1
        return result

    def release_reply(self):
        if self.pending is not None:
            self.pending.close()
            self.pending = None


@dataclass(slots=True)
class _Row:
    at: int
    support: object = None
    identity: str = ''
    raw: bytes = b''
    voxel: object = None
    meta: bytes = b''
    count: int = 0
    request: object = None
    lease: object = None
    missed: object = None
    error: object = None

    def release(self):
        if self.lease is not None:
            self.lease.close()
            self.lease = None


class SupportLookAhead:
    def __init__(self, passing, policy, options, precompute=False):
        self.precompute = precompute
        self.source = enumerate(passing)
        self.policy = replace(policy, child_bytes=min(policy.child_bytes, SUPPORT_CELLS_CHILD_BYTES))
        self.options = options
        self.budget = options['budget']
        self.queue, self.unsent = deque(), deque()
        self.session = self.probe = self.bundle = None
        self.ended = self.stopped = self.paused = False

    def close(self):
        try:
            if self.session is not None:
                self.session.release_reply()
                self.session.close()
        finally:
            if self.probe is not None:
                self.probe._finish_context()
            if self.bundle is not None:
                self.bundle.close()
            for row in self.queue:
                row.release()
            self.queue.clear()
            self.unsent.clear()

    def _unopened(self, reason, admitted=0):
        if note := S.unstarted(self.policy, admitted):
            emit('WARNING', 'support cells: '+reason+note)
        return False

    def _open(self):
        probe = self.probe = S._Automatic()
        probe.policy, probe.budget, probe.family = self.policy, self.budget, 'support-cells'
        if not probe._resources():
            return self._unopened(probe.decision['reason'])
        if probe.workers == 1 and not S.requested_workers(self.policy)[1]:
            return False
        common = {k: self.options[k] for k in ('endpoint', 'integration_width', 'max_leaves',
                                                'subdivisions', 'shared_lines', 'pose_memo')}
        common = dict(options=common, precompute=self.precompute and B._resident() is not B)
        kept = 65536 + 4*_width(common)
        if kept >= self.policy.child_bytes:
            return self._unopened('startup data would exhaust worker memory', probe.workers)
        self.bundle = SlotLease.attempt(R, self.budget, kept)
        if self.bundle is None:
            return self._unopened('startup reservation refused', probe.workers)
        raw = pickle.dumps(common, protocol=5)
        if len(raw) > D.MAX_BATCH_INPUT//4:
            return self._unopened('startup data exceed the input allowance', probe.workers)
        session = self.session = SupportCellsSession(self.policy, probe.workers, self.budget, raw, kept)
        if not session.open(probe.context):
            return self._unopened(session.last_error or session.cause or 'session unavailable', probe.workers)
        session.on_wait = self._refill
        for note in probe.decision['notes']:
            emit('WARNING', 'support cells: '+note)
        return True

    def _read(self):
        entry = _Row(-1)
        self.queue.append(entry)
        try:
            step = next(self.source, None)
            if step is None:
                self.ended = True
                self.queue.pop()
                return
            entry.at, support = step
            entry.support = support
            opts = self.options
            row = M.D._support_kept(support)[0] if hasattr(support, '_json') else support.record()
            booked = opts['booked']
            if M._unposed(booked, row):
                entry.lease = SlotLease.attempt(R, self.budget, 512 + sum(
                    _width(c['logical_cell_id']) for c in row['components']))
                if entry.lease is None:
                    self.paused = True
                    return
                missed = []
                M._support_cells(support, **dict(opts, unbooked=missed))
                entry.missed, entry.support = missed, None
                return
            entry.identity = support.support_id
            keys = [c['logical_cell_id'] for c in row['components'] if not M._unbooked(booked, c['logical_cell_id'])]
            subset = None if booked is None else {k: M.E._enc(booked[k]) for k in keys}
            measures = {k: opts['measures'][entry.identity, k, opts['endpoint']] for k in keys}
            direct = not hasattr(support, '_json')
            size = support.encoded_size if direct else 0
            # A failed optional booking leaves this row live. Drain without
            # advancing the decoder, then resume after the parent consumes it.
            fixed = 4096 + _width(row['voxel'])
            capacity = fixed + 4*(_width(measures)+_width(subset)+size)
            entry.lease = SlotLease.attempt(R, self.budget, capacity)
            if entry.lease is None:
                self.paused = True
                return
            entry.voxel = row['voxel']
            entry.raw = canonical(row) if direct else support._json
            if direct:
                entry.support = None
            entry.meta = canonical({str(entry.at): (subset, measures)})[1:-1]
            entry.lease.shrink(fixed + len(entry.meta) + (len(entry.raw) if direct else 0))
            entry.count = len(keys)
            if len(entry.raw) <= D.MAX_INPUT and len(entry.meta)+2 <= D.MAX_INPUT:
                self.unsent.append(entry)
        except CancelledError:
            raise
        except Exception as exc:
            exc.__traceback__ = exc.__context__ = exc.__cause__ = None
            entry.error, self.ended = exc, True

    def _refill(self):
        if self.paused:
            return
        session = self.session
        if self.stopped or not session.check():
            self.stopped = True
            return
        while len(session.batches) < 2*session.workers and session.can_hold_batch():
            idle = session.workers-session.running()
            if idle < 1:
                return
            while not self.paused and not self.ended and len(self.queue) < MAX_AHEAD_SUPPORTS and len(self.unsent) < BATCH_SUPPORTS:
                self._read()
            if not self.unsent or self.paused:
                return
            target = min(BATCH_SUPPORTS, (len(self.unsent)+idle-1)//idle)
            jobs, count, size = [], 0, 1
            for row in self.unsent:
                if jobs and (count+row.count > BATCH_BOOKED_COMPONENTS or size+len(row.meta)+1 > D.MAX_INPUT):
                    break
                jobs.append(row)
                count += row.count
                size += len(row.meta)+1
                if len(jobs) == target:
                    break
            if session.launch(jobs, self.policy.timeout_seconds) is None:
                for row in jobs:
                    row.request = None
                return
            for _ in jobs:
                self.unsent.popleft()

    def _consume(self, row):
        if row.error is not None:
            raise row.error
        opts = self.options
        if row.missed is not None:
            opts['unbooked'].extend(row.missed)
            return []
        if self.unsent and self.unsent[0] is row:
            self.unsent.popleft()
        session = self.session
        adopted = session.claim(row.request, self.budget) if session is not None and row.request is not None else None
        if adopted is None:
            if session is not None:
                session.release_reply()
                if not session.active():
                    self.stopped = True
                    emit('WARNING', 'support cells: '+(session.last_error or session.cause or 'workers unavailable'))
                    session.close()
                    self.session = None
            support = row.support
            if support is None:
                row.release()
                support = D._support(row.raw, row.identity, self.budget)
            return M._support_cells(support, **opts)
        pieces, missed, work, *prepared = adopted
        box = V.CartesianCell.from_record(row.voxel, budget=self.budget)
        arena = opts['arena']
        arena.work(work)
        if prepared:
            raw, decoded, head = prepared
            arena._retain(head + len(raw) + keep_bytes_from_payload(0, 0, len(pieces)))
            arena._metrics_decode_bytes = max(getattr(arena, '_metrics_decode_bytes', 0), decoded)
            reply = M.E._MetricsReply(raw)
            arena.stack.callback(reply.clear)
            opts['unbooked'].extend(missed)
            return [(key, reply, info, box, radial, error) for key, info, radial, error in pieces]
        result = []
        for key, poly, info, radial, error in pieces:
            arena.keep(tuple(q for p in B._points(poly) for q in p), sum(map(len, poly)))
            result.append((key, poly, info, box, radial, error))
        opts['unbooked'].extend(missed)
        return result

    def __iter__(self):
        while not self.stopped or self.queue:
            if self.session is None and not self.stopped and not self.paused:
                while not self.ended and not self.paused and len(self.queue) < MAX_AHEAD_SUPPORTS and len(self.unsent) < MIN_BOOKED_SUPPORTS:
                    self._read()
                if len(self.unsent) >= MIN_BOOKED_SUPPORTS and not self.stopped:
                    self.stopped = not self._open()
                elif self.ended:
                    self.stopped = True
            if self.session is not None and not self.stopped:
                self._refill()
                if not self.queue and not self.ended and not self.stopped:
                    self._read()
            if not self.queue:
                break
            row = self.queue[0]
            try:
                yield self._consume(row)
            finally:
                if self.session is not None:
                    self.session.release_reply()
                row.release()
                self.queue.popleft()
                if not self.queue:
                    self.paused = False
        if not self.ended:
            self.close()
            for _, support in self.source:
                yield M._support_cells(support, **self.options)


def support_rows(passing, policy, options, *, _precompute=False):
    budget = options['budget']
    if (type(policy) is S.InterfaceParallelPolicy and policy.mode == 'auto'
            and type(budget) is R.WorkBudget and budget._predicate_work is not None
            and not any(node._revoker is not None for node in nodes_for((budget, budget._predicate_work)))):
        try:
            interpreter_seed()
        except RuntimeError:
            pass
        else:
            walk = SupportLookAhead(passing, policy, options, _precompute)
            try:
                yield from walk
            finally:
                walk.close()
            return
    for support in passing:
        yield M._support_cells(support, **options)
