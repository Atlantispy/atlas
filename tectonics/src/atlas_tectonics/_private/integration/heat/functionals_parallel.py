"""The reconstruction of faces on worker processes: the same rows, sooner.

A face's row is a pure function of the observation points, the face's own
geometry entry and polygon, the boundary power faces that land in its shell,
the conductivity and the precision ladder. Nothing computed for one face is
read by another. ``reconstruct_faces`` hands the faces of one reconstruction
call to worker processes, one face at a time, and returns what the serial loop
of the functionals kernel builds: rows and census in the order of the faces
given, each completed row put through the kernel's unchanged retention in the
calling process and entered on the call's workspace.

A worker is a child interpreter that runs this file with the caller's
interpreter options. Before it imports any runtime module it puts the caller's
runtime clone first on its import path; it imports the caller's functionals kernel
by name and calls that kernel's own unchanged ``_face``. It is sent, once, every
observation point, the geometry entry and the polygon of every boundary power
face, the conductivity, the ladder and the caller's settings; a face's own
geometry entry and polygon come with the face. It never holds the decoded
mesh. Of a face record it is given the three fields the polygon moment reads
(``MOMENT_FIELDS``); the kernel reads nothing else of it.

The same runtime. Before a worker computes anything it compares with the
caller's: the interpreter (version, executable, flags, -X and -W options) and
the selected exact backend; and it checks that the runtime package
came from the caller's clone, again after a face that loaded
another module. A worker that differs is not used.

The same settings. A worker is given the caller's Decimal context, its limit
for converting integers to text and its recursion limit before it computes,
says what it is then set to, and is not used unless that is what the caller is
set to. The ambient MPFR context is not sent: the kernel's interval arithmetic
enters explicit contexts of its own.

Memory. A worker's ledger is a budget of its own for each face, with a ceiling
that never refuses: the calculated reservations of a face are a record there.
What the worker really holds is charged to the caller's ledger by the process
meter, from before it is started until after it has ended. For each collected
face the caller's ledger is also shown, and at once given back, the peak of the
worker's ledger for that face together with the polygon moments kept from
earlier faces, so that the meter's record of what the earlier rule would have
held includes the face. A worker validates a boundary polygon once, then keeps
its moment and drops its record, so it does not grow with the faces it has
seen. This module is used only while a forward call is metered: ``workers`` is
zero otherwise, and the serial loop runs.

When a worker cannot be used (it reports an exception for a face, ends, stops
answering, sends something unreadable, is not ready in time, or differs from
the caller), every worker is ended and released. If the problem was with a
face a worker held, that face is computed in the calling process first, by the
same calls as the kernel's serial loop: a genuine failure is then raised from
real frames on the caller's ledger. If that face succeeds here, the faces not
yet collected go to fresh workers, once; after a second problem, or when the
problem was not with a face, or too few faces are left, they are computed in
the calling process. ``fell_back`` is called for each problem, and
``report()`` keeps every call that had one, with the reason. A problem after
workers were started is also kept as an event, with each worker's exit code
and, for one that failed or was ended, the end of what it wrote to stderr.
With ``ATLAS_HEAT_WORKERS_STRICT=1`` in the environment (``strict``), the
workers' own problem is raised instead of being computed here; a face's
genuine failure is still raised from the caller's frames. A call with fewer
than ``MIN_FACES`` faces to reconstruct, or made under a setting of fewer than
two workers, runs here by design and is not a problem. Any other call that
cannot start two workers is one (see ``workers``): it is not metered, its meter
follows named categories only or has failed, or the ledger affords fewer than
two. It is kept as an event with that cause and ``fell_back(None)`` is called;
with ``strict`` it raises there, before any face is computed. A ledger that
affords two or more workers, but fewer than are set, is not a problem.

A worker that holds a face and has used no processor time for ``STALL_LOOKS``
looks in a row, ``STALL_LOOK_SECONDS`` apart (about a minute), has stopped
answering. One that computes is waited for, however long its face takes.

On cancellation, or any other exception in the calling process, every worker
is ended by its own process handles, waited for and released through the meter
before the exception continues. While workers compute, the calling thread only
waits: it calls the cancel callback and the meter on every pass of its loop,
at least twenty times a second, and never blocks on a pipe. ``completed`` is
called once for each face collected from a worker; a face computed in the
calling process returns from the kernel's ``_face`` there, as before.

What this does NOT guarantee:

- Equal bookkeeping. Rows are equal object for object by value, and census
  entries are equal except their wall-clock ``seconds``. The ledger's timeline
  and peaks differ: faces arrive out of order, and a rebuilt exact number
  reports its own allocated limbs, not the capacity of the worker's.
- Equal object sharing. A collected row holds its own copies of its keys and
  owners, where a row of the serial loop shares them with the prepared
  geometry. Retention counts shared objects once for each use, so the
  reservation covers both. Polygon moments stay in the workers.
- A reservation before a message is read. The bytes of an arriving message
  exist before the calling thread sees them; at most one message a worker is
  outstanding. The meter's margin covers them, as it covers the shared inputs
  while they are being written to the workers.
- That every process below the caller is on the meter. Where the interpreter
  is started through a launcher, the meter reads the interpreter; the launcher
  and the console host the system adds (about 2 MB a worker together) are left
  to the meter's margin. A guard that sums every process below the caller sees
  all three.
- That the caller's loaded modules equal their files. The comparison is of
  files on disk as each process finds them, not of code objects, and a file
  that changes between two readings of it is not noticed. Packages outside
  the candidate folder and the runtime clone (numpy, scipy, psutil and the
  like) are those of the same interpreter and environment and are not
  compared, except the exact backend's native files.
- That nothing ran in a worker before it selected the clone. It refuses a
  runtime module already loaded then, but code that a startup hook of the
  interpreter runs (sitecustomize, usercustomize, a line of a .pth file) is not
  otherwise seen: the installed layouts are checked file by file and carry
  none, and a user site folder or PYTHONPATH entry that held one is not noticed.
- Everything a process can be set to. The settings named above are sent;
  the hash seed is not (rows were equal under different seeds wherever they
  were compared), nor is anything else a caller might change in itself.
- Every interpreter option of the caller. A worker is started with the
  options ``subprocess`` derives from the caller's own flags; ``-i`` and any
  ``-X`` option other than faulthandler, tracemalloc, importtime,
  frozen_modules, showrefcount, utf8 and dev (warn_default_encoding or
  int_max_str_digits, say) are not among them. A caller started with one then
  differs from every worker, and every worker is refused. PYTHONDEVMODE in
  the environment (without -E) never gets that far: its debug allocator stops
  the meter, so the call is recorded as not metered and no worker starts.
- That a call with no observer bound admits its workers natively. When neither
  ATLAS_PLAN15_ASSEMBLY_CONTRACT nor ATLAS_PLAN15_ASSEMBLY_CONTRACT_SHA256 is
  named and none is configured, only the Plan15 observer path is skipped: its
  binding and its native process admission (creation time, liveness,
  ancestry, job membership, reuse of a process id). The checks made through
  psutil of each worker's process remain.
- That every call that runs here was meant to. An observed kernel call (one
  given ``observe``) never asks for workers, and a call the kernel does not
  route through ``workers`` is not seen here.
- Which failure is raised when more than one face cannot be reconstructed:
  the one whose problem reached the calling process first, which need not be
  the first in the order of the faces, where the serial loop stops.
- A limit on the time a face may take. A worker is given up only when it has
  ended or has used no processor time for about a minute; one that computes
  without end is waited for, as the serial loop would wait.
- Speed. Workers each compute the moments of the boundary faces they meet, a
  worker takes about two seconds to be ready, and a pass of few faces can cost
  more than it saves; ``MIN_FACES`` is a judgement, not a measured optimum.
  After a problem the faces in hand at the workers are computed again.
- Survival of an abrupt end of the calling process. A worker watches the
  caller and leaves within about a second of its disappearance, and at the
  latest when its pipe closes; nothing stronger is arranged.

No arithmetic, order of rows, support, precision or reservation formula of the
kernel is changed or repeated here, and no physical value is read.
"""
from collections import ChainMap
from contextlib import ExitStack, contextmanager, nullcontext
from copy import deepcopy
import copyreg
from fractions import Fraction
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import pickle
import queue
import struct
import subprocess
import sys
import threading
from time import perf_counter, sleep
import weakref

if __name__ != '__main__':
    # A worker runs this file as its script and selects the runtime clone
    # before any package or private import: see _select.
    from atlas_shared.execution import process_meter as METER
    from atlas_tectonics._private.integration.heat.meter_policy import HEAT as METER_POLICY

SCHEMA = 'atlas.private.heat-functionals-parallel.r1'
MIN_FACES = 16                   # a call with fewer faces to reconstruct stays on the serial loop
PRECOMPUTE_MIN_FACES = 64        # fewer to reconstruct: each worker computes a boundary moment when a face asks
LEDGER_HEADROOM = 1 << 30        # left free on the caller's ledger beside the workers' starting allowances
START_SLACK = 32 << 20           # a worker must be ready this far below the meter's starting allowance
WORKER_LEDGER = 1 << 62          # a worker's own ledger never refuses: its figures are a record
POLL = .05                       # seconds the collecting loop waits for a message
START_SECONDS = 180.             # a worker that is not ready by then is not used
GRACE_SECONDS = 10.              # an idle worker is given this long to leave by itself
END_SECONDS = 30.                # an ended worker must be gone within this
WATCH_SECONDS = 1.               # how often a worker looks for the calling process
STALL_LOOK_SECONDS = 5.          # how often the caller looks at the processor time of a worker that holds a face
STALL_LOOKS = 12                 # looks in a row without any before that worker has stopped answering
RESULT_BYTES = 262144            # fixed part of the reservation for one arriving result
RESULT_SCALE = 4                 # times the message: its bytes, the unpickler's table and slack
FACES_PER_FRAME = 128            # boundary faces in one message of the shared inputs
MOMENT_FIELDS = ('vertices_m', 'centroid_m', 'area_vector_m2')   # all the polygon moment reads of a face record
KEPT_CALLS = 16                  # call records kept for report()
STDERR_TAIL = 4096               # bytes of a worker's stderr kept for the record of a worker that failed
STRICT_VARIABLE = 'ATLAS_HEAT_WORKERS_STRICT'   # '1': a worker problem raises (see strict())
FACES_VARIABLE = 'ATLAS_HEAT_FACES_DIR'         # U-2: the folder of saved faces; the step sets it (see _saved())
FACES_SCHEMA = 'atlas.private.heat-saved-faces.r2'
FACES_CONTRACT = 'atlas.heat-reconstructed-faces-save.v1'     # raised by a change to any saved face's numbers
RECORD = struct.Struct('>QI')   # a saved record: its length after these 8 bytes, its head's length; head, body, sha256

# The ONE mutable object of this module. It is lower-case, not callable and
# never rebound; a driver or tool sets the count through configure().
_state = dict(workers=6, again=None, hold=None, calls=[], fallbacks=[], problems=0, events=[],
              totals=dict(calls=0, faces=0, collected=0, in_caller=0, fallbacks=0, restarts=0, saved_faces=0))


def configure(*, workers=None):
    """Set how many worker processes a metered reconstruction call may use; return the setting."""
    if workers is not None:
        _state['workers'], _state['again'] = workers, None    # a count set here stays as set
    return _state['workers']


@contextmanager
def chosen_again(again):
    """Within this, the first pass that could use workers calls ``again`` once for the count to use from then on.

    A driver that set the count long before its heat stage chooses it here from the machine as it then is. A
    choice not taken when the driver's launch ends is withdrawn with it.
    """
    _state['again'] = again
    try:
        yield
    finally:
        if _state['again'] is again:
            _state['again'] = None


def starting():
    """The setting for a pass that is about to choose its workers: a count awaiting its second choice takes it now."""
    again = _state['again']
    if again is not None:
        _state['again'] = None
        _state['workers'] = again()
    return _state['workers']


def _try_retain(stack, budget, count, category):
    """Attempt optional lifetime reservation on ``budget`` into ``stack``; decline silently on shortfall."""
    reservation = budget.try_reserve(count, category=category)
    if not reservation.__enter__():
        reservation.__exit__(None, None, None)
        return False
    stack.push(reservation)
    return True


def _held_store(budget=None):
    return dict(entries={}, stack=ExitStack(), budget=budget)


def _clear_held(held_moments):
    if held_moments is not None:
        held_moments['entries'].clear()
        held_moments['stack'].close()


@contextmanager
def hold():
    """H4: a pool that served a call normally is kept for the next call inside this hold, then stopped at its end.

    Consecutive reconstructions inside this hold share their geometry, conductivity and budget. A kept pool is reused only
    for the same kernel, worker count, meter and hello, with every worker ready and alive; immutable shared inputs
    and consumed exact moments are cached under optional lifetime reservations for this hold and released at exit.
    """
    if _state['hold'] is not None:
        raise RuntimeError('A heat pool hold is already open')
    stack = ExitStack()
    base_stack = ExitStack()
    held = _state['hold'] = dict(pool=None, key=None, base=None, affinity=None, moments={},
                                stack=stack, base_stack=base_stack)
    try:
        yield
    except BaseException:
        _state['hold'] = None
        held['moments'].clear()
        held['base'] = held['affinity'] = None
        try:
            if held['pool'] is not None:
                held['pool'].stop(0., quiet=True)
        finally:
            try:
                base_stack.close()
            finally:
                stack.close()
        raise
    _state['hold'] = None
    held['moments'].clear()
    held['base'] = held['affinity'] = None
    try:
        if held['pool'] is not None:
            held['pool'].stop(GRACE_SECONDS, quiet=False)
    finally:
        try:
            base_stack.close()
        finally:
            stack.close()


def _kept(meter, kernel, count, call):
    """H4: the kept pool of the open hold if it fits this call, else a new pool. A kept pool leaves the hold."""
    held = _state['hold']
    pool = None if held is None else held['pool']
    if pool is not None:
        kept_base = held['base']
        kept_affinity = held['affinity']
        held['pool'] = held['base'] = held['affinity'] = None
        try:
            if (held['key'] == (kernel, count, meter) and not pool.stopped
                    and all(worker.ready and worker.process.poll() is None for worker in pool.workers)
                    and _hello(kernel, hold=True) == pool.hello):
                pool.renew(call['processes'], base=kept_base, affinity=kept_affinity)
                return pool
        except BaseException:
            pool.stop(0., quiet=True)           # out of the hold and not returned: no worker may outlive this
            raise
        pool.stop(GRACE_SECONDS, quiet=False)
    pool = _Pool(meter)
    pool.rows = call['processes']
    return pool


def strict():
    """Whether a worker problem raises: ``ATLAS_HEAT_WORKERS_STRICT`` is ``1``. Unset or empty is off.

    A problem is a started pass whose workers cannot be used (see the module
    text) or a call that should use workers and cannot start two (see
    ``workers``). Each one is recorded first, in ``report()['worker_events']``
    with every started worker's exit code and the tail of its stderr, and
    ``fell_back`` is called. Then, when off, the faces are computed here as
    before. When on, a face a worker failed on is still computed here first, so
    that its genuine failure is raised as the serial loop raises it; if it
    succeeds, or the problem was not with a face, the call raises instead. Any
    other value refuses.
    """
    value = os.environ.get(STRICT_VARIABLE, '')
    return value == '1'


def report():
    """The setting, the totals of this process, what each of the last calls used, and the calls that had a problem.

    ``calls``, ``fallbacks`` and ``totals`` cover only calls that started
    workers. ``calls`` holds the last ``KEPT_CALLS`` of them in full;
    ``fallbacks`` holds a short record of the first ``KEPT_CALLS`` in which a
    worker could not be used, whatever came after them; ``totals`` counts every
    one. ``worker_problems`` counts the started passes whose workers could not
    be used and the calls that could not start two workers (see ``workers``),
    and ``worker_events`` records the first ``KEPT_CALLS`` of them in full. A
    call that is serial by design (fewer than ``MIN_FACES`` faces, a setting
    below two) appears in none of these.
    """
    return dict(schema=SCHEMA, workers=_state['workers'], minimum_faces=MIN_FACES, totals=dict(_state['totals']),
                calls=[dict(call, processes=[dict(row) for row in call['processes']], release=list(call['release']))
                       for call in _state['calls']],
                fallbacks=[dict(item) for item in _state['fallbacks']],
                worker_problems=_state['problems'], worker_events=[_copy_event(event) for event in _state['events']])


def workers(budget, faces):
    """How many worker processes a reconstruction call may use.

    ``faces`` is the number of selected faces that have to be reconstructed. A
    face with a prescribed power is not counted: it costs one polygon moment,
    and a call of such faces alone is not worth a process.

    Zero means the unchanged serial loop. It is zero unless the call is a
    metered forward call (a meter that follows named categories only, or one
    that has failed and no longer judges the process, is not that), at least
    MIN_FACES faces are to be reconstructed and two or more workers are
    configured; and it is no more than the caller's ledger can take at the
    meter's starting allowance with LEDGER_HEADROOM left over.

    Fewer than MIN_FACES faces, or a setting of fewer than two workers, is
    serial by design. Any other zero is a call that should use workers and
    cannot start two: it is kept as an event with its cause, ``fell_back(None)``
    is called and, with ``strict``, it raises here, before the kernel computes
    any face.
    """
    count, why = _count(budget, faces)
    if why is not None:
        _not_started(faces, why)
    return count


def _count(budget, faces):
    """(workers, why): why names what keeps a call that should use workers from starting two, else None."""
    meter = METER.active(budget, METER_POLICY)
    if type(faces) is not int or faces < MIN_FACES or _state['workers'] < 2:
        return 0, None
    if meter is None:
        return 0, 'the call is not metered'
    if getattr(meter, 'categories', None) is not None:
        return 0, 'its meter follows named categories only'
    if getattr(meter, 'failed', False):
        return 0, 'its meter has failed'
    count = min(_state['workers'], faces, max(0, budget.available_bytes-LEDGER_HEADROOM)//METER.CHILD_START)
    if count < 2:
        return 0, 'the ledger affords %d at the starting allowance (%d bytes available)' % (
            count, budget.available_bytes)
    return count, None


def _limited(count, why, faces):
    """What held a call below the workers set and the faces it has: _count's own reason, the ledger, or None."""
    return why or ('ledger' if 0 < count < min(_state['workers'], faces) else None)


def _not_started(faces, why):
    """A call that should use workers cannot start two: record it, call fell_back(None), raise when strict."""
    on = strict()
    event = dict(call=None, reason='workers not started: '+why, failed_face=None, configured=_state['workers'],
                 workers_started=0, collected=0, strict=on, to_reconstruct=faces, workers=[])
    _state['problems'] += 1
    if len(_state['events']) < KEPT_CALLS:
        _state['events'].append(event)
    fell_back(None)


def completed(index):
    """One face has been collected from a worker. A plain function, so that a driver can watch it."""
    return index


def fell_back(index):
    """A pass's workers have been ended because one could not be used, or a call could not start two.

    ``index`` is the position of the face that worker held, or None: a problem
    not with a face, or a call that should use workers and cannot start two
    (see ``workers``). Called once for each such problem, before the calling
    process computes anything in their place. A plain function, so that a
    driver can watch it.
    """
    return index


# --------------------------------------------------------------------- messages
def _pack(head, body=b''):
    """One message: a pickled head of plain values, then a body the receiver may leave as bytes."""
    first = pickle.dumps(head, protocol=pickle.HIGHEST_PROTOCOL)
    return b''.join((struct.pack('>QI', 4+len(first)+len(body), len(first)), first, body))


def _receive(stream):
    """The next complete message of a pipe, without its length. EOFError when the other side has gone."""
    size = stream.read(8)
    if len(size) != 8:
        raise EOFError('The pipe ended')
    count = struct.unpack('>Q', size)[0]
    data = stream.read(count)
    if len(data) != count:
        raise EOFError('The pipe ended inside a message')
    return data


def _unpack(data):
    """(head, body) of one message. The body is a view of the message and is not unpickled here."""
    count = struct.unpack_from('>I', data)[0]
    return pickle.loads(data[4:4+count]), memoryview(data)[4+count:]


_FRACTION_FROM_COPRIME = Fraction._from_coprime_ints


def _reduce_fraction(value):
    # Reuse one bound classmethod so pickle memoizes it once per frame.
    return (_FRACTION_FROM_COPRIME, (value.numerator, value.denominator))


class _FractionPickler(pickle.Pickler):
    # ChainMap keeps copyreg.dispatch_table live for modules imported later (e.g. gmpy2 in _low_worker).
    dispatch_table = ChainMap({Fraction: _reduce_fraction}, copyreg.dispatch_table)


def _dump(value):
    buffer = io.BytesIO()
    _FractionPickler(buffer, protocol=pickle.HIGHEST_PROTOCOL).dump(value)
    return buffer.getvalue()


# --------------------------------------------------------------------- identity
def _digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


_INDEXED_RUNTIME_HELPERS = frozenset(('compact_contracts', 'compact_restart_store', 'compact_store', 'content_cache', 'continuation_transfer', 'differential_mesh_patch', 'exchange_record_patch', 'exterior_mesh_patch', 'funding_transfer', 'geometry_transfer', 'heat_cold_patch', 'heat_ledger_issuer_patch', 'heat_ledger_tables', 'heat_payload_indexed_patch', 'historical_admission', 'historical_compact_heat', 'interval_catalog', 'interval_store_set', 'live_collar_patch', 'live_composite', 'live_finite_patch', 'live_mesh_patch', 'live_partition_patch', 'live_spatial_patch', 'live_transport_result', 'materialise_endpoint', 'mesh_tables', 'mimetic_patch', 'native_transfer', 'partition_native_patch', 'partition_routing_patch', 'partition_routing_transform', 'partition_store', 'partition_tables', 'partition_v2', 'partition_workflow_patch', 'pressure_indexed_patch', 'record_tables', 'record_views', 'runtime_compatibility', 'segment_store', 'spatial_indexed_patch', 'spatial_record_recipes', 'spatial_records_patch', 'spatial_transfer', 'spatial_validation_patch', 'spatial_workflow_patch', 'support_source', 'workflow_transfer'))


def _ours(name):
    """Whether a module name is a private heat module or part of the runtime package."""
    return (name in _INDEXED_RUNTIME_HELPERS or name.startswith('private_heat_')
            or name.partition('.')[0] in ('atlas_tectonics', 'atlas_shared'))


def _runtime():
    """What a worker must reproduce: the interpreter with its options, and the selected exact backend with its native files."""
    from atlas_tectonics._exact_runtime import BACKEND, selected
    return dict(python=sys.version, executable=sys.executable, flags=tuple(sys.flags),
                options=sorted((str(name), str(value)) for name, value in sys._xoptions.items()),
                warnings=[str(item) for item in sys.warnoptions],
                backend=BACKEND, exact=selected.runtime())


def _settings(context=None):
    """What a face can read of its process besides its inputs, and a process can be set to: as plain values."""
    import decimal
    context = decimal.getcontext() if context is None else context
    return dict(decimal=[context.prec, context.rounding, context.Emin, context.Emax, context.capitals, context.clamp,
                         sorted(signal.__name__ for signal, trapped in context.traps.items() if trapped)],
                integer_digits=sys.get_int_max_str_digits(), recursion=sys.getrecursionlimit())


def _set(context, settings):
    """Give this process the caller's Decimal context, integer-to-text limit and recursion limit."""
    import decimal
    decimal.setcontext(context)
    sys.set_int_max_str_digits(settings['integer_digits'])
    sys.setrecursionlimit(settings['recursion'])


def _clone():
    """The import path entry the runtime package of this process was loaded from."""
    import atlas_tectonics
    return str(Path(atlas_tectonics.__file__).resolve().parent.parent)


# ------------------------------------------------------------ the calling process
def _resolved_moment_face(face):
    if 'vertices_m' in face:
        return face
    from atlas_tectonics._private.integration.heat import heat_payload_indexed_patch as INDEXED_PAYLOAD
    return INDEXED_PAYLOAD.moment_face(face)


def _moment_part(face):
    face = _resolved_moment_face(face)
    return {name: face[name] for name in MOMENT_FIELDS}


def _shared_root():
    """The import path entry atlas_shared was loaded from: the clone itself when installed, its own source folder in a repository."""
    import atlas_shared
    return str(Path(atlas_shared.__file__).resolve().parent.parent)


def _hello(kernel, *, hold=None):
    """The first message to a worker: what it must load and check before anything else."""
    if hold is None:
        hold = _state['hold'] is not None
    return _pack(('hello', dict(schema=SCHEMA, kernel=kernel.__name__, clone=_clone(), shared=_shared_root(),
                                candidate=str(Path(kernel.__file__).resolve().parent),
                                runtime=_runtime(), caller=os.getpid(), hold=bool(hold))))


def _shared_context():
    import decimal
    return decimal.Context(prec=decimal.getcontext().prec, rounding=decimal.ROUND_HALF_EVEN)


def _shared_base(prepared):
    """Immutable shared geometry/boundary snapshot (independent of ladder/settings) for held-session reuse."""
    points, geometry, records = prepared['points'], prepared['geometry'], prepared['face_data']
    neumann = []
    for fid in sorted(prepared['neumann']):
        entry = geometry[fid]
        if entry['centre'] is points.get(('power', fid)) or entry['centre'] == points.get(('power', fid)):
            entry = {name: value for name, value in entry.items() if name != 'centre'}
        neumann.append((fid, entry, _moment_part(records[fid])))
    conductivity = prepared['conductivity']
    return points, (type(conductivity), conductivity), neumann


def _shared_base_bytes(base, kernel):
    """Conservative object-byte bound for a held shared base snapshot."""
    from atlas_shared.exact import counted_blocks as COUNT
    total, pending, seen_ids = 4096, [base], set()
    G = kernel.G
    pad = None if COUNT.supported(G) else COUNT.padding()
    while pending:
        item = pending.pop()
        if item is None or type(item) is bool or type(item) is type:
            continue
        ident = id(item)
        if ident in seen_ids:
            continue
        seen_ids.add(ident)
        total += COUNT.own_bytes(item, G) if pad is None else COUNT.refused_bytes(item, G, pad)
        if type(item) is dict:
            for key, value in item.items():
                pending.append(key)
                pending.append(value)
        elif type(item) in (list, tuple):
            pending.extend(item)
    return total


def _same_shared_base(kept_base, prepared):
    """Check whether ``prepared`` matches an already retained ``kept_base`` without copying."""
    if kept_base is None:
        return False
    points, cond_pair, neumann = kept_base
    conductivity = prepared['conductivity']
    if cond_pair != (type(conductivity), conductivity) or points != prepared['points']:
        return False
    expected = sorted(prepared['neumann'])
    if len(neumann) != len(expected):
        return False
    geometry, records = prepared['geometry'], prepared['face_data']
    for (kept_fid, kept_entry, kept_part), fid in zip(neumann, expected, strict=True):
        if kept_fid != fid or kept_part != _moment_part(records[fid]):
            return False
        entry = geometry[fid]
        if entry['centre'] == points.get(('power', fid)):
            if ('centre' in kept_entry
                    or len(kept_entry) != len(entry) - 1
                    or any(kept_entry.get(k) != v for k, v in entry.items() if k != 'centre')):
                return False
        elif kept_entry != entry:
            return False
    return True


def _stream_shared(hello_data, prepared, ladder):
    yield hello_data
    yield from _shared(prepared, ladder)


def _book_shared(prepared, ladder, budget):
    """The parent's booking of the shared frames it queues; a refusal (MemoryLimitError) stops the call.

    Every worker's outbox takes the same frame objects, so one copy is held at most, until the slowest worker
    has read them: released when every worker is ready. Workers read the frames from their pipes one at a
    time; a mapped section of all of them stacked on each worker's start peak (aiv343 IV2: 407 of 384 MiB).
    """
    size = sum(len(frame) for frame in _shared(prepared, ladder))
    lease = budget.reserve(size, category='parallel-held-shared-stream')
    lease.__enter__()
    return lease


def _reused_moment_owner(value, retained_bytes, *, budget, cancel=None):
    """Preserve per-call WorkBudget charge and lifetime for an exact moment reused from a held session."""
    from atlas_tectonics._private.integration.heat import decimal_sparse_core as P
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    work = R.OwnedWorkspace(budget, retained_bytes, category='heat-retained-polygon-moment', cancelled=cancel)
    work.__enter__()
    return P.OwnedSolve(dict(moment=value), work)


def _acquire_moment(kernel_moment, fid, face, *, budget, cancel=None):
    """Reuse exact polygon moment within an open hold() when funded, else compute via kernel_moment."""
    face = _resolved_moment_face(face)
    held = _state['hold']
    if held is None:
        return kernel_moment.second_moment(face, budget=budget, cancel=cancel)
    cache, stack = held['moments'], held['stack']
    sig = _moment_part(face)
    cached = cache.get(fid)
    if cached is not None and cached[0] == sig:
        _, value, retained_bytes, owner_budget = cached
        charge = 0 if owner_budget is budget else retained_bytes
        return _reused_moment_owner(value, charge, budget=budget, cancel=cancel)
    owned = kernel_moment.second_moment(face, budget=budget, cancel=cancel)
    retained_bytes = owned._workspace.lease.count
    value = owned.value['moment']
    if _try_retain(stack, budget, retained_bytes, 'parallel-held-polygon-moment'):
        cache[fid] = (sig, value, retained_bytes, budget)
        owned.close()
        return _reused_moment_owner(value, 0, budget=budget, cancel=cancel)
    return owned


def _inputs(kernel, prepared, ladder):
    """The messages every worker is sent once, in order.

    The geometry entry of a boundary power face shares its centre with the
    observation point of that face; it is sent without it and the worker joins
    the two again, so the coordinates travel and are held once.
    """
    yield _hello(kernel)
    yield from _shared(prepared, ladder)


def _shared(prepared, ladder):
    """The messages of the shared inputs after ``hello``: the same for every worker of a call."""
    context = _shared_context()
    points, geometry, records = prepared['points'], prepared['geometry'], prepared['face_data']
    yield _pack(('points',), _dump(dict(points=points, conductivity=prepared['conductivity'], ladder=ladder,
                                        context=context, settings=_settings(context))))
    group = {}
    for fid in sorted(prepared['neumann']):
        entry = geometry[fid]
        if entry['centre'] is points.get(('power', fid)):
            entry = {name: value for name, value in entry.items() if name != 'centre'}
        group[fid] = (entry, _moment_part(records[fid]))
        if len(group) == FACES_PER_FRAME:
            yield _pack(('faces',), _dump(group))
            group = {}
    if group:
        yield _pack(('faces',), _dump(group))
    yield _pack(('begin',))


def _task(prepared, index, fid):
    """The message that gives one face to a worker, and the face's own input bytes in it. A boundary power face is
    already with it: its message carries no input (None)."""
    if fid in prepared['neumann']:
        return _pack(('face', index, fid)), None
    given = _face_input(prepared, fid)
    return _pack(('face', index, fid), given), given


def _face_input(prepared, fid):
    """A face's own inputs, its geometry entry and moment part, as a task message carries them."""
    return _dump((prepared['geometry'][fid], _moment_part(prepared['face_data'][fid])))


def _read(stream, slot, results):
    """Move complete messages from one worker's pipe to the queue; None once the pipe has ended."""
    try:
        while True:
            results.put((slot, _receive(stream)))
    except (EOFError, OSError, ValueError):
        pass
    finally:
        results.put((slot, None))


def _write(stream, outbox):
    """Write queued messages to one worker's pipe. None closes it: leave for an idle worker to end."""
    try:
        while True:
            data = outbox.get()
            if data is None:
                break
            stream.write(data)
            stream.flush()
    except (OSError, ValueError):
        pass                      # the worker has gone; its reader says so
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def _drain(stream, tail):
    """Keep the last STDERR_TAIL bytes a worker writes to its stderr, until that pipe ends.

    The pipe is always read, so a worker that writes much never blocks on it.
    """
    try:
        while True:
            data = stream.read1(65536)
            if not data:
                break
            tail += data
            del tail[:-STDERR_TAIL]
    except (OSError, ValueError):
        pass


def _text(tail):
    """A kept stderr tail as text, or None when the worker wrote nothing there."""
    return bytes(tail).decode('utf-8', 'replace') or None


class _Worker:
    """One child interpreter and the three threads that move its messages and keep its stderr."""
    def __init__(self, slot):
        self.slot, self.index, self.ready = slot, None, False
        self.input_digest = None     # sha256 of the input bytes sent with the face at index, when faces are saved
        self.process = None          # what was started: the interpreter, or a launcher in front of it
        self.real = None             # the interpreter itself, once it has said which process it is
        self.native_bound = None     # independent retained actual-interpreter query handle
        self.native_receipt = None
        self.threads = []
        self.tail = bytearray()      # the last STDERR_TAIL bytes of its stderr
        self.outbox = queue.SimpleQueue()
        self.began = perf_counter()
        self.watched, self.still = None, 0   # the face and processor time at the last look; looks without any since
        self.sharding = False        # it is computing its share of the boundary moments and holds no face
        self.admitted, self.earlier = False, []   # H4: admitted once; the rows of earlier calls of a kept pool
        self.row = dict(slot=slot, pid=None, ready_seconds=None, faces=0, busy_seconds=0., compute_seconds=0.,
                        second_moment_calls=0, second_moment_seconds=0., retained_moment_hits=0,
                        moments=0, private_peak_bytes=0, working_set_peak_bytes=0, ended_by_caller=None,
                        exit_code=None, stderr_tail=None)

    def launch(self, command, environment, results):
        self.process = subprocess.Popen(command, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        for target, arguments in ((_read, (self.process.stdout, self.slot, results)),
                                  (_write, (self.process.stdin, self.outbox)),
                                  (_drain, (self.process.stderr, self.tail))):
            thread = threading.Thread(target=target, args=arguments, daemon=True)
            self.threads.append(thread)
            thread.start()

    def end(self, psutil, wait):
        """Preserve the original shutdown and always close the extra read-only handle."""
        try:
            self._end_process(psutil, wait)
        finally:
            _native_close_worker(self, preserve_error=sys.exc_info()[0] is not None)

    def _end_process(self, psutil, wait):
        """Wait ``wait`` seconds for the process to end by itself, then end it by its own handles."""
        process, members = self.process, []
        if process is None:
            return
        if self.real is not None:
            members.append(self.real)
        if process.poll() is None:
            try:
                # Whatever else is below the process that was started: behind a
                # launcher, the interpreter (which may not yet have said who it
                # is) and the console host the system gives them.
                members += [child for child in psutil.Process(process.pid).children(recursive=True)
                            if all(child.pid != known.pid for known in members)]
            except psutil.Error:
                pass
        forced = True
        if wait > 0:
            try:
                process.wait(timeout=wait)
                forced = bool(psutil.wait_procs(members, timeout=min(wait, 2.))[1])
            except subprocess.TimeoutExpired:
                pass
        ended = process.poll() is not None     # it ended by itself, before the caller ended anything
        if forced:
            for member in members:
                if member is self.real and not ended:
                    try:
                        member.wait(timeout=0)     # returns at once only when it has already ended
                        ended = True
                    except psutil.TimeoutExpired:
                        pass                       # still running: the kill below ends it
                    except psutil.Error:
                        ended = True               # already gone
                try:
                    member.kill()
                except psutil.Error:
                    pass                       # it has ended meanwhile
            if process.poll() is None:
                process.kill()
                if self.real is None:
                    # kill() sets an exit code only for a process that had ended by itself meanwhile.
                    ended = process.returncode is not None
            elif self.real is None:
                ended = True                   # nothing killed above was this process: it ended by itself
        process.wait(timeout=END_SECONDS)
        if psutil.wait_procs(members, timeout=END_SECONDS)[1]:
            raise RuntimeError('A worker process could not be ended')
        # An ended process can still be found for a moment, until its last
        # handle is closed. The meter releases a worker only once it is not.
        limit = perf_counter()+END_SECONDS
        while any(member.is_running() for member in members):
            if perf_counter() > limit:
                raise RuntimeError('An ended worker process is still listed')
            sleep(.005)
        for thread in self.threads:
            if thread.ident is not None:
                thread.join(timeout=END_SECONDS)
        for stream in (process.stdin, process.stdout, process.stderr):
            try:
                stream.close()
            except (OSError, ValueError):
                pass
        # Why a worker that failed or had to be ended did so: its own last words, kept on the record.
        for row in (*self.earlier, self.row):
            row.update(ended_by_caller=forced and not ended, exit_code=process.returncode,
                       stderr_tail=_text(self.tail) if forced or process.returncode else None)


class _Pool:
    """The workers of one start and their charge on the meter."""
    def __init__(self, meter):
        import psutil
        self.psutil, self.meter = psutil, meter
        self.results = queue.SimpleQueue()
        self.workers, self.started, self.allowances = [], [], 0
        self.rows = []                         # one record a worker, for the call's report; filled as they are created
        self.stopped = False
        self.kept, self.hello = False, None
        self.kept_base, self.affinity = None, {}

    def renew(self, rows, *, base=None, affinity=None):
        """H4: a kept pool before its next call. Each worker reports on a new row; its admission keys carry over."""
        self.rows, self.kept = rows, True
        self.kept_base = base
        self.affinity = {} if affinity is None else affinity
        for worker in self.workers:
            fresh = dict(worker.row, ready_seconds=None, faces=0, busy_seconds=0., compute_seconds=0., moments=0,
                         second_moment_calls=0, second_moment_seconds=0., retained_moment_hits=0,
                         private_peak_bytes=0, working_set_peak_bytes=0)
            fresh.pop('candidate_heat_route', None)
            worker.earlier.append(worker.row)
            worker.row = fresh
            rows.append(fresh)
            worker.ready, worker.index, worker.sharding, worker.began, worker.watched, worker.still = False, None, False, perf_counter(), None, 0

    def start(self, count, role='worker'):
        """Charge ``count`` workers, then start them. Returns why one could not be started, or None."""
        self.meter.expect_workers(count)
        self.allowances = count
        # One BLAS thread: with the default sixteen, numpy and scipy commit
        # about a gigabyte of memory a process that is never touched.
        environment = dict(os.environ, OPENBLAS_NUM_THREADS='1')
        if not sys.executable:
            return 'this interpreter does not know its own path'
        # The caller's own interpreter options (-B, -s -P on the fresh route, -E or -I, -W and the -X options
        # subprocess passes on), which _select compares: one not passed on refuses every worker. Before _select
        # puts the caller's folder and clone first, a worker imports only the standard library and psutil, so
        # it needs neither its script folder on its path (-P) nor any PYTHON* variable (-E, -I).
        options = subprocess._args_from_interpreter_flags()
        if 'pycache_prefix' in sys._xoptions:
            cache = f'pycache_prefix={sys.pycache_prefix}'
            if cache not in options:
                options.extend(('-X', cache))
        command = [sys.executable, *options, str(Path(__file__).resolve()), role]
        for slot in range(count):
            worker = _Worker(slot)
            self.workers.append(worker)        # known to stop() before anything of it exists
            self.rows.append(worker.row)
            try:
                worker.launch(command, environment, self.results)
            except OSError as error:
                return 'a worker could not be started: %s' % error
        return None

    def admit(self, worker, facts, settings=None, *, allowance=0):
        """A worker says it is ready. Returns why it cannot be used, or None once the meter reads it. ``settings``
        are those sent to a worker that was given the caller's own Decimal context, not the shared one. ``allowance`` is
        the least the meter keeps charging for it."""
        if worker.admitted:
            # H4: a kept worker, ready for another call. Its process, native handle, start allowance and meter
            # entry are those of its first admission; what it has loaded and how it is set are checked again.
            if type(facts) is not dict:
                return 'a worker did not say which process it is'
            import decimal
            expected_context = decimal.Context(prec=decimal.getcontext().prec, rounding=decimal.ROUND_HALF_EVEN)
            if facts.get('settings') != _settings(expected_context):
                return 'a worker is not set as this process is'
            if facts.get('pid') != worker.row['pid']:
                return 'a kept worker named another process'
            worker.ready = True
            worker.row.update(ready_seconds=round(perf_counter()-worker.began, 3),
                              ready_private_bytes=facts.get('private'), ready_working_set_bytes=facts.get('working_set'))
            return None
        if type(facts) is not dict or type(facts.get('pid')) is not int:
            return 'a worker did not say which process it is'
        try:
            real = self.psutil.Process(facts['pid'])
            if facts['pid'] != worker.process.pid and real.ppid() != worker.process.pid:
                return 'a worker named a process that is not its own'
            worker.real = real
            info = real.memory_info()
        except self.psutil.Error:
            # It has ended since it spoke, or was never there: a worker problem, not a failure of the call.
            return 'a worker ended before it could be read'
        if facts.get('settings') != (_settings(_shared_context()) if settings is None else settings):
            return 'a worker is not set as this process is'
        if max(info.private, info.rss) > METER.CHILD_START-START_SLACK:
            return 'a worker was ready above its starting allowance'
        try:
            _native_admit_worker(worker, facts['pid'])
        except Exception as error:
            worker.row['native_binding_error'] = _native_error(error)
            return 'a worker native admission refused: '+str(error)[:400]
        self.started.append(facts['pid'])      # before the meter is told: it registers the process first
        try:
            self.meter.worker_started(facts['pid'], allowance)
        except self.psutil.Error:
            return 'a worker ended before the meter read it'
        self.allowances -= 1
        worker.ready = worker.admitted = True
        worker.row.update(pid=facts['pid'], ready_seconds=round(perf_counter()-worker.began, 3))
        return None

    def stalled(self):
        """The first worker that holds a face and has used no processor time for STALL_LOOKS looks in a row, or None.

        Asked when nothing has arrived, STALL_LOOK_SECONDS apart at least. A
        worker that computes uses processor time without pause; one that is
        suspended, or waits for something that never comes, uses none. The
        count starts again with every face and with any processor time used.
        """
        for worker in self.workers:
            if not worker.ready or (worker.index is None and not worker.sharding):
                continue
            if self.still(worker, (worker.index, worker.sharding)):
                return worker
        return None

    def still(self, worker, work):
        """Whether a ready worker has used no processor time over STALL_LOOKS looks in a row at the same ``work``."""
        try:
            times = worker.real.cpu_times()
        except self.psutil.Error:
            return False                           # it has ended: its reader says so
        now = *work, times.user+times.system
        if now != worker.watched:
            worker.watched, worker.still = now, 0
            return False
        worker.still += 1
        return worker.still >= STALL_LOOKS

    def stop(self, wait, *, quiet):
        """End every worker, wait for it and give its charge back through the meter.

        Every worker is attempted whatever happens to another. With ``quiet``
        nothing is raised: an exception is already on its way. Returns what
        went wrong, as text.
        """
        if self.stopped:
            return []
        self.stopped = True
        self.kept_base = None
        self.affinity.clear()
        failures = []
        for worker in self.workers:
            while True:                   # queued messages go with the worker: their booking is then returned
                try:
                    worker.outbox.get_nowait()
                except queue.Empty:
                    break
            worker.outbox.put(None)
        deadline = perf_counter()+wait
        for worker in self.workers:
            try:
                # With leave to end by itself, each is at least looked at before it is ended.
                worker.end(self.psutil, max(.1, deadline-perf_counter()) if wait else 0.)
            except BaseException as error:
                failures.append(error)
        for pid in self.started:
            try:
                self.meter.worker_stopped(pid)
            except BaseException as error:
                failures.append(error)
        left, self.started, self.allowances = min(self.allowances, self.meter.expected), [], 0
        if left:
            try:
                self.meter.unexpect_workers(left)
            except BaseException as error:
                failures.append(error)
        if failures and not quiet:
            raise failures[0]
        return ['%s: %s' % (type(error).__name__, error) for error in failures]


# ------------------------------------------------- faces saved as they arrive (U-2)
# A face's result is a function of the shared inputs, its own geometry entry and moment part, the files its worker
# loaded, the runtime and the settings. A saved result is taken only where each of those is compared equal: the
# header (rule 1), the file records (rule 2), the face's `input` (rule 3), then _take as for an arrival (rule 4).
# designs/step5-save-as-it-goes-r1.md section 3.
def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def _record(head, body=b''):
    """One saved record: lengths, the head as canonical JSON, the body, and a sha256 over all of them."""
    first = _canonical(head)
    data = b''.join((RECORD.pack(4+len(first)+len(body)+32, len(first)), first, body))
    return data+sha256(data).digest()


def _whole(stream, at, size):
    """(head, body, end) of the record at ``at``, or None when it is cut off or fails its check."""
    stream.seek(at)
    prefix = stream.read(RECORD.size)
    if len(prefix) != RECORD.size:
        return None
    total, first = RECORD.unpack(prefix)
    if not 36+first <= total <= size-at-8:
        return None
    data = prefix+stream.read(total-4)
    if len(data) != 8+total or sha256(memoryview(data)[:-32]).digest() != data[-32:]:
        return None
    try:
        head = json.loads(data[RECORD.size:RECORD.size+first])
    except ValueError:
        return None
    return head, data[RECORD.size+first:-32], at+8+total


def _face_digest(prepared, fid):
    """Rule 3: the sha256 of a face's own inputs, the same rule for a boundary power face as for any other."""
    return sha256(_face_input(prepared, fid)).hexdigest()


class _Saved:
    """The file of one call's saved faces: what earlier processes saved and this call appends.

    Never raises for the file: what cannot be read is set aside and computed, what cannot be written stops the
    writing, and either is said in ``notes`` for the call's report.
    """
    def __init__(self, folder, header):
        self.header = header
        self.path = folder/(header['key']+'.faces')
        self.faces = {}            # face id -> {input digest: offset of its record}
        self.stream, self.reader, self.notes, self.taken, self.taken_bytes, self.refused = None, None, [], 0, 0, 0
        self.cost = None                                    # #91: the write cost of this call's saves, at open

    def open(self):
        try:
            from atlas_shared.execution import save_points as SP
            self.cost = SP.WriteCost()
            self.path.parent.mkdir(exist_ok=True)
            # a folder or file reached through a link or junction is refused, not followed
            SP.plain_path(self.path.parent, directory=True)
            if os.path.lexists(self.path):
                SP.plain_path(self.path, directory=False)
            end = self._read() if self.path.is_file() else 0
            self.stream = self.path.open('r+b' if self.path.is_file() else 'xb')
            # N-14: a cut-off last record goes before the first append; a set-aside file was renamed (end 0).
            self.stream.truncate(end)
            self.stream.seek(end)
            if end == 0:
                self._write(self.header)
        except (OSError, ValueError) as error:      # ValueError: the refusal of a path that is not plain
            self.stop('the file of saved faces could not be opened: %s' % error)
        return self

    def _read(self):
        """Check the header, index the face records; the end of the last whole record.

        Returns 0 after setting the file aside (renamed, never deleted) when it cannot be used whole.
        """
        why, at = None, 0
        with self.path.open('rb') as stream:
            size = stream.seek(0, os.SEEK_END)
            while at < size:
                found = _whole(stream, at, size)
                if found is None:
                    stream.seek(at)
                    total = RECORD.unpack(stream.read(RECORD.size))[0] if size-at >= RECORD.size else None
                    if total is None or at+8+total >= size:
                        # the last record, cut off (or wrong in content after a power loss): dropped. N-27: a damaged
                        # length reads the same way, so every cut is said with its size.
                        self.notes.append('the last %d bytes of the saved faces, from byte %d, are cut off and dropped'
                                          % (size-at, at))
                        break
                    why = 'a record of the saved faces fails its check at byte %d' % at
                    break
                head, _, end = found
                kind = head.get('record') if type(head) is dict else None
                if at == 0:
                    # the producing build and interpreter are kept in the header and never compared
                    if type(head) is not dict or any(head.get(name) != self.header[name]
                                                     for name in ('record', 'schema', 'key', 'binding')):
                        why = 'the header of the saved faces is not this call\'s'
                        break
                elif kind == 'file':
                    pass    # L3: older files' worker-file records stay readable; nothing is compared
                elif kind == 'face' and type(head.get('face_id')) is str and type(head.get('input')) is str:
                    self.faces.setdefault(head['face_id'], {})[head['input']] = at    # N-15: any with an equal input
                else:
                    why = 'a record of the saved faces is of no known kind at byte %d' % at
                    break
                at = end
        if why is None and at > 0:
            return at
        self.faces = {}
        if why is not None:
            self.notes.append(why+'; set aside as '+self._aside())
        return 0

    def _aside(self):
        number = 1
        while self.path.with_name('%s.set-aside-%d' % (self.path.name, number)).exists():
            number += 1
        aside = self.path.with_name('%s.set-aside-%d' % (self.path.name, number))
        self.path.rename(aside)
        return aside.name

    def _write(self, head, body=b''):
        if self.stream is None:
            return
        try:
            began, record = perf_counter(), _record(head, body)
            self.stream.write(record)
            self.stream.flush()                # flushed, not synced: a power loss can cut the last record
            self.cost.add(len(record), began)
        except OSError as error:
            self.stop('a record of the saved faces could not be written: %s' % error)

    def face(self, prepared, fid, facts, size, body, digest=None):
        """A face record, written once _take has accepted the result. ``digest``: the sha256 of the input bytes
        already sent with this face (rule 3's digest of the same bytes), or None to make them here."""
        if self.stream is not None:
            self._write(dict(record='face', face_id=fid,
                             input=_face_digest(prepared, fid) if digest is None else digest, size=size,
                             facts={name: facts[name] for name in ('face_id', 'moments', 'ledger_peak', 'retained')}),
                        body)

    def saved(self, prepared, fid):
        """(facts, size, body) of the saved result of this face with an equal input, read and checked again, or None."""
        choices = self.faces.get(fid)
        if not choices:
            return None
        at = choices.get(_face_digest(prepared, fid))
        if at is None:
            return None
        try:
            if self.reader is None:
                self.reader = self.path.open('rb')        # one handle for every take: an open is not free on Windows
            found = _whole(self.reader, at, self.reader.seek(0, os.SEEK_END))
        except OSError:
            found = None
        if found is None or found[0].get('face_id') != fid or type(found[0].get('size')) is not int:
            return None
        return found[0].get('facts'), found[0]['size'], found[1]

    def stop(self, why):
        self.notes.append(why)
        self.close()

    def done_reading(self):
        if self.reader is not None:
            reader, self.reader = self.reader, None
            reader.close()

    def close(self):
        self.done_reading()
        if self.stream is not None:
            stream, self.stream = self.stream, None
            try:
                stream.close()
            except OSError as error:
                self.notes.append('the file of saved faces could not be closed: %s' % error)


def save_runtime_sha256():
    """The runtime part of a heat save's key (faces, #91 LOW/HIGH): the interval saves' runtime record without a
    compiled route, which no heat save uses; BACKEND is the exact arithmetic they are computed in."""
    from atlas_shared.execution import save_points as SP
    from atlas_tectonics._exact_runtime import BACKEND
    from atlas_tectonics.integration.reuse import _runtime_record
    seed = dict(PYTHONHASHSEED=os.environ.get('PYTHONHASHSEED'), hash_randomization=sys.flags.hash_randomization)
    return SP.runtime_compat_digest({'backend': BACKEND, **_runtime_record('reference')}, seed)


def _saved(kernel, prepared, ladder, call):
    """The call's saved faces, or None: no folder set, an assembly observer bound, or no header could be made."""
    folder = os.environ.get(FACES_VARIABLE, '')
    if not folder or _observer_bound():
        return None
    if not Path(folder).is_absolute():
        call['saved_notes'].append(FACES_VARIABLE+' is not an absolute path: nothing saved or taken')
        return None
    digest = sha256()
    for data in _shared(prepared, ladder):
        digest.update(data)
    from atlas_tectonics._validation import TectonicsError
    try:
        # Keyed as the interval's other saves are: by what can change a face's numbers, and by no path, attempt
        # or package version. Imported here: a worker runs this file before the package is on its path.
        from atlas_shared.execution import save_points as SP
        from atlas_tectonics import __version__
        binding, key = SP.producer_save_key(
            schema=FACES_SCHEMA, contract=FACES_CONTRACT, runtime_sha256=save_runtime_sha256(),
            ledger_ancestry=dict(worker_ledger=WORKER_LEDGER),
            request=dict(pool=SCHEMA, kernel=kernel.__name__, settings=_settings()),
            inputs=dict(shared_sha256=digest.hexdigest()))
        header = dict(record='header', schema=FACES_SCHEMA, key=key, binding=json.loads(binding),
                      provenance=dict(package_version=__version__, runtime=_runtime()))
        _canonical(header)
    except TectonicsError:      # a ValueError, but of the exact runtime: never a reason to skip the saves quietly
        raise
    except (ImportError, TypeError, ValueError) as error:   # no usable key: computed; a resource failure is raised
        call['saved_notes'].append('no header for the saved faces: %s' % error)
        return None
    return _Saved(Path(folder), header).open()


def _take_saved(saved, kernel, prepared, face_ids, order, rows, census, done, seen, *, budget, cancelled, work, retain,
                **_):
    """Rules 3 and 4: each face at ``order`` whose input equals a saved one goes through _take and is entered."""
    for index in order:
        fid = face_ids[index]
        if fid not in saved.faces:
            continue
        kernel.I.check(cancelled)
        METER.tick(budget)
        found = saved.saved(prepared, fid)
        if found is None:
            continue
        facts, size, body = found
        value = _take(kernel, facts, body, size, fid, seen, budget=budget, cancelled=cancelled, work=work,
                      retain=retain)
        if type(value) is str:
            saved.refused += 1             # computed by a worker, as a result a worker sent unreadable would be
            continue
        _enter(value, index, rows, census, done)
        saved.taken, saved.taken_bytes = saved.taken+1, saved.taken_bytes+len(body)
    saved.done_reading()


def _enter(value, index, rows, census, done):
    """One accepted result into the call's rows and census: an arrival and a saved face alike."""
    rows[index], census[index], done[index] = value['row'], value['diagnostics'], True


def _take(kernel, facts, body, size, fid, seen, *, budget, cancelled, work, retain):
    """Give one arriving result its own accounted lifetime, as the serial loop does for a face.

    Returns the retained value, or text when the message is not a result for
    this face (the caller then computes the face itself).
    """
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    if (type(facts) is not dict or facts.get('face_id') != fid or type(facts.get('moments')) is not dict
            or any(type(facts.get(name)) is not int or facts[name] < 0 for name in ('ledger_peak', 'retained'))
            or any(type(key) is not str or type(count) is not int or count < 0
                   for key, count in facts['moments'].items())):
        return 'a worker sent a result this call did not ask for'
    # The earlier rule's figure for this face: what the worker's ledger reached,
    # and the moments the serial loop would still be holding from earlier faces.
    earlier = facts['ledger_peak']+sum(seen.values())
    with R.OwnedWorkspace(budget, earlier, category='heat-functional-worker-face', cancelled=cancelled):
        pass
    space = R.OwnedWorkspace(budget, RESULT_BYTES+RESULT_SCALE*size+facts['retained'],
                             category='heat-functional-face', cancelled=cancelled)
    space.__enter__()
    try:
        try:
            value = pickle.loads(body)
        except (pickle.UnpicklingError, EOFError, AttributeError, ImportError, IndexError, KeyError,
                TypeError, ValueError):
            value = None
        if (type(value) is not dict or tuple(value) != ('row', 'diagnostics')
                or any(type(part) is not dict or part.get('face_id') != fid for part in value.values())):
            value = None
            space.__exit__(None, None, None)
            return 'a worker sent an unreadable result'
        temporary = kernel.P.OwnedSolve(value, space)
    except BaseException:
        space.__exit__(*sys.exc_info())
        raise
    try:
        retained = retain.transfer(temporary, budget=budget, cancelled=cancelled)
    except BaseException:
        temporary.__exit__(*sys.exc_info())
        raise
    work.stack.enter_context(retained)
    # Only now do the polygons this face validated count: its result is kept.
    for key, count in facts['moments'].items():
        seen.setdefault(key, count)
    return retained.value


def _collect(pool, kernel, prepared, face_ids, order, count, rows, census, done, seen, call, *, budget, cancelled,
             certification_precisions, work, retain, saved=None, shared=None):
    """Hand the faces at the positions ``order`` to ``count`` workers and collect them.

    Returns None when every one has been collected, or (position of the face
    a worker failed on or None, why) when the workers cannot be used. ``shared`` (a list) takes the booking of
    the queued shared frames; it is released here once every worker is ready, otherwise by the caller after
    pool.stop() has emptied the outboxes.
    """
    began = perf_counter()
    problem = None if pool.kept else pool.start(count)
    if problem is not None:
        return None, problem
    try:
        hold_active = _state['hold'] is not None
        hello_data = _pack(('call',)) if pool.kept else _hello(kernel, hold=hold_active)
        if not pool.kept:
            pool.hello = hello_data
        if pool.kept and _same_shared_base(pool.kept_base, prepared):
            context = _shared_context()
            shared_stream = (hello_data, _pack(('call_reuse', dict(ladder=certification_precisions,
                                                                    context=context, settings=_settings(context)))))
        else:
            shared.append(_book_shared(prepared, certification_precisions, budget))
            shared_stream = _stream_shared(hello_data, prepared, certification_precisions)
        for data in shared_stream:
            kernel.I.check(cancelled)
            METER.tick(budget)
            call['shared_input_bytes'] += len(data)
            for worker in pool.workers:
                worker.outbox.put(data)
        shared_stream = data = None
        affinity = pool.affinity
        dispatched, by_slot = set(), {}
        if affinity:
            for idx in order:
                owner_slot = affinity.get(face_ids[idx])
                if owner_slot is not None:
                    by_slot.setdefault(owner_slot, []).append(idx)
            for bucket in by_slot.values():
                bucket.reverse()
        waiting = order[::-1]                           # not handed out yet; the next face is the last item

        def _take_index(slot):
            bucket = by_slot.get(slot)
            while bucket:
                idx = bucket.pop()
                if idx not in dispatched:
                    dispatched.add(idx)
                    return idx
            while True:
                idx = waiting.pop()
                if idx not in dispatched:
                    dispatched.add(idx)
                    return idx

        # Each boundary moment once: every worker computes its share and the caller passes each share on to the
        # others unread. No face is handed out before every share has been passed on.
        neumann_ids = sorted(prepared['neumann'])
        shards = None
        if (len(neumann_ids) >= len(pool.workers)
                and _to_reconstruct(prepared, face_ids, order) >= max(PRECOMPUTE_MIN_FACES, len(neumann_ids)//8)):
            shards = {}
        remaining = len(order)
        look = perf_counter()+STALL_LOOK_SECONDS
        while remaining:
            # The only place the caller's guards and the cancel file are evaluated
            # during the pass, and where the meter reads this process and its workers.
            kernel.I.check(cancelled)
            METER.tick(budget)
            for worker in pool.workers:
                if shards is None and worker.ready and worker.index is None and len(dispatched) < len(order):
                    worker.index, worker.began = _take_index(worker.slot), perf_counter()
                    task, given = _task(prepared, worker.index, face_ids[worker.index])
                    worker.input_digest = None if saved is None or given is None else sha256(given).hexdigest()
                    worker.outbox.put(task)
            try:
                slot, data = pool.results.get(timeout=POLL)
            except queue.Empty:
                now = perf_counter()
                if now-began > START_SECONDS and not all(worker.ready for worker in pool.workers):
                    return None, 'a worker was not ready in time'
                if now >= look:
                    # Nothing has arrived: is a worker that holds a face still using its processor?
                    look = now+STALL_LOOK_SECONDS
                    worker = pool.stalled()
                    if worker is not None:
                        return worker.index, 'a worker stopped answering'
                continue
            worker = pool.workers[slot]
            index = worker.index
            if data is None:
                return index, 'a worker ended'
            try:
                head, body = _unpack(data)
                kind, detail = head[0], head[1] if len(head) > 1 else None
            except Exception:
                return index, 'a worker sent an unreadable message'
            if kind in ('row', 'error') and type(detail) is dict and index is not None and detail.get('index') == index:
                for name in ('second_moment_calls', 'second_moment_seconds', 'retained_moment_hits'):
                    count = detail.get(name)
                    if type(count) in (int, float):
                        worker.row[name] += count
            if kind == 'ready' and not worker.ready:
                problem = pool.admit(worker, detail)
                if problem is not None:
                    return None, problem
                if call['ready_seconds'] is None:
                    call['ready_seconds'] = round(perf_counter()-began, 3)
                if shared and all(item.ready for item in pool.workers):
                    shared.pop().__exit__(None, None, None)
                if shards is not None:
                    worker.sharding, worker.began = True, perf_counter()
                    worker.outbox.put(_pack(('moments_shard', neumann_ids[slot::len(pool.workers)])))
            elif kind == 'moments_done' and worker.sharding and shards is not None and type(detail) is dict:
                for name in ('second_moment_calls', 'second_moment_seconds', 'retained_moment_hits'):
                    count = detail.get(name)
                    if type(count) in (int, float):
                        worker.row[name] += count
                worker.sharding, shards[slot] = False, bytes(body)
                if len(shards) == len(pool.workers):
                    for other in pool.workers:
                        for source, blob in shards.items():
                            if source != other.slot:
                                other.outbox.put(_pack(('shared_moments',), blob))
                    shards = None
                    call['precomputed_moments'] = len(neumann_ids)
            elif kind == 'row' and index is not None and type(detail) is dict and detail.get('index') == index:
                if 'candidate_heat_route' in detail:
                    _native_accept_worker(worker, detail['candidate_heat_route'])
                value = _take(kernel, detail, body, len(data), face_ids[index], seen, budget=budget,
                              cancelled=cancelled, work=work, retain=retain)
                if type(value) is str:
                    return index, value
                _enter(value, index, rows, census, done)
                if hold_active:
                    affinity[face_ids[index]] = slot
                if saved is not None:
                    saved.face(prepared, face_ids[index], detail, len(data), body, digest=worker.input_digest)
                facts, row = detail, worker.row
                if 'candidate_heat_route' in facts:
                    row['candidate_heat_route'] = facts['candidate_heat_route']
                spent = facts.get('seconds') if type(facts.get('seconds')) is float else 0.
                if spent > call['slowest_face_seconds']:
                    call.update(slowest_face_seconds=round(spent, 3), slowest_face=face_ids[index])
                row.update(faces=row['faces']+1, busy_seconds=round(row['busy_seconds']+perf_counter()-worker.began, 3),
                           compute_seconds=round(row['compute_seconds']+spent, 3),
                           moments=row['moments']+len(facts['moments']),
                           private_peak_bytes=max(row['private_peak_bytes'], facts.get('private_peak', 0)),
                           working_set_peak_bytes=max(row['working_set_peak_bytes'], facts.get('working_set_peak', 0)))
                call.update(collected=call['collected']+1, result_bytes=call['result_bytes']+len(data),
                            largest_worker_ledger_peak_bytes=max(call['largest_worker_ledger_peak_bytes'],
                                                                 facts['ledger_peak']))
                worker.index, remaining = None, remaining-1
                completed(index)
            elif kind == 'error':
                detail = detail if type(detail) is dict else {}
                if 'candidate_heat_route' in detail:
                    worker.row['candidate_heat_route'] = detail['candidate_heat_route']
                    try:
                        _native_accept_worker(worker, detail['candidate_heat_route'])
                    except Exception as error:
                        worker.row['native_binding_error'] = _native_error(error)
                call['worker_traceback'] = str(detail.get('traceback'))[-6000:]
                return index, 'a worker reported %s: %s' % (detail.get('kind'), str(detail.get('text'))[:400])
            elif kind == 'refused':
                call['worker_traceback'] = str(head[2] if len(head) > 2 else None)[-6000:]
                return None, 'a worker refused: '+str(detail)[:400]
            else:
                return index, 'a worker sent a message out of turn'
            value = head = body = detail = data = None
        return None
    finally:
        shared_stream = data = None       # a traceback keeps this frame: it must not keep a queued frame


def _serial(kernel, prepared, face_ids, order, rows, census, done, moments, *, budget, cancelled,
            certification_precisions, work, retain):
    """The faces at the positions ``order`` in the calling process: the calls of the kernel's serial loop, in that sequence.

    ``moments`` holds the polygon moments this process has computed for the
    call, and is added to.
    """
    def moment(fid):
        if fid not in moments:
            owned = work.stack.enter_context(
                _acquire_moment(kernel.MOMENT, fid, prepared['face_data'][fid], budget=budget, cancel=cancelled))
            moments[fid] = owned.value['moment']
        return moments[fid]
    for index in order:
        fid = face_ids[index]
        kernel.I.check(cancelled)
        temporary = kernel._face(fid, prepared['geometry'][fid], prepared, moment, budget=budget,
            cancelled=cancelled, certification_precisions=certification_precisions)
        try:
            retained = retain.transfer(temporary, budget=budget, cancelled=cancelled)
        except BaseException:
            temporary.__exit__(*sys.exc_info())
            raise
        work.stack.enter_context(retained)
        rows[index], census[index], done[index] = retained.value['row'], retained.value['diagnostics'], True


def _to_reconstruct(prepared, face_ids, order):
    return sum(1 for index in order if face_ids[index] not in prepared['neumann'])


def _copy_event(event):
    return dict(event, workers=[dict(row) for row in event['workers']])


def _problem(call, pool, face_ids, index, why):
    """A started pass cannot use its workers: record it, then call fell_back. Returns the event.

    The pass's workers have already been ended and released, so each row holds
    the worker's exit code and, when it failed or was ended, its stderr tail.
    Nothing has yet been computed here in their place.
    """
    event = dict(call=_state['totals']['calls']+1, reason=why, failed_face=None if index is None else face_ids[index],
                 configured=call['configured'], workers_started=len(pool.workers), collected=call['collected'],
                 strict=call['strict'],
                 workers=[{name: worker.row[name] for name in ('slot', 'pid', 'exit_code', 'ended_by_caller', 'stderr_tail')}
                          for worker in pool.workers])
    _state['problems'] += 1
    if len(_state['events']) < KEPT_CALLS:
        _state['events'].append(event)
    fell_back(index)
    return event


def _required(event):
    """What the strict setting raises for the workers' own problem: its reason and the last line a worker wrote.

    A worker that ended by itself with an error is quoted before any other.
    """
    rows = sorted(event['workers'], key=lambda row: not (row['ended_by_caller'] is False and row['exit_code']))
    said = next((row['stderr_tail'].strip().splitlines()[-1] for row in rows
                 if row['stderr_tail'] and row['stderr_tail'].strip()), None)
    return RuntimeError('heat workers required (strict): %s%s' % (
        event['reason'], '' if said is None else '; a worker said: '+said[:400]))


def reconstruct_faces(kernel, prepared, face_ids, *, budget, cancelled, certification_precisions, work, retain,
                      _wanted=None):
    """Rows, census and validated polygon ids for ``face_ids``, which are in payload order.

    ``kernel`` is the functionals kernel module that calls this, ``prepared``
    the value of its ``_prepare``, ``work`` the workspace of its call and
    ``retain`` its retention module. Returns (rows, census, ids): rows and
    census in the order of ``face_ids``, as the kernel's serial loop appends
    them, and the ids of every face whose polygon moment was computed.
    """
    face_ids = list(face_ids)
    rows, census, done = [None]*len(face_ids), [None]*len(face_ids), [False]*len(face_ids)
    seen, moments = {}, {}                              # polygons validated by workers (with what each kept), and here
    began = perf_counter()
    meter = METER.active(budget, METER_POLICY)
    order = list(range(len(face_ids)))                  # the positions not yet done, in payload order
    wanted = _to_reconstruct(prepared, face_ids, order) if _wanted is None else _wanted
    from atlas_tectonics._private.integration.heat import check3_recording as CHECK3
    CHECK3.reconstruction_entry(budget, meter, wanted)
    count = workers(budget, wanted)
    call = dict(faces=len(face_ids), to_reconstruct=wanted, configured=_state['workers'], workers=count, strict=strict(),
                collected=0, in_caller=0, fallback=None, failed_face=None, restarted=False, second_fallback=None,
                ready_seconds=None, seconds=None,
                shared_input_bytes=0, result_bytes=0, largest_worker_ledger_peak_bytes=0, polygon_moments=0,
                precomputed_moments=0,
                worker_polygon_moment_bytes=0, slowest_face=None, slowest_face_seconds=0., worker_traceback=None,
                release=[], processes=[], saved_faces=0, saved_bytes=0, saved_refused=0, saved_notes=[],
                saved_written_bytes=0, saved_write_seconds=0.0)
    if limit := _limited(count, None, wanted):
        call['limited_by'] = limit
    _state['calls'].append(call)
    del _state['calls'][:-KEPT_CALLS]
    arguments = dict(budget=budget, cancelled=cancelled, certification_precisions=certification_precisions,
                     work=work, retain=retain)
    saved = None
    validated = None
    try:
        if meter is not None and count >= 2:
            saved = _saved(kernel, prepared, certification_precisions, call)
        if saved is not None:
            _take_saved(saved, kernel, prepared, face_ids, order, rows, census, done, seen, **arguments)
            order = [index for index in order if not done[index]]
            count = min(count, _to_reconstruct(prepared, face_ids, order))
        while True:
            if saved is not None and count < 2:
                # Every face that needs a worker was saved: the few left are computed here, and no worker starts.
                call['in_caller'] += len(order)
                _serial(kernel, prepared, face_ids, order, rows, census, done, moments, **arguments)
                break
            failed, pool = (None, 'the call is not metered or has fewer than two workers'), None
            if meter is not None and count >= 2:
                pool = _kept(meter, kernel, count, call)
                shared = []
                try:
                    try:
                        failed = _collect(pool, kernel, prepared, face_ids, order, count, rows, census, done, seen, call,
                                          saved=saved, shared=shared, **arguments)
                    except BaseException:
                        # Cancellation, a guard, the meter or anything else in this
                        # process: no worker outlives it, and it is not replaced.
                        call['release'] = pool.stop(0., quiet=True)
                        raise
                    finally:
                        call['seconds'] = round(perf_counter()-began, 3)
                    held = _state['hold']
                    if failed is None and not call['restarted'] and held is not None and held['pool'] is None:
                        if pool.kept_base is not None and _same_shared_base(pool.kept_base, prepared):
                            held['base'] = pool.kept_base
                        else:
                            held['base_stack'].close()
                            base = _shared_base(prepared)
                            base_bytes = _shared_base_bytes(base, kernel)
                            if _try_retain(held['base_stack'], budget, base_bytes, 'parallel-held-shared-inputs'):
                                held['base'] = base
                            else:
                                del base
                                held['base'] = None
                        held['pool'], held['key'] = pool, (kernel, count, meter)    # H4: for the next call of the hold
                        held['affinity'] = pool.affinity
                        for worker in pool.workers:
                            worker.outbox.put(_pack(('idle',)))
                    else:
                        pool.stop(GRACE_SECONDS if failed is None else 0., quiet=False)
                finally:
                    for lease in shared:                # after pool.stop(): no outbox holds the frames
                        lease.__exit__(None, None, None)
            if failed is None:
                break
            first, why = failed
            order = [index for index in order if not done[index]]
            again, earlier = False, call['fallback']
            call['fallback' if earlier is None else 'second_fallback'] = why
            None if pool is None else _problem(call, pool, face_ids, first, why)
            if earlier is None and first is not None and not done[first]:
                # The face a worker failed on, here and first: a genuine failure is raised from these frames.
                call.update(failed_face=face_ids[first], in_caller=call['in_caller']+1)
                _serial(kernel, prepared, face_ids, [first], rows, census, done, moments, **arguments)
                order.remove(first)
                # It succeeded here, so the fault was the worker's: fresh workers for the rest, once.
                left = _to_reconstruct(prepared, face_ids, order)
                count, unstarted = _count(budget, left)
                again = count >= 2
                if limit := _limited(count, unstarted, left):
                    call.update(retry_workers=count, retry_limited_by=limit)
            if not again:
                call['in_caller'] += len(order)
                _serial(kernel, prepared, face_ids, order, rows, census, done, moments, **arguments)
                break
            call['restarted'] = True
        validated = seen.keys() | moments.keys()
    finally:
        if saved is not None:
            saved.close()
            call.update(saved_faces=saved.taken, saved_bytes=saved.taken_bytes, saved_refused=saved.refused,
                        **{'saved_'+name: value for name, value in saved.cost.record().items()},
                        saved_notes=call['saved_notes']+saved.notes)
        polygon_count = len(validated) if validated is not None else (len(seen) if not moments else len(seen.keys() | moments.keys()))
        call.update(polygon_moments=polygon_count, worker_polygon_moment_bytes=sum(seen.values()),
                    seconds=round(perf_counter()-began, 3))
        totals = _state['totals']
        totals.update(calls=totals['calls']+1, faces=totals['faces']+call['faces'],
                      collected=totals['collected']+call['collected'], in_caller=totals['in_caller']+call['in_caller'],
                      fallbacks=totals['fallbacks']+(call['fallback'] is not None),
                      restarts=totals['restarts']+call['restarted'], saved_faces=totals['saved_faces']+call['saved_faces'])
        if call['fallback'] is not None and len(_state['fallbacks']) < KEPT_CALLS:
            _state['fallbacks'].append({name: call[name] for name in (
                'faces', 'to_reconstruct', 'workers', 'collected', 'in_caller', 'fallback', 'failed_face', 'restarted',
                'second_fallback', 'seconds')} | dict(call_number=totals['calls'])
                | {name: call[name] for name in ('retry_workers', 'retry_limited_by') if name in call})
    return rows, census, validated


# ------------------------------------------------------------------- the worker
def _select(hello):
    """Select the caller's clone, import its kernel and refuse to be anything else. Returns the kernel and its loaded module names."""
    import importlib
    # Only the standard library and psutil are imported before this: a runtime
    # module already loaded came from a startup hook of the interpreter.
    sorted(name for name in sys.modules if _ours(name))
    candidate, clone = hello['candidate'], hello['clone']
    for path in (hello['shared'], candidate, clone):
        while path in sys.path:
            sys.path.remove(path)
        sys.path.insert(0, path)
    importlib.import_module('atlas_tectonics')
    importlib.import_module('atlas_shared')
    kernel = importlib.import_module(hello['kernel'])
    # The kernel imports this one inside its functions: loaded now, so that
    # the file check covers it before the first face needs it.
    importlib.import_module('atlas_tectonics._private.integration.heat.gmp_resources')
    _, _ = _runtime(), hello['runtime']
    names = _loaded_names()
    _confirm(hello, names)
    return kernel, names


def _loaded_names():
    # Snapshot names only. A face can import a new helper even at the same module count.
    return frozenset(sys.modules)


def _confirm(hello, names):
    """Admit the named modules: every runtime module came from the caller's clone."""
    wrong = []
    for name in names:
        if not _ours(name):
            continue
        module = sys.modules.get(name)
        filename = getattr(module, '__file__', None)
        path = Path(filename).resolve() if filename else None
        namespace = name.partition('.')[0]
        if namespace in ('atlas_tectonics', 'atlas_shared'):
            expected = Path(hello['clone' if namespace == 'atlas_tectonics' else 'shared']).joinpath(*name.split('.'))
            if path is None or path not in (
                    expected/'__init__.py', expected.with_suffix('.py') if name != namespace else None):
                wrong.append(name)
    if wrong:
        raise RuntimeError('Runtime modules from outside the caller\'s clone: '+', '.join(sorted(wrong)[:8]))


def _watch(psutil, caller):
    """Leave when the calling process has gone: an orphan must not go on computing."""
    while caller.is_running():
        sleep(WATCH_SECONDS)
    os._exit(3)


def _moment_stats():
    return dict(second_moment_calls=0, second_moment_seconds=0., retained_moment_hits=0)


def _moment_shard(kernel, records, fids, held_moments, precomputed):
    """This worker's share of the boundary moments. Returns (figures, [(face id, moment, bytes it keeps)]).

    A polygon whose moment cannot be computed here is left in ``records``: the face that asks for it meets the
    same error as before, and a polygon no face asks for raises nothing, as before.
    """
    from atlas_shared.execution.budgets import WorkBudget
    stats, computed = _moment_stats(), []
    entries = None if held_moments is None else held_moments['entries']
    for fid in fids:
        face_record = records.get(fid)
        if face_record is None:
            continue
        cached = None if entries is None else entries.get(fid)
        if cached is not None and cached[0] == face_record:
            stats['retained_moment_hits'] += 1
            value, retained_bytes = cached[1], cached[2]
        else:
            began = perf_counter()
            stats['second_moment_calls'] += 1
            try:
                budget = WorkBudget(WORKER_LEDGER)
                owned = kernel.MOMENT.second_moment(face_record, budget=budget, cancel=None)
                retained_bytes, value = owned._workspace.lease.count, owned.value['moment']
                owned.close()
            except Exception:
                continue
            finally:
                stats['second_moment_seconds'] += perf_counter()-began
            hold_budget = None if entries is None else (held_moments['budget'] or budget)
            if entries is not None and _try_retain(held_moments['stack'], hold_budget, retained_bytes,
                                                 'heat-retained-polygon-moment'):
                entries[fid] = (face_record, value, retained_bytes, hold_budget)
        precomputed[fid] = (value, retained_bytes)
        del records[fid]
        computed.append((fid, value, retained_bytes))
    return stats, computed


def _face_result(kernel, budget, prepared, records, moments, fid, entry, record, ladder, held_moments=None,
                 moment_stats=None, precomputed=None):
    """One face by the kernel's own calls. Returns (facts for the caller, pickled value).

    ``records`` holds the polygons of the boundary power faces not yet met and
    ``moments`` the moments of those already met. A boundary polygon is
    validated once by this worker: its moment is then kept and its record
    dropped, so the worker does not grow with the faces it has seen. The owner
    of every moment computed for this face stays open until the face is done,
    as its reservation does in the serial loop; the caller is told what each
    holds and accounts for them from then on.
    """
    fresh, owners, local, staged_moments = {}, [], {}, {}
    if moment_stats is None:
        moment_stats = _moment_stats()
    entries = None if held_moments is None else held_moments['entries']
    hold_stack = None if held_moments is None else held_moments['stack']
    hold_budget = None if held_moments is None else (held_moments['budget'] or budget)

    def moment(key):
        if key in moments:
            return moments[key]
        if key in staged_moments:
            return staged_moments[key]
        if key in local:
            return local[key]
        given = None if precomputed is None else precomputed.get(key)
        shared = given is not None or key in records
        face_record = None if given is not None else records[key] if shared else record
        cached = None if entries is None or given is not None else entries.get(key)
        if given is not None:
            # Computed once for every worker: this face holds what the moment keeps, as if it had computed it.
            value, retained_bytes = given
            owners.append(_reused_moment_owner(value, retained_bytes, budget=budget, cancel=None))
            fresh[key] = retained_bytes
        elif cached is not None and cached[0] == face_record:
            moment_stats['retained_moment_hits'] += 1
            _, value, retained_bytes, owner_budget = cached
            charge = 0 if (owner_budget is budget or owner_budget is budget._parent) else retained_bytes
            owned = _reused_moment_owner(value, charge, budget=budget, cancel=None)
            owners.append(owned)
            fresh[key] = retained_bytes
        else:
            began = perf_counter()
            moment_stats['second_moment_calls'] += 1
            try:
                owned = kernel.MOMENT.second_moment(face_record, budget=budget, cancel=None)
            finally:
                moment_stats['second_moment_seconds'] += perf_counter() - began
            retained_bytes = owned._workspace.lease.count
            fresh[key] = retained_bytes
            value = owned.value['moment']
            if entries is not None and _try_retain(hold_stack, hold_budget, retained_bytes,
                                                 'heat-retained-polygon-moment'):
                entries[key] = (face_record, value, retained_bytes, hold_budget)
                owned.close()
                owners.append(_reused_moment_owner(value, 0, budget=budget, cancel=None))
            else:
                owners.append(owned)
        if shared:
            staged_moments[key] = value
        else:
            local[key] = value
        return value

    try:
        temporary = kernel._face(fid, entry, prepared, moment, budget=budget, cancelled=None,
                                 certification_precisions=ladder)
        try:
            retained = kernel.RETAIN.transfer(temporary, budget=budget, cancelled=None)
        except BaseException:
            temporary.__exit__(*sys.exc_info())
            raise
        try:
            body = _dump(retained.value)
            facts = dict(face_id=fid, moments=fresh, retained=retained._workspace.lease.count,
                         ledger_peak=budget.peak_reserved_bytes)
        finally:
            retained.close()
        for key, value in staged_moments.items():
            moments[key] = value
            records.pop(key, None)
            if precomputed is not None:
                precomputed.pop(key, None)
        return facts, body
    finally:
        for owner in owners:
            owner.close()


def _run_worker_face(kernel, worker_ledger, prepared, records, moments, fid, entry, record,
                     ladder, held_moments, memory_limit_error, ledger_limit=WORKER_LEDGER, moment_stats=None,
                     precomputed=None):
    """Run ``_face_result`` and on ``MemoryLimitError`` evict held moments and retry with retention off."""
    from atlas_shared.execution.budgets import WorkBudget, _drop_preserved_workspaces
    face_budget = (WorkBudget(ledger_limit) if worker_ledger is None
                   else WorkBudget(ledger_limit, parent=worker_ledger))
    try:
        facts, value = _face_result(kernel, face_budget, prepared, records, moments,
                                    fid, entry, record, ladder, held_moments=held_moments, moment_stats=moment_stats,
                                    precomputed=precomputed)
        return facts, value, held_moments
    except memory_limit_error as error:
        if held_moments is None or not held_moments['entries']:
            raise
        # Never let optional held moments block mandatory face work on a tight worker ledger;
        # release the failed attempt's preserved leases and disable cross-pass retention on retry.
        _drop_preserved_workspaces(error)
        _clear_held(held_moments)
    face_budget = WorkBudget(ledger_limit)
    facts, value = _face_result(kernel, face_budget, prepared, records, moments,
                                fid, entry, record, ladder, held_moments=None, moment_stats=moment_stats,
                                precomputed=precomputed)
    return facts, value, None


_NATIVE_BINDING_SOURCE = '"""Read-only, source-pinned MPFR bindings. Importing this source queries nothing.\n\nThis component supplies evidence, not scientific acceptance. Windows system API\nlibraries are resolved lazily; MPFR/H3 is never loaded or initialised here.\n"""\nimport ctypes as c\nfrom ctypes import wintypes as w\nimport hashlib\nimport os\nfrom pathlib import Path\nimport struct\nimport sys\nimport time\n\n\nEXPORT_NAMES = (\'mpfr_mul\', \'mpfr_add\', \'mpfr_set\', \'mpfr_less_p\', \'mpfr_greater_p\', \'mpfr_lessequal_p\', \'mpfr_regular_p\', \'mpfr_sgn\', \'mpfr_get_exp\', \'mpfr_flags_save\', \'mpfr_flags_clear\', \'mpfr_flags_restore\', \'mpfr_get_emin\', \'mpfr_get_emax\', \'mpfr_zero_p\', \'mpfr_number_p\', \'mpfr_signbit\', \'mpfr_set_zero\')\n# gmpy2\'s MPFR DLL in this interpreter\'s own environment (exec_prefix\\Lib\\site-packages, platlib under the\n# venv and nt schemes), computed with no IO, so no machine path is written here. The sha256 pin below\n# authenticates the bytes; the assembly contract\'s pinned native_library path fixes the environment.\n_PINNED_PATH = os.path.join(sys.exec_prefix, \'Lib\', \'site-packages\', \'gmpy2.libs\', \'libmpfr-6.dll\')\n_PINNED_SHA256 = \'b81a548eb7a23d4e3acbe296f1eff077a0b284617a2c1cc53a1ccdb0637b52b8\'\n_MAX_FILE = 64 << 20\n_MAX_EXPORTS = 65536\n_MAX_JOB_PIDS = 65536\n_MAX_MODULES = 4096\n_READ_RIGHTS = 0x00100000 | 0x0400 | 0x0010  # SYNCHRONIZE, QUERY_INFORMATION, VM_READ.\n_EXPECTED_CACHE = {}\n\n\nclass BindingRefused(ValueError):\n    """Bounded error identity; callers retain their own operation/finality record."""\n    def __init__(self, code, message):\n        self.code = str(code)[:64]\n        self.message = str(message)[:320]\n        super().__init__(self.code + \': \' + self.message)\n\n\ndef _require(condition, code, message):\n    if not condition:\n        raise BindingRefused(code, message)\n\n\ndef _positive(value):\n    return type(value) is int and 0 < value < (1 << 64)\n\n\ndef _keys(value, names, code):\n    _require(type(value) is dict and set(value) == set(names), code, \'Closed object keys required\')\n\n\ndef _path(value):\n    _require(isinstance(value, (str, Path)), \'SOURCE_PATH\', \'Path must name the pinned MPFR DLL\')\n    text = str(Path(value))\n    _require(os.path.isabs(text) and text == str(Path(_PINNED_PATH)),\n             \'SOURCE_PATH\', \'Exact pinned absolute MPFR path required\')\n    return text\n\n\ndef _copy_expected(value):\n    return dict(schema=value[\'schema\'], path=value[\'path\'], sha256=value[\'sha256\'],\n                size=value[\'size\'], exports=dict(value[\'exports\']))\n\n\ndef _validate_expected(expected):\n    _keys(expected, (\'schema\', \'path\', \'sha256\', \'size\', \'exports\'), \'EXPECTED_SCHEMA\')\n    _require(expected[\'schema\'] == \'plan15.mpfr-exports.r1\', \'EXPECTED_SCHEMA\', \'Wrong metadata schema\')\n    _require(type(expected[\'path\']) is str, \'SOURCE_PATH\', \'Expected path must be a string\')\n    _path(expected[\'path\'])\n    _require(expected[\'sha256\'] == _PINNED_SHA256, \'SOURCE_SHA\', \'Wrong pinned MPFR hash\')\n    _require(_positive(expected[\'size\']) and expected[\'size\'] <= 0xffffffff,\n             \'EXPECTED_SIZE\', \'Invalid PE SizeOfImage\')\n    _keys(expected[\'exports\'], EXPORT_NAMES, \'EXPECTED_EXPORTS\')\n    rvas = list(expected[\'exports\'].values())\n    _require(all(_positive(v) and v < expected[\'size\'] for v in rvas),\n             \'EXPECTED_RVA\', \'Export RVA must lie inside the image\')\n    _require(len(set(rvas)) == len(EXPORT_NAMES), \'EXPORT_ALIAS\', \'Export aliases are forbidden\')\n\n\ndef _parse_pe(data, path, sha256):\n    """Private bounded byte parser; only read_expected_exports establishes its pin."""\n    _require(type(data) is bytes and 512 <= len(data) <= _MAX_FILE, \'PE_SIZE\', \'PE file bounds\')\n\n    def span(offset, count):\n        _require(type(offset) is int and type(count) is int and offset >= 0 and count >= 0\n                 and offset + count <= len(data), \'PE_BOUNDS\', \'Out-of-file PE span\')\n        return offset\n\n    def number(fmt, offset):\n        span(offset, struct.calcsize(fmt))\n        return struct.unpack_from(fmt, data, offset)[0]\n\n    _require(data[:2] == b\'MZ\', \'PE_DOS\', \'DOS signature required\')\n    pe = number(\'<I\', 0x3c)\n    span(pe, 24)\n    _require(data[pe:pe + 4] == b\'PE\\0\\0\', \'PE_SIGNATURE\', \'PE signature required\')\n    _require(number(\'<H\', pe + 4) == 0x8664, \'PE_MACHINE\', \'AMD64 required\')\n    count, optional_size = number(\'<H\', pe + 6), number(\'<H\', pe + 20)\n    _require(1 <= count <= 96 and 120 <= optional_size <= 4096,\n             \'PE_HEADERS\', \'Bounded section/optional headers required\')\n    optional = pe + 24\n    span(optional, optional_size)\n    _require(number(\'<H\', optional) == 0x20b, \'PE_OPTIONAL\', \'PE32+ required\')\n    image_size, header_size = number(\'<I\', optional + 56), number(\'<I\', optional + 60)\n    _require(0 < header_size <= len(data) and header_size < image_size <= 0xffffffff,\n             \'PE_IMAGE\', \'Invalid image/header size\')\n    _require(number(\'<I\', optional + 108) >= 1, \'PE_EXPORT_DIRECTORY\', \'Export directory missing\')\n    export_rva, export_size = number(\'<I\', optional + 112), number(\'<I\', optional + 116)\n    _require(export_rva > 0 and 40 <= export_size and export_rva + export_size <= image_size,\n             \'PE_EXPORT_DIRECTORY\', \'Invalid export directory bounds\')\n    sections = []\n    table = optional + optional_size\n    span(table, count * 40)\n    _require(table + count * 40 <= header_size, \'PE_HEADERS\', \'Section headers exceed SizeOfHeaders\')\n    for index in range(count):\n        base = table + index * 40\n        virtual_size, va, raw_size, raw = struct.unpack_from(\'<IIII\', data, base + 8)\n        flags = number(\'<I\', base + 36)\n        mapped = max(virtual_size, raw_size)\n        _require(mapped > 0 and va >= header_size and va + mapped <= image_size,\n                 \'PE_SECTION\', \'Section image bounds\')\n        if raw_size:\n            span(raw, raw_size)\n            _require(raw >= header_size, \'PE_SECTION\', \'Section overlaps headers\')\n        for old in sections:\n            _require(va + mapped <= old[0] or old[0] + old[1] <= va,\n                     \'PE_SECTION_OVERLAP\', \'Overlapping virtual sections\')\n            if raw_size and old[3]:\n                _require(raw + raw_size <= old[2] or old[2] + old[3] <= raw,\n                         \'PE_SECTION_OVERLAP\', \'Overlapping raw sections\')\n        sections.append((va, mapped, raw, raw_size, flags))\n\n    def offset(rva, size):\n        _require(_positive(rva) and type(size) is int and size >= 0 and rva + size <= image_size,\n                 \'PE_RVA\', \'Invalid RVA span\')\n        matches = [(a, raw, rs) for a, mapped, raw, rs, flags in sections\n                   if a <= rva and rva + size <= a + mapped]\n        _require(len(matches) == 1, \'PE_RVA\', \'RVA must belong to exactly one section\')\n        va, raw, raw_size = matches[0]\n        _require(rva - va + size <= raw_size, \'PE_RVA\', \'RVA has no complete backing bytes\')\n        return span(raw + rva - va, size)\n\n    def string(rva):\n        start = offset(rva, 1)\n        end = start\n        while end - start <= 512:\n            offset(rva + end - start, 1)\n            if data[end] == 0:\n                try:\n                    text = data[start:end].decode(\'ascii\')\n                except UnicodeDecodeError:\n                    raise BindingRefused(\'PE_STRING\', \'Non-ASCII export name\') from None\n                _require(bool(text), \'PE_STRING\', \'Empty export name\')\n                return text\n            end += 1\n        raise BindingRefused(\'PE_STRING\', \'Unterminated or oversized export name\')\n\n    directory = offset(export_rva, 40)\n    string(number(\'<I\', directory + 12))\n    functions, names = number(\'<I\', directory + 20), number(\'<I\', directory + 24)\n    _require(1 <= functions <= _MAX_EXPORTS and 1 <= names <= _MAX_EXPORTS,\n             \'PE_EXPORT_COUNT\', \'Export count outside bound\')\n    function_table = offset(number(\'<I\', directory + 28), functions * 4)\n    name_table = offset(number(\'<I\', directory + 32), names * 4)\n    ordinal_table = offset(number(\'<I\', directory + 36), names * 2)\n    all_rvas = [number(\'<I\', function_table + 4 * i) for i in range(functions)]\n    found, seen_names, named_rvas = {}, set(), []\n    for index in range(names):\n        name = string(number(\'<I\', name_table + 4 * index))\n        _require(name not in seen_names, \'PE_DUPLICATE_NAME\', \'Duplicate export name\')\n        seen_names.add(name)\n        ordinal = number(\'<H\', ordinal_table + 2 * index)\n        _require(ordinal < functions, \'PE_ORDINAL\', \'Export ordinal out of range\')\n        rva = all_rvas[ordinal]\n        named_rvas.append(rva)\n        if name in EXPORT_NAMES:\n            _require(rva > 0 and not export_rva <= rva < export_rva + export_size,\n                     \'PE_FORWARDED\', \'Null/forwarded export forbidden\')\n            code = [s for s in sections if s[0] <= rva < s[0] + s[1]]\n            _require(len(code) == 1 and code[0][4] & 0x20000000 and code[0][4] & 0x20,\n                     \'PE_NON_CODE\', \'Export must target an executable code section\')\n            offset(rva, 1)\n            found[name] = rva\n    _require(set(found) == set(EXPORT_NAMES), \'PE_EXPORT_MISSING\', \'Required named export missing\')\n    for rva in found.values():\n        _require(all_rvas.count(rva) == 1 and named_rvas.count(rva) == 1,\n                 \'EXPORT_ALIAS\', \'Aliased function RVA forbidden\')\n    expected = dict(schema=\'plan15.mpfr-exports.r1\', path=path, sha256=sha256,\n                    size=image_size, exports={name: found[name] for name in EXPORT_NAMES})\n    _validate_expected(expected)\n    return expected\n\n\ndef read_expected_exports(path, expected_sha256):\n    """Read pinned metadata once per configured source; return a defensive copy."""\n    path = _path(path)\n    _require(expected_sha256 == _PINNED_SHA256, \'SOURCE_SHA\', \'Exact MPFR pin required\')\n    key = (path, expected_sha256)\n    if key not in _EXPECTED_CACHE:\n        try:\n            with open(path, \'rb\') as stream:\n                before = os.fstat(stream.fileno())\n                _require(512 <= before.st_size <= _MAX_FILE, \'PE_SIZE\', \'Pinned file size outside bound\')\n                data = stream.read(_MAX_FILE + 1)\n                after = os.fstat(stream.fileno())\n            _require((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)\n                     == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)\n                     and len(data) == before.st_size, \'SOURCE_CHANGED\', \'Pinned file changed during read\')\n        except OSError as exc:\n            raise BindingRefused(\'SOURCE_READ\', \'Pinned file read failed: \' + str(exc.winerror if hasattr(exc, \'winerror\') else exc.errno)) from exc\n        _require(hashlib.sha256(data).hexdigest() == expected_sha256, \'SOURCE_SHA\', \'Pinned file bytes differ\')\n        parsed = _parse_pe(data, path, expected_sha256)\n        _EXPECTED_CACHE[key] = (parsed[\'size\'], tuple(parsed[\'exports\'].items()))\n    size, exports = _EXPECTED_CACHE[key]\n    return dict(schema=\'plan15.mpfr-exports.r1\', path=path, sha256=expected_sha256,\n                size=size, exports=dict(exports))\n\n\ndef validate_receipt(receipt, expected):\n    """Pure closed-schema validation; expected must come from the pinned parser."""\n    _validate_expected(expected)\n    _keys(receipt, (\'schema\', \'pid\', \'creation_filetime\', \'module\', \'exports\'), \'RECEIPT_SCHEMA\')\n    _require(receipt[\'schema\'] == \'plan15.native-binding.r1\', \'RECEIPT_SCHEMA\', \'Wrong binding schema\')\n    _require(_positive(receipt[\'pid\']) and receipt[\'pid\'] <= 0xffffffff\n             and _positive(receipt[\'creation_filetime\']), \'PROCESS_IDENTITY\', \'Exact process identity required\')\n    module = receipt[\'module\']\n    _keys(module, (\'path\', \'sha256\', \'base\', \'size\'), \'MODULE_SCHEMA\')\n    _require(module[\'path\'] == expected[\'path\'] and module[\'sha256\'] == expected[\'sha256\']\n             and type(module[\'size\']) is int and module[\'size\'] == expected[\'size\'],\n             \'MODULE_SOURCE\', \'Module path/hash/image size mismatch\')\n    _require(_positive(module[\'base\']) and module[\'base\'] + module[\'size\'] <= (1 << 64),\n             \'MODULE_BASE\', \'Invalid module address interval\')\n    _keys(receipt[\'exports\'], EXPORT_NAMES, \'RECEIPT_EXPORTS\')\n    for name in EXPORT_NAMES:\n        value = receipt[\'exports\'][name]\n        _keys(value, (\'address\', \'rva\'), \'RECEIPT_EXPORT\')\n        _require(_positive(value[\'rva\']) and value[\'rva\'] == expected[\'exports\'][name]\n                 and _positive(value[\'address\']) and value[\'address\'] == module[\'base\'] + value[\'rva\'],\n                 \'EXPORT_BINDING\', \'Export address/RVA mismatch: \' + name)\n\n\nclass _WindowsAPI:\n    """Lazy query-only Win32 adapter. Handles never include mutation rights."""\n    def __init__(self):\n        _require(os.name == \'nt\' and c.sizeof(c.c_void_p) == 8,\n                 \'PLATFORM\', \'64-bit Windows required; no fallback\')\n        self.k = c.WinDLL(\'kernel32\', use_last_error=True)\n        self.n = c.WinDLL(\'ntdll\', use_last_error=True)\n        specs = {\n            \'OpenProcess\': (w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]),\n            \'GetProcessId\': (w.DWORD, [w.HANDLE]),\n            \'GetProcessTimes\': (w.BOOL, [w.HANDLE] + [c.POINTER(w.FILETIME)] * 4),\n            \'WaitForSingleObject\': (w.DWORD, [w.HANDLE, w.DWORD]),\n            \'QueryInformationJobObject\': (w.BOOL, [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)]),\n            \'K32EnumProcessModulesEx\': (w.BOOL, [w.HANDLE, c.POINTER(w.HMODULE), w.DWORD, c.POINTER(w.DWORD), w.DWORD]),\n            \'K32GetModuleFileNameExW\': (w.DWORD, [w.HANDLE, w.HMODULE, w.LPWSTR, w.DWORD]),\n            \'K32GetModuleInformation\': (w.BOOL, [w.HANDLE, w.HMODULE, c.c_void_p, w.DWORD]),\n            \'CloseHandle\': (w.BOOL, [w.HANDLE]),\n        }\n        for name, (restype, argtypes) in specs.items():\n            function = getattr(self.k, name)\n            function.restype, function.argtypes = restype, argtypes\n        self.n.NtQueryInformationProcess.restype = c.c_long\n        self.n.NtQueryInformationProcess.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.ULONG, c.POINTER(w.ULONG)]\n\n    def _ok(self, result, code):\n        _require(bool(result), code, \'Windows query failed: \' + str(c.get_last_error()))\n\n    def open(self, pid):\n        handle = self.k.OpenProcess(_READ_RIGHTS, False, pid)\n        self._ok(handle, \'PROCESS_OPEN\')\n        return handle\n\n    def identity(self, handle):\n        pid = int(self.k.GetProcessId(handle))\n        self._ok(pid, \'HANDLE_PID\')\n        times = [w.FILETIME() for _ in range(4)]\n        self._ok(self.k.GetProcessTimes(handle, *(c.byref(v) for v in times)), \'PROCESS_TIMES\')\n        creation = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime\n        _require(_positive(creation), \'PROCESS_TIMES\', \'Missing process creation time\')\n        # Zero-time state query only: never wait or poll.\n        _require(self.k.WaitForSingleObject(handle, 0) == 258, \'PROCESS_DEAD\', \'Process must still be alive\')\n        return pid, creation\n\n    def parent_pid(self, handle):\n        class Basic(c.Structure):\n            _fields_ = [(\'exit_status\', c.c_long), (\'peb\', c.c_void_p),\n                        (\'affinity\', c.c_size_t), (\'priority\', c.c_long),\n                        (\'pid\', c.c_size_t), (\'parent\', c.c_size_t)]\n        info, returned = Basic(), w.ULONG()\n        status = self.n.NtQueryInformationProcess(handle, 0, c.byref(info), c.sizeof(info), c.byref(returned))\n        _require(status == 0 and returned.value == c.sizeof(info),\n                 \'PROCESS_ANCESTRY\', \'Incomplete/failed live process ancestry query\')\n        return int(info.parent)\n\n    def job_pids(self):\n        # NULL queries the calling controller\'s current retained job. A fixed\n        # bounded buffer refuses truncation rather than resizing/polling.\n        size = 8 + _MAX_JOB_PIDS * c.sizeof(c.c_size_t)\n        buffer, returned = c.create_string_buffer(size), w.DWORD()\n        self._ok(self.k.QueryInformationJobObject(None, 3, buffer, size, c.byref(returned)), \'JOB_QUERY\')\n        assigned, listed = struct.unpack_from(\'<II\', buffer.raw)\n        _require(0 < assigned == listed <= _MAX_JOB_PIDS\n                 and 8 + listed * c.sizeof(c.c_size_t) <= returned.value <= size,\n                 \'JOB_INCOMPLETE\', \'Current-job PID snapshot is incomplete/unknown\')\n        pids = [int(c.c_size_t.from_buffer(buffer, 8 + i * c.sizeof(c.c_size_t)).value)\n                for i in range(listed)]\n        _require(len(set(pids)) == listed and all(_positive(p) and p <= 0xffffffff for p in pids),\n                 \'JOB_INCOMPLETE\', \'Invalid/duplicate current-job PID snapshot\')\n        return sorted(pids)\n\n    def module(self, handle, path):\n        modules, needed = (w.HMODULE * _MAX_MODULES)(), w.DWORD()\n        self._ok(self.k.K32EnumProcessModulesEx(handle, modules, c.sizeof(modules), c.byref(needed), 3),\n                 \'MODULE_ENUM\')\n        _require(0 < needed.value <= c.sizeof(modules) and needed.value % c.sizeof(w.HMODULE) == 0,\n                 \'MODULE_INCOMPLETE\', \'Module enumeration incomplete/unknown\')\n        class Info(c.Structure):\n            _fields_ = [(\'base\', c.c_void_p), (\'size\', w.DWORD), (\'entry\', c.c_void_p)]\n        found = []\n        for index in range(needed.value // c.sizeof(w.HMODULE)):\n            text = c.create_unicode_buffer(32768)\n            length = self.k.K32GetModuleFileNameExW(handle, modules[index], text, len(text))\n            _require(0 < length < len(text) - 1, \'MODULE_PATH\', \'Unknown/truncated live module path\')\n            if text.value == path:\n                info = Info()\n                self._ok(self.k.K32GetModuleInformation(handle, modules[index], c.byref(info), c.sizeof(info)),\n                         \'MODULE_INFO\')\n                found.append(dict(path=text.value, base=int(info.base or 0), size=int(info.size)))\n        _require(len(found) == 1, \'MODULE_NOT_UNIQUE\', \'Exactly one pinned live module required\')\n        return found[0]\n\n    def close(self, handle):\n        self._ok(self.k.CloseHandle(handle), \'HANDLE_CLOSE\')\n\n\ndef _api_factory():\n    try:\n        return _WindowsAPI()\n    except (OSError, AttributeError) as exc:\n        raise BindingRefused(\'WINDOWS_API\', \'Required read-only Windows API unavailable\') from exc\n\n\ndef _job_proof(api, required):\n    pids = api.job_pids()\n    _require(type(pids) is list and pids and len(pids) <= _MAX_JOB_PIDS\n             and len(set(pids)) == len(pids) and all(_positive(p) for p in pids)\n             and set(required).issubset(pids), \'JOB_MEMBERSHIP\', \'Actual/launch/controller current-job membership unproved\')\n    return dict(schema=\'plan15.current-job-proof.r1\', complete=True,\n                caller_pid=os.getpid(), required_pids=sorted(set(required)),\n                member_count=len(pids), member_pids=sorted(pids),\n                authority=\'QueryInformationJobObject(NULL), calling controller current retained job\')\n\n\ndef _checked_expected(expected):\n    _validate_expected(expected)\n    trusted = read_expected_exports(expected[\'path\'], expected[\'sha256\'])\n    _require(expected == trusted, \'EXPECTED_TAMPER\', \'Supplied metadata differs from pinned parsed bytes\')\n    return trusted\n\n\ndef _receipt(api, handle, pid, creation, expected, costs=None):\n    _require(api.identity(handle) == (pid, creation), \'PROCESS_CHANGED\', \'Retained process identity changed\')\n    if costs is not None:\n        costs[\'module_query_calls\'] += 1\n    module = api.module(handle, expected[\'path\'])\n    _keys(module, (\'path\', \'base\', \'size\'), \'LIVE_MODULE_SCHEMA\')\n    _require(type(module[\'path\']) is str and _positive(module[\'base\'])\n             and _positive(module[\'size\']), \'LIVE_MODULE_VALUE\', \'Invalid live module metadata\')\n    receipt = dict(schema=\'plan15.native-binding.r1\', pid=pid, creation_filetime=creation,\n                   module=dict(module, sha256=expected[\'sha256\']),\n                   exports={name: dict(address=module[\'base\'] + rva, rva=rva)\n                            for name, rva in expected[\'exports\'].items()})\n    validate_receipt(receipt, expected)\n    _require(api.identity(handle) == (pid, creation), \'PROCESS_CHANGED\', \'Process exited/changed during module query\')\n    return receipt\n\n\nclass BoundProcess:\n    """Authenticated actual interpreter, holding only a read-only process handle."""\n    def __init__(self, api, handle, pid, creation, owner_record):\n        self.pid, self.creation_filetime = pid, creation\n        self.owner_record = owner_record\n        self._api, self._handle = api, handle\n        self._cached = None\n\n    def query(self, expected):\n        started = time.perf_counter()\n        costs = self.owner_record[\'costs\']\n        costs[\'query_calls\'] += 1\n        try:\n            _require(self._handle is not None, \'PROCESS_CLOSED\', \'Bound process is closed\')\n            _require(self.owner_record[\'query_failure\'] is None,\n                     \'BINDING_FAILED\', \'Earlier binding query failed; no retry/recapture\')\n            expected = _checked_expected(expected)\n            proof = _job_proof(self._api, (os.getpid(), self.pid))\n            receipt = _receipt(self._api, self._handle, self.pid, self.creation_filetime, expected, costs)\n            if self._cached is not None:\n                _require(receipt == self._cached, \'MODULE_LIFETIME_CHANGED\', \'Previously bound source/module changed; no recapture\')\n                costs[\'cached_receipt_reuses\'] += 1\n            self._cached = receipt\n            self.owner_record[\'last_query_job_proof\'] = proof\n            self.owner_record[\'query_failure\'] = None\n            return dict(receipt, module=dict(receipt[\'module\']),\n                        exports={n: dict(v) for n, v in receipt[\'exports\'].items()})\n        except BindingRefused as exc:\n            if self.owner_record[\'query_failure\'] is None:\n                self.owner_record[\'query_failure\'] = dict(code=exc.code, message=exc.message)\n            raise\n        finally:\n            costs[\'query_seconds\'] += time.perf_counter() - started\n\n    def close(self):\n        if self._handle is None:\n            return\n        started = time.perf_counter()\n        try:\n            self._api.close(self._handle)\n            self._handle = None\n            self.owner_record[\'closed\'] = True\n            self.owner_record[\'close_failure\'] = None\n        except BindingRefused as exc:\n            self.owner_record[\'close_failure\'] = dict(code=exc.code, message=exc.message)\n            raise\n        finally:\n            self.owner_record[\'costs\'][\'close_seconds\'] += time.perf_counter() - started\n\n\ndef open_admitted(pid, launch_pid, launch_handle):\n    """Authenticate at existing ready admission; close every partial own handle."""\n    started = time.perf_counter()\n    _require(_positive(pid) and pid <= 0xffffffff and _positive(launch_pid) and launch_pid <= 0xffffffff,\n             \'PROCESS_PID\', \'Exact positive DWORD PIDs required\')\n    _require(isinstance(launch_handle, int) and type(launch_handle) is not bool\n             and 0 < launch_handle < (1 << 64),\n             \'LAUNCH_HANDLE\', \'Retained launch handle required\')\n    api, actual, launch = _api_factory(), None, None\n    try:\n        borrowed_identity = api.identity(launch_handle)\n        _require(borrowed_identity[0] == launch_pid, \'LAUNCH_IDENTITY\', \'Launch handle PID mismatch\')\n        launch = api.open(launch_pid)\n        launch_identity = api.identity(launch)\n        _require(launch_identity == borrowed_identity, \'LAUNCH_IDENTITY\', \'Launch handle creation mismatch\')\n        actual = api.open(pid)\n        actual_identity = api.identity(actual)\n        _require(actual_identity[0] == pid, \'PROCESS_IDENTITY\', \'Actual interpreter handle PID mismatch\')\n        parent = api.parent_pid(actual)\n        relationship = \'same-process\' if pid == launch_pid else \'live-immediate-child\'\n        _require((pid == launch_pid and actual_identity == launch_identity)\n                 or (pid != launch_pid and parent == launch_pid and actual_identity[1] > launch_identity[1]),\n                 \'PROCESS_ANCESTRY\', \'Actual interpreter is not the live launcher/immediate child\')\n        proof = _job_proof(api, (os.getpid(), launch_pid, pid))\n        _require(api.identity(launch_handle) == launch_identity and api.identity(actual) == actual_identity,\n                 \'PROCESS_CHANGED\', \'Process changed during admission\')\n        api.close(launch)\n        launch = None\n        record = dict(schema=\'plan15.native-admission.r1\', pid=pid,\n                      creation_filetime=actual_identity[1], launch_pid=launch_pid,\n                      launch_creation_filetime=launch_identity[1], actual_parent_pid=parent,\n                      relationship=relationship, read_only_actual_handle=True,\n                      job_proof=proof, closed=False, close_failure=None, query_failure=None,\n                      costs=dict(open_seconds=time.perf_counter() - started, query_seconds=0.0,\n                                 query_calls=0, module_query_calls=0, cached_receipt_reuses=0,\n                                 close_seconds=0.0))\n        result = BoundProcess(api, actual, pid, actual_identity[1], record)\n        actual = None\n        return result\n    finally:\n        errors = []\n        for handle in (launch, actual):\n            if handle is not None:\n                try:\n                    api.close(handle)\n                except BindingRefused as exc:\n                    errors.append(exc.code)\n        if errors:\n            raise BindingRefused(\'ADMISSION_CLEANUP\', \',\'.join(errors))\n\n\ndef capture_self(expected, bound_exports):\n    """Observe already-loaded ctypes pointers; never resolve/load MPFR or H3."""\n    expected = _checked_expected(expected)\n    _keys(bound_exports, EXPORT_NAMES, \'BOUND_EXPORTS\')\n    api, handle = _api_factory(), None\n    try:\n        pid = os.getpid()\n        handle = api.open(pid)\n        actual_pid, creation = api.identity(handle)\n        _require(actual_pid == pid, \'PROCESS_IDENTITY\', \'Self handle does not name current process\')\n        receipt = _receipt(api, handle, pid, creation, expected)\n        for name in EXPORT_NAMES:\n            function = bound_exports[name]\n            _require(isinstance(function, c._CFuncPtr), \'BOUND_POINTER\', \'Actual ctypes function required: \' + name)\n            address = c.cast(function, c.c_void_p).value\n            _require(type(address) is int and address == receipt[\'exports\'][name][\'address\'],\n                     \'BOUND_POINTER\', \'Loaded function differs from pinned export: \' + name)\n        return receipt\n    finally:\n        if handle is not None:\n            api.close(handle)\n'
_ASSEMBLY_MPFR_SHA256 = 'b81a548eb7a23d4e3acbe296f1eff077a0b284617a2c1cc53a1ccdb0637b52b8'
# gmpy2's MPFR DLL in this interpreter's own environment (exec_prefix\Lib\site-packages), injected into the
# embedded policy, which imports nothing that could compute it. The contract's pinned path fixes the environment.
_ASSEMBLY_MPFR_PATH = os.path.join(sys.exec_prefix, 'Lib', 'site-packages', 'gmpy2.libs', 'libmpfr-6.dll')
_MPFR_EXPORT_NAMES = ('mpfr_mul', 'mpfr_add', 'mpfr_set', 'mpfr_less_p', 'mpfr_greater_p', 'mpfr_lessequal_p', 'mpfr_regular_p', 'mpfr_sgn', 'mpfr_get_exp', 'mpfr_flags_save', 'mpfr_flags_clear', 'mpfr_flags_restore', 'mpfr_get_emin', 'mpfr_get_emax', 'mpfr_zero_p', 'mpfr_number_p', 'mpfr_signbit', 'mpfr_set_zero')
_ASSEMBLY_POLICY_SOURCE = '"""Source-only Plan15 assembly comparison policy; no scientific eligibility.\n\nThe caller injects MPFR_DLL_PATH (gmpy2\'s MPFR DLL in the caller\'s own interpreter environment).\nThis module has no IO, compilation, process inspection, pickle decoding or cache.\nOnly observe() constructs evidence; validation reconstructs it from retained raw\ntext. A comparison identity concerns emitted text under this explicit policy,\nnever numerical equivalence or literal diagnostic-byte equivalence.\n"""\n\nPOLICY_VERSION = "plan15.assembly-comparison.r2"\nCONTEXT_SCHEMA = "plan15.assembly-context.r1"\nRECORD_SCHEMA = "plan15.assembly-observation.r1"\nMAX_ASSEMBLY_BYTES = 2097152\nNATIVE_BINDING_SCHEMA = "plan15.native-binding.r1"\nMPFR_DLL_SHA256 = "b81a548eb7a23d4e3acbe296f1eff077a0b284617a2c1cc53a1ccdb0637b52b8"\nMPFR_DLL_PATH = None  # injected by the caller; no machine path is written here\nMPFR_EXPORTS = (\'mpfr_mul\', \'mpfr_add\', \'mpfr_set\', \'mpfr_less_p\', \'mpfr_greater_p\', \'mpfr_lessequal_p\', \'mpfr_regular_p\', \'mpfr_sgn\', \'mpfr_get_exp\', \'mpfr_flags_save\', \'mpfr_flags_clear\', \'mpfr_flags_restore\', \'mpfr_get_emin\', \'mpfr_get_emax\', \'mpfr_zero_p\', \'mpfr_number_p\', \'mpfr_signbit\', \'mpfr_set_zero\')\nEMITTER_PINS = {\n    "cpu.py": "646ae6bd4170786750299571f03db0bf4d7832fd1954c4047239a809c7f406b1",\n    "pythonapi.py": "bf5548155e0750c3d0073be0b913e4b4f2749482a2b23304e20602073a6b2836",\n    "base.py": "7c834586dbb58358420b88c0ce3a73037fa0318bd4ece501762cd83892d5f33b",\n    "config.py": "cf057d6e36976c7422e36ebc24d7c45d359760d0cb0422c22f75cfee49d1927d",\n}\nFUNCTIONS = ("_classes", "_four", "_product", "_pair_dots")\nSIGNATURE_TEXTS = (\n    "(Array(int64, 2, \'C\', False, aligned=True), Array(int64, 2, \'C\', False, aligned=True))",\n    "(Array(int64, 1, \'C\', False, aligned=True), int64, int64, int64, int64)",\n    "(Array(int64, 1, \'C\', False, aligned=True), int8, int8, int64, int64, int64, int64)",\n    "(Array(int64, 2, \'C\', False, aligned=True), Array(int64, 2, \'C\', False, aligned=True), Array(int8, 2, \'C\', False, aligned=True), Array(bool, 1, \'C\', False, aligned=True), Array(int64, 2, \'C\', False, aligned=True), Array(int64, 2, \'C\', False, aligned=True), Array(int8, 2, \'C\', False, aligned=True), Array(int64, 1, \'C\', False, aligned=True), Array(int64, 1, \'C\', False, aligned=True), Array(int32, 1, \'C\', False, aligned=True), Array(int32, 1, \'C\', False, aligned=True), Array(int64, 1, \'C\', False, aligned=True), bool, int64, int64)",\n)\nCONTEXT_KEYS = (\n    "schema", "process_id", "source_generation", "emitter_pins", "source_pins", "route", "build",\n    "native_runtime", "native_binding",\n)\nBUILD_KEYS = (\n    "compiled_assembly_sha256", "disk_jit_cache", "fastmath", "gmpy2",\n    "llvmlite", "load_seconds", "mpfr", "mpfr_dll",\n    "mpfr_dll_sha256", "nogil", "numba", "signatures",\n)\nSIGNATURE_KEYS = (\n    "byte_end", "byte_start", "function", "function_index", "sha256",\n    "signature", "signature_index",\n)\nRECORD_KEYS = (\n    "schema", "status", "scientific_eligibility", "equivalence_claim",\n    "policy", "context", "signatures", "raw_text", "raw_sha256",\n    "raw_utf8_bytes", "joins", "units", "transformations", "comparison_sha256",\n)\nEXCLUDED_PROCESS_FIELDS = (\n    "context.process_id", "context.build.compiled_assembly_sha256",\n    "context.build.load_seconds", "signatures[].sha256", "raw_text",\n    "raw_sha256", "raw_utf8_bytes", "transformations",\n    "units[].raw_sha256", "units[].raw_utf8_bytes", "units[].consumer_evidence",\n    "context.native_binding.pid", "context.native_binding.creation_filetime",\n    "context.native_binding.module.base", "context.native_binding.exports.*.address",\n)\n\n\nclass AssemblyIdentityError(ValueError):\n    """Fail-closed refusal with a stable machine-readable reason code."""\n\n    def __init__(self, code, detail):\n        self.code = code\n        self.detail = detail\n        super().__init__(code + ": " + detail)\n\n\ndef _require(condition, code, detail):\n    if not condition:\n        raise AssemblyIdentityError(code, detail)\n\n\ndef _keys(value, expected, label):\n    _require(type(value) is dict and set(value) == set(expected),\n             "SCHEMA", label + " has missing/unknown keys or is not a dict")\n\n\ndef _hash(text):\n    import hashlib\n    return hashlib.sha256(text.encode("utf-8")).hexdigest()\n\n\ndef _json(value):\n    import json\n\n    def supported(item, depth=0):\n        _require(depth <= 64, "JSON", "data exceeds bounded JSON nesting")\n        if type(item) is dict:\n            _require(all(type(key) is str for key in item), "JSON", "JSON object keys must be strings")\n            for child in item.values():\n                supported(child, depth + 1)\n        elif type(item) in (list, tuple):\n            for child in item:\n                supported(child, depth + 1)\n        else:\n            _require(type(item) in (str, int, float, bool, type(None)),\n                     "JSON", "unsupported exact JSON value type")\n\n    supported(value)\n    try:\n        return json.dumps(value, sort_keys=True, separators=(",", ":"),\n                          ensure_ascii=True, allow_nan=False)\n    except (TypeError, ValueError, OverflowError) as exc:\n        raise AssemblyIdentityError("JSON", "non-canonical JSON data") from exc\n\n\ndef _copy(value):\n    import json\n    return json.loads(_json(value))\n\n\ndef _sha(value, label):\n    _require(type(value) is str and len(value) == 64\n             and all(c in "0123456789abcdef" for c in value),\n             "SHA256", label + " is not a lowercase SHA256")\n\n\ndef _strings(value, label):\n    _require(type(value) is dict and bool(value), "SCHEMA", label + " is empty/not a dict")\n    for key, item in value.items():\n        _require(type(key) is str and bool(key) and type(item) is str and bool(item),\n                 "SCHEMA", label + " requires nonempty string keys/values")\n\n\ndef _policy():\n    return {\n        "version": POLICY_VERSION,\n        "emitter_pins": dict(EMITTER_PINS),\n        "grammar": "numba-0.65.1-llvmlite-0.47.0-x86_64-elf-text.r2",\n        "exceptions": ["pickle-object-id-symbols", "cpucontext-symbol-and-reporting-asciz-address",\n                       "independently-bound-mpfr-export-dynamic-globals-and-linked-quad"],\n        "excluded_process_fields": list(EXCLUDED_PROCESS_FIELDS),\n    }\n\n\ndef _native_binding(value, process_id, build):\n    """Validate the closed receipt without discovering native authority.\n\n    The receiver\'s independently reconstructed expected context supplies the\n    parsed pinned-byte size/RVAs and live process mapping.  Complete receipt\n    equality is mandatory in validate_evidence; this structural check alone\n    cannot establish executable-section membership, forwarding or ownership.\n    """\n    _keys(value, ("schema", "pid", "creation_filetime", "module", "exports"), "native_binding")\n    _require(value["schema"] == NATIVE_BINDING_SCHEMA,\n             "BINDING_SCHEMA", "unsupported native binding")\n    for name in ("pid", "creation_filetime"):\n        _require(type(value[name]) is int and 0 < value[name] < 2**64,\n                 "BINDING_PROCESS", "positive exact native " + name + " required")\n    _require(value["pid"] == process_id, "BINDING_PROCESS", "binding/context PID differs")\n    module = value["module"]\n    _keys(module, ("path", "sha256", "base", "size"), "native_binding.module")\n    _require(type(MPFR_DLL_PATH) is str and module["path"] == MPFR_DLL_PATH == build["mpfr_dll"]\n             and module["sha256"] == MPFR_DLL_SHA256 == build["mpfr_dll_sha256"],\n             "BINDING_MODULE", "native module/build pin differs")\n    _require(type(module["base"]) is int and 0 < module["base"] < 2**64\n             and type(module["size"]) is int and 0 < module["size"] < 2**32\n             and module["base"] + module["size"] <= 2**64,\n             "BINDING_MODULE", "invalid native image range")\n    _keys(value["exports"], MPFR_EXPORTS, "native_binding.exports")\n    seen = set()\n    for name in MPFR_EXPORTS:\n        item = value["exports"][name]\n        _keys(item, ("address", "rva"), "native_binding.exports." + name)\n        _require(type(item["rva"]) is int and 0 < item["rva"] < module["size"]\n                 and type(item["address"]) is int and 0 < item["address"] < 2**64\n                 and item["address"] == module["base"] + item["rva"],\n                 "BINDING_EXPORT", "invalid/out-of-image native export " + name)\n        _require(item["rva"] not in seen, "BINDING_ALIAS", "aliased native exports refused")\n        seen.add(item["rva"])\n    return value\n\n\ndef _context(context):\n    # The native reporter uses tuples; transport uses JSON arrays. Canonicalise\n    # those containers only, preserving every key/value and all numeric types.\n    _require(type(context) is dict, "SCHEMA", "context is not a dict")\n    value = _copy(context)\n    _keys(value, CONTEXT_KEYS, "context")\n    _require(value["schema"] == CONTEXT_SCHEMA, "CONTEXT_VERSION", "unsupported context")\n    _require(type(value["process_id"]) is int and value["process_id"] > 0,\n             "PROCESS", "actual positive process PID required")\n    _keys(value["source_generation"],\n          ("composition_sha256", "profile_sha256", "manifest_sha256", "contract_sha256"),\n          "source_generation")\n    for name, sha in value["source_generation"].items():\n        _sha(sha, name)\n    _require(value["emitter_pins"] == EMITTER_PINS,\n             "EMITTER_SOURCE", "unsupported/incomplete emitter pins")\n    pins = value["source_pins"]\n    _strings(pins, "source_pins")\n    for name, sha in pins.items():\n        _sha(sha, name)\n    for name, sha in EMITTER_PINS.items():\n        matches = [item for path, item in pins.items()\n                   if path.replace("\\\\", "/").rsplit("/", 1)[-1] == name]\n        _require(matches == [sha], "EMITTER_SOURCE", "source_pins must contain unique " + name)\n    _require(value["route"] == "compiled", "ROUTE", "compiled observation required")\n    build = value["build"]\n    _keys(build, BUILD_KEYS, "build")\n    for name in ("compiled_assembly_sha256", "mpfr_dll_sha256"):\n        _sha(build[name], "build." + name)\n    for name, expected in (("fastmath", False), ("disk_jit_cache", False), ("nogil", True)):\n        _require(type(build[name]) is bool and build[name] is expected,\n                 "BUILD_FLAGS", "unsupported " + name)\n    for name, expected in (("numba", "0.65.1"), ("llvmlite", "0.47.0"),\n                           ("gmpy2", "2.3.2"), ("mpfr", "MPFR 4.2.2")):\n        _require(type(build[name]) is str and build[name] == expected,\n                 "TOOLCHAIN", "unsupported " + name)\n    _require(type(build["signatures"]) is int and build["signatures"] == 4,\n             "SIGNATURE", "four compiled signatures required")\n    _require(type(build["mpfr_dll"]) is str and bool(build["mpfr_dll"]),\n             "NATIVE", "MPFR DLL path required")\n    _require(type(build["load_seconds"]) is float and build["load_seconds"] >= 0,\n             "BUILD_COST", "nonnegative finite float load_seconds required")\n    native = value["native_runtime"]\n    _keys(native, ("backend", "exact", "executable", "flags", "options", "python", "warnings"),\n          "native_runtime")\n    _require(native["backend"] == "gmpy2", "NATIVE", "gmpy2 backend required")\n    for name in ("executable", "python"):\n        _require(type(native[name]) is str and bool(native[name]), "NATIVE", name + " required")\n    _keys(native["exact"], ("binaries", "versions"), "native_runtime.exact")\n    _keys(native["exact"]["binaries"],\n          ("gmpy2:libgcc_s_seh-1.dll", "gmpy2:libgmp-10.dll", "gmpy2:libmpc-3.dll",\n           "gmpy2:libmpfr-6.dll", "gmpy2:libwinpthread-1.dll", "gmpy2_extension"),\n          "native binaries")\n    _strings(native["exact"]["binaries"], "native binaries")\n    _keys(native["exact"]["versions"],\n          ("exact_arithmetic", "gmp", "gmp_binary_scope", "gmpy2"), "native versions")\n    _strings(native["exact"]["versions"], "native versions")\n    _require(native["exact"]["binaries"]["gmpy2:libmpfr-6.dll"] == build["mpfr_dll"],\n             "NATIVE", "MPFR binary/build paths disagree")\n    _require(type(native["flags"]) is list and len(native["flags"]) == 18,\n             "NATIVE", "complete Python flags required")\n    for index, flag in enumerate(native["flags"]):\n        _require(type(flag) is (bool if index in (13, 16) else int),\n                 "NATIVE", "Python flag type differs")\n    for name in ("options", "warnings"):\n        _require(type(native[name]) is list and all(type(x) is str for x in native[name]),\n                 "NATIVE", name + " must contain strings")\n    _native_binding(value["native_binding"], value["process_id"], build)\n    return value\n\n\ndef _signatures(signatures):\n    _require(type(signatures) is list and len(signatures) == 4,\n             "SIGNATURE", "four ordered signature records required")\n    result = _copy(signatures)\n    for index, item in enumerate(result):\n        _keys(item, SIGNATURE_KEYS, "signature")\n        _require(item["function"] == FUNCTIONS[index]\n                 and item["signature"] == SIGNATURE_TEXTS[index],\n                 "SIGNATURE", "function/signature ABI or ordering differs")\n        for name in ("byte_start", "byte_end", "function_index", "signature_index"):\n            _require(type(item[name]) is int and item[name] >= 0,\n                     "SIGNATURE", name + " must be a nonnegative int")\n        _require(item["function_index"] == index and item["signature_index"] == 0,\n                 "SIGNATURE", "function/signature indices differ")\n        _require(item["byte_end"] > item["byte_start"], "SIGNATURE", "empty/reversed unit")\n        _sha(item["sha256"], "signature sha256")\n    return result\n\n\ndef source_signature_key(context, signatures):\n    """Exact cache guard; reuse only if this key and actual loader pins match.\n\n    The caller must supply the actual PID, current sealed source/build metadata\n    and dispatcher signatures; the observer does not discover or trust a cache.\n    """\n    return _hash(_json({"policy": _policy(), "context": _context(context),\n                        "signatures": _signatures(signatures)}))\n\n\ndef _unit(text, signature, process_id, native_binding):\n    import re\n    # ASCII was checked by observe; character offsets are exact UTF-8 offsets.\n    lines = text.splitlines(keepends=True)\n    starts = []\n    offset = 0\n    for line in lines:\n        starts.append(offset)\n        offset += len(line)\n    pickle_token = re.compile(r"\\.const\\.(pickledata|picklebuf)\\.([1-9][0-9]*)(\\.sha1)?")\n    cpu_token = re.compile(r"<numba\\.core\\.cpu\\.CPUContext object at 0x([0-9A-Fa-f]{16})>")\n    dynamic_token = re.compile(r"numba\\.dynamic\\.globals\\.([1-9a-f][0-9a-f]{0,15})(\\.[1-9][0-9]{0,3})?")\n    native_targets = {item["address"]: (name, item["rva"])\n                      for name, item in native_binding["exports"].items()}\n    dynamic_occurrences = {}\n    dynamic_targets = {}\n    pickle_ids = {}\n    pickle_occurrences = {}\n    cpu_occurrences = {}\n    replacements = []\n    definitions = {}\n    consumer_evidence = []\n    wrapper = None\n\n    def replacement(line_index, match, group, canonical, kind, role, symbol, target=None):\n        start = starts[line_index] + match.start(group)\n        end = starts[line_index] + match.end(group)\n        replacements.append({\n            "process_id": process_id,\n            "function_index": signature["function_index"],\n            "function": signature["function"],\n            "signature_index": signature["signature_index"],\n            "unit_byte_start": start, "unit_byte_end": end,\n            "byte_start": signature["byte_start"] + start,\n            "byte_end": signature["byte_start"] + end,\n            "line": line_index + 1, "kind": kind, "role": role,\n            "before": match.group(group), "after": canonical, "symbol": symbol,\n        })\n        if target is not None:\n            replacements[-1].update(export_name=target[0], export_rva=target[1],\n                                     instance=target[2])\n\n    for index, line in enumerate(lines):\n        body = line[:-1] if line.endswith("\\n") else line\n        # Wrapper ownership is taken from the actual assembly, not a summary.\n        if body.startswith("cfunc.") and body.endswith(":"):\n            wrapper = body[:-1]\n        if body.startswith(".Lfunc_end"):\n            wrapper = None\n        dm = list(dynamic_token.finditer(body))\n        if "numba.dynamic.globals" in body:\n            _require(len(dm) == 1 and body.count("numba.dynamic.globals") == 1,\n                     "DYNAMIC_GRAMMAR", "unrecognised/ambiguous dynamic global")\n            match = dm[0]\n            address_text, instance = match.groups()\n            symbol = match.group(0)\n            address = int(address_text, 16)\n            _require(address in native_targets, "DYNAMIC_TARGET", "unproved native target")\n            name, rva = native_targets[address]\n            target = (name, rva, instance or "")\n            canonical = name + "_rva_" + format(rva, "x")\n            role = None\n            if body == symbol + ":":\n                role = "definition"\n            elif body == "\\t.type\\t" + symbol + ",@object":\n                role = "type"\n            elif body == "\\t.weak\\t" + symbol:\n                role = "weak"\n            elif body == "\\t.size\\t" + symbol + ", 8":\n                role = "size"\n            elif re.fullmatch(r"\\tmovabsq\\t\\$" + re.escape(symbol) + r", %(rax|r15)", body):\n                role = "instruction-reference"\n            _require(role is not None, "DYNAMIC_GRAMMAR", "unsupported native global use/alias")\n            dynamic_occurrences.setdefault(symbol, []).append((index, role))\n            dynamic_targets[symbol] = (address, target)\n            replacement(index, match, 1, canonical, "mpfr-export-address", role, symbol, target)\n        pm = list(pickle_token.finditer(body))\n        if ".const.pickle" in body:\n            _require(len(pm) == 1 and body.count(".const.pickle") == 1,\n                     "PICKLE_GRAMMAR", "unrecognised/ambiguous pickle occurrence")\n            match = pm[0]\n            family, object_id, suffix = match.groups()\n            symbol = match.group(0)\n            _require(not suffix or family == "pickledata", "PICKLE_GRAMMAR", "buf.sha1 unsupported")\n            # Only entire, source-observed symbol positions are recognised.\n            role = None\n            if body == symbol + ":":\n                role = "definition"\n            elif body == "\\t.type\\t" + symbol + ",@object":\n                role = "type"\n            elif re.fullmatch(r"\\t.size\\t" + re.escape(symbol) + r", [1-9][0-9]*", body):\n                role = "size"\n            elif body == "\\t.quad\\t" + symbol:\n                role = "quad-reference"\n            elif body == "\\tmovabsq\\t$" + symbol + ", %" + (\n                    "rax" if family == "picklebuf" else "r8" if suffix else "rcx"):\n                role = "instruction-reference"\n            _require(role is not None, "PICKLE_GRAMMAR", "unsupported symbol use/alias: " + body)\n            pickle_ids.setdefault(object_id, str(len(pickle_ids) + 1))\n            pickle_occurrences.setdefault(symbol, []).append((index, role))\n            if role == "definition":\n                _require(symbol not in definitions, "PICKLE_DEFINITION", "duplicate definition")\n                definitions[symbol] = index\n            replacement(index, match, 2, pickle_ids[object_id], "pickle-object-id", role, symbol)\n        cm = list(cpu_token.finditer(body))\n        if "CPUContext" in body:\n            _require(len(cm) == 1 and body.count("CPUContext") == 1,\n                     "CPU_GRAMMAR", "unrecognised/ambiguous CPUContext occurrence")\n            match = cm[0]\n            address = match.group(1)\n            _require(int(address, 16) > 0, "CPU_GRAMMAR", "null object representation unsupported")\n            representation = match.group(0)\n            symbol = \'".const.\' + representation + \'"\'\n            role = None\n            if body == symbol + ":":\n                role = "definition"\n            elif body == "\\t.type\\t" + symbol + ",@object":\n                role = "type"\n            elif body == "\\t.size\\t" + symbol + ", 57":\n                role = "size"\n            elif body == \'\\t.asciz\\t"\' + representation + \'"\':\n                role = "reporting-payload"\n            elif body == "\\tmovabsq\\t$" + symbol + ", %rcx":\n                role = "reporting-reference"\n                wrapper_prefix = ("cfunc._ZN28private_heat_compiled_dot_r1"\n                                  + str(len(signature["function"])) + signature["function"] + "B")\n                _require(wrapper is not None and wrapper.startswith(wrapper_prefix),\n                         "CPU_CONSUMER", "reference outside corresponding cfunc wrapper")\n                tails = (\n                    "\\tmovabsq\\t$PyUnicode_FromString, %rax\\n\\tcallq\\t*%rax\\n"\n                    "\\tmovabsq\\t$PyErr_WriteUnraisable, %rbx\\n\\tmovq\\t%rax, %rdi\\n"\n                    "\\tmovq\\t%rdi, %rcx\\n\\tcallq\\t*%rbx\\n",\n                    "\\tmovabsq\\t$PyUnicode_FromString, %rax\\n\\tcallq\\t*%rax\\n"\n                    "\\tmovabsq\\t$PyErr_WriteUnraisable, %r14\\n\\tmovq\\t%rax, %rbx\\n"\n                    "\\tmovq\\t%rbx, %rcx\\n\\tcallq\\t*%r14\\n",\n                )\n                tail = "".join(lines[index + 1:index + 7])\n                _require(tail in tails, "CPU_CONSUMER", "reporting consumer sequence differs")\n                consumer_evidence.append({\n                    "process_id": process_id, "wrapper": wrapper,\n                    "symbol": symbol, "unit_byte_start": starts[index],\n                    "unit_byte_end": starts[index] + len(line) + len(tail),\n                    "byte_start": signature["byte_start"] + starts[index],\n                    "byte_end": signature["byte_start"] + starts[index] + len(line) + len(tail),\n                    "raw_text": line + tail,\n                    "consumer": ["PyUnicode_FromString", "PyErr_WriteUnraisable"],\n                })\n            _require(role is not None, "CPU_GRAMMAR", "unsupported CPUContext use/alias")\n            cpu_occurrences.setdefault(address, []).append((index, role))\n            replacement(index, match, 1, "0000000000000001", "cpucontext-address", role, symbol)\n\n    # Only source-observed declaration forms, with one exact pointer payload.\n    instances = {}\n    for symbol, occurrences in dynamic_occurrences.items():\n        for role in ("type", "weak", "definition", "size"):\n            _require(sum(found == role for _, found in occurrences) == 1,\n                     "DYNAMIC_DEFINITION", "missing/duplicate native " + role)\n        references = [i for i, role in occurrences if role == "instruction-reference"]\n        _require(bool(references), "DYNAMIC_REFERENCE", "unconsumed native global")\n        at = next(i for i, role in occurrences if role == "definition")\n        type_at = next(i for i, role in occurrences if role == "type")\n        address, target = dynamic_targets[symbol]\n        name, rva, instance = target\n        instances.setdefault(address, set()).add(instance)\n        prefix = ["\\t.type\\t" + symbol + ",@object\\n"]\n        if type_at + 1 < len(lines) and lines[type_at + 1] == \'\\t.section\\t.ldata,"awl",@progbits\\n\':\n            prefix.append(lines[type_at + 1])\n        declaration = prefix + ["\\t.weak\\t" + symbol + "\\n", "\\t.p2align\\t3, 0x0\\n",\n                                symbol + ":\\n", "\\t.quad\\t" + str(address) + "\\n",\n                                "\\t.size\\t" + symbol + ", 8\\n"]\n        _require(at == type_at + len(prefix) + 2\n                 and lines[type_at:type_at + len(declaration)] == declaration,\n                 "DYNAMIC_PAYLOAD", "native declaration/pointer/size/alignment link differs")\n        _require(next(i for i, role in occurrences if role == "weak") == at - 2\n                 and next(i for i, role in occurrences if role == "size") == at + 2,\n                 "DYNAMIC_DEFINITION", "native directives outside linked declaration")\n        payload = re.fullmatch(r"\\t.quad\\t([1-9][0-9]*)\\n", lines[at + 1])\n        _require(payload is not None, "DYNAMIC_PAYLOAD", "unsupported native pointer payload")\n        replacement(at + 1, payload, 1, name + "_rva_" + format(rva, "x"),\n                    "mpfr-export-pointer", "linked-quad-payload", symbol, target)\n        end = type_at + len(declaration)\n        consumer_evidence.append({\n            "process_id": process_id, "function_index": signature["function_index"],\n            "function": signature["function"], "signature_index": signature["signature_index"],\n            "symbol": symbol, "export_name": name, "export_rva": rva, "instance": instance,\n            "unit_byte_start": starts[type_at], "unit_byte_end": starts[end - 1] + len(lines[end - 1]),\n            "byte_start": signature["byte_start"] + starts[type_at],\n            "byte_end": signature["byte_start"] + starts[end - 1] + len(lines[end - 1]),\n            "raw_text": "".join(lines[type_at:end]), "consumer": "pinned-mpfr-function-address",\n            "references": [{"unit_byte_start": starts[i], "unit_byte_end": starts[i] + len(lines[i]),\n                            "byte_start": signature["byte_start"] + starts[i],\n                            "byte_end": signature["byte_start"] + starts[i] + len(lines[i]),\n                            "line": i + 1, "raw_text": lines[i]} for i in references],\n        })\n    for family in instances.values():\n        numbered = sorted(int(item[1:]) for item in family if item)\n        _require("" in family and numbered == list(range(1, len(numbered) + 1)),\n                 "DYNAMIC_INSTANCE", "missing/ambiguous native global instance linkage")\n\n    # Exact object declaration/body relationship, without interpreting payloads.\n    for object_id in pickle_ids:\n        data = ".const.pickledata." + object_id\n        sha1 = data + ".sha1"\n        buf = ".const.picklebuf." + object_id\n        _require(data in definitions and sha1 in definitions,\n                 "PICKLE_DEFINITION", "data/SHA1 definitions missing")\n        sizes = {}\n        for symbol in (data, sha1, buf):\n            occurrences = pickle_occurrences.get(symbol, [])\n            if symbol == buf and not occurrences:\n                continue\n            for role in ("definition", "type", "size"):\n                _require(sum(r == role for _, r in occurrences) == 1,\n                         "PICKLE_DEFINITION", "missing/duplicate " + role + " for " + symbol)\n            at = definitions[symbol]\n            _require(at >= 2 and lines[at - 2] == "\\t.type\\t" + symbol + ",@object\\n"\n                     and lines[at - 1] == "\\t.p2align\\t4, 0x0\\n",\n                     "PICKLE_DEFINITION", "unsupported declaration/alignment")\n            size_rows = [i for i, role in occurrences if role == "size"]\n            end = size_rows[0]\n            size_match = re.fullmatch(r"\\t.size\\t" + re.escape(symbol) + r", ([1-9][0-9]*)\\n", lines[end])\n            _require(size_match is not None, "PICKLE_DEFINITION", "malformed size")\n            sizes[symbol] = int(size_match.group(1))\n            if symbol != buf:\n                _require(end == at + 2 and re.fullmatch(r\'\\t.ascii\\t"(?:[^"\\\\\\n]|\\\\[^\\n])*"\\n\', lines[at + 1]) is not None,\n                         "PICKLE_PAYLOAD", "unsupported literal payload grammar")\n                if symbol == sha1:\n                    _require(sizes[symbol] == 20, "PICKLE_PAYLOAD", "SHA1 size must remain 20")\n            else:\n                expected = ["\\t.quad\\t" + data + "\\n", "\\t.long\\t" + str(sizes[data]) + "\\n",\n                            "\\t.zero\\t4\\n", "\\t.quad\\t" + sha1 + "\\n", "\\t.quad\\t0\\n",\n                            "\\t.long\\t0\\n", "\\t.zero\\t4\\n"]\n                _require(sizes[symbol] == 40 and lines[at + 1:end] == expected,\n                         "PICKLE_ALIAS", "buffer layout/data/SHA1 link differs")\n        for symbol in (data, sha1):\n            references = [(i, role) for i, role in pickle_occurrences[symbol]\n                          if role in ("quad-reference", "instruction-reference")]\n            expected_role = "quad-reference" if buf in definitions else "instruction-reference"\n            _require(len(references) == 1 and references[0][1] == expected_role,\n                     "PICKLE_REFERENCE", "missing/duplicate/unsupported data/SHA1 reference")\n            if buf in definitions:\n                expected_at = definitions[buf] + (4 if symbol == sha1 else 1)\n                _require(references[0][0] == expected_at,\n                         "PICKLE_ALIAS", "reference outside corresponding buffer")\n        if buf in definitions:\n            references = [role for _, role in pickle_occurrences[buf]\n                          if role in ("instruction-reference", "quad-reference")]\n            _require(references == ["instruction-reference"],\n                     "PICKLE_REFERENCE", "missing/duplicate/unsupported buffer reference")\n\n    expected_cpu = 0 if signature["function"] == "_four" else 1\n    _require(len(cpu_occurrences) == expected_cpu, "CPU_DEFINITION", "missing/extra context object")\n    for address, occurrences in cpu_occurrences.items():\n        _require(sorted(role for _, role in occurrences)\n                 == sorted(("type", "definition", "size", "reporting-payload", "reporting-reference")),\n                 "CPU_DEFINITION", "context def/ref/payload not one-to-one")\n        at = [i for i, role in occurrences if role == "definition"][0]\n        representation = "<numba.core.cpu.CPUContext object at 0x" + address + ">"\n        symbol = \'".const.\' + representation + \'"\'\n        expected = ["\\t.type\\t" + symbol + ",@object\\n", "\\t.p2align\\t4, 0x0\\n",\n                    symbol + ":\\n", \'\\t.asciz\\t"\' + representation + \'"\\n\',\n                    "\\t.size\\t" + symbol + ", 57\\n"]\n        _require(at >= 2 and lines[at - 2:at + 3] == expected,\n                 "CPU_DEFINITION", "context body/size/alignment differs")\n    _require(len(pickle_ids) == (4 if signature["function"] == "_classes" else 0),\n             "PICKLE_DEFINITION", "unexpected object family coverage")\n    replacements.sort(key=lambda item: item["unit_byte_start"])\n    transformed = []\n    cursor = 0\n    for item in replacements:\n        start, end = item["unit_byte_start"], item["unit_byte_end"]\n        _require(start >= cursor and text[start:end] == item["before"],\n                 "TRANSFORM", "overlap or raw offset mismatch")\n        transformed.extend((text[cursor:start], item["after"]))\n        cursor = end\n    transformed.append(text[cursor:])\n    return "".join(transformed), replacements, consumer_evidence\n\n\ndef _comparison_parts(policy, context, signatures, joins, units):\n    strict_context = _copy(context)\n    del strict_context["process_id"]\n    del strict_context["build"]["compiled_assembly_sha256"]\n    del strict_context["build"]["load_seconds"]\n    del strict_context["native_binding"]["pid"]\n    del strict_context["native_binding"]["creation_filetime"]\n    del strict_context["native_binding"]["module"]["base"]\n    for item in strict_context["native_binding"]["exports"].values():\n        del item["address"]\n    strict_signatures = _copy(signatures)\n    for item in strict_signatures:\n        del item["sha256"]\n    return {\n        "schema": "plan15.assembly-identity.r2", "policy": _copy(policy),\n        "context": strict_context, "signatures": strict_signatures,\n        "joins": _copy(joins),\n        "units": [{"function_index": item["function_index"],\n                   "function": item["function"], "signature_index": item["signature_index"],\n                   "comparison_sha256": item["comparison_sha256"]} for item in units],\n        "scientific_eligibility": False, "equivalence_claim": "NONE",\n    }\n\n\ndef observe(assembly: str, signatures: list[dict], context: dict) -> dict:\n    """Observe already-captured text; refuse unknown/missing grammar or identity.\n\n    Offsets are exact half-open UTF-8 byte ranges from the capture, not inferred\n    by splitting on function names. The actual one-byte LF joins are retained.\n    No permission to run this function or to compile science is implied by its\n    existence as a source candidate.\n    """\n    _require(type(assembly) is str and 0 < len(assembly) <= MAX_ASSEMBLY_BYTES and assembly.isascii(),\n             "RAW_TEXT", "nonempty ASCII emitted assembly required")\n    _require("\\r" not in assembly and "\\x00" not in assembly, "RAW_TEXT", "unsupported text encoding/newlines")\n    policy = _policy()\n    ctx = _context(context)\n    sigs = _signatures(signatures)\n    raw_sha = _hash(assembly)\n    _require(ctx["build"]["compiled_assembly_sha256"] == raw_sha,\n             "RAW_SHA256", "build/captured raw hash differs")\n    units, transformations, joins = [], [], []\n    cursor = 0\n    for index, item in enumerate(sigs):\n        start, end = item["byte_start"], item["byte_end"]\n        _require(end <= len(assembly) and start == cursor,\n                 "SIGNATURE_BOUNDARY", "gap/overlap/incomplete boundary")\n        piece = assembly[start:end]\n        _require(piece.startswith(\'\\t.file\\t"<string>"\\n\')\n                 and piece.endswith(\'\\t.section\\t".note.GNU-stack","",@progbits\\n\'),\n                 "SIGNATURE_BOUNDARY", "unit start/end emitter grammar differs")\n        _require(_hash(piece) == item["sha256"], "SIGNATURE_SHA256", "piece hash differs")\n        transformed, changes, consumers = _unit(piece, item, ctx["process_id"], ctx["native_binding"])\n        units.append({"function_index": item["function_index"], "function": item["function"],\n                      "signature_index": item["signature_index"], "raw_sha256": item["sha256"],\n                      "raw_utf8_bytes": len(piece), "comparison_sha256": _hash(transformed),\n                      "consumer_evidence": consumers})\n        transformations.extend(changes)\n        cursor = end\n        if index < len(sigs) - 1:\n            next_start = sigs[index + 1]["byte_start"]\n            _require(next_start == end + 1 and assembly[end:next_start] == "\\n",\n                     "SIGNATURE_BOUNDARY", "unsupported/missing joined-piece separator")\n            joins.append({"byte_start": end, "byte_end": next_start, "raw_text": "\\n"})\n            cursor = next_start\n    _require(cursor == len(assembly), "SIGNATURE_BOUNDARY", "uncovered raw suffix")\n    identity = _comparison_parts(policy, ctx, sigs, joins, units)\n    return {\n        "schema": RECORD_SCHEMA, "status": "OBSERVED", "scientific_eligibility": False,\n        "equivalence_claim": "NONE", "policy": policy, "context": ctx,\n        "signatures": sigs, "raw_text": assembly, "raw_sha256": raw_sha,\n        "raw_utf8_bytes": len(assembly), "joins": joins, "units": units,\n        "transformations": transformations, "comparison_sha256": _hash(_json(identity)),\n    }\n\n\ndef validate_evidence(record: dict, expected_context: dict) -> dict:\n    """Rebuild full evidence; expected_context comes from the actual process.\n\n    Return the complete validated record. There is no partial-valid state and\n    no trust in a caller-provided digest, transform map or process identity.\n    """\n    _keys(record, RECORD_KEYS, "observation record")\n    _require(record["schema"] == RECORD_SCHEMA and record["status"] == "OBSERVED",\n             "RECORD_VERSION", "unsupported status/schema")\n    expected = _context(expected_context)\n    _require(_json(record["context"]) == _json(expected), "CONTEXT_MISMATCH", "actual context differs")\n    rebuilt = observe(record["raw_text"], record["signatures"], expected)\n    _require(_json(record) == _json(rebuilt), "EVIDENCE_MISMATCH", "record differs from complete reconstruction")\n    return rebuilt\n\n\ndef comparison_identity(record: dict, expected_context: dict) -> dict:\n    """Return only a completely reconstructed emitted-text policy identity.\n\n    Receivers must supply the actual independently reconstructed expected_context;\n    the saved worker receipt cannot authorise itself. Raw signature ranges remain\n    exact identity fields, so an address/ID width change refuses comparison too.\n    """\n    _keys(record, RECORD_KEYS, "observation record")\n    value = validate_evidence(record, expected_context)\n    return _comparison_parts(value["policy"], value["context"], value["signatures"],\n                             value["joins"], value["units"])\n'


def _assembly_require(ok, message):
    if not ok:
        raise ValueError('Plan15 assembly observer: ' + message)


def _assembly_json(value):
    import json
    return json.loads(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False))


def _native_error(error):
    return dict(kind=type(error).__name__, code=str(getattr(error, 'code', 'NATIVE_BINDING'))[:100],
                message=str(error)[:1000])


def _native_binding_api():
    """Load only the embedded stdlib helper; import performs no query."""
    _assembly_binding()
    namespace = _state.get('native_binding_namespace')
    if namespace is None:
        namespace = {'__name__': 'plan15_native_binding_observer'}
        exec(compile(_NATIVE_BINDING_SOURCE, '<plan15-pinned-native-binding>', 'exec'), namespace)
        _state['native_binding_namespace'] = namespace
    return namespace


def _native_expected():
    """Read the contract-pinned PE metadata once; never load MPFR or H3."""
    expected = _state.get('native_expected_exports')
    if expected is None:
        ref = _assembly_binding()['observer']['native_library']
        started = perf_counter()
        expected = _native_binding_api()['read_expected_exports'](ref['path'], ref['sha256'])
        _state['native_expected_metadata_seconds'] = perf_counter()-started
        _state['native_expected_exports'] = expected
    return expected


def _observer_bound():
    """Whether a passive assembly observer is bound: here, or by the environment a worker inherits.

    Either name alone counts, so that a half-set binding is still refused.
    """
    return _state.get('assembly_binding') is not None or any(
        name in os.environ for name in ('ATLAS_PLAN15_ASSEMBLY_CONTRACT', 'ATLAS_PLAN15_ASSEMBLY_CONTRACT_SHA256'))


def _native_admit_worker(worker, process_id):
    """Bind the actual ready interpreter, preserving existing launch admission. Nothing to bind without an observer."""
    if not _observer_bound():
        return
    _assembly_require(worker.native_bound is None, 'worker native handle already admitted')
    started = perf_counter()
    costs = worker.row.setdefault('native_binding_costs', dict(admission_seconds=0.,
        receiver_query_seconds=0., receiver_query_calls=0, component_times_overlap=True))
    try:
        bound = _native_binding_api()['open_admitted'](process_id, worker.process.pid,
                                                      worker.process._handle)
        worker.native_bound = bound  # cleanup owns it before any later operation can fail
        _assembly_require(bound.pid == process_id and type(bound.creation_filetime) is int
            and bound.creation_filetime > 0, 'actual admitted native process identity differs')
        worker.row['native_binding_parent'] = dict(receipt=None,
            owner_record=_assembly_json(bound.owner_record))
    finally:
        costs['admission_seconds'] = perf_counter()-started


def _native_accept_worker(worker, status):
    """At the existing pre-take row boundary, use only the retained live handle."""
    try:
        _assembly_require(type(status) is dict, 'worker candidate status absent')
        worker.row['candidate_heat_route'] = status  # retain full raw/partial evidence even if pre-take validation fails
        route = status.get('route')
        if route == 'NOT_OBSERVED' or type(route) is str and route.startswith('unavailable: '):
            return
        if route == 'compiled' and status.get('assembly_observation', {}).get('status') == 'NOT_BOUND':
            _assembly_require(not _observer_bound(), 'worker observed nothing although an observer is bound')
            return
        _assembly_require(route == 'compiled'
            and status.get('assembly_observation', {}).get('status') == 'OBSERVED',
            'worker compiled observation refused')
        bound = worker.native_bound
        _assembly_require(bound is not None and bound.pid == worker.row['pid'],
            'worker has no independently admitted native handle')
        expected, api = _native_expected(), _native_binding_api()
        supplied = status['assembly_observation']['evidence']['context']['native_binding']
        api['validate_receipt'](supplied, expected)
        if worker.native_receipt is None:
            costs = worker.row['native_binding_costs']
            started = perf_counter()
            try:
                receipt = bound.query(expected)
            finally:
                costs['receiver_query_seconds'] += perf_counter()-started
                costs['receiver_query_calls'] += 1
                worker.row['native_binding_parent']['owner_record'] = _assembly_json(bound.owner_record)
            normalized = _assembly_json(receipt)
            worker.row['native_binding_parent']['receipt'] = deepcopy(normalized)
            api['validate_receipt'](receipt, expected)
            _assembly_require(receipt['pid'] == bound.pid
                and receipt['creation_filetime'] == bound.creation_filetime,
                'live native receipt process identity differs')
            _assembly_require(supplied == receipt, 'worker pointers differ from live parent binding')
            registry = _state.setdefault('native_parent_registry', {})
            previous = registry.get(bound.pid)
            _assembly_require(previous is None or previous['receipt'] == receipt,
                'PID reused or parent native binding changed within this report')
            worker.native_receipt = normalized
            registry[bound.pid] = dict(receipt=normalized,
                ownership=worker.row['native_binding_parent']['owner_record'], costs=costs)
        _assembly_require(supplied == worker.native_receipt,
            'worker changed its captured native binding')
    except Exception as error:
        worker.row['native_binding_error'] = _native_error(error)
        raise


def _native_close_worker(worker, *, preserve_error=False):
    bound = worker.native_bound
    if bound is None:
        return
    worker.native_bound = None
    failure = None
    try:
        bound.close()
    except Exception as error:
        failure = error
    try:
        owner_record = _assembly_json(bound.owner_record)
        if 'native_binding_parent' in worker.row:
            worker.row['native_binding_parent']['owner_record'] = owner_record
        registered = _state.get('native_parent_registry', {}).get(bound.pid)
        if registered is not None and registered['receipt'].get('creation_filetime') == bound.creation_filetime:
            registered['ownership'] = owner_record
    except Exception as error:
        if failure is None:
            failure = error
    if failure is not None:
        worker.row['native_binding_cleanup_error'] = _native_error(failure)
        if not preserve_error:
            raise failure


def parent_native_binding(process_id):
    """Return independently captured authority, never a worker-supplied context."""
    _assembly_require(type(process_id) is int and process_id > 0, 'actual process PID required')
    if process_id == os.getpid():
        receipt = _state.get('native_self_binding')
    else:
        record = _state.get('native_parent_registry', {}).get(process_id)
        receipt = None if record is None else record['receipt']
    _assembly_require(receipt is not None and receipt['pid'] == process_id,
        'independent parent native binding missing')
    return deepcopy(receipt)


def native_binding_provenance(process_id):
    """Separate measured costs/ownership from the closed public binding receipt."""
    parent_native_binding(process_id)
    if process_id == os.getpid():
        return _assembly_json(dict(costs=_state['native_self_costs'],
            expected_metadata_seconds=_state.get('native_expected_metadata_seconds')))
    record = _state['native_parent_registry'][process_id]
    return _assembly_json(dict(owner_record=record['ownership'], costs=record['costs']))


def _native_live_token(module):
    import ctypes
    functions = []
    for name in _MPFR_EXPORT_NAMES:
        function = getattr(module, name)
        address = ctypes.cast(function, ctypes.c_void_p).value
        _assembly_require(type(address) is int and address > 0, 'loaded MPFR pointer absent')
        functions.append((name, id(function), address,
            tuple(id(kind) for kind in function.argtypes), id(function.restype)))
    return (id(module._MPFR), module._MPFR._handle, str(Path(module._MPFR_PATH).resolve()), tuple(functions))


def _native_capture_self(module):
    """Capture only the MPFR functions belonging to an already-used H3 module."""
    token = _native_live_token(module)
    receipt = _state.get('native_self_binding')
    if receipt is not None:
        _assembly_require(_state['native_self_token'] == token, 'local MPFR binding changed')
        return deepcopy(receipt)
    expected, api = _native_expected(), _native_binding_api()
    _assembly_require(str(Path(module._MPFR_PATH).resolve()) == expected['path'],
        'loaded H3 MPFR path differs from pinned native library')
    started = perf_counter()
    try:
        receipt = api['capture_self'](expected, {name: getattr(module, name) for name in _MPFR_EXPORT_NAMES})
        api['validate_receipt'](receipt, expected)
        _assembly_require(receipt['pid'] == os.getpid() and token == _native_live_token(module),
            'local native binding changed while captured')
        receipt = _assembly_json(receipt)
        _state['native_self_binding'] = receipt
        _state['native_self_token'] = token
    finally:
        _state['native_self_costs'] = dict(capture_seconds=perf_counter()-started,
            expected_metadata_seconds=_state.get('native_expected_metadata_seconds'),
            component_times_overlap=True)
    return deepcopy(receipt)


def configure_assembly_observer(path, expected):
    """Bind passive reporting to the caller's already verified exact contract."""
    import json
    location = Path(path).resolve()
    _assembly_require(type(expected) is str and len(expected) == 64, 'contract hash missing')
    raw = location.read_bytes()
    _assembly_require(sha256(raw).hexdigest() == expected, 'contract bytes differ')
    request = json.loads(raw)
    _assembly_require(request['schema'] == 'plan15.current-control.r3'
        and request['comparison_policy_candidate'] is True
        and request['H3'] == 'CANDIDATE_NOT_ENABLED' and request['default_changed'] is False,
        'contract schema/authority differs')
    observer = request['assembly_observer']
    _assembly_require(set(observer) == {'schema', 'policy', 'emitter_sources', 'source_pins',
        'generation_files', 'adapter', 'native_binding_source', 'native_library',
        'prospective_native_bindings', 'prospective_rule_version'}
        and observer['schema'] == 'plan15.assembly-observer-binding.r2'
        and observer['prospective_native_bindings'] is True
        and observer['prospective_rule_version'] == 'plan15.native-binding.r1',
        'observer binding schema differs')
    library = observer['native_library']
    _assembly_require(set(library) == {'path', 'sha256'}
        and library['sha256'] == _ASSEMBLY_MPFR_SHA256
        and Path(library['path']).name.lower() == 'libmpfr-6.dll', 'native library differs')
    generation = request['generation_binding']
    _assembly_require(set(observer['generation_files']) == {'composition', 'profile', 'manifest'},
        'generation files incomplete')
    for kind, ref in observer['generation_files'].items():
        _assembly_require(ref['sha256'] == generation[kind + '_sha256'], 'generation reference differs')
    _assembly_require(observer['adapter']['sha256'] == generation['adapter_sha256'], 'adapter differs')
    emitters = observer['emitter_sources']
    _assembly_require(set(emitters) == {'cpu', 'pythonapi', 'base', 'config'}, 'emitter set differs')
    refs = [library, *observer['generation_files'].values(), *emitters.values()]
    required = {str(Path(ref['path']).resolve()): ref['sha256'] for ref in refs}
    _assembly_require(all(observer['source_pins'].get(name) == pin for name, pin in required.items()),
        'observer source closure differs')
    _assembly_require(all(request['pins'].get(name) == pin for name, pin in required.items()),
        'observer source outside contract closure')
    for name, pin in required.items():
        _assembly_require(_digest(name) == pin, 'source differs: ' + name)
    binding = dict(path=str(location), sha256=expected, observer=observer,
        source_generation={**{kind + '_sha256': generation[kind + '_sha256']
            for kind in ('composition', 'profile', 'manifest')}, 'contract_sha256': expected})
    previous = _state.get('assembly_binding')
    _assembly_require(previous is None or previous == binding, 'process cannot retarget its observer')
    for key, value in (('ATLAS_PLAN15_ASSEMBLY_CONTRACT', str(location)),
                       ('ATLAS_PLAN15_ASSEMBLY_CONTRACT_SHA256', expected)):
        _assembly_require(os.environ.get(key) in (None, value), 'inherited observer binding differs')
        os.environ[key] = value
    _state['assembly_binding'] = binding
    return binding


def _assembly_binding():
    """Workers inherit only the exact passive-observer reference, not new settings."""
    path = os.environ.get('ATLAS_PLAN15_ASSEMBLY_CONTRACT')
    expected = os.environ.get('ATLAS_PLAN15_ASSEMBLY_CONTRACT_SHA256')
    _assembly_require(path and expected, 'observer not explicitly bound')
    binding = _state.get('assembly_binding')
    if binding is None:
        return configure_assembly_observer(path, expected)
    _assembly_require(binding['path'] == str(Path(path).resolve()) and binding['sha256'] == expected,
        'observer reference changed')
    return binding


def _assembly_policy():
    namespace = _state.get('assembly_policy_namespace')
    if namespace is None:
        namespace = {'__name__': 'plan15_assembly_identity_observer'}
        exec(compile(_ASSEMBLY_POLICY_SOURCE, '<plan15-pinned-assembly-policy>', 'exec'), namespace)
        namespace['MPFR_DLL_PATH'] = _ASSEMBLY_MPFR_PATH
        _state['assembly_policy_namespace'] = namespace
    return namespace


def _assembly_context(build, process_id, native_binding=None):
    binding = _assembly_binding()
    observer = binding['observer']
    native_runtime = _runtime()  # existing actual-runtime context read, never configure-time discovery
    _assembly_require(str(Path(native_runtime['exact']['binaries']['gmpy2:libmpfr-6.dll']).resolve())
        == str(Path(observer['native_library']['path']).resolve()), 'actual runtime MPFR path differs')
    return _assembly_json(dict(schema='plan15.assembly-context.r1', process_id=process_id,
        source_generation=binding['source_generation'],
        emitter_pins={Path(ref['path']).name: ref['sha256'] for ref in observer['emitter_sources'].values()},
        source_pins=observer['source_pins'], route='compiled', build=build, native_runtime=native_runtime,
        native_binding=parent_native_binding(process_id) if native_binding is None else native_binding))


def _assembly_failure(error, partial):
    return dict(route='OBSERVATION_FAILED', build=None,
        assembly_observation=dict(status='FAIL', scientific_eligibility=False,
            error=dict(kind=type(error).__name__, message=str(error)), partial=partial))


def _candidate_heat_route():
    """Observe only existing H3 state; capture once, retain raw evidence on refusal."""
    kernel = sys.modules.get('atlas_tectonics._private.integration.heat.certification_kernel')
    if kernel is None or not getattr(kernel, '_h3_route', None):
        return dict(route='NOT_OBSERVED', build=None)
    module, _ = kernel._h3_route[0]
    if module is None:
        return kernel.h3_status()  # cached unavailable state; never invokes a new initialisation
    if not _observer_bound():
        # Compiled H3 is in use and nothing is observed: the caller, unbound as well, accepts this one status.
        return _state.setdefault('assembly_unbound_status', dict(route='compiled', build=None,
            assembly_observation=dict(status='NOT_BOUND', scientific_eligibility=False)))
    cache = _state.get('assembly_cache')
    if cache is not None:
        if cache['status']['route'] == 'OBSERVATION_FAILED':
            return cache['status']
        try:
            _assembly_binding()
        except Exception as error:
            cache['status'] = _assembly_failure(error, cache['partial'])
        return cache['status']
    started = perf_counter()
    partial = dict(process_id=os.getpid(), scientific_eligibility=False, raw_capture_complete=False)
    cache = dict(status=_assembly_failure(ValueError('observation incomplete'), partial), partial=partial)
    _state['assembly_cache'] = cache  # no automatic retry, including after partial failure
    try:
        functions = module._COMPILED
        _assembly_require(len(functions) == 4 and sum(len(f.signatures) for f in functions) == 4
            and all(not f._can_compile for f in functions), 'compiled signature set differs')
        binding = _assembly_binding()
        status = kernel.h3_status()
        partial['raw_build'] = status
        pieces, signatures, offset = [], [], 0
        for function_index, function in enumerate(module._COMPILED):
            for signature_index, signature in enumerate(function.signatures):
                text = function.inspect_asm(signature)
                raw = text.encode('utf8')
                signatures.append(dict(function_index=function_index, function=function.__name__,
                    signature_index=signature_index, signature=str(signature), byte_start=offset,
                    byte_end=offset + len(raw), sha256=sha256(raw).hexdigest()))
                pieces.append(text)
                offset += len(raw) + 1
        assembly = '\n'.join(pieces)
        partial.update(raw_text=assembly, signatures=signatures,
            raw_sha256=sha256(assembly.encode('utf8')).hexdigest(), source_generation=binding['source_generation'],
            raw_capture_complete=True)
        _assembly_require(partial['raw_sha256'] == status['build']['compiled_assembly_sha256'],
            'raw assembly differs from unchanged build_info')
        native_binding = _native_capture_self(module)
        partial['native_binding'] = native_binding
        partial['native_binding_costs'] = _assembly_json(_state['native_self_costs'])
        context = _assembly_context(status['build'], os.getpid(), native_binding)
        evidence = _assembly_policy()['observe'](assembly, signatures, context)
        partial['policy_evidence_without_raw_text'] = {key: value for key, value in evidence.items() if key != 'raw_text'}
        partial['observation_seconds'] = perf_counter()-started
        cache.update(status=dict(status, assembly_observation=dict(status='OBSERVED',
            evidence=evidence, observation_seconds=partial['observation_seconds'],
            raw_utf8_bytes=len(assembly.encode('utf8')), new_compilations=0,
            native_binding_costs=_assembly_json(_state['native_self_costs']),
            includes_binding_capture_and_policy=True, scientific_eligibility=False)))
    except Exception as error:
        partial['observation_seconds'] = perf_counter()-started
        cache['status'] = _assembly_failure(error, partial)
    return cache['status']


def assembly_comparison_identity(evidence, build, process_id):
    """Receiver validates full evidence against its actual binding and admitted PID."""
    context = _assembly_context(build, process_id)
    policy = _assembly_policy()
    return policy['comparison_identity'](evidence, context)


def _intake_frames(kernel, first, read_frame):
    """The shared inputs of one call, in the order _inputs sends them: points, faces, begin.

    ``first`` is the [head, body] list of the points frame, emptied here: the caller keeps no copy of its body
    while the faces are decoded."""
    head, body = first
    first.clear()
    if head[0] != 'points':
        raise RuntimeError('Shared inputs out of order')
    shared = pickle.loads(body)
    body = None
    points, ladder = shared['points'], shared['ladder']
    _set(shared['context'], shared['settings'])
    geometry, records = {}, {}
    while True:
        head, body = read_frame()
        if head[0] != 'faces':
            break
        for fid, (entry, record) in pickle.loads(body).items():
            if 'centre' not in entry:
                entry['centre'] = points['power', fid]
            geometry[fid], records[fid] = entry, record
    if head[0] != 'begin':
        raise RuntimeError('Shared inputs out of order')
    prepared = dict(points=points, geometry=geometry, neumann=set(geometry), conductivity=shared['conductivity'])
    prepared['pool'] = kernel.B.observation_pool(list(points.items()))
    return ladder, prepared, geometry, records


def _intake(kernel, first, stdin):
    """The shared inputs of one call, from the pipe stream (``first``: see _intake_frames)."""
    return _intake_frames(kernel, first, lambda: _unpack(_receive(stdin)))


def _worker():
    import traceback
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr                      # nothing but messages may reach the pipe

    def send(head, body=b''):
        stdout.write(_pack(head, body))
        stdout.flush()

    try:
        hello = _unpack(_receive(stdin))[0][1]
    except EOFError:
        return 0
    worker_ledger = None
    held_moments = None
    held_base = None
    try:
        import psutil
        own, caller = psutil.Process(), psutil.Process(hello['caller'])
        threading.Thread(target=_watch, args=(psutil, caller), daemon=True).start()
        kernel, admitted = _select(hello)
        from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
        if hello.get('hold'):
            worker_ledger = WorkBudget(WORKER_LEDGER)
            held_moments = _held_store(worker_ledger)
        ladder, prepared, geometry, records = _intake(kernel, list(_unpack(_receive(stdin))), stdin)
        if held_moments is not None:
            held_base = (prepared['points'], prepared['pool'], geometry, dict(records), prepared['conductivity'])
        head = body = None
        ready_names = _loaded_names()
        _confirm(hello, ready_names - admitted)
        admitted = ready_names
        info = own.memory_info()
        send(('ready', dict(pid=os.getpid(), settings=_settings(), private=info.private,
                            working_set=info.rss)))
    except EOFError:
        _clear_held(held_moments)
        return 0
    except BaseException as error:
        _clear_held(held_moments)
        send(('refused', '%s: %s' % (type(error).__name__, error), traceback.format_exc()[-6000:]))
        return 1
    moments, precomputed = {}, {}
    candidate_heat_route = None
    try:
        while True:
            try:
                head, body = _unpack(_receive(stdin))
            except EOFError:
                return 0
            if head[0] == 'idle':
                # H4: kept between calls; hold the imports and cached held-session state, not per-call working dicts.
                prepared = geometry = records = moments = precomputed = ladder = head = body = None
                continue
            if head[0] == 'call':
                # H4: the next call of a kept pool: either call_reuse for identical immutable base or fresh _intake.
                prepared = geometry = records = moments = precomputed = None
                try:
                    head, body = _unpack(_receive(stdin))
                    if head[0] == 'call_reuse':
                        if held_base is None:
                            raise RuntimeError('Missing held shared inputs for call_reuse')
                        spec = head[1]
                        _set(spec['context'], spec['settings'])
                        ladder = spec['ladder']
                        points, obs_pool, base_geometry, base_records, conductivity = held_base
                        geometry, records = base_geometry, dict(base_records)
                        prepared = dict(points=points, geometry=geometry, neumann=set(geometry),
                                        conductivity=conductivity, pool=obs_pool)
                    else:
                        _clear_held(held_moments)
                        if worker_ledger is not None:
                            held_moments = _held_store(worker_ledger)
                        first, head, body = [head, body], None, None
                        ladder, prepared, geometry, records = _intake(kernel, first, stdin)
                        if held_moments is not None:
                            held_base = (prepared['points'], prepared['pool'], geometry, dict(records),
                                         prepared['conductivity'])
                    head = body = None
                    moments, precomputed, candidate_heat_route = {}, {}, None
                    ready_names = _loaded_names()
                    _confirm(hello, ready_names - admitted)
                    admitted = ready_names
                    info = own.memory_info()
                    send(('ready', dict(pid=os.getpid(), settings=_settings(), private=info.private,
                                        working_set=info.rss)))
                except EOFError:
                    return 0
                except BaseException as error:
                    send(('refused', '%s: %s' % (type(error).__name__, error), traceback.format_exc()[-6000:]))
                    return 1
                continue
            if head[0] == 'moments_shard':
                stats, computed = _moment_shard(kernel, records, head[1], held_moments, precomputed)
                send(('moments_done', stats), _dump(computed))
                head = body = computed = None
                continue
            if head[0] == 'shared_moments':
                for key, value, retained_bytes in pickle.loads(body):
                    precomputed[key] = (value, retained_bytes)
                    records.pop(key, None)
                head = body = None
                continue
            _, index, fid = head
            moment_stats = _moment_stats()
            try:
                began = perf_counter()
                entry, record = pickle.loads(body) if len(body) else (geometry[fid], records.get(fid))
                facts, value, held_moments = _run_worker_face(
                    kernel, worker_ledger, prepared, records, moments,
                    fid, entry, record, ladder, held_moments, MemoryLimitError, moment_stats=moment_stats,
                    precomputed=precomputed)
                facts.update(moment_stats)
                facts['seconds'] = perf_counter()-began
                if candidate_heat_route is None or candidate_heat_route['route'] == 'NOT_OBSERVED':
                    observed = _candidate_heat_route()
                    if observed != candidate_heat_route:
                        facts['candidate_heat_route'] = observed
                        candidate_heat_route = observed
                elif candidate_heat_route['route'] == 'compiled':
                    # Reuse only while the loaded seal and fixed signature objects agree.
                    observed = _candidate_heat_route()
                    if observed is not candidate_heat_route:
                        facts['candidate_heat_route'] = observed
                        candidate_heat_route = observed
                current_names = _loaded_names()
                added = current_names - admitted
                if added:
                    # A face loaded another module: a runtime module must come from the caller's clone.
                    _confirm(hello, added)
                admitted = current_names
                info = own.memory_info()
                facts.update(index=index, private_peak=info.peak_pagefile, working_set_peak=info.peak_wset)
            except BaseException as error:
                # Reported, never decided here: the caller computes this face itself.
                # Preserve passive partial evidence even when the scientific face failed.
                observed = _candidate_heat_route()
                send(('error', dict(index=index, face_id=fid, kind=type(error).__name__, text=str(error)[:2000],
                                    traceback=traceback.format_exc()[-6000:], candidate_heat_route=observed, **moment_stats)))
                continue
            send(('row', facts), value)
            head = body = entry = record = facts = value = None
    finally:
        _clear_held(held_moments)


# ------------------------------------------------ LOW beside the direct high assembly
# The direct heat route's LOW predictor reads nothing the high operator produces, so one child process computes it
# while the caller assembles that operator. The start, ready, go, stop and meter steps are _Pool's, with one worker;
# only what is sent and returned is LOW's. The child is ended before the caller prepares and solves, so it never
# stands beside their memory peak.
# Provisional: below both a child's start (1.3 s here) is taken to cost more than LOW saves. No crossover is measured.
LOW_MIN_CELLS, LOW_MIN_FACES = 2048, 8192
LOW_LOOK_SECONDS = .02                      # how often the assembling caller looks for the child's messages
LOW_CHILD_BYTES = 160 << 20                 # a ready child's interpreter and libraries, in the admission estimate
LOW_ITEM_BYTES = 40_960                     # and what LOW holds a cell or face, in the same estimate
LOW_CALLER_BYTES = 256 << 20                # the assembling caller's own growth beside its tables, in that estimate
LOW_FRAME_ITEMS, LOW_FRAME_BYTES = 8192, 4 << 20    # most rows in one frame of the two files, and most bytes
LOW_FILE_ERRORS = (OSError, EOFError, pickle.PickleError, struct.error)     # a file that cannot be written or read


class _LowFile(Exception):
    """One of the two files could not be made, written, read or decoded: a worker problem, never the caller's own."""


def _filed(call, *inputs, **options):
    """One file or codec step. Only these are worker problems: the caller's check, budget and meter run outside."""
    try:
        return call(*inputs, **options)
    except LOW_FILE_ERRORS as error:
        raise _LowFile('%s: %s' % (type(error).__name__, error)) from error


def _row_bytes(value):
    """Conservative pickle payload byte estimate for one row before _dump allocates."""
    np_mod, gm_mod = sys.modules.get('numpy'), sys.modules.get('gmpy2')
    mpz_t = None if gm_mod is None else gm_mod.mpz
    mpq_t = None if gm_mod is None else gm_mod.mpq
    nd_t = None if np_mod is None else np_mod.ndarray
    total, pending = 0, [value]
    while pending:
        item = pending.pop()
        kind = type(item)
        if kind is Fraction or (mpq_t is not None and kind is mpq_t):
            total += 24+((item.numerator.bit_length()+8) >> 3)+((item.denominator.bit_length()+8) >> 3)
        elif kind is int or (mpz_t is not None and kind is mpz_t):
            total += 6+((item.bit_length()+8) >> 3)
        elif kind is float:
            total += 12
        elif kind is str:
            total += (len(item) if item.isascii() else 4*len(item))+8
        elif kind in (bytes, bytearray, memoryview):
            total += len(item)+8
        elif kind in (tuple, list, set, frozenset):
            total += 8
            pending.extend(item)
        elif kind is dict:
            total += 12
            for key, child in item.items():
                pending.append(key)
                pending.append(child)
        elif nd_t is not None and isinstance(item, nd_t):
            total += 128+int(item.nbytes)
        elif item is None or kind is bool:
            total += 4
        else:
            total += sys.getsizeof(item, 64)
    return total


def _put_rows(stream, name, rows, check, budget=None):
    """Write ``rows`` under ``name`` in frames of at most LOW_FRAME_ITEMS rows and, unless one row alone is larger,
    LOW_FRAME_BYTES bytes, each behind its length. The caller's check runs between frames."""
    first, total_rows, overhead = 0, len(rows), 64+_row_bytes(name)
    while first < total_rows:
        check()
        limit = min(total_rows, first+LOW_FRAME_ITEMS)
        end, est = first, overhead
        while end < limit:
            row_est = _row_bytes(rows[end])
            if end > first and est+row_est > LOW_FRAME_BYTES:
                break
            est += row_est
            end += 1
        step = end-first
        while True:
            burst_bytes = max(64, RESULT_SCALE*est)
            wrote = False
            with METER.burst(budget, burst_bytes) if budget is not None else nullcontext():
                data = _filed(_dump, (name, rows[first:first+step]))
                try:
                    if len(data) <= LOW_FRAME_BYTES or step == 1:
                        _filed(stream.write, struct.pack('>Q', len(data)))
                        _filed(stream.write, data)
                        wrote = True
                finally:
                    data = None
            if wrote:
                break
            check()
            step = max(1, step//2)
            est = overhead+sum(_row_bytes(row) for row in rows[first:first+step])
        first += step


def _rows(path, check, budget=None):
    """Read a file of such frames into {name: rows}. Each frame's bytes are held on a metered budget from its
    length, before it is read."""
    values = {}
    with _filed(open, path, 'rb') as stream:
        while True:
            check()
            size = _filed(stream.read, 8)
            if not size:
                return values
            size = _filed(struct.unpack, '>Q', size)[0]
            # A child has no meter, and as a script not the module either.
            with METER.burst(budget, RESULT_SCALE*size) if budget is not None else nullcontext():
                name, part = _filed(lambda: pickle.loads(stream.read(size)))
            values.setdefault(name, []).extend(part)
            part = None


def _low_failure(error):
    """How a child names what stopped it: its memory and a cancellation end the caller's call, anything else does not."""
    from concurrent.futures import CancelledError
    from atlas_shared.execution.budgets import MemoryLimitError
    return ('memory' if isinstance(error, (MemoryError, MemoryLimitError)) else
            'cancelled' if isinstance(error, CancelledError) else 'error')


class _LowBeside:
    """One child that computes LOW while the caller assembles. ``record`` says what happened, for the call's record."""
    def __init__(self):
        self.record = dict(mode='inline', admitted=False, consumed=False, reason=None, child_ready_seconds=None,
                           child_seconds=None, parent_wait_seconds=0., pending_at_join=False)
        self.pool = self.worker = self.folder = None
        self.done, self.looked = False, 0.

    def start(self, geometry, k, boundary, old, capacity, dt, source, target, budget, check, closed=frozenset()):
        """Start the child if the call can use one. Returns why not, or None."""
        import decimal
        import psutil
        import tempfile
        from atlas_shared.execution.temp_arrays import effective_threshold
        from atlas_shared.machine import resources_gate, resources_monitor
        meter = METER.active(budget, METER_POLICY)
        if meter is None or meter.categories is not None or meter.failed:
            return 'not a metered forward call'
        cells, face_ids, incidence = geometry._cells, geometry._face_ids, geometry._incidence
        if len(cells) < LOW_MIN_CELLS and len(face_ids) < LOW_MIN_FACES:
            return 'small mesh'
        if _observer_bound():
            return 'an assembly observer is bound'      # its native admission is the reconstruction workers' own
        if starting() < 2 or (os.cpu_count() or 1) < 2:
            return 'one worker or one core'
        rss_cap = getattr(budget, 'rss_cap_bytes', None)

        def room(caller):
            # Safety gate across ledger, OS free RAM and rss_cap_bytes (not parallelism recovery).
            ledger_need = caller+child+LEDGER_HEADROOM
            if budget.available_bytes < ledger_need:
                self.record.update(free_memory_bytes=None, needed_bytes=ledger_need)
                return 'no room on the ledger'
            os_need = caller+child+resources_gate.LAUNCHER_BYTES+resources_gate.RESERVE_BYTES+resources_gate.FLOOR_BYTES
            try:
                available = resources_monitor.free_memory()
            except (OSError, psutil.Error):
                available = None
            if available is None:
                self.record.update(free_memory_bytes=None, needed_bytes=os_need)
                return 'no free memory'
            tree_rss = 0
            if rss_cap is not None:
                rss = resources_monitor.process_rss()
                if rss is None:
                    self.record.update(free_memory_bytes=available, needed_bytes=None)
                    return 'process rss unavailable'
                tree_rss = rss[1]
            check_room = resources_gate.resource_room(
                available_bytes=available, worker_bytes=child, tree_rss_bytes=tree_rss,
                rss_cap_bytes=rss_cap, os_parent_growth_bytes=caller, cap_parent_growth_bytes=caller)
            if check_room['admit_open'](1):
                return None
            if check_room['admit_limiting'](1) == 'rss_cap':
                self.record.update(free_memory_bytes=available,
                                   needed_bytes=tree_rss+caller+check_room['open_need'](1, with_launcher=True),
                                   rss_cap_bytes=rss_cap, tree_rss_bytes=tree_rss)
                return 'no room under rss cap'
            self.record.update(free_memory_bytes=available, needed_bytes=os_need)
            return 'no free memory'

        child = max(METER.CHILD_START, LOW_CHILD_BYTES+LOW_ITEM_BYTES*(len(cells)+len(face_ids)))+METER.CHILD_MARGIN
        self.allowance = child                      # charged from 'ready' on: it loads its inputs in one step
        problem = room(LOW_CALLER_BYTES)            # the least the caller can need, before the mesh is read
        if problem is not None:
            return problem
        centres, points = geometry._undistanced, []
        picked, width, linked, blocks = [], 0, 0, 0
        for cell in cells:
            check()
            # All LOW reads of a cell: its faces, their normals and its distances to them. The child computes
            # missing distances from the cell's metric point and the face centres.
            picked.append((cell[2], cell[5], cell[6]))
            if centres is not None:
                points.append(cell[1])
            side = 10+6*len(cell[2])                # the caller's block of this cell, as its assembly sizes it
            width, linked, blocks = max(width, side), linked+len(cell[2]), blocks+side*side
        # The caller's assembly: its block store while in memory, one cell's workspace and its tables.
        # Not the real room: a low reading would shrink this estimate and admit a child that was refused before.
        problem = room(min(8*blocks, effective_threshold(budget, room_bytes=None))+384*width**2+256*len(cells)
                       +12320*len(face_ids)+8*linked+LOW_CALLER_BYTES)
        if problem is not None:
            return problem
        self.settings = _settings()
        try:
            self.folder = _filed(tempfile.TemporaryDirectory, prefix='atlas-heat-low-')
            inputs, self.result = (os.path.join(self.folder.name, name) for name in ('inputs', 'result'))
            with _filed(open, inputs, 'wb') as stream:
                # The step's own vectors go whole, as the objects they are: one number a cell.
                _put_rows(stream, 'head', [dict(k=k, old=old, capacity=capacity, dt=dt, source=source, target=target,
                                                closed=closed, geometry_id=geometry.geometry_id)], check, budget=budget)
                for name, rows in (('boundary', list(boundary.items())), ('face_ids', face_ids),
                                   ('incidence', incidence), ('cells', picked), ('points', points),
                                   ('centres', () if centres is None else centres[0])):
                    _put_rows(stream, name, rows, check, budget=budget)
                _filed(stream.close)
        except _LowFile as error:
            return self._fail('its inputs could not be written: %s' % error)
        picked = points = centres = rows = None
        self.pool = _Pool(meter)
        problem = self.pool.start(1, 'low-worker')
        self.worker = self.pool.workers[0] if self.pool.workers else None
        if problem is not None:
            return self._fail(problem)
        _state.setdefault('low_beside', weakref.WeakSet()).add(self)
        self.worker.outbox.put(_pack(('hello', dict(clone=_clone(), shared=_shared_root(), caller=os.getpid(),
            context=decimal.getcontext().copy(), settings=self.settings, ledger=WORKER_LEDGER, inputs=inputs,
            result=self.result))))
        self.record['mode'] = 'beside_process'
        return None

    def _stop(self, wait=0.):
        pool = self.pool
        try:
            if pool is not None:
                pool.stop(wait, quiet=False)
        finally:
            self.pool = None
            _state.get('low_beside', set()).discard(self)

    def _fail(self, reason):
        """A worker problem: end the child and give its charge back; then the caller computes LOW, or strict raises.
        Returns the recorded reason."""
        self._stop()
        tail = self.worker.row.get('stderr_tail') if self.worker is not None else None
        reason = 'worker failed: %s%s' % (reason, '' if not tail else ' | '+tail[-400:])
        self.done = False
        self.record.update(mode='inline', reason=reason)
        if strict():
            raise RuntimeError('heat low-beside worker required (strict): '+reason)
        return reason

    def _look(self, wait):
        """Take one message of the child, waiting at most ``wait`` seconds for it."""
        late = not self.worker.ready and perf_counter()-self.worker.began > START_SECONDS
        try:
            _, data = self.pool.results.get(timeout=wait) if wait else self.pool.results.get_nowait()
        except queue.Empty:
            data = False
        if late:
            self._fail('it was not ready in time')       # whether or not it has said so since
        elif data is None:
            if not self.done:
                self._fail('it ended before it had finished')
        elif data:
            try:
                head = _unpack(data)[0]
                kind = head[0]
            except Exception:
                return self._fail('it sent an unreadable message')
            if kind == 'ready':
                problem = self.pool.admit(self.worker, head[1], self.settings, allowance=self.allowance)
                if problem is not None:
                    return self._fail(problem)
                self.record.update(admitted=True, child_ready_seconds=self.worker.row['ready_seconds'])
                self.worker.outbox.put(_pack(('go',)))       # only now does it open its inputs
            elif kind == 'done':
                self.done, self.record['child_seconds'] = True, head[1]
            elif kind in ('memory', 'cancelled'):
                # The child's own memory or cancellation refusal ends the call, as the caller's would.
                from concurrent.futures import CancelledError
                from atlas_shared.execution.budgets import MemoryLimitError
                self._stop()
                raise (MemoryLimitError if kind == 'memory' else CancelledError)('heat low-beside child: %s' % head[1])
            else:
                self._fail(str(head[1]) if len(head) > 1 else kind)

    def check(self, check):
        """The caller's check for its assembly, which also looks at the child; the check itself when there is none."""
        if self.pool is None:
            return check

        def both():
            now = perf_counter()
            if self.pool is not None and not self.done and now-self.looked >= LOW_LOOK_SECONDS:
                self.looked = now
                self._look(0.)
            return check()
        return both

    def join(self, check):
        """Wait for the child and end it, before the caller's own largest stages. The caller's checks go on."""
        began = looked = perf_counter()
        self.record['pending_at_join'] = self.pool is not None and not self.done    # its 'done' had not been taken
        while self.pool is not None and not self.done:
            check()
            self._look(POLL)
            now = perf_counter()
            if self.pool is not None and self.worker.ready and now-looked >= STALL_LOOK_SECONDS:
                looked = now
                if self.pool.still(self.worker, ()):
                    self._fail('it stopped using processor time')
        if self.pool is not None:
            self._stop(GRACE_SECONDS)
            if self.worker.process.returncode:
                self._fail('it left with exit code %d' % self.worker.process.returncode)
        self.record['parent_wait_seconds'] = round(perf_counter()-began, 3)

    def take(self, budget, keep, check):
        """What the child computed, as {name: rows}, or None when the caller must compute LOW itself."""
        if not self.done:
            return None
        try:
            with ExitStack() as held:
                held.enter_context(budget.reserve(RESULT_BYTES+RESULT_SCALE*_filed(os.path.getsize, self.result),
                                                  category='heat-low-beside-result'))
                values = _rows(self.result, check, budget)
                keep(held.pop_all())
        except _LowFile as error:
            self._fail('its result could not be read: %s' % error)
            return None
        values.setdefault('boundary', [])            # a mesh with no exposed face writes no boundary frame
        self.record['consumed'] = True
        return values

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        try:
            pool = self.pool
            try:
                if pool is not None:
                    pool.stop(0., quiet=kind is not None)
            finally:
                self.pool = None
                _state.get('low_beside', set()).discard(self)
        finally:
            if self.folder is not None:
                self.folder.cleanup()
        return False


def low_beside_workers():
    """Count of active low_beside child processes from actual launch until done or safe release."""
    return sum(1 for side in list(_state.get('low_beside', ()))
               if side.pool is not None and side.worker is not None and not side.done)


def low_beside(*inputs):
    """LOW for the direct heat route beside its high assembly: see _LowBeside. Always returns one; it may be idle."""
    side = _LowBeside()
    try:
        side.record['reason'] = side.start(*inputs)
    except BaseException:
        side.__exit__(*sys.exc_info())       # the inputs folder, and a child if one was started
        raise
    return side


def _low_worker():
    import traceback
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr                      # nothing but messages may reach the pipe

    def send(*head):
        stdout.write(_pack(head))
        stdout.flush()

    try:
        hello = _unpack(_receive(stdin))[0][1]
    except EOFError:
        return 0
    try:
        import psutil
        own = psutil.Process()
        threading.Thread(target=_watch, args=(psutil, psutil.Process(hello['caller'])), daemon=True).start()
        for path in (hello['shared'], hello['clone']):
            while path in sys.path:
                sys.path.remove(path)
            sys.path.insert(0, path)
        from types import SimpleNamespace
        from atlas_shared.execution.budgets import WorkBudget
        from atlas_tectonics._private.integration.heat import low_geometry_kernel, low_solver_kernel
        from atlas_tectonics.integration.heat.mimetic_heat import _with_distances
        _set(hello['context'], hello['settings'])
        info = own.memory_info()
        send('ready', dict(pid=os.getpid(), settings=_settings(), private=info.private, working_set=info.rss))
        if _unpack(_receive(stdin))[0][0] != 'go':
            return 0
        began = perf_counter()
        given = _rows(hello['inputs'], lambda: None)
        head, = given.pop('head')
        cells = given.pop('cells')
        cells = [(None, point, faces, None, None, normals, distances) for point, (faces, normals, distances)
                 in zip(given.pop('points', [None]*len(cells)), cells, strict=True)]
        if 'centres' in given:
            cells = _with_distances(cells, given.pop('centres'))
        geometry = SimpleNamespace(_face_ids=given.pop('face_ids'), _incidence=given.pop('incidence'),
                                   geometry_id=head['geometry_id'], _cells=cells)
        cells = None
        prepared = low_geometry_kernel.prepare_geometry(geometry, head['k'], dict(given.pop('boundary', ())),
                                                        closed=head['closed'])
        geometry = None
        with low_solver_kernel.solve(prepared, head['old'], head['capacity'], head['dt'], head['source'],
                                     target=head['target'], budget=WorkBudget(hello['ledger']),
                                     closed=bool(head['closed'])) as solved:
            low = solved.value

            def wire_conductance(value):
                # _Laplacian calls float(conductance); keep raw value on overflow so passthrough still succeeds.
                try:
                    return float(value)
                except OverflowError:
                    return value

            conductances = [wire_conductance(row['conductance']) for row in prepared['rows']]
            with open(hello['result']+'.part', 'wb') as stream:
                # All the caller's finish reads of LOW, and LOW's own count of its solves. The temperature goes whole:
                # one binary64 a cell.
                for name, rows in (('boundary', list(prepared['boundary'].items())),
                                   ('residual_exact', low['residual_exact']), ('temperature', [low['temperature']]),
                                   ('report', [low_solver_kernel.report()]),
                                   ('conductances', conductances),
                                   ('uniform_cells', low.get('uniform_cells', ())),
                                   ('energy', low['energy']), ('faces', low['faces'])):
                    _put_rows(stream, name, rows, lambda: None)
        os.replace(hello['result']+'.part', hello['result'])
        send('done', round(perf_counter()-began, 3))
        return 0
    except EOFError:
        return 0
    except BaseException as error:
        send(_low_failure(error), '%s: %s' % (type(error).__name__, error), traceback.format_exc()[-6000:])
        return 1


if __name__ == '__main__':
    if sys.argv[1:] == ['low-worker']:
        raise SystemExit(_low_worker())
    if sys.argv[1:] != ['worker']:
        raise SystemExit('This file is a module; it runs as a script only as a worker of its own caller')
    raise SystemExit(_worker())
