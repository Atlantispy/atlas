"""Worker ceilings chosen at launch (coordinator, 16 Oct 2026; revised 20 Nov 2026).

The ceiling is the run's cores less one for the parent, as resources_gate counts them: the set or
ceiling cores of ATLAS_RESOURCES, else the queue ticket's booking, else the measured physical cores.

From interval 2 on, the count steps down one at a time from that ceiling until it fits the
measured parent footprint by the interface policy's own admission formula
(integration_parallel_selection's _resources, evaluated here at launch with the parent's
measured peaks):

- cores: free physical cores >= n + 1 (the parent keeps one core beside its workers); in set (manual)
  mode more than one set core, whatever the processor load;
- memory: available physical memory - the parent's measured real peak
  >= n x per-worker booking + policy.ram_reserve_bytes;
- budget: the parent's fixed storage + n x (per-worker booking + one raw result)
  <= policy.budget_fraction x (logical budget - the parent's measured logical peak).

It never goes below one. Interval 1, with no measured parent, takes the ceiling bounded by
free memory per worker (first_interval_workers). The policy still steps down at dispatch,
to serial only when it cannot keep one worker beside the parent. Execution only: no
equation, tolerance, record or result depends on it.
"""
ALE_CHILD_BYTES = 320 << 20
SCHEMA = 'atlas.interface-worker-selection.v1'
PARENT_FIXED_EXTRA = 8192    # the planner's fixed term beside PARENT_STORAGE (its node term is not known at launch)


def first_interval_workers(policy, load=None, stage=None):
    """Interval 1 (no measured parent): the gate's launch width for the stage, a worker counted at the stored
    largest peak of an interface pool's worker, else at the policy's booking, beside the policy's reserve."""
    from atlas_tectonics.integration.parallel import dispatch as dispatch
    from atlas_shared.machine import resources_monitor as MON
    from atlas_shared.machine import resources_gate as RG
    machine, times = MON.reading(load), MON.Timings()
    peak = max(times.peak((family, 'worker', 'peak')) or 0 for family in ('interface', 'wall'))
    return RG.launch_width(machine, RG.setting(machine), peak or policy.child_bytes+dispatch.CHILD_BASELINE,
                           policy.ram_reserve_bytes, stage)


def _fits(workers, *, booking, raw, fixed, policy, parent, machine, logical_budget_bytes,
          cores=None, available_bytes=None, mode='adaptive', rss_cap_bytes=None,
          worker_bytes=None, tree_rss_bytes=0, current_rss_bytes=None):
    from atlas_shared.machine.resources_gate import available_cores, resource_room
    cores = machine['physical_cores'] if cores is None else cores
    available = machine['available_bytes'] if available_bytes is None else available_bytes
    free_cores = available_cores(machine, cores)
    free_budget = logical_budget_bytes-parent['logical_peak_bytes']
    if tree_rss_bytes is None:
        return ({'cores': cores > 1 if mode == 'manual' else free_cores >= workers+1,
                 'memory': False,
                 'budget': fixed+workers*(booking+raw) <= policy.budget_fraction*free_budget},
                {'free_cores': round(free_cores, 2), 'free_memory_bytes': None,
                 'cap_room_bytes': None, 'free_budget_bytes': free_budget})
    current_rss = 0 if current_rss_bytes is None else current_rss_bytes
    os_parent_growth = max(0, parent['real_peak_bytes']-current_rss)
    phase_peak = parent.get('phase_parent_peak_bytes')
    cap_parent_growth = 0 if phase_peak is None else max(0, phase_peak-current_rss)
    physical_worker = booking if worker_bytes is None else worker_bytes
    room = resource_room(
        available_bytes=available,
        worker_bytes=physical_worker,
        tree_rss_bytes=tree_rss_bytes,
        rss_cap_bytes=rss_cap_bytes,
        os_parent_growth_bytes=os_parent_growth,
        cap_parent_growth_bytes=cap_parent_growth,
        ram_reserve_bytes=policy.ram_reserve_bytes,
    )
    free_memory = room['os_base_bytes']
    checks = {'cores': cores > 1 if mode == 'manual' else free_cores >= workers+1,
              'memory': room['admit_open'](workers),
              'budget': fixed+workers*(booking+raw) <= policy.budget_fraction*free_budget}
    return checks, {'free_cores': round(free_cores, 2), 'free_memory_bytes': free_memory,
                    'cap_room_bytes': room['cap_room_bytes'], 'free_budget_bytes': free_budget}


def select(*, policy_type, child_baseline_bytes, parent_storage_bytes, raw_result_bytes, parent, machine,
           logical_budget_bytes, ceiling=None, cores=None, available_bytes=None, mode='adaptive',
           rss_cap_bytes=None, worker_bytes=None, tree_rss_bytes=0, current_rss_bytes=None):
    """The interface worker ceiling and the record run.json keeps.

    parent: {'real_peak_bytes', 'logical_peak_bytes'} plus optional phase-scoped
    'phase_parent_peak_bytes' (the previous interval's run record). machine:
    {'physical_cores', 'logical_cpus', 'load_percent', 'available_bytes'}, measured at launch.
    """
    for name in ('real_peak_bytes', 'logical_peak_bytes'):
        if type(parent.get(name)) is not int or parent[name] < 0:
            raise ValueError('measured parent footprint required: '+name)
    phase_peak = parent.get('phase_parent_peak_bytes')
    if phase_peak is not None and (type(phase_peak) is not int or phase_peak < 0):
        raise ValueError('measured phase parent peak must be nonnegative integer or None')
    for name in ('physical_cores', 'logical_cpus', 'available_bytes'):
        if type(machine.get(name)) is not int or machine[name] < 1:
            raise ValueError('measured machine resources required: '+name)
    if not 0 <= machine.get('load_percent', -1) <= 100:
        raise ValueError('measured CPU load percentage required')
    if not 0 <= machine.get('busy_cores', -1) <= machine['logical_cpus']:
        raise ValueError('measured busy cores required')
    if cores is not None and (type(cores) is not int or cores < 1):
        raise ValueError('counted cores required')
    if available_bytes is not None and (type(available_bytes) is not int or available_bytes < 0):
        raise ValueError('effective available memory required')
    cores = machine['physical_cores'] if cores is None else cores
    effective_available = machine['available_bytes'] if available_bytes is None else available_bytes
    policy = policy_type()
    booking = policy.child_bytes+child_baseline_bytes
    physical_worker = policy.child_bytes+(128 << 20) if worker_bytes is None else worker_bytes
    fixed = parent_storage_bytes+PARENT_FIXED_EXTRA
    options = {'booking': booking, 'raw': raw_result_bytes, 'fixed': fixed, 'policy': policy, 'parent': parent,
               'machine': machine, 'logical_budget_bytes': logical_budget_bytes, 'cores': cores,
               'available_bytes': effective_available, 'mode': mode, 'rss_cap_bytes': rss_cap_bytes,
               'worker_bytes': physical_worker, 'tree_rss_bytes': tree_rss_bytes,
               'current_rss_bytes': current_rss_bytes}
    from atlas_shared.machine.resources_gate import step_down
    ceiling = max(1, machine['physical_cores']-1 if ceiling is None else ceiling)
    tried = []

    def fits(n):
        tried[1:] = [_fits(n, **options)]    # the first count's checks and the last's
        return all(tried[-1][0].values())

    chosen = max(1, step_down(ceiling, fits, floor=1))
    checks, free = tried[-1]
    if all(checks.values()):
        reason = f'{chosen} of a ceiling of {ceiling} fit the measured parent footprint by the policy formula'
        if mode == 'manual' and chosen < ceiling:
            reason += f'; {ceiling} requested, refused by: ' + ', '.join(name for name, ok in tried[0][0].items() if not ok)
    else:
        reason = 'one: no count fits: ' + ', '.join(name for name, ok in checks.items() if not ok)
    return {'schema': SCHEMA, 'chosen': chosen, 'selected': chosen, 'ceiling': ceiling, 'reason': reason,
            'per_worker_booked_bytes': booking,
            'per_worker_physical_bytes': physical_worker,
            'checks': {str(chosen): checks}, 'free_at_launch': free,
            'inputs': {'parent': dict(parent), 'machine': dict(machine), 'cores': cores,
                       'effective_available_bytes': effective_available,
                       'rss_cap_bytes': rss_cap_bytes,
                       'phase_parent_peak_bytes': phase_peak,
                       'logical_budget_bytes': logical_budget_bytes,
                       'child_bytes': policy.child_bytes, 'child_baseline_bytes': child_baseline_bytes,
                       'raw_result_bytes': raw_result_bytes, 'fixed_bytes': fixed,
                       'ram_reserve_bytes': policy.ram_reserve_bytes, 'budget_fraction': policy.budget_fraction},
            'scope': 'execution only; the policy still cuts per plan at dispatch'}


def select_composed(*, parent, logical_budget_bytes, rss_cap_bytes=None):
    """select() against the composed runtime's policy and constants, with the machine measured now."""
    from atlas_tectonics.integration.parallel import dispatch as dispatch
    from atlas_shared.machine import resources_monitor as MON
    from atlas_shared.machine import resources_gate as RG
    from atlas_tectonics.integration.parallel.results import raw_capacity
    from atlas_tectonics.integration.parallel.selection import (
        ALE_DEFAULT_POLICY,
        stage_worker_ceiling,
    )
    initial = MON.reading()
    series = MON.load_series(initial['load_percent'])
    machine = MON.reading(load=series['median_percent'])
    chosen_setting = RG.setting(machine)
    host, source = RG.run_cores(machine, chosen_setting)
    ceiling = stage_worker_ceiling(chosen_setting, host, 'ale')
    if rss_cap_bytes is not None:
        rss_cap = rss_cap_bytes
    elif chosen_setting['mode'] == 'manual' and chosen_setting['memory_bytes'] is not None:
        rss_cap = chosen_setting['memory_bytes']
    else:
        rss_cap = None
    times = MON.Timings()
    worker_bytes = (times.peak(('interface', 'worker', 'peak'))
                    or max(ALE_DEFAULT_POLICY.child_bytes+(128 << 20),
                           times.peak(('wall', 'worker', 'peak')) or 0))
    rss = MON.process_rss()
    current_rss, tree_rss = (None, None) if rss is None else rss
    # The ALE stage's own booking, as policy_from_selection(stage='ale') and the runtime gate apply it.
    result = select(policy_type=lambda: ALE_DEFAULT_POLICY, child_baseline_bytes=dispatch.CHILD_BASELINE,
                    parent_storage_bytes=dispatch.PARENT_STORAGE, raw_result_bytes=raw_capacity(0), parent=parent,
                    machine=machine, logical_budget_bytes=logical_budget_bytes, ceiling=ceiling, cores=host,
                    available_bytes=machine['available_bytes'], mode=chosen_setting['mode'],
                    rss_cap_bytes=rss_cap, worker_bytes=worker_bytes, tree_rss_bytes=tree_rss,
                    current_rss_bytes=current_rss)
    if chosen_setting['mode'] == 'manual':    # the pressure pass admits workers from its own width, not this count
        result['stage_widths'] = {'pressure': stage_worker_ceiling(chosen_setting, host, 'pressure')}
    result['ceiling_source'] = source
    result['load_series'] = series
    return result


PARENT_SELECTION_SCHEMA = 'atlas.parent-measured-interface-workers.v1'


def policy_from_selection(selection, *, stage='ale', keep_workers=True):
    """Consume the runner's authenticated parent measurement, never a bare worker override."""
    decision = selection['decision']
    inputs = decision['inputs']
    parent = inputs['parent']
    rss_cap = inputs.get('rss_cap_bytes')
    phase_peak = inputs.get('phase_parent_peak_bytes', parent.get('phase_parent_peak_bytes'))
    return {
        'mode': 'auto',
        'workers': decision.get('stage_widths', {}).get(stage, decision['chosen']),
        'keep_workers': keep_workers,
        'stage': stage,
        **({'child_bytes': ALE_CHILD_BYTES} if stage == 'ale' else {}),
        'parent_peaks': (parent['real_peak_bytes'], parent['logical_peak_bytes']),
        **({'rss_cap_bytes': rss_cap} if rss_cap is not None else {}),
        **({'phase_parent_peak_bytes': phase_peak} if phase_peak is not None else {}),
    }
