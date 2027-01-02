"""Guarded, source-selected restart orchestration; no default production profile.

A reviewed enclosing launcher must pin the profile AND this source. A supplied
hash identifies bytes, not review authority. The profile names the final composed
package/helpers and a separately reviewed runtime-compatibility policy. This
module never writes that policy, accepts JSON PASS as admission, imports an old
runtime, funds initial material or resets state. No production run is implied by
the focused fixture tests.

The named driver must export advance_prepared_interval with keyword arguments
case, workflow, base, execution, guard, record, save, artifacts, query_checkpoints. Its return value
is deliberately ignored: exact structural one-successor checks on the live
workflow and the persisted store metadata establish that one interval was
persisted. By owner decision the runner no longer cold-reopens the
successor in this process; the mandatory independent fresh-process reader
(reopen_prepared_restart.py) performs that cold reopen. The published migrated
root is still cold-reopened here before any advance. The retained H
probe_heat_original_continue_r9.py nested second() is the implementation seam;
its old ordinary-root _validate_continuation is NOT a migrated-root validator.
case['state'] is the authenticated frozen initial workload (initial_workload.py)
and must reproduce the authenticated first-interval duration before the driver.

CLI inspection reads small source/configuration files only. --launch is explicit
and uses the unchanged external Windows-job guard. No profile is shipped here:
composition, compatibility review and compact reader integration remain owners'
work. A completed workload is still PENDING_INDEPENDENT_REOPEN, never accepted;
--stop-before-advance ends at STOPPED_BEFORE_ADVANCE_ROOT_PUBLISHED, never PASS.
"""
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import asdict, dataclass
from hashlib import sha256
import argparse
import gc
import importlib
import inspect
import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Callable, cast
import sys


if __name__ == '__main__' and Path(__file__).resolve().parent.parts[-3:] == ('atlas_tectonics', '_private', 'integration'):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    __package__ = 'atlas_tectonics._private.integration'


from atlas_shared.errors import AtlasError
from atlas_shared.execution import profiling
from atlas_shared.execution.run_settings import settings_differences, settings_receipt  # noqa: F401  readers call RUN.settings_differences
from atlas_shared.execution.save_points import SavePointRefused, plain_path
from atlas_tectonics._private.integration import start_gate as SG
from atlas_tectonics._private.integration import route2_gate as RG
from atlas_tectonics.integration.parallel.worker_bootstrap import bytecode_options
from atlas_tectonics.integration.resources import canonical_json, require_sha256
from atlas_shared.machine import resources_monitor as MONITOR

PROFILE_SCHEMA = 'atlas.prepared-restart-launch.v3'
RESULT_SCHEMA = 'atlas.prepared-restart-result.v1'
PASS_STATUS = 'PASS_ONE_INTERVAL_PENDING_INDEPENDENT_REOPEN'
STOPPED_STATUS = 'STOPPED_BEFORE_ADVANCE_ROOT_PUBLISHED'
DIAGNOSTIC = 'DIAGNOSTIC_UNCERTIFIED_NO_QUALIFICATION'
MAX_CONFIG = 8 << 20
# Seed and thread settings are fixed at interpreter start; workers inherit them.
LAUNCH_ENV = RG.ENVIRONMENT
REQUIRED_MODULES = ('native_transfer', 'spatial_transfer', 'geometry_transfer',
    'workflow_transfer', 'historical_admission', 'runtime_compatibility',
    'materialise_endpoint', 'plan_preparation', 'private_heat_continuation_guard_r3',
    'windows_workload_job', 'private_heat_resource_diagnostics_r1', 'initial_workload',
    'funding_transfer', 'continuation_transfer', 'compact_store', 'mesh_tables',
    'spatial_indexed_patch', 'spatial_workflow_patch', 'partition_tables', 'partition_store',
    'partition_workflow_patch', 'partition_native_patch', 'partition_routing_patch',
    'partition_routing_transform', 'pressure_indexed_patch', 'heat_payload_indexed_patch',
    'private_heat_indexed_runtime', 'private_heat_restored_binding_ram_context_r1',
    'private_heat_restored_binding_ram_recovery_r1',
    'private_heat_gmp_resources_r1', 'private_heat_functionals_parallel_r1',
    'private_heat_issuer_resources_r1', 'private_heat_original_coverage_r3',
    'heat_interval_r9_spec', 'private_heat_joined_consumer_r6',
    'private_heat_original_joined_r6', 'private_heat_original_continuation_r1',
    'private_heat_geometry_observer_r1', 'i04_differential_modes')
QUERY_LIMIT_FIELDS = frozenset(('max_entries', 'max_store_bytes'))
# Fresh runs and prepared restarts use this table for profile admission and store construction.
QUERY_STORE_FLAG = 'completed_query_store'
QUERY_STORES = {'columnar': {'storage': 'columnar', 'batch_entries': 128, 'batch_seconds': 10},
                'files': {'storage': 'files'}}
STORE_STATISTICS = ('unique_chunks', 'encoded_payload_bytes', 'snapshots', 'database_bytes')
SAME_PROCESS_REOPEN_DROPPED = ('dropped by owner decision; '
                               'the mandatory independent fresh-process reader performs the cold reopen')
# Each name is one refusal in _successor_checks, in order; run.json lists them.
SUCCESSOR_CHECKS = ('live_head_identity', 'live_head_advanced_exactly_one_interval',
    'live_root_workflow_and_funding_unchanged', 'successor_head_persisted',
    'persisted_head_equals_live_head', 'persisted_successor_links_parent', 'persisted_parent_unchanged',
    'persisted_root_unchanged', 'clock_advanced_and_persisted', 'no_further_successor',
    'store_unchanged_during_checks')
class RestartRefused(ValueError, AtlasError):
    pass


def require(condition, message):
    if not condition:
        raise RestartRefused(message)


def _sha(value):
    return require_sha256(value, RestartRefused, 'exact lowercase SHA-256 required')


def ordinary(path, *, directory=False):
    try:
        plain_path(path, directory=True if directory else None)
    except SavePointRefused as error:
        raise RestartRefused(str(error)) from error
    # Keep ordinary resolved spelling (no Windows extended-length prefix) for literal path comparisons.
    return Path(path).resolve(strict=True)


def file_hash(path, check=lambda: None):
    path = ordinary(path)
    result = sha256()
    with path.open('rb') as stream:
        while block := stream.read(1 << 20):
            check()
            result.update(block)
    return result.hexdigest()


def _json(raw):
    return json.loads(raw,
        parse_constant=lambda _: (_ for _ in ()).throw(RestartRefused('nonfinite JSON')))


def pinned_json(path, pin, limit=MAX_CONFIG, *, verify_pin=True):
    """Bounded JSON read; external profile callers pass already-ordinary paths with verify_pin=True."""
    with Path(path).open('rb') as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, 'pinned JSON exceeds byte limit')
    if verify_pin:
        require(sha256(raw).hexdigest() == pin, 'pinned JSON SHA-256 mismatch')
    return _json(raw)


def launch_environment():
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith('PYTHON')}
    environment.update(LAUNCH_ENV, MKL_NUM_THREADS='1')
    return environment


def historical_import_path(workspace, entry, *, historical_inputs):
    inputs = verified_historical_inputs(historical_inputs)
    return inputs.historical_import_path(entry)


def final_status(errors, *, stop_before_advance):
    # A stopped staged run is never an interval result, whatever else passed.
    return 'FAILED' if errors else (STOPPED_STATUS if stop_before_advance else PASS_STATUS)


COMPACT_MODULES = ('compact_restart_store', 'compact_restart_patch', 'reopen_prepared_restart',
    'content_cache', 'compact_contracts', 'interval_catalog', 'interval_store_set', 'segment_store',
    'record_tables', 'record_views', 'spatial_records_patch', 'partition_v2',
    'heat_ledger_tables', 'heat_ledger_issuer_patch', 'private_heat_snapshot_store_r4',
    'historical_compact_heat', 'bounded_preseal')
COMPACT_STORE_LIMITS = dict(chunk_bytes=65536, max_array_bytes=512 << 20,
    max_store_bytes=4 << 30, decoded_cache_bytes=0, max_manifest_bytes=1 << 20,
    max_chunks=100000, staging_memory_bytes=256 << 10, max_staging_bytes=1 << 30,
    verified_cache_entries=2048, insert_batch_bytes=256 << 10,
    sqlite_cache_bytes=2 << 20, codec_workspace_bytes=8 << 20)
COMPACT_COMPRESSION = dict(codec='zstd', level=1, shuffle='byte', palette=True,
                           categorical='auto', use_dict=False)


def compact_profile(row):
    return row.get('storage_format') == 'interval-catalog-v1'


def new_retained_scope(budget):
    # The runner advances the live interval, so its scope carries the named
    # live-producer child (decision D2-A): in-memory producer
    # records are booked there, and the 256 MiB aggregate keeps meaning views
    # and caches. The independent reader creates its own cold scope without it.
    # A child cap above its run budget would be meaningless (the parent always
    # governs), so a smaller test budget gets a child no larger than itself.
    from atlas_tectonics._private.codecs.content_cache import LIVE_PRODUCER_BYTES, create_retained_scope
    return create_retained_scope(budget, process_epoch='prepared-restart-'+str(os.getpid()),
                                 live_producer_bytes=min(LIVE_PRODUCER_BYTES, budget.max_bytes))


@contextmanager
def retained_run(budget, record):
    """One 256 MiB child for the full run; live owners cannot be credited early."""
    from atlas_tectonics._private.integration import reopen_prepared_restart as reader
    scope = new_retained_scope(budget)
    try:
        yield scope
    finally:
        active_error = sys.exception()
        record['compact_retained_before_close'] = reader.retained_accounting(scope)
        try:
            scope.close()
            record['compact_retained_after_close'] = reader.retained_accounting(scope)
        except BaseException as release_error:
            if active_error is None:
                raise
            active_error.add_note('Retained scope finalisation also failed: '+repr(release_error))


HISTORICAL_INPUTS_SHA256 = '019944bf42007397c3cacb8756ea2e62862afa5170c79e28601d7a914cd86d22'


def _historical_inputs_api():
    from atlas_tectonics._private.integration import historical_input_contract
    return historical_input_contract


def load_historical_inputs(workspace, binding, save_root=None):
    api = _historical_inputs_api()
    try:
        return api.load(workspace, binding, save_root)
    except api.HistoricalInputsRefused as error:
        raise RestartRefused(str(error)) from error


def verified_historical_inputs(value):
    api = _historical_inputs_api()
    try:
        return api.verified(value)
    except api.HistoricalInputsRefused as error:
        raise RestartRefused(str(error)) from error


@dataclass(frozen=True)
class RestartProfile:
    path: Path
    sha256: str
    # Retain bytes, not a mutable dictionary that could silently change pins.
    _record: bytes

    @classmethod
    def read(cls, path, pin):
        path = ordinary(path)
        row = pinned_json(path, pin)
        fields = {'schema', 'workspace', 'completed_query_store', 'qualification_status', 'native_root', 'import_roots',
            'modules', 'preparation', 'compatibility_policy', 'evidence_root',
            'historical_root', 'historical_source_root', 'advance_driver', 'output_directory',
            'store_limits', 'compression', 'completed_query_directory', 'completed_query_limits', 'historical_inputs'}
        require(type(row) is dict and set(row) in (
                    fields, fields | {'storage_format'},
                    fields | {'diagnostic_captures'},
                    fields | {'storage_format', 'diagnostic_captures'}) and row['schema'] == PROFILE_SCHEMA,
                'closed reviewed restart profile required; an older profile is moved with '
                'tools/runs/migrate_run_profile.py')
        if 'diagnostic_captures' in row:
            require(type(row['diagnostic_captures']) is bool, 'diagnostic_captures must be true or false')
        require(row.get('storage_format', 'native-v1') in ('native-v1', 'interval-catalog-v1'),
                'reviewed storage format required')
        required = set(REQUIRED_MODULES) | (set(COMPACT_MODULES) if compact_profile(row) else set())
        require(type(row['modules']) is dict and set(row['modules']) in (required, required | {'dev_stage_timing'}),
                'complete explicit helper module bindings required')
        require(row['completed_query_store'] in QUERY_STORES,
                'the profile must declare its completed-query store: columnar or files')
        require(type(row['qualification_status']) is str and row['qualification_status'],
                'the profile must declare its qualification status')
        for field in ('preparation', 'compatibility_policy', 'historical_inputs'):
            _sha(row[field]['sha256'])
        driver = row['advance_driver']
        _sha(driver['sha256'])
        historical = row['historical_root']
        require(type(historical) is str and historical and '\\' not in historical and ':' not in historical and
                not Path(historical).is_absolute() and '..' not in Path(historical).parts,
                'explicit contained historical root required')
        quota = row['completed_query_limits']
        require(type(quota) is dict and set(quota) == QUERY_LIMIT_FIELDS and
                all(type(value) is int and value > 0 for value in quota.values()),
                'explicit positive completed-query entry and byte limits required')
        return cls(path, pin, canonical_json(row))

    def record(self):
        return _json(self._record)


class RestartSources:
    """What the reviewed profile names: workspace paths, helper module names, the declared query store.

    Helpers are found by plain import; native_root and import_roots go on sys.path once.
    """
    __slots__ = ('profile', 'workspace', 'native_root', 'import_roots', 'historical_inputs', '_sealed')

    def __init__(self, profile):
        self.profile = profile
        row = profile.record()
        self.workspace = ordinary(row['workspace'], directory=True)
        self.native_root = self.path(row['native_root'], directory=True)
        self.import_roots = tuple(self.path(p, directory=True) for p in row['import_roots'])
        self.historical_inputs = load_historical_inputs(self.workspace, row['historical_inputs'],
                                                        getattr(profile, 'save_root', None))
        for root in (self.native_root, *self.import_roots):
            if str(root) not in sys.path:
                sys.path.insert(0, str(root))
        self.check_paths()
        self._sealed = True

    def path(self, name, *, directory=False):
        path = ordinary(self.workspace/name, directory=directory)
        return path

    def query_store(self):
        """The completed-query store the reviewed profile declares."""
        return self.profile.record()[QUERY_STORE_FLAG]

    def check_paths(self):
        """Pass the profile's loaded historical inputs to verified_historical_inputs.

        This call does not inspect sys.path. The diagnostic pilot declares only its native package root.
        """
        verified_historical_inputs(self.historical_inputs)

    def module(self, name):
        row = self.profile.record()
        expected = (row['advance_driver']['path'] if name == row['advance_driver']['module']
                    else row['modules'][name])
        path = self.path(expected)
        if path.is_relative_to(self.native_root):
            name = '.'.join(path.relative_to(self.native_root).with_suffix('').parts)
        module = importlib.import_module(name)
        return module


def interpreter_gate():
    """Seed and hook state the native automatic selector reads at decision time.

    Neither can be repaired after the interpreter starts. An unseeded or
    instrumented launch would otherwise run serial geometry for hours.
    """
    import tracemalloc
    monitoring = sys.monitoring
    tools = {str(i): monitoring.get_tool(i) for i in range(6) if monitoring.get_tool(i) is not None}
    seed = dict(PYTHONHASHSEED=os.environ.get('PYTHONHASHSEED'), hash_randomization=sys.flags.hash_randomization)
    hooks = dict(trace=sys.gettrace() is not None, profile=sys.getprofile() is not None,
                 monitoring_tools=tools, tracemalloc=tracemalloc.is_tracing())
    return dict(interpreter_seed=seed, instrumentation_at_start=hooks,
                launch_environment={name: os.environ.get(name) for name in sorted(LAUNCH_ENV)},
                run_settings=settings_receipt())


def _guard_boundary(sources, guard, budget, *, limits):
    G = sources.module('private_heat_continuation_guard_r3')
    J = sources.module('windows_workload_job')
    context = _json(os.environ[G.ENV])
    require(context['nonce'] == guard.nonce and context['output'] == str(guard.output) and
            J.verify_current_membership(context['job_name']) == guard.identity and
            guard._sync()['status'] == 'RUNNING', 'current external guardian membership differs')
    guard.check(force=True)


def _check_historical_root(sources, H, row):
    """Historical evidence remains at the explicitly bound current-workspace original."""
    inputs = verified_historical_inputs(sources.historical_inputs)
    root = sources.path(row['historical_root'], directory=True)
    require(root == sources.path(inputs.historical_relative, directory=True)
            and H.historical_root(root, historical_inputs=inputs) == root
            and sources.path(row['historical_source_root'], directory=True) == root/inputs.historical_native_relative,
            'historical evidence root differs from the workspace-anchored original candidate')
    return root


def _compatibility(sources, row):
    return dict(policy_path=sources.path(row['compatibility_policy']['path']),
        policy_sha256=row['compatibility_policy']['sha256'],
        evidence_root=sources.path(row['evidence_root'], directory=True),
        historical_source_root=sources.path(row['historical_source_root'], directory=True))


def _copy_bound_file(source, expected, destination, *, budget, check, verify_pin=False):
    """Exclusive fsynced copy; verify_pin=True stream-hashes external inputs against expected."""
    from atlas_tectonics._private.integration import native_transfer as N
    source = ordinary(source)
    destination = Path(destination).absolute()
    ordinary(destination.parent, directory=True)
    allocation = N._Allocation(budget, (1 << 20)+8192, category='restart-checkpoint-copy')
    digest = sha256() if verify_pin else None
    with source.open('rb') as original:
        target = destination.open('xb')
        try:
            with target:
                while block := original.read(1 << 20):
                    check()
                    if digest is not None:
                        digest.update(block)
                    target.write(block)
                target.flush()
                os.fsync(target.fileno())
            if digest is not None:
                require(digest.hexdigest() == expected, 'copied file SHA-256 mismatch')
        except BaseException:
            with suppress(OSError):
                destination.unlink(missing_ok=True)
            raise
    _ = allocation
    return source, expected


def _copy_original(admission, destination, *, budget, check):
    from atlas_tectonics._private.integration import workflow_transfer as W
    scratch = W._decode_allocation(budget, admission._binding)
    binding = admission.binding()
    result = _copy_bound_file(binding['original_database_path'], binding['database_sha256'],
                              destination, budget=budget, check=check, verify_pin=True)
    _ = scratch
    return result


def _census(directory):
    """Completed-query files by kind; committed entries end in .query."""
    result = dict(query_files=0, query_bytes=0, partial_files=0, partial_bytes=0,
                  other_files=0, other_bytes=0)
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name == 'owner.lock':
                continue
            kind = ('query' if entry.name.endswith('.query') else
                    'partial' if '.partial-' in entry.name else 'other')
            result[kind+'_files'] += 1
            result[kind+'_bytes'] += entry.stat(follow_symlinks=False).st_size
    return result


def _tree(directory):
    files = size = 0
    pending = [directory]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path)
                else:
                    files += 1
                    size += entry.stat(follow_symlinks=False).st_size
    return dict(files=files, bytes=size)


def storage_point(record, label, *, checkpoint, query_directory=None, output=None, store=None):
    """Stat-only persistent storage census; SQLite is read only via ArrayStore."""
    path = Path(checkpoint)
    compact = store is not None and getattr(store, 'scope', None) is not None
    if path.exists():
        path = ordinary(path)
    else:
        require(compact and path == store.catalog_path, 'checkpoint is missing')
    row = dict(label=label, checkpoint=str(path), checkpoint_bytes=path.stat().st_size if path.exists() else 0,
        sidecars=[s for s in ('-wal', '-journal', '-shm') if Path(str(path)+s).exists()])
    if query_directory is not None:
        row['completed_query_directory'] = _census(ordinary(query_directory, directory=True))
    if output is not None:
        row['output_tree'] = _tree(ordinary(output, directory=True))
    if store is not None:
        statistics = store.statistics()
        row['store'] = statistics if compact else {key: statistics[key] for key in STORE_STATISTICS}
    record.setdefault('storage', []).append(row)
    return row


@contextmanager
def publish_and_reopen(store, base, *, budget, check, phase, prepare_next=False,
                       producer_identity=None, runtime_identity=None, query_quota_bytes=None):
    """Real publication + cold reopen, reusable by the explicitly synthetic test.

    Both called issuers reject dicts and preserve original immutable history.
    The enclosing public runner supplies the authenticated, current live base.
    """
    from atlas_tectonics._private.integration import workflow_transfer as W
    from atlas_tectonics.integration.coupling.regional_workflow import CollarWorkflow
    compact = W.is_compact_restart_store(store)
    phase('publish-migrated-root')
    check()
    with W.publish_migrated_root(store, base, budget=budget) as published:
        before = published.inspect()
        workflow_id = published.workflow_id
    if compact:
        store.seal_and_promote(before['head'])
        if prepare_next:
            store.start_next_interval(producer_identity=producer_identity, runtime_identity=runtime_identity,
                                      query_quota_bytes=query_quota_bytes)
    phase('cold-reopen-migrated-root')
    token = store.change_token()
    with CollarWorkflow.open_migrated(store, workflow_id, base, budget=budget) as workflow:
        require(type(workflow) is CollarWorkflow and workflow.inspect() == before and
                store.change_token() == token, 'migration root cold reopen changed state or wrote to store')
        check()
        yield workflow


def _published_root(workflow, store, base, case, execution, budget):
    """Root identity a fresh reader must reproduce; recorded in both run modes."""
    from atlas_tectonics._private.integration import workflow_transfer as W
    root_bytes = workflow._root
    scratch = W._decode_allocation(budget, root_bytes)
    root = json.loads(root_bytes)
    require(store.metadata(root['key']) == root, 'published root differs from its reopened metadata')
    collar = case['collar']
    workflow_id = root['workflow_id']
    if len(root_bytes) > W.MAX_METADATA_BYTES:
        raise W.WorkflowTransferRefused('bounded migration metadata exceeds 8 MiB')
    result = dict(workflow_id=workflow_id, root_key=root['key'], root_metadata_sha256=sha256(root_bytes).hexdigest(),
        sequence=root['sequence'], inspect=workflow.inspect(), producer_pid=os.getpid(),
        store_limits=asdict(store.limits), store_compression=asdict(store.compression),
        execution_provenance=execution.provenance,
        preparation_ids=dict(owner=case['owner'].owner_id, spatial_owner=base._spatial.owner.owner_id,
            native=collar._native.plan_id, collar=collar.plan_id, map=collar._map.volume_map_id,
            funding=base._spatial.funding.funding_id))
    _ = scratch
    return result


def _successor_checks(workflow, *, store, before, parent, root_bytes, budget):
    """Cheap structural proof that exactly one valid successor was persisted.

    Owner decision: the successor is no longer cold-reopened in this
    process; the mandatory independent fresh-process reader performs that cold
    reopen. Only the live workflow and small store metadata are read here (the
    new head, its parent, the root and the absent next key); no array or payload.
    inspect() on the live workflow is cheap when the driver's own publication
    adopted the store token it produced inside its writer transaction (R2
    option A, publication_token_transform); if any other write intervened the
    token stays unset and the native _refresh re-validates the persisted chain
    and restores its head (slower, never weaker). The successor is not
    re-validated per scalar before the seal: bounded_preseal runs the bounded
    pre-seal checks and the fresh reader re-derives every record on the sealed
    file. ``store`` is the workflow's store captured before the driver. A
    textual success, an unpersisted or foreign head, a changed parent, root,
    workflow, store or funding, a stalled clock or a second successor is refused.
    Returns the live inspect() record, the producer's advanced endpoint.
    """
    from atlas_tectonics._private.integration import workflow_transfer as W
    checks = iter(SUCCESSOR_CHECKS)

    def refuse(name, condition):
        require(name == next(checks), 'successor check order changed')
        require(condition, 'driver did not persist exactly one valid successor: '+name)

    require(workflow._store is store, 'driver did not persist exactly one valid successor: workflow store replaced')
    token = store.change_token()
    after = workflow.inspect()
    head = workflow._head
    try:
        refuse('live_head_identity', type(after) is dict and type(head) is dict and
               type(after.get('head')) is str and head.get('key') == after['head'])
        refuse('live_head_advanced_exactly_one_interval',
               after['intervals'] == before['intervals']+1 and after['head'] != before['head'])
        refuse('live_root_workflow_and_funding_unchanged', workflow._root == root_bytes and
               after['workflow_id'] == before['workflow_id'] and after['funding_id'] == before['funding_id'])
        stored = store.metadata(after['head'])
        refuse('successor_head_persisted', stored is not None)
        refuse('persisted_head_equals_live_head', stored == head)
        refuse('persisted_successor_links_parent', stored['kind'] == 'successor' and
               stored['key'] == W.workflow_key('successor', before['head']) and
               stored['sequence'] == after['intervals'] and stored['workflow_id'] == after['workflow_id'] and
               stored['parent_key'] == before['head'] and stored['parent_digest'] == W.digest(parent) and
               stored['funding_id'] == before['funding_id'])
        refuse('persisted_parent_unchanged', store.metadata(before['head']) == parent)
        scratch = W._decode_allocation(budget, root_bytes)
        root = json.loads(root_bytes)
        refuse('persisted_root_unchanged', store.metadata(root['key']) == root)
        del scratch, root
        refuse('clock_advanced_and_persisted', after['time_s'] > before['time_s'] and
               stored['state']['fields']['time_s'] == after['time_s'])
        refuse('no_further_successor', store.metadata(W.workflow_key('successor', after['head'])) is None)
        refuse('store_unchanged_during_checks', store.change_token() == token)
    except (KeyError, TypeError) as error:
        raise RestartRefused('driver did not persist exactly one valid successor: '
                             'successor metadata incomplete: '+repr(error)) from error
    require(next(checks, None) is None, 'successor check order changed')
    return after


def _advance_checked(driver, *, workflow, base, case, execution, guard, record, save, artifacts,
                     query_checkpoints=None):
    """Ignore textual success; structurally check one persisted successor.

    No same-process cold reopen follows the driver (owner decision);
    _successor_checks reads the live workflow and small store metadata only.
    The independent fresh-process reader remains mandatory.
    """
    before = workflow.inspect()
    parent = dict(workflow._head)
    root_bytes, store = workflow._root, workflow._store
    capture_variable = 'ATLAS_FOCUSED_ARTIFACT_DIR'
    previous_capture = os.environ.get(capture_variable)
    os.environ[capture_variable] = str(ordinary(artifacts, directory=True))
    try:
        driver(case=case, workflow=workflow, base=base, execution=execution, guard=guard,
               record=record, save=save, artifacts=artifacts, query_checkpoints=query_checkpoints)
    finally:
        if previous_capture is None:
            os.environ.pop(capture_variable, None)
        else:
            os.environ[capture_variable] = previous_capture
    # No token or execution identity is overwritten to coerce a reader into
    # accepting persisted bytes; the independent reader cold-reopens them.
    return before, _successor_checks(workflow, store=store, before=before, parent=parent,
                                     root_bytes=root_bytes, budget=base._budget)


def query_store_arguments(owner_type, declared):
    """Constructor arguments of the declared completed-query store; refuses before any work.

    A runtime whose owner predates the storage choice has only the file store, so
    'files' passes no storage argument there and the owner's default is checked.
    """
    try:
        parameters = set(inspect.signature(owner_type).parameters)
    except (TypeError, ValueError):
        parameters = set()
    if declared == 'columnar':
        return dict(QUERY_STORES['columnar'])
    return dict(QUERY_STORES['files']) if 'storage' in parameters else {}


QUERY_STAGE_FIELDS = ('hits', 'misses', 'written', 'incomplete')
QUERY_SPLIT_FIELDS = ('hits_restart', 'hits_after_write', 'hits_warm')  # WP17 Tier 1 owners only


class QueryStages:
    """S1 (WP17 instrumentation): completed-query counts per guard stage; observation only.

    ContinuationGuard.phase() (private_heat_continuation_guard_r3.py) sets record['stage'],
    runs _sync() and then calls the runner's save(), so save() normally sees each stage
    change after that stage's last query. If _sync() raises, that save() is skipped; the
    next observation (a save(), an owner open or finish()) closes the stage instead.

    Each row holds, per counter, the sum over every completed-query owner open in the stage
    of that owner's exact counter deltas (record['completed_queries'] holds the last owner's
    totals only), ``unflushed`` as read when the row was last updated, and the owner opens
    (query_checkpoints calls) in the stage. A stage with no live owner has null counts,
    never 0. Nothing wraps the owner, the guard or a query; the guard's phase names and
    order are unchanged.

    Schema v2 adds the owner's hit split (QUERY_SPLIT_FIELDS, WP17 Tier 1) and its
    split_status to each row, summed the same way but only from an owner that
    has them: with an older owner they stay null and its opened_with entries keep
    the v1 shape. A split owner's opened_with entry also carries its split_status
    and entries_at_open.

    An Exception here is recorded (status INCOMPLETE, error) and stops only this
    observation; the rows keep the stages closed before it (recording failures stay
    diagnostic, as in dev_stage_timing). A BaseException (KeyboardInterrupt, SystemExit)
    is never swallowed: it may land between two updates of a row, so it is recorded the
    same way (the rows are then not trusted as COMPLETE) and re-raised. Either way the
    status is stored first, by a plain dict store with no call before it, so a second
    interrupt arriving while the failure is recorded cannot leave the rows unmarked.
    finish() closes the last row and sets status COMPLETE; observation stops there. A run
    killed hard never reaches finish(): its run.json keeps the rows of the stages closed
    by its last save(), with no status and no in-progress row.
    """

    def __init__(self, record):
        self.record, self.owner, self.base, self.stage = record, None, None, record.get('stage')
        self.value = record['completed_queries_by_stage'] = {
            'schema': 'atlas.completed-queries-by-stage.v2', 'fields': list(QUERY_STAGE_FIELDS+QUERY_SPLIT_FIELDS),
            'scope': ("per stage, the sum over every completed-query owner open in it of that owner's counter "
                      "deltas (completed_queries holds the last owner only); null outside an owner's life"),
            'rows': [], 'opened_with': []}
        self.row = self._new_row()

    def _new_row(self):
        return dict(stage=self.stage, opens=0, unflushed=None, split_status=None,
                    **dict.fromkeys(QUERY_STAGE_FIELDS+QUERY_SPLIT_FIELDS))

    @staticmethod
    def _counts(owner):
        counts = {name: getattr(owner, name) for name in QUERY_STAGE_FIELDS}
        if hasattr(owner, 'split_status'):  # a Tier 1 owner: its split is read as strictly
            counts.update({name: getattr(owner, name) for name in QUERY_SPLIT_FIELDS})
        return counts

    def _accumulate(self):
        # Every read and sum first, then one update: a failed read leaves the row as it was.
        if self.owner is not None:
            now, unflushed = self._counts(self.owner), getattr(self.owner, 'unflushed', 0)
            sums = {name: (self.row[name] or 0)+now[name]-self.base[name] for name in now}
            # A later open cannot make an earlier truncated contribution complete.
            split = {}
            if 'hits_warm' in now:
                status = self.owner.split_status
                if self.row['split_status'] == 'TRUNCATED':
                    status = 'TRUNCATED'
                split['split_status'] = status
            self.row.update(sums, unflushed=unflushed, **split)
            self.base = now

    def _observe(self):
        stage = self.record.get('stage')
        if stage != self.stage:
            self._accumulate()
            self.value['rows'].append(self.row)
            self.stage = stage
            self.row = self._new_row()

    def _stop(self, error):
        self.owner = self.base = None
        self.value.update(status='INCOMPLETE', error=type(error).__name__+': '+str(error)[:256])

    def _safely(self, step):
        if 'status' in self.value:  # finished (COMPLETE) or failed (INCOMPLETE): observation has stopped
            return
        try:
            step()
        except Exception as error:  # noqa: BLE001 - instrumentation never fails the run
            self.value['status'] = 'INCOMPLETE'  # first, with no call before it: see the class docstring
            self._stop(error)
        except BaseException as error:
            # An interrupt may have landed between two updates of a row: mark the rows, stop, re-raise.
            self.value['status'] = 'INCOMPLETE'  # first, with no call before it: see the class docstring
            self._stop(error)
            raise

    def observe(self):
        self._safely(self._observe)

    def opened(self, owner):
        def step():
            self._observe()
            base = self._counts(owner)
            self.owner, self.base = owner, base
            opened = dict(stage=self.stage, **base)
            if 'hits_warm' in base:
                opened.update(split_status=owner.split_status, entries_at_open=getattr(owner, 'entries_at_open', None))
            self.value['opened_with'].append(opened)
            self.row.update({name: self.row[name] or 0 for name in base}, opens=self.row['opens']+1)
        self._safely(step)

    def closed(self, owner):
        def step():
            self._accumulate()
            self.owner = self.base = None
        self._safely(step)

    def finish(self):
        def step():
            self._observe()
            self._accumulate()
            self.owner = self.base = None
            self.value['rows'].append(self.row)
            self.row = None
            self.value['status'] = 'COMPLETE'
        self._safely(step)


CHECKPOINT_FAMILIES = ('walls', 'trace', 'psup', 'end-carry')


@contextmanager
def completed_queries(owner_type, directory, *, declared, arguments, execution, budget, cancel, limits, record,
                      save, query_stages=None, routine_poll=None, include_interfaces=False):
    """The declared completed-query owner; flush() BEFORE its counts are recorded.

    Held queries are acknowledged in ``written`` only by their commit, so counts
    recorded before flush() would miss the last batch.
    An owner without flush() predates batching: every query it acknowledges is
    already durable, which the record says. A flush failure during another
    failure is attached to that failure as a note, never raised in its place; on
    the success path it is raised.
    """
    owner_arguments = arguments
    if routine_poll is not None and "routine_poll" in inspect.signature(owner_type).parameters:
        owner_arguments = dict(arguments, routine_poll=routine_poll)
    with owner_type(directory, context=execution, budget=budget, cancel=cancel,
                    max_store_bytes=limits['max_store_bytes'], max_entries=limits['max_entries'],
                    **owner_arguments) as owner:
        flush = getattr(owner, 'flush', None)
        if query_stages is not None:
            query_stages.opened(owner)
        try:
            yield owner
        finally:
            active = sys.exception()
            try:
                if flush is not None:
                    flush()
            except BaseException as flush_error:
                if active is None:
                    raise
                active.add_note('Completed-query flush also failed: '+repr(flush_error))
            finally:
                if query_stages is not None:
                    query_stages.closed(owner)
                family_stats = getattr(owner, 'family_stats', None)
                families = ({name: stats for name in CHECKPOINT_FAMILIES
                             if (stats := family_stats(name)) is not None}
                            if family_stats is not None else None)
                record['completed_queries'] = {
                    'directory': str(directory), 'store': declared, 'arguments': arguments,
                    'hits': owner.hits, 'misses': owner.misses, 'written': owner.written,
                    **(owner.query_cost.record() if hasattr(owner, 'query_cost') else {}),
                    'incomplete': owner.incomplete, 'unflushed': getattr(owner, 'unflushed', 0),
                    'hits_restart': getattr(owner, 'hits_restart', None),
                    'hits_after_write': getattr(owner, 'hits_after_write', None),
                    'hits_warm': getattr(owner, 'hits_warm', None),
                    'split_status': getattr(owner, 'split_status', None),
                    'entries_at_open': getattr(owner, 'entries_at_open', None),
                    'enclosure': getattr(owner, 'enclosure', None),
                    'solution': getattr(owner, 'solution', None),
                    'families': families,
                    'pressure': getattr(owner, 'pressure', None),
                    'transport': getattr(owner, 'transport', None),
                    **({'interfaces': getattr(owner, 'interfaces', None)} if include_interfaces else {}),
                    'flush': 'flushed before recording' if flush is not None else 'serial store holds none',
                    'scope': 'validated completed queries only; strict current execution binding'}
                save()


def mesh_save_capture(record):
    from atlas_tectonics._private.integration.geometry import mesh_saves
    return mesh_saves.capture(record)


def run_prepared_restart(profile, *, sources, guard, record, save, stop_before_advance=False, start_gate=None,
                         query_stages=None, diagnostic_captures=False):
    """Actual prepare/admit/transfer/copy/publish/reopen/advance orchestration.

    Call under the live external guard. No mock or JSON
    capability is accepted. All output paths derive from the one fresh profile
    directory; neither the original store nor prior receipts are writable here.
    With stop_before_advance the published root is reopened and recorded, and
    no driver, completed-query owner or physical interval work runs.
    ``query_stages`` (S1): _workload's per-stage completed-query observer, handed to the owner.
    """
    require(type(profile) is RestartProfile and type(sources) is RestartSources and
            sources.profile is profile, 'actual pinned sources required')
    available = MONITOR.free_memory()
    admitted = SG.child_admit(start_gate, available)
    selected_limits = SG.guard_limits(admitted)
    row = profile.record()
    captures = True if (diagnostic_captures or (row.get('qualification_status') == DIAGNOSTIC and bool(row.get('diagnostic_captures', False)))) else None
    H = sources.module('historical_admission')
    compact = compact_profile(row)
    compact_module = sources.module('compact_restart_store') if compact else None
    reader = sources.module('reopen_prepared_restart') if compact else None
    M = sources.module('materialise_endpoint')
    sources.module('workflow_transfer')
    P = sources.module('plan_preparation')
    IW = sources.module('initial_workload')
    driver_module = sources.module(row['advance_driver']['module'])
    require('working_store' in inspect.signature(M.materialise).parameters,
            'store-aware compact endpoint materialisation is not composed')
    driver = cast(Callable[..., Any], getattr(driver_module, 'advance_prepared_interval', None))
    inspect.signature(driver).bind(**{k: None for k in
        ('case', 'workflow', 'base', 'execution', 'guard', 'record', 'save', 'artifacts',
         'query_checkpoints')})
    from atlas_shared.execution.budgets import WorkBudget
    from atlas_tectonics.integration.reuse import ExecutionContext
    from atlas_tectonics.codecs.storage import ArrayStore, StoreLimits, Compression
    from atlas_tectonics.integration.endpoint_checkpoints import EndpointCheckpoints
    declared = sources.query_store()
    query_arguments = query_store_arguments(EndpointCheckpoints, declared)
    record['completed_query_store'] = {'declared': declared, 'arguments': query_arguments}
    # Bind every participating helper to its reviewed path before any work; a
    # same-named historical original can then never be resolved by later imports.
    bound = {name: sources.module(name) for name in (*REQUIRED_MODULES, *(COMPACT_MODULES if compact else ()))}
    control = bound['i04_differential_modes'].ACTUATED_CONTROL
    record.update(interpreter_gate(), stop_before_advance=stop_before_advance)
    historical_root = _check_historical_root(sources, H, row)
    output = Path(row['output_directory'])
    destination = output/'compact-checkpoint'/'interval-catalog.json' if compact else output/'checkpoint.sqlite'
    if compact:
        destination.parent.mkdir()
    query_directory = sources.workspace/row['completed_query_directory']
    ordinary(query_directory.parent, directory=True)
    query_directory.mkdir(exist_ok=True)
    ordinary(query_directory, directory=True)
    query_limits = row['completed_query_limits']
    guard.budget = budget = WorkBudget(selected_limits['logical_budget_bytes'], max_predicate_work_units=1 << 44,
                                       rss_cap_bytes=selected_limits['rss_bytes'])
    _guard_boundary(sources, guard, budget, limits=selected_limits)
    record.update(guard_limits=selected_limits, start_gate=admitted,
        memory_at_start=dict(available_bytes=admitted['available_bytes']),
        completed_query_limits=dict(query_limits),
        production_acceptance=False, original_producer_status_unchanged=True)
    limits, compression = StoreLimits(**row['store_limits']), Compression(**row['compression'])
    store_bytes = COMPACT_STORE_LIMITS['max_store_bytes'] if compact else limits.max_store_bytes
    staging_bytes = COMPACT_STORE_LIMITS['max_staging_bytes'] if compact else limits.max_staging_bytes
    require(shutil.disk_usage(output).free >= 2*store_bytes + staging_bytes +
            query_limits['max_store_bytes'],
            'insufficient disk headroom for preserved source, new checkpoint/staging and query quota')
    preparation = P.load_preparation(sources.path(row['preparation']['path']))
    compatibility = _compatibility(sources, row)
    check = lambda: guard.check(force=True)
    guard.phase('prepare-current-plans-without-funding')
    original_path = original_pin = None
    try:
        with profiling.diagnostic_captures(captures), (retained_run(budget, record) if compact else nullcontext(None)) as scope, \
                ExecutionContext('scipy') as execution, preparation(budget=budget, pressure_space='q1-p0',
                material_quadrature=True) as case:
            profiling.checkpoint('current-plans-prepared')
            guard.phase('authenticate-historical-endpoint-readonly')
            with H.open_original_readonly(root=historical_root, historical_inputs=sources.historical_inputs, limits=limits, compression=compression,
                                          budget=budget) as original:
                admission = H.admit_historical_endpoint(original, root=historical_root, historical_inputs=sources.historical_inputs, execution=execution,
                                                        budget=budget, guard=guard)
                profiling.checkpoint('historical-endpoint-authenticated')
                guard.phase('bind-authenticated-original-for-compact-migration' if compact else
                            'copy-authenticated-checkpoint-to-fresh-output')
                if compact:
                    original_path, original_pin = original.path, admission.binding()['database_sha256']
                else:
                    original_path, original_pin = _copy_original(admission, destination, budget=budget, check=check)
                profiling.checkpoint('authenticated-original-bound' if compact else 'authenticated-checkpoint-copied')
                storage_point(record, 'original', checkpoint=original_path)
                if not compact:
                    storage_point(record, 'after-copy', checkpoint=destination, query_directory=query_directory,
                                  output=output)
                save()
                # Compact conversion publishes only into this exclusive output.
                current_store = (compact_module.CompactRestartStore.create_migration(destination,
                    workflow_id=admission.record()['source']['workflow_id'], scope=scope,
                    producer_identity=profile.sha256, runtime_identity=execution.provenance['execution_identity'],
                    query_quota_bytes=query_limits['max_store_bytes'])
                    if compact else ArrayStore(destination, limits, compression, budget=budget))
                with current_store as store:
                    guard.phase('transfer-authenticated-endpoint-to-current-owners')
                    # The forced check stays unwrapped (materialise throttles the
                    # mesh side, PW the partition nodes); phases reach the guard.
                    with M.materialise(original_store=original, admission=admission, native=case['native'],
                            collar=case['collar'], execution=execution, compatibility=compatibility,
                            budget=budget, check=check, working_store=store, phase=guard.phase,
                            **({'scope': scope} if compact else {})) as base:
                        profiling.checkpoint('endpoint-materialised')
                        storage_point(record, 'after-materialise', checkpoint=destination, store=store)
                        guard.phase('authenticate-frozen-initial-workload')
                        state = IW.initial_workload_state(original_store=original, admission=admission,
                            collar=case['collar'], budget=budget, check=check)
                        # The original plan-only owner remains in its own context;
                        # continuation receives the actual evolved spatial owner.
                        continuation_case = dict(case, funding=base._spatial.funding,
                            created_tracers=('tracer:accumulated_strain_ii',), state=state)
                        duration = control.duration(continuation_case)
                        record['initial_workload'] = dict(state=state.record(), duration_s=duration,
                            gate='duration selected by the continuation control')
                        del state
                        profiling.checkpoint('frozen-initial-workload-authenticated')
                        publication = dict(prepare_next=not stop_before_advance,
                            producer_identity=profile.sha256,
                            runtime_identity=execution.provenance['execution_identity'],
                            query_quota_bytes=query_limits['max_store_bytes']) if compact else {}
                        with publish_and_reopen(store, base, budget=budget, check=check, phase=guard.phase,
                                                **publication) as workflow:
                            profiling.checkpoint('root-published-and-reopened')
                            record['published_root'] = _published_root(workflow, store, base, case,
                                                                       execution, budget)
                            storage_point(record, 'after-publish-reopen', checkpoint=destination, store=store)
                            save()
                            if stop_before_advance:
                                before, after = record['published_root']['inspect'], None
                                guard.phase('stopped-before-advance-root-published')
                            else:
                                guard.phase('advance-exactly-one-current-interval')
                                # The declared owner records its counts after flush(), on success and failure.
                                with completed_queries(EndpointCheckpoints, query_directory, declared=declared,
                                        arguments=query_arguments, execution=execution, budget=budget,
                                        cancel=check, limits=query_limits, record=record, save=save,
                                        query_stages=query_stages) as query_checkpoints:
                                    storage_point(record, 'before-advance', checkpoint=destination,
                                                  query_directory=query_directory, store=store)
                                    save()
                                    before, after = _advance_checked(driver, workflow=workflow, base=base,
                                        case=continuation_case, execution=execution, guard=guard,
                                        record=record, save=save, artifacts=output,
                                        query_checkpoints=query_checkpoints)
                                storage_point(record, 'after-advance', checkpoint=destination,
                                              query_directory=query_directory, store=store)
                                save()
                                del query_checkpoints
                            if compact:
                                if after is None:      # root-only: store already sealed (line 636); unchanged
                                    record['record_identities'] = reader.endpoint_record_identities(workflow)
                                else:
                                    # R2 option A: bounded
                                    # pre-seal checks of this unsealed interval only, no
                                    # per-scalar decode; the fresh reader re-derives the rest.
                                    from atlas_tectonics._private.integration import bounded_preseal as PRESEAL
                                    evidence = PRESEAL.bounded_preseal(workflow, store=store,
                                        after=after, budget=base._budget, cancel=check)
                                    record['record_identities'] = evidence.pop('record_identities')
                                    record['preseal_bounded_check'] = evidence
                                    save()
                                    store.seal_and_promote(after['head'])
                                record['compact_operations'] = store.statistics()
                        # publish_and_reopen cold-reopened the published root in
                        # this process. The successor is not reopened here (owner
                        # decision): _advance_checked ran the cheap
                        # structural checks, bounded_preseal ran the bounded
                        # pre-seal checks (R2 option A), and the mandatory
                        # independent fresh-process reader performs the successor
                        # cold reopen and per-scalar re-derivation on the sealed file.
                        record.update(migrated_base=base.record(), previous_endpoint=before,
                            checkpoint=str(destination), independent_process_reopen=False)
                        if after is None:
                            record['same_process_cold_reopen'] = True
                        else:
                            record.update(advanced_endpoint=after, same_process_cold_reopen=False,
                                same_process_cold_reopen_reason=SAME_PROCESS_REOPEN_DROPPED,
                                successor_checks=list(SUCCESSOR_CHECKS))
                        del continuation_case, base, workflow
                del current_store, store
                storage_point(record, 'after-store-close', checkpoint=destination,
                              query_directory=query_directory, output=output)
                save()
                del admission
        if compact:
            storage = reader.storage_inventory(destination, budget=budget, check=check, verify_members=False)
            record['compact_storage'] = storage
            record['checkpoint_sha256'] = storage['catalog_sha256']
        else:
            record['checkpoint_sha256'] = file_hash(destination, check)
        record['original_database_unchanged'] = True
        profiling.checkpoint('sources-and-original-verified')
        return budget
    finally:
        # Even a failed continuation cannot silently lose its original binding.
        # The outer workload records errors/held memory before retiring frames.
        if original_path is not None:
            active_error = sys.exception()
            try:
                require(file_hash(original_path, check) == original_pin, 'original checkpoint changed during failed work')
            except BaseException as verification_error:
                if active_error is None:
                    raise
                active_error.add_note('Original binding finalisation also failed: '+repr(verification_error))


def gate_key(profile, python, *, stop_before_advance=False, dev_timing=False):
    return RG.command_key(profile, python, entry=__file__, step='producer',
                          stop_before_advance=stop_before_advance, dev_timing=dev_timing)


def command(profile, python, *, stop_before_advance=False, start_gate=None, run_profile=frozenset(),
            diagnostic_captures=False, _sources=None):
    """Inspectable guarded command only; never launches or reads the database."""
    sources = RestartSources(profile) if _sources is None else _sources
    row = profile.record()
    output = Path(row['output_directory'])
    ordinary(output.parent, directory=True)
    guard = sources.path(row['modules']['private_heat_continuation_guard_r3'])
    python = str(ordinary(python))
    options = bytecode_options(protect_sources=True)
    return [python, *options, str(guard), '--launch', '--output', str(output/'run.json'), '--',
        python, *options, str(Path(__file__).resolve()), '--workload',
        '--profile', str(profile.path), '--profile-sha256', profile.sha256,
        *(['--stop-before-advance'] if stop_before_advance else []),
        *(['--diagnostic-captures'] if diagnostic_captures else []),
        *profiling.profile_words(run_profile),
        *([SG.ARGUMENT, SG.encode(start_gate)] if start_gate is not None else [])]


def _settle_meter(budget, errors=None):
    """Close any unwound failed or carried process meter on ``budget`` before final accounting.

    Call after the runner's own gc.collect(): a failed call's meter can close only once its frames are gone.
    Called from a runner's ``finally``: a failure here is added to ``errors`` and never skips the final
    accounting, the guard's close or the last save that follow.
    """
    meter_scope = getattr(budget, '_scope', None)
    candidates = []
    names = ('atlas_shared.execution.process_meter', 'private_heat_process_meter_r1')
    if meter_scope is not None:
        names = (type(meter_scope).__module__, *names)
    for name in names:
        mod = sys.modules.get(name)
        if mod is not None and mod not in candidates:
            candidates.append(mod)
    for mod in candidates:
        try:
            if hasattr(mod, 'settle'):
                mod.settle(budget)
            if hasattr(mod, 'settle_carried'):
                mod.settle_carried(budget)
        except Exception as error:
            if errors is not None:
                errors.append({'type': type(error).__name__, 'message': 'process meter settle: '+str(error)})


def _workload_error(error):
    payload = {'type': type(error).__name__, 'message': str(error)}
    if getattr(error, 'failure_details', None) is not None:
        payload['failure_details'] = error.failure_details
    if hasattr(error, 'cut_cell_ids'):
        payload.update(
            cut_cell_ids=list(error.cut_cell_ids),
            incoming_lower_m3=str(error.incoming_lower_m3),
            outgoing_upper_m3=str(error.outgoing_upper_m3),
            unsatisfied_m3=str(error.unsatisfied_m3),
        )
    return payload


def _record_workload_failure(record, error, guard, save, *, format_error=_workload_error, failure_reason=None):
    record['status'] = 'FAILED'
    record['errors'].append(format_error(error))
    if failure_reason is not None:
        reason = failure_reason(error)
        if reason is not None:
            record['overlap_failure_reason'] = reason
    if guard is not None and guard.budget is not None:
        record['logical_budget_at_failure'] = guard.budget.statistics()
    save()


def _settle_workload_resources(record, budget, guard, *, collect=True):
    if collect:
        gc.collect()
    budget = budget if budget is not None else getattr(guard, 'budget', None)
    if budget is not None:
        _settle_meter(budget, record.setdefault('errors', []))
        statistics = budget.statistics()
        reserved = statistics['reserved_bytes']
        record['final_reserved_bytes'] = reserved
        record['logical_budget_final'] = {'peak_reserved_bytes': statistics['peak_reserved_bytes'],
                                          'category_peaks': statistics['category_peaks']}
        if reserved:
            record['errors'].append(
                {'type': 'RetainedReservations', 'message': str(reserved)}
            )
    times = os.times()
    record['parent_cpu_seconds'] = {'user': times.user, 'system': times.system}


def _close_workload_guard(record, guard, *, format_error=_workload_error):
    try:
        if guard is not None:
            guard.check(force=True)
            guard.close()
    except BaseException as error:
        record['errors'].append(format_error(error))


def _workload(profile, *, stop_before_advance=False, start_gate=None, run_profile=frozenset(),
              diagnostic_captures=False):
    child = SG.child_admit(start_gate, MONITOR.free_memory())
    sources = RestartSources(profile)
    output = Path(profile.record()['output_directory'])/'run.json'
    if profiling.stacks_enabled(run_profile):
        profiling.start_stacks(output.parent.parent/'profile-stacks', 'prepared')
    record = dict(schema=RESULT_SCHEMA, status='STARTED', pid=os.getpid(),
        profile_sha256=profile.sha256, errors=[], production_acceptance=False,
        stop_before_advance=stop_before_advance, run_mode='debug' if run_profile else 'release',
        **({'profile_tree': 'profile-tree.raw'} if 'tree' in run_profile else {}))
    guard = budget = None
    # The supervisor has already claimed sidecars. Receipt creation is exclusive.
    with output.open('x', encoding='utf8') as stream:
        json.dump(record, stream)
    G = sources.module('private_heat_continuation_guard_r3')
    query_stages = QueryStages(record)

    def save():
        query_stages.observe()
        G._write(output, record)
    try:
        guard = G.ContinuationGuard(output, record, save, **SG.guardian_limits(child))
        record_stages = 'stages' in run_profile
        with mesh_save_capture(record), profiling.collect(guard, output.parent, enabled=record_stages, record=record,
                            samples_path=output.with_suffix('.check3-samples.jsonl'),
                            metadata=dict(profile_sha256=profile.sha256)):
            budget = run_prepared_restart(profile, sources=sources, guard=guard, record=record, save=save,
                                          stop_before_advance=stop_before_advance, start_gate=start_gate,
                                          query_stages=query_stages, diagnostic_captures=diagnostic_captures)
        record['status'] = 'VERIFYING_FINALISATION'
    except BaseException as error:
        _record_workload_failure(record, error, guard, save)
    finally:
        _settle_workload_resources(record, budget, guard)
        _close_workload_guard(record, guard)
        query_stages.finish()
        record['status'] = final_status(record['errors'], stop_before_advance=stop_before_advance)
        save()
    return 0 if not record['errors'] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--profile-sha256', required=True)
    parser.add_argument('--stop-before-advance', action='store_true')
    parser.add_argument('--diagnostic-captures', action='store_true')
    parser.add_argument('--run-profile', default='off')
    parser.add_argument('--profile-tool', type=Path, help='with --run-profile tree: the sampling profiler executable')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--launch', action='store_true')
    mode.add_argument('--workload', action='store_true')
    parser.add_argument(SG.ARGUMENT)
    SG.add_arguments(
        parser,
        peak_help='matching Route 2 successor LM postcheck or reader final record (repeatable)',
        bytes_help='declared peak; used only without measured records',
        basis_help='explicit source/basis of that booking',
    )
    args = parser.parse_args(argv)
    require(not args.workload or not (args.peak_records or args.booking_bytes is not None or args.booking_basis is not None),
            'measurement/booking arguments belong to --launch')
    run_profile = profiling.profile_selection(args.run_profile)
    profile = RestartProfile.read(args.profile, args.profile_sha256)
    if not args.workload:
        profiling.profile_tool(run_profile, args.profile_tool)
    if args.workload:
        return _workload(profile, stop_before_advance=args.stop_before_advance,
                         start_gate=args.start_gate, run_profile=run_profile,
                         diagnostic_captures=args.diagnostic_captures)
    gate = None
    if args.launch:
        # The gate key keeps its field name dev_timing, so keys already booked stay valid.
        gate = RG.decide(gate_key(profile, sys.executable, stop_before_advance=args.stop_before_advance,
                                 dev_timing='stages' in run_profile), records=args.peak_records,
                         booking_bytes=args.booking_bytes, booking_basis=args.booking_basis)
    argv = command(profile, sys.executable, stop_before_advance=args.stop_before_advance,
                   start_gate=gate, run_profile=run_profile,
                   diagnostic_captures=args.diagnostic_captures)
    output = Path(profile.record()['output_directory'])
    argv = profiling.profile_command(run_profile, argv, raw_path=output/'profile-tree.raw', executable=args.profile_tool)
    print(json.dumps(dict(status='SOURCE_BOUND_COMMAND_ONLY_NOT_ADMISSION', command=argv,
        production_acceptance=False)), flush=True)
    if not args.launch:
        return 0
    SG.admit(gate, MONITOR.free_memory())
    output.mkdir(exist_ok=False)
    return subprocess.call(argv, env=launch_environment(), cwd=output)


if __name__ == '__main__':
    raise SystemExit(main())
