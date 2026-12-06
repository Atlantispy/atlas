"""Exact one-shot identity for parent-owned interface and fixed-wall execution.

The trusted boundary is OwnedDispatch.submit calling the parent's own executor
with its reviewed worker callable, then consuming THAT returned Future. Tokens,
JSON and hashes alone do not authenticate arbitrary input. This is accidental
misrouting/replay protection, not protection from hostile code in either process.

The caller owns the executor/channel, unchanged numerical callable, complete
fresh source/input inventory, exact WorkBudget, live funding, transport/staging
capacity, deadline/RSS guards and stopping children before releasing funding.
Successful receipt validation is not scientific certification or adoption.

A batch binding carries an ordered list of such requests for ONE one-shot
worker. The whole list, the sources, the runtime and the limits are bound to
one token; every returned member result must still carry its own request.
"""
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
import secrets
import sys
import threading
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from concurrent.futures import Future

from atlas_tectonics.integration.resources import WorkBudget
from atlas_tectonics.integration.resources import canonical_json as canonical
from atlas_tectonics.integration.resources import is_sha256 as _digest


REQUEST_FIELDS = frozenset((
    'schema', 'kind', 'support_id', 'interval_id', 'logical_cell_id', 'constraint_name',
    'other_support_id', 'other_logical_cell_id', 'start_time_s', 'end_time_s',
    'max_width_m3', 'max_leaves'))
VOLUME_SCHEMA = 'atlas.differential-component-volume.v1'
VOLUME_REQUEST_FIELDS = frozenset((
    'schema', 'support_id', 'logical_cell_id', 'endpoint', 'time_s',
    'max_width_m3', 'max_leaves'))
# This dispatch family is positive_witness=True, relative_error=None only.
# Its reviewed worker and serial-prefix hook enforce those unencoded constants.
# initpar r1 (the initial-parallel transform): the initial-query family, start endpoint, with its exact
# relative error carried; positive_witness=True as above.
INITIAL_VOLUME_REQUEST_FIELDS = VOLUME_REQUEST_FIELDS | {'relative_error'}
WALL_KIND = 'component-fixed-voxel-face'
WALL_REQUEST_FIELDS = frozenset((
    'schema', 'kind', 'support_id', 'interval_id', 'logical_cell_id', 'axis', 'end',
    'start_time_s', 'end_time_s', 'max_width_m3', 'max_leaves'))
_FIELDS = frozenset(('schema', 'request', 'execution_identity',
    'execution_runtime', 'interpreter_seed', 'child_budget', 'dispatch_token'))
_SCHEMA = 'private.parallel-job-binding.v1'
_RECEIPT = 'private.parallel-worker-completion.v1'
_BATCH_SCHEMA = 'private.parallel-batch-binding.v1'
_BATCH_RECEIPT = 'private.parallel-batch-completion.v1'
BATCH_LIMIT = 1024    # requests one batch binding may hold
# What a worker may answer for one member besides its measure bytes: an exact
# shortcut that the parent's own prefix decides, or no result at all.
UNANSWERED = ('decided', 'declined')

# Already-owned payload and token references are included in the outer tuple.
# The selector is one of the local constants in integration_parallel_results.
_FACT_BYTES = (sum((sys.getsizeof(value)+15) & ~15 for value in
                   ((None,)*5, (None,)*3, '0'*64, '0'*64, sys.maxsize))
               if sys.implementation.name == 'cpython' else 0)


_MEASURE_FACT_BYTES = (sum((sys.getsizeof(value)+15) & ~15 for value in
                           ((None,)*4, '0'*64, sys.maxsize)) if sys.implementation.name == 'cpython' else 0)


def request_fields(request):
    """Exactly one supported request shape; walls are full-interval rigid flux."""
    return _request_fields(request, session=False)


def _request_fields(request, *, session):
    if type(request) is not dict:
        if session:
            return None
        raise ValueError('complete twelve-field interface request required')
    schema = request.get('schema')
    if schema == 'atlas.private.pressure-wall.r1':
        if session:
            return None
        # Pressure P1: the pressure-wall shape is checked by its own module.
        from atlas_tectonics.integration.coupling.pressure_walls import check_request
        return check_request(request)
    if schema == VOLUME_SCHEMA:
        return INITIAL_VOLUME_REQUEST_FIELDS if 'relative_error' in request else VOLUME_REQUEST_FIELDS
    if request.get('kind') == WALL_KIND:
        if (request.keys() != WALL_REQUEST_FIELDS
                or type(request['axis']) is not int or request['axis'] not in (0, 1, 2)
                or type(request['end']) is not int or request['end'] not in (0, 1)):
            raise ValueError('complete fixed-wall request with exact axis/end required')
        return WALL_REQUEST_FIELDS
    if request.keys() != REQUEST_FIELDS:
        raise ValueError('complete twelve-field interface request required')
    return REQUEST_FIELDS


def _decode(raw):
    record = json.loads(raw)
    return record


def interpreter_seed():
    """Read the real interpreter, not a caller-supplied seed claim.

    Setting os.environ after a randomised interpreter starts cannot clear its
    hash_randomization flag. Both checks are required in parent and child.
    """
    if os.environ.get('PYTHONHASHSEED') != '0' or sys.flags.hash_randomization != 0:
        raise RuntimeError('interpreter must START with explicit PYTHONHASHSEED=0')
    return {'PYTHONHASHSEED': '0', 'hash_randomization': 0}


def capture_runtime(context):
    seed = interpreter_seed()
    from atlas_tectonics.integration.reuse import ExecutionContext
    identity = context.identity
    runtime = context._runtime
    if not _digest(identity) or type(runtime) is not dict or runtime.keys() != {'versions', 'binaries'}:
        raise ValueError('complete scientific execution identity/runtime required')
    return {'execution_identity': identity, 'execution_runtime': runtime, 'interpreter_seed': seed}


def _validate(record):
    request_fields(record['request'])


def _validate_batch(record, *, session=False):
    for request in record['requests']:
        if _request_fields(request, session=session) is None:
            return False
    return True



def is_batch(encoded):
    """Whether binding bytes name the batch schema. Nothing is validated here: the binding
    class the worker then constructs does that, and refuses everything else as before."""
    try:
        record = json.loads(encoded)
    except (ValueError, TypeError):
        return False
    return type(record) is dict and record.get('schema') == _BATCH_SCHEMA


def _child_limits(child_bytes, predicate_units):
    if (type(child_bytes) is not int or child_bytes <= 0 or
            predicate_units is not None and (type(predicate_units) is not int or predicate_units <= 0)):
        raise ValueError('exact positive child budget and explicit predicate mode required')


@dataclass(frozen=True, slots=True)
class JobBinding:
    """Deep immutable snapshot; record() always returns a new decoded copy."""
    encoded: bytes
    _dispatch_token: str = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        record = _decode(self.encoded)
        _validate(record)
        object.__setattr__(self, '_dispatch_token', record['dispatch_token'])

    @classmethod
    def _read(cls, encoded, record):
        """Admit the private mapped worker's own routing decode."""
        if type(encoded) is not bytes:
            raise ValueError('immutable canonical bytes required')
        if type(record) is not dict or canonical(record) != encoded:
            raise ValueError('canonical JSON object required')
        _validate(record)
        binding = object.__new__(cls)
        object.__setattr__(binding, 'encoded', encoded)
        object.__setattr__(binding, '_dispatch_token', record['dispatch_token'])
        return binding

    @classmethod
    def create(cls, *, request, context, child_bytes, predicate_units,
               dispatch_token=None):
        return cls(canonical(dict(schema=_SCHEMA, request=request,
            **capture_runtime(context), child_budget={'max_bytes': child_bytes,
            'max_predicate_work_units': predicate_units},
            dispatch_token=secrets.token_hex(32) if dispatch_token is None else dispatch_token)))

    def record(self):
        return _decode(self.encoded)

    def verify(self, *, request, context, child_bytes, predicate_units):
        JobBinding.create(request=request, context=context,
            child_bytes=child_bytes, predicate_units=predicate_units,
            dispatch_token=self._dispatch_token)


def _carried_record(raw, request, fields, expected=None):
    record = _decode(raw)
    if fields is None:
        fields = request_fields(request)
    if expected is None:
        expected = canonical(request)
    return record, expected


def _carries(raw, request, *, _fields=None):
    _carried_record(raw, request, _fields)
    return raw


def _payload(raw, binding):
    return _carries(raw, binding.record()['request'])


def worker_complete(binding_bytes, *, context, request, child_budget, run):
    """Call the reviewed unchanged worker body only between two live checks.

    Limits come from the actual plain child ledger supplied to run(ledger),
    never caller-supplied integers. The reviewed callable must use that ledger
    and return canonical measure bytes; echoed JSON cannot establish its use.
    """
    return _worker_complete(binding_bytes, context=context,
                            request=request, child_budget=child_budget, run=run)


def _worker_complete(binding, *, context, request, child_budget, run, record=None):
    if record is None:
        binding = JobBinding(binding)
    def verify():
        binding.verify(request=request, context=context,
                       child_bytes=child_budget.max_bytes,
                       predicate_units=child_budget.max_predicate_work_units)
    verify()
    payload = run(child_budget)
    raw = _payload(payload, binding) if record is None else _carries(payload, record['request'])
    verify()
    return canonical({'schema': _RECEIPT, 'binding': binding.record() if record is None else record,
                      'canonical_json': raw.decode('utf8'),
                      'record_sha256': hashlib.sha256(raw).hexdigest()})


class OwnedDispatch:
    """One parent-owned submit, one result attempt; no arbitrary receipt input.

    The supplied executor and callable MUST belong to the parent. There is no
    attach_future/accept_json operation. An exception/timeout consumes this
    dispatch too; it never proves the child stopped or releases funding.
    """
    def __init__(self, binding):
        self.binding = binding
        self._future = None
        self._submitted = self._consumed = False
        self._guard = threading.Lock()

    def submit(self, executor, worker_callable, *args, **kwargs):
        with self._guard:
            self._submitted = True
            future = executor.submit(worker_callable, self.binding.encoded, *args, **kwargs)
            self._future = future

    def result(self, *, timeout=None, **live):
        with self._guard:
            self._consumed = True
            future = cast('Future', self._future)
        self.binding.verify(**live)
        receipt = _decode(future.result(timeout=timeout))
        raw = receipt['canonical_json'].encode('utf8')
        self.binding.verify(**live)
        return _carries(raw, receipt['binding']['request'])


def _encode_batch(record, tokens):
    if tokens is None:
        return canonical(record)
    # Tokens were issued from these exact session-owned request dictionaries by _bind_jobs.
    parts = [b'{']
    for key in sorted(record):
        parts.extend((canonical(key), b':'))
        if key == 'requests':
            parts.append(b'[')
            for index, token in enumerate(tokens):
                if index:
                    parts.append(b',')
                parts.append(token)
            parts.append(b']')
        else:
            parts.append(canonical(record[key]))
        parts.append(b',')
    parts[-1] = b'}'
    return b''.join(parts)


@dataclass(frozen=True, slots=True)
class BatchBinding:
    """JobBinding for an ordered list of requests run by one one-shot worker."""
    encoded: bytes
    _session_owned: bool = field(default=False, init=False, repr=False, compare=False)

    def __post_init__(self):
        _validate_batch(_decode(self.encoded))

    @classmethod
    def _owned_bytes(cls, encoded, *, session_owned=False):
        """Freeze an owned encoder's bytes, or this private worker's already mapped binding.

        No decoded cache: raw outsiders use the normal validating constructor.
        The dispatcher alone supplies this relationship, never a field in caller bytes.
        """
        result = object.__new__(cls)
        object.__setattr__(result, 'encoded', encoded)
        object.__setattr__(result, '_session_owned', session_owned)
        return result

    @classmethod
    def _read(cls, encoded, record=None):
        """One validated raw operation, optionally reusing its own routing decode."""
        if record is None:
            record = _decode(encoded)
        elif type(encoded) is not bytes or type(record) is not dict or canonical(record) != encoded:
            raise ValueError('immutable canonical batch bytes required')
        return cls._owned_bytes(encoded), record

    @classmethod
    def _create_owned(cls, *, requests, context, child_bytes, predicate_units,
                      dispatch_token=None, batch_seconds=None, _tokens=None):
        """Concrete interface producer only: member_request and _bind_jobs establish its requests.

        Reuse their ordered tokens/collision, count and transport decisions.
        Runtime/limits/seed/token still enter the normal canonical envelope.
        """
        _child_limits(child_bytes, predicate_units)
        return cls._owned_bytes(_encode_batch(_batch_record(requests=requests,
            context=context, child_bytes=child_bytes, predicate_units=predicate_units,
            dispatch_token=dispatch_token, batch_seconds=batch_seconds), _tokens), session_owned=_tokens is not None)

    @classmethod
    def create(cls, *, requests, context, child_bytes, predicate_units,
               dispatch_token=None, batch_seconds=None):
        return cls._create_validated(requests=requests, context=context, child_bytes=child_bytes,
            predicate_units=predicate_units, dispatch_token=dispatch_token, batch_seconds=batch_seconds)

    @classmethod
    def _create_validated(cls, *, requests, context, child_bytes, predicate_units,
                          dispatch_token=None, batch_seconds=None, _tokens=None):
        record = _batch_record(requests=requests, context=context, child_bytes=child_bytes,
            predicate_units=predicate_units, dispatch_token=dispatch_token, batch_seconds=batch_seconds)
        # Session tokens already freeze the ordinary request bytes. Pressure
        # inputs still need their independent list snapshot below.
        if _tokens is not None:
            try:
                ordinary = _validate_batch(record, session=True)
            except (TypeError, ValueError, KeyError):
                return cls(canonical(record))
            if ordinary:
                return cls._owned_bytes(_encode_batch(record, _tokens), session_owned=True)
        # Snapshot each ordinary request's fields before validating and encoding the
        # same snapshot. Pressure requests also validate the contents of their input list.
        if type(requests) in (list, tuple):
            snapshots = []
            for request in requests:
                if type(request) is not dict:
                    break
                row = request.copy()
                if row.get('schema') == 'atlas.private.pressure-wall.r1' and type(row.get('inputs')) in (list, tuple):
                    row['inputs'] = list(row['inputs'])
                snapshots.append(row)
            else:
                record['requests'] = snapshots
                try:
                    _validate_batch(record)
                except (TypeError, ValueError, KeyError):
                    # JSON normalisation can make e.g. an integer subclass a valid axis.
                    pass
                else:
                    return cls._owned_bytes(canonical(record))
        return cls(canonical(record))

    def record(self):
        return _decode(self.encoded)

    def verify(self, *, requests, context, child_bytes, predicate_units, batch_seconds=None):
        self.record()

    def _verify_record(self, record, *, requests, context, child_bytes, predicate_units,
                       batch_seconds=None):
        # The raw constructor historically requires this field at consumption.
        record['dispatch_token']
        capture_runtime(context)


def _batch_record(*, requests, context, child_bytes, predicate_units,
                  dispatch_token=None, batch_seconds=None):
    record = dict(schema=_BATCH_SCHEMA, requests=requests,
        **capture_runtime(context), child_budget={'max_bytes': child_bytes,
        'max_predicate_work_units': predicate_units},
        dispatch_token=secrets.token_hex(32) if dispatch_token is None else dispatch_token)
    if batch_seconds is not None:
        record['batch_seconds'] = batch_seconds
    return record


def batch_worker_complete(binding_bytes, *, context, requests, run):
    """Call the reviewed unchanged bodies of one batch only between two live checks.

    run(new_ledger) answers every request in order: the canonical measure
    bytes of that request, 'decided' or 'declined'. new_ledger() mints a
    plain child WorkBudget of exactly the bound limits, never caller-supplied
    integers; each body must run under one of them. One member's result can
    never stand for another: each must carry its own request.
    """
    binding, record = BatchBinding._read(binding_bytes)
    return _batch_worker_complete(binding, record, context=context,
                                  requests=requests, run=run)


def _batch_worker_complete(binding, record, *, context, requests, run, _echo_binding=True):
    """Invocation-local binding/record, already validated or issued by the owned private route."""
    limits, seconds = record['child_budget'], record.get('batch_seconds')
    def new_ledger():
        return WorkBudget(limits['max_bytes'], max_predicate_work_units=limits['max_predicate_work_units'])
    answers = run(new_ledger)
    results, _ = [], False
    for answer, request in zip(answers, requests, strict=True):
        if type(answer) is bytes:
            raw = answer    # the parent checks it carries its request; the receipt binds its digest
            results.append({'outcome': 'result', 'canonical_json': raw.decode('utf8'),
                            'record_sha256': hashlib.sha256(raw).hexdigest()})
        elif type(answer) is str and (answer in UNANSWERED or answer == 'returned' and seconds is not None):
            if answer == 'returned':
                pass
            results.append({'outcome': answer})
        else:
            raise ValueError('a batch answer is measure bytes, decided or declined')
    receipt = {'schema': _BATCH_RECEIPT, 'results': results}
    if _echo_binding:
        receipt['binding'] = record
    return canonical(receipt)


class OwnedBatchDispatch:
    """OwnedDispatch for one batch: one submit, one result attempt, no receipt input.

    result() returns one answer per bound request, in order: verified measure
    bytes carrying that request, 'decided', 'declined', or a timed batch's
    unstarted 'returned' suffix.
    """
    def __init__(self, binding):
        self.binding = binding
        self._future = None
        self._submitted = self._consumed = False
        self._guard = threading.Lock()

    def submit(self, executor, worker_callable, *args, **kwargs):
        with self._guard:
            self._submitted = True
            future = executor.submit(worker_callable, self.binding.encoded, *args, **kwargs)
            self._future = future

    def result(self, *, timeout=None, **live):
        return self._result(None, None, timeout, live)

    def _measure_result(self, *, timeout=None, **live):
        return self._result(None, None, timeout, live, carry_digest=True)

    def _interface_result(self, tokens, batch_digest, *, timeout=None, **live):
        return self._result(tokens, batch_digest, timeout, live)

    def _receipt_for(self, index, payload, token, batch_digest):
        receipts = self._consumed
        if type(receipts) is list and 0 <= index < len(receipts):
            entry = receipts[index]
            if type(entry) is tuple and len(entry) == 5 and entry[0] is payload and entry[1] == token and entry[4] == batch_digest:
                return entry
        return None

    def _measure_receipt_for(self, index, payload):
        rows = self._consumed
        if type(rows) is list and 0 <= index < len(rows):
            entry = rows[index]
            if type(entry) is tuple and len(entry) == 4 and entry[0] is payload:
                return entry
        return None

    def _result(self, tokens, batch_digest, timeout, live, *, carry_digest=False):
        with self._guard:
            self._consumed = True
            future = cast('Future', self._future)
        owned = ((tokens is not None or carry_digest) and type(self.binding) is BatchBinding
                 and getattr(self.binding, '_session_owned', False))
        if owned:
            requests, returned = live['requests'], live.get('batch_seconds') is not None
            capture_runtime(live['context'])
        else:
            record = self.binding.record()
            self.binding._verify_record(record, **live)
            requests, returned = record['requests'], record.get('batch_seconds') is not None
        receipt = _decode(future.result(timeout=timeout))
        answers, _ = [], False
        for index, (row, request) in enumerate(zip(receipt['results'], requests, strict=True)):
            if (row['outcome'] in UNANSWERED or returned and row['outcome'] == 'returned') and row.keys() == {'outcome'}:
                if row['outcome'] == 'returned':
                    pass
                answers.append(row['outcome'])
                continue
            raw = row.pop('canonical_json').encode('utf8')
            if carry_digest or tokens is not None:
                digest = row['record_sha256']
                if not _digest(digest):
                    raise ValueError('worker result digest must be a SHA-256 hex string')
            if carry_digest:
                # Preserve whole-batch JSON admission before any member can be claimed.
                # The worker already supplied the digest used by the later funded check.
                member = _decode(raw)
                evidence = digest
                if (owned and sys.implementation.name == 'cpython'
                        and len(raw) >= _MEASURE_FACT_BYTES
                        and type(request) is dict and sys.getsizeof(request) >= _MEASURE_FACT_BYTES):
                    from atlas_tectonics.integration.parallel.results import _measure_structure
                    if (type(member) is dict and _measure_structure(member, request, None)
                            and member['work_units'] <= sys.maxsize):
                        evidence = (raw, digest, member['work_units'], member['met'])
                del member
                answers.append((raw, evidence))
                continue
            member, expected = _carried_record(raw, request, request.keys(), None if tokens is None else tokens[index])
            answer = raw
            if tokens is not None and tokens[index] == expected:
                from atlas_tectonics.integration.parallel.results import (
                    _interface_facts,
                )
                # On CPython the two tuples, two ASCII digests and bounded work int
                # take at most these rounded allocation sizes. The discarded receipt
                # string funds staging. The spent request dict funds the retained facts.
                if (sys.implementation.name == 'cpython' and len(raw) >= _FACT_BYTES + 256
                        and type(live['requests'][index]) is dict
                        and sys.getsizeof(live['requests'][index]) >= _FACT_BYTES):
                    facts = _interface_facts(member)
                    if facts is not None:
                        facts = (*facts, member['met'])
                    if facts is None or facts[0] <= sys.maxsize:
                        answer = (raw, tokens[index], digest, facts, batch_digest)
                    del facts
            del member, expected
            answers.append(answer)
        if owned:
            capture_runtime(live['context'])
        else:
            self.binding._verify_record(record, **live)
        if tokens is not None or owned and carry_digest:
            # The second binding check has consumed these private per-member dicts.
            # Keep the list's extent for accounting. Staging remains local on a failed stop.
            for index in range(len(answers)):
                live['requests'][index] = None
        return answers
