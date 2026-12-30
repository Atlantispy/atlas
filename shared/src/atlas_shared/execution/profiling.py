"""Opt-in WP19 timing at existing stage/sub-stage checkpoints, with optional small rows between them.

The measured scope is the selected workload, excluding guardian startup and
outer finalisation. Wall and process CPU clocks describe the parent process.
Step peaks use overlapping guardian samples when available, excluding the guardian.
Events stream to a bounded exclusive file. Diagnostic errors disable recording
without replacing a scientific result, cancellation or exception. No polling
thread, query hook, guard.check wrapper or workload payload capture is used.

A caller with many small records takes a row writer from ``Recorder.channel``.
Its rows wait in memory and go out together as 'rows' lines at the next
checkpoint, at the close or when the caller calls ``flush``, so a caller does
that outside whatever it times. Rows leave the last sixteenth of the file to
the checkpoints; from the first one that does not fit, all are dropped and
counted.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial, wraps
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import time

from atlas_shared.execution import save_points


SCHEMA = 'atlas.dev-stage-timing.events.v1'
FILENAME = 'dev-stage-timing.jsonl'
MAX_LINE_BYTES = 16 << 10
MAX_FILE_BYTES = 256 << 20
MAX_NAMES = 256
WORKSPACE_BYTES = 256 << 10
ROW_BYTES = MAX_LINE_BYTES-256    # rows of one line, beside the line's own fields
# The workspace holds a quarter of waiting rows, an eighth above it for pauses and one long row, a quarter
# of texts, and the copies of the one line being written. Each row or text is charged with its Python object.
ROW_SPACE = TEXT_SPACE = WORKSPACE_BYTES//4
ROW_OBJECT, TEXT_OBJECT = 64, 256
MODE = 'completed_subsection_checkpoints_and_rows'
_CURRENT = ContextVar('atlas_dev_stage_timing', default=None)


class Recorder:
    def __init__(self, directory, record, *, metadata=None, budget=lambda: None,
                 clock=time.perf_counter_ns, cpu=time.process_time_ns,
                 memory=None, max_bytes=MAX_FILE_BYTES, samples_path=None, monotonic_ns=time.monotonic_ns):
        if type(max_bytes) is not int or not MAX_LINE_BYTES <= max_bytes <= MAX_FILE_BYTES:
            raise ValueError('bounded diagnostic file size required')
        self.record, self.budget = record, budget
        self.clock, self.cpu = clock, cpu
        self.memory = memory
        self.process = None
        self.start_wall, self.start_cpu = clock(), cpu()
        self.monotonic_ns, self.samples_path = monotonic_ns, samples_path
        self.start_mono = monotonic_ns()
        self.steps, self.boundaries = [], [self.start_mono]
        self.step_wall = self.step_cpu = 0
        self.previous_wall = self.previous_cpu = 0
        self.seq = self.bytes = 0
        self.names = set()
        self.reservation = None
        # Rows wait here encoded, in the order they were made; after the first dropped row none is kept.
        self.rows, self.row_bytes, self.dropped, self.channels = [], 0, 0, 0
        self.texts, self.text_bytes, self.text_count, self.collecting = {}, 0, 0, None
        self.active, self.max_bytes = True, max_bytes
        self.path = Path(directory)/FILENAME
        self.stream = self.path.open('xb', buffering=0)
        self.record['dev_stage_timing'] = dict(enabled=True, status='RECORDING',
            path=str(self.path), schema=SCHEMA,
            mode=MODE, cpu_scope='parent_process', file_cap_bytes=max_bytes,
            memory_scope='checkpoint observations; guardian owns sampled whole-tree evidence')
        try:
            metadata = {} if metadata is None else metadata
            if (type(metadata) is not dict or len(metadata) > 16 or
                    any(type(k) is not str or len(k) > 64 or
                        type(v) not in (str, int, bool, type(None)) or
                        (isinstance(v, str) and len(v) > 256) for k, v in metadata.items())):
                raise ValueError('bounded scalar timing metadata required')
            self.record['dev_stage_timing']['measured_scope'] = metadata.get('measured_scope', 'run_prepared_restart')
            self._emit('session_start', stamp=(0, 0), schema=SCHEMA, pid=os.getpid(),
                       phase='startup', metadata=metadata, rows_present=True)
        except Exception:
            self.stream.close()
            raise
        if self.active:
            gc.callbacks.append(self._collection)

    def _stop_rows(self):
        if self._collection in gc.callbacks:
            gc.callbacks.remove(self._collection)

    def _disable(self, error):
        self.active = False
        self._stop_rows()
        self.record['dev_stage_timing'].update(status='INCOMPLETE',
            error=type(error).__name__+': '+str(error)[:256], events=self.seq, bytes=self.bytes)
        try:
            self.stream.close()
        except Exception:
            pass
        self._release()

    def _release(self):
        reservation, self.reservation = self.reservation, None
        if reservation is not None:
            try:
                reservation.__exit__(None, None, None)
            except Exception as error:
                self.record['dev_stage_timing'].update(status='INCOMPLETE',
                    release_error=type(error).__name__+': '+str(error)[:256])

    def _charge(self):
        if self.reservation is not None:
            return
        budget = self.budget()
        if budget is None:
            return  # Before the shared budget is created: bounded startup only.
        # One bounded summary entry and clock boundary per retained step.
        lease = budget.try_reserve(WORKSPACE_BYTES + MAX_NAMES*1024, category='dev-stage-timing')
        if not lease.__enter__():
            lease.__exit__(None, None, None)
            raise MemoryError('optional timing workspace does not fit the shared budget')
        self.reservation = lease

    def _stamp(self):
        wall, cpu = self.clock()-self.start_wall, self.cpu()-self.start_cpu
        if wall < self.previous_wall or cpu < self.previous_cpu:
            raise ValueError('timing clocks moved backwards')
        return wall, cpu

    def _memory(self):
        if self.memory is not None:
            return self.memory()
        if self.process is None:
            import psutil
            self.process = psutil.Process()
        info = self.process.memory_info()
        budget = self.budget()
        try:
            blocks = sys.getallocatedblocks()    # CPython only
        except Exception:
            blocks = None
        return dict(parent_rss_bytes=info.rss,
            parent_private_bytes=getattr(info, 'private', None),
            parent_os_peak_working_set_bytes=getattr(info, 'peak_wset', None),
            parent_os_peak_pagefile_bytes=getattr(info, 'peak_pagefile', None),
            logical_reserved_bytes=None if budget is None else budget.reserved_bytes,
            python_allocated_blocks=blocks)

    def channel(self):
        """``write(kind, *values)``, whose rows all carry one number of their own."""
        self.channels += 1
        return partial(self.row, self.channels)

    def row(self, channel, kind, *values):
        """Keep one row for the next flush; it writes nothing itself unless the waiting rows fill their memory."""
        if not self.active:
            return
        if self.dropped:
            self.dropped += 1
            return
        try:
            raw = json.dumps((channel, kind, *values), ensure_ascii=True, allow_nan=False, separators=(',', ':'))
        except Exception as error:
            self._disable(error)
            return
        if self._held(raw) > ROW_SPACE:
            self.flush()
        self._keep(raw)

    def _held(self, raw):
        """The memory of the waiting rows with this one."""
        return self.row_bytes+len(raw)+ROW_OBJECT*(len(self.rows)+1)

    def _keep(self, raw):
        if self.dropped or self._held(raw) > ROW_SPACE+WORKSPACE_BYTES//8:
            self.dropped += 1
            return
        self.rows.append(raw)
        self.row_bytes += len(raw)+1

    def text(self, value):
        """The number that stands for this text in rows; a 'text' row gives it first.

        Numbers are never used again. Once the texts fill their space they are forgotten, so a later use
        of one gets a new number and a new row."""
        if self.dropped or not self.active:
            return None
        number = self.texts.get(value)
        if number is None:
            size = len(value)+TEXT_OBJECT
            if self.text_bytes+size > TEXT_SPACE:
                self.texts, self.text_bytes = {}, 0
            number = self.texts[value] = self.text_count
            self.text_bytes += size
            self.text_count += 1
            self.row(0, 'text', number, value)
        return number

    def _collection(self, phase, info):
        # Runs inside the collector, so also in the middle of a flush: it only keeps a row.
        if info['generation'] < 2:
            return
        if phase == 'start':
            self.collecting = self.clock(), self.cpu()
        elif self.collecting is not None:
            wall, cpu = self.collecting
            self.collecting = None
            self._keep('[0,"pause",%d,%d]' % ((self.clock()-wall)//1000, (self.cpu()-cpu)//1000))

    def flush(self, minimum=1):
        """Write the waiting rows once they hold ``minimum`` bytes."""
        if not self.active or self.row_bytes < minimum:
            return
        try:
            self._charge()
            rows, self.rows, self.row_bytes = self.rows, [], 0    # a collection from here on adds to the new list
            at = 0
            while at < len(rows):
                size, end = 0, at
                while end < len(rows) and size+len(rows[end])+1 <= ROW_BYTES:
                    size += len(rows[end])+1
                    end += 1
                wall, cpu = self._stamp()
                raw = ('{"event":"rows","seq":%d,"wall_ns":%d,"cpu_ns":%d,"rows":[%s]}\n'
                       % (self.seq, wall, cpu, ','.join(rows[at:end]))).encode()
                if end == at or self.bytes+len(raw) > self.max_bytes-self.max_bytes//16:
                    self.dropped += len(rows)-at+len(self.rows)
                    self.rows, self.row_bytes = [], 0
                    return
                self._write(raw)
                self.previous_wall, self.previous_cpu = wall, cpu
                at = end
        except Exception as error:
            self._disable(error)

    def _write(self, raw):
        if self.stream.write(raw) != len(raw):
            raise OSError('partial timing event write')
        self.bytes += len(raw)
        self.seq += 1

    def _emit(self, event, *, stamp=None, **fields):
        if not self.active:
            return None
        try:
            self._charge()
            wall, cpu = self._stamp() if stamp is None else stamp
            mono = self.start_mono if event == 'session_start' else self.monotonic_ns()
            row = dict(event=event, seq=self.seq, wall_ns=wall, cpu_ns=cpu, monotonic_ns=mono, **fields)
            try:
                memory = self._memory()
                if memory is not None:
                    if (type(memory) is not dict or
                            any(v is not None and (type(v) is not int or v < 0) for v in memory.values())):
                        raise ValueError('invalid memory observation')
                    row['memory'] = memory
            except Exception as error:
                self.record['dev_stage_timing']['memory_error'] = type(error).__name__+': '+str(error)[:256]
            raw = (json.dumps(row, ensure_ascii=True, allow_nan=False, separators=(',', ':'))+'\n').encode()
            if len(raw) > MAX_LINE_BYTES or self.bytes+len(raw) > self.max_bytes:
                raise ValueError('bounded timing event/file limit reached')
            self._write(raw)
            self.previous_wall, self.previous_cpu = wall, cpu
            if event in ('checkpoint', 'session_end'):
                self._step(row)
            return wall, cpu
        except Exception as error:
            self._disable(error)
            return None

    def _step(self, row):
        end = row['event'] == 'session_end'
        timing = self.record['dev_stage_timing']
        if not end and len(self.steps) >= MAX_NAMES-1:
            timing['summary_truncated'] = True  # The raw log still gets every checkpoint.
            return
        name = row['phase'] if end else row['name']
        if end and timing.get('summary_truncated'):
            name = 'remaining-subsections'
        wall, cpu = row['wall_ns'], row['cpu_ns']
        self.steps.append(dict(name=name, wall_seconds=(wall-self.step_wall)/1e9,
            parent_cpu_seconds=(cpu-self.step_cpu)/1e9, parent_rss_bytes=row.get('memory', {}).get('parent_rss_bytes'),
            tree_peak_rss_bytes=None, sample_count=0,
            status='incomplete' if end and row['workload_status'] != 'ok' else 'complete'))
        self.boundaries.append(row['monotonic_ns'])
        self.step_wall, self.step_cpu = wall, cpu

    def _summary(self):
        timing = self.record['dev_stage_timing']
        summary = timing['step_summary'] = dict(total_wall_seconds=self.step_wall/1e9,
            total_parent_cpu_seconds=self.step_cpu/1e9, cpu_scope='parent_process', tree_rss_scope=None,
            steps=self.steps)
        if self.samples_path is None or not self.steps:
            return
        # Ordered observations can straddle more than one step. The guardian is still appending.
        first = 0
        with Path(self.samples_path).open('rb') as stream:
            for line in stream:
                if not line.endswith(b'\n'):
                    break
                sample = json.loads(line)
                if sample.get('kind') != 'job-sample':
                    continue
                while first < len(self.steps) and self.boundaries[first+1] < sample['before_ns']:
                    first += 1
                if first == len(self.steps):
                    break
                index = first
                while index < len(self.steps) and self.boundaries[index] <= sample['after_ns']:
                    step = self.steps[index]
                    step['tree_peak_rss_bytes'] = max(step['tree_peak_rss_bytes'] or 0, sample['process_tree_rss_bytes'])
                    step['sample_count'] += 1
                    summary['tree_rss_scope'] = 'guardian_check3_samples'
                    index += 1

    def _name(self, name):
        if (type(name) is not str or not name or len(name) > 128 or
                name in ('timing-finalisation', 'incomplete-subsection')):
            raise ValueError('bounded nonempty diagnostic name required')
        if name not in self.names:
            if len(self.names) >= MAX_NAMES-1:  # Reserve one aggregate for session_end.
                raise ValueError('diagnostic stage limit reached')
            self.names.add(name)
        return name

    def checkpoint(self, name):
        if not self.active:
            return
        try:
            name = self._name(name)
            self.flush()
            self._emit('checkpoint', name=name)
        except Exception as error:
            self._disable(error)

    def close(self, workload_status):
        self._stop_rows()
        self.flush()
        if self.active:
            self._emit('session_end', phase='timing-finalisation' if workload_status == 'ok' else 'incomplete-subsection',
                       workload_status=workload_status, closed=True, dropped_rows=self.dropped)
            if self.active:
                self.record['dev_stage_timing'].update(status='CLOSED',
                    events=self.seq, bytes=self.bytes, workload_status=workload_status, dropped_rows=self.dropped)
        self.active = False
        try:
            self.stream.close()
        except Exception as error:
            self.record['dev_stage_timing'].update(status='INCOMPLETE', error=str(error)[:256])
        try:
            self._summary()
        except Exception as error:
            self.record['dev_stage_timing']['summary_error'] = type(error).__name__+': '+str(error)[:256]
        finally:
            self._release()


def inclusive_timing(name):
    """Aggregate nested call times in the active parent report, including failed calls."""
    def decorate(function):
        @wraps(function)
        def timed(*args, **kwargs):
            recorder = _CURRENT.get()
            if recorder is None or not recorder.active:
                return function(*args, **kwargs)
            totals = recorder.record['dev_stage_timing'].setdefault('inclusive_calls', {})
            entry = totals.setdefault(name, dict(calls=0, wall_ns=0, cpu_ns=0))
            wall, cpu = recorder.clock(), recorder.cpu()
            try:
                return function(*args, **kwargs)
            finally:
                entry['calls'] += 1
                entry['cpu_ns'] += recorder.cpu()-cpu
                entry['wall_ns'] += recorder.clock()-wall
        return timed
    return decorate


def current():
    """The recorder this context records into, or None."""
    recorder = _CURRENT.get()
    return None if recorder is None or not recorder.active else recorder


def checkpoint(name):
    """Record one completed subsection; never called inside a calculation loop."""
    recorder = _CURRENT.get()
    if recorder is not None:
        recorder.checkpoint(name)


@contextmanager
def collect(guard, directory, *, enabled, record, metadata=None, source_sha256=None,
            samples_path=None, measured_scope='run_prepared_restart'):
    """Establish optional timing without changing any guard or scientific call.

    The selected runner and driver emit explicit completion checkpoints.
    Recording failures remain diagnostic. Release the optional budget on exit.
    """
    if not enabled:
        yield None
        return
    try:
        if source_sha256 is None:
            source_sha256 = sha256(Path(__file__).read_bytes()).hexdigest()
        metadata = dict(metadata or {}, measured_scope=measured_scope,
                        mode=MODE, source_sha256=source_sha256)
        recorder = Recorder(directory, record, metadata=metadata, budget=lambda: guard.budget, samples_path=samples_path)
    except Exception as error:
        record['dev_stage_timing'] = dict(enabled=True, status='INCOMPLETE',
            error=type(error).__name__+': '+str(error)[:256])
        yield None
        return
    token = _CURRENT.set(recorder)
    status = 'ok'
    try:
        yield recorder
    except BaseException:
        status = 'error'
        raise
    finally:
        _CURRENT.reset(token)
        recorder.close(status)


def start_stacks(folder, mode):
    """Start the workload's optional sampling thread."""
    import atexit, collections, threading

    stopped = threading.Event()

    def top(pair):
        return {'samples': sum(pair[0].values()), 'stacks': pair[0].most_common(50), 'top3': pair[1].most_common(50)}

    def run():
        try:
            folder.mkdir(exist_ok=True)
            out = str(folder/('stacks-%s-%d.json' % (mode, os.getpid())))
            me, t0 = threading.get_ident(), time.monotonic()
            done, minute, pair, last = {}, 0, (collections.Counter(), collections.Counter()), t0
            def publish():
                try:
                    save_points.atomic_write(
                        out,
                        lambda stream: json.dump({**done, str(minute*60): top(pair)}, stream),
                        fsync=False,
                    )
                except OSError:
                    pass

            while not stopped.wait(0.2):
                now = time.monotonic()
                if int((now-t0)//60) != minute:
                    done[str(minute*60)] = top(pair)
                    minute, pair = int((now-t0)//60), (collections.Counter(), collections.Counter())
                for ident, frame in sys._current_frames().items():
                    stack = []
                    while frame is not None and ident != me and len(stack) < 40:
                        code = frame.f_code
                        stack.append('%s:%s:%d' % (os.path.basename(code.co_filename), code.co_name, frame.f_lineno))
                        frame = frame.f_back
                    if stack:
                        pair[0][' < '.join(stack)] += 1
                        pair[1][' < '.join(s.rsplit(':', 1)[0] for s in stack[:3])] += 1
                frame = None
                if now-last >= 30:
                    last = now
                    publish()
            publish()
        except Exception:  # a profiler failure never stops the step (rule 18)
            pass

    try:
        worker = threading.Thread(target=run, name='profile-stack-sampler', daemon=True)
        def finish():
            stopped.set()
            worker.join(timeout=1.0)

        worker.start()
        atexit.register(finish)
    except Exception:  # G-3: a thread that cannot start never stops the step either
        pass


def profile_selection(value):
    """Parse a launcher selection; carry only its requested instruments."""
    if value == 'off':
        return frozenset()
    instruments = value.split(',')
    if not all(name in ('stages', 'stacks', 'tree') for name in instruments):
        raise ValueError('run profile must be off or a list of stages, stacks, tree')
    return frozenset(instruments)


def profile_words(selection):
    child = sorted(selection)
    return ['--run-profile', ','.join(child)] if child else []


def profile_tool(selection, path):
    """Linked settings: 'tree' needs the sampling profiler executable, and the executable needs 'tree'."""
    if ('tree' in selection) != (path is not None):
        raise ValueError('--run-profile tree and --profile-tool are given together or not at all')
    if path is not None and not Path(path).is_file():
        raise ValueError(f'--profile-tool is not a file: {path}')
    return path


def profile_command(selection, guarded_argv, *, raw_path, executable):
    if 'tree' not in selection:
        return guarded_argv
    return [str(executable), 'record', '--subprocesses', '--rate', '100', '--format', 'raw',
            '--output', str(raw_path), '--', *guarded_argv]


def report(kind, path, *args, reader=None, **options):
    """Read a named offline input using the selected existing report contract."""
    if kind in ('stages', 'journal'):
        return reader(path, *args, **options)
    from atlas_shared.execution import profile_reports

    view = {
        'active': profile_reports.active,
        'check-share': profile_reports.check_share,
        'callers': profile_reports.callers,
        'rows': profile_reports.rows,
    }[kind]
    return view(path, *args, **options)


def stacks_enabled(selection):
    return 'stacks' in selection


DIAGNOSTIC_CAPTURES_ENV = 'ATLAS_DIAGNOSTIC_CAPTURES'


def diagnostic_captures_enabled():
    """Whether explicit optional diagnostic payload captures are enabled."""
    return os.environ.get(DIAGNOSTIC_CAPTURES_ENV, '') == '1'


@contextmanager
def diagnostic_captures(enabled):
    """Scope ATLAS_DIAGNOSTIC_CAPTURES in os.environ and restore prior state on exit."""
    if enabled is None:
        yield diagnostic_captures_enabled()
        return
    previous = os.environ.get(DIAGNOSTIC_CAPTURES_ENV)
    if enabled:
        os.environ[DIAGNOSTIC_CAPTURES_ENV] = '1'
    else:
        os.environ.pop(DIAGNOSTIC_CAPTURES_ENV, None)
    try:
        yield bool(enabled)
    finally:
        if previous is None:
            os.environ.pop(DIAGNOSTIC_CAPTURES_ENV, None)
        else:
            os.environ[DIAGNOSTIC_CAPTURES_ENV] = previous
