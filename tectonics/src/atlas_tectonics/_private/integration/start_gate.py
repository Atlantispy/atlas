"""By-need start gate: the one source of the guarded runner's memory limits and its start gate.

Start gates are set by need. With other applications open, a development machine can idle at about 8-9 GB
available, so a blanket 10 GiB start gate refused every route (1) stage at preflight. It is replaced by the
rule used for queued runs:

    gate = predicted peak + ceil(predicted peak / 5) + 1 GiB free floor + 1 GiB allowance

The allowance leaves room for small jobs that start after this one. The predicted peak is the largest
guard-sampled main-process peak of a completed PASS of the same step, stage and interval, from the run records
the caller names (route2_gate): workers are not counted, because a run drops those that do not fit. Only when
there is no such record does an explicit declared booking stand in; with neither, the gate refuses. Nothing is defaulted, and a record that is not a completed PASS of that step, stage
and interval is refused rather than skipped (the caller reads its own records and passes their peaks here).

The in-run guards are what protect the machine: the tree-RSS cap and the logical ledger the resources gate
adds to each decision from the machine's reading, and the 1 GiB available floor. A prediction that is too low can only start a run that those guards then stop
cleanly; it cannot change a result. A gate above the available memory refuses before the caller writes any
output.

Production also requires seed 0 (parallel_binding raises without it; parallel_selection silently falls back to
serial under a random seed), so every stage start is admitted only when hash randomisation is off, and the
admitted record carries that flag.

Route (1) (run_fresh_interval, reopen_fresh_restart) starts from a declared booking. The launcher decides and
admits before it writes anything, and hands the decision to each guarded child (ARGUMENT); the child admits it
again against its own free memory at its start and records the admitted dict, with start_available_bytes in its guard_limits holding that gate.
"""
import json
import sys
from pathlib import Path

from atlas_shared.errors import AtlasError
from atlas_shared.machine import resources_monitor as MONITOR
from atlas_shared.machine import resources_gate as GATE

SCHEMA = 'atlas.private.start-gate.r1'
MEASURED, BOOKING = 'largest measured peak of a completed PASS', 'declared booking (no completed PASS record)'


class StartGateRefused(ValueError, AtlasError):
    pass


def require(condition, message):
    if not condition:
        raise StartGateRefused(message)


def _bytes(value):
    return type(value) is int and value > 0


def gate_bytes(predicted_peak_bytes):
    """The predicted peak with a fifth more (rounded up), the free floor and the allowance, in exact bytes."""
    require(_bytes(predicted_peak_bytes), 'the start gate needs a positive integer predicted peak')
    return GATE.start_need(predicted_peak_bytes)


def decide(key, *, measured=(), booking=None, machine=None, environ=None):
    """The prediction and gate for one step of one stage and interval; refuses when it has no prediction.

    ``key``: what the records must match (for example step, stage and interval), recorded as given.
    ``measured``: (source, peak bytes) for every completed PASS record of that key the caller read; the source
    names the record (path and SHA-256). ``booking``: None, or (bytes, basis) declared by whoever launches.
    ``machine``, ``environ``: the reading and the setting the memory limits are decided from (tests pass stand-ins).
    """
    measured = list(measured)
    if booking is not None:
        require(type(booking) is tuple and len(booking) == 2 and _bytes(booking[0]) and type(booking[1]) is str
                and booking[1].strip(), 'a declared booking needs positive integer bytes and its basis')
    if measured:
        predicted, basis = max(peak for _, peak in measured), MEASURED
    elif booking is not None:
        predicted, basis = booking[0], BOOKING
    else:
        raise StartGateRefused('no completed PASS record of %s and no declared booking: the start gate has no '
                               'prediction and refuses (there is no default)' % (key,))
    machine = MONITOR.reading(load=0) if machine is None else machine    # its limits use memory only: no CPU sample
    limits = GATE.limits(machine, GATE.setting(machine, environ), predicted)
    return {'schema': SCHEMA, 'key': dict(key), 'predicted_peak_bytes': predicted, 'basis': basis,
            'measured': [{'record': source, 'peak_bytes': peak} for source, peak in measured],
            'booking': None if booking is None else {'bytes': booking[0], 'basis': booking[1],
                                                     'used': not measured},
            'gate_bytes': gate_bytes(predicted), 'margin': '1/5', 'free_floor_bytes': GATE.FLOOR_BYTES,
            'allowance_bytes': GATE.ALLOWANCE_BYTES, 'limits': limits}


def admit(decision, available_bytes, flags=None):
    """The decision with this start's available memory and seed flag; refuses a random seed or a gate above it.

    ``flags``: the interpreter's sys.flags unless given (tests pass a stand-in).
    """
    flags = sys.flags if flags is None else flags
    seed = getattr(flags, 'hash_randomization', None)
    require(type(seed) is int and seed == 0,
            'production requires seed 0: run with PYTHONHASHSEED=0 and without -I or -E')
    require(type(decision) is dict, 'start gate decision must be a dict')
    gate = decision.get('gate_bytes')
    require(_bytes(gate), 'start gate decision needs positive integer gate_bytes')
    # A decision made before the gate has no limits, and its receipts are still validated.
    require('limits' not in decision or GATE.check_limits(decision['limits']),
            'start gate decision memory limits differ from the gate\'s arithmetic on their own entries')
    if not (type(available_bytes) is int and available_bytes >= gate):
        raise StartGateRefused('start gate refused: %s bytes available, the gate is %d (predicted peak %s bytes, '
                               '%s)' % (available_bytes, gate, decision.get('predicted_peak_bytes'),
                                        decision.get('basis')))
    return dict(decision, available_bytes=available_bytes, hash_randomization=0)


# The guard samples {parent_rss, process_tree_rss}. The gate predicts the main process: a run whose workers do not
# fit drops them, and the prediction's fifth leaves room for one.
MAIN_PEAK = 'parent_rss'
ARGUMENT = '--start-gate'


def stage_key(stage, interval):
    """The gate key of one route (1) stage: its name and interval number."""
    return {'route': 'fresh-interval', 'stage': stage, 'interval': interval}


def add_arguments(parser, *, peak_help=None, bytes_help='declared stage peak in bytes',
                  basis_help='where that booking comes from (recorded with it)'):
    """The by-need gate's launch options. ``peak_help``: for an entry that also takes completed records
    (--peak-record), whose peak is used before a booking."""
    if peak_help is not None:
        parser.add_argument('--peak-record', type=Path, action='append', default=[], dest='peak_records',
                            help=peak_help)
    parser.add_argument('--booking-bytes', type=int, help=bytes_help)
    parser.add_argument('--booking-basis', help=basis_help)


def encode(decision):
    """The decision as the one compact JSON value that follows ARGUMENT in a guarded child's command."""
    return json.dumps(decision, sort_keys=True, separators=(',', ':'), allow_nan=False)


def child_admit(text, available_bytes, flags=None):
    """A guarded child's start: its launcher's decision, admitted again against this process's free memory."""
    try:
        decision = json.loads(text)
    except ValueError:
        decision = None
    require(type(decision) is not dict or 'limits' in decision,
            'this start gate decision has no memory limits: launch it again with this build')
    return admit(decision, available_bytes, flags)


def run_limits(decision):
    """A start's cap, floor and ledger: its decision's, or the earlier figures for a decision made before the gate."""
    limits = decision.get('limits') if type(decision) is dict else None
    if limits is None:
        return dict(GATE.EARLIER_LIMITS)
    return {name: limits[name] for name in ('rss_bytes', 'free_floor_bytes', 'logical_budget_bytes')}


def guardian_limits(decision):
    """The guard's cap and floor of a start's decision."""
    limits = run_limits(decision)
    return {'rss_bytes': limits['rss_bytes'], 'free_floor_bytes': limits['free_floor_bytes']}


def child_limits(text):
    """A guarded child's guard cap and floor, from its launcher's decision, before the run admits it."""
    try:
        decision = json.loads(text) if type(text) is str else None
    except ValueError:
        decision = None
    require(type(decision) is dict and 'limits' in decision,
            'this run has no start gate decision with memory limits: launch it with a booking or a peak record')
    return guardian_limits(decision)


def guard_limits(admitted):
    """The receipts' guard_limits: the start's cap, floor and ledger, and start_available_bytes = this start's gate."""
    limits = run_limits(admitted)
    return {'rss_bytes': limits['rss_bytes'], 'free_floor_bytes': limits['free_floor_bytes'],
            'start_available_bytes': admitted['gate_bytes'], 'logical_budget_bytes': limits['logical_budget_bytes']}
