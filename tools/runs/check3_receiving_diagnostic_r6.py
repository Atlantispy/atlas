"""CHECK3 journal reader r6 = r5 (ae485a7e) with a forward window of no reconstruction call accepted (#91 Slice 2b):
every heat call of such a step took its saved LOW and HIGH views, and the caller (iv1_chain.check_pool) requires
the kernel's record of that. Every other rule is r5's.
Was: CHECK3 journal reader r5 = r4 (a1d71a3d) without the source binding (decision 1954): no recorder source in
the journal header, no reached source rows and no expected source or recorder arguments. Was: CHECK3 journal reader r4 = r3 (2a82ecf9) with equal reread-bracket stamps accepted (decision 448: the clock
ticks every ~15.6 ms; sequence numbers prove the order). Was: CHECK3 journal reader r3 = r2 (d97d45a0) with neutral output (decision 68): status RECORDED plus the measured
values; the comparison is a measured fact (True, False, or None when the reread group cannot decide it). Same rules.

Caller must independently authenticate final guard/producer records and the selected
manifest/runtime/source set. This module does not authorise a request or finality.
"""
from hashlib import sha256
from datetime import datetime, timedelta
import json
from pathlib import Path

FLOOR = 5368709120
SCHEMA = 'atlas.check3.recording.r1'
CLOCK = 'time.monotonic_ns; same-host system monotonic clock'


def require(condition, message):
    if not condition:
        raise ValueError('CHECK3 evidence refused: '+message)


def timestamp(value):
    require(type(value) is dict and set(value) == {'monotonic_ns', 'utc'}, 'source timestamp shape')
    number = value['monotonic_ns']
    require(type(number) is int and number >= 0 and type(value['utc']) is str, 'source clock value')
    try:
        utc = datetime.fromisoformat(value['utc'])
    except ValueError:
        require(False, 'source UTC timestamp')
    require(utc.utcoffset() == timedelta(0), 'source UTC clock label')
    return number


def journal(ref, *, expected_clock):
    require(set(ref) == {'path', 'sha256', 'records', 'complete', 'schema'}, 'journal reference shape')
    require(ref['complete'] is True and ref['schema'] == SCHEMA, 'incomplete journal')
    require(expected_clock == CLOCK, 'selected source clock contract')
    digest, count, footer = sha256(), 0, None
    with Path(ref['path']).open('rb') as stream:
        for raw in stream:
            require(len(raw) <= 1048576 and raw.endswith(b'\n'), 'record size/newline')
            digest.update(raw)
            row = json.loads(raw)
            require(type(row) is dict, 'journal row object')
            require(type(row.get('sequence')) is int and row['sequence'] == count, 'entry gap/order')
            require(footer is None, 'records after footer')
            if count == 0:
                require(set(row) == {'sequence', 'kind', 'schema', 'binding', 'clock'}
                        and row['kind'] == 'header' and row['schema'] == SCHEMA,
                        'exact first journal header/schema')
                require(row['clock'] == expected_clock, 'header source clock')
            else:
                require(row.get('kind') != 'header', 'duplicate journal header')
            if row['kind'] == 'footer':
                require(set(row) == {'sequence', 'kind', 'complete', 'time'}, 'footer shape')
                timestamp(row['time'])
                footer = row
            count += 1
            yield row
    require(count >= 2 and count == ref['records'] and digest.hexdigest() == ref['sha256'], 'journal count/hash')
    require(footer is not None and footer['complete'] is True, 'missing complete footer')


def evaluate(producer_ref, sample_ref, guard, *, expected_nonce, expected_parent,
             expected_heat_phases, expected_clock):
    """Return sampled result only; exact upstream binding arguments are mandatory.

    expected_heat_phases comes from the selected driver stage route.
    guard must be the authenticated actual final guard receipt, not self-report.
    expected_clock binds the recorder's clock to the selected same-host runtime.
    """
    require(guard.get('nonce') == expected_nonce and guard.get('parent') == expected_parent,
            'independent guard binding')
    require(guard.get('status') == 'STOPPED' and guard.get('workload_exit_confirmed') is True
            and guard.get('workload_exit_code') == 0
            and guard.get('cleanup') == {'remaining': [], 'action_errors': []}, 'terminal whole-tree finality')
    require(guard.get('check3_samples') == sample_ref, 'guard sample journal binding')
    require(expected_heat_phases and len(set(expected_heat_phases)) == len(expected_heat_phases),
            'selected heat phase inventory')
    phases, begins, brackets = [], {}, []
    calls, state, committed, forward_start, forward_end = 0, 'before', None, None, None
    reread_seen = False
    last_ns = -1
    for row in journal(producer_ref, expected_clock=expected_clock):
        kind = row['kind']
        if kind == 'header':
            require(row['binding'] == {'nonce': expected_nonce, 'parent': expected_parent}, 'producer binding')
        elif kind == 'forward-begin':
            require(state == 'before', 'forward begin scope/order')
            state, forward_start = 'open', timestamp(row['time'])
            require(row['selected_heat_phases'] == expected_heat_phases, 'heat inventory differs')
        elif kind == 'forward-end':
            require(state == 'open' and not begins and len(brackets) == 1 and committed is not None,
                    'forward end scope/nesting')
            require(row['complete'] is True and type(row['calls']) is int and row['calls'] == calls,
                    'incomplete forward scope')
            state, forward_end = 'ended', timestamp(row['time'])
        elif kind == 'reconstruction-entry':
            require(state == 'open' and not begins and committed is None, 'entry outside active heat forward window')
            calls += 1
            require(type(row['call']) is int and row['call'] == calls
                    and row['minimum_bytes'] == FLOOR and row['passed'] is True,
                    'missing/refused call entry')
            for name, counter in (('physical', 'psutil.virtual_memory().available'),
                                  ('forward_ledger', 'actual forward WorkBudget.available_bytes')):
                value = row[name]
                require(value['counter'] == counter and value['units'] == 'bytes'
                        and type(value['value']) is int and value['value'] >= FLOOR, 'typed entry conjunction')
            before = timestamp(row['before'])
            physical_at = timestamp(row['physical']['time'])
            ledger_at = timestamp(row['forward_ledger']['time'])
            require(last_ns <= before <= physical_at <= ledger_at, 'entry counter/time ordering')
            last_ns = ledger_at
        elif kind == 'phase':
            require(not (row['name'].startswith('heat-') or row['name'] == 'actual-composed-heat-forward')
                    or row['name'] in expected_heat_phases, 'unselected observed heat phase')
            at = timestamp(row['time'])
            if state == 'open':
                phases.append((at, row['name']))
                if row['name'] == 'actual-heat-endpoint-committed':
                    require(committed is None and not reread_seen, 'committed endpoint phase order')
                    committed = at
        elif kind == 'reread-begin':
            require(state == 'open' and committed is not None and not begins and not reread_seen,
                    'reread nested forward scope/order')
            require(type(row['bracket']) is int and row['bracket'] > 0
                    and row['operation'] == 'producer-re-read-after-publication',
                    'reread begin')
            begins[row['bracket']] = timestamp(row['time'])
            reread_seen = True
        elif kind == 'reread-end':
            require(state == 'open' and row['completed'] is True and type(row['bracket']) is int
                    and row['bracket'] in begins, 'incomplete reread')
            brackets.append((begins.pop(row['bracket']), timestamp(row['time'])))
        elif kind == 'footer':
            require(state == 'ended', 'footer before complete forward window')
        elif kind != 'footer':
            require(False, 'unknown producer record')
        if 'time' in row:
            now = timestamp(row['time'])
            require(now >= last_ns, 'producer monotonic order')
            last_ns = now
    require(state == 'ended' and forward_start < committed < forward_end,
            'complete nonempty forward entry set')
    require(not begins and len(brackets) == 1, 'reread coverage')
    require(all(a <= b for a, b in brackets), 'reread bracket ordering')   # r4: equal stamps, order by sequence
    require(phases, 'missing actual phases')
    # Attribution uses exact producer marker times, not a stale control-file label.
    # A sample must fit wholly in one interval. Crossing samples are counted/excluded.
    intervals = [(at, min(phases[i+1][0] if i+1 < len(phases) else forward_end, committed), name)
                 for i, (at, name) in enumerate(phases)]
    groups = {name: dict(samples=0, sampled_peak_tree_rss_bytes=None, first_ns=None,
                         last_ns=None, maximum_sample_gap_ns=0) for name in ('heat', 'reread')}
    total, excluded, previous_end, max_gap = 0, 0, None, 0
    for row in journal(sample_ref, expected_clock=expected_clock):
        if row['kind'] == 'header':
            binding = row['binding']
            require(set(binding) == {'nonce', 'configured_interval_seconds', 'membership', 'metric'}
                    and binding['nonce'] == expected_nonce
                    and binding['configured_interval_seconds'] == guard['sample_interval']
                    and binding['membership'] == 'same Windows job exact member handles; guardian excluded'
                    and binding['metric'] == 'RESOURCE_DIAGNOSTICS.sample_job.process_tree_rss_bytes',
                    'same sampler metric/cadence')
            continue
        if row['kind'] == 'footer':
            require(previous_end is None or timestamp(row['time']) >= previous_end, 'sample footer clock/order')
            continue
        require(row['kind'] == 'job-sample', 'unknown sample record')
        total += 1
        require(type(row['sample']) is int and row['sample'] == total, 'sample sequence gap')
        a, b = row['before_ns'], row['after_ns']
        require(type(a) is int and type(b) is int and a <= b
                and (previous_end is None or a >= previous_end), 'sample clock/order')
        if previous_end is not None:
            max_gap = max(max_gap, a-previous_end)
        previous_end = b
        members = row['members']
        identities = [(x['pid'], x['created_ticks']) for x in members]
        require(len(identities) == len(set(identities)) == row['process_count']
                and all(type(x['rss_bytes']) is int and x['rss_bytes'] >= 0 for x in members)
                and row['process_tree_rss_bytes'] == sum(x['rss_bytes'] for x in members), 'exact member RSS')
        names = [name for start, end, name in intervals if start <= a and b <= end]
        hit = []
        if len(names) == 1 and names[0] in expected_heat_phases:
            hit.append('heat')
        if any(start <= a and b <= end for start, end in brackets):
            hit.append('reread')
        require(len(hit) <= 1, 'heat/reread attribution overlaps')
        if hit:
            require((expected_parent['pid'], expected_parent['created_ticks']) in identities,
                    'eligible sample lacks exact registered parent')
        if not hit:
            excluded += 1
        for name in hit:
            group = groups[name]
            if group['last_ns'] is not None:
                group['maximum_sample_gap_ns'] = max(group['maximum_sample_gap_ns'], a-group['last_ns'])
            group['first_ns'] = a if group['first_ns'] is None else group['first_ns']
            group['last_ns'] = b
            group['samples'] += 1
            old = group['sampled_peak_tree_rss_bytes']
            group['sampled_peak_tree_rss_bytes'] = max(old or 0, row['process_tree_rss_bytes'])
    require(type(guard['samples']) is int and guard['samples'] > 0 and total == guard['samples'],
            'sample completeness')
    # r2 rule (decision 47): a reread group of fewer than 2 samples, or a reread bracket shorter than one sampling
    # interval, bounds the reread peak only from below, so it cannot decide the comparison (recorded as None).
    reread_ns = brackets[0][1] - brackets[0][0]
    interval_ns = round(guard['sample_interval'] * 1_000_000_000)
    heat, reread = groups['heat'], groups['reread']
    decidable = heat['samples'] > 0 and reread['samples'] >= 2 and reread_ns >= interval_ns
    measured = dict(heat_peak_tree_rss_bytes=heat['sampled_peak_tree_rss_bytes'], heat_samples=heat['samples'],
        reread_peak_tree_rss_bytes=reread['sampled_peak_tree_rss_bytes'], reread_samples=reread['samples'],
        reread_bracket_ns=reread_ns, sample_interval_ns=interval_ns, comparison_decidable=decidable,
        heat_peak_below_reread_peak=(heat['sampled_peak_tree_rss_bytes'] < reread['sampled_peak_tree_rss_bytes']
                                     if decidable else None))
    return dict(schema='atlas.check3.sampled-result.r2', status='RECORDED', measured=measured,
        entries=calls, selected_heat_phases=expected_heat_phases, groups=groups,
        total_samples=total, excluded_boundary_or_other_samples=excluded,
        maximum_guard_gap_ns=max_gap, configured_interval_seconds=guard['sample_interval'],
        sampled_only=True, continuous_peak_guarantee=False, scientific_acceptance=False)
