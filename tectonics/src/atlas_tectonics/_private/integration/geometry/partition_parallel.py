"""Workers for the missing rows of one moving partition.

The assembly (differential_geometry._partition_body) still walks its grid, issues supports and saves rows in serial
order. From its first missing row LookAhead walks ahead of it, and once enough missing rows are queued it sends them
out in blocks. A worker runs the assembly's own support call (_SupportRows.compute) and answers with the row's
canonical bytes. A row that is not sent, or that a worker does not answer, is computed by the assembly as before.
"""
from collections import deque
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import time

from atlas_shared.execution import budgets as R
from atlas_shared.execution.run_logging import emit
from atlas_tectonics._private.integration.geometry.live_partition_patch import owned_support
from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.geometry import volume_bounds as B
from atlas_tectonics.integration.parallel import dispatch as D
from atlas_tectonics.integration.parallel.binding import PARTITION_SCHEMA, _batch_worker_complete, canonical
from atlas_tectonics.integration.parallel.results import SlotLease, _validation_bytes, decoded_capacity, raw_capacity
from atlas_tectonics.regional.execution3d import _cancel

OPEN_MISSES = 768           # queued missing rows that start the workers; a full queue starts them with fewer (_fill)
START_ROWS = 256            # maximum parent prefix while the workers start
BATCH_ROWS = 64             # rows of one batch: their answers fit one receipt
QUEUE_ENTRIES = 2048        # entries read ahead of the parent
ROW_BYTES = 64 << 20        # a worker's ledger for the rows themselves; the rest of its envelope keeps inputs and caches
REGION_FIELDS = ('kind', 'original_cone', 'plate_id', 'radial_layer', 'source_chart_id', 'source_constraint_chart',
                 'source_key')      # what _SupportRows reads of a region


# Optional, assembly-local. One wire entry is 64 hex digits and one result digit.
PROOFS = 32768
DELTA = 4096


class _ProofExchange:
    def __init__(self):
        self.received = {}
        self.pending = []

    @staticmethod
    def digest(angular, context):
        h = hashlib.sha256()
        for text, sign in angular:
            h.update(len(text).to_bytes(8, 'big'))
            h.update(text)
            h.update(bytes([int(sign)+1]))
        h.update(bytes(8))  # no canonical constraint text is empty
        h.update(context)
        return h.hexdigest()

    def offer(self, digest, result):
        if len(self.pending) < DELTA:
            self.pending.append(digest + ('1' if result else '0'))


def _request(voxel, ordinal, fans):
    return dict(schema=PARTITION_SCHEMA, at=voxel.at, ordinal=ordinal, fans=fans)


class PartitionSupportSession(D.BatchParallelSession):
    """The kept-worker batch session for partition rows.

    One session serves one assembly, so its regions and interval are shipped once and stay decoded in each worker.
    Their room is booked with the worker's process; received answers are booked until the assembly reaches them.
    """
    _reuse_tokens = True

    def __init__(self, *, chunks, kept_bytes, policy, workers, budget):
        super().__init__(budget=budget, max_width_m3=0, max_leaves=1, wall=False, kind='volume', keep_workers=True,
            workers=workers, child_bytes=policy.child_bytes-kept_bytes, predicate_units=policy.predicate_units,
            timeout_seconds=policy.timeout_seconds, budget_fraction=policy.budget_fraction)
        self._baseline_bytes = D.CHILD_BASELINE+kept_bytes
        self._shared_inputs = [hashlib.sha256(chunk).hexdigest() for chunk in chunks]
        self._chunks = dict(zip(self._shared_inputs, chunks, strict=True))
        self._saving = None
        self.proofs = None
        self._seen_proofs = set()

    def _binding_fields(self, worker):
        fields = dict(shared_inputs=self._shared_inputs)
        start = getattr(worker, 'proof_cursor', 0)
        if self.proofs is not None and start is not None:
            delta = fields['proofs'] = []
            if worker is not None:
                end = min(len(self.proofs), start+DELTA)
                delta.extend(item for source, item in self.proofs[start:end] if source != worker.slot)
                worker.proof_cursor = end
        return fields

    def close(self):
        super().close()
        self.proofs = None
        self._seen_proofs.clear()

    @property
    def _reply_bytes(self):
        return sum(batch['reply_lease'].count for batch in tuple(self.batches) if 'reply_lease' in batch)

    def _bind_jobs(self, jobs, *, kind=None, width_text=None):
        requests = [_request(*job) for job in jobs]
        return requests, [canonical(request) for request in requests], dict(self._chunks)

    def _hold_answers(self, batch, size):
        batch['requests'] = None  # answers no longer need the queued fan tuples
        need, held = raw_capacity(size), self._next_booking_need()[1]
        lease = (SlotLease.attempt(R, self.budget, need)
                 if held+need <= self.fraction*(self.budget.available_bytes+held) else None)
        if lease is None:
            raise RuntimeError('no room for the received partition rows')
        batch['reply_lease'] = lease
        if self.proofs is not None:
            if batch['dispatch'].proofs is None:
                batch['child'].worker.proof_cursor = None
                return
            for item in batch['dispatch'].proofs:
                if len(self.proofs) == PROOFS:
                    break
                if item not in self._seen_proofs:
                    self._seen_proofs.add(item)
                    self.proofs.append((batch['worker_id'], item))
            batch['dispatch'].proofs = ()

    def claim_support(self, voxel, ordinal, fans, log, saved_request):
        """This row from its worker, saved and booked; None if the parent has to compute it."""
        self._saving = log, saved_request
        try:
            return self.claim(_request(voxel, ordinal, fans), self.budget)
        finally:
            self._saving = None

    def _adopt(self, batch, index, request, budget, answer):
        # The batch still holds its reply lease here. A refusal is the assembly's own and propagates.
        begun = time.perf_counter()
        log, saved_request = self._saving
        decoded = decoded_capacity(answer)
        with budget.reserve(_validation_bytes(len(answer), decoded), category='partition-row-decode'):
            row = json.loads(answer)
            units = row['work_units']
            if 'empty' in row:
                support, answer = G._EMPTY_PSUP, b'{"empty":true}'
            else:
                support = owned_support(row, budget, decoded=decoded)
            del row
        if log is not None:
            log.put(saved_request, answer, work_units=units, budget=budget)
        self._record_stat(None, 'adopted')
        batch['adopted'] += 1
        self._record_second(None, 'adopt', time.perf_counter()-begun)
        return support

    def _finish(self, batch):
        if not any(held is batch for held in self.batches):
            return      # a revocation while its last row was adopted finished it already
        if 'reply_lease' in batch:
            batch['reply_lease'].close()    # may be repeated: an interrupted return leaves the batch to the close
        super()._finish(batch)


class LookAhead:
    """The assembly's rows, read ahead of it, with the missing ones sent to workers.

    It yields (step, voxel, ordinal, filtered) in input order. Only 'missed' rows carry a fan tuple.
    It also stands in as the walk's arena. Work counted ahead is charged when the assembly reaches the entry,
    so the assembly is charged, and refused, in serial order. An error met ahead is raised there too.

    shortcut: rows stay with the parent while a full queue holds fewer than START_ROWS+BATCH_ROWS missing ones, or if the
    walk ends before the workers open; upgrade when a real partition leaves over a thousand such rows.
    """
    @classmethod
    def start(cls, rows, missing, arena, parallel, *, fans, **bundle):
        """None if one worker is asked for or the queue cannot be booked."""
        from atlas_tectonics.integration.parallel import selection as S
        if S.requested_workers(parallel[0])[0] < 2:     # not policy.workers: that is the interface stage's count at launch
            return None
        extra = 128 + 8 * fans if bundle.get('birth_fans') else 0
        lease = SlotLease.attempt(R, arena.resource, QUEUE_ENTRIES * (2048 + 8 * fans + extra))
        if lease is None:
            return None
        try:
            ahead = cls(rows, missing, arena, parallel, bundle)
            ahead._lease_stack.callback(lease.close)
            arena.stack.callback(ahead._lease_stack.close)
        except BaseException:
            lease.close()
            raise
        return ahead

    def __init__(self, rows, missing, arena, parallel, bundle):
        self.rows, self.missing, self.arena, self.bundle = rows, missing, arena, bundle
        self._birth_fans = bundle.get('birth_fans')
        self._lease_stack = ExitStack()
        self.policy, self.context, self.cancel = parallel
        self.queue, self.unsent = deque(), deque()
        self.counted, self.reading, self.ended, self.looking, self.session = 0, False, False, True, None

    @property
    def resource(self):
        return self.arena.resource

    def work(self, count):
        if self.reading:
            self.counted += count
        else:
            self.arena.work(count)

    def __iter__(self):
        """Yield (step, voxel, ordinal, filtered), with None for every non-miss."""
        while True:
            _cancel(self.cancel)
            self._fill()
            step, voxel, ordinal, filtered, units = self.queue.popleft()
            try:
                if units:
                    self.arena.work(units)
                if step == 'fault':
                    raise voxel
                if step == 'done':
                    return
                yield step, voxel, ordinal, filtered
            except GeneratorExit:
                raise
            except BaseException as failure:
                _failure_owner = R._preserve_workspace(failure, self._lease_stack)
                raise
            step = voxel = ordinal = filtered = None

    def claim(self, voxel, ordinal, fans, log, saved_request):
        if self.unsent and self.unsent[0][:2] == (voxel, ordinal):
            self.unsent.popleft()
        elif self.session is not None:
            return self.session.claim_support(voxel, ordinal, fans, log, saved_request)
        return None

    def _read(self):
        """Queue the next entry of the walk with the work it cost."""
        self.counted, self.reading = 0, True
        filtered = None
        try:
            entry = next(self.rows, ('done', None, None))
            step, voxel, ordinal = entry
            if step == 'row' and self.looking and self.missing(voxel, ordinal):
                entry = 'missed', voxel, ordinal
                filtered = G._filter_birth_fans(voxel.fans[self.bundle['regions'][ordinal]['plate_id']],
                                                self._birth_fans, ordinal)
                self.unsent.append((voxel, ordinal, filtered))
        except Exception as error:
            chain, seen = [error], set()
            while chain:        # a queued error must not keep its frames
                cause = chain.pop()
                if cause is not None and id(cause) not in seen:
                    seen.add(id(cause))
                    cause.__traceback__ = None
                    chain += cause.__cause__, cause.__context__
            entry, filtered = ('fault', error, None), None
        finally:
            self.reading = False
        self.ended = entry[0] in ('done', 'fault')
        self.queue.append((*entry, filtered, self.counted))

    def _fill(self):
        if self.session is not None:
            self._refill()
        while self.looking and self.session is None and not self.ended and len(self.queue) < QUEUE_ENTRIES:
            self._read()
            # Entries that are not missing rows can fill the queue before OPEN_MISSES is reached.
            if (len(self.unsent) == OPEN_MISSES
                    or not self.ended and len(self.queue) == QUEUE_ENTRIES and len(self.unsent) >= START_ROWS+BATCH_ROWS):
                self._open()
        if not self.queue:
            self._read()

    def _stop_looking(self):
        self.looking = False
        self.unsent.clear()

    def _open(self):
        self.session = self._session()
        if self.session is None:
            self._stop_looking()
            return
        self.arena.stack.callback(self.session.close)
        self.session.on_wait = self._refill
        # Leave a full first batch per admitted worker where possible, keeping one for the parent.
        prefix = min(START_ROWS, max(BATCH_ROWS, len(self.unsent) - self.session.workers * BATCH_ROWS))
        for _ in range(prefix):
            self.unsent.popleft()
        self._refill()

    def _unopened(self, why, admitted=0):
        from atlas_tectonics.integration.parallel import selection as S
        if count := S.unstarted(self.policy, admitted):
            emit('WARNING', 'partition workers: '+why+count)

    def _session(self):
        from atlas_tectonics.integration.coupling.pressure_walls import _decoded_bound, _transport_fits
        from atlas_tectonics.integration.parallel import selection as S
        policy, budget, made = self.policy, self.resource, self.bundle
        if budget._predicate_work is None:
            return self._unopened('the legacy byte-charged work ledger cannot fund a worker')
        grid = made['grid']
        record = dict(interval=made['geometry'].interval_id, current=made['current'],
            regions=[{name: region[name] for name in REGION_FIELDS if name in region} for region in made['regions']],
            lines=[[G._qtext(q) for q in line] for line in grid.lines], origin=G._store_vec(grid.origin),
            basis=[G._store_vec(row) for row in grid.basis], max_components=made['max_components'], kept_bytes=policy.child_bytes-ROW_BYTES)
        lease = SlotLease.attempt(R, budget, G._restore_scratch(record))    # its bytes and their copies in the session
        if lease is None:
            return self._unopened('budget: no room for the shared inputs')
        with ExitStack() as unused:
            unused.callback(lease.close)
            raw, kept = canonical(record), record['kept_bytes']
            del record
            if not _transport_fits(len(raw), _decoded_bound(raw), kept):
                return self._unopened('the shared inputs exceed the transport envelope')
            probe = S._Automatic()
            probe.policy, probe.budget, probe.family = policy, budget, 'partition'     # not the interface workers' peak
            if not probe._resources():
                return self._unopened(probe.decision['reason'])
            session = PartitionSupportSession(chunks=[raw[i:i+D.MAX_INPUT] for i in range(0, len(raw), D.MAX_INPUT)],
                kept_bytes=kept, policy=policy, workers=probe.workers, budget=budget)
            if not session.open(lambda: self.context):
                return self._unopened('session: '+(session.plan.get('funding') or S._public(session.last_error or 'not opened')),
                                      probe.workers)
            for cut in probe.decision['notes']:
                emit('WARNING', 'partition workers: '+cut)
            self.arena.stack.push(unused.pop_all())
            # Bound the parent set, ordered entries and up to two live bindings per worker.
            if probe.workers > 1 and G._optional_keep(self.arena, PROOFS*320 + (probe.workers << 20),
                                                      'partition-proof-exchange'):
                session.proofs = []
            return session

    def _refill(self):
        """Take in finished batches, read ahead and keep the workers supplied. Also runs on each wait for a worker."""
        _cancel(self.cancel)
        if not self.looking:
            return
        session = self.session
        if not session.check():
            self._stop_looking()
            return
        while True:
            while not self.ended and len(self.queue) < QUEUE_ENTRIES and len(self.unsent) < BATCH_ROWS:
                self._read()
            if (len(self.unsent) < (1 if self.ended else BATCH_ROWS) or len(session.batches) >= 2*session.workers
                    or session.running() >= session.workers or not session.can_hold_batch()):
                return
            jobs = [self.unsent[i] for i in range(min(BATCH_ROWS, len(self.unsent)))]
            if session.launch(jobs, self.policy.timeout_seconds) is None:
                return
            for _ in jobs:
                self.unsent.popleft()


class _KeptArena(B._Arena):
    """The worker's kept caches; the work of filling them is charged to the batch that needs them."""
    payer = None

    def work(self, count):
        self.payer.work(count)
        self.work_units += count


class _Kept:
    """What a worker keeps between batches: the decoded inputs, the poses made from them and the proof caches."""
    def __init__(self, inputs, names, ledger, payer):
        from atlas_tectonics.integration.coupling.pressure_walls import _decoded_bound
        raw = b''.join(D._mapped_read(inputs/(name+'.json'), D.MAX_INPUT) for name in names)
        made = json.loads(raw)
        self.budget = budget = R.WorkBudget(made['kept_bytes'])
        self.arena = arena = _KeptArena(budget)
        arena.payer = payer
        arena.__enter__()
        try:
            arena.stack.enter_context(budget.reserve(_decoded_bound(raw), category='partition-kept-inputs'))
            geometry = object.__new__(G.DifferentialInterval)
            object.__setattr__(geometry, '_interval_id', made['interval'])
            self.grid = G._RadialGrid([[G.W._decode(q) for q in line] for line in made['lines']],
                G._load_vec(made['origin']), tuple(G._load_vec(row) for row in made['basis']), arena)
            self.rows = G._SupportRows(geometry, made['current'], made['regions'], made['max_components'],
                                       arena, ledger, _classify_births=False)
        except BaseException:
            self.close()
            raise
        self.voxel, self.used = None, False

    def close(self):
        self.arena.__exit__(None, None, None)

    def answer(self, request, ledger):
        at = tuple(request['at'])
        if self.voxel is None or self.voxel.at != at:
            self.voxel = G._Voxel(self.grid, at)
        row = self.rows.compute(request['ordinal'], self.voxel.shape(), tuple(request['fans']), ledger).value
        self.used = True
        return G.canonical_json(row if row['components'] else dict(empty=True, work_units=row['work_units']))


_kept = None        # a worker belongs to one session, and so to one assembly


def worker_batch(directory, binding_bytes, requests, record, observed):
    """Answer one batch in a kept worker (dispatch._kept_worker) and write its result.json."""
    receipt_fields = {}
    incoming = record.get('proofs')

    def run(new_ledger):
        global _kept
        nonlocal incoming
        answers, room, ledger = [], D.MAX_RECEIPT-2*len(binding_bytes)-65536, new_ledger()
        if incoming is not None and _kept is not None:
            exchange = _kept.rows.angular_cache.exchange
            if exchange is not None:
                exchange.received.update((item[:64], item[64] == '1') for item in incoming)
                del exchange   # a cache reset below must release the old map
        with B._Arena(ledger) as payer:
            for request in requests:
                raw, begun = None, time.perf_counter()
                while raw is None:
                    try:
                        if _kept is None:
                            _kept = _Kept(Path(directory).parent/'inputs', record['shared_inputs'], ledger, payer)
                            if incoming is not None and G._optional_keep(_kept.arena, PROOFS*192 + (1 << 20),
                                                                         'partition-proof-exchange'):
                                _kept.rows.angular_cache.exchange = _ProofExchange()
                        _kept.arena.payer = payer
                        refused = _kept.budget.statistics()['refusals']
                        raw = _kept.answer(request, ledger)
                    except Exception as error:
                        if (not isinstance(error, R.MemoryLimitError) or _kept is None or not _kept.used
                                or _kept.budget.statistics()['refusals'] == refused):
                            break       # the parent computes this row, and meets any real refusal itself
                        _kept.close()   # the caches are full: once more with empty ones
                        _kept = None
                        incoming = None    # retry with all kept space available for local work
                observed['body'] += time.perf_counter()-begun
                quoted = 0 if raw is None else len(raw)+raw.count(b'"')+raw.count(b'\\')+256    # canonical JSON is ASCII
                if raw is None or len(raw) > D.MAX_RESULT or quoted > room:
                    answers.append('declined')
                else:
                    answers.append(raw)
                    room -= quoted
        if _kept is not None and (exchange := _kept.rows.angular_cache.exchange) is not None:
            # Row answers take priority. A quoted proof and its comma occupy 68 bytes.
            if exchange.pending:
                receipt_fields['proofs'] = exchange.pending[:max(0, room-16)//68]
                exchange.pending.clear()
        elif 'proofs' in record:
            receipt_fields['proofs'] = None   # stop sending to this worker
        observed['peak'] = ledger.statistics()['peak_reserved_bytes']
        return answers

    receipt = _batch_worker_complete(record, requests=requests, run=run, _echo_binding=False,
                                     receipt_fields=receipt_fields)
    begun = time.perf_counter()
    with (Path(directory)/'result.json').open('xb') as stream:
        stream.write(receipt)
    observed['write'] = time.perf_counter()-begun
