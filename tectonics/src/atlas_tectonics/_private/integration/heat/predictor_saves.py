"""Save direct heat inputs after uniform zeroing, or legacy predictors and FINISH sub-phases.

#91 Slice 2b (11 Dec): a save game. A restart of the same heat call (the same ``call_id``, the call
snapshot's content identity) in the save folder the restart selected takes the LOW and HIGH pair and runs only
FINISH and what follows it, or takes LOW alone and runs the rest without the LOW solve. Inside FINISH (#91 Slice B),
three sub-phase save points (``correction``, ``guard`` for closed domains, and ``issue``) commit after each
indivisible sub-phase returns so a stop before ``heat-finish.json`` resumes without repeating completed sub-phases.
Projection and publication always run live. Predictor files hold the fields FINISH consumes in the heat door's exact
encoding (door._view); finish files hold the exact canonical rational arrays, certificates and sealed bytes needed
by later sub-phases. Files sit beside the saved faces (functionals_parallel.FACES_VARIABLE) as plain JSON streamed
to a temporary file and committed whole (atomic_write), so a file that exists is complete and is read back as it is,
not hashed again. Resume never redoes: an absent file is unfinished work and is computed; a committed file that cannot
be read, decoded or held within the budget stops the heat (recoverable: the save stays for the next resume). Without
the folder or an identity nothing is saved or taken.
"""
from contextlib import ExitStack
from fractions import Fraction
import hashlib
import json
from json.encoder import encode_basestring_ascii
import os
from pathlib import Path
import sys
from time import perf_counter

from atlas_shared.execution import process_meter as METER
from atlas_shared.execution import save_points as SP
from atlas_shared.execution.budgets import MemoryLimitError, _ResizableLease

from atlas_tectonics._private.integration.heat import door as DOOR
from atlas_tectonics._private.integration.heat import finish_arithmetic as ARITHMETIC
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics._private.integration.heat import issuer_resources as JSON

SCHEMA = 'atlas.private.heat-predictor-save.r4'
DIRECT_SCHEMA = 'atlas.private.heat-direct-save.r1'
KINDS = {'low': ('low',), 'low-high': ('low', 'high')}
FINISH_SCHEMA = 'atlas.private.heat-finish-save.r1'
FINISH_STAGES = {'correction': 'finish-correction', 'guard': 'finish-guard', 'issue': 'finish'}
CHUNK = 1 << 20                  # bytes of text held before each write


def _dump(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _write_exact(put, value):
    put(_dump(DOOR._exact(value)))


def _write_exact_seq(put, values):
    put('[')
    for n, value in enumerate(values):
        if n:
            put(',')
        _write_exact(put, value)
    put(']')


def _write_faces(put, faces):
    put('[')
    for n, (i, j, amount) in enumerate(faces):
        put('[' if n == 0 else ',[')
        put(f'{int(i)},{"null" if j is None else int(j)},')
        _write_exact(put, amount)
        put(']')
    put(']')


def _write_float_hex_seq(put, values):
    put('[')
    for n, value in enumerate(values):
        if n:
            put(',')
        put(encode_basestring_ascii(float(value).hex()))
    put(']')


def _write_ascii_stream(put, text):
    put('"')
    as_bytes = isinstance(text, bytes)
    for offset in range(0, len(text), 65536):
        chunk = text[offset:offset+65536]
        if as_bytes:
            chunk = chunk.decode('ascii')
        put(encode_basestring_ascii(chunk)[1:-1])
    put('"')


def _write_tagged(put, value, mpq_type):
    kind = type(value)
    if value is None or kind in (bool, int, str):
        put(_dump(value))
    elif kind is float:
        put('{"__f__":'+encode_basestring_ascii(value.hex())+'}')
    elif (mpq_type is not None and kind is mpq_type) or isinstance(value, Fraction):
        put('{"__q__":')
        _write_exact(put, value)
        put('}')
    elif kind is tuple:
        put('{"__t__":[')
        for n, item in enumerate(value):
            if n:
                put(',')
            _write_tagged(put, item, mpq_type)
        put(']}')
    elif kind is list:
        put('[')
        for n, item in enumerate(value):
            if n:
                put(',')
            _write_tagged(put, item, mpq_type)
        put(']')
    elif kind is dict:
        put('{')
        for n, key in enumerate(sorted(value)):
            if n:
                put(',')
            put(encode_basestring_ascii(key)+':')
            _write_tagged(put, value[key], mpq_type)
        put('}')
    else:
        raise TypeError(f'Unsupported finish save value type: {kind.__name__}')


def _write_bounds_check(put, check_dict):
    put('{"actual_public_pass":'+_dump(bool(check_dict['actual_public_pass']))+',"enthalpy_j":')
    _write_float_hex_seq(put, check_dict['enthalpy_j'])
    put(',"exact_pass":'+_dump(bool(check_dict['exact_pass']))+',"temperature_k":')
    _write_float_hex_seq(put, check_dict['temperature_k'])
    put('}')


def _write_correction(put, correction, mpq_type):
    put('{')
    for n, key in enumerate(sorted(correction)):
        if n:
            put(',')
        put(encode_basestring_ascii(key)+':')
        value = correction[key]
        if key == 'full_candidate':
            _write_exact_seq(put, value)
        elif key in ('full_candidate_check', 'final_check'):
            _write_bounds_check(put, value)
        else:
            _write_tagged(put, value, mpq_type)
    put('}')


def _write_predictor_body(put, views):
    put('{"schema":'+json.dumps(SCHEMA)+',"views":{')
    for n, name in enumerate(sorted(views)):
        put(('' if n == 0 else ',')+json.dumps(name)+':')
        DOOR.write_view(put, views[name], name == 'low')
    put('}}')


def _write_walls(put, walls, mpq_type):
    put('{')
    for n, (fid, spec) in enumerate(walls.items()):
        put((',' if n else '') + encode_basestring_ascii(fid) + ':')
        _write_tagged(put, spec, mpq_type)
    put('}')


def _write_direct_body(put, payload):
    lib = ARITHMETIC.exact_library()
    mpq_type = None if lib is None else lib.mpq
    put('{"schema":'+_dump(DIRECT_SCHEMA))
    for key in ('energy', 'weights', 'residual_exact'):
        put(',"'+key+'":')
        _write_exact_seq(put, payload[key])
    put(',"faces":')
    _write_faces(put, payload['faces'])
    for key in ('temperature', 'transfers'):
        put(',"'+key+'":')
        _write_float_hex_seq(put, payload[key])
    put(',"walls":')
    _write_walls(put, payload['walls'], mpq_type)
    put(',"facts":')
    _write_tagged(put, payload['facts'], mpq_type)
    put('}')


def _write_finish_body(put, stage, payload):
    lib = ARITHMETIC.exact_library()
    mpq_type = None if lib is None else lib.mpq
    put('{"schema":'+_dump(FINISH_SCHEMA)+',"stage":'+_dump(stage))
    if stage in ('correction', 'guard'):
        put(',"corrected":')
        _write_exact_seq(put, payload['corrected'])
        put(',"faces":')
        _write_faces(put, payload['faces'])
    if stage == 'guard':
        put(',"theta":')
        _write_exact(put, payload['theta'])
        put(',"certificate":')
        _write_tagged(put, payload['certificate'], mpq_type)
        put(',"selection":')
        _write_tagged(put, payload['selection'], mpq_type)
    elif stage == 'issue':
        put(',"sealed":')
        _write_ascii_stream(put, payload['sealed'])
        put(',"low_pair_defect":')
        _write_exact(put, payload['low_pair_defect'])
        put(',"high_pair_defect":')
        _write_exact(put, payload['high_pair_defect'])
        put(',"stability":')
        _write_tagged(put, payload['stability'], mpq_type)
        put(',"closed_guard_selection":')
        _write_tagged(put, payload['closed_guard_selection'], mpq_type)
        put(',"input_conversion_custody":')
        _write_tagged(put, payload['input_conversion_custody'], mpq_type)
    put(',"limited":'+str(int(payload['limited']))+',"correction":')
    _write_correction(put, payload['correction'], mpq_type)
    put(',"stage_inventories":')
    _write_tagged(put, payload['stage_inventories'], mpq_type)
    put('}')


def _decode_rational(pair):
    return ARITHMETIC.rational(DOOR._decoded_exact(pair))


def _decode_rational_seq(seq, check):
    out = []
    for n, pair in enumerate(seq):
        if n & 4095 == 0:
            JSON.check(check)
        out.append(_decode_rational(pair))
    return out


def _decode_faces(seq, check):
    out = []
    for n, (i, j, pair) in enumerate(seq):
        if n & 4095 == 0:
            JSON.check(check)
        out.append((i, j, _decode_rational(pair)))
    return out


def _iter_float_hex(seq, check):
    for n, value in enumerate(seq):
        if n & 4095 == 0:
            JSON.check(check)
        yield float.fromhex(value)


def _decode_tagged(node, check, counter=None):
    if counter is None:
        counter = [0]
    counter[0] += 1
    if counter[0] & 4095 == 0:
        JSON.check(check)
    if type(node) is list:
        return [_decode_tagged(item, check, counter) for item in node]
    if type(node) is dict:
        if '__q__' in node:
            return _decode_rational(node['__q__'])
        if '__f__' in node:
            return float.fromhex(node['__f__'])
        if '__t__' in node:
            return tuple(_decode_tagged(item, check, counter) for item in node['__t__'])
        return {k: _decode_tagged(v, check, counter) for k, v in node.items()}
    return node


def _decode_correction(raw, check):
    for key, value in raw.items():
        if key == 'full_candidate':
            raw[key] = _decode_rational_seq(value, check)
        elif key in ('full_candidate_check', 'final_check'):
            for field in ('enthalpy_j', 'temperature_k'):
                value[field] = list(_iter_float_hex(value[field], check))
        else:
            raw[key] = _decode_tagged(value, check)
    return raw


def _decode_predictor(path, kind, found):
    if found.get('schema') != SCHEMA:
        raise ValueError(f'{path.name}: a saved predictor file of another format')
    return {name: DOOR._decoded_view(found['views'][name]) for name in KINDS[kind]}


def _decode_finish(path, stage, found, check):
    if found.get('schema') != FINISH_SCHEMA:
        raise ValueError(f'{path.name}: wrong finish schema')
    out = dict(limited=found['limited'], correction=_decode_correction(found['correction'], check),
               stage_inventories=_decode_tagged(found['stage_inventories'], check))
    if stage == 'issue':
        out.update(sealed=found['sealed'].encode('ascii'),
                   low_pair_defect=_decode_rational(found['low_pair_defect']),
                   high_pair_defect=_decode_rational(found['high_pair_defect']))
        for key in ('stability', 'closed_guard_selection', 'input_conversion_custody'):
            out[key] = _decode_tagged(found[key], check)
    else:
        out.update(corrected=_decode_rational_seq(found['corrected'], check),
                   faces=_decode_faces(found['faces'], check))
        if stage == 'guard':
            out.update(theta=_decode_rational(found['theta']),
                       certificate=_decode_tagged(found['certificate'], check),
                       selection=_decode_tagged(found['selection'], check))
    return out


def _decode_direct(path, found, check):
    import numpy as np

    if found.get('schema') != DIRECT_SCHEMA:
        raise ValueError(f'{path.name}: wrong direct heat schema')
    out = {key: _decode_rational_seq(found[key], check) for key in ('energy', 'weights', 'residual_exact')}
    out['faces'] = _decode_faces(found['faces'], check)
    for key in ('temperature', 'transfers'):
        seq = found[key]
        out[key] = np.fromiter(_iter_float_hex(seq, check), dtype=float, count=len(seq))
    counter = [0]
    out['walls'] = {fid: _decode_tagged(spec, check, counter) for fid, spec in found['walls'].items()}
    out['facts'] = _decode_tagged(found['facts'], check)
    return out


def open_saves(identity):
    """The saves of one heat call, or None: no folder set or no call identity.

The folder is the one the restart selected (across a package change, its reviewed keeps decide whether the folder
carries over), so a save in it is taken: no build, version, runtime or hash-seed key; the views are exact."""
    folder = os.environ.get(FP.FACES_VARIABLE, '')
    if not folder or identity is None or not Path(folder).is_absolute():
        return None
    return Saves(Path(folder), hashlib.sha256(identity.encode('utf-8')).hexdigest())      # a file name, no check


class Saves:
    def __init__(self, folder, key):
        self.folder, self.key = folder, key
        self.notes, self.taken, self.written, self.cost = [], [], [], SP.WriteCost()
        self.finish_taken, self.finish_written = [], []

    def _path(self, kind):
        return self.folder/f'{self.key}.heat-{kind}.json'

    def _read_json(self, kind, *, budget, read_category, decode_category, decode, check=None, keep=None):
        path = self._path(kind)
        try:
            SP.plain_path(self.folder, directory=True)      # a folder reached through a link is refused, as in save()
            SP.plain_path(path, directory=False)
        except FileNotFoundError:                           # no save: unfinished work; any other error stops
            return None
        metered = METER.active(budget) is not None
        st_size = path.stat().st_size
        with ExitStack() as text:
            # The text is read as a declared step of its own, closed before the parse's begins: its closing reading
            # counts the text, so the two steps are never held at once. Unmetered, its booking lasts to the end.
            # ``check`` (the heat's guard: it raises, else returns a false value) is the scan's cancel test.
            if metered:
                text.enter_context(METER.burst(budget, st_size))
            elif keep is not None:
                # The workspace keeps this booking even if a traceback retains the partial decode.
                lease = keep(_ResizableLease(budget, category=read_category))
                lease.resize(st_size)
            else:
                text.enter_context(budget.reserve(st_size, category=read_category))
            data = path.read_bytes()
            cost = JSON.json_cost(data, check)
            if metered:
                text.close()
            # One json.loads and its decoding, no safe point inside: in a metered heat a declared single step
            # (geometry_inventory's pattern), whose closing reading brings the lease to what the process keeps.
            size = cost.decode_peak_bytes+cost.decode_retained_bytes
            if keep is not None:
                size += 65536 + 16 * (cost.lists + cost.dicts + cost.commas + cost.colons + 1)
            if metered:
                text.enter_context(METER.burst(budget, size))
            elif keep is not None:
                lease.resize(st_size + size)
            else:
                text.enter_context(budget.reserve(size, category=decode_category))
            found = json.loads(data)
            data = None
            try:
                result = decode(path, found)
            except (AttributeError, KeyError, TypeError, IndexError, ZeroDivisionError, UnicodeEncodeError) as error:
                raise ValueError(f'{path.name}: invalid saved heat data: {error}') from error
            found = None
            if keep is not None:
                retained = finish_held(result, check)
        if keep is not None:
            if metered:
                keep(budget.reserve(retained, category=read_category))
            else:
                lease.resize(retained)
        return result

    def _save_stream(self, kind, label, record_name, *, budget, work_bytes, work_category, text_category,
                     make_payload, write_body, written_log, check=None):
        with ExitStack() as bookings:
            if not self._booked(bookings, label, budget, work_bytes, work_category):
                return
            payload = make_payload()
            if not self._booked(bookings, label, budget, 2*CHUNK, text_category):
                return
            written = [0]

            def write(stream):
                buffer = bytearray()

                def put(piece):
                    buffer.extend(piece.encode('utf-8'))
                    if len(buffer) >= CHUNK:
                        stream.write(buffer)
                        written[0] += len(buffer)
                        buffer.clear()
                        JSON.check(check)
                write_body(put, payload)
                if buffer:
                    stream.write(buffer)
                    written[0] += len(buffer)
            try:
                self.folder.mkdir(exist_ok=True)
                SP.plain_path(self.folder, directory=True)      # a folder reached through a link is refused
                began = perf_counter()
                SP.atomic_write(self._path(kind), write, encoding=None)
            except (OSError, SP.SavePointRefused) as error:
                self.notes.append(f'{label}: not saved: {type(error).__name__}: {error}')
                return
            self.cost.add(written[0], began)
        written_log.append(record_name)

    def take(self, kind, *, budget, check=None):
        """{name: FINISH view} of a saved predictor set, or None when there is none. A committed file that cannot be
read, decoded or booked raises (MemoryLimitError, OSError or ValueError): it is never recomputed in its place. The
caller records the kind in ``taken`` once it keeps the views and skips the stages they replace.

The caller books the views it keeps (held()); the text, its parse and the decoding are booked here while held,
from issuer_resources.json_cost of the text."""
        return self._read_json(
            kind, budget=budget, read_category='heat-predictor-save-read',
            decode_category='heat-predictor-save-decode',
            decode=lambda path, found: _decode_predictor(path, kind, found), check=check)

    def save(self, kind, views, *, budget, view_bytes=0, check=None):
        """Write the FINISH views; ``views`` may be a callable making them, ``view_bytes`` then the bytes they take.

A refused booking or a disk error is noted and the heat goes on without the save. The text is streamed a CHUNK at a
time and ``check`` (the heat's guard) runs after each, so the process meter keeps reading through a long save; a
refusal of the guard or of the meter itself (in a booking or in ``views``) stops the heat as anywhere else."""
        self._save_stream(
            kind, kind, kind, budget=budget, work_bytes=view_bytes,
            work_category='heat-predictor-save-views', text_category='heat-predictor-save-text',
            make_payload=views if callable(views) else (lambda: views),
            write_body=_write_predictor_body, written_log=self.written, check=check)

    def take_direct(self, *, budget, keep, check=None):
        """Restore the inputs to inward finish and keep them on the caller's workspace."""
        return self._read_json(
            'direct', budget=budget, read_category='heat-saved-direct', decode_category=None,
            decode=lambda path, found: _decode_direct(path, found, check), check=check, keep=keep)

    def save_direct(self, payload, *, budget, check=None):
        self._save_stream(
            'direct', 'direct', 'direct', budget=budget, work_bytes=0,
            work_category='heat-direct-save-views', text_category='heat-direct-save-text',
            make_payload=lambda: payload, write_body=_write_direct_body, written_log=self.written, check=check)

    def take_finish(self, stage, budget, check=None):
        """Decoded saved payload for finish sub-phase ``stage`` ('correction', 'guard', or 'issue'), or None.

Missing folder/file returns None (unfinished); committed files that are unreadable, linked, malformed, or refused
by the budget raise without recomputation. The caller records ``stage`` in ``finish_taken`` once retained."""
        kind = FINISH_STAGES[stage]
        return self._read_json(
            kind, budget=budget, read_category='heat-finish-save-read',
            decode_category='heat-finish-save-decode',
            decode=lambda path, found: _decode_finish(path, stage, found, check), check=check)

    def save_finish(self, stage, payload, budget, check=None, *, view_bytes=0):
        """Write a finish sub-phase save ('correction', 'guard', or 'issue') streaming JSON atomically."""
        kind = FINISH_STAGES[stage]
        self._save_stream(
            kind, kind, stage, budget=budget, work_bytes=view_bytes,
            work_category='heat-finish-save-views', text_category='heat-finish-save-text',
            make_payload=payload if callable(payload) else (lambda: payload),
            write_body=lambda put, data: _write_finish_body(put, stage, data),
            written_log=self.finish_written, check=check)

    def _booked(self, bookings, kind, budget, size, category):
        """Whether ``bookings`` took the booking; a budget's refusal is noted, the meter's own refusal stops."""
        try:
            bookings.enter_context(budget.reserve(size, category=category))
        except MemoryLimitError as error:
            meter = METER.active(budget)
            if meter is not None and meter.failed:
                raise
            self.notes.append(f'{kind}: not saved, the budget refused {category}: {error}')
            return False
        return True

    def record(self):
        return dict(key=self.key, taken=self.taken, written=self.written,
                    finish_taken=self.finish_taken, finish_written=self.finish_written,
                    notes=self.notes, **self.cost.record())


def held(views):
    """Bytes the views take, as the door books them (texts plus ALLOWANCE an entry)."""
    return sum(text+DOOR.ALLOWANCE*entries
               for text, entries in (DOOR.view_text(view, name == 'low') for name, view in views.items()))


def finish_held(payload, check=None):
    """Bytes occupied by a decoded finish sub-phase payload graph."""
    total, visited = 4096, 0
    stack = [payload]
    while stack:
        visited += 1
        if visited & 4095 == 0:
            JSON.check(check)
        node = stack.pop()
        total += sys.getsizeof(node)
        kind = type(node)
        if kind is dict:
            for k, v in node.items():
                stack.append(k)
                stack.append(v)
        elif kind in (list, tuple):
            stack.extend(node)
        elif kind is Fraction:
            total += sys.getsizeof(node.numerator)+sys.getsizeof(node.denominator)
    return total
