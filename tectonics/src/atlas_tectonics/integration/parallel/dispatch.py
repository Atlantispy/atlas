"""Bounded, optional exact-interface workers for the private ALE workflow.

Only a source-bound cost prediction of at least two minutes opts a contact in.
Unknown or cheap contacts remain serial. A cheap exact trial eliminates current
zero certificates before spawning. At most two selected contacts are in flight;
there is no whole-mesh task/result list or persistent child allocation.
A session given a planner instead of a predictor lets that planner decide from
its own estimates before anything is funded, then screens and dispatches what
it selects through the same funding, binding, adoption and stop paths.

Inputs are immutable, digest-bound files mapped read-only by each child. Python
JSON decoding still copies. Parent wire/decoding storage and the actual child
workspace are prepaid, revocable optional leases. The original serial prefix is
always executed. Failed speculation never supplies a numerical result. Elapsed
times and outcomes kept for a caller's report never enter a receipt or record.

A batch session starts one such one-shot worker for an ordered list of exact
requests chosen by a scheduler outside this module. The worker runs the same
unchanged issuer call for each member under a ledger of exactly the bound
limits and answers all of them in one bound completion. One envelope is
charged for the batch from its launch until its last member is adopted or
dropped; a member is adopted only after its worker has exited.
SPDX-License-Identifier: AGPL-3.0-only
"""
from collections import deque, namedtuple
from concurrent.futures import ThreadPoolExecutor
import gc
import hashlib
from itertools import islice
import json
import math
import mmap
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import weakref

from atlas_shared.execution import profiling, save_points
from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.geometry import wall_measures as W
from atlas_shared.execution import budgets as R
from atlas_tectonics.integration.parallel.worker_bootstrap import PIECE_TIMES, launch as _worker_launch
from atlas_tectonics.integration.parallel.binding import (BATCH_LIMIT, WALL_KIND, BatchBinding, JobBinding,
    OwnedBatchDispatch, OwnedDispatch, canonical, capture_runtime,
    PARTITION_SCHEMA, SUPPORT_CELLS_SCHEMA, VOLUME_SCHEMA)
from atlas_tectonics.integration.parallel.binding import (_BATCH_SCHEMA as BATCH_SCHEMA,
    _batch_worker_complete as _bound_batch_complete, _worker_complete)
from atlas_shared.execution.owner import RevocableOwner
from atlas_tectonics.integration.resources import require_sha256
from atlas_tectonics.integration.parallel.results import (FitWitness, MeasureHint, SlotLease,
    _CompletedEnvelopePool, _owner_price, raw_capacity)
from atlas_tectonics.integration.geometry.volume_bounds import _Arena

MAX_INPUT = 2 << 20
_STDERR_TAIL_BYTES = 3840  # Leave room for the diagnostic prefix in last_error.
SCREEN_DECODED_MAX = 16 << 20   # the wall screen's one-support slot holds no larger decode
SCREEN_READ_WORKSPACE = 1 << 20     # above the store's streaming workspace for one record (384 KiB and a chunk)
MAX_RESULT = 1 << 20
MAX_RECEIPT = 4 << 20
PARENT_STORAGE = 64 << 20
_MAX_BATCH_ANSWERS = (MAX_RECEIPT-65536)//2    # the most raw answer bytes one timed batch's receipt can carry
CHILD_BASELINE = 496 << 20    # 256 MiB of process and 240 MiB for a full rotation table above the 16 MiB it had
# A kept worker idling a little over its baseline is not restarted for it; its batch allowance is the hard stop.
RECYCLE_RSS_BYTES = CHILD_BASELINE+(32 << 20)
SCAN_LIMIT = 64
MAX_BATCH_INPUT = 64 << 20    # encoded supports one batch may ship
BATCH_LOG = 32                # finished batches named in a session's report
BATCH_ROWS = 4096             # finished batches whose timing rows a session keeps for its report
SURVEY = 0.25                 # seconds between two system-wide process surveys of one batch child
_FACTS_LIMIT = 512            # bounded oldest-inserted entries in BatchParallelSession._facts
_PARENTS, _PARENTS_LOCK = None, threading.Lock()    # (read at, {pid: parent pid}) of the whole system


def _parents_since(due_at, interval):
    """(read at, {pid: parent pid}) of the whole system, read after due_at and under interval seconds ago.

    Children due at about the same time share one read. _ppid_map is private to psutil: its children() reads it
    in 7.2.2, so check it before taking another version.
    """
    import psutil
    global _PARENTS
    with _PARENTS_LOCK:
        if _PARENTS is None or _PARENTS[0] <= max(due_at, time.monotonic()-interval):
            read = time.monotonic()
            _PARENTS = read, psutil._ppid_map()
        return _PARENTS


def _request(support, key, name, pair, width, leaves):
    header_owner = support_header(support)
    record = header_owner.value
    return G.interface_request(support.support_id, record['interval_id'], record['start_time_s'],
        record['end_time_s'], key, name,
        None if pair.get('other_support') is None else pair['other_support'].support_id,
        pair.get('other_logical_cell_id'), G._qtext(G.W._q(width)), leaves)


def _call(support, other, request, budget, *, screen_only=False, _box_owner=None):
    if request.get('schema') == VOLUME_SCHEMA:
        if other is not None or screen_only:
            raise ValueError('an endpoint worker takes one support and no screening mode')
        return G.component_volume_bounds(support, request['logical_cell_id'],
            endpoint=request['endpoint'], max_width_m3=G.W._decode(request['max_width_m3']),
            max_leaves=request['max_leaves'], positive_witness=True, budget=budget)
    if request['kind'] == 'component-fixed-voxel-face':
        if other is not None:
            raise ValueError('a fixed-wall worker takes one material support')
        return G.enclose_component_wall(support, request['logical_cell_id'],
            request['axis'], request['end'],
            max_width_m3=G.W._decode(request['max_width_m3']), max_leaves=request['max_leaves'],
            budget=budget, _screen_only=screen_only, _box_owner=_box_owner)
    return G.enclose_component_interface(support, request['logical_cell_id'],
        request['constraint_name'], other_support=other,
        other_logical_cell_id=request['other_logical_cell_id'],
        max_width_m3=G.W._decode(request['max_width_m3']), max_leaves=request['max_leaves'],
        budget=budget, _screen_only=screen_only)


def _wall_request(support, key, axis, pair, width, leaves):
    header_owner = support_header(support)
    record = header_owner.value
    if pair.keys() != {'end'}:
        raise ValueError('a wall job requires exactly its end selector')
    return dict(schema=G.MEASURE_SCHEMA, kind='component-fixed-voxel-face',
        support_id=support.support_id, interval_id=record['interval_id'], logical_cell_id=key,
        axis=axis, end=pair['end'], start_time_s=record['start_time_s'], end_time_s=record['end_time_s'],
        max_width_m3=G._qtext(G.W._q(width)), max_leaves=leaves)


def _support(raw, identity, budget):
    # A funded handle over bytes this run's parent issued and wrote under their digest name: taken as they are.
    # The first measure decodes them, once.
    lease = budget.reserve(8192+len(raw), category='differential-geometry-retained')
    lease.__enter__()
    try:
        result = object.__new__(G.DifferentialSupport)
        object.__setattr__(result, '_json', raw)
        object.__setattr__(result, '_resource', budget)
        object.__setattr__(result, '_support_id', identity)
        weakref.finalize(result, lease.__exit__, None, None, None)
        return result
    except BaseException:
        lease.__exit__(None, None, None)
        raise


def _screen_support(support, budget):
    # A separately funded handle over the already issued immutable bytes.
    raw = support._json
    if not 0 < len(raw) <= MAX_INPUT:
        raise ValueError('complete issued support bytes differ')
    return _support(raw, support.support_id, budget)


def transport(support):
    """(support id, encoded bytes) of an issued support that fits the optional transport, else None.

    The size filters of the predictor route, unchanged.
    """
    if type(support) is CompactSupport:
        return compact_transport(support, MAX_INPUT, PARENT_STORAGE)
    raw = support._json
    if len(raw) <= MAX_INPUT and support.decoded_capacity+65536+4*len(raw) <= PARENT_STORAGE//4:
        return support.support_id, len(raw)
    return None


def _mapped_read(path, limit):
    with Path(path).open('rb') as stream:
        # Refused from the file's size, before any of it is mapped; the mapping is then held to the same bound.
        if not 0 < os.fstat(stream.fileno()).st_size <= limit:
            raise ValueError('an optional transport file is empty or exceeds its bound')
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            if len(mapped) > limit:
                raise ValueError('an optional transport file exceeds its bound')
            return mapped[:]


def _read_input(directory, identity):
    """One support's bytes from the session's inputs, named by its SHA-256 digest and by nothing else."""
    require_sha256(identity, ValueError, 'a worker input is named by its SHA-256 digest')
    return _mapped_read(directory.parent/'inputs'/(identity+'.json'), MAX_INPUT)


def _write_input(target, raw, tmp):
    """A complete input file under its digest name, or none: no reader maps a partial write."""
    try:
        with tmp.open('xb') as stream:
            stream.write(raw)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _exact_counts():
    """This process's exact_gmp counters, or None while nothing has loaded that module (all zero)."""
    module = sys.modules.get('atlas_tectonics.integration.geometry.exact_gmp')
    return None if module is None else module.counts()


_EXACT_COUNT_NAMES = None


def _exact_count_names():
    """How many counters a full report names: a constant, read from exact_gmp once."""
    global _EXACT_COUNT_NAMES
    if _EXACT_COUNT_NAMES is None:
        from atlas_tectonics.integration.geometry import exact_gmp
        _EXACT_COUNT_NAMES = len(exact_gmp.COUNT_NAMES)
    return _EXACT_COUNT_NAMES


def _tail(rows):
    """The last BATCH_LOG finished batches of ``rows``, oldest first: the short log callers print."""
    return list(islice(reversed(rows), BATCH_LOG))[::-1]      # from the end: the earlier rows are not walked


def _exact_counts_since(before):
    """What one batch added, for its resource report; [] when the module was never loaded."""
    after = _exact_counts()
    if after is None:
        return []
    return [new-old for new, old in zip(after, before or [0]*len(after))]


_PHASES = frozenset(('binding', 'inputs', 'support', 'body', 'completion', 'write', 'collect'))
_SORTED_PHASES = tuple(sorted(_PHASES))


# One worker report: its fixed fields, then up to 11 digits and a comma for each request of the largest batch.
RESOURCE_RECORD_BYTES = 4096+12*BATCH_LIMIT


def _resource_report(directory, process, body_seconds=None, ledger_peak=None, *, batch=None, leaf_route=None,
                     exact_counts=None, worker_cpu_seconds=None, phase_seconds=None, memory=None,
                     piece_us=None):
    memory = process.memory_info() if memory is None else memory    # a caller's own sample is the one reported
    report = dict(pid=process.pid, create_time=process.create_time(),
        rss=memory.rss, peak_rss=getattr(memory, 'peak_wset', memory.rss))
    if batch is not None:
        report['batch'] = batch
    if body_seconds is not None:
        # Scheduling observation for the parent's profile only. It is outside
        # the four-key receipt and is never compared with a result.
        report['body_seconds'] = body_seconds
    if worker_cpu_seconds is not None:
        report['worker_cpu_seconds'] = worker_cpu_seconds
    if phase_seconds is not None:
        report['phase_seconds'] = phase_seconds    # where the batch's wall time went, for the report only
    if ledger_peak is not None:
        # The largest accounted peak of a batch's child ledgers: for the report only.
        report['ledger_peak'] = ledger_peak
    if leaf_route is not None:
        report['leaf_route'] = leaf_route
    if exact_counts is not None:
        # exact_gmp's counters over this batch, for the report only; [] says that module never loaded.
        report['exact_counts'] = exact_counts
    if piece_us is not None:
        report['piece_us'] = piece_us
    save_points.atomic_write(
        directory/'resource.json', canonical(report),
        attempts=50, delay=0.02, fsync=False,
    )


def _installed_leaf_cache():
    """The configured or already installed leaf cache: never warms one, never loads the leaf module for it."""
    return _select_leaf_cache_once(warm=False)


def _select_leaf_cache_once(warm=True):
    """Select immutable ``(numba_cache_dir, cache_key)`` once per moving-interface session."""
    raw = os.environ.get('ATLAS_J3_COMPILED_CACHE')
    if raw is not None and raw.strip().lower() in ('off', '0', 'disabled'):
        return None, None
    try:
        name = 'atlas_tectonics._private.integration.geometry.compiled_leaf_jets'
        if not raw and not warm and name not in sys.modules:
            return None, None
        from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3
        if raw:
            resolved = Path(raw).resolve()
            expected_key = os.environ.get('ATLAS_J3_CACHE_KEY') or None
            if not J3.is_safe_cache_dir(resolved) or not resolved.is_dir():
                return None, None
            if expected_key is not None and resolved.name != expected_key:
                return None, None
            return str(resolved), expected_key
        info = J3.installed_info()
        if info:
            return info['cache_dir'], info['generation']
        if not warm:
            return None, None
        source_identity = os.environ.get('ATLAS_J3_SOURCE_IDENTITY') or None
        cache_dir, cache_key = J3.ensure_warm_cache(J3.default_cache_root(), source_identity=source_identity)
        return cache_dir, cache_key
    except Exception:
        return None, None


_j3_route_attempted = False
_j3_route_result = None


def _compiled_leaf_jets_route():
    """Moving-interface and wall workers: idempotently install J-3 hook from forwarded cache env."""
    global _j3_route_attempted, _j3_route_result
    if _j3_route_attempted:
        return _j3_route_result
    from atlas_tectonics._private.integration.geometry import mi_native_loader as native
    configured = os.environ.get('ATLAS_J3_COMPILED_CACHE')
    if not configured or configured.strip().lower() in ('off', '0', 'disabled'):
        native.require_factory(False)
        _j3_route_result = None
        _j3_route_attempted = True
        return None
    j3_mod = None
    try:
        from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3
        j3_mod = J3
        _j3_route_result = J3.install()
    except Exception as error:
        from atlas_tectonics.integration.geometry import (
            moving_face_moments as T,
            moving_interface_moments as IM,
        )
        IM._compiled_leaf_factory = None
        T._compiled_leaf_factory = None
        _j3_route_result = (
            'unavailable:' + type(error).__name__
            if j3_mod is None
            else j3_mod.fallback_route_reason(error)
        )
    native.require_factory(_j3_route_result == 'compiled:numba-leaf-limbs')
    _j3_route_attempted = True
    return _j3_route_result


def worker_main(directory):
    """One trusted one-shot subprocess, no subprocesses or arbitrary callables.

    _worker_complete runs the body under the bound child budget and returns the completion receipt.
    """
    directory = Path(directory)
    import psutil
    process = psutil.Process()
    # The START report identifies this worker to its parent: it must succeed.
    _resource_report(directory, process)
    if (directory/'kept').is_file():           # written by the parent before the launch
        return _kept_worker(directory, process)
    binding_bytes = _mapped_read(directory/'binding.json', MAX_RECEIPT)
    record = json.loads(binding_bytes)
    if type(record) is dict and record.get('schema') == BATCH_SCHEMA:
        return _batch_body(directory, process, binding_bytes, record)
    request = record['request']
    inputs = {}
    for name, identity in (('support', request['support_id']), ('other', request.get('other_support_id'))):
        if identity is None and name == 'other':
            continue
        inputs[name] = (inputs['support'] if name == 'other' and identity == request['support_id'] else
                        _read_input(directory, identity))
    child_budget = R.WorkBudget(**record['child_budget'])
    # Reissued support retention is inside E too, making child admission
    # stricter than the parent's already-retained inputs, never more lenient.
    supports = [_support(inputs['support'], request['support_id'], child_budget)]
    other = None if 'other' not in inputs else _support(inputs['other'], request['other_support_id'], child_budget)
    body = []
    held = W.load_pose_memo(directory.parent/W.pose_memo_file)
    if request.get('schema') != VOLUME_SCHEMA:
        _compiled_leaf_jets_route()
    def run(actual_budget):
        begun = time.perf_counter()
        with G._defer_worker_measure_id():
            result = _call(supports[0], other, request, actual_budget)
        body.append(time.perf_counter()-begun)
        return result._json
    receipt = _worker_complete(record, child_budget=child_budget, run=run)
    with (directory/'result.json').open('xb') as stream:
        stream.write(receipt)
    W.save_pose_memo(directory/W.pose_memo_added_file, held)
    try:
        _resource_report(directory, process, body[0] if body else None, leaf_route=_j3_route_result)
    except Exception:
        # The receipt is complete and verified. A late resource report proves
        # nothing more and must not turn a finished result into a decline.
        pass


def _batch_body(directory, process, binding_bytes, record):
    requests = record['requests']
    if requests[0].get('schema') == 'atlas.private.pressure-wall.r1':
        # Pressure P1: pressure walls load and answer their own digest-checked inputs.
        from atlas_tectonics.integration.coupling.pressure_walls import batch_worker
        return batch_worker(directory, process, binding_bytes, requests, record=record)
    cpu_start = time.process_time()
    inputs = _read_inputs(directory, requests)
    observed, counted = dict(body=0.0, peak=0), _exact_counts()
    _complete(directory, binding_bytes, requests, inputs, record, observed,
              batch_seconds=record.get('batch_seconds'))
    try:
        _resource_report(directory, process, observed['body'], observed['peak'], leaf_route=_j3_route_result,
                         exact_counts=_exact_counts_since(counted), worker_cpu_seconds=time.process_time()-cpu_start)
    except Exception:
        pass    # as for a one-job worker: the completion is already verified


def _read_inputs(directory, requests):
    """The batch's encoded supports, each read once, within the transport envelope."""
    inputs = {}
    for request in requests:
        for identity in (request['support_id'], request.get('other_support_id')):
            if identity is None or identity in inputs:
                continue
            inputs[identity] = _read_input(directory, identity)
    return inputs


def _complete(directory, binding_bytes, requests, inputs, record, observed, *, batch_seconds=None):
    """Every member through the unchanged issuer call into one receipt; result.json written.

    A list at ``observed['pieces']`` takes the whole microseconds of each member
    tried, in order: zero for one refused before its call began. They are
    differences of the rounded running time, so they add up to its total.
    """
    held = W.load_pose_memo(directory/W.pose_memo_file)
    wall = requests[0].get('kind') == WALL_KIND

    def run(new_ledger):
        # Keep the existing conservative wire allowance on both receipt routes.
        answers, held, room = [], None, MAX_RECEIPT-2*len(binding_bytes)-65536
        pieces, told = observed.get('pieces'), 0
        if requests[0].get('schema') == VOLUME_SCHEMA:
            from atlas_tectonics.integration.geometry.component_volume_parallel import component_answers
            return component_answers(requests, inputs, new_ledger, room, observed, batch_seconds=batch_seconds)
        _compiled_leaf_jets_route()
        for index, request in enumerate(requests):
            if index and batch_seconds is not None and observed['body'] >= batch_seconds:
                # Nothing of this suffix has started, including support/ledger preparation.
                answers.extend(['returned']*(len(requests)-index))
                break
            pair = request['support_id'], request.get('other_support_id')
            try:
                reuse = held is not None and held[0] == pair
                if reuse:
                    expected = held[4]+(0 if held[5] is None else held[5]._retained_bytes)
                    if held[1].reserved_bytes != expected:
                        gc.collect()
                        reuse = held[1].reserved_bytes == expected
                if not reuse:
                    if held is not None:
                        observed['peak'] = max(observed['peak'], held[1].statistics()['peak_reserved_bytes'])
                    held = None
                    begun = time.perf_counter()
                    try:
                        ledger = new_ledger()
                        # Reissued support retention is inside E too, as for a one-job worker.
                        support = _support(inputs[pair[0]], pair[0], ledger)
                        other = None if pair[1] is None else _support(inputs[pair[1]], pair[1], ledger)
                        held = pair, ledger, support, other, ledger.reserved_bytes, G._WallBoxOwner(ledger) if wall else None
                    finally:
                        observed['support'] = observed.get('support', 0.0)+time.perf_counter()-begun
                begun = time.perf_counter()
                try:
                    with G._defer_worker_measure_id():
                        raw = _call(held[2], held[3], request, held[1], _box_owner=held[5])._json
                except ValueError:
                    spent = time.perf_counter()-begun
                    if batch_seconds is not None:
                        observed['body'] += spent
                    else:
                        # The scheduling figure keeps its meaning; the refused call is still not completion time.
                        observed['refused'] = observed.get('refused', 0.0)+spent
                    raise
                observed['body'] += time.perf_counter()-begun
                if wall and (b'"exact_zero_normal_flux":' in raw or b'"exact_zero_wall_measure":' in raw):
                    answers.append('decided')
                elif len(raw) > MAX_RESULT or 2*len(raw)+256 > room:
                    answers.append('declined')    # the bounded completion has no room for it
                else:
                    answers.append(raw)
                    room -= 2*len(raw)+256
            except ValueError:
                answers.append('declined')
                held = None
            if pieces is not None:
                now = round(1e6*(observed['body']+observed.get('refused', 0.0)))
                pieces.append(now-told)
                told = now
        if held is not None:
            observed['peak'] = max(observed['peak'], held[1].statistics()['peak_reserved_bytes'])
        return answers

    receipt = _bound_batch_complete(record, requests=requests, run=run, _echo_binding=False)
    begun = time.perf_counter()
    with (directory/'result.json').open('xb') as stream:
        stream.write(receipt)
    W.save_pose_memo(directory/W.pose_memo_added_file, held)
    observed['write'] = time.perf_counter()-begun


def _kept_worker(home, process):
    """Long-lived worker loop reading one batch folder per line on standard input.

    Each batch starts after garbage collection. Consecutive wall or interface
    members can reuse a settled ledger for the same support pair. A batch is
    finished only when its result.json is closed and then its done file created.
    Nothing is caught: an exception leaves the loop and the process exits non-zero.
    """
    collected = False
    for line in sys.stdin.buffer:          # end of input: the parent has finished with this worker, or is gone
        marks = [time.perf_counter()]
        directory = Path(line.rstrip(b'\r\n').decode('utf8')).resolve()
        if not collected:                  # later batches start on the prior batch's closing collection
            gc.collect()
        binding_bytes = _mapped_read(directory/'binding.json', MAX_RECEIPT)
        record = json.loads(binding_bytes)
        requests = record['requests']
        cpu_start = time.process_time()
        marks.append(time.perf_counter())
        partition = requests[0].get('schema') == PARTITION_SCHEMA    # its worker keeps its own inputs
        inputs = None if partition else _read_inputs(directory, requests)
        marks.append(time.perf_counter())
        observed, counted = dict(body=0.0, peak=0), _exact_counts()
        if PIECE_TIMES in os.environ:
            observed['pieces'] = []
        if partition:
            from atlas_tectonics._private.integration.geometry.partition_parallel import worker_batch
            worker_batch(directory, binding_bytes, requests, record, observed)
        elif requests[0].get('schema') == SUPPORT_CELLS_SCHEMA:
            from atlas_tectonics.integration.geometry.support_cells_parallel import worker_batch
            worker_batch(directory, requests, inputs, record, observed)
        else:
            _complete(directory, binding_bytes, requests, inputs, record, observed,
                      batch_seconds=record.get('batch_seconds'))
        marks.append(time.perf_counter())
        # The figure the recycle rule reads is taken after the batch is dropped and collected. A young
        # collection drops the batch; the full one, which walks every long-lived object, is taken only where
        # the figure would recycle the worker, so the rule never acts on what a full collection frees.
        del binding_bytes, requests, inputs, record
        gc.collect(1)
        try:
            memory = process.memory_info()
        except Exception:
            memory = None
        if memory is None or memory.rss > RECYCLE_RSS_BYTES:
            gc.collect()
            memory = None    # the report takes the figure after the full collection, under its own guard
        collected = True
        marks.append(time.perf_counter())
        support, write = observed.get('support', 0.0), observed.get('write', 0.0)
        body = observed['body']+observed.get('refused', 0.0)
        # binding: collect and decode the request; completion: the issuer's answer encoding.
        phases = {'binding': marks[1]-marks[0], 'inputs': marks[2]-marks[1], 'support': support, 'body': body,
                  'completion': max(0.0, marks[3]-marks[2]-support-body-write), 'write': write,
                  'collect': marks[4]-marks[3]}
        try:
            _resource_report(home, process, observed['body'], observed['peak'], batch=directory.name,
                             leaf_route=_j3_route_result, exact_counts=_exact_counts_since(counted),
                             worker_cpu_seconds=time.process_time()-cpu_start, phase_seconds=phases,
                             memory=memory, piece_us=observed.get('pieces') or None)
        except Exception:
            pass    # the completion is already verified
        with (directory/'done').open('xb'):
            pass
        sys.stdout.buffer.write(line.rstrip(b'\r\n')+b'\n')    # the parent's completion signal
        sys.stdout.buffer.flush()


class _Child:
    served = False    # a one-shot child is adopted only after its exit is confirmed

    def __init__(self, directory, deadline, rss_limit, interval=None, kept=False, leaf_cache=(None, None)):
        self.directory, self.deadline, self.rss_limit = directory, deadline, rss_limit
        # A kept worker serves one batch at a time: the session sets batch and baseline.
        self.kept, self.batch, self.baseline, self.rss, self.bad_end = kept, None, None, None, None
        self._served_batch = None
        self._leaf_cache = leaf_cache
        self.leaf_route = self.exact_counts = self.worker_cpu_seconds = self.phase_seconds = self.piece_us = None
        self.piece_times = kept and profiling.current() is not None    # read here: serve() runs in another thread
        self._retire = False
        self.stop_seconds = 0.0
        # None surveys the whole system in every round, as the one-job routes always did.
        self.interval, self._surveyed = interval, None
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.process = None
        self.cancelled = False
        self.exited = False
        self.peak_rss = 0
        # Scheduling observations only: launch-to-return seconds measured here
        # and the body seconds the worker reports. Neither is ever evidence.
        self.elapsed = self.body_seconds = self.ledger_peak = None
        self._owned = {}
        self._signals = {}    # a kept worker's batch path -> the Event its completion line sets
        self._worker_identity = self._worker_verified = None
        self._resource_raw = self._resource_record = self._resource_applied = None
        self._launched_at = None
        self._pose_memo_version = None
        # A Windows venv executable can only be the small redirector. Its
        # exit alone says nothing about the real interpreter it launched.
        base = getattr(sys, '_base_executable', sys.executable)
        self._redirected = (sys.platform == 'win32' and
            os.path.normcase(os.path.abspath(base)) != os.path.normcase(os.path.abspath(sys.executable)))

    def _remember(self, process):
        import psutil
        try:
            identity = process.pid, process.create_time()
            if process.is_running():
                self._owned[identity] = process
                return identity
        except psutil.NoSuchProcess:
            pass
        return None

    def _alive(self, identity, process):
        import psutil
        try:
            # is_running checks reuse of this Process object's original PID;
            # create_time also binds the identity saved by this owner.
            # Windows psutil.status() only distinguishes running/suspended,
            # both of which are live here. Its system-wide thread census adds
            # no zombie test on Windows. Keep the status check on POSIX, where
            # is_running() deliberately includes zombies. Never cache liveness.
            return (process.is_running() and process.create_time() == identity[1]
                    and (sys.platform == 'win32' or process.status() != psutil.STATUS_ZOMBIE))
        except psutil.NoSuchProcess:
            return False

    def _worker_record(self):
        import psutil
        try:
            with (self.directory/'resource.json').open('rb') as stream:
                raw = stream.read(RESOURCE_RECORD_BYTES+1)
        except OSError:
            # Missing, or the worker is replacing it at this moment (a Windows
            # sharing violation). Like a missing file, that proves nothing.
            return
        if not raw or len(raw) > RESOURCE_RECORD_BYTES:
            return
        if raw != self._resource_raw:
            try:
                record = json.loads(raw)
            except (ValueError, UnicodeError):
                return  # Startup writing may still be in progress; this proves nothing.
            if type(record) is not dict:
                return
            self._resource_raw, self._resource_record, self._resource_applied = raw, record, None
        else:
            record = self._resource_record
            applied = self._resource_applied
            # The same bytes, for the same batch, from the worker already verified and owned: nothing to apply again.
            if (applied is not None and applied[0] == self._served_batch and applied[1] == self._worker_verified
                    and applied[1] in self._owned):
                return
        pid, created = record.get('pid'), record.get('create_time')
        if (type(pid) is not int or pid <= 0 or type(created) not in (int, float)
                or not math.isfinite(created) or created <= 0
                or self._launched_at is None or created < self._launched_at-1
                or created > time.time()+1):
            return
        identity = pid, created
        # A worker whose PID and creation time were verified and that is in _owned is not looked up again; liveness is asked elsewhere.
        if identity != self._worker_verified or identity not in self._owned:
            try:
                process = psutil.Process(pid)
                if process.create_time() != created:
                    # The named worker exited and its PID was reused. Never add
                    # or signal the unrelated replacement.
                    self._worker_identity = identity
                    return
                self._remember(process)
                self._worker_verified = identity
            except psutil.NoSuchProcess:
                pass
        self._worker_identity = identity
        # A kept worker's file is its previous batch's until this one ends: nothing of that is this batch's.
        current_batch = not self.kept or record.get('batch') == self._served_batch
        reported = record.get('peak_rss')
        if type(reported) is int and reported >= 0 and current_batch:
            self.peak_rss = max(self.peak_rss, reported)
        rss = record.get('rss')
        if (type(rss) is int and rss >= 0
                and current_batch):
            self.rss = rss    # the recycle rule's input, from this batch only
        body = record.get('body_seconds')
        # The range alone refuses NaN and infinity, and compares an integer
        # beyond float range exactly where math.isfinite would raise on it.
        if type(body) in (int, float) and 0 <= body <= 1e9 and current_batch:
            self.body_seconds = float(body)
        peak = record.get('ledger_peak')
        if type(peak) is int and 0 <= peak < 1 << 62 and current_batch:
            self.ledger_peak = peak
        leaf_route = record.get('leaf_route')
        if (type(leaf_route) is str and len(leaf_route) <= 256
                and current_batch):
            self.leaf_route = leaf_route
        cpu = record.get('worker_cpu_seconds')
        if (type(cpu) in (int, float) and 0 <= cpu < 1 << 62
                and current_batch):
            self.worker_cpu_seconds = float(cpu)
        phases = record.get('phase_seconds')
        if (current_batch and type(phases) is dict and phases.keys() == _PHASES
                and all(type(spent) in (int, float) and 0 <= spent <= 1e9 for spent in phases.values())):
            self.phase_seconds = {name: float(phases[name]) for name in _SORTED_PHASES}
        if current_batch:
            self.piece_us = record.get('piece_us')
        counted = record.get('exact_counts')
        # Two shapes only: [] (that module never loaded there) or every named counter. A partial
        # vector is no report, so it cannot pass as coverage.
        if (current_batch and type(counted) is list and (not counted or len(counted) == _exact_count_names())
                and all(type(count) is int and 0 <= count < 1 << 62 for count in counted)):
            self.exact_counts = counted
        self._resource_applied = self._served_batch, identity

    def _discover(self):
        import psutil
        # Identities shown alive in this call: the closing pass does not ask them again.
        shown = set()
        if self.process is not None and self.process.poll() is None:
            try:
                shown.add(self._remember(psutil.Process(self.process.pid)))
            except psutil.NoSuchProcess:
                pass
        covered = set()
        for identity, process in tuple(self._owned.items()):
            if identity in covered:
                continue
            if identity not in shown and not self._alive(identity, process):
                continue
            shown.add(identity)
            try:
                descendants = process.children(recursive=True)
            except psutil.NoSuchProcess:
                continue
            for descendant in descendants:
                try:
                    candidate = descendant.pid, descendant.create_time()
                    # Established ownership survives reparenting; its exact
                    # PID/create-time still has to be live in _remember.
                    # A new identity needs a fresh verified ancestry chain.
                    if candidate not in self._owned and not self._descends_from(descendant, identity):
                        continue
                    remembered = self._remember(descendant)
                    if remembered is not None:
                        # children(recursive=True) already surveyed this
                        # subtree in this round. Orphaned tracked roots that
                        # were absent from that census are surveyed separately.
                        covered.add(remembered)
                        shown.add(remembered)
                except psutil.NoSuchProcess:
                    pass
        # Recovers the trusted one-shot worker when its redirector exited
        # before enumeration. A missing/malformed record is never exit proof.
        self._worker_record()
        return [(identity, process) for identity, process in self._owned.items()
                if identity in shown or self._alive(identity, process)]

    @staticmethod
    def _descends_from(process, identity):
        # parents() constructs the COMPLETE ancestry before a caller can
        # stop at its owned ancestor. On Windows each extra parent asks for
        # another system-wide process snapshot. Walk only the required chain;
        # psutil.parent() retains its PID-reuse and creation-time checks.
        seen = set()
        parent = process.parent()
        while parent is not None:
            candidate = parent.pid, parent.create_time()
            if candidate == identity:
                return True
            if candidate in seen:
                return False
            seen.add(candidate)
            parent = parent.parent()
        return False

    def _worker_known(self):
        return (self._worker_identity is not None or not self._redirected or
                any(identity[0] != self.process.pid for identity in self._owned))

    def _survey(self, process):
        """(live owned processes, whether the whole system was asked for them).

        A system-wide census costs the parent far more than measuring the
        processes it already owns. With an interval, a child whose worker is
        known and whose launcher still runs is surveyed only that often, from
        one read of the system's parent links shared with the other children;
        a process it does not own under one it does is then looked up in full.
        In between, the owned processes are checked and measured every round,
        so the memory guard and the deadline act as promptly as before. A new
        descendant is found at the next survey, and nothing is called finished
        without one.
        """
        if (self.interval is not None and self._surveyed is not None and self._worker_known()
                and process.poll() is None):
            due_at = self._surveyed+self.interval
            if time.monotonic() < due_at:
                return [(identity, owned) for identity, owned in self._owned.items()
                        if self._alive(identity, owned)], False
            self._worker_record()
            read, parents = _parents_since(due_at, self.interval)
            live = [(identity, owned) for identity, owned in self._owned.items() if self._alive(identity, owned)]
            pids = {identity[0] for identity, _ in live}
            if not any(parent in pids and pid not in pids for pid, parent in parents.items()):
                self._surveyed = read
                return live, True
        live = self._discover()
        if self.interval is not None:
            self._surveyed = time.monotonic()
        return live, True

    def run(self, binding_bytes):
        numba_cache_dir, j3_cache_key = self._leaf_cache
        command, env = _worker_launch(
            self.directory, numba_cache_dir=numba_cache_dir, j3_cache_key=j3_cache_key)
        started = time.monotonic()
        launched = time.perf_counter()
        process = self._popen(command, env, subprocess.DEVNULL, subprocess.DEVNULL)
        try:
            while True:
                with self.lock:
                    live, whole = self._measure(process)
                    finished = whole and process.poll() is not None and not live and self._worker_known()
                    if process.poll() is not None and not live and not self._worker_known():
                        raise RuntimeError('optional worker identity unconfirmed after redirector exit')
                if finished:
                    break
                if self.peak_rss > self.rss_limit or time.monotonic()-started > self.deadline:
                    raise RuntimeError('optional child resource guard reached')
                time.sleep(0.05)
            if process.returncode:
                raise RuntimeError('optional exact child declined: '+self._stderr())
            W.load_pose_memo(self.directory/W.pose_memo_added_file)
            return _mapped_read(self.directory/'result.json', MAX_RECEIPT)
        finally:
            self.elapsed = time.perf_counter()-launched
            self.stop()

    def _popen(self, command, env, stdin, stdout):
        with self.lock:
            if self.cancelled:
                raise RuntimeError('optional child cancelled before launch')
            self._launched_at = time.time()
            with (self.directory/'stderr.txt').open('wb') as errors:
                self.process = subprocess.Popen(
                    command,
                    env=env, stdin=stdin, stdout=stdout, stderr=errors,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            return self.process

    def _measure(self, process):
        # One monitoring round, under the lock: (live owned processes, whether surveyed); peak_rss updated.
        import psutil
        live, whole = self._survey(process)
        rss = 0
        for identity, monitor in live:
            try:
                # _survey returned only processes shown alive this round, under this lock.
                rss += monitor.memory_info().rss
            except psutil.NoSuchProcess:
                pass
        self.peak_rss = max(self.peak_rss, rss)
        return live, whole

    def _read_signals(self, stream):
        # Daemon reader of a kept worker's stdout, to its end: a batch path sets that batch's Event; other lines drop.
        with stream:
            for line in stream:
                event = self._signals.get(line.rstrip(b'\r\n').decode('utf8', 'replace'))
                if event is not None:
                    event.set()

    def _stderr(self):
        with (self.directory/'stderr.txt').open('rb') as errors:
            size = errors.seek(0, 2)
            if size > _STDERR_TAIL_BYTES:
                errors.seek(size-_STDERR_TAIL_BYTES)
                # A fragment starting inside a path can evade redaction.
                tail = errors.read(_STDERR_TAIL_BYTES).partition(b'\n')[2]
                return '...\n'+tail.decode('utf8', errors='replace')
            errors.seek(0)
            return errors.read(size).decode('utf8', errors='replace')

    def serve(self, path, binding_bytes):
        """A kept worker's next batch: its result once its done file is seen.

        The launch, if this is the worker's first batch; the folder's line;
        then the one-shot loop's memory and deadline guards, counted for this
        batch. A launcher that has exited, or no live owned process, before
        the done file is a failure. On any exception the worker is stopped.
        """
        path = Path(path)
        self._served_batch = path.name
        self._resource_applied = None    # the figures are cleared below: the next read applies the report afresh
        started, launched = time.monotonic(), time.perf_counter()
        self.peak_rss, self.rss = 0, None
        self.body_seconds = self.ledger_peak = self.leaf_route = self.exact_counts = self.worker_cpu_seconds = None
        self.phase_seconds = self.piece_us = None
        try:
            if self.process is None:
                numba_cache_dir, j3_cache_key = self._leaf_cache
                command, env = _worker_launch(self.directory, numba_cache_dir=numba_cache_dir,
                                              j3_cache_key=j3_cache_key, piece_times=self.piece_times)
                self._popen(command, env, subprocess.PIPE, subprocess.PIPE)
                threading.Thread(target=self._read_signals, args=(self.process.stdout,), daemon=True,
                                 name='atlas-kept-signal').start()
            process = self.process
            key = str(path.absolute())
            signalled = self._signals[key] = threading.Event()
            with self.lock:
                if self.cancelled:
                    raise RuntimeError('optional child cancelled before launch')
                process.stdin.write(key.encode('utf8')+b'\n')
                process.stdin.flush()
            done = path/'done'
            while True:
                with self.lock:
                    live, whole = self._measure(process)
                    # done is stat'ed after the worker's signal or on a survey round, not every round.
                    finished = (signalled.is_set() or whole) and done.exists() and self._worker_known()
                    if not finished and (process.poll() is not None or whole and not live and self._worker_known()):
                        raise RuntimeError('kept worker ended before its batch was done: '+self._stderr())
                if finished:
                    break
                if self.peak_rss > self.rss_limit or time.monotonic()-started > self.deadline:
                    raise RuntimeError('optional child resource guard reached')
                signalled.wait(0.05)
            self._final_record()
            W.load_pose_memo(path/W.pose_memo_added_file)
            return _mapped_read(path/'result.json', MAX_RECEIPT)
        except BaseException:
            self.stop()
            raise
        finally:
            self._signals.pop(str(path.absolute()), None)
            self.elapsed = time.perf_counter()-launched

    def _final_record(self, looks=5, pause=0.01):
        import psutil
        # The worker wrote its report before done. One read can still miss it (a sharing violation while the
        # report was being replaced), so look a few times.
        for look in range(looks):
            with self.lock:
                if self.kept and self.rss is not None:
                    return    # a survey already read this batch's report: every figure of it came from that one read
                self._worker_record()
                if not self.kept or self.rss is not None:
                    return
                if look+1 == looks:
                    # Lost report: measure the verified worker itself, or a healthy one would be recycled.
                    identity = self._worker_verified
                    process = self._owned.get(identity)
                    try:
                        if process is not None:
                            rss = process.memory_info().rss
                            if self._alive(identity, process):    # after the read: a reused PID supplies no figure
                                self.rss = rss
                    except (psutil.Error, OSError):
                        pass    # it is ending: no figure, so it is recycled
                    return
            time.sleep(pause)

    def stop(self):
        begun = time.perf_counter()
        try:
            if self.kept and self.batch is None:
                self._close_input()
            self._halt()
        finally:
            self.stop_seconds += time.perf_counter()-begun

    def _close_input(self):
        # Closing standard input lets an idle kept worker leave its loop.
        with self.lock:
            process = self.process
            if process is None or self.exited or process.stdin is None or process.stdin.closed:
                return
            try:
                process.stdin.close()
                code = process.wait(10)
            except (OSError, subprocess.TimeoutExpired):
                return    # today's terminate and kill follow
            if code:
                self.bad_end = 'kept worker ended with exit %s: %s' % (code, self._stderr())

    def _halt(self):
        import psutil
        # Lock closes queued-launch and monitoring races. Each phase has one
        # ten-second bound for the entire tracked set, not ten seconds per PID.
        with self.lock:
            self.cancelled = True
            process = self.process
            if process is None or self.exited:
                return
            failure = None
            for operation in ('terminate', 'kill'):
                deadline = time.monotonic()+10
                signalled = set()
                root_signalled = False
                while True:
                    try:
                        self._discover()
                    except (psutil.Error, OSError, ValueError, RuntimeError) as error:
                        failure = failure or error
                    live = []
                    for identity, owned in tuple(self._owned.items()):
                        try:
                            if self._alive(identity, owned):
                                live.append((identity, owned))
                        except (psutil.Error, OSError) as error:
                            failure = failure or error
                    # The Popen handle belongs to this launch even if process
                    # discovery failed. Never signal a PID merely from a file.
                    if process.poll() is None and not root_signalled:
                        try:
                            getattr(process, operation)()
                            root_signalled = True
                        except (OSError, psutil.Error) as error:
                            failure = failure or error
                    for identity, owned in live:
                        if identity in signalled or identity[0] == process.pid:
                            continue
                        try:
                            if self._alive(identity, owned):
                                getattr(owned, operation)()
                            signalled.add(identity)
                        except psutil.NoSuchProcess:
                            pass
                        except (psutil.Error, OSError) as error:
                            failure = failure or error
                    if process.poll() is not None and not live:
                        if failure is not None:
                            raise RuntimeError('optional child tree shutdown unconfirmed') from failure
                        if self._worker_known():
                            if process.stdin is not None and not process.stdin.closed:
                                try:
                                    process.stdin.close()
                                except OSError:
                                    pass
                            self.exited = True
                            return
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.05)
            raise RuntimeError('optional child tree shutdown unconfirmed') from failure


def _stop_all_children(children, failure=None):
    # ALL children confirmed stopped before ANY child funding is released. One that
    # cannot be confirmed must not leave the others unsignalled: each stop
    # is attempted, then shutdown failure or cancellation propagates without release.
    unconfirmed, interrupted = failure, None
    if isinstance(failure, (KeyboardInterrupt, SystemExit)):
        unconfirmed, interrupted = None, failure
    for child in children:
        try:
            child.stop()
        except BaseException as error:
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                interrupted = interrupted or error
            else:
                unconfirmed = unconfirmed or error
    if unconfirmed is not None:
        # A real shutdown failure stays failed, even when another child
        # was interrupted. Never turn uncertainty into retry authority.
        if interrupted is not None:
            raise unconfirmed from interrupted
        raise unconfirmed
    if interrupted is not None:
        # Every sibling has been signalled, but no funding is returned.
        # The owner permits only an explicit close to resume this cleanup.
        raise interrupted


class InterfaceParallelSession:
    """Optional ALE session with an explicit source-bound cost predictor.

    expected_seconds(request, execution_identity) returns a current prediction
    or None. Old profiles bound to other code must return None, not be silently
    reused. Context and budget belong to the workflow caller. max_width_m3 must
    be its actual per-stream bound. Unknown work is never forced parallel.

    planner replaces the predictor for automatic selection. It supplies
    lookahead, screen_bytes and screen_units; candidates(jobs) returning the
    positions worth an exact screen after ITS unfunded decision; context()
    for the strict execution context; and choose(screens) returning the
    positions to dispatch and their timeout. plan, outcomes and waits report
    what happened to the caller; none of them is issued state.
    """
    _make_request = staticmethod(_request)

    def __init__(self, *, budget, context, max_width_m3, max_leaves,
                 expected_seconds=None, minimum_seconds=120, child_bytes=128 << 20,
                 predicate_units=1 << 34, timeout_seconds=1800, planner=None):
        self.budget, self.context = budget, context
        self.width, self.leaves = max_width_m3, max_leaves
        self.predict, self.minimum = expected_seconds, minimum_seconds
        self.planner = planner
        self.child_bytes = child_bytes
        self.units = None if budget._predicate_work is None else predicate_units
        self.timeout = timeout_seconds
        self.owner = self.storage = self.pool = self.directory = None
        self._pose_memo_examined = self._pose_memo_path = self._pose_memo_version = None
        self._owner_bytes = 0
        self.jobs = {}
        self.prepared = self.closed = False
        self.stats = dict(scanned=0, cheap=0, started=0, adopted=0, declined=0, peak_child_rss=0)
        self.last_error = None
        self.plan, self.outcomes, self.waits, self._events = {}, [], 0, []
        if not hasattr(self, '_leaf_cache'):
            self._leaf_cache = _select_leaf_cache_once()

    def prepare(self, jobs):
        self.prepared = True
        if self.planner is not None:
            return self._prepare_automatic(jobs)
        if self.predict is None:
            return
        # All request/source/transport bookkeeping is optional and prepaid.
        self.storage = SlotLease.attempt(R, self.budget, PARENT_STORAGE)
        if self.storage is None:
            return
        try:
            identity = self._open_owner()
            if identity is None:
                return
            owner = self.owner
            for index, (support, key, name, pair) in enumerate(jobs):
                with owner.condition:
                    if owner.state != 'ACTIVE' or index >= SCAN_LIMIT or len(self.jobs) >= 2:
                        break
                    self.stats['scanned'] += 1
                    other = pair.get('other_support')
                    if transport(support) is None or other is not None and transport(other) is None:
                        continue
                    request = self._make_request(support, key, name, pair, self.width, self.leaves)
                    cost = self.predict(request, identity)
                    if (type(cost) not in (int, float) or not math.isfinite(cost)
                            or cost < self.minimum):
                        continue
                    if self._cheap(support, other, request):
                        self.stats['cheap'] += 1
                        continue
                    self._dispatch(support, other, request)
            return
        except Exception as error:
            self.last_error = str(error)[:4096]
        # Exception/decoded descendants have left their handling scope before
        # storage is released. A failed shutdown itself is never suppressed.
        self.close()

    def _open_owner(self):
        """Runtime capture, owner lease, registered owner and directory, in order.

        Only after the PARENT_STORAGE lease. Returns the execution identity,
        or None when the owner lease was refused (the session is then closed)
        or the registered owner is no longer ACTIVE (nothing more acquired).
        """
        identity = capture_runtime(self.context)['execution_identity']
        # The caller owns the policy/session handle. Registered revocation
        # metadata remains separately funded until that owner actually
        # dies, including a held shutdown traceback. It is not confused
        # with the much larger temporary input/receipt graph below.
        owner_lease = SlotLease.attempt(R, self.budget, _owner_price)
        if owner_lease is None:
            self.close()
            return None
        try:
            owner = RevocableOwner((self.budget,), self._stop)
            weakref.finalize(owner, owner_lease.close)
            self._owner_bytes = owner_lease.count
        except BaseException:
            owner_lease.close()
            raise
        # The close path must know this owner before registration can succeed
        # or be interrupted. An owner whose entry failed is safe to close.
        self.owner = owner
        owner.__enter__()
        with owner.condition:
            if owner.state != 'ACTIVE':
                return None
            self.directory = tempfile.TemporaryDirectory(prefix='atlas-interfaces-')
            (Path(self.directory.name)/'inputs').mkdir()
            if W._pose_memo:
                memo_path = Path(self.directory.name)/W.pose_memo_file
                with W._pose_lock:
                    state = (W._pose_version, len(W._pose_memo))
                wrote = W.save_pose_memo(memo_path)
                self._pose_memo_examined = state
                if wrote:
                    self._pose_memo_path = memo_path
                    self._pose_memo_version = state[0]
        return identity

    def _prepare_automatic(self, jobs):
        """Planner route: decide from estimates first, fund only a likely plan.

        The planner's own decision uses no lease, context, decode or
        directory, so a serial answer leaves the ledger untouched. A likely
        plan is funded exactly as the predictor route is. Whenever nothing is
        in flight afterwards, every optional admission is returned at once
        and not held to the end of the enclosure.
        """
        planner, plan = self.planner, self.plan
        try:
            scanned = list(islice(jobs, max(0, min(SCAN_LIMIT, planner.lookahead))))
            self.stats['scanned'] = len(scanned)
            wanted = planner.candidates(scanned)
            if wanted:
                self.storage = SlotLease.attempt(R, self.budget, PARENT_STORAGE)
                if self.storage is None:
                    plan['funding'] = 'parent storage refused'
                else:
                    self.context = planner.context()
                    if self._open_owner() is None:
                        plan['funding'] = 'owner lease refused' if self.closed else 'owner revoked'
                    else:
                        self._select(scanned, wanted)
                        if self.jobs:
                            return
        except Exception as error:
            self.last_error = str(error)[:4096]
        # As above: a failed shutdown is never suppressed.
        self.close()

    def _select(self, scanned, wanted):
        planner, plan, owner = self.planner, self.plan, self.owner
        screens, ready = plan.setdefault('screens', {}), {}
        begun = time.perf_counter()
        for index in wanted:
            with owner.condition:
                if owner.state != 'ACTIVE':
                    break
                support, key, name, pair = scanned[index]
                other = pair.get('other_support')
                # The size filters of the predictor route, unchanged: transport() is that predicate.
                if transport(support) is None or other is not None and transport(other) is None:
                    screens[index] = 'oversize'
                    continue
                request = self._make_request(support, key, name, pair, self.width, self.leaves)
                screens[index] = self._screen(support, other, request,
                    scratch_bytes=planner.screen_bytes, scratch_units=planner.screen_units)
                if screens[index] == 'integrator':
                    ready[index] = support, other, request
                else:
                    self.stats['cheap'] += 1
        plan['screen_seconds'] = time.perf_counter()-begun
        selected, timeout = planner.choose(screens)
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('finite positive plan timeout required')
        # Never beyond the ceiling this session was built with.
        self.timeout = plan['timeout_seconds'] = min(self.timeout, timeout)
        for index in [index for index in selected if index in ready][:2]:
            with owner.condition:
                if owner.state != 'ACTIVE':
                    plan['funding'] = 'owner revoked'
                    break
                job = self._dispatch(*ready[index])
                if job is None:
                    # _dispatch declines silently when the worker envelope,
                    # its baseline or its result slot is refused.
                    plan.setdefault('refused', []).append(index)
                    continue
                job['index'] = index
                self._events.append(job['child'].done)
                plan.setdefault('started', []).append(index)

    def _screen(self, support, other, request, *, scratch_bytes, scratch_units):
        """One exact shortcut screen: 'integrator', 'decided' or 'refused'.

        No parent mandatory geometry call. The scratch owner is a private
        root inside already paid bookkeeping. 'decided' means an exact rule
        issued the measure. 'refused' means the scratch budget or a
        validation refused: that proves nothing and the contact stays serial.
        """
        scratch = R.WorkBudget(scratch_bytes, max_predicate_work_units=scratch_units)
        try:
            support, other = as_native(support), as_native(other)
            local = _screen_support(support, scratch)
            neighbour = None if other is None else _screen_support(other, scratch)
            if _call(local, neighbour, request, scratch, screen_only=True) is None:
                return 'integrator'
            return 'decided'
        except (ValueError, TypeError, RuntimeError, OverflowError):
            return 'refused'

    def _cheap(self, support, other, request):
        # Only a completed exact shortcut screen that reaches the integrator
        # selects; malformed/unsupported/refused inputs remain serial.
        return self._screen(support, other, request, scratch_bytes=2 << 20, scratch_units=8192) != 'integrator'

    def _dispatch(self, support, other, request):
        begun = time.perf_counter()    # the parent's seconds for this request, part of its hand-over
        with self.owner.condition:
            if self.owner.state != 'ACTIVE':
                return None
            fit = FitWitness.attempt(R, self.budget, self.child_bytes, self.units)
            if fit is None:
                return None
            baseline = slot = None
            try:
                baseline = SlotLease.attempt(R, self.budget, CHILD_BASELINE)
                # The wire graph has its separate parent allowance. Fund only
                # the scanner's fixed slot here, then its actual received size,
                # not the maximum permitted result for every in-flight job.
                slot = SlotLease.attempt(R, self.budget, raw_capacity(0))
                if baseline is None or slot is None:
                    fit.release()
                    if baseline is not None:
                        baseline.close()
                    if slot is not None:
                        slot.close()
                    return None
                inputs = InputMap(MAX_INPUT, PARENT_STORAGE)
                inputs.add('support', support)
                input_digests = {'support': support.support_id}
                if other is not None:
                    input_digests['other'] = other.support_id
                    if other.support_id != support.support_id:      # its own partner: the one file serves both
                        inputs.add('other', other)
                binding = JobBinding.create(request=request, context=self.context,
                    child_bytes=self.child_bytes, predicate_units=self.units)
                hint = MeasureHint(slot, max_payload=MAX_RESULT, request=request,
                    binding=None, fit=fit, _binding_bytes=binding.encoded)
                path = Path(self.directory.name)/str(len(self.jobs))
                path.mkdir()
                # One physical encoded file per distinct input in this session.
                # Multiple workers map the same read-only pages; each still
                # owns its JSON decoding. No whole-world input copy is made.
                for name, raw in inputs.items():
                    input_path = Path(self.directory.name)/'inputs'/(input_digests[name]+'.json')
                    if not input_path.exists():    # written whole or not at all, by this session's one writer
                        _write_input(input_path, raw, input_path.with_name(input_path.name+'.tmp'))
                with (path/'binding.json').open('xb') as stream:
                    stream.write(binding.encoded)
                child = _Child(path, self.timeout, CHILD_BASELINE+self.child_bytes, leaf_cache=self._leaf_cache)
                dispatch = OwnedDispatch(binding)
                token = hint.request
                if token in self.jobs:
                    raise ValueError('duplicate optional interface request')
                job = dict(fit=fit, baseline=baseline, hint=hint, dispatch=dispatch,
                    child=child, binding=binding, request=request)
                self.jobs[token] = job
                if self.pool is None:
                    self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='atlas-interface')
                dispatch.submit(self.pool, child.run)
                dispatch._future.add_done_callback(lambda _future, event=child.done: event.set())
                self.stats['started'] += 1
                job['dispatch_seconds'] = time.perf_counter()-begun
                return job
            except BaseException:
                # If ownership reached self.jobs, _stop confirms child exit.
                if not any(j['fit'] is fit for j in self.jobs.values()):
                    fit.release()
                    if baseline is not None:
                        baseline.close()
                    if slot is not None:
                        slot.close()
                raise

    def claim(self, request, budget):
        if self.owner is None or self.closed or budget is not self.budget:
            return None
        key = canonical(request)
        owner = self.owner
        while True:
            event = None
            with owner.condition:
                if owner.state != 'ACTIVE':
                    return None
                job = self.jobs.get(key)
                if job is None or job.get('consumed'):
                    return None
                future = job['dispatch']._future
                if future is not None and not future.done():
                    event = job['child'].done
                else:
                    job['consumed'] = True
                    result = self._claim_ready(job, request, budget)
                    if result is not None:
                        return result
                # Waiting retains only the small caller-owned event, not the
                # job/Future/receipt graph that revocation may free meanwhile.
                job = future = None
            if event is None:
                owner.revoke()
                return None
            event.wait(1)
            self.waits += 1
            self._heartbeat()

    def _heartbeat(self):
        # One zero-cost call through _Arena.work on a throwaway root budget.
        # Nothing is charged to the workflow, but return hooks that a private
        # driver keeps on that function (cancellation, RSS and RAM floor) go
        # on firing while this thread only waits. A BaseException raised
        # there propagates; the caller's close() then stops the children.
        try:
            with _Arena(R.WorkBudget(1 << 16, max_predicate_work_units=1)) as arena:
                arena.work(0)
        except Exception:
            pass

    def busy(self):
        """Scheduling hint: is a child started by the planner route still running?"""
        return any(not event.is_set() for event in self._events)

    def _outcome(self, job, adopted):
        # One scheduling observation per job for the caller's report. Jobs
        # met at stop time may be incomplete: every read here is optional.
        if job.get('observed') or len(self.outcomes) >= 2:
            return
        job['observed'] = True
        child = job.get('child')
        self.outcomes.append(dict(index=job.get('index'), adopted=adopted,
            total_seconds=getattr(child, 'elapsed', None),
            body_seconds=getattr(child, 'body_seconds', None),
            peak_rss=getattr(child, 'peak_rss', None), parent_seconds=job.get('handover_seconds')))

    def _claim_ready(self, job, request, budget):
        # owner.condition is held through decoding/validation. Revocation
        # cannot free the storage while this frame owns its large descendants.
        begun = time.perf_counter()
        try:
            dispatch, binding, child = job['dispatch'], job['binding'], job['child']
            raw, digest = dispatch.result(timeout=self.timeout+15)
            if not child.exited:
                raise RuntimeError('worker exit not confirmed before adoption')
            self.stats['peak_child_rss'] = max(self.stats['peak_child_rss'], child.peak_rss)
            job['fit'].complete()
            hint = job['hint']
            if not hint.slot.grow_optional(raw_capacity(len(raw))):
                raise ValueError('actual result-buffer size exceeds optional capacity')
            if not hint.receive_under(self.owner, raw, digest):
                raise ValueError('optional result slot declined')
            result = hint._claim_measure(self.owner, cls=G.DifferentialMeasure, budget=budget,
                request=request, binding=None, fit=job['fit'], _binding_bytes=binding.encoded)
            if result is None:
                raise ValueError('optional result verification declined')
            self.stats['adopted'] += 1
            self._return_job_leases(job)
            # The hand-over: the parent's seconds to send the request and to adopt its result.
            job['handover_seconds'] = job.get('dispatch_seconds', 0.0)+time.perf_counter()-begun
            self._outcome(job, True)
            return result
        except Exception as error:
            # A decline re-raised from the worker's Future is the exception
            # object that Future keeps. Its traceback now holds this frame
            # and, through it, the caller's, the interface body's and the
            # enclosure's, each with its locals: a cycle that would pin the
            # owner lease and those callers' storage until a cyclic
            # collection, while the serial path they return to needs both.
            error.__traceback__ = None
            self.last_error = str(error)[:4096]
            self.stats['declined'] += 1
        self._outcome(job, False)
        return None

    @staticmethod
    def _return_job_leases(job):
        if job['fit'] is not None:
            job['fit'].release()
            job['fit'] = None
        if job['baseline'] is not None:
            job['baseline'].close()
            job['baseline'] = None

    def _stop(self):
        _stop_all_children(job['child'] for job in self.jobs.values())
        if self.pool is not None:
            self.pool.shutdown(wait=True, cancel_futures=True)
            self.pool = None
        while self.jobs:
            key = next(iter(self.jobs))
            job = self.jobs[key]
            job['hint'].close()
            self._return_job_leases(job)
            self.stats['peak_child_rss'] = max(self.stats['peak_child_rss'], job['child'].peak_rss)
            self._outcome(job, False)
            del self.jobs[key]
            job.clear()
        # The caller owns the small session/policy handle. This lease owns the
        # temporary input/receipt/pool graph, which is now gone. Leaving the
        # bulk reservation alive here could itself cause a serial refusal.
        if self.storage is not None:
            self.storage.close()
            self.storage = None

    def close(self):
        if self.closed:
            return
        if self.owner is not None:
            self.owner.__exit__(None, None, None)
            self.owner = None
        self._owner_bytes = 0
        if self.directory is not None:
            if self.planner is None:
                self.directory.cleanup()
            else:
                self._remove_directory()
            self.directory = None
        if self.storage is not None:
            self.storage.close()
            self.storage = None
        self.closed = True

    def _remove_directory(self):
        # Planner route only: an explicit session keeps the close() it had.
        # Something outside this process (a scanner, an indexer, a shell
        # sitting in the folder) can hold a temporary file for a moment.
        # Every child is confirmed stopped and its funding returned before
        # this point, so a directory that cannot be removed is a path-free
        # note for the caller's report, never a failed enclosure.
        directory, failure = self.directory, None
        for attempt in range(5):
            try:
                directory.cleanup()
                return
            except Exception as error:
                code = getattr(error, 'winerror', None) or getattr(error, 'errno', None)
                failure = type(error).__name__ if code is None else '%s %s' % (type(error).__name__, code)
            if attempt < 4:
                time.sleep(0.05)
        # cleanup() stops at the first entry it cannot remove and will not run
        # again by itself: take away everything else that can be removed.
        shutil.rmtree(directory.name, ignore_errors=True)
        if os.path.lexists(directory.name):
            self.plan['cleanup'] = failure


_WallScreenGeometry = namedtuple('_WallScreenGeometry', 'budget layer cell owner motion')


class WallParallelSession(InterfaceParallelSession):
    """Same owned workers and stop/adoption guards for rigid fixed-wall flux.

    Jobs are (support, logical_cell_id, axis, {'end': end}). There is no
    moment, endpoint or solved-native-normal variant on this private route.
    Its parent calls the original wall issuer with the mandatory prefix and
    adopts only the complete result bound to that exact eleven-field request.
    """
    _make_request = staticmethod(_wall_request)

    @staticmethod
    def clear_screen(cache):
        held, cache[0] = cache[0], None
        if held is not None and held[4] is not None:
            held[4].owner.close()

    def _screen(self, support, other, request, *, scratch_bytes, scratch_units, _cache=None, _width=None,
                _carry_out=None):
        """The wall screen on the scratch budget alone: 'integrator', 'decided' or 'refused'.

        The lookahead screens a support's walls one after another. The inherited screen issued the parent's
        native handle for each of them (a reservation on the parent's budget, which can revoke its workers)
        and put each decode into the parent's own decode cache. Here the support's issued bytes are read and
        decoded once, kept in ``_cache`` (one support, its caller's to clear) and in no shared cache; a decode
        the parent already holds is read from it. A support that cannot be screened is kept as refused.
        """
        if other is not None or request.get('kind') != 'component-fixed-voxel-face':
            return InterfaceParallelSession._screen(self, support, other, request,
                scratch_bytes=scratch_bytes, scratch_units=scratch_units)
        try:
            held = None if _cache is None else _cache[0]
            token = support.support_id, scratch_bytes, scratch_units
            if held is not None and (held[0] is not support or held[1] != token):
                WallParallelSession.clear_screen(_cache)
                held = None
            if held is None:
                kept, size = _screen_decode(support, scratch_bytes)
                if size < 0:
                    return 'refused'        # no room to read it now: asked again at its next wall
                held = [support, token, kept, size, None]
                if _cache is not None:
                    _cache[0] = held        # the handle is held with its identity: no other can take its place
            kept, size = held[2:4]
            if kept is None:
                return 'refused'
            prepared = held[4]
            scratch = (R.WorkBudget(scratch_bytes, max_predicate_work_units=scratch_units)
                       if prepared is None else prepared.budget)
            # The admission of the inherited screen's scratch handle.
            with scratch.reserve(8192+size, category='differential-geometry-retained'):
                key = request['logical_cell_id']
                if prepared is None:
                    record, component, layer, cell = G._unpack_support_component(kept, key, scratch)
                    motion = G._load_vec(record['material_angular_velocity_rad_s']), G.W._decode(record['duration_s'])
                    owner = G._WallBoxOwner(scratch, headroom_bytes=scratch.available_bytes//2)
                else:
                    _, layer, cell, owner, motion = prepared
                    record, cells = kept
                    component = cells.get(key)
                try:
                    found = G._enclose_component_wall_resolved(
                        support.support_id, record, component, layer, cell, request['logical_cell_id'],
                        request['axis'], request['end'],
                        max_width_m3=G.W._decode(request['max_width_m3']) if _width is None else _width,
                        max_leaves=request['max_leaves'], budget=scratch, _screen_only=True, _box_owner=owner,
                        _motion=motion, _carry_out=_carry_out)
                    if prepared is None:
                        if _cache is None:
                            owner.close()
                        else:
                            held[4] = _WallScreenGeometry(scratch, layer, cell, owner, motion)
                except BaseException:
                    owner.close() if prepared is None else owner._reset()
                    raise
            return 'integrator' if found is None else 'decided'
        except (ValueError, TypeError, RuntimeError, OverflowError):
            return 'refused'


def _screen_decode(support, scratch_bytes):
    """(decoded record and its cells, encoded size) of a support for the wall screen.

    (None, 0) when the support cannot be screened; (None, -1) when it cannot be read now.
    """
    try:
        kept, compact = None, type(support) is CompactSupport
        size = support.encoded_size if compact else len(support._json)
        # Before any byte is read: what the scratch admits, and the slot's bound (one support's decode).
        if not 0 < size <= MAX_INPUT or 8192+size > scratch_bytes:
            return None, 0
        if compact:
            _, memory_key = _verified_v2_ref(support._ref, support._resource, support.support_id, size, marked=False)
            if memory_key is not None:
                kept = G._kept_support_by_key(memory_key)       # read only: the parent's own decode
        if kept is None:
            # A fresh decode is kept in the slot: only one whose stated decoded size is within the slot's
            # bound. A handle retained without that size states none, and is not decoded here.
            capacity = support.decoded_capacity
            if capacity is None or capacity > SCREEN_DECODED_MAX:
                return None, 0
            if compact:
                # The store reads a record through workspace on the parent's budget. A screen is optional
                # and must never make that budget revoke a worker: it reads only when the workspace fits
                # without that. Tested, released, then read: a test that held its bytes would count the
                # workspace twice, and nothing reserves in between, because every budget call of a session
                # is made on the parent's thread (its pool and signal threads watch processes and pipes only).
                workspace = max(SCREEN_READ_WORKSPACE, 131072+2*getattr(support._ref._view, '_max_scalar', 0))
                with support._resource.try_reserve(workspace+size, category='differential-wall-screen') as fits:
                    pass
                if not fits:
                    return None, -1
            raw = compact_screen_bytes(support, MAX_INPUT) if compact else support._json
            record, cells = json.loads(raw), {}
            del raw
            for row in record['components']:
                cells.setdefault(row['logical_cell_id'], row)   # the first row of an id, as G._support_kept keeps it
            kept = record, cells
        return kept, size
    except (ValueError, TypeError, RuntimeError, OverflowError):
        return None, 0


class _Served:
    """One batch's child when its worker is kept: the session's per-batch handle.

    run() serves the batch through the worker; served is set once the worker
    has closed the result and created the done file. stop() stops the worker.
    """
    exited = served = False

    def __init__(self, worker, path):
        self.worker, self.path = worker, path
        self.done = threading.Event()
        self.elapsed = self.body_seconds = self.ledger_peak = self.leaf_route = self.exact_counts = self.worker_cpu_seconds = None
        self.phase_seconds = self.piece_us = None
        self.peak_rss, self.stop_seconds = 0, 0.0

    def run(self, binding_bytes):
        worker = self.worker
        try:
            result = worker.serve(self.path, binding_bytes)
            self.served = True
            return result
        finally:
            self.elapsed, self.body_seconds, self.peak_rss = worker.elapsed, worker.body_seconds, worker.peak_rss
            self.ledger_peak = worker.ledger_peak
            self.worker_cpu_seconds, self.phase_seconds = worker.worker_cpu_seconds, worker.phase_seconds
            self.leaf_route, self.exact_counts = worker.leaf_route, worker.exact_counts
            self.piece_us = worker.piece_us

    def stop(self):
        begun = time.perf_counter()
        try:
            self.worker.stop()
        finally:
            self.stop_seconds += time.perf_counter()-begun


_UNSET = object()
BATCH_KINDS = ('volume', 'wall', 'interface')


def _timed_batch(kind, batch_seconds):
    return batch_seconds is not None and kind in BATCH_KINDS


class _SharedPassSession:
    """Lightweight per-pass view over a shared BatchParallelSession."""

    def __init__(self, shared, *, pass_key, kind, width_text, batch_seconds=None):
        self._shared = shared
        self.pass_key = pass_key
        self.kind = kind
        self.width_text = width_text
        self.batch_seconds = batch_seconds
        self._bucket = shared._pass_bucket(pass_key, batch_seconds=batch_seconds)

    @property
    def stats(self):
        return self._bucket['stats']

    @property
    def seconds(self):
        return self._bucket['seconds']

    @property
    def waits(self):
        return self._bucket['waits']

    @property
    def log(self):
        return _tail(self._bucket['rows'])

    @property
    def rows(self):
        return self._bucket['rows']

    @property
    def worker_exact(self):
        return self._bucket['worker_exact']

    @property
    def worker_phases(self):
        return self._bucket['worker_phases']

    @property
    def wait_cpu(self):
        return self._bucket['wait_cpu']

    @property
    def batches(self):
        return self._shared.batches

    @property
    def kept(self):
        return self._shared.kept

    @property
    def keep(self):
        return self._shared.keep

    @property
    def workers(self):
        return self._shared.workers

    @property
    def handbacks(self):
        return self._shared.handbacks

    @property
    def returned(self):
        return self._shared.returned

    @property
    def plan(self):
        return self._shared.plan

    @property
    def owner(self):
        return self._shared.owner

    @property
    def closed(self):
        return self._shared.closed

    @property
    def budget(self):
        return self._shared.budget

    @property
    def context(self):
        return self._shared.context

    @property
    def child_bytes(self):
        return self._shared.child_bytes

    @property
    def units(self):
        return self._shared.units

    @property
    def timeout(self):
        return self._shared.timeout

    @property
    def fraction(self):
        return self._shared.fraction

    @property
    def leaves(self):
        return self._shared.leaves

    @property
    def cause(self):
        return self._shared.cause

    @cause.setter
    def cause(self, value):
        self._shared.cause = value

    @property
    def last_error(self):
        error = self._bucket['last_error']
        if error is not None:
            return error
        return self._shared.last_error if self._shared.cause is not None else None

    @last_error.setter
    def last_error(self, value):
        self._bucket['last_error'] = value
        self._shared.last_error = value

    @property
    def on_wait(self):
        return self._shared._pass_callback(self.pass_key, 'on_wait')

    @on_wait.setter
    def on_wait(self, value):
        self._shared.set_pass_callbacks(self.pass_key, on_wait=value)

    @property
    def on_finish(self):
        return self._shared._pass_callback(self.pass_key, 'on_finish')

    @on_finish.setter
    def on_finish(self, value):
        self._shared.set_pass_callbacks(self.pass_key, on_finish=value)

    def running(self):
        return self._shared.running()

    def done(self, batch):
        return self._shared.done(batch)

    def busy(self):
        return self._shared.busy()

    def active(self):
        return self._shared.active()

    def ended(self):
        return self._shared.ended()

    def check(self):
        return self._shared.check()

    def take_timings(self):
        return self._shared.take_timings(self.pass_key)

    def can_hold_batch(self):
        return self._shared.can_hold_batch(kind=self.kind, batch_seconds=self.batch_seconds)

    def discard_returned(self, token):
        self._shared.discard_returned(token)

    def take_handbacks(self):
        return self._shared.take_handbacks()

    def shippable(self, support, other=None):
        return self._shared.shippable(support, other)

    def member_request(self, support, key, name, pair):
        return self._shared.member_request(support, key, name, pair, kind=self.kind, width_text=self.width_text)

    def admit_workers(self, workers):
        return self._shared.admit_workers(workers)

    def launch(self, jobs, timeout, *, kind=None, width_text=None, batch_seconds=_UNSET, pass_key=None):
        return self._shared.launch(
            jobs, timeout,
            kind=self.kind if kind is None else kind,
            width_text=self.width_text if width_text is None else width_text,
            batch_seconds=self.batch_seconds if batch_seconds is _UNSET else batch_seconds,
            pass_key=self.pass_key if pass_key is None else pass_key)

    def claim(self, request, budget):
        return self._shared.claim(request, budget)

    def retire(self, batch):
        return self._shared.retire(batch)

    def close(self):
        self._shared.retire_pass(self.pass_key)
        self._shared.clear_pass_callbacks(self.pass_key)


class BatchParallelSession(InterfaceParallelSession):
    """Rolling one-shot workers, each answering one bounded batch of exact requests.

    The scheduler that owns this session decides which upcoming requests form
    a batch and when; nothing here estimates or selects. launch() funds one
    worker envelope and baseline for the whole batch and starts it. claim()
    adopts one member at the parent's serial position, after its worker has
    exited and the batch completion was verified against the live request
    list, sources and runtime; the member is then funded and validated as a
    one-job result is. A member the worker did not answer runs the parent's
    unchanged serial body, as every request outside a batch does.

    A worker that fails, a completion that does not verify, a declined
    adoption and a launch that fails after its funding began each revoke the
    whole session: every child is confirmed stopped, then every optional
    admission returns, and nothing further is launched or adopted. retire()
    stops and returns one batch that the parent has passed. ended() names
    which of these it was, or a revocation from outside.

    The session owns its registration before entry can be interrupted. An
    interruption during a child stop still attempts every sibling stop and
    keeps all batch funding; only an explicit close may resume that cleanup.
    A real unconfirmed shutdown remains failed and charged. These safeguards
    do not make the lower-level funding operations interruption-atomic.
    """
    _immediate_reuse = False  # cold root books a worker process with each batch, not with each kept worker
    _reuse_tokens = False     # a subclass whose _bind_jobs makes every request may ship its tokens as they are
    _binding_fields = None    # optional session fields for the selected worker
    _baseline_bytes = CHILD_BASELINE    # one worker process, with whatever a subclass keeps in it between batches
    _reply_bytes = 0          # received answers a subclass has booked until the parent reaches them

    def __init__(self, *, budget, max_width_m3, max_leaves, wall, workers=2, child_bytes=128 << 20,
                 predicate_units=1 << 34, timeout_seconds=1800, budget_fraction=1.0, keep_workers=False,
                 batch_seconds=None, kind=None, forward_installed_leaf_cache=False):
        if kind is None:
            kind = 'wall' if wall else 'interface'
        elif kind not in BATCH_KINDS:
            raise ValueError('batch kind must be volume, wall or interface')
        if not wall and kind == 'interface':
            self._leaf_cache_selected, self._leaf_cache = True, _select_leaf_cache_once()
        elif kind == 'wall' or (forward_installed_leaf_cache and keep_workers and not wall):
            # Walls reuse a configured or installed cache without warming one; a kept worker
            # started for a volume or wall batch also needs it for any later interface batch.
            self._leaf_cache = _installed_leaf_cache()
            self._leaf_cache_selected = self._leaf_cache[0] is not None
        else:
            self._leaf_cache_selected, self._leaf_cache = False, (None, None)
        super().__init__(budget=budget, context=None, max_width_m3=max_width_m3, max_leaves=max_leaves,
                         child_bytes=child_bytes, predicate_units=predicate_units,
                         timeout_seconds=timeout_seconds)
        self.wall, self.kind, self.workers, self.fraction = wall, kind, workers, budget_fraction
        self._width_text = G._qtext(G.W._q(max_width_m3))
        self.batches, self.members, self._facts = [], {}, {}
        self._completed_pool = _CompletedEnvelopePool()    # shared by timed batches
        self._retained_inputs, self._retained_input_bytes, self._input_refs, self._input_seq = {}, 0, {}, 0
        self.batch_seconds, self.handbacks, self.returned = batch_seconds, deque(), set()
        self._returned_pass = {}
        self._received_timings = {}
        # Every finished batch's row for the report (log is its short tail, for the callers that
        # print it). The *_s fields of a row are seconds on the parent's clock since this origin.
        self.rows, self._origin = deque(maxlen=BATCH_ROWS), time.perf_counter()
        # Process CPU of the parent, all its threads, over the same intervals as seconds['waited'].
        self.wait_cpu = 0.0
        # Set by every batch completion, so a claim wait wakes for any worker, not only its own.
        self._any_done = threading.Event()
        # Workers' exact_gmp counters, summed over the finished batches whose report carried them:
        # [batches finished, batches that reported, their sums]. A batch that did not report is
        # missing from the sums, never a zero in them.
        self.worker_exact = [0, 0, []]
        self.worker_phases = {}    # the reporting workers' phase seconds, summed; 'batches' counts those reports
        self.on_wait = self.on_finish = None
        self._pass_callbacks, self._pass_data = {}, {}
        self.cause = None       # why the session revoked itself, if it did
        self.stats.update(jobs=0, results=0, decided=0, refused=0, retired=0, peak_child_ledger=0,
                          leaf_route_fallback=0, leaf_route_missing_adopted=0)
        if batch_seconds is not None:
            self.stats['returned'] = 0
        # Parent seconds spent on the optional route, for the scheduler's own accounting.
        self.seconds = dict(launch=0.0, receive=0.0, adopt=0.0, waited=0.0, recycle=0.0)
        self._refused_launch_seconds = 0.0
        # Kept workers: each holds its own baseline for its life; off is the one-shot path.
        self.keep, self.kept, self._homes = keep_workers, [], 0
        self._retired_pools, self._pool_workers = [], 0
        if keep_workers:
            self.stats['recycled'] = 0

    def prepare(self, jobs):
        raise RuntimeError('a batch session is opened and launched by its scheduler')

    def _pass_bucket(self, pass_key, *, batch_seconds=None):
        bucket = self._pass_data.get(pass_key)
        if bucket is None:
            stats = dict(scanned=0, cheap=0, started=0, adopted=0, declined=0,
                         peak_child_rss=0, jobs=0, results=0, decided=0, refused=0,
                         retired=0, peak_child_ledger=0, leaf_route_fallback=0,
                         leaf_route_missing_adopted=0)
            if self.keep:
                stats['recycled'] = 0
            bucket = self._pass_data[pass_key] = dict(
                stats=stats,
                seconds=dict(launch=0.0, receive=0.0, adopt=0.0, waited=0.0, recycle=0.0),
                waits=0, rows=deque(maxlen=BATCH_ROWS), wait_cpu=0.0, worker_exact=[0, 0, []],
                worker_phases={},
                refused_launch_seconds=0.0, last_error=None)
        if batch_seconds is not None:
            bucket['stats'].setdefault('returned', 0)
        return bucket

    def _record_stat(self, pass_key, name, delta=1):
        self.stats[name] += delta
        if pass_key is not None:
            self._pass_bucket(pass_key)['stats'][name] += delta

    def _record_peak(self, pass_key, name, value):
        if value > self.stats[name]:
            self.stats[name] = value
        if pass_key is not None:
            stats = self._pass_bucket(pass_key)['stats']
            if value > stats[name]:
                stats[name] = value

    def _record_second(self, pass_key, name, delta):
        self.seconds[name] += delta
        if pass_key is not None:
            self._pass_bucket(pass_key)['seconds'][name] += delta

    def _set_pass_error(self, pass_key, text):
        self.last_error = text
        if pass_key is not None:
            self._pass_bucket(pass_key)['last_error'] = text

    def set_pass_callbacks(self, pass_key, *, on_wait=_UNSET, on_finish=_UNSET):
        """Register or update per-pass wait/finish callbacks without affecting other passes."""
        if pass_key is None:
            if on_wait is not _UNSET:
                self.on_wait = on_wait
            if on_finish is not _UNSET:
                self.on_finish = on_finish
            return
        entry = self._pass_callbacks.setdefault(pass_key, {'on_wait': None, 'on_finish': None})
        if on_wait is not _UNSET:
            entry['on_wait'] = on_wait
        if on_finish is not _UNSET:
            entry['on_finish'] = on_finish

    def clear_pass_callbacks(self, pass_key):
        """Remove callbacks registered for ``pass_key``."""
        if pass_key is None:
            self.on_wait = self.on_finish = None
        else:
            self._pass_callbacks.pop(pass_key, None)

    def _pass_callback(self, pass_key, name):
        if pass_key is None:
            return getattr(self, name)
        entry = self._pass_callbacks.get(pass_key)
        return None if entry is None else entry.get(name)

    def pass_view(self, pass_key, *, kind=None, width_text=None, batch_seconds=_UNSET):
        """Lightweight per-pass session view sharing this session's pool and worker budget."""
        kind = self.kind if kind is None else kind
        if kind not in BATCH_KINDS:
            raise ValueError('batch kind must be volume, wall or interface')
        width_text = self._width_text if width_text is None else width_text
        batch_seconds = self._resolve_batch_seconds(kind, batch_seconds)
        return _SharedPassSession(self, pass_key=pass_key, kind=kind,
                                  width_text=width_text, batch_seconds=batch_seconds)

    def _resolve_batch_seconds(self, kind, batch_seconds):
        if batch_seconds is _UNSET:
            return self.batch_seconds if kind == 'interface' else None
        if kind == 'volume' and batch_seconds is not None and type(self) is not BatchParallelSession:
            raise ValueError('timed volume batches require the shared batch session')
        return batch_seconds

    def held_bytes(self):
        """Optional bytes currently held on self.budget by this session."""
        total = 0 if self.storage is None else self.storage.count
        if self.owner is not None:
            total += self._owner_bytes
        total += sum(w.baseline.count for w in self.kept if w.baseline is not None)
        total += sum(batch['baseline'].count for batch in tuple(self.batches) if batch.get('baseline') is not None)
        return total+self._reply_bytes+self._fit_charge_totals()[0]

    def held_units(self):
        """Optional predicate units currently held on self.budget by this session."""
        return self._fit_charge_totals()[1]

    def _fit_charge_totals(self):
        """(bytes, units) of the distinct envelopes the held batches have on self.budget."""
        seen, held_bytes, held_units = set(), 0, 0
        for batch in tuple(self.batches):
            fit = batch.get('fit')
            if fit is not None:
                # An envelope already counted is not asked again: one answer serves every batch sharing it.
                for owner, max_bytes, max_units in fit._live_charge_entries(seen):
                    if id(owner) not in seen:
                        seen.add(id(owner))
                        held_bytes += max_bytes
                        held_units += 0 if max_units is None else max_units
        return held_bytes, held_units

    def _timed_answer_bytes(self):
        """Raw answer bytes the held timed batches retain, with the most each unreceived one may return."""
        total = 0
        for batch in tuple(self.batches):
            if _timed_batch(batch.get('kind'), batch.get('batch_seconds')):
                total += (batch.get('answer_cap', _MAX_BATCH_ANSWERS) if batch.get('answers') is None
                          else batch.get('answer_bytes', 0))
        return total

    def _resize_pool(self, workers):
        busy = any(batch['dispatch']._future is not None and not batch['dispatch']._future.done()
                   for batch in self.batches)
        if self.pool is not None:
            if not busy:
                if workers == 0 or workers != self._pool_workers:
                    self.pool.shutdown(wait=True)
                    self.pool = None
                    self._pool_workers = 0
            elif workers > self._pool_workers:
                self._retired_pools.append(self.pool)
                self.pool = None
                self._pool_workers = 0
        if self._retired_pools and not busy:
            while self._retired_pools:
                self._retired_pools.pop().shutdown(wait=True)

    def admit_workers(self, workers):
        """Apply a new live worker ceiling, immediately retiring surplus idle kept workers."""
        if type(workers) is not int or workers < 0:
            raise ValueError('nonnegative integer worker count required')
        owner = self.owner
        if owner is None or self.closed:
            self.workers = workers
            return 0
        revoke = False
        with owner.condition:
            if owner.state != 'ACTIVE' or self.closed:
                return 0
            self.workers = workers
            if self.keep:
                for idle in [kept for kept in reversed(self.kept) if kept.batch is None]:
                    if len(self.kept) <= workers:
                        break
                    self._end_worker(idle)
                surplus = max(0, len(self.kept)-workers)
                for kept in self.kept:
                    kept._retire = False
                for kept in reversed(self.kept):
                    if not surplus:
                        break
                    if kept.batch is not None:
                        kept._retire = True
                        surplus -= 1
                revoke = self.cause is not None
            self._resize_pool(workers)
        if revoke:
            owner.revoke()
        return len(self.kept)

    def retire_pass(self, pass_key):
        """Retire any unreached batches belonging to ``pass_key`` without closing the session."""
        owner = self.owner
        if owner is None or self.closed:
            return
        for batch in tuple(self.batches):
            if batch.get('pass_key') == pass_key:
                self.retire(batch)
        self._completed_pool.retry_releases()
        with owner.condition:
            for token in [key for key, owner_key in self._returned_pass.items() if owner_key == pass_key]:
                self._returned_pass.pop(token, None)
                self.returned.discard(token)
            self._received_timings.pop(pass_key, None)
            if self.handbacks:
                self.handbacks = deque(
                    item for item in self.handbacks if item[0].get('pass_key') != pass_key)

    def _cache_facts(self, key, entry):
        facts = self._facts
        if key not in facts and len(facts) >= _FACTS_LIMIT:
            del facts[next(iter(facts))]
        facts[key] = entry
        return entry

    def _support_header(self, support):
        record = support.record()
        return record['interval_id'], record['start_time_s'], record['end_time_s']

    def _support_facts(self, support):
        """(support id, interval id, start, end, shippable) of one issued support, decoded once."""
        if type(support) is CompactSupport or getattr(support, '_compact_ref', None) is not None:
            return batch_facts(self, support, transport)
        key = id(support)
        held = self._facts.get(key)
        if held is not None and held[0] is support:
            return held[1]
        facts = (support.support_id, *self._support_header(support), transport(support) is not None)
        return self._cache_facts(key, (support, facts))[1]

    def shippable(self, support, other=None):
        """Whether these supports fit the optional transport; never an error."""
        return self._support_facts(support)[4] and (other is None or self._support_facts(other)[4])

    def member_request(self, support, key, name, pair, *, kind=None, width_text=None):
        """The request the issuer itself builds for this job, dispatched strictly on explicit ``kind``."""
        if kind is None:
            kind = self.kind
        if width_text is None:
            width_text = self._width_text
        identity, interval, start, end, _ = self._support_facts(support)
        if kind == 'volume':
            if pair:
                raise ValueError('a volume job takes an empty selector')
            if name not in ('start', 'end'):
                raise ValueError('a volume endpoint must be start or end')
            from atlas_tectonics.integration.geometry.component_volume_parallel import request_for
            time_s = start if name == 'start' else end
            if width_text == self._width_text:
                return request_for(support, key, name, time_s, self.width, self.leaves, _width_text=width_text)
            return request_for(support, key, name, time_s, G.W._decode(width_text), self.leaves)
        if kind == 'wall':
            return dict(schema=G.MEASURE_SCHEMA, kind=WALL_KIND, support_id=identity, interval_id=interval,
                logical_cell_id=key, axis=name, end=pair['end'], start_time_s=start, end_time_s=end,
                max_width_m3=width_text, max_leaves=self.leaves)
        if kind == 'interface':
            other = pair.get('other_support')
            return G.interface_request(identity, interval, start, end, key, name,
                None if other is None else self._support_facts(other)[0],
                pair.get('other_logical_cell_id'), width_text, self.leaves)
        raise ValueError('unsupported batch kind: %r' % (kind,))

    def open(self, context):
        """Parent storage, the strict context, the owner and the directory, in the other routes' order.

        context() is called only after the storage lease. False means nothing
        is held and the session is closed; plan['funding'] says what refused.
        An interrupt in here closes the session before it goes on: the caller
        may not know this session yet.
        """
        self.prepared = True
        try:
            self.storage = SlotLease.attempt(R, self.budget, PARENT_STORAGE)
            if self.storage is None:
                self.plan['funding'] = 'parent storage refused'
            else:
                self.context = context()
                if self._open_owner() is not None:
                    return True
                self.plan['funding'] = 'owner lease refused' if self.closed else 'owner revoked'
        except Exception as error:
            self.last_error = str(error)[:4096]
        except BaseException:
            self.close()
            raise
        # As for the other routes: a failed shutdown is never suppressed.
        self.close()
        return False

    def running(self):
        return sum(not batch['child'].done.is_set()
                   or (self.keep and not self._immediate_reuse and getattr(batch['child'], 'worker', None) is not None
                       and batch['child'].worker.batch is batch)
                   for batch in self.batches)

    def done(self, batch):
        """Scheduling hint: has this batch's worker returned, well or badly?"""
        return batch['child'].done.is_set()

    def busy(self):
        """Scheduling hint: is a batch worker still running?"""
        # Newest first: the batches held longest are the finished ones.
        return any(not batch['child'].done.is_set() for batch in reversed(self.batches))

    def active(self):
        return self.owner is not None and not self.closed and self.owner.state == 'ACTIVE'

    def ended(self):
        """(reason, detail) for a session that is no longer active: its own failure, or a revocation."""
        return self.cause or 'session revoked', self.last_error

    def check(self):
        """Whether the session is active and no finished worker has failed; a failure revokes it now.

        Without this a failed worker would be noticed only when the parent
        reaches one of its members, and further batches could be started
        meanwhile. Nothing is consumed: the completion of a worker that
        finished well is still verified at its first claim. Receiving a timed
        interface hand-back or a kept endpoint or wall batch here frees its
        worker. The initial session reuses its workers at the claim.
        """
        owner = self.owner
        if not self.active():
            return False
        failed = False
        with owner.condition:
            for batch in self.batches:
                if batch['failed']:
                    failed = True
                    break
                if batch['answers'] is not None:
                    continue
                future = batch['dispatch']._future
                if future is not None and future.done():
                    error = future.exception()
                    if error is not None:
                        # As _claim_ready: the Future's exception must not pin frames.
                        error.__traceback__ = None
                        self._set_pass_error(batch.get('pass_key'), str(error)[:4096])
                        batch['failed'] = failed = True
                    elif (_timed_batch(batch['kind'], batch['batch_seconds'])
                          or self.keep and not self._immediate_reuse and batch['kind'] in ('volume', 'wall')):
                        # A completed hand-back frees its worker before any fresh selection, and so does a
                        # completed endpoint or wall batch of a kept worker: until received, that worker counts as
                        # running and takes no batch while the parent works towards the claim.
                        self._receive(batch)
                        failed = failed or batch['failed']
                    if failed:
                        break
        if failed:
            self.cause = self.cause or 'worker failure'
            owner.revoke()
        return self.active()

    def take_timings(self, pass_key=None):
        return self._received_timings.pop(pass_key, ())

    def discard_returned(self, token):
        self.returned.discard(token)
        self._returned_pass.pop(token, None)

    def _next_booking_need(self):
        fit_bytes = self._fit_charge_totals()[0]
        if self.keep and not self._immediate_reuse:
            worker = next((kept for kept in self.kept if kept.batch is None), None)
            held = PARENT_STORAGE+fit_bytes+self._reply_bytes+self._baseline_bytes*len(self.kept)
            return worker, held, self.child_bytes+(0 if worker is not None else self._baseline_bytes)
        held = PARENT_STORAGE+fit_bytes+self._reply_bytes+sum(
            batch['baseline'].count for batch in tuple(self.batches) if batch.get('baseline') is not None)
        return None, held, self.child_bytes+self._baseline_bytes

    def can_hold_batch(self, *, kind=None, batch_seconds=_UNSET, ceiling=None):
        """The scheduler's forecast of the funding and answer checks that _start makes under the owner lock.

        ``ceiling``: the most bytes this session may then have booked, where a caller sets one.
        """
        if self.owner is None or self.closed or self.budget is None or self.owner.state != 'ACTIVE':
            return False
        worker, held, need = self._next_booking_need()
        if ceiling is not None and held+need > ceiling:
            return False
        if self.keep and not self._immediate_reuse and worker is None and len(self.kept) >= self.workers:
            return False
        kind = self.kind if kind is None else kind
        batch_seconds = self._resolve_batch_seconds(kind, batch_seconds)
        if (type(self) is BatchParallelSession and _timed_batch(kind, batch_seconds)
                and self._timed_answer_bytes()+_MAX_BATCH_ANSWERS > PARENT_STORAGE):
            return False
        ledger = self.budget._predicate_work
        units = None if ledger is None else ledger.available_bytes
        return (held+need <= self.fraction*(self.budget.available_bytes+held)
                and (units is None or self.units is None or units >= self.units))

    def take_handbacks(self):
        """Verified cuts for the scheduler, consumed on the parent thread outside the owner lock."""
        cuts = list(self.handbacks)
        self.handbacks.clear()
        return cuts

    def launch(self, jobs, timeout, *, kind=None, width_text=None, batch_seconds=_UNSET, pass_key=None):
        """Fund and start one worker for (support, key, name, pair) jobs; the batch, or None.

        None starts nothing: no free worker, an inactive owner, a refused
        envelope or baseline (counted in stats['refused']), or jobs that
        cannot be shipped or repeat a live request (last_error says which).
        A failure after funding began revokes the session.
        """
        if kind is None:
            kind = self.kind
        elif kind not in BATCH_KINDS:
            raise ValueError('batch kind must be volume, wall or interface')
        if width_text is None:
            width_text = self._width_text
        batch_seconds = self._resolve_batch_seconds(kind, batch_seconds)
        if pass_key is not None:
            self._pass_bucket(pass_key, batch_seconds=batch_seconds)
        owner = self.owner
        if owner is None or self.closed or not jobs:
            return None
        begun = time.perf_counter()
        launched = None
        try:
            with owner.condition:
                running = self.running()
                if owner.state != 'ACTIVE' or running >= self.workers:
                    return None
                free = self.workers-running    # before this batch takes one
                try:
                    requests, tokens, inputs = self._bind_jobs(jobs, kind=kind, width_text=width_text)
                except ValueError as error:
                    # Nothing is held yet: these jobs simply stay with the parent.
                    self._set_pass_error(pass_key, str(error)[:4096])
                    return None
                launched = self._start(requests, tokens, inputs, timeout,
                                       kind=kind, width_text=width_text,
                                       batch_seconds=batch_seconds, pass_key=pass_key)
                if launched is not None:
                    launched.update(eligible_s=begun-self._origin, free_workers_at_eligible=free)
                return launched
        except Exception as error:
            error.__traceback__ = None
            self._set_pass_error(pass_key, str(error)[:4096])
        finally:
            elapsed = time.perf_counter()-begun
            self._record_second(pass_key, 'launch', elapsed)
            if pass_key is None:
                if launched is not None:
                    launched['launch_seconds'] = elapsed+self._refused_launch_seconds
                    self._refused_launch_seconds = 0.0
                else:
                    self._refused_launch_seconds += elapsed
            else:
                bucket = self._pass_bucket(pass_key)
                if launched is not None:
                    launched['launch_seconds'] = elapsed+bucket['refused_launch_seconds']
                    bucket['refused_launch_seconds'] = 0.0
                else:
                    bucket['refused_launch_seconds'] += elapsed
        self.cause = self.cause or 'launch failure'
        owner.revoke()
        return None

    def _bind_jobs(self, jobs, *, kind=None, width_text=None):
        requests, inputs, size = [], InputMap(MAX_INPUT, PARENT_STORAGE), 0
        custom = type(self).member_request is not BatchParallelSession.member_request
        for support, key, name, pair in jobs:
            other = pair.get('other_support')
            if not self.shippable(support, other):
                raise ValueError('a batch support exceeds the optional transport envelope')
            if custom and not getattr(self, '_accepts_kind', False):
                requests.append(self.member_request(support, key, name, pair))
            else:
                requests.append(self.member_request(support, key, name, pair, kind=kind, width_text=width_text))
            for item in (support, other):
                if item is None:
                    continue
                identity = self._support_facts(item)[0]
                if identity in inputs:
                    continue
                if type(item) is CompactSupport and size+item.encoded_size > MAX_BATCH_INPUT:
                    # Refused before its exact copy is made or charged.
                    raise ValueError('batch exceeds the optional transport envelope')
                if type(item) is CompactSupport and identity in self._retained_inputs:
                    # Its file is in this session's inputs already: no second copy unless that file has gone.
                    inputs.defer(identity, item)
                    size += item.encoded_size
                    continue
                inputs.add(identity, item)
                size += len(inputs[identity])
        if size > MAX_BATCH_INPUT or not 1 <= len(requests) <= BATCH_LIMIT:
            raise ValueError('batch exceeds the optional transport envelope')
        tokens = [canonical(request) for request in requests]
        return requests, tokens, inputs

    def _publish_inputs(self, inputs):
        inputs_dir = Path(self.directory.name)/'inputs'
        for identity, raw in inputs.items():
            if identity in self._retained_inputs:
                continue
            if raw is None:      # a compact support named without a copy, whose file has since gone
                raw = inputs.take(identity)
            target = inputs_dir/(identity+'.json')
            self._input_seq += 1
            tmp = inputs_dir/('%s.json.tmp.%d' % (identity, self._input_seq))
            _write_input(target, raw, tmp)
            self._retained_inputs[identity] = len(raw)
            self._retained_input_bytes += len(raw)

    def _trim_inputs(self):
        # Bound unreferenced session/inputs/ files + map against PARENT_STORAGE (64 MiB).
        if self._retained_input_bytes <= PARENT_STORAGE or self.directory is None:
            return
        inputs_dir = Path(self.directory.name)/'inputs'
        for identity in tuple(self._retained_inputs):
            if self._retained_input_bytes <= PARENT_STORAGE:
                break
            if identity in self._input_refs:
                continue
            self._retained_input_bytes -= self._retained_inputs.pop(identity)
            (inputs_dir/(identity+'.json')).unlink(missing_ok=True)

    def _sync_pose_memo(self, batch_path, requests, worker=None):
        if not W._pose_memo or requests[0].get('schema') in ('atlas.private.pressure-wall.r1', PARTITION_SCHEMA, SUPPORT_CELLS_SCHEMA):
            return None
        with W._pose_lock:
            state = (W._pose_version, len(W._pose_memo))
        if state != self._pose_memo_examined:
            memo_file = Path(self.directory.name)/W.pose_memo_file
            wrote = W.save_pose_memo(memo_file)
            self._pose_memo_examined = state
            if wrote:
                self._pose_memo_path = memo_file
                self._pose_memo_version = state[0]
        if self._pose_memo_path is None or (worker is not None and worker._pose_memo_version == self._pose_memo_version):
            return None
        target = batch_path/W.pose_memo_file
        try:
            os.link(self._pose_memo_path, target)
        except OSError:
            shutil.copyfile(self._pose_memo_path, target)
        return self._pose_memo_version

    def _start(self, requests, tokens, inputs, timeout, *, kind=None, width_text=None,
               batch_seconds=None, pass_key=None):
        begun = time.perf_counter()
        if kind is None:
            kind = self.kind
        if width_text is None:
            width_text = self._width_text
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('finite positive batch timeout required')
        timeout = min(self.timeout, timeout)    # never beyond the ceiling this session was built with
        worker = None
        if self.keep and not self._immediate_reuse:
            for idle in tuple(self.kept):
                if idle.batch is None and idle.process is not None and idle.process.poll() is not None:
                    # A redirector's exit alone proves nothing about its worker tree.
                    with idle.lock:
                        idle._surveyed = None
                        live, whole = idle._measure(idle.process)
                        dead = whole and not live and idle._worker_known()
                    if dead:
                        self._recycle_worker(idle, pass_key)
        worker, held, need = self._next_booking_need()
        if self.keep and not self._immediate_reuse and worker is None and len(self.kept) >= self.workers:
            return None
        if held+need > self.fraction*(self.budget.available_bytes+held):
            self._record_stat(pass_key, 'refused')
            return None
        # Only this concrete producer establishes the fixed moving-interface shape.
        # Volume/initial/pressure subclasses and walls retain the raw validating factory and their own envelopes.
        timed = type(self) is BatchParallelSession and _timed_batch(kind, batch_seconds)
        interface = timed and kind == 'interface'
        if timed and self._timed_answer_bytes()+_MAX_BATCH_ANSWERS > PARENT_STORAGE:
            # Under the owner lock: finished timed batches hold one envelope between them, so the raw
            # answers they retain are bounded here and not by their number.
            self._record_stat(pass_key, 'refused')
            return None
        fit = FitWitness.attempt(R, self.budget, self.child_bytes, self.units,
                                 pool=self._completed_pool if timed else None)
        if fit is None:
            self._record_stat(pass_key, 'refused')
            return None
        baseline = batch = handed = None
        try:
            if worker is None:
                baseline = SlotLease.attempt(R, self.budget, self._baseline_bytes)
                if baseline is None:
                    fit.release()
                    self._record_stat(pass_key, 'refused')
                    return None
            if timed:
                self.stats.setdefault('returned', 0)
            factory = BatchBinding._create_owned if interface else BatchBinding._create_validated
            reuse_tokens = self._reuse_tokens or (type(self)._bind_jobs is BatchParallelSession._bind_jobs
                                                  and type(self)._adopt is BatchParallelSession._adopt)
            binding = factory(requests=requests, _tokens=tokens if reuse_tokens else None,
                context=self.context, child_bytes=self.child_bytes, predicate_units=self.units,
                batch_seconds=batch_seconds if timed else None,
                **({} if self._binding_fields is None else self._binding_fields(worker)))
            path = Path(self.directory.name)/('batch-%d' % self.stats['started'])
            path.mkdir(parents=True)
            # One encoded copy per distinct input in this session; each child still verifies every digest.
            self._publish_inputs(inputs)
            with (path/'binding.json').open('xb') as stream:
                stream.write(binding.encoded)
            if kind == 'interface' and not self._leaf_cache_selected:
                self._leaf_cache_selected = True
                self._leaf_cache = _select_leaf_cache_once()
            elif kind == 'wall' and not self._leaf_cache_selected:
                self._leaf_cache = _installed_leaf_cache()
                self._leaf_cache_selected = self._leaf_cache[0] is not None
            if not self.keep:
                child = _Child(path, timeout, self._baseline_bytes+self.child_bytes, interval=SURVEY, leaf_cache=self._leaf_cache)
            else:
                if self._immediate_reuse:
                    worker, handed = self._worker_for_successor()
                if worker is None:
                    home = Path(self.directory.name)/('worker-%d' % self._homes)
                    home.mkdir()
                    with (home/'kept').open('xb'):
                        pass
                    worker = _Child(home, timeout, self._baseline_bytes+self.child_bytes, interval=SURVEY, kept=True, leaf_cache=self._leaf_cache)
                    worker.slot = self._homes
                    if not self._immediate_reuse:
                        worker.baseline, baseline = baseline, None
                    self._homes += 1
                    self.kept.append(worker)
                worker.deadline = timeout
                child = _Served(worker, path)
            memo_version = self._sync_pose_memo(path, requests, worker)
            digest = hashlib.sha256(binding.encoded).hexdigest()
            batch = dict(index=self.stats['started'], fit=fit, baseline=baseline, child=child,
                dispatch=OwnedBatchDispatch(binding), inputs=inputs, input_ids=tuple(inputs),
                requests=requests, tokens=tokens,
                binding=binding, digest=digest, member_prefix=b'{"batch":"' + digest.encode('ascii') + b'","index":',
                path=str(path),
                timeout=timeout, kind=kind, width_text=width_text,
                batch_seconds=batch_seconds if timed else None, pass_key=pass_key,
                answers=None, left=len(requests), failed=False, results=0, decided=0,
                answer_bytes=0,
                answer_cap=max(0, (MAX_RECEIPT-2*len(binding.encoded)-65536)//2) if timed else 0,
                adopted=0, declined=0, avoided_seconds=0.0, avoided_estimates=None,
                # waited seconds, first wait, parent CPU while waiting, worker's return: all a waiter
                # or the pool's thread may hold of this batch.
                clock=[0.0, None, 0.0, None], worker_id=getattr(worker, 'slot', None),
                adopt_seconds=0.0, launch_seconds=0.0)
            if self.pool is None:
                pool_workers = max(1, self.workers)
                self.pool = ThreadPoolExecutor(max_workers=pool_workers, thread_name_prefix='atlas-batch')
                self._pool_workers = pool_workers
            # From here the stop path owns the batch: it confirms the child before any release.
            if worker is not None:
                worker.batch = batch
                if memo_version is not None:
                    worker._pose_memo_version = memo_version
            self.batches.append(batch)
            if handed is not None:
                # The batch just registered books the worker process now; a launch that fails earlier leaves this.
                handed['baseline'].close()
            for identity in batch['input_ids']:
                self._input_refs[identity] = self._input_refs.get(identity, 0)+1
            self._trim_inputs()
            for index, token in enumerate(tokens):
                self.members[token] = batch, index
            batch['dispatch_s'] = time.perf_counter()-self._origin
            def timed_run(binding_bytes, run=child.run, clock=batch['clock'], origin=self._origin):
                try:
                    return run(binding_bytes)
                finally:
                    clock[3] = time.perf_counter()-origin

            batch['dispatch'].submit(self.pool, timed_run)
            batch['dispatch']._future.add_done_callback(
                lambda _future, event=child.done, any_done=self._any_done: (event.set(), any_done.set()))
        except BaseException:
            if batch is None or not any(held is batch for held in self.batches):
                fit.release()
                if baseline is not None:
                    baseline.close()
                self._trim_inputs()
            raise
        self._record_stat(pass_key, 'started')
        self._record_stat(pass_key, 'jobs', len(requests))
        batch['start_seconds'] = time.perf_counter()-begun    # Part B parent mark
        return batch

    def claim(self, request, budget):
        if self.owner is None or self.closed or budget is not self.budget:
            return None
        key = canonical(request)
        owner = self.owner
        result, failed, clock = None, False, None
        while True:
            returned_head, wait_pass = False, None
            with owner.condition:
                if owner.state != 'ACTIVE':
                    return None
                member = self.members.get(key)
                if member is None:
                    if key not in self.returned:
                        return None
                    self.returned.discard(key)
                    wait_pass = self._returned_pass.pop(key, wait_pass)
                    returned_head, event = True, None
                else:
                    batch, index = member
                    wait_pass = batch.get('pass_key')
                    future = batch['dispatch']._future
                    if batch['failed'] or future is None or future.done():
                        if not _timed_batch(batch['kind'], batch['batch_seconds']):
                            # Preserve the shared disabled route: the current decided member
                            # belongs to _member, not _receive's discount of other decisions.
                            del self.members[key]
                            result, failed = self._member(batch, index, request, budget)
                        else:
                            if batch['answers'] is None and not batch['failed']:
                                self._receive(batch)
                            if batch['failed']:
                                result, failed = self._member(batch, index, request, budget)
                            elif key in self.members:
                                del self.members[key]
                                result, failed = self._member(batch, index, request, budget)
                                self.returned.discard(key)
                                self._returned_pass.pop(key, None)
                            else:
                                if key in self.returned:
                                    self.returned.discard(key)
                                    wait_pass = self._returned_pass.pop(key, wait_pass)
                                    returned_head = True
                        event = None
                    else:
                        # Waiting retains only the small event and counter, not the batch graph
                        # that a revocation may free meanwhile.
                        event, clock = batch['child'].done, batch['clock']
                batch = future = member = None
            if failed:
                # Failed custody wins over any returned marker from an earlier dispatch.
                owner.revoke()
                return result
            if returned_head:
                # Absorb the returned frontier head at self.position and let the rolling
                # scheduler immediately overlap workers on the remaining > self.position suffix.
                on_wait = self._pass_callback(wait_pass, 'on_wait')
                if on_wait is not None:
                    on_wait()
                return None
            if event is None:
                return result
            begun, cpu = time.perf_counter(), time.process_time()
            if clock[1] is None:
                clock[1] = begun-self._origin
            self._any_done.wait(1)
            self.waits += 1
            waited, cpu = time.perf_counter()-begun, time.process_time()-cpu
            clock[0] += waited
            clock[2] += cpu
            self._record_second(wait_pass, 'waited', waited)
            self.wait_cpu += cpu
            if wait_pass is not None:
                bucket = self._pass_bucket(wait_pass)
                bucket['waits'] += 1
                bucket['wait_cpu'] += cpu
            self._heartbeat()
            # Cleared before on_wait()'s scan, so a completion after it still wakes the next wait.
            self._any_done.clear()
            on_wait = self._pass_callback(wait_pass, 'on_wait')
            if on_wait is not None:
                # The scheduler may start further batches while this thread only waits.
                on_wait()

    def _worker_for_successor(self):
        """(free worker or None, the finished batch received for it or None).

        The successor already holds its full one-shot booking and its binding is ready. The finished
        batch comes back even when its worker was recycled: the successor's booking replaces its own.
        """
        for worker in self.kept:
            previous = worker.batch
            if previous is not None and self.done(previous):
                ready = self._receive(previous, redispatch=True)
                if previous['failed']:
                    raise RuntimeError(self.last_error or 'worker handback failed')
                return ready, previous
        return None, None

    def _member(self, batch, index, request, budget):
        """One member at its serial position: (funded measure or None, whether to revoke)."""
        pass_key = batch.get('pass_key')
        if batch['answers'] is None and not batch['failed']:
            self._receive(batch)
        if batch['failed']:
            self._record_stat(pass_key, 'declined')
            batch['declined'] += 1
            return None, True
        answer, batch['answers'][index] = batch['answers'][index], None
        batch['left'] -= 1
        result, failed = None, False
        if type(answer) is bytes:
            batch['answer_bytes'] = max(0, batch.get('answer_bytes', 0)-len(answer))
            adopt_begun = time.perf_counter()
            try:
                if type(batch['dispatch']) is OwnedBatchDispatch and type(self)._adopt is BatchParallelSession._adopt:
                    try:
                        result = self._adopt(batch, index, request, budget, answer, receipt_request=batch['tokens'][index])
                    finally:
                        batch['requests'][index] = None
                else:
                    result = self._adopt(batch, index, request, budget, answer)
            finally:
                batch['adopt_seconds'] += time.perf_counter()-adopt_begun
            failed = result is None
            if result is not None and batch['avoided_estimates'] is not None:
                batch['avoided_seconds'] += batch['avoided_estimates'][index]
        elif answer == 'declined':
            self._record_stat(pass_key, 'declined')
            batch['declined'] += 1
        if not batch['left'] and not failed:
            self._finish(batch)
        return result, failed

    def _hold_answers(self, batch, size):
        """Book the answers about to be published; raising refuses them and revokes the session."""

    def _receive(self, batch, *, redispatch=False):
        # owner.condition is held through decoding and validation, as for one job.
        begun = time.perf_counter()
        # When the parent came to collect: the worker itself returned at returned_s, or earlier.
        batch.setdefault('observed_completion_s', begun-self._origin)
        pass_key = batch.get('pass_key')
        interface = type(self) is BatchParallelSession and batch['kind'] == 'interface' and batch['batch_seconds'] is not None
        ready = None
        try:
            child = batch['child']
            dispatch = batch['dispatch']
            receiver = dispatch.result
            if interface:
                receiver = dispatch._interface_result
            elif type(dispatch) is OwnedBatchDispatch and type(self)._adopt is BatchParallelSession._adopt:
                receiver = dispatch._measure_result
            args = (batch['tokens'], batch['digest']) if interface else ()
            answers = receiver(*args, timeout=batch['timeout']+15, requests=batch['requests'],
                batch_seconds=batch['batch_seconds'])
            if not (child.exited or child.served):
                raise RuntimeError('worker exit not confirmed before adoption')
            if self.keep:
                # Stop/recycle must succeed before accepting answers or exposing a suffix.
                ready = self._release(child.worker, redispatch=redispatch)
                if self._immediate_reuse and self.cause is not None:
                    raise RuntimeError(self.last_error or self.cause)
            self._record_peak(pass_key, 'peak_child_rss', child.peak_rss)
            batch['fit'].complete()
            # The child process is gone, or a kept worker has finished with this batch and keeps
            # a funded baseline. On a redispatch _start returns the old booking once the successor is registered.
            if batch['baseline'] is not None and not redispatch:
                batch['baseline'].close()
            cut = None
            for index, answer in enumerate(answers):
                if type(answer) is tuple:
                    # Reuse the spent request slot for interface facts or the worker's digest.
                    batch['requests'][index] = answer if interface else answer[1]
                    answer = answers[index] = answer[0]
                if type(answer) is bytes:
                    batch['results'] += 1
                elif answer == 'decided':
                    batch['decided'] += 1
                    if self.members.get(batch['tokens'][index], (None,))[0] is batch:
                        # The parent's own exact prefix issues this member and never claims it.
                        # The member being claimed right now is counted off by its claim instead.
                        del self.members[batch['tokens'][index]]
                        batch['left'] -= 1
                elif answer == 'returned':
                    if cut is None:
                        cut = index
                    token = batch['tokens'][index]
                    if self.members.get(token, (None,))[0] is batch:
                        del self.members[token]
                        batch['left'] -= 1
                        self.returned.add(token)
                        if pass_key is not None:
                            self._returned_pass[token] = pass_key
            if cut is not None:
                batch['returned'] = len(answers)-cut
                self._record_stat(pass_key, 'returned', batch['returned'])
            snapshot = batch.pop('schedule', None)
            if cut is not None:
                held, rows = snapshot
                held['pass_key'] = pass_key
                self.handbacks.append((held, rows[cut-1][1], rows[cut:]))
            self._record_stat(pass_key, 'results', batch['results'])
            self._record_stat(pass_key, 'decided', batch['decided'])
            if interface or type(dispatch) is OwnedBatchDispatch and type(self)._adopt is BatchParallelSession._adopt:
                dispatch._consumed = batch['requests']
            # The tally first: an unlocked reader that finds the answers finds their size with them.
            size = sum(len(answer) for answer in answers if type(answer) is bytes)
            self._hold_answers(batch, size)
            batch['answer_bytes'] = size
            batch['answers'] = answers
            # result() consumed this Future once. Its raw receipt need not outlive acceptance.
            batch['dispatch']._future = None
        except Exception as error:
            # As _claim_ready: the Future's exception must not pin these frames.
            error.__traceback__ = None
            self._set_pass_error(pass_key, str(error)[:4096])
            batch['failed'] = True
            if interface:
                batch['requests'] = None
            self.cause = self.cause or 'worker failure'
        finally:
            batch['receive_seconds'] = time.perf_counter()-begun    # Part B parent mark
            self._record_second(pass_key, 'receive', batch['receive_seconds'])
        if batch['batch_seconds'] is not None and not batch['failed'] and snapshot is not None:
            timing = dict(index=batch['index'], body_seconds=child.body_seconds, total_seconds=child.elapsed,
                          peak_rss=child.peak_rss, start_seconds=batch.get('start_seconds'),
                          receive_seconds=batch['receive_seconds'], returned=batch.get('returned', 0))
            self._received_timings.setdefault(pass_key, []).append(timing)
        if not batch['failed'] and not batch['left']:
            self._finish(batch)
        return ready

    def _adopt(self, batch, index, request, budget, answer, *, receipt_request=None):
        begun = time.perf_counter()
        pass_key = batch.get('pass_key')
        hint = None
        try:
            # Funded at its own serial position, then exactly the one-job receive and claim.
            slot = SlotLease.attempt(R, self.budget, raw_capacity(len(answer)))
            if slot is None:
                raise ValueError('optional result slot refused')
            try:
                member_bytes = None
                if receipt_request is not None:
                    # _start issued the SHA-256 hex string, and the membership table supplied the integer index.
                    member = (index, batch['digest'])
                    member_bytes = (batch['member_prefix'] + str(index).encode('ascii')
                                    + b',"schema":"private.parallel-batch-member.v1"}')
                else:
                    member = dict(schema='private.parallel-batch-member.v1', batch=batch['digest'], index=index)
                hint = MeasureHint(slot, max_payload=MAX_RESULT, request=request, binding=member, fit=batch['fit'],
                    _request_bytes=receipt_request, _binding_bytes=member_bytes)
            except BaseException:
                slot.close()
                raise
            dispatch = batch['dispatch'] if receipt_request is not None else None
            # The hint checks this candidate digest against actual dispatch custody
            # under the live fit. An independently supplied payload uses its own hash.
            entry = batch['requests'][index] if type(dispatch) is OwnedBatchDispatch else None
            if type(entry) is tuple:
                digest = entry[2] if len(entry) == 5 else entry[1]
            elif type(entry) is str:
                digest = entry
            elif receipt_request is None and type(batch['requests'][index]) is str:
                digest = batch['requests'][index]
            else:
                digest = hashlib.sha256(answer).hexdigest()
            if not hint.receive_under(self.owner, answer, digest):
                raise ValueError('optional result slot declined')
            if receipt_request is None:
                result = hint.claim_measure(self.owner, cls=G.DifferentialMeasure, budget=budget,
                    request=request, binding=member, fit=batch['fit'])
            else:
                result = hint._claim_measure(self.owner, cls=G.DifferentialMeasure, budget=budget,
                    request=request, binding=member, fit=batch['fit'],
                    receipt_request=receipt_request, receipt_dispatch=dispatch, _binding_bytes=member_bytes)
            if result is None:
                raise ValueError('optional result verification declined')
            self._record_stat(pass_key, 'adopted')
            batch['adopted'] += 1
            return result
        except Exception as error:
            error.__traceback__ = None
            self._set_pass_error(pass_key, str(error)[:4096])
            self.cause = self.cause or 'adoption declined'
            self._record_stat(pass_key, 'declined')
            batch['declined'] += 1
            return None
        finally:
            if hint is not None:
                hint.close()    # returns the slot unless the measure took it over
            self._record_second(pass_key, 'adopt', time.perf_counter()-begun)

    def _finish(self, batch):
        """Return everything a batch still holds; its child is already confirmed stopped.

        The envelope and baseline go back before the batch is forgotten, so an
        interrupt in between leaves it to the close that follows. Both returns
        may be repeated.
        """
        pass_key = batch.get('pass_key')
        dispatch = batch['dispatch']
        if type(dispatch) is OwnedBatchDispatch and dispatch._consumed is batch['requests']:
            dispatch._consumed = True
            batch['requests'] = None
        batch['fit'].release()
        if batch['baseline'] is not None:    # never a kept worker's baseline
            batch['baseline'].close()
        batch['answer_bytes'] = 0
        self.batches = [held for held in self.batches if held is not batch]
        for token in batch['tokens']:
            if self.members.get(token, (None,))[0] is batch:
                del self.members[token]
        child = batch['child']
        self._record_peak(pass_key, 'peak_child_rss', child.peak_rss)
        self._record_peak(pass_key, 'peak_child_ledger', child.ledger_peak or 0)
        self._record_stat(pass_key, 'retired')
        overhead_seconds = (batch.get('launch_seconds') or 0.0)+(batch.get('receive_seconds') or 0.0)+batch['adopt_seconds']
        leaf_route = getattr(child, 'leaf_route', None)
        row = dict(index=batch['index'], jobs=len(batch['tokens']), results=batch['results'],
            decided=batch['decided'], adopted=batch['adopted'], declined=batch['declined'],
            failed=batch['failed'], total_seconds=child.elapsed, body_seconds=child.body_seconds,
            worker_cpu_seconds=getattr(child, 'worker_cpu_seconds', None),
            peak_rss=child.peak_rss, ledger_peak=child.ledger_peak, waited_seconds=batch['clock'][0],
            worker_id=batch['worker_id'], eligible_s=batch.get('eligible_s'),
            free_workers_at_eligible=batch.get('free_workers_at_eligible'), dispatch_s=batch.get('dispatch_s'),
            returned_s=batch['clock'][3], observed_completion_s=batch.get('observed_completion_s'),
            first_wait_s=batch['clock'][1], waited_cpu_seconds=batch['clock'][2],
            start_seconds=batch.get('start_seconds'),
            receive_seconds=batch.get('receive_seconds'), stop_seconds=child.stop_seconds,
            avoided_seconds=batch['avoided_seconds'], overhead_seconds=overhead_seconds,
            **({'returned': batch['returned']} if 'returned' in batch else {}),
            **({'leaf_route': leaf_route} if leaf_route is not None else {}))
        if leaf_route is not None and leaf_route.startswith('unavailable:'):
            self._record_stat(pass_key, 'leaf_route_fallback')
        if batch['kind'] == 'interface' and batch['adopted'] and (
                leaf_route is None or leaf_route.startswith('unavailable:')):
            self._record_stat(pass_key, 'leaf_route_missing_adopted', batch['adopted'])
        counted = getattr(child, 'exact_counts', None)
        bucket = None if pass_key is None else self._pass_data[pass_key]
        total = self.worker_exact if bucket is None else bucket['worker_exact']
        total[0] += 1
        if counted is not None:
            total[1] += 1
            total[2].extend([0]*(len(counted)-len(total[2])))
            for at, count in enumerate(counted):
                total[2][at] += count
        phases = getattr(child, 'phase_seconds', None)
        if phases is not None:
            spent = self.worker_phases if bucket is None else bucket['worker_phases']
            for name, seconds in (*phases.items(), ('batches', 1)):
                spent[name] = spent.get(name, 0)+seconds
        self.rows.append(row)
        if bucket is not None:
            bucket['rows'].append(row)
        log, piece_us = batch.pop('log', None), getattr(child, 'piece_us', None)
        if log is not None and piece_us is not None:
            log('batch times', batch['index'], piece_us)
        # A queued cut already owns its one-way suffix snapshot. An unreceived batch
        # instead discards its still-owned snapshot only after confirmed termination.
        batch.pop('schedule', None)
        worker = getattr(child, 'worker', None)
        if worker is not None and worker.batch is batch:
            worker.batch = None
        if dispatch is not None:
            dispatch._future = None
        batch['dispatch'] = batch['binding'] = None
        batch['answers'] = batch['inputs'] = batch['requests'] = batch['tokens'] = batch['avoided_estimates'] = None
        for identity in batch.pop('input_ids', ()):
            left = self._input_refs.get(identity, 0)-1
            if left > 0:
                self._input_refs[identity] = left
            else:
                self._input_refs.pop(identity, None)
        self._trim_inputs()
        shutil.rmtree(batch['path'], ignore_errors=True)
        on_finish = self._pass_callback(pass_key, 'on_finish')
        if on_finish is not None:
            on_finish(row)

    def retire(self, batch):
        """Stop and return one batch the parent has passed; an unconfirmed stop propagates."""
        owner = self.owner
        if owner is None or self.closed:
            return
        failed = False
        with owner.condition:
            if owner.state == 'ACTIVE' and any(held is batch for held in self.batches):
                if batch['failed']:
                    failed = True
                else:
                    if not self.keep:
                        batch['child'].stop()
                    elif batch['answers'] is None:
                        future = batch['dispatch']._future
                        if not self._immediate_reuse and future is not None and future.done():
                            self._receive(batch)
                            failed = batch['failed']
                            if not failed and not batch['left']:
                                return  # _receive finished the batch.
                        else:
                            self._end_worker(batch['child'].worker)
                    if not failed:
                        self._finish(batch)
        if failed:
            owner.revoke()

    def _release(self, worker, *, redispatch=False):
        """After a received batch: the worker is idle again, or ended above its baseline (design 4.4).

        A worker being recycled keeps its batch and its place in kept until its stop is confirmed (V-4):
        if stop() raises, no batch is handed to it and _stop tries it again.
        """
        exit_code = worker.process.poll() if redispatch else None
        if exit_code:
            raise RuntimeError('kept worker ended with exit %s: %s' % (exit_code, worker._stderr()))
        if getattr(worker, '_retire', False) or len(self.kept) > self.workers:
            self._end_worker(worker)
        elif (worker.rss is None or worker.rss > RECYCLE_RSS_BYTES
              or exit_code is not None):
            pass_key = worker.batch.get('pass_key') if worker.batch is not None else None
            self._recycle_worker(worker, pass_key)
        else:
            worker.batch = None
            if self._immediate_reuse and not redispatch:
                self._end_worker(worker)
            else:
                return worker
        return None

    @property
    def log(self):
        return _tail(self.rows)

    def _recycle_worker(self, worker, pass_key):
        self._record_stat(pass_key, 'recycled')
        start = time.perf_counter()
        try:
            self._end_worker(worker)
        finally:
            self._record_second(pass_key, 'recycle', time.perf_counter()-start)

    def _end_worker(self, worker):
        batch = worker.batch
        (worker if batch is None else batch['child']).stop()
        if worker.batch is batch:
            worker.batch = None
        # Its stop is confirmed: only now is its baseline returned.
        self.kept = [kept for kept in self.kept if kept is not worker]
        if worker.baseline is not None:
            worker.baseline.close()
        self._ended(worker)

    def _ended(self, worker):
        if worker.bad_end is not None:
            self.cause = self.cause or 'worker failure'
            self.last_error = worker.bad_end[:4096]

    def _stop_children(self, failure=None):
        _stop_all_children(((worker if worker.batch is None else worker.batch['child'] for worker in self.kept)
                            if self.keep else (batch['child'] for batch in self.batches)), failure)

    def _stop(self):
        self._stop_children()
        if self.pool is not None:
            self.pool.shutdown(wait=True, cancel_futures=True)
            self.pool = None
            self._pool_workers = 0
        while self._retired_pools:
            self._retired_pools.pop().shutdown(wait=True, cancel_futures=True)
        for batch in tuple(self.batches):
            self._finish(batch)
        self._completed_pool.retry_releases()
        for worker in self.kept:
            if worker.baseline is not None:
                worker.baseline.close()
            self._ended(worker)
        self.kept = []
        self.members.clear()
        self.returned.clear()
        self._returned_pass.clear()
        self._received_timings.clear()
        self.handbacks.clear()
        if self.storage is not None:
            self.storage.close()
            self.storage = None

    def close(self):
        if self.closed:
            return
        if self.owner is not None:
            self.owner.__exit__(None, None, None)
            self.owner = None
        self._owner_bytes = 0
        if self.directory is not None:
            self._remove_directory()
            self.directory = None
        if self.storage is not None:
            self.storage.close()
            self.storage = None
        # The decode cache names issued supports: a closed session keeps none alive.
        self._facts.clear()
        self._retained_inputs.clear()
        self._retained_input_bytes = 0
        self._input_refs.clear()
        self._pose_memo_examined = self._pose_memo_path = self._pose_memo_version = None
        self._pass_callbacks.clear()
        self.on_wait = self.on_finish = None
        self.closed = True

from atlas_tectonics._private.integration.geometry.partition_routing_patch import (CompactSupport, compact_transport, support_header,
    compact_screen_bytes, _verified_v2_ref,
    as_native, batch_facts, InputMap)
