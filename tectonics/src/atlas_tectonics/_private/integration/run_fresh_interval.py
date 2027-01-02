"""Route (1) fresh-start runner: run A (the root) and run B (interval 1).

Each run ends in a Step 9(a) seal (option B, explicit sealing contract):
the runner seals its interval file and exits without promoting it. The launcher
(launch_fresh_interval.py) runs the independent fresh-process reader on the
sealed file and promotes it only after the reader passed, with
IntervalStoreSet.adopt_and_promote. Nothing is adopted or promoted here.

- Mode ``root`` (run A):
  - the deterministic admission (fresh_interval_driver.create_root);
  - the interval catalog, created under the admission's own workflow ID;
  - the sequence-0 root.
  The runner record (head SegmentRef, producer and runtime identities, root
  identity) is then written durably BEFORE interval-0000 is sealed, and a
  sealed-awaiting-reader record follows the seal.
- Mode ``interval`` (run B):
  - open the accepted catalog, which must hold exactly run A's root, adopted
    from run A's records after the reader's PASS, and begin interval-0001;
  - restore the owner and interval's starting state through CollarWorkflow.open;
  - advance exactly one interval through heat/fresh_joined_control, with
    the batched columnar completed-query store (WP17);
  - with the workflow still open: the successor checks and bounded_preseal,
    then the durable runner record, then the seal of interval-0001.
- Mode ``interval`` with ``interval`` N >= 2 (item 21): run B one interval further. The
  sealed lineage names interval N-1's head. The catalogue must be at that interval
  before fresh_interval_driver.advance_successor_interval advances it once.

The guard, gates, retained scope, storage points and successor checks are
run_prepared_restart's. The launcher takes the head and both identities from
the runner record, never from its own arguments (storage contract);
without that record a sealed file can only be quarantined. Every refusal is
recorded with its first-raised exception.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any

# Launched as a script (-s -P): the package folder is not on sys.path yet.
if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))


from atlas_shared.execution import profiling
from atlas_shared.execution.save_points import canonical, durable_move, relocate_profile, save_root as saved_root
from atlas_shared.execution.world_spec import WorldSpecError, is_seeded, validate_world_spec
from atlas_tectonics._private.integration import run_prepared_restart as RUN
from atlas_tectonics._private.integration import start_gate as SG
from atlas_tectonics._private.integration.geometry import reader_overlap_gate as OG
from atlas_tectonics.integration.parallel.worker_bootstrap import bytecode_options
from atlas_tectonics._private.integration.interval_admission import admitted, protect_profile
from atlas_tectonics.integration.resources import is_sha256, require_sha256
from atlas_shared.machine import resources_monitor as MONITOR

PROFILE_SCHEMA = 'atlas.fresh-interval-profile.v2'
RESULT_SCHEMA = 'atlas.fresh-interval-result.v1'
RUNNER_RECORD_SCHEMA = 'atlas.fresh-interval-runner-record.v1'
SEALED_SCHEMA = 'atlas.fresh-interval-sealed-awaiting-reader.v1'
VERDICT_SCHEMA = 'atlas.fresh-interval-reader-verdict.v1'
MODES = ('root', 'interval')
INTERVALS = {'root': 0, 'interval': 1}
SEALED_STATUS = {'root': 'SEALED_ROOT_AWAITING_READER', 'interval': 'SEALED_INTERVAL_AWAITING_READER'}
STOPPED_STATUS = 'STOPPED_BEFORE_ADVANCE_ROOT_REOPENED'
READER_PASS = {'root': 'PASS_ROOT_INDEPENDENT_REOPEN', 'interval': 'PASS_INTERVAL_INDEPENDENT_REOPEN'}
CATALOG = 'interval-catalog.json'
DRIVER = 'fresh_interval_driver'
# The profile declares its completed-query store. WP17's batched columnar store is used only when
# declared (Step 10 enables it after its durability refuter runs clean), else the
# file store; a declared store the runtime lacks refuses, never a silent fallback.
# flush() precedes the recorded counts with either store.
QUERY_STORE_FLAG = RUN.QUERY_STORE_FLAG
QUERY_STORES = RUN.QUERY_STORES
# Route (1) helpers, bound to reviewed paths before any work; the driver is
# bound separately, as advance_driver.
# The joined helper is heat/fresh_joined_control (G-R3-1 (b')): its end mesh is compact and unpublished
# (publish_mesh_patch), and _publish publishes it after its partition.
FRESH_MODULES = ('prepared_interval_driver', 'heat_interval_r9_spec',
                 'private_heat_original_spatial_r1', 'private_heat_original_joined_r8',
                 'private_heat_joined_consumer_r6', 'private_heat_geometry_observer_r1',
                 'runtime_radial_fixture', 'initial_pressure_force',
                 'compact_restart_store', 'compact_restart_patch', 'bounded_preseal', 'reopen_prepared_restart',
                 'content_cache', 'historical_admission', 'private_heat_continuation_guard_r3',
                 'windows_workload_job', 'private_heat_resource_diagnostics_r1',
                 'publish_mesh_patch', 'interface_worker_selection')
ROOT_REOPEN_DEFERRED = 'Step 9(a): the independent fresh-process reader reopens the sealed root before promotion'
# A joined accounted imbalance refuses unsealed. run.json retains the funded balance
# and reports its retained_balance_failure_retained_bytes through the final save.
# A bounded pre-seal refusal requires review and preserves the
# interval's compute. The candidate is still sealed (sealing accepts nothing), the runner
# record names the refusal and the state is REVIEW_STATUS. Nothing in that state is ever
# adopted automatically: reopen_fresh_restart.adopt needs the reader's PASS on that file,
# a written diagnosis showing a checker (not data) defect, and a recorded approval. A data
# integrity cause means quarantine and a rerun. A failure of the seal itself stays fatal.
REVIEW_STATUS = 'FAILED_PRESEAL_SEALED_FOR_REVIEW'
REVIEW_ADOPTION = ('never automatic: the reader PASS on this file, a written diagnosis showing a checker '
                   'defect and a recorded approval naming the file SHA-256 and the verdict are all required')
# An interrupted root can resume its own measurement store.
MEASUREMENT_STORE = 'initial-measurements.sqlite'
MEASUREMENT_SIDECARS = ('-wal', '-journal', '-shm')
MEASUREMENT_COUNTS = ('unique_chunks', 'snapshots', 'encoded_payload_bytes', 'database_bytes', 'operations')
DIAGNOSTIC = 'DIAGNOSTIC_UNCERTIFIED_NO_QUALIFICATION'
# reopen_fresh_restart's adoption record, restated here (the reader imports this module, not the
# reverse); test_run_fresh_interval checks both against the reader's own definitions.
ADOPTED_SCHEMA = 'atlas.fresh-interval-adopted.v1'
ADOPTED_STATUS = 'ADOPTED_AFTER_INDEPENDENT_READER'
# Item 21. The review approval of a review-only interval moved here from reopen_fresh_restart,
# which aliases it: adoption_inputs verifies it at adoption and sealed_lineage carries its SHA-256.
REVIEW_APPROVAL_SCHEMA = 'atlas.fresh-interval-review-approval.v1'
REVIEW_APPROVERS = ('reviewer', 'owner')
# fresh_interval_driver's and prepared_interval_driver's; test_run_fresh_interval checks all three.
LINEAGE_SCHEMA = 'atlas.fresh-interval-lineage.v1'
MAX_RECEIPT = 64 << 20
COPY_BLOCK = 1 << 20


class FreshRefused(RUN.RestartRefused):
    pass


class PresealSealedForReview(FreshRefused):
    pass


def require(condition, message):
    if not condition:
        raise FreshRefused(message)


def record_name(kind, interval):
    return f'{kind}-interval-{interval:04d}.json'


def runner_record_path(store_directory, interval):
    return Path(store_directory)/record_name('runner-record', interval)


def sealed_record_path(store_directory, interval):
    return Path(store_directory)/record_name('sealed-awaiting-reader', interval)


def verdict_path(store_directory, interval):
    return Path(store_directory)/record_name('reader-verdict', interval)


def adopted_path(store_directory, interval):
    return Path(store_directory)/record_name('adopted', interval)


def approval_path(store_directory, interval):
    return Path(store_directory)/record_name('review-approval', interval)


def interval_number(mode, interval=None):
    """The interval a run seals: the mode's own, or an explicit N >= 1 of the interval mode (item 21)."""
    if interval is None:
        return INTERVALS[mode]
    require(mode == 'interval' and type(interval) is int and interval >= 1,
            'an explicit interval is N >= 1 of the interval mode')
    return interval


def parent_pin(number, parent_adopted_sha256):
    """The explicit adopted(N-1) file pin: required for interval N >= 2 and refused otherwise."""
    require((number >= 2) == (parent_adopted_sha256 is not None),
            'interval N >= 2 needs exactly the adopted(N-1) pin, and only it')
    return None if parent_adopted_sha256 is None else RUN._sha(parent_adopted_sha256)


def mode_output(row, mode, interval=None):
    number = interval_number(mode, interval)
    output = Path(row['output_directory'])/('run-'+mode+('' if number <= 1 else f'-{number:04d}'))
    # The profile already keeps the store outside run-root and run-interval; it cannot name interval N's.
    require(number <= 1 or not Path(row['store_directory']).is_relative_to(output),
            'the interval store must outlive the interval N run output')
    return output


def write_durable(path, value):
    """Exclusive, flushed and fsynced canonical JSON; returns its SHA-256.

    A record that exists is never replaced: a second attempt for the same
    interval refuses, so no later process can overwrite an earlier assertion.
    """
    raw = canonical(value)
    with Path(path).open('xb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return sha256(raw).hexdigest()


def read_record(path, *, schema=None, expected_sha256=None):
    """A durable record, optionally pinned by SHA-256."""
    value, raw = _read_record(path)
    require(expected_sha256 is None or sha256(raw).hexdigest() == expected_sha256,
            'durable record differs from its recorded SHA-256: '+str(path))
    return value


def _read_record(path, schema=None):
    """``read_record``'s value and the bytes it was read from."""
    raw = RUN.ordinary(path).read_bytes()
    return RUN._json(raw), raw


def _hashed_record(path, schema=None):
    """A record and its SHA-256."""
    value, raw = _read_record(path)
    return value, sha256(raw).hexdigest()


def first_raised(error):
    """The earliest exception of a chain (cause, else context), cycle-safe."""
    seen = set()
    while id(error) not in seen:
        seen.add(id(error))
        following = error.__cause__ if error.__cause__ is not None else error.__context__
        if following is None:
            break
        error = following
    return error


@dataclass(frozen=True)
class FreshProfile(RUN.RestartProfile):
    """Pinned route (1) profile: sources, helpers, attempt, store and query directories."""
    save_root: str | None = None        # #126: set when the save was shared or moved; children get it too
    moved_from: str | None = None       # #126: the root its paths were written at, when rebased

    def save_root_words(self):
        return [] if self.save_root is None else ['--save-root', self.save_root]

    @classmethod
    def read(cls, path, pin, save_root=None, only_from=None):
        """#126: with ``save_root``, the profile's paths are taken there from where they were written; with
        ``only_from`` too (another run's profile), only when it was written at that same root."""
        path = RUN.ordinary(path)
        row = RUN.pinned_json(path, pin)
        fields = {'schema', 'workspace', 'completed_query_store', 'qualification_status', 'native_root', 'import_roots', 'modules',
                  'advance_driver', 'output_directory', 'store_directory', 'completed_query_directory',
                  'completed_query_limits', 'historical_inputs'}
        require(type(row) is dict and fields <= set(row) <= fields | {'diagnostic_captures', 'world', 'world_preset'}
                and row['schema'] == PROFILE_SCHEMA,
                'closed reviewed fresh-interval profile required; an older profile is moved with '
                'tools/runs/migrate_run_profile.py')
        if 'diagnostic_captures' in row:
            require(type(row['diagnostic_captures']) is bool, 'diagnostic_captures must be true or false')
        try:
            world = validate_world_spec(row.get('world'))
        except WorldSpecError as error:
            raise FreshRefused(str(error)) from None
        if 'world_preset' in row:
            from atlas_tectonics._private.integration.heat.runtime_radial_fixture import E1_D2_PRESET
            require(row['world_preset'] == E1_D2_PRESET and is_seeded(world) and world['plate_count'] == 3
                    and world['radius_m'] == 6371000.0
                    and world['lengths_m'] == [300000.0, 300000.0, 300000.0]
                    and world['depth_range_m'] == [0.0, 660000.0],
                    f"world_preset must be '{E1_D2_PRESET}' with the 3-plate Earth-scale world "
                    '(radius 6371000 m, lengths 300000 m, depth 0..660000 m)')
        require(not (is_seeded(world) and qualification_root() is not None),
                'ATLAS_REAL_INPUT_QUALIFICATION is bound to the q297 regression fixture and cannot be used with a seeded world profile')
        required = set(FRESH_MODULES)
        # A previous-run reader may still inspect a pinned pre-move profile.
        require(type(row['modules']) is dict and set(row['modules']) in (required, required | {'dev_stage_timing'}),
                'complete explicit route (1) helper bindings required')
        driver = row['advance_driver']
        require(row['completed_query_store'] in QUERY_STORES,
                'the profile must declare its completed-query store: columnar or files')
        require(type(row['qualification_status']) is str and row['qualification_status'],
                'the profile must declare its qualification status')
        historical = row['historical_inputs']
        require(type(historical) is dict and set(historical) == {'path', 'sha256'}
                and RUN._sha(historical['sha256']) == RUN.HISTORICAL_INPUTS_SHA256,
                'explicit fixed historical input catalogue required')
        RUN._sha(driver['sha256'])
        for field in ('output_directory', 'store_directory', 'workspace'):
            value = row[field]
            require(type(value) is str and Path(value).is_absolute() and '..' not in Path(value).parts,
                    f'absolute {field} without parent traversal required')
        output = Path(row['output_directory'])
        store = Path(row['store_directory'])
        workspace = Path(row['workspace'])
        query_name = row['completed_query_directory']
        require(type(query_name) is str and query_name and '..' not in Path(query_name).parts,
                'explicit contained completed-query directory required')
        query = Path(query_name)
        require(query != Path('.'), 'completed-query directory must name a directory below its owner')
        if not query.is_absolute():
            require(not query.anchor and '\\' not in query_name and ':' not in query_name,
                    'explicit contained completed-query directory required')
        moved_from = None if save_root is None else saved_root(row)
        if moved_from is not None and only_from is not None and                 os.path.normcase(os.path.normpath(moved_from)) != os.path.normcase(os.path.normpath(only_from)):
            moved_from = save_root = None       # another save's profile: its paths stay as written
        if moved_from is not None:  # #126: a shared or moved save, its validated paths taken where it now is
            save_root = os.path.abspath(save_root)
            row = relocate_profile(row, moved_from, save_root, Path(__file__).resolve().parents[3])   # this checkout
            output, store, workspace = (Path(row[name]) for name in ('output_directory', 'store_directory', 'workspace'))
            query = Path(row['completed_query_directory'])
        workspace = workspace.resolve()
        query_dir = (workspace / query).resolve()
        owner = output.parent.resolve()
        output_dir = output.resolve()
        saved = (owner.name.lower() == 'tectonics' and output.name.lower() == 'outputs'
                 or output_dir.parent.name.lower() == 'tectonics' and output_dir.name.lower() == 'outputs')
        if saved or query.is_absolute():
            require(output_dir.parent == owner and store.resolve() == owner / 'store'
                    and query_dir == owner / 'queries',
                    'the save layout requires output, store and queries from the same run')
        else:
            require(query_dir != workspace and query_dir.is_relative_to(workspace),
                    'completed-query directory must be inside its workspace')
        quota = row['completed_query_limits']
        require(type(quota) is dict and set(quota) == RUN.QUERY_LIMIT_FIELDS and
                all(type(value) is int and value > 0 for value in quota.values()),
                'explicit positive completed-query entry and byte limits required')
        return cls(path, pin, canonical(row), save_root, moved_from)


class FreshSources(RUN.RestartSources):
    """RestartSources for a route (1) profile."""

    def __init__(self, profile):
        super().__init__(profile)


query_store_arguments = RUN.query_store_arguments


def composition(sources):
    """The module namespace fresh_interval_driver reads: r9's modules with the fresh joined control."""

    from atlas_tectonics.integration.geometry import differential_geometry as G
    from atlas_tectonics.integration.parallel import profile as PF
    from atlas_tectonics.integration.parallel.selection import InterfaceParallelPolicy
    from atlas_tectonics.integration.coupling.regional_workflow import CollarWorkflow
    from atlas_tectonics.integration.reuse import ExecutionContext
    from atlas_tectonics.codecs.storage import ArrayStore, Compression, StoreLimits
    from threadpoolctl import threadpool_limits
    from atlas_tectonics._fixtures.tests.i04_differential_modes import ACTUATED_CONTROL
    module = sources.module
    fixtures = module('runtime_radial_fixture')
    # FreshProfile.read has validated the block; this fills in its omitted lengths and depths.
    profile_row = sources.profile.record()
    world = validate_world_spec(profile_row.get('world'))
    preset = profile_row.get('world_preset')
    fixture = (partial(fixtures.differential_fixture_for_world, world,
                       **({} if preset is None else {'preset': preset})) if is_seeded(world)
               else fixtures.radial_differential_fixture)
    return SimpleNamespace(
        ExecutionContext=ExecutionContext, ArrayStore=ArrayStore, StoreLimits=StoreLimits, Compression=Compression,
        radial_differential_fixture=fixture,
        spatial=module('private_heat_original_spatial_r1'), D=module('heat_interval_r9_spec'),
        J=module('private_heat_joined_consumer_r6'), Workflow=CollarWorkflow,
        joined=module('private_heat_original_joined_r8'),
        check_initial_pressure_force=module('initial_pressure_force').check_initial_pressure_force,
        ACTUATED_CONTROL=ACTUATED_CONTROL,
        geometry_observer=module('private_heat_geometry_observer_r1'), threadpool_limits=threadpool_limits,
        PF=PF, prepared_interval_driver=module('prepared_interval_driver'), G=G,
        InterfaceParallelPolicy=InterfaceParallelPolicy)


def seal_with_records(store, head_key, *, store_directory, interval, identities, record, save, extra):
    """Durable runner record, then the seal without promotion, then the sealed record.

    ``identities`` are the producer and runtime identities the candidate was
    begun with. The runner record asserts them with the head, so the launcher
    takes all three from that record and from nothing else. The sealed file does
    not bind the identities, so they are compared with the candidate before
    anything is recorded, and with the sealed entry after.
    """
    written = {}

    def record_head(head):
        value = {**extra, 'schema': RUNNER_RECORD_SCHEMA, 'interval': interval, 'head': head, **identities}
        path = runner_record_path(store_directory, interval)
        written['sha256'] = write_durable(path, value)
        record['runner_record'] = {'path': str(path), 'sha256': written['sha256']}
        save()
    sealed = store.seal_pending(head_key, record_head=record_head)
    entry = sealed['entry']
    value = {'schema': SEALED_SCHEMA, 'interval': interval, 'entry': entry,
             'expected_catalog_digest': sealed['expected_catalog_digest'], 'runner_record_sha256': written['sha256']}
    path = sealed_record_path(store_directory, interval)
    record['sealed_awaiting_reader'] = {'path': str(path), 'sha256': write_durable(path, value)}
    save()
    return value


def preseal_or_review(preseal, *, seal_for_review, check):
    """bounded_preseal's evidence; on its refusal, or any checker defect, seal for review and raise.

    Memory exhaustion and cancellation are not checker verdicts: they propagate
    unsealed. ``check`` (the forced guard check) runs before any seal, so a live
    guard abort also stops here. ``seal_for_review(cause)`` writes the durable
    record and seals; if it fails, that failure propagates (a seal failure is fatal).
    """
    try:
        return preseal()
    except (MemoryError, CancelledError):
        raise
    except Exception as error:  # every checker refusal or defect is kept for review, then re-raised
        check()
        cause = _error(error)
        seal_for_review(cause)
        raise PresealSealedForReview('bounded pre-seal refused; the interval is sealed for review only: '
                                     + cause['message']) from error


def review_approval(store_directory, interval, approval_sha256, *, entry, verdict_sha256):
    """The conditions for adopting a review-only interval, all required.

    (a) the reader PASS on this exact file (the verdict, checked by the caller);
    (b) a written diagnosis showing a checker defect, not a data defect;
    (c) a recorded approval by a recognised approver naming the file SHA-256 and the verdict.
    A data-integrity cause is quarantined and never adopted: the interval is rerun after the fix.
    """
    path = approval_path(store_directory, interval)
    approval, raw = _read_record(path, REVIEW_APPROVAL_SCHEMA)
    # Human-written external approval keeps its schema and canonical-encoding checks.
    require(type(approval) is dict and approval.get('schema') == REVIEW_APPROVAL_SCHEMA,
            REVIEW_APPROVAL_SCHEMA+' record required: '+str(path))
    require(canonical(approval) == raw, 'canonical '+REVIEW_APPROVAL_SCHEMA+' record required: '+str(path))
    require(approval_sha256 is None or sha256(raw).hexdigest() == approval_sha256,
            'durable record differs from its recorded SHA-256: '+str(path))
    require(approval.get('interval') == interval and approval.get('file_sha256') == entry['file_sha256'] and
            approval.get('verdict_sha256') == verdict_sha256 and approval.get('approver') in REVIEW_APPROVERS and
            type(approval.get('approved_at')) is str and approval['approved_at'],
            'review approval does not name this sealed file, its reader verdict and an approver')
    diagnosis = approval.get('diagnosis')
    require(type(diagnosis) is dict and is_sha256(diagnosis.get('sha256')),
            'review approval requires a written diagnosis with a valid SHA-256')
    return approval


WIDTH_GATE_V1, WIDTH_GATE_V2 = 'atlas.exact-width-gate.v1', 'atlas.exact-width-gate.v2'


def width_gate_passed(gate, k):
    """Interval k >= 1's durable width gate passed before k+1: v1 at k = 1, v2 for k at k >= 2."""
    return type(gate) is dict and gate.get('passed') is True and (
        gate.get('schema') == WIDTH_GATE_V1 and 'interval' not in gate
        if k == 1 else gate.get('schema') == WIDTH_GATE_V2 and gate.get('interval') == k and
        gate.get('next_interval') == k+1)


def diagnostic_tree(sources):
    """Whether this tree's profile is a diagnostic one (rulings 4a, 27: proof and real trees are not)."""
    return sources.profile.record()['qualification_status'] == DIAGNOSTIC


def _diagnostic_captures_requested(sources, asked, row):
    """True when optional diagnostic captures were explicitly requested on a diagnostic tree, else None."""
    if asked:
        require(diagnostic_tree(sources), '--diagnostic-captures is for diagnostic trees only')
        return True
    return True if (diagnostic_tree(sources) and bool(row.get('diagnostic_captures', False))) else None


def _adopted_link(directory, k, pin, *, read_verdict=True):
    """Interval k's adoption link. Reads the verdict only when the caller consumes it."""
    adopted, adopted_sha = _hashed_record(adopted_path(directory, k), ADOPTED_SCHEMA)
    require(pin is None or adopted_sha == pin,
            'durable record differs from its recorded SHA-256: '+str(adopted_path(directory, k)))
    runner = read_record(runner_record_path(directory, k), schema=RUNNER_RECORD_SCHEMA)
    sealed_sha = RUN.file_hash(sealed_record_path(directory, k))
    verdict = read_record(verdict_path(directory, k), schema=VERDICT_SCHEMA) if read_verdict else None
    link = {'interval': k, 'runner_sha256': adopted['runner_record_sha256'], 'sealed_sha256': sealed_sha,
            'verdict_sha256': adopted['verdict_sha256'], 'adopted_sha256': adopted_sha}
    if 'review_approval_sha256' in adopted:
        link['review_approval_sha256'] = adopted['review_approval_sha256']
    return {'runner': runner, 'verdict': verdict, 'adopted': adopted, 'link': link}


def sealed_lineage(store_directory, interval, parent_adopted_sha256):
    """Item 21's gate for interval N >= 2, on records only, before the catalog opens.

    Interval N-1's adoption is read by its explicit pin (admitted once in main()), carrying
    runner_record_sha256 and verdict_sha256 from the adoption without rehashing them; a review
    adoption carries its approval SHA-256 from adopted(N-1) (verified at adoption). Each earlier
    interval passed the same gate when it was the parent, so only the root's runner record is
    read again, however long the run is. At N = 2, the root link reads adopted(0) and runner(0)
    without parsing the unused root verdict.
    """
    directory = Path(store_directory)
    parent = _adopted_link(directory, interval-1, parent_adopted_sha256)
    runner, adopted = parent['runner'], parent['adopted']
    if interval == 2:
        first = _adopted_link(directory, 0, runner.get('parent_adopted_sha256'), read_verdict=False)
        root, root_link = first['runner'], first['link']
    else:
        root = read_record(runner_record_path(directory, 0), schema=RUNNER_RECORD_SCHEMA)
        root_link = runner['lineage']['records'][0]
    lineage = {'schema': LINEAGE_SCHEMA, 'interval': interval-1, 'workflow_id': root['workflow_id'],
               'root_key': root['root']['root_key'], 'head_key': runner['advanced_endpoint']['head'],
               'catalog_digest': adopted['catalog_digest'], 'catalog_sha256': adopted['catalog_sha256'],
               'records': [root_link, parent['link']]}
    return {'lineage': lineage, 'root_runner': root, 'parent_verdict': parent['verdict'],
            'parent_adopted': adopted, 'parent_adopted_sha256': parent_adopted_sha256}


def measured_successor_workers(profile, lineage, number, selector, *,
                               logical_budget_bytes, rss_cap_bytes=None):
    """Worker counts from the adopted parent's measured peaks. Refuses a parent recorded as failed."""
    path = mode_output(profile.record(), 'interval', number-1)/'run.json'
    pin = lineage['parent_verdict'].get('producer_receipt_sha256')    # carried into this run's record
    receipt = OG._retry_sharing(
        lambda: RUN.pinned_json(path, pin, MAX_RECEIPT, verify_pin=False), 'parent worker receipt')
    require(receipt.get('final_reserved_bytes') == 0 and (
                'review_approval_sha256' in lineage['parent_adopted'] or
                receipt.get('status') == SEALED_STATUS['interval'] and receipt.get('errors') == []),
            f'interval {number-1} was adopted, but its run was recorded as failed')
    resources = receipt.get('resources', {})
    worker_phase = (resources.get('sampled_peak_by_phase') or {}).get('actual-differential-geometry') or {}
    parent = {'real_peak_bytes': resources.get('sampled_peak_bytes', {}).get('parent_rss'),
              'logical_peak_bytes': receipt.get('logical_budget_final', {}).get('peak_reserved_bytes'),
              'phase_parent_peak_bytes': worker_phase.get('parent_rss')}
    result = {'schema': selector.PARENT_SELECTION_SCHEMA,
              'parent_receipt': {'path': str(path), 'sha256': pin}, 'parent': parent,
              'decision': selector.select_composed(parent=parent, logical_budget_bytes=logical_budget_bytes,
                                                   rss_cap_bytes=rss_cap_bytes)}
    return result


def _sidecars(path):
    return [Path(str(path)+suffix).name for suffix in MEASUREMENT_SIDECARS if Path(str(path)+suffix).exists()]


def observe_measurements(record, save):
    """Record the root's measurement counts after its store closes."""
    def observe(statistics, bounds):
        cells = bounds.record()['cells']
        record['initial_measurement_store'] = {
            'filename': MEASUREMENT_STORE, 'statistics': {name: statistics[name] for name in MEASUREMENT_COUNTS},
            'initial_component_queries': sum('initial_accuracy' in cell for cell in cells)}
        save()
    return observe


def _copy_store_file(source, target, check, block_size=COPY_BLOCK):
    size = 0
    with RUN.ordinary(source).open('rb') as reader, target.open('xb') as writer:
        try:
            while block := reader.read(block_size):
                check()
                size += len(block)
                writer.write(block)
            writer.flush()
            os.fsync(writer.fileno())
        except BaseException:
            writer.close()
            target.unlink(missing_ok=True)
            raise
    return size


def _resume_measurements(requested, output, check, budget):
    """Consume the chain's released selection. Publish the database only after its sidecars are complete."""
    source, target = requested/MEASUREMENT_STORE, output/MEASUREMENT_STORE
    pending = target.with_suffix('.copying')
    block_size = min(COPY_BLOCK, budget.available_bytes // 2)
    if block_size <= 0:
        return {'from': str(requested), 'copied': False, 'reason': 'no copy workspace'}
    with budget.try_reserve(2 * block_size, category='initial-measurement-restart-copy') as admitted:
        if not admitted:
            return {'from': str(requested), 'copied': False, 'reason': 'no copy workspace'}
        began = time.perf_counter()
        for name in _sidecars(source):
            _copy_store_file(source.parent/name, output/name, check, block_size)
        size = _copy_store_file(source, pending, check, block_size)
        durable_move(pending, target)
    return {'from': str(requested), 'copied': True, 'bytes': size,
            'copy_seconds': round(time.perf_counter()-began, 3)}    # #91: a copy of a save, not a save's write


QueryStages = RUN.QueryStages


@contextmanager
def _focused_capture(artifacts):
    """Expose the selected directory for the lifetime of the focused capture."""
    variable = 'ATLAS_FOCUSED_ARTIFACT_DIR'
    previous = os.environ.get(variable)
    os.environ[variable] = str(RUN.ordinary(artifacts, directory=True))
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(variable, None)
        else:
            os.environ[variable] = previous


def run_fresh_interval(profile, *, sources, guard, record, save, mode, stop_before_advance=False,
                       start_gate=None, query_stages=None, interval=None, parent_adopted_sha256=None,
                       require_heat_pool=False, diagnostic_captures=False, resume_measurements=None,
                       earlier_saves=None, s8_footprints=None):
    """Run A or run B under the selected pinned sources and the live external guard.

    ``stop_before_advance`` (run B only, the smoke): stop after the adopted workflow is
    reopened by ID via CollarWorkflow.open using the admitted inputs and its root fields are
    recorded in ``root_reproduced``. The launcher's start gate admits this
    process against its available memory.
    ``interval`` and ``parent_adopted_sha256`` (item 21): run B of interval N >= 2 from exactly that
    adopted(N-1) file; see sealed_lineage. Neither is derived here.
    """
    require(type(profile) is FreshProfile and type(sources) is FreshSources and sources.profile is profile and
            mode in MODES, 'actual pinned sources and a route (1) mode required')
    number = interval_number(mode, interval)
    row = profile.record()
    captures = _diagnostic_captures_requested(sources, diagnostic_captures, row)
    bound = {name: sources.module(name) for name in (DRIVER, *FRESH_MODULES)}
    FRESH, CRS, PRESEAL = bound[DRIVER], bound['compact_restart_store'], bound['bounded_preseal']
    from atlas_tectonics.integration.endpoint_checkpoints import EndpointCheckpoints
    from atlas_shared.execution.budgets import WorkBudget
    declared = sources.query_store()
    query_arguments = dict(query_store_arguments(EndpointCheckpoints, declared), **(earlier_saves or {}))
    record['completed_query_store'] = {'declared': declared, 'arguments': query_arguments}
    m = composition(sources)
    record.update(RUN.interpreter_gate(), mode=mode, interval=number)
    output = mode_output(row, mode, interval)
    store_directory = Path(row['store_directory'])
    catalog = store_directory/CATALOG
    limits = row['completed_query_limits']
    available = MONITOR.free_memory()
    admitted = SG.child_admit(start_gate, available)
    selected_limits = SG.guard_limits(admitted)
    guard.budget = budget = WorkBudget(selected_limits['logical_budget_bytes'], max_predicate_work_units=1 << 44,
                                       rss_cap_bytes=selected_limits['rss_bytes'])
    RUN._guard_boundary(sources, guard, budget, limits=selected_limits)
    check = lambda: guard.check(force=True)
    check()
    from atlas_tectonics.integration.reuse import execution_identity
    execution = execution_identity('scipy')
    identities = {'producer_identity': profile.sha256, 'runtime_identity': execution}
    record.update(guard_limits=selected_limits, start_gate=admitted,
                  memory_at_start=dict(available_bytes=admitted['available_bytes']), identities=identities,
                  completed_query_limits=dict(limits), production_acceptance=False)
    RUN.ordinary(store_directory.parent, directory=True)
    with profiling.diagnostic_captures(captures), RUN.retained_run(budget, record) as scope:
        if resume_measurements is not None:
            require(mode == 'root' and diagnostic_tree(sources) and not record.get('open_proofs'),
                    'interrupted measurements require a diagnostic root without open proofs')
            record['resumed_measurements'] = _resume_measurements(
                resume_measurements, output, check, budget)
        if mode == 'root':
            if store_directory.exists():
                # A protected pre-root restart may leave the persistent publisher lock.
                lock = store_directory/(CATALOG+'.lock')
                require(diagnostic_tree(sources)
                        and set(store_directory.iterdir()) == {lock} and RUN.ordinary(lock).read_bytes() == b'\0',
                        'run A requires a new store or a diagnostic store with only its persistent catalog lock')
            else:
                store_directory.mkdir()

            @contextmanager
            def open_store(workflow_id):
                record['workflow_id'] = workflow_id
                with CRS.CompactRestartStore.create_migration(catalog, workflow_id=workflow_id, scope=scope,
                        query_quota_bytes=limits['max_store_bytes'], **identities) as store:
                    yield store

            def finish_root(_workflow, store, root):
                record['published_root'] = root
                RUN.storage_point(record, 'root-published', checkpoint=catalog, store=store)
                save()
                guard.phase('seal-root-awaiting-reader')
                return seal_with_records(store, root['root_key'], store_directory=store_directory, interval=0,
                    identities=identities, record=record, save=save,
                    extra={'workflow_id': root['workflow_id'], 'root': root, 'producer_pid': os.getpid()})
            with _focused_capture(output):
                record['sealed'] = FRESH.create_root(m, open_store=open_store, budget=budget, artifacts=output,
                                                     phase=guard.phase, finish_root=finish_root, s8_footprints=s8_footprints,
                                                     measurements=observe_measurements(record, save))
            record.update(same_process_cold_reopen=False, same_process_cold_reopen_reason=ROOT_REOPEN_DEFERRED)
            save()
        else:
            query_directory = sources.workspace/row['completed_query_directory']
            RUN.ordinary(query_directory.parent, directory=True)
            query_directory.mkdir(exist_ok=True)
            lineage = None
            if number >= 2:
                guard.phase('sealed-lineage-gate')
                lineage = sealed_lineage(store_directory, number, parent_adopted_sha256)
                record['lineage'] = lineage['lineage']
                lineage['worker_selection'] = measured_successor_workers(
                    profile, lineage, number, bound['interface_worker_selection'],
                    logical_budget_bytes=selected_limits['logical_budget_bytes'],
                    rss_cap_bytes=selected_limits['rss_bytes'])
                record['interface_worker_selection'] = lineage['worker_selection']
                save()
            with CRS.CompactRestartStore.open_catalog(catalog, scope=scope) as store:
                if lineage is None:
                    root_runner, root_sha = _hashed_record(runner_record_path(store_directory, 0), RUNNER_RECORD_SCHEMA)
                else:
                    # Promotion can precede the adoption record on an interrupted retry.
                    require(store.store_set.head.interval == number-1,
                            'interval N is already promoted: finish its interrupted adoption first')
                    root_runner, root_sha = lineage['root_runner'], lineage['lineage']['records'][0]['runner_sha256']
                expected_root = root_runner['root']
                if stop_before_advance:
                    # The smoke: run B's chain, catalog and admission, then the adopted workflow
                    # reopened by ID via CollarWorkflow.open using the admitted inputs and recorded.
                    # No candidate is begun; nothing of interval 1 runs.
                    guard.phase('reopen-adopted-root-stop-before-advance')
                    with _focused_capture(output):
                        record['root_reproduced'] = FRESH.reopen_root(m, store=store,
                            expected_root=expected_root, budget=budget, artifacts=output, phase=guard.phase)
                    record.update(stop_before_advance=True, compact_operations=store.statistics())
                else:
                    record['sealed'] = _advance(record=record, save=save, guard=guard, store=store, m=m, FRESH=FRESH,
                        PRESEAL=PRESEAL, sources=sources, expected_root=expected_root, root_runner_sha256=root_sha,
                        identities=identities,
                        budget=budget, output=output, catalog=catalog, query_directory=query_directory,
                        store_directory=store_directory, check=check, query_stages=query_stages,
                        number=number, lineage=lineage, query_store=(EndpointCheckpoints, declared,
                        query_arguments, limits),
                        **({'require_heat_pool': True} if require_heat_pool else {}))
                    record['compact_operations'] = store.statistics()
                save()
        profiling.checkpoint('sealed-awaiting-reader' if not stop_before_advance else 'stopped-before-advance')
    record['store_directory_after_close'] = RUN._tree(store_directory)
    return budget


def qualification_root():
    """The declared qualification world's evidence root, or None for any other world.

    The fixed interval-1 END table belongs to that world only; every other world's interval 1 takes the
    standard geometry path, as interval 2 onwards always does.
    """
    root = os.environ.get('ATLAS_REAL_INPUT_QUALIFICATION', '').strip()
    return Path(root) if root else None


def _advance(*, record, save, guard, store, m, FRESH, PRESEAL, sources, expected_root, root_runner_sha256,
             identities, budget, output, catalog, query_directory, store_directory, check, query_store,
             query_stages=None, number=1, lineage=None,
             require_heat_pool=False):
    """Run B's interval: begin interval ``number``, advance once, then the post-advance protocol with the workflow open.

    Interval 1 advances from the adopted root; interval N >= 2 from the adopted interval N-1 of
    ``lineage`` (sealed_lineage's result), whose runner record and adoption its own record pins.
    """
    owner_type, declared, query_arguments, limits = query_store
    end_provider_factory = None
    qualification = qualification_root()
    # FreshProfile.read refuses a seeded world with a qualification root, so q297 only ever meets the fixture.
    if lineage is None and qualification is not None:
        from atlas_tectonics._private.integration.geometry.endpoint_factory import (
            CARRY_PROOF_SHA, GRID_SHA, make_factory)
        def note_q297_provider(selection):
            record['q297_end_geometry'].update(selection='issued for actual END mesh', **selection)
            save()
        end_provider_factory = make_factory(run_root=qualification/'runs',
            grid_path=qualification/'iv1-diagnostic-prep/landing-gp-r1/successor-grid.json',
            selected_observer=note_q297_provider)
        record['q297_end_geometry'] = dict(selection='configured first-interval END provider',
            scientific_changes=True, grid_sha256=GRID_SHA,
            sweep_payload_sha256='290d83c1afc94a0917078b01175d0f5aa3ee18edb8561d373a9d311de054accc',
            carry_proof_sha256=CARRY_PROOF_SHA,
            inherited_witness_refinements=1, qualification_grid_split='-33/8',
            graph_id='not yet issued', scientifically_certified=False)
        save()
    store.start_next_interval(query_quota_bytes=limits['max_store_bytes'], **identities,
                              saved_ids=store_directory.with_name(store_directory.name + '.saved-ids'),
                              cancel=SimpleNamespace(is_set=guard.check))
    profiling.checkpoint('parent-store-next-interval-begun')

    def query_checkpoints(execution):
        return RUN.completed_queries(owner_type, query_directory, declared=declared, arguments=query_arguments,
                                 execution=execution, budget=budget, cancel=check, limits=limits, record=record,
                                 save=save, query_stages=query_stages, routine_poll=guard.check, include_interfaces=True)

    def finish(workflow, *, before, after, parent, root_bytes):
        RUN._successor_checks(workflow, store=store, before=before, parent=parent,
                                        root_bytes=root_bytes, budget=budget)
        record.update(advanced_endpoint=after, previous_endpoint=before,
                      successor_checks=list(RUN.SUCCESSOR_CHECKS), same_process_cold_reopen=False,
                      same_process_cold_reopen_reason=RUN.SAME_PROCESS_REOPEN_DROPPED)
        # What the publication kept: R2's adopted token, R3's heat-checkpoint token decision
        # ({token_kept, reason, rows}; absent unless R3 is composed) and the end mesh's
        # supports (shared or copied, with the copy's bytes and booking; G-R3-1 (b')).
        published = getattr(workflow, '_published_identity', None) or {}
        record['publication'] = {'token_adopted': published.get('token_adopted'),
                                 'r3_heat_checkpoint': getattr(workflow, '_r3_heat_checkpoint', None),
                                 'end_mesh_supports': list(sources.module('publish_mesh_patch').END_MESH_SUPPORTS)}
        base = {'workflow_id': after['workflow_id'], 'advanced_endpoint': after, 'previous_endpoint': before,
                'producer_pid': os.getpid(), 'root_runner_record_sha256': root_runner_sha256}
        if lineage is not None:
            base.update(parent_runner_record_sha256=lineage['lineage']['records'][-1]['runner_sha256'],
                        parent_adopted_sha256=lineage['parent_adopted_sha256'], lineage=lineage['lineage'])

        retained_balance = None
        if published.get('balance_inputs') is not None:
            balance_inputs = published.pop('balance_inputs')
            check()
            profiling.checkpoint('producer-retained-balance-start')
            from atlas_tectonics._private.integration import retained_balance as RB
            parent_balance = (
                lineage['parent_verdict'].get('retained_balance') if lineage is not None else
                read_record(verdict_path(store_directory, 0), schema=VERDICT_SCHEMA).get('retained_balance'))
            if parent_balance is not None:
                applies = RB.balance_applies(parent_balance, None)
            elif lineage is None:
                applies = RB.balance_applies(None, parent)
            else:
                from atlas_tectonics._private.integration import workflow_transfer as W
                # Release the temporary metadata booking before decoding the exterior state.
                scratch = W._decode_allocation(budget, root_bytes)
                root_meta = None
                try:
                    root_meta = json.loads(root_bytes)
                    applies = RB.balance_applies(None, root_meta)
                finally:
                    root_meta = None
                    del scratch
            if not applies:
                retained_balance = (parent_balance if parent_balance is not None
                                    else {'status': 'not_applicable'})
            else:
                from atlas_tectonics._private.integration.geometry import spatial_workflow_patch as CS
                head = workflow._head
                header = head['exterior_state']
                endpoint = dict(key=head['key'], funding=head['funding_id'],
                                state=header['state_id'], collar=head['state']['result_id'])
                fields = workflow._state.fields
                source_audit = workflow._source_audit
                arrays = {name: fields.array(name) for name in RB._FIELDS}
                arrays.update({'source-audit:'+name: source_audit.array(name) for name in RB._SOURCES})
                state = CS.logical_record(workflow._exterior_state)
                parent_key = expected_root['root_key'] if lineage is None else lineage['lineage']['head_key']
                retained_balance = RB.finish_balance(
                    parent_balance, interval=number, endpoint=endpoint,
                    transport_id=head['exterior_advance']['global_transport_id'],
                    arrays=arrays, state=state, inputs=balance_inputs,
                    budget=budget, cancel=guard.check, store=store, parent_key=parent_key)
                arrays = state = None
            balance_inputs = None
            profiling.checkpoint('producer-retained-balance-done')
            if (retained_balance['status'] == 'recorded' and
                    retained_balance['interval_balance']['conservation']['accounted_closed'] is not True):
                # Keep funded wrapper alive through _workload's final save(); see run.json field.
                record['retained_balance'] = retained_balance
                record['retained_balance_failure_retained_bytes'] = retained_balance.retained_bytes
                save()
                raise FreshRefused('retained accounted balance did not close')

        def seal_for_review(cause):
            nonlocal retained_balance
            retained_balance = None
            record['preseal_refused'] = cause
            save()
            guard.phase('seal-interval-for-review')
            sealed = seal_with_records(store, after['head'], store_directory=store_directory, interval=number,
                identities=identities, record=record, save=save,
                extra=dict(base, preseal_refused=cause, review_only=True))
            entry = sealed['entry']
            record['review_only'] = {'state': REVIEW_STATUS, 'cause': cause, 'adoption': REVIEW_ADOPTION,
                'sealed_file': {k: entry[k] for k in ('filename', 'file_sha256', 'logical_seal')}}
            save()
        # Bounded pre-seal checks of this unsealed interval. Joined balances closed above.
        # Full re-proof runs only on explicit --full-core or review.
        evidence = preseal_or_review(lambda: PRESEAL.bounded_preseal(workflow, store=store,
            after=after, budget=budget, cancel=check), seal_for_review=seal_for_review, check=check)
        identities_record = evidence.pop('record_identities')
        # Unit A: the widths from the publication's renders. Its identities are not compared with
        # identities_record at run time (ruling 4d; test T-9).
        from atlas_tectonics._private.integration import width_gate as WG   # function-local: not a pressure-startup module
        widths = WG.producer_widths(workflow, store, number)
        record.update(record_identities=identities_record, preseal_bounded_check=evidence, **widths)
        RUN.storage_point(record, 'after-advance', checkpoint=catalog, query_directory=query_directory, store=store)
        save()
        guard.phase('seal-interval-awaiting-reader')
        balance_extra = {} if retained_balance is None else {'retained_balance': retained_balance}
        try:
            return seal_with_records(store, after['head'], store_directory=store_directory, interval=number,
                identities=identities, record=record, save=save,
                extra=dict(base, record_identities=identities_record, **balance_extra, **widths))
        finally:
            retained_balance = balance_extra = None
    RUN.storage_point(record, 'before-advance', checkpoint=catalog, query_directory=query_directory, store=store)
    save()
    # SL-D2: the pose memo carried between interval processes, beside the store folder, never inside it
    # (the store is sealed, measured and read by a separate reader). No input to any result. The first
    # interval starts empty (D-2).
    from atlas_tectonics.integration.geometry import wall_measures    # function-local, as width_gate below
    memo_path = store_directory.with_name(wall_measures.pose_memo_name(store_directory.name))
    held = 0 if lineage is None else wall_measures.load_pose_memo(memo_path)
    record.update(_install_compiled_routes(
        identities['producer_identity'],
        rss_cap_bytes=record.get('guard_limits', {}).get('rss_bytes')))
    from atlas_tectonics._private.integration.geometry import mi_native_loader as native
    leaf_route = record['compiled_leaf_jets']['route'] == 'compiled:numba-leaf-limbs'
    native.require_factory(leaf_route)
    if leaf_route and native.mode() != 'off':      # the kernel runs only inside the compiled leaf route
        record['mi_native_kernel'] = native.runtime()
    guard.phase('advance-exactly-one-fresh-interval')
    # Unit A: the publications inside the advance enter their proofs for finish's width pass.
    from atlas_tectonics._private.integration import width_gate as WG       # function-local: not a pressure-startup module
    with _focused_capture(output):
        if lineage is None:
            sealed = FRESH.advance_first_interval(m, store=store, expected_root=expected_root, budget=budget,
                artifacts=output, phase=guard.phase, guard=guard, record=record, save=save,
                query_checkpoints=query_checkpoints, finish=finish,
                end_geometry_provider_factory=end_provider_factory, output_proofs=WG.collect_proofs,
                **({'require_heat_pool': True} if require_heat_pool else {}))
        else:
            sealed = FRESH.advance_successor_interval(m, store=store, expected_root=expected_root,
                lineage=lineage['lineage'], budget=budget, artifacts=output, phase=guard.phase, guard=guard,
                record=record, save=save, query_checkpoints=query_checkpoints, finish=finish,
                worker_selection=lineage['worker_selection'],
                output_proofs=WG.collect_proofs)
        # From the version held after loading onwards. Suffix backfill may include older rows.
        wall_measures.save_pose_memo(memo_path, held)    # not in a finally: a failed advance saves nothing
        return sealed


def _leaf_prewarm_fits(*, rss_cap_bytes=None, tree_rss_bytes=None):
    from atlas_shared.machine import resources_gate as RG
    child = 384 << 20  # above the sampled cold compiler peak of 356 MiB
    machine = MONITOR.reading()
    chosen = RG.setting(machine)
    if RG.launch_width(machine, chosen, child) < 2:
        return False
    if rss_cap_bytes is not None:
        cap = rss_cap_bytes
    elif chosen['mode'] == 'manual' and chosen['memory_bytes'] is not None:
        cap = chosen['memory_bytes']
    else:
        cap = None
    if tree_rss_bytes is None:
        rss = MONITOR.process_rss()
        if rss is None:
            return False
        tree_rss = rss[1]
    else:
        tree_rss = tree_rss_bytes
    room = RG.resource_room(available_bytes=machine['available_bytes'], worker_bytes=child,
                            tree_rss_bytes=tree_rss, rss_cap_bytes=cap)
    return room['admit_open'](2)


def _install_compiled_routes(source_identity, *, rss_cap_bytes=None, tree_rss_bytes=None):
    clip = _compiled_clip_route()
    pending = None
    with ExitStack() as stack:
        if (not os.environ.get('ATLAS_J3_COMPILED_CACHE') and os.environ.get('NUMBA_DISABLE_JIT') != '1'
                and _leaf_prewarm_fits(rss_cap_bytes=rss_cap_bytes, tree_rss_bytes=tree_rss_bytes)):
            try:
                from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3
                pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
                pending = pool.submit(J3.ensure_warm_cache, J3.default_cache_root(), source_identity=source_identity)
            except Exception:
                pass  # Optional import or thread unavailable. Use the ordinary serial route.
        if pending is None:
            leaf = _compiled_leaf_jets_route(source_identity=source_identity)
        codec = _compiled_record_codec_route(source_identity=source_identity)
        emitter = _compiled_record_emitter_route(source_identity=source_identity)
        width = _compiled_width_scan_route(source_identity=source_identity)
    # Only cache preparation overlaps. Install hooks and set the heat worker environment after join.
    if pending is not None:
        leaf = _compiled_leaf_jets_route(source_identity=source_identity, pending=pending)
    return dict(compiled_clip=clip, compiled_leaf_jets=leaf, compiled_record_codec=codec,
                compiled_record_emitter=emitter, compiled_width_scan=width,
                compiled_heat_support=_compiled_heat_support_route(source_identity=source_identity))


def _compiled_width_scan_route(*, cache_root=None, enable=True, source_identity=None):
    """Interval producers only: install compiled_width_scan behind width_gate._compiled_scanner_factory."""
    def _clear() -> None:
        cws: Any = sys.modules.get('atlas_tectonics._private.integration.compiled_width_scan')
        if cws is not None:
            cws.uninstall()
        else:
            wg: Any = sys.modules.get('atlas_tectonics._private.integration.width_gate')
            if wg is not None:
                wg._compiled_scanner_factory = None

    configured = os.environ.get('ATLAS_WIDTH_SCAN_CACHE', '').strip()
    if not enable or configured.lower() in ('off', '0', 'disabled') or os.environ.get('NUMBA_DISABLE_JIT') == '1':
        _clear()
        return {'route': 'disabled'}
    try:
        from atlas_tectonics._private.integration import compiled_width_scan

        return compiled_width_scan.install(configured or None, cache_root=cache_root, source_identity=source_identity)
    except Exception as exc:  # noqa: BLE001 - optional producer acceleration
        _clear()
        return {'route': 'unavailable:' + getattr(exc, 'reason_code', type(exc).__name__), 'generation': None}


def _compiled_record_emitter_route(*, cache_root=None, enable=True, source_identity=None):
    from atlas_tectonics._private.codecs import record_views

    configured = os.environ.get('ATLAS_RECORD_EMITTER_CACHE', '').strip()
    if not enable or configured.lower() in ('off', '0', 'disabled') or os.environ.get('NUMBA_DISABLE_JIT') == '1':
        record_views._compiled_memory_emitter = None
        return {'route': 'disabled'}
    try:
        from atlas_tectonics._private.codecs import compiled_record_emitter

        return compiled_record_emitter.install(configured or None, cache_root=cache_root, source_identity=source_identity)
    except Exception as exc:  # noqa: BLE001 - optional producer acceleration
        record_views._compiled_memory_emitter = None
        return {'route': 'unavailable:' + getattr(exc, 'reason_code', type(exc).__name__), 'generation': None}


def _compiled_clip_route():
    """Interval producers only: wall_measures._clip2 then calls the
    compiled kernel for the calls it was proved on. Function-local import: the module is not a pressure-startup module.
    A kernel that cannot load leaves wall_measures._compiled_clip None, and every clip runs today's statements."""
    from atlas_tectonics._exact_runtime import selected
    if selected.library() is None:
        return {'route': 'unavailable: Python exact arithmetic selected'}
    try:
        from atlas_tectonics._private.integration.geometry import compiled_clip as CLIP
        route = CLIP.install()
    except Exception as error:  # the optional compiled route could not load
        route = 'unavailable: %s: %s' % (type(error).__name__, error)
    return {'route': route}


def _compiled_heat_support_route(*, source_identity=None):
    """Heat workers load the compiled B.support plan on their first face. Warm its shared cache
    once here and pass its generation to the workers through the environment they inherit.
    ``ATLAS_HEAT_SUPPORT_CACHE=off`` (or ``0``/``disabled``) or ``NUMBA_DISABLE_JIT=1`` keeps the Python plan."""
    configured = os.environ.get('ATLAS_HEAT_SUPPORT_CACHE', '').strip()
    if configured.lower() in ('off', '0', 'disabled') or os.environ.get('NUMBA_DISABLE_JIT') == '1':
        support = sys.modules.get('atlas_tectonics._private.integration.heat.support_basis_resources')
        if support is not None:
            support.clear_compiled_plan()
        return {'route': 'disabled'}
    try:
        from atlas_tectonics._private import compiled_heat_support
        if not configured:
            cache_dir, key = compiled_heat_support.ensure_warm_cache(source_identity=source_identity)
            os.environ['ATLAS_HEAT_SUPPORT_CACHE'], os.environ['ATLAS_HEAT_SUPPORT_CACHE_KEY'] = cache_dir, key
        return compiled_heat_support.install()
    except Exception as exc:  # noqa: BLE001 - optional acceleration
        if not configured:
            os.environ.pop('ATLAS_HEAT_SUPPORT_CACHE', None)
            os.environ.pop('ATLAS_HEAT_SUPPORT_CACHE_KEY', None)
        return {'route': 'unavailable:' + getattr(exc, 'reason_code', type(exc).__name__), 'generation': None}


def _compiled_leaf_jets_route(*, cache_root=None, enable=True, source_identity=None, pending=None):
    """Interval producers only: moving_interface_moments and moving_face_moments compiled J-3 route.

    On by default using a shared keyed cache under ``compiled_leaf_jets.default_cache_root()``
    (outside pinned/hashed package trees), or an explicit ``ATLAS_J3_COMPILED_CACHE`` generation.
    When ``source_identity`` is provided (e.g. ``identities['producer_identity']``), cache key
    selection avoids reading or hashing kernel ``.py`` files on warm starts. Set
    ``ATLAS_J3_COMPILED_CACHE=off`` (or ``0`` / ``disabled``, or ``enable=False``) to opt out
    without importing Numba. Stores only path-free route and generation identifiers.
    """
    configured = os.environ.get('ATLAS_J3_COMPILED_CACHE')
    if not enable or (configured is not None and configured.strip().lower() in ('off', '0', 'disabled')):
        for mod_name in (
            'atlas_tectonics.integration.geometry.moving_interface_moments',
            'atlas_tectonics.integration.geometry.moving_face_moments',
        ):
            mod = sys.modules.get(mod_name)
            if mod is not None:
                mod._compiled_leaf_factory = None
        return {'route': 'disabled'}
    j3_mod = None
    try:
        from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3
        j3_mod = J3
        if configured:
            route = J3.install()
        else:
            if pending is None:
                root = J3.default_cache_root() if cache_root is None else cache_root
                cache_dir, _ = J3.ensure_warm_cache(root, source_identity=source_identity)
            else:
                cache_dir, _ = pending.result()
            route = J3.install(cache_dir)
        return {'route': route, 'generation': J3.installed_generation()}
    except Exception as error:
        for mod_name in (
            'atlas_tectonics.integration.geometry.moving_interface_moments',
            'atlas_tectonics.integration.geometry.moving_face_moments',
        ):
            mod = sys.modules.get(mod_name)
            if mod is not None:
                mod._compiled_leaf_factory = None
        reason = ('unavailable:' + type(error).__name__) if j3_mod is None else j3_mod.fallback_route_reason(error)
        return {'route': reason, 'generation': None}


def _compiled_record_codec_route(*, cache_root=None, enable=True, source_identity=None):
    """Interval producers only: compiled record codec and pure-JSON builder routes.

    On by default using a shared keyed cache under ``compiled_record_codec.default_cache_root()``
    (outside pinned/hashed package trees), or an explicit ``ATLAS_RECORD_CODEC_CACHE`` directory.
    When ``source_identity`` is provided (e.g. ``identities['producer_identity']``), cache key
    selection avoids reading or hashing kernel ``.py`` files on warm starts. Set
    ``ATLAS_RECORD_CODEC_CACHE=off`` (or ``0`` / ``disabled``, or ``enable=False``) or
    ``NUMBA_DISABLE_JIT=1`` to opt out without importing Numba. Stores only path-free route
    and generation identifiers.
    """
    def _clear_hooks() -> None:
        codec: Any = sys.modules.get('atlas_tectonics._private.codecs.compiled_record_codec')
        if codec is not None:
            codec.uninstall()
            return
        xp: Any = sys.modules.get('atlas_tectonics._private.integration.geometry.exchange_record_patch')
        if xp is not None:
            xp._compiled_pack_bytes = None
        rt: Any = sys.modules.get('atlas_tectonics._private.codecs.record_tables')
        if rt is not None:
            rt._compiled_builder_factory = None

    configured = os.environ.get('ATLAS_RECORD_CODEC_CACHE')
    if (not enable
            or (configured is not None and configured.strip().lower() in ('off', '0', 'disabled'))
            or os.environ.get('NUMBA_DISABLE_JIT') == '1'):
        _clear_hooks()
        return {'route': 'disabled'}
    codec_mod = None
    try:
        from atlas_tectonics._private.codecs import compiled_record_codec as CODEC
        codec_mod = CODEC
        if configured:
            route = CODEC.install()
        else:
            root = CODEC.default_cache_root() if cache_root is None else cache_root
            cache_dir, _ = CODEC.ensure_warm_cache(root, source_identity=source_identity)
            route = CODEC.install(cache_dir)
        return {'route': route, 'generation': CODEC.installed_generation()}
    except Exception as error:  # noqa: BLE001 - optional compiled route fallback recorded cleanly
        _clear_hooks()
        reason = ('unavailable:' + type(error).__name__) if codec_mod is None else codec_mod.fallback_route_reason(error)
        return {'route': reason, 'generation': None}


def final_status(errors, mode, record=None):
    # A sealed file is never an interval result until the reader passed and it was adopted.
    if record is not None and record.get('review_only'):
        return REVIEW_STATUS
    if errors:
        return 'FAILED'
    return STOPPED_STATUS if record is not None and record.get('stop_before_advance') else SEALED_STATUS[mode]


def prior_saves(identities, families, *, sources, mode, open_proofs):
    """The named earlier build whose saves a diagnostic interval run may read, as store arguments, or None.

    Named on the command line only, never taken from the environment or found by a scan: the build's
    recorded execution identity and each family of its saves to read, always together.
    """
    identities, families = (() if given is None else given for given in (identities, families))
    require(all(type(given) in (list, tuple) and all(type(value) is str for value in given)
                for given in (identities, families))
            and all(value in ('query', 'enclosure') for value in families),
            'an earlier build is named by its execution identities and the families query and enclosure')
    if not identities and not families:
        return None
    identities, families = list(identities), sorted(set(families))
    require(bool(identities) and bool(families),
            '--prior-execution-identity and --prior-legacy-family are given together')
    require(mode == 'interval' and not open_proofs and diagnostic_tree(sources),
            'saves of an earlier build are read by a diagnostic interval run only, never in proof mode')
    for value in identities:
        require_sha256(value, FreshRefused, '--prior-execution-identity is a SHA-256')
    return {'prior_execution_identities': identities, 'prior_legacy_families': families}


def _require_heat_pool_route(enabled, *, number, stop_before_advance):
    require(type(enabled) is bool, 'require-heat-pool flag must be boolean')
    if enabled:
        require(number == 1 and not stop_before_advance,
                '--require-heat-pool needs a first interval that is not the smoke')


@protect_profile
def command(profile, python, *, mode, stop_before_advance=False, start_gate=None,
            interval=None, parent_adopted_sha256=None,
            open_proofs=False, run_profile=frozenset(), require_heat_pool=False,
            diagnostic_captures=False, _sources=None, resume_measurements=None,
            prior_execution_identities=(), prior_legacy_families=()):
    """Inspectable guarded command only; never launches or reads a store. ``start_gate`` goes last."""
    number = interval_number(mode, interval)
    sources = FreshSources(profile) if _sources is None else _sources
    _require_heat_pool_route(require_heat_pool, number=number, stop_before_advance=stop_before_advance)
    if require_heat_pool:
        require(diagnostic_tree(sources), '--require-heat-pool needs a diagnostic first interval')
    if diagnostic_captures:
        require(diagnostic_tree(sources), '--diagnostic-captures is for diagnostic trees only')
    earlier_saves = prior_saves(prior_execution_identities, prior_legacy_families, sources=sources, mode=mode,
                                open_proofs=open_proofs)
    row = profile.record()
    output = mode_output(row, mode, interval)
    RUN.ordinary(output.parent, directory=True)
    guard = sources.path(row['modules']['private_heat_continuation_guard_r3'])
    python = str(RUN.ordinary(python))
    options = bytecode_options(protect_sources=True)
    return [python, *options, str(guard), '--launch', '--output', str(output/'run.json'), '--',
            python, *options, '-s', '-P', str(Path(__file__).resolve()),
            '--workload',
            '--profile', str(profile.path), '--profile-sha256', profile.sha256, *profile.save_root_words(), '--mode', mode,
            *profiling.profile_words(run_profile),
            *(['--stop-before-advance'] if stop_before_advance else []),
            *(['--require-heat-pool'] if require_heat_pool else []),
            *(['--interval', str(number), '--parent-adopted-sha256', parent_adopted_sha256] if number >= 2 else []),
            *(['--open-proofs'] if open_proofs else []),
            *(['--resume-measurements', str(resume_measurements)] if resume_measurements is not None else []),
            *(['--diagnostic-captures'] if diagnostic_captures else []),
            *(word for value in (earlier_saves or {}).get('prior_execution_identities', ())
              for word in ('--prior-execution-identity', value)),
            *(word for value in (earlier_saves or {}).get('prior_legacy_families', ())
              for word in ('--prior-legacy-family', value)),
            *([SG.ARGUMENT, SG.encode(start_gate)] if start_gate is not None else [])]


def _error(error):
    origin = first_raised(error)
    selected = None
    trace = origin.__traceback__
    while trace is not None:
        code = trace.tb_frame.f_code
        if 'atlas_tectonics' in code.co_filename.replace('\\', '/'):
            selected = {'file': code.co_filename, 'function': code.co_name, 'line': trace.tb_lineno}
        trace = trace.tb_next
    return {'type': type(error).__name__, 'message': str(error),
            'first_raised': {'type': type(origin).__name__, 'message': str(origin)},
            'innermost_selected_frame': selected,
            **({'failure_details': error.failure_details} if getattr(error, 'failure_details', None) is not None else {})}


def _heat_faces(folder, sources):
    """U-2 (designs/step5-save-as-it-goes-r1.md s3): the heat pool of this process saves its faces in ``folder`` and a
    later run of the same call takes them. Diagnostic trees only: a proof or real run has no such
    manifest. Returns the folder, or None (the variable is then unset, whatever was given)."""
    variable = 'ATLAS_HEAT_FACES_DIR'
    os.environ.pop(variable, None)
    if not diagnostic_tree(sources):
        return None
    os.environ[variable] = str(folder)
    return folder


@protect_profile
def _workload(profile, *, mode, stop_before_advance=False, start_gate=None,
              interval=None, parent_adopted_sha256=None,
              open_proofs=False, run_profile=frozenset(), require_heat_pool=False,
              diagnostic_captures=False, resume_measurements=None,
              prior_execution_identities=(), prior_legacy_families=()):
    if open_proofs:    # proof mode, on before anything is opened, never off
        from atlas_tectonics._private.codecs import compact_contracts
        compact_contracts.open_proofs = True
    number = interval_number(mode, interval)
    sources = FreshSources(profile)
    _require_heat_pool_route(require_heat_pool, number=number, stop_before_advance=stop_before_advance)
    if diagnostic_captures:
        require(diagnostic_tree(sources), '--diagnostic-captures is for diagnostic trees only')
    earlier_saves = prior_saves(prior_execution_identities, prior_legacy_families, sources=sources, mode=mode,
                                open_proofs=open_proofs)
    row = profile.record()
    output = mode_output(row, mode, interval)/'run.json'
    home = Path(row['output_directory']).parent
    if profiling.stacks_enabled(run_profile):
        profiling.start_stacks(home/'profile-stacks', mode)
    _heat_faces(home/'completed-heat', sources)
    record: dict = {'schema': RESULT_SCHEMA, 'status': 'STARTED', 'pid': os.getpid(), 'mode': mode,
                    'profile_sha256': profile.sha256, 'errors': [], 'production_acceptance': False,
                    'stop_before_advance': stop_before_advance,
                    'open_proofs': open_proofs, 'run_mode': 'debug' if run_profile else 'release',
                    **({'profile_tree': 'profile-tree.raw'} if 'tree' in run_profile else {})}
    guard = budget = None
    # The supervisor has already claimed sidecars. Receipt creation is exclusive.
    with output.open('x', encoding='utf8') as stream:
        json.dump(record, stream)
    G = sources.module('private_heat_continuation_guard_r3')
    query_stages = QueryStages(record)

    def save(durable=False):
        query_stages.observe()
        G._write(output, record, durable=durable)
    try:
        guard = G.ContinuationGuard(output, record, save, **SG.child_limits(start_gate))
        record_stages = 'stages' in run_profile
        with RUN.mesh_save_capture(record), profiling.collect(guard, output.parent, enabled=record_stages, record=record,
                            samples_path=output.with_suffix('.check3-samples.jsonl'), measured_scope='run_fresh_interval',
                            metadata={'profile_sha256': profile.sha256, 'mode': mode}):
            budget = run_fresh_interval(profile, sources=sources, guard=guard, record=record, save=save, mode=mode,
                                        stop_before_advance=stop_before_advance,
                                        start_gate=start_gate, query_stages=query_stages,
                                        interval=interval, parent_adopted_sha256=parent_adopted_sha256,
                                        require_heat_pool=require_heat_pool,
                                        diagnostic_captures=diagnostic_captures, resume_measurements=resume_measurements,
                                        earlier_saves=earlier_saves)
        record['status'] = 'VERIFYING_FINALISATION'
    except BaseException as error:  # noqa: BLE001 - every failure, guard aborts included, is recorded in run.json
        RUN._record_workload_failure(record, error, guard, save, format_error=_error)
    finally:
        RUN._settle_workload_resources(record, budget, guard)
        RUN._close_workload_guard(record, guard, format_error=_error)
        query_stages.finish()
        record['status'] = final_status(record['errors'], mode, record)
        save(durable=True)
    return 0 if not record['errors'] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--profile-sha256', required=True)
    parser.add_argument('--save-root', help='#126: where a shared or moved save now is')
    parser.add_argument('--mode', choices=MODES, required=True)
    parser.add_argument('--run-profile', default='off')
    parser.add_argument('--profile-tool', type=Path, help='with --run-profile tree: the sampling profiler executable')
    parser.add_argument('--stop-before-advance', action='store_true', help='run B only: the smoke, never interval 1')
    parser.add_argument('--require-heat-pool', action='store_true',
                        help='defer a matched ordinary interval if fewer than two heat workers are configured')
    parser.add_argument('--resume-measurements', type=Path,
                        help='diagnostic root only: released measurement source selected by the chain')
    parser.add_argument('--interval', type=int, help='run B only, item 21: the interval N >= 2 to seal')
    parser.add_argument('--parent-adopted-sha256', help='with --interval N >= 2: the adopted(N-1) file SHA-256')
    parser.add_argument('--open-proofs', action='store_true',
                        help='proof mode: the open of an adopted head proves what it loads (decision 542)')
    parser.add_argument('--prior-execution-identity', action='append',
                        help='diagnostic interval runs only, with --prior-legacy-family: the recorded execution '
                             'identity of a named earlier build whose saves may be read')
    parser.add_argument('--prior-legacy-family', action='append', choices=('query', 'enclosure'),
                        help='with --prior-execution-identity: a family of the saves of that build to read')
    parser.add_argument('--diagnostic-captures', action='store_true',
                        help='diagnostic trees only: write optional diagnostic captures')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--launch', action='store_true')
    action.add_argument('--workload', action='store_true')
    parser.add_argument(SG.ARGUMENT, dest='start_gate', help='the launcher\'s start gate decision (--workload)')
    SG.add_arguments(parser)
    args = parser.parse_args(argv)
    run_profile = profiling.profile_selection(args.run_profile)
    if not args.workload:
        profiling.profile_tool(run_profile, args.profile_tool)
    gate_args = args.booking_bytes is not None or args.booking_basis is not None
    SG.require(not (gate_args and args.workload), 'the start gate is decided by whoever launches, not the child')
    number = interval_number(args.mode, args.interval)
    parent_adopted_sha256 = parent_pin(number, args.parent_adopted_sha256)
    # Decided before anything is read or made; a launch always needs one, a printed command only if asked.
    gate = (SG.decide(SG.stage_key(args.mode, number),
                      booking=(args.booking_bytes, args.booking_basis) if gate_args else None)
            if args.launch or gate_args else None)
    profile = FreshProfile.read(args.profile, args.profile_sha256, args.save_root)
    with admitted((profile.record()['store_directory'],)):
        if args.workload:
            return _workload(profile, mode=args.mode, stop_before_advance=args.stop_before_advance,
                             start_gate=args.start_gate, interval=args.interval,
                             parent_adopted_sha256=parent_adopted_sha256,
                             open_proofs=args.open_proofs,
                             run_profile=run_profile, require_heat_pool=args.require_heat_pool,
                             diagnostic_captures=args.diagnostic_captures, resume_measurements=args.resume_measurements,
                       prior_execution_identities=args.prior_execution_identity,
                       prior_legacy_families=args.prior_legacy_family)
        argv = command(profile, sys.executable, mode=args.mode,
                       stop_before_advance=args.stop_before_advance, start_gate=gate, interval=args.interval,
                       parent_adopted_sha256=parent_adopted_sha256,
                       open_proofs=args.open_proofs,
                       run_profile=run_profile, require_heat_pool=args.require_heat_pool,
                       diagnostic_captures=args.diagnostic_captures, resume_measurements=args.resume_measurements,
                       prior_execution_identities=args.prior_execution_identity,
                       prior_legacy_families=args.prior_legacy_family)
        output = mode_output(profile.record(), args.mode, args.interval)
        argv = profiling.profile_command(run_profile, argv, raw_path=output/'profile-tree.raw',
                                         executable=args.profile_tool)
        print(json.dumps({'status': 'SOURCE_BOUND_COMMAND_ONLY_NOT_ADMISSION', 'command': argv,
                          'production_acceptance': False}), flush=True)
        if not args.launch:
            return 0
        SG.admit(gate, MONITOR.free_memory())
        output.mkdir(exist_ok=False)
        return subprocess.call(argv, env=RUN.launch_environment(), cwd=output)


if __name__ == '__main__':
    raise SystemExit(main())
