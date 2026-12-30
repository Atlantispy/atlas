"""Route (1) fresh start: interval 1 of a new lineage on a compact store.

The retained original interval-1 flow (reviewed producer source,
run(), lines 153-240), split at the root so that the independent fresh-process
reader runs between the root interval and interval 1 (Step 9(a)):

- create_root (run A): funded fixture -> initial partition and metrics -> spatial
  owner -> Workflow.create on the compact store (sequence 0). The root does not
  depend on the initial pressure/force check, so that check is not computed here.
- advance_first_interval (run B): the same deterministic admission, then the
  initial pressure/force check, whose prepared control reopens the sealed root
  by workflow ID using the admitted inputs (CollarWorkflow.open) and advances
  interval 1 through the composed joined helper with its completed-query owner. The
  runner's ``finish`` callback runs inside that control, while the workflow is
  open (successor checks, bounded pre-seal checks, seal).
- advance_successor_interval (interval N >= 2, item 21): the same admission, then
  the adopted interval N-1 head of the runner's sealed lineage is opened and
  advanced once by prepared_interval_driver through r9's continuation seam, with
  the joined module interval 1 ran; ``finish`` again runs with the workflow open.

Every physical input, control, work ceiling and tolerance is r9's: the literals
below are checked against r9's source by test_fresh_interval_driver. The
observer, selector gate and compact-aware coverage gate are the current
composition's (prepared_interval_driver), as for the migrated lineage. Nothing
here seals, promotes or reads back; the runner owns the store protocol.
"""
import functools
import json
import os
from atlas_tectonics._private.integration.parallel.interface_worker_selection import ALE_CHILD_BYTES
from atlas_shared.errors import AtlasError
from atlas_tectonics._private.integration.runtime_checks import Checks
from atlas_tectonics.integration.resources import json_sha256
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import asdict
from fractions import Fraction as Q
from hashlib import sha256
from types import CodeType, SimpleNamespace

# r9's admission and work ceilings, verbatim (probe_heat_original_connected_r9.py run()).
FIXTURE = {'pressure_space': 'q1-p0', 'material_quadrature': True}
MEASUREMENT_CACHE = {'chunk_bytes': 65536, 'max_array_bytes': 1 << 20,
                     # SQLite 4096-byte page format ceiling (~16 TiB); not a disk reservation.
                     'max_store_bytes': (2**32 - 2) * 4096}
MEASUREMENT_CODEC = 'raw'
INITIAL_PARTITION = {'max_components': None}
INITIAL_METRICS = {'physical_volume_error_m3': Q(32000), 'thermal_volume_error_m3': Q(32000),
                   'max_leaves': 2**30, 'max_witness_refinements': 32}
CREATED_TRACERS = ('tracer:accumulated_strain_ii',)
PRESSURE_FORCE = {'pressure_max_leaves': 2**19, 'initial_trace_max_leaves': 2**19}
# Plan07 pressure scheduling is unchanged. Interval 1 runs ALE under the automatic four-worker
# policy (o3). A successor entered without a measured
# worker selection keeps fixed serial ALE: that is Plan11's comparison arm, and it establishes
# no automatic or parallel ALE parity of its own.
PARALLEL = {'mode': 'auto', 'workers': 2, 'stage': 'pressure'}    # pressure walls; re-evaluated at stage entry
ALE_PARALLEL = {'mode': 'auto', 'workers': 4, 'keep_workers': True, 'stage': 'ale',
                'child_bytes': ALE_CHILD_BYTES}    # o3, Part B: execution-only policy; no result depends on it


def launch_samples():
    """The store's folder, its samples read once: a pool sized before it has a worker counts one at the stored peak."""
    from atlas_shared.machine import resources_monitor as MON
    from atlas_tectonics._private.integration.prepared_interval_driver import profile_folder
    folder = profile_folder()
    MON.use_store(folder)
    return folder


def samples_saved():
    """The launch's measured samples go to the store when the launch ends, however it ends."""
    from atlas_shared.machine import resources_monitor as MON
    end = ExitStack()
    end.callback(MON.save_store, launch_samples())
    return end


def first_workers(policy_type, policy, load=None, stage=None):
    """An interval-1 interface pool: the resources gate's launch width for its stage (ATLAS_RESOURCES).

    The policy's gates still step the count down at each dispatch. Execution only.
    """
    from atlas_tectonics._private.integration.parallel.interface_worker_selection import (
        first_interval_workers,
    )
    launch_samples()
    return first_interval_workers(policy_type(**policy), load, stage)


def _width(stage, allowance, load):
    # A worker is counted at the stored largest peak of its pool, at the allowance before one is stored.
    from atlas_shared.machine import resources_monitor as MON
    from atlas_shared.machine import resources_gate as RG
    launch_samples()
    machine = MON.reading(load)
    stored = MON.Timings().peak((stage, 'worker', 'peak'))
    width = RG.launch_width(machine, RG.setting(machine), stored or allowance, stage=stage)
    # What this launch decision read, for the run record; it is not read back by any decision.
    LAUNCH_DECISIONS[stage] = dict(width=width, load_percent=machine['load_percent'], busy_cores=machine['busy_cores'],
        available_bytes=machine['available_bytes'], booking_bytes=stored or allowance,
        booking_source='stored worker peak' if stored else 'allowance')
    return width


# stage: the reading and booking its launch width was chosen from. One record per launch: the admission width opens
# a launch and so a new record, which that launch's later pools (heat) join; an earlier launch's record is not touched.
LAUNCH_DECISIONS = {}


def initial_admission_workers(load=None):
    """The producer's admission pool by the resources gate's launch rule."""
    from atlas_tectonics.integration.parallel import initial_parallel as I
    from atlas_tectonics.integration.parallel import dispatch as D
    global LAUNCH_DECISIONS
    LAUNCH_DECISIONS = {}
    return _width('admission', D.CHILD_BASELINE+I.CHILD_BYTES, load)


HEAT_START_SECONDS = 0.25    # the stretch the heat stage's own width choice measures other processes over


def heat_workers(load=None, *, opens_launch=False, at_start=False):
    """The heat pool by the resources gate's launch rule; its per-call bound still applies.

    ``opens_launch``: a restart sizes no admission pool, so its heat width opens the launch's record.
    ``at_start``: the choice made again as the heat stage begins, from a sample taken then. The launch's own
    decision stays in the record as 'heat-launch'; 'heat' is the one the stage ran at."""
    from atlas_shared.execution.process_meter import CHILD_START
    if opens_launch:
        global LAUNCH_DECISIONS
        LAUNCH_DECISIONS = {}
    if at_start and 'heat' in LAUNCH_DECISIONS:
        LAUNCH_DECISIONS['heat-launch'] = LAUNCH_DECISIONS['heat']
    if at_start and load is None:
        # The stage's own predictor thread is already running beside this choice: count other processes only,
        # over a stretch long enough for the process clocks to resolve. Unreadable: the plain sample, as before.
        from time import sleep
        from atlas_shared.machine import resources_monitor as MON
        before = MON.tree_mark()
        if before[2] is not None:
            sleep(HEAT_START_SECONDS)
            load = MON.others_load(before, MON.tree_mark())
    return _width('heat', CHILD_START, load)


def note_heat_width(record, configured):
    """Record the heat pool's limit as it is set (a pass may use fewer). Return whether this is the second choice,
    made at the heat stage's start: the launch's own then stays beside it as ``heat_launch``."""
    widths = record['pool_widths']['widths']
    again = 'heat' in widths
    if again:
        widths['heat_launch'] = widths['heat']
    widths['heat'] = configured
    return again


def pool_widths(load, admission):
    """This launch's record of widths: the setting as given, its mode, the cores counted and their source, and each
    stage's width (heat, pressure and ale are added from their configured pools)."""
    from atlas_shared.machine import resources_monitor as MON
    from atlas_shared.machine import resources_gate as RG
    machine = MON.reading(load)
    widths = RG.widths_record(machine, RG.setting(machine), {'admission': admission})
    widths['launch_load'] = load
    # Measurement only. The series is taken once per launch, after the widths that use ``load`` were chosen from
    # it; ``decisions`` is this launch's own record, which its heat pool joins when it is sized during admission.
    widths['launch_load_series'] = None if load is None else MON.load_series(load)
    widths['decisions'] = LAUNCH_DECISIONS
    return widths


SUCCESSOR_COMPARISON_ALE = {'mode': 'serial', 'workers': 2}    # the one explicit policy prepared_interval_driver accepts
# The runner's sealed-lineage record for interval N >= 2 (prepared_interval_driver checks the same schema).
LINEAGE_SCHEMA = 'atlas.fresh-interval-lineage.v1'


class FreshIntervalRefused(ValueError, AtlasError):
    pass


def _require(condition, message):
    if not condition:
        raise FreshIntervalRefused(message)


def _bind_record_scope(store, owner, budget):
    """Bind the actual writable interval's retained scope to its fresh owner."""
    from atlas_tectonics._private.integration.heat.heat_ledger_issuer_patch import require_candidate

    scope = store.scope
    owner._record_scope = scope
    require_candidate(store, owner)


def _seed_pinned():
    # RC1 iterates sets in places (exact_start_zero), so work units and the
    # records carrying them differ between processes unless the hash seed is
    # fixed. Production pins 0; runs A and B must both start with it.
    pass


# The fields of the reopened root recorded in root_reproduced (and returned by reopen_root).
ROOT_IDENTITY = ('workflow_id', 'root_key', 'kind', 'sequence', 'root_metadata_sha256',
                 'execution_provenance', 'preparation_ids')


def preparation_ids(case, owner):
    """The plan and owner identities a fresh reader rebuilds and must compare."""
    collar = case['collar']
    return {'owner': case['owner'].owner_id, 'spatial_owner': None if owner is None else owner.owner_id,
            'native': collar._native.plan_id, 'collar': collar.plan_id, 'map': collar._map.volume_map_id,
            'funding': case['funding'].funding_id}


def admission(m, *, budget, artifacts, phase, measurements=None, initial_workers=0, before_measurements=None,
              launch_load=None, observe_heat_width=None, start_state=True, keep_workers=False,
              transport_method='implicit-upwind', s8_footprints=None):
    """r9's deterministic admission with r9's execution contexts and measurement cache open.

    A plain function returning the context manager, not a decorated one: the loaded-source
    fence compares each module-level function's loaded code with the pinned source, and a
    decorated function's loaded code is the decorator's wrapper.

    ``measurements`` (item 7) observes only: when given, it is called once, right after the
    initial metrics (the store's only use) and after the store has closed, with the store's own
    statistics() and the initial bounds. The producer runner records the snapshot count and the
    initial component queries the bounds carry, which give its cache hits and misses, and
    publishes the closed store; the reader passes it to count what it measured.
    ``before_measurements``: called once, after the fixture and the partition and before
    the store opens; a reader copies its producer's store there. The store's path and contents
    are this function's alone: a seeded store is the runner's copy, made before the store opens.
    ``start_state``: when False (restored roots and successor intervals), skip initial partition, initial metrics,
    and initial spatial owner creation because CollarWorkflow.open restores the owner from the
    sealed root.
    """
    return contextmanager(_admission)(m, budget=budget, artifacts=artifacts, phase=phase,
                                      measurements=measurements, initial_workers=initial_workers,
                                      before_measurements=before_measurements, launch_load=launch_load,
                                      observe_heat_width=observe_heat_width, start_state=start_state,
                                      keep_workers=keep_workers, transport_method=transport_method,
                                      s8_footprints=s8_footprints)


# A2: queries per Plan09 admission batch (the pool accepts 1 to 64; its default is 16).
INITIAL_BATCH_JOBS = 64


def _admission(m, *, budget, artifacts, phase, measurements=None, initial_workers=0, before_measurements=None,
               launch_load=None, observe_heat_width=None, start_state=True, keep_workers=False,
               transport_method='implicit-upwind', s8_footprints=None):
    # Plan09 eight-worker initial admission (R1): producers, and since o2 the ordinary reader. 0 = serial (an overlap
    # reader, Plan11 section 4).
    from atlas_tectonics.integration.parallel.initial_parallel import initial_ceiling
    _require(type(initial_workers) is int and (initial_workers == 0 or 1 <= initial_workers <= initial_ceiling()),
             'initial admission requires the serial reader or a producer pool within the host ceiling')
    phase('begin-fresh-native-admission')
    # The launch's sample is taken long before an interval's heat stage: the width is chosen again when that begins.
    def again():    # the driver's own requirement of the width is asked of the second choice too
        width = heat_workers(at_start=True)
        if observe_heat_width is not None:
            observe_heat_width(width)
        return width

    heat_width = m.J.I.F.FUNCTIONS.PARALLEL.configure(workers=heat_workers(launch_load))
    if observe_heat_width is not None:
        observe_heat_width(heat_width)
    with m.J.I.F.FUNCTIONS.PARALLEL.chosen_again(again), \
            m.ExecutionContext('reference') as reference_execution, \
            m.ExecutionContext('scipy') as heat_execution, \
            m.radial_differential_fixture(budget=budget, **FIXTURE,
                **({} if s8_footprints is None else dict(capture_birth=True))) as case:
        if not start_state:
            # Restoring bypasses initial_spatial_owner, which declares these for the joined report.
            case['created_tracers'] = CREATED_TRACERS
            yield SimpleNamespace(case=case, reference_execution=reference_execution,
                                  heat_execution=heat_execution)
            return
        current, partition = m.spatial.initial_partition(case, **INITIAL_PARTITION)
        if before_measurements is not None:
            before_measurements()
        phase('initial-physical-and-thermal-metrics')
        initial_pass = None
        if initial_workers:
            from atlas_tectonics.integration.parallel.initial_parallel import InitialParallel
            initial_pass = InitialParallel(workers=initial_workers, budget=budget, context=reference_execution,
                                           batch_jobs=INITIAL_BATCH_JOBS, keep_workers=keep_workers)
        with m.ArrayStore(artifacts/'initial-measurements.sqlite', m.StoreLimits(**MEASUREMENT_CACHE),
                          m.Compression(codec=MEASUREMENT_CODEC), budget=budget) as cache:
            with (nullcontext() if initial_pass is None else initial_pass):
                bounds, mesh = m.spatial.initial_metrics(case, partition, **dict(INITIAL_METRICS, **case.get('initial_metrics', {})),
                    measure_policy=dict(m.D.POLICY, **case.get('measure_policy_widths', {})),
                    measurement_store=cache, measurement_context=reference_execution)
            statistics = cache.statistics()
        if measurements is not None:
            measurements(statistics, bounds)            # the store is closed: its bytes are final
        with m.spatial.initial_spatial_owner(case, partition, bounds, mesh, created_tracers=CREATED_TRACERS,
                measure_policy=dict(m.D.POLICY, **case.get('measure_policy_widths', {})), heat_method=m.J.METHOD,
                transport_method=transport_method, s8_footprints=s8_footprints) as owner:
            yield SimpleNamespace(case=case, current=current, partition=partition, owner=owner,
                                  reference_execution=reference_execution, heat_execution=heat_execution,
                                  initial_parallel=None if initial_pass is None else dict(initial_pass.report))


def _owner_method(root):
    saved = root.get('exterior_owner')
    if type(saved) is dict and saved.get('schema') == 'atlas.spatial-exterior-owner.v1':
        return saved.get('method', 'implicit-upwind')
    return None


def _saved_method(store, expected_root):
    if 'transport_method' in expected_root:
        return expected_root['transport_method']
    return _owner_method(store.metadata(expected_root['root_key']))


def published_root(workflow, store, a):
    """The root identity and provenance record extracted from a created or reopened workflow."""
    root = json.loads(workflow._root)
    return {'workflow_id': workflow.workflow_id, 'root_key': root['key'], 'kind': root['kind'],
            'transport_method': _owner_method(root),
            **({'s8-layer-v1': True} if 's8-layer-v1' in (root.get('exterior_owner') or {}) else {}),
            'sequence': root['sequence'], 'inspect': workflow.inspect(), 'producer_pid': os.getpid(),
            'root_metadata_sha256': json_sha256(root),
            'store_limits': asdict(store.limits), 'store_compression': asdict(store.compression),
            'execution_provenance': a.heat_execution.provenance,
            'preparation_ids': preparation_ids(a.case, a.owner)}


def create_root(m, *, open_store, budget, artifacts, phase, finish_root, measurements=None,
                transport_method='implicit-upwind', s8_footprints=None):
    """Run A: admit and create the sequence-0 root on a fresh compact store; nothing advances.

    RC1 derives a fresh root's workflow ID from the collar plan, the funding and
    the exterior owner (CollarWorkflow._identity and _exterior_inputs), so the
    store's catalog is created under that ID, by ``open_store(workflow_id)``,
    before the root exists, and the created root must carry it.
    ``finish_root(workflow, store, root)`` is the runner's protocol (durable
    runner record, then the Step 9(a) seal), called with the workflow open.
    ``measurements``: see admission.
    """
    _seed_pinned()
    with admission(m, budget=budget, artifacts=artifacts, phase=phase,
                   measurements=measurements, initial_workers=initial_admission_workers(), keep_workers=True,
                   transport_method=transport_method, s8_footprints=s8_footprints) as a:
        collar, funding = a.case['collar'], a.case['funding']
        workflow_id = m.Workflow._identity(collar, funding,
                                           m.Workflow._exterior_inputs(a.owner, collar, funding, budget))
        phase('create-fresh-root')
        with open_store(workflow_id) as store, m.Workflow.create(store, collar, a.case['owner'], funding,
                budget=budget, exterior_owner=a.owner, differential_partition=a.partition,
                current_geometry=a.current) as workflow:
            _require(workflow.workflow_id == workflow_id and workflow.inspect()['intervals'] == 0,
                     'a fresh root must be sequence zero under the admission workflow ID')
            return finish_root(workflow, store, published_root(workflow, store, a))


def _root_options(store, root):
    """Resolve trimmed run receipts once, without changing the published identity."""
    if 'transport_method' in root:
        return root
    saved = store.metadata(root['root_key'])
    return {**root, 'transport_method': _owner_method(saved),
            's8-layer-v1': 's8-layer-v1' in (saved.get('exterior_owner') or {})}


def _open_root(m, a, store, root, budget):
    return m.Workflow.open(store, root['workflow_id'], a.case['collar'], a.case['owner'],
                           a.case['funding'], budget=budget, exterior_owner=getattr(a, 'owner', None))


def reopen_root(m, *, store, expected_root, budget, artifacts, phase, measurements=None,
                transport_method=None):
    """Run B up to the advance (stop-before-advance smoke): the same admission, then the adopted root.

    CollarWorkflow.open reopens the stored workflow by ID using the admitted
    inputs, and this function returns the reopened ROOT_IDENTITY fields and
    ``inspect`` dict (which the caller records as ``root_reproduced``). Nothing
    advances, no pressure or force check runs and nothing is written.
    ``measurements``: see admission.
    """
    _seed_pinned()
    expected_root = _root_options(store, expected_root)
    restore = expected_root.get('s8-layer-v1', False)
    transport_method = transport_method or expected_root['transport_method'] or 'implicit-upwind'
    with admission(m, start_state=not restore, budget=budget, artifacts=artifacts, phase=phase,
                   measurements=measurements, initial_workers=initial_admission_workers(),
                   transport_method=transport_method) as a:
        phase('reopen-adopted-fresh-root')
        with _open_root(m, a, store, expected_root, budget) as workflow:
            if restore:
                a.owner = workflow._exterior_owner
            found = published_root(workflow, store, a)
            before = found.pop('inspect')
            return {**{name: found[name] for name in ROOT_IDENTITY}, 'inspect': before}


def advance_first_interval(m, *, store, expected_root, budget, artifacts, phase, guard, record, save,
                           query_checkpoints, finish, measurements=None, end_geometry_provider_factory=None,
                           require_heat_pool=False, output_proofs=nullcontext, transport_method=None, s8_walls=None):
    """Run B: the same admission, then open the sealed root and advance interval 1 once.

    ``expected_root`` is run A's published root record (providing ``workflow_id``).
    Run B re-derives the admission, reopens the stored workflow by ID via
    CollarWorkflow.open using the admitted inputs, and records the reopened
    ROOT_IDENTITY fields in ``record['root_reproduced']`` before advancing.
    ``query_checkpoints(execution)`` returns the
    completed-query owner bound to the heat execution context;
    ``finish(workflow, before=, after=, parent=, root_bytes=)`` is the runner's
    post-advance protocol, called with the workflow still open; ``parent`` (the
    head metadata) and ``root_bytes`` are captured before the advance, so the
    runner's successor checks compare against state the advance could not touch.
    ``measurements``: see admission. ``output_proofs(store)`` optionally collects
    proofs from the advance through finish, after the parent open.
    """
    from atlas_tectonics._private.codecs.compact_restart_patch import require_capture_route
    from atlas_shared.execution import profiling as TIMING
    require_capture_route(store)
    _seed_pinned()
    # Item 11 M: the schema, closures included, resolves before the record and the admission (fail closed).
    stages, ticks = _stages(m), _ticks(m)
    record['observed_stages'] = [name for _, name in stages]
    record['heat_workers_strict'] = m.J.I.F.FUNCTIONS.PARALLEL.strict()     # a value other than unset, '' or 1 refuses
    from atlas_shared.machine import resources_monitor as MON
    load = MON.launch_load()    # this launch's one CPU sample, shared by its pools
    record['initial_admission_workers'] = width = initial_admission_workers(load)    # this launch's own width (Q-1)
    record['pool_widths'] = pool_widths(load, width)    # effective width per stage and its source

    def observe_heat_width(configured):
        again = note_heat_width(record, configured)
        if require_heat_pool:
            _require(configured >= 2, f'Matched ordinary interval deferred: configured heat workers {configured}; '
                                     'required minimum 2 ' + ('at the heat stage' if again else 'before geometry'))

    expected_root = _root_options(store, expected_root)
    restore = expected_root.get('s8-layer-v1', False)
    transport_method = transport_method or expected_root['transport_method'] or 'implicit-upwind'
    with samples_saved(), guard.check3.forward(budget, [name for _, name in _stages(m)
                                      if name != 'actual-differential-geometry']), \
            admission(m, start_state=not restore, budget=budget, artifacts=artifacts, phase=phase,
                   measurements=measurements, initial_workers=width, launch_load=load,
                   observe_heat_width=observe_heat_width, transport_method=transport_method) as a, \
            m.geometry_observer.observe(guard, stages, ticks, joined=m.joined,
                                        geometry=m.G.enclose_differential_ale) as end_mesh_scope, \
            m.threadpool_limits(1), query_checkpoints(a.heat_execution) as checkpoints, ExitStack() as root_scope:
        def open_for_advance(scope):
            batch = scope.enter_context(ExitStack())
            batch.enter_context(store.store_set.read_batch())
            workflow = scope.enter_context(_open_root(m, a, store, expected_root, budget))
            return batch, workflow

        if restore:
            # Pressure uses the original issued exterior stock. Keep its reopen and advance in one read batch.
            a.current, a.partition = m.spatial.initial_partition(a.case, **INITIAL_PARTITION)
            saved_root = open_for_advance(root_scope)
            a.owner = saved_root[1]._exterior_owner
        _bind_record_scope(store, a.owner, budget)
        record['selector_gate_before_advance'] = m.prepared_interval_driver.selector_gate(m.PF)
        save()
        test = Checks()
        from atlas_tectonics.integration.coupling import pressure_walls as integration_pressure_walls
        # Plan11 separates the selected ALE policy from Plan07 pressure.
        costs = m.prepared_interval_driver.profile_folder()    # W-1 (c): outside the home, which PF refuses
        rss_cap = record.get('guard_limits', {}).get('rss_bytes')
        cap_extra = {} if rss_cap is None else {'rss_cap_bytes': rss_cap}
        parallel_policy = m.InterfaceParallelPolicy(**dict(PARALLEL, workers=first_workers(m.InterfaceParallelPolicy,
                                                                                      PARALLEL, load, 'pressure'),
                                                           **cap_extra),
            profile_path=str(costs/'parallel-profile.json'))
        ale_policy = m.InterfaceParallelPolicy(**dict(ALE_PARALLEL, workers=first_workers(m.InterfaceParallelPolicy,
                                                                                          ALE_PARALLEL, load, 'ale'),
                                                      **cap_extra),
            profile_path=str(costs/'ale-parallel-profile.json'))
        record['pressure_parallel_policy'] = asdict(parallel_policy)
        record['ale_parallel_policy'] = asdict(ale_policy)
        record['pool_widths']['widths'].update(pressure=parallel_policy.workers, ale=ale_policy.workers)
        save()

        def prepared(driver, pressure, datum, **extra):
            TIMING.checkpoint('pressure-and-force-selection-complete')
            phase('prepare-actual-force-selected-interval')
            with ExitStack() as opened:
                batch, workflow = saved_root if restore else open_for_advance(opened)
                found = published_root(workflow, store, a)
                before = found.pop('inspect')
                record['root_reproduced'] = {name: found[name] for name in ROOT_IDENTITY}
                parent, root_bytes = dict(workflow._head), workflow._root
                with output_proofs(store):
                    report, restored = m.joined._advance_current_interval(test, a.case, workflow,
                        s8_walls=s8_walls,
                        current=a.current, parent=a.partition, owner=a.owner, driver=driver, pressure=pressure,
                        datum=datum, network=a.case['source'][0].network, force_control=a.case.get('force_control', m.ACTUATED_CONTROL),
                        heat_execution=a.heat_execution, absolute_heat_residual_target=m.D.TARGET,
                        cancel=m.D._Cancel(guard.check),
                        before_advance=_before_advance(D=m.D, J=m.J, budget=a.case['budget'], guard=guard,
                            artifacts=artifacts, record=record, save=save, phase=phase,
                            store_limits=asdict(store.limits),
                            receiving_capture=m.prepared_interval_driver.P26ReceivingCapture,
                            door_provenance=a.heat_execution.provenance, save_after=True),
                        completed_observer=_completed(D=m.D, J=m.J, meter=m.J.I.F.METER,
                            meter_policy=m.J.I.F.METER_POLICY, note=m.prepared_interval_driver._note,
                            workflow=workflow, case=a.case, owner=a.owner,
                            execution_provenance=a.heat_execution.provenance, budget=a.case['budget'],
                            record=record, phase=phase, artifacts=artifacts,
                            receiving_capture=m.prepared_interval_driver.P26ReceivingCapture,
                            strict_heat_reports=True, record_door=True),
                        endpoint_checkpoints=checkpoints,
                        # The end mesh always runs unmonitored, or the instrumentation gate keeps its endpoints serial.
                        end_mesh_scope=end_mesh_scope,
                        **({} if end_geometry_provider_factory is None else dict(
                            end_geometry_provider_factory=functools.partial(end_geometry_provider_factory,
                                ale_parallel=ale_policy, component_return=guard.check))),
                        ale_parallel=ale_policy, partition_context=a.reference_execution,
                        **m.D.ADVANCE_OPTIONS, **extra)
                    record['joined_global_and_created_tracer_controls'] = report
                    m.joined._check_reopened(test, workflow, restored)
                    del restored
                    after = workflow.inspect()
                    batch.close()
                    save()
                    TIMING.checkpoint('post-publication-reopen-controls-complete')
                    return finish(workflow, before=before, after=after, parent=parent, root_bytes=root_bytes)

        with integration_pressure_walls.parallel(parallel_policy, a.reference_execution):
            return m.check_initial_pressure_force(test, a.case, a.current, a.partition, a.owner.initial_state,
                force_control=a.case.get('force_control', m.ACTUATED_CONTROL),
                endpoint_checkpoints=checkpoints, **PRESSURE_FORCE, prepared_control=prepared)


def advance_successor_interval(m, *, store, expected_root, lineage, budget, artifacts, phase, guard, record, save,
                               query_checkpoints, finish, measurements=None, worker_selection=None,
                               output_proofs=nullcontext, s8_walls=None):
    """Run B of interval N >= 2: open the adopted interval N-1 head and advance once.

    Roots carrying a recognised ``atlas.spatial-exterior-owner.v1`` definition take the
    ``restored-from-root`` route: admission skips initial partition/metrics/owner creation
    (``start_state=False``) and ``CollarWorkflow.open`` restores the start spatial owner from
    the sealed root without re-deriving it. Supported legacy roots without that definition take
    the ``rebuilt-from-admission`` route (``start_state=True``, rebuilding and passing
    ``exterior_owner=a.owner``).

    ``lineage`` is the runner's sealed-lineage record (interval N-1, workflow ID, root and head
    keys), which its gate bound to the adopted catalog before this call; ``expected_root`` is run
    A's published root record. Before the admission begins, the lineage must be a sealed record
    of run A's root for an interval-1-or-later parent. CollarWorkflow.open reopens the stored
    workflow by ID using the admitted inputs (omitting ``exterior_owner`` when ``restore_owner``
    restores a saved spatial owner), and ``record['root_reproduced']`` records the reopened
    ROOT_IDENTITY fields. prepared_interval_driver then advances once through r9's continuation
    seam with the joined module interval 1 ran; it opens the geometry observer and the thread
    limit itself and binds the lineage to the opened head again before any physical work.
    ``query_checkpoints``, ``finish``, ``measurements`` and ``output_proofs``: as for
    advance_first_interval.
    """
    from atlas_tectonics._private.codecs.compact_restart_patch import require_capture_route
    require_capture_route(store)
    _seed_pinned()
    # Item 11 M: prepared_interval_driver observes this schema; a missing closure refuses before the admission.
    _stages(m)
    _ticks(m)
    record['heat_workers_strict'] = m.J.I.F.FUNCTIONS.PARALLEL.strict()     # a value other than unset, '' or 1 refuses
    from atlas_shared.machine import resources_monitor as MON
    load = MON.launch_load()    # this launch's one CPU sample, shared by its pools
    record['initial_admission_workers'] = width = initial_admission_workers(load)    # this launch's own width (Q-1)
    record['pool_widths'] = pool_widths(load, width)    # effective width per stage and its source
    restore_owner = _saved_method(store, expected_root) is not None
    admission_context = (
        admission(m, budget=budget, artifacts=artifacts, phase=phase, launch_load=load, start_state=False,
                  observe_heat_width=functools.partial(note_heat_width, record))
        if restore_owner else
        admission(m, budget=budget, artifacts=artifacts, phase=phase, measurements=measurements,
                  initial_workers=width, launch_load=load, start_state=True, transport_method='implicit-upwind',
                  observe_heat_width=functools.partial(note_heat_width, record)))
    with samples_saved(), guard.check3.forward(budget, [name for _, name in _stages(m)
                                      if name != 'actual-differential-geometry']), \
            admission_context as a:
        if worker_selection is not None:
            from atlas_tectonics._private.integration.parallel.interface_worker_selection import policy_from_selection
            pressure_workers = policy_from_selection(worker_selection, stage='pressure', keep_workers=False)['workers']
        else:
            pressure_workers = first_workers(m.InterfaceParallelPolicy, PARALLEL, load, 'pressure')
        record['pool_widths']['widths']['pressure'] = pressure_workers
        phase('reopen-adopted-successor-head')
        with ExitStack() as batch, ExitStack() as opened:
            # K9: include the reopen in the same sealed read batch as the advance.
            batch.enter_context(store.store_set.read_batch())
            if restore_owner:
                workflow = opened.enter_context(m.Workflow.open(store, expected_root['workflow_id'],
                    a.case['collar'], a.case['owner'], a.case['funding'], budget=budget))
                a.owner = workflow._exterior_owner
                _bind_record_scope(store, a.owner, budget)
                record['start_owner'] = 'restored-from-root'
            else:
                if a.owner is not None:
                    _bind_record_scope(store, a.owner, budget)
                workflow = opened.enter_context(m.Workflow.open(store, expected_root['workflow_id'],
                    a.case['collar'], a.case['owner'], a.case['funding'], budget=budget, exterior_owner=a.owner))
                record['start_owner'] = 'rebuilt-from-admission'
            found = published_root(workflow, store, a)
            # This private successor advances the reopened head, never the root snapshot.
            if a.owner is not None:
                a.owner._initial = None
            before = found.pop('inspect')
            record['root_reproduced'] = {name: found[name] for name in ROOT_IDENTITY}
            head = workflow._head
            parent, root_bytes = dict(head), workflow._root
            with output_proofs(store), query_checkpoints(a.heat_execution) as checkpoints:
                m.prepared_interval_driver.advance_prepared_interval(case=a.case, workflow=workflow, base=None,
                    s8_walls=s8_walls,
                    execution=a.heat_execution, guard=guard, record=record, save=save, artifacts=artifacts,
                    query_checkpoints=checkpoints, lineage=lineage, joined_module=m.joined,
                    ale_policy=SUCCESSOR_COMPARISON_ALE if worker_selection is None else None,
                    worker_selection=worker_selection, heat_pool_set=True,
                    reference_execution=a.reference_execution, launch_load=load)
                after = workflow.inspect()
                batch.close()
                save()
                return finish(workflow, before=before, after=after, parent=parent, root_bytes=root_bytes)


def _stages(m):
    return [(m.G.enclose_differential_ale, 'actual-differential-geometry'),
            (m.J.forward, 'actual-composed-heat-forward'), (m.J.I.F.LOW.solve, 'heat-low-predictor'),
            (m.J.I.F.FUNCTIONS.reconstruct, 'heat-certified-polygon-reconstruction'),
            # Written when a pass's workers cannot be used, before anything is computed in their place.
            (m.J.I.F.FUNCTIONS.PARALLEL.fell_back, 'heat-worker-fallback'),
            *_finish_stages(m), *_projection_stages(m), *_commit_stages(m)]


def _finish_stages(m):
    # Item 11 M (Runner, wind-down C): r9's finish marker now covers only the finish prefix; each call
    # inside it splits it, in call order. The closed guard runs only when the finish is closed.
    F = m.J.I.F.FINISH
    return [(F.finish, 'heat-conservative-finish'), (F.C.correct, 'heat-finish-correction'),
            (F.Q.closed_guard, 'heat-finish-closed-guard'), (F.I.issue, 'heat-finish-issue')]


def _projection_stages(m):
    # Observe the loaded calculator N5 actually calls; N4 keeps R's original alias.
    N = m.J.I.N
    numerical = getattr(N, 'NUMERICS', N.R)
    return [(N._project, 'heat-native-projection'), (N.R.verified_private, 'heat-projection-decode'),
            (numerical.calculate, 'heat-projection-exact')]


def _commit_stages(m):
    # Item 11 pressure-stage call inventory: the r9 IV1 log has
    # no marker between the projection's start and the committed endpoint (278.9 s). These calls run
    # once per interval, in this order, inside that window, so each later phase splits it. Observation
    # only: one phase write at each call's start, before any of its work. _r3_after_heat_checkpoint
    # exists only in a runtime built with the R3 heat-token transform; the run records the names observed.
    stages = [(m.J.I.HEAT_LEDGER.package_result, 'heat-result-packaging'),
              (m.J.CAS.save, 'heat-checkpoint-save')]
    if callable(getattr(m.Workflow, '_r3_after_heat_checkpoint', None)):
        stages.append((m.Workflow._r3_after_heat_checkpoint, 'heat-checkpoint-r3-checks'))
    return stages + [(m.J.finish, 'heat-exterior-finish'), (m.Workflow._publish, 'endpoint-store-publish')]


def _ticks(m):
    return [(m.G.component_volume_bounds, 'component_volume_queries'),
            (m.J.I.F.FUNCTIONS._face, 'heat_faces'),
            (m.J.I.F.FUNCTIONS.PARALLEL.completed, 'heat_faces_collected'),
            *_heat_ticks(m)]


def _heat_ticks(m):
    # Item 11 M: counters only. The two closed-guard counters observe the scan's nested functions, made
    # afresh at each call, through their one code object each; resolved through the loaded FINISH.Q.
    guard = m.J.I.F.FINISH.Q._guard
    return [(m.J.INDEXED.metric_identity, 'metric_identity_calls'),
            (SimpleNamespace(__code__=_closure(guard, 'certificate')), 'closed_guard_certificates'),
            (SimpleNamespace(__code__=_closure(guard, 'admissible')), 'closed_guard_admissible_tests')]


def _closure(fn, name):
    # Return exactly one direct nested code object; deeper functions do not match.
    # Tick registration supplies the observer probe without executing either closure.
    found = [code for code in fn.__code__.co_consts if type(code) is CodeType and code.co_name == name]
    return found[0]


# Opt-in replay operand: the closed graph of one requested interval, exactly as proposal preparation is given it.
# ATLAS_CLOSED_GRAPH_INTERVAL names that interval by the sequence of its committed endpoint; unset, nothing is held
# or written. The graph is held as its canonical bytes for the whole advance, so the capture is those bytes streamed
# to a compressed frame (atlas_shared.execution.byte_frames) after the endpoint is committed: no decode, no second
# graph, no uncompressed file. Only a weak reference is kept meanwhile, so nothing lives longer for it. The choice
# is by interval, not by process, so a run of one process an interval still writes one graph. The producer's commit
# is not adoption, so the frame is only staged here, under a name of this attempt alone; that name and the graph's
# digest go in this attempt's record, and adoption (reopen_fresh_restart.publish_closed_graph) gives the final name
# to the frame of exactly the attempt it adopted. Nothing here can stop an advance: every failure is a note in the record.
CLOSED_GRAPH_INTERVAL_ENV = 'ATLAS_CLOSED_GRAPH_INTERVAL'
_CLOSED_GRAPH = dict(held=None, error=None)


def hold_closed_graph(solution):
    _CLOSED_GRAPH.update(held=None, error=None)
    if not os.environ.get(CLOSED_GRAPH_INTERVAL_ENV):
        return
    try:
        import weakref
        _CLOSED_GRAPH['held'] = weakref.ref(solution.graph)
    except Exception as error:
        _CLOSED_GRAPH['error'] = '%s: %s' % (type(error).__name__, str(error)[:256])


def retain_closed_graph(artifacts, record, sequence, budget):
    """After commit. A capture that fails is a note in the record, never a failure of the interval."""
    wanted = os.environ.get(CLOSED_GRAPH_INTERVAL_ENV)
    held, problem = _CLOSED_GRAPH['held'], _CLOSED_GRAPH['error']
    _CLOSED_GRAPH.update(held=None, error=None)
    if not wanted or str(sequence) != wanted:
        return
    from atlas_shared.execution import profiling as TIMING
    try:
        from pathlib import Path
        from time import perf_counter
        from atlas_shared.execution import byte_frames
        if problem is not None:
            raise RuntimeError('the closed graph could not be held: '+problem)
        from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
        graph = None if held is None else held()
        if not LIVE_SPATIAL.has_bytes(graph):
            record['closed_graph_capture'] = dict(written=False, interval=sequence,
                reason='the closed graph is not held as bytes' if graph is not None else 'no closed graph was held')
            return
        # Threads: this run's own geometry pool width, whose workers have finished; one where none is recorded.
        # A first interval records it with the launch widths, a successor in its interface policy.
        width = ((record.get('pool_widths') or {}).get('widths') or {}).get('ale')
        if type(width) is not int:
            width = (record.get('ale_parallel_policy') or {}).get('workers')
        threads = max(1, min(os.cpu_count() or 1, width)) if type(width) is int else 1
        begun = perf_counter()
        from uuid import uuid4
        final = 'closed-graph-%s.json%s' % (wanted, byte_frames.SUFFIX)
        target = Path(artifacts)/('closed-graph-%s.staged-%s.json%s' % (wanted, uuid4().hex[:16], byte_frames.SUFFIX))
        with LIVE_SPATIAL.bytes_payload(graph, budget=budget) as payload, budget.reserve(
                byte_frames.scratch_bytes(threads), category='closed-graph-capture'):
            written = byte_frames.write(target, payload, threads=threads)
        record['closed_graph_capture'] = dict(written=True, interval=sequence, file=target.name,
            status='staged; published on adoption', publishes_as=final,
            graph_bytes=written['raw_bytes'], graph_sha256=written['raw_sha256'], stored_bytes=written['stored_bytes'],
            codec=written['codec'], seconds=round(perf_counter()-begun, 3), threads=threads,
            reader='atlas_shared.execution.byte_frames.read',
            stage='closed graph given to the spatial advance; written after commit')
    except Exception as error:
        record['closed_graph_capture'] = dict(written=False, interval=sequence,
                                              error='%s: %s' % (type(error).__name__, str(error)[:256]))
    finally:
        TIMING.checkpoint('closed-graph-capture-complete')


def _before_advance(*, D, J, budget, guard, artifacts, record, save, phase, store_limits,
                    receiving_capture, door_provenance=None, preheat_extra=None, save_after=False):
    from atlas_shared.execution import profiling as TIMING
    if door_provenance is not None:
        # Heat door record (design heat-finish-save-point-r1 part 1): FINISH's inputs written just before it runs.
        door = J.I.F.DOOR
        if TIMING.diagnostic_captures_enabled():
            door.folder, door.context, door.last = str(artifacts), {'execution_provenance': door_provenance}, None
        else:
            door.folder = door.context = door.last = None

    def before_advance(source, end_bounds, end_mesh, solution):
        TIMING.checkpoint('geometry-advance-arguments-and-cancel-control-complete')
        hold_closed_graph(solution)
        if getattr(end_mesh, 'is_compact', False):
            from atlas_tectonics._private.codecs.compact_restart_patch import inspect_compact_preadvance
            coverage = inspect_compact_preadvance(D.physical_control, end_mesh, solution.graph,
                end_bounds, J.R, budget, guard.check, artifacts, record, save)
        else:
            coverage = D.physical_control.inspect_preadvance(end_mesh, solution.graph,
                end_bounds, J.R, budget, guard.check, artifacts, record, save)
        duration = source.source_stage.source_audit.descriptor()['duration_s']
        gate = {'cells': coverage['cells'], 'faces': coverage['faces'], 'duration_s': duration,
                'coverage': coverage, 'absolute_residual_target': D.TARGET}
        if preheat_extra:
            gate.update(preheat_extra)
        record['preheat_gate'] = gate
        TIMING.checkpoint('geometry-and-pre-advance-coverage-complete')
        phase('current-physical-coverage-confirmed-before-advance')
        if TIMING.diagnostic_captures_enabled():
            receiving_capture.capture_certification(
                solution, end_bounds, record, output_directory=artifacts, limits=store_limits)
        if save_after:
            save()
    return before_advance


def _completed(*, D, J, meter, meter_policy, note, workflow, case, owner, execution_provenance,
               budget, record, phase, artifacts, receiving_capture,
               strict_heat_reports=False, record_door=False):
    def completed(result):
        store = workflow._store
        root_key = json.loads(workflow._root)['key']
        audit = result.collar.source_stage.source_audit
        record['completed_endpoint'] = {'workflow_id': workflow.workflow_id, 'root_key': root_key,
            'root_metadata': store.metadata(root_key), 'head_key': workflow._head['key'],
            'producer_pid': os.getpid(), 'store_limits': asdict(store.limits),
            'store_compression': asdict(store.compression),
            'collar_result_id': result.state.result_id, 'native_result_id': result.state.native_state.result_id,
            'exterior_state_id': result.exterior.state.state_id, 'source_audit_id': audit.result_id,
            'joined_heat_id': result.exterior._heat.result_id,
            'array_records': {'collar': D.snapshots(result.state.fields),
                'native': D.snapshots(result.state.native_state),
                'exterior': D.snapshots(result.exterior.state._snapshot), 'source_audit': D.snapshots(audit),
                'full_collar': D.arrays(result.state.arrays()),
                'spatial_audit': D.arrays(result.exterior.audit_arrays())},
            'preparation_ids': preparation_ids(case, owner),
            'execution_provenance': execution_provenance, 'sequence': workflow._head.get('sequence')}
        temperatures = result.exterior._heat._result.array('temperature_k')
        record['public_temperature_k'] = {'minimum': float(temperatures.min()),
            'maximum': float(temperatures.max()), 'count': int(temperatures.size),
            'array_sha256': sha256(temperatures.tobytes()).hexdigest()}
        note(record, 'heat_forward_memory', lambda: meter.record(budget, meter_policy))
        if strict_heat_reports:
            record['heat_first_pass'] = J.I.F.FUNCTIONS.PARALLEL.report()
            record['heat_low_predictor'] = J.I.F.LOW.report()
        else:
            note(record, 'heat_first_pass', lambda: J.I.F.FUNCTIONS.PARALLEL.report())
            note(record, 'heat_low_predictor', lambda: J.I.F.LOW.report())
        if record_door:
            door = J.I.F.DOOR
            record['heat_door'] = dict(door.last or {'written': False})
            door.folder = door.context = None
        from atlas_shared.execution import profiling as TIMING
        TIMING.checkpoint('heat-projection-and-endpoint-publication-complete')
        phase('actual-heat-endpoint-committed')
        if TIMING.diagnostic_captures_enabled():
            record['receiving_preimages'] = receiving_capture.capture(result,
                output_directory=artifacts, limits=asdict(workflow._store.limits))
        retain_closed_graph(artifacts, record, workflow._head.get('sequence'), budget)
    return completed
