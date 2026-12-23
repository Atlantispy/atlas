"""What a run may use, decided from a reading of the machine handed to it (machine_resources_monitor makes one): the
cores counted and each pool's width, the memory a start needs, and a run's memory limits; adaptive by default, or
manual from the one setting ATLAS_RESOURCES.

  unset or empty                     adaptive: the measured cores (or the ticket's booking), stepped down at launch
  adaptive,cores=6,memory_gib=12     adaptive under ceilings (either alone); a ceiling only lowers
  manual,cores=8,memory_gib=12       the set values, both needed; a stage may be named: manual,...,heat=8,ale=4

A bad value stops the run at launch. The driver uses the selected shared package and its checked loader.
Execution only: the decision here does not enter a scientific result.
SPDX-License-Identifier: AGPL-3.0-only
"""
import os

from atlas_shared.errors import AtlasError

GIB = 1 << 30
FLOOR_BYTES = GIB                            # the owner's free-memory floor
ALLOWANCE_BYTES = GIB                        # the owner's allowance beside it
RESERVE_BYTES = FLOOR_BYTES+ALLOWANCE_BYTES  # held back from every cap and every start
EARLIER_LIMITS = {'rss_bytes': 12 << 30, 'free_floor_bytes': GIB, 'logical_budget_bytes': 16 << 30}  # what a receipt
#                                            made before this gate says; no run is limited by them
SETTING = 'ATLAS_RESOURCES'
REMOVED = 'ATLAS_POOL_WIDTHS'
STAGES = ('admission', 'heat', 'ale', 'pressure')
BOOKED = 'RUNQ_TICKET_CORES'


class ResourcesRefused(ValueError, AtlasError):
    pass


def _count(text):
    return int(text) if text.isascii() and text.isdigit() and int(text) >= 1 else None


def setting(machine, environ=None):
    """The setting as given, checked against this reading: {given, mode, cores, memory_bytes, widths}. Refuses a
    malformed, repeated, unknown or below-one value; cores above the physical cores; memory above the machine's less
    the floor; a stage above the set cores; a stage named in adaptive mode; manual without both values; and the
    removed ATLAS_POOL_WIDTHS."""
    environ = os.environ if environ is None else environ
    if environ.get(REMOVED, '').strip():
        raise ResourcesRefused(f'{REMOVED} is removed: set {SETTING} (manual,cores=<n>,memory_gib=<n>,<stage>=<n>)')
    given = environ.get(SETTING, '')
    items = [item.strip() for item in given.split(',')] if given.strip() else ['adaptive']
    mode, values = items[0], {}
    if mode not in ('adaptive', 'manual'):
        raise ResourcesRefused(f'{SETTING}={given!r}: the first item is adaptive or manual')
    for item in items[1:]:
        name, sep, value = (part.strip() for part in item.partition('='))
        if not sep or name not in ('cores', 'memory_gib', *STAGES) or name in values or _count(value) is None:
            raise ResourcesRefused(f'{SETTING}: {item!r} is not <name>=<count of one or more>, once each, for a name '
                                   f'in cores, memory_gib, {", ".join(STAGES)}')
        values[name] = _count(value)
    cores, memory = values.pop('cores', None), values.pop('memory_gib', None)
    if cores is not None and cores > machine['physical_cores']:
        raise ResourcesRefused(f'{SETTING}: cores={cores} is above the {machine["physical_cores"]} physical cores')
    if memory is not None and memory*GIB > machine['total_bytes']-FLOOR_BYTES:
        raise ResourcesRefused(f'{SETTING}: memory_gib={memory} is above the machine\'s memory less the floor')
    if mode == 'manual' and (cores is None or memory is None):
        raise ResourcesRefused(f'{SETTING}: manual needs both cores and memory_gib')
    if mode == 'adaptive' and values:
        raise ResourcesRefused(f'{SETTING}: a stage is named only in manual mode')
    for name, width in values.items():
        if width > cores:
            raise ResourcesRefused(f'{SETTING}: {name}={width} is above the set cores {cores}')
    return {'given': given, 'mode': mode, 'cores': cores, 'memory_bytes': None if memory is None else memory*GIB,
            'widths': values}


def run_cores(machine, chosen, environ=None):
    """(cores, source): the count a run may use. Manual: the set cores. Adaptive: the ticket's booking where the
    queue gives one, else the measured physical cores, lowered by a ceiling."""
    if chosen['mode'] == 'manual':
        return chosen['cores'], 'set'
    booked = _count((os.environ if environ is None else environ).get(BOOKED, '').strip())
    cores, source = (booked, 'ticket booking') if booked else (machine['physical_cores'], 'measured')
    if chosen['cores'] is not None and chosen['cores'] < cores:
        return chosen['cores'], 'ceiling'
    return cores, source


def pool_ceiling(machine, chosen):
    """The widest pool allowed: the run's cores less one for the parent, at least one; a stage's set width above
    that raises it to that width."""
    return max(1, run_cores(machine, chosen)[0]-1, *chosen['widths'].values())


def step_down(ceiling, fits, floor=1):
    """The largest count from ceiling down to floor that fits, one at a time; floor - 1 if none."""
    while ceiling >= floor and not fits(ceiling):
        ceiling -= 1
    return max(ceiling, floor-1)


# Every pool keeps one core for its parent, which slept through the load sample. That core takes this much
# ambient load before a worker is given up: without it any load above zero refuses the last worker.
PARENT_CORE_ABSORBS = 0.5


def free_cores(machine, cores):
    """The cores counted less those the reading keeps busy (the monitor's rule) beyond what the parent's own core
    absorbs, never below none."""
    return max(0.0, cores-max(0.0, machine['busy_cores']-PARENT_CORE_ABSORBS))


def available_cores(machine, cores):
    """The machine's free cores capped by a booking or core ceiling."""
    return min(cores, free_cores(machine, machine['physical_cores']))


LAUNCHER_BYTES = 2 << 20    # a worker's launcher and console host, beside the worker itself


def under_guard(workers, worker_bytes, free_bytes):
    """Whether that many workers stay a floor under the run's resident-memory cap (limits(): free memory less the
    reserve). free_bytes is the free memory left once the parent's further growth is taken off."""
    return workers*(worker_bytes+LAUNCHER_BYTES) <= free_bytes-RESERVE_BYTES-FLOOR_BYTES


def _partition_kept(kept, target):
    """Split ``kept`` [(rss, is_idle), ...] in exact BatchParallelSession.kept order for ``target``."""
    count = len(kept)
    ended = set()
    for idx in range(count-1, -1, -1):
        if count-len(ended) <= target:
            break
        if kept[idx][1]:
            ended.add(idx)
    remaining = [idx for idx in range(count) if idx not in ended]
    surplus = max(0, len(remaining)-target)
    retiring = set()
    for idx in reversed(remaining):
        if not surplus:
            break
        if not kept[idx][1]:
            retiring.add(idx)
            surplus -= 1
    retained = [idx for idx in remaining if idx not in retiring]
    return retained, retiring, ended


def resource_room(*, available_bytes, worker_bytes, tree_rss_bytes=0, rss_cap_bytes=None,
                  kept=(), os_parent_growth_bytes=0, cap_parent_growth_bytes=0,
                  concurrent_bytes=0, ram_reserve_bytes=RESERVE_BYTES, exits_pending=False):
    """Single physical memory-room calculation across OS free RAM and a launch-fixed RSS cap.

    ``kept`` holds ``(rss_bytes, is_idle)`` entries in exact ``BatchParallelSession.kept`` order.
    Separates ``admit_open(t)`` (new starts/replacements/widening), ``fits_now(n)`` (keeping live
    ``n``), and ``shrink_fits(t)`` (ordered reverse-``kept`` shrink matching ``admit_workers``).
    """
    unit = worker_bytes+LAUNCHER_BYTES
    kept_items = tuple((max(0, int(rss)), bool(is_idle)) for rss, is_idle in kept)
    os_growth = max(0, os_parent_growth_bytes)
    cap_growth = max(0, cap_parent_growth_bytes)
    concurrent = max(0, concurrent_bytes)
    os_base = available_bytes-os_growth-concurrent
    os_room = os_base-RESERVE_BYTES
    os_admit_room = os_base-RESERVE_BYTES-FLOOR_BYTES
    os_reserve_room = os_base-ram_reserve_bytes
    cap_room = None if rss_cap_bytes is None else rss_cap_bytes-tree_rss_bytes-cap_growth-concurrent
    keep_need = sum(max(0, unit-rss) for rss, _ in kept_items)

    def _ok(need, os_limit, cap_limit):
        return need <= os_limit and (cap_limit is None or need <= cap_limit)

    def limiting(need=None):
        need = keep_need if need is None else need
        os_margin = os_room-need
        cap_margin = None if cap_room is None else cap_room-need
        if os_margin < 0 and (cap_margin is None or os_margin <= cap_margin):
            return 'available_ram'
        if cap_margin is not None and cap_margin < 0:
            return 'rss_cap'
        return None

    def fits_now(live_n):
        if live_n != len(kept_items):
            raise ValueError('fits_now requires the live worker count len(kept)')
        return _ok(keep_need, os_room, cap_room)

    def shrink_need(target):
        if target < 0:
            raise ValueError('nonnegative target required')
        if target >= len(kept_items):
            return keep_need
        retained, retiring, ended = _partition_kept(kept_items, target)
        return (sum(max(0, unit-kept_items[i][0]) for i in retained)
                + sum(max(0, unit-kept_items[i][0]) for i in retiring)
                - sum(kept_items[i][0] for i in ended))

    def shrink_fits(target):
        return _ok(shrink_need(target), os_room, cap_room)

    def open_need(target, *, with_launcher=True):
        if target < 0:
            raise ValueError('nonnegative target required')
        size = unit if with_launcher else worker_bytes
        if target >= len(kept_items):
            return sum(max(0, size-rss) for rss, _ in kept_items)+(target-len(kept_items))*size
        retained, retiring, _ = _partition_kept(kept_items, target)
        return (sum(max(0, size-kept_items[i][0]) for i in retained)
                + sum(max(0, size-kept_items[i][0]) for i in retiring))

    def admit_open(target):
        if target < 0 or exits_pending:
            return False
        need = open_need(target, with_launcher=True)
        need_no_launcher = open_need(target, with_launcher=False)
        return (need_no_launcher <= os_reserve_room
                and need <= os_admit_room
                and (cap_room is None or need <= cap_room))

    def admit_limiting(target):
        need = open_need(target, with_launcher=True)
        need_no_launcher = open_need(target, with_launcher=False)
        if need_no_launcher > os_reserve_room or need > os_admit_room:
            return 'available_ram'
        if cap_room is not None and need > cap_room:
            return 'rss_cap'
        return None

    def shrink_target(live_n):
        if live_n != len(kept_items):
            raise ValueError('shrink_target requires the live worker count len(kept)')
        if fits_now(live_n):
            return live_n, 'fit' if admit_open(live_n+1) else 'saturated', None
        target = max(0, step_down(live_n, shrink_fits, floor=1))
        limit = limiting(keep_need)
        if target == 0:
            return 0, 'zero_optional' if shrink_fits(0) else 'parent_pressure', limit
        return target, 'shrink', limit

    return {
        'unit_bytes': unit,
        'os_base_bytes': os_base,
        'os_room_bytes': os_room,
        'os_admit_room_bytes': os_admit_room,
        'cap_room_bytes': cap_room,
        'cap_admit_room_bytes': cap_room,
        'keep_need_bytes': keep_need,
        'fits_now': fits_now,
        'shrink_need': shrink_need,
        'shrink_fits': shrink_fits,
        'open_need': open_need,
        'admit_open': admit_open,
        'admit_limiting': admit_limiting,
        'shrink_target': shrink_target,
        'limiting_resource': limiting,
    }


def launch_width(machine, chosen, booking_bytes, reserve_bytes=0, stage=None):
    """A pool's width where it is launched. Manual: the stage's set width, else the set cores less one, not stepped
    down. Adaptive: the run's cores less one, stepped down until the machine's free cores (no more than the run's
    cores) hold the workers and the parent and
    free memory (at most a memory ceiling and the reserve) holds each worker's booking beside the reserve; at least
    one, and the workers a floor under the run's memory cap. A pool's own dispatch gate steps it down again in
    either mode."""
    cores, _ = run_cores(machine, chosen)
    if chosen['mode'] == 'manual':
        return chosen['widths'].get(stage) or max(1, cores-1)
    # The load was read across the whole machine before this run had a pool, so it is other work: it is taken
    # off the machine's cores, and the run's cores are a ceiling on what is left. Taking it off a booking or a
    # ceiling instead counts that other work as if it all ran inside this run's share (#126).
    free, memory = available_cores(machine, cores), machine['available_bytes']
    if chosen['memory_bytes'] is not None:
        memory = min(memory, chosen['memory_bytes']+RESERVE_BYTES)
    return max(1, step_down(cores-1, lambda n: free >= n+1 and memory >= n*booking_bytes+reserve_bytes
                            and under_guard(n, booking_bytes, memory)))


def start_need(peak):
    """The free memory a start waits for, in exact bytes: its predicted peak, a fifth of it again (rounded up), the
    floor and the allowance."""
    return peak + -(-peak//5) + RESERVE_BYTES


def memory_limits(mode, available_bytes, total_bytes, memory_bytes=None):
    """(cap, ledger) of a run's memory. The cap: in adaptive mode the free memory less the reserve, no more than a
    ceiling; in manual mode the set memory. The ledger: the machine's memory, in either mode."""
    if mode == 'manual':
        cap = memory_bytes
    else:
        cap = available_bytes-RESERVE_BYTES
        cap = cap if memory_bytes is None else min(cap, memory_bytes)
    return cap, total_bytes


def limits(machine, chosen, predicted_peak):
    """A start's memory side, for its decision: the entries the cap is computed from and the cap, floor and ledger.
    Refuses a cap below the predicted peak and its fifth: the run would stop mid-way instead of at the start."""
    cap, ledger = memory_limits(chosen['mode'], machine['available_bytes'], machine['total_bytes'],
                                chosen['memory_bytes'])
    if cap < predicted_peak + -(-predicted_peak//5):
        raise ResourcesRefused(f'the memory cap {cap} bytes is below the predicted peak {predicted_peak} bytes and '
                               'its fifth: refused at the start')
    return {'mode': chosen['mode'], 'setting': chosen['given'], 'memory_bytes': chosen['memory_bytes'],
            'available_bytes': machine['available_bytes'], 'total_bytes': machine['total_bytes'],
            'rss_bytes': cap, 'free_floor_bytes': FLOOR_BYTES, 'logical_budget_bytes': ledger}


def check_limits(entries):
    """True where a decision's cap, floor and ledger are this gate's arithmetic on its own entries."""
    try:
        cap, ledger = memory_limits(entries['mode'], entries['available_bytes'], entries['total_bytes'],
                                    entries['memory_bytes'])
        return (entries['rss_bytes'], entries['free_floor_bytes'], entries['logical_budget_bytes']) == (
            cap, FLOOR_BYTES, ledger) and type(cap) is int and cap > 0
    except (KeyError, TypeError):
        return False


def cap_bound(total_bytes):
    """The most any run's cap may be: the machine's memory less the floor, the most a tree could hold."""
    return total_bytes-FLOOR_BYTES


def widths_record(machine, chosen, widths):
    """The launch's record of widths: the setting as given, the mode, the cores counted and where they came from,
    and each stage's width."""
    cores, source = run_cores(machine, chosen)
    return {'setting': chosen['given'], 'mode': chosen['mode'], 'cores': cores, 'cores_source': source,
            'widths': dict(widths)}
