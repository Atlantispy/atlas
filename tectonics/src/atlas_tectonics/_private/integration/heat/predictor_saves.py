"""#91 Slice 2: the forward kernel's LOW and LOW+HIGH predictors and FINISH sub-phases, saved as each completes.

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
import math
import os
from pathlib import Path
import sys
from time import perf_counter

from atlas_shared.execution import process_meter as METER
from atlas_shared.execution import save_points as SP
from atlas_shared.execution.budgets import MemoryLimitError

from atlas_tectonics._private.integration.heat import door as DOOR
from atlas_tectonics._private.integration.heat import finish_arithmetic as ARITHMETIC
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics._private.integration.heat import issuer_resources as JSON

SCHEMA = 'atlas.private.heat-predictor-save.r4'
KINDS = {'low': ('low',), 'low-high': ('low', 'high')}
FINISH_SCHEMA = 'atlas.private.heat-finish-save.r1'
FINISH_STAGES = {'correction': 'finish-correction', 'guard': 'finish-guard', 'issue': 'finish'}
CHUNK = 1 << 20                  # bytes of text held before each write

_CORRECTION_KEYS = frozenset((
    'branch', 'unchanged_bounds', 'full_candidate', 'full_candidate_check', 'final_check',
    'public_rounding_contraction', 'public_edge_fallbacks', 'surviving_correction_share',
    'exact_low_ledger_preserved', 'fixed_exterior_transfers_preserved',
    'one_antisymmetric_transfer_per_physical_face',
    'full_admission_preserves_all_permitted_high_face_transfers',
    'no_change_to_reconstruction_or_exact_degree3_moments',
))
_FINISH_EXPECTED_KEYS = {
    'correction': frozenset(('schema', 'stage', 'corrected', 'faces',
                             'limited', 'correction', 'stage_inventories')),
    'guard': frozenset(('schema', 'stage', 'corrected', 'faces', 'theta',
                        'certificate', 'selection', 'limited', 'correction', 'stage_inventories')),
    'issue': frozenset(('schema', 'stage', 'result_id', 'sealed', 'low_pair_defect', 'high_pair_defect',
                        'limited', 'stability', 'correction', 'closed_guard_selection',
                        'stage_inventories', 'input_conversion_custody')),
}
_HEX_DIGITS = frozenset('0123456789abcdef')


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
        put(',"result_id":'+_dump(payload['result_id'])+',"sealed":')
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


def _bad(path, detail):
    return ValueError(f'{path.name}: invalid saved heat finish file: {detail}')


def _decode_rational(path, pair):
    if type(pair) is not list or len(pair) != 2 or type(pair[0]) is not str or type(pair[1]) is not str:
        raise _bad(path, 'expected [hex, hex] rational pair')
    try:
        return ARITHMETIC.rational(DOOR._decoded_exact(pair))
    except (TypeError, ValueError, ZeroDivisionError) as error:
        raise _bad(path, f'bad rational pair: {error}') from error


def _decode_rational_seq(path, seq, check, *, non_empty=False):
    if type(seq) is not list or (non_empty and not seq):
        raise _bad(path, 'expected rational list')
    out = []
    for n, pair in enumerate(seq):
        if n & 4095 == 0:
            JSON.check(check)
        out.append(_decode_rational(path, pair))
    return out


def _decode_faces(path, seq, check):
    if type(seq) is not list or not seq:
        raise _bad(path, 'expected non-empty faces list')
    out = []
    for n, row in enumerate(seq):
        if n & 4095 == 0:
            JSON.check(check)
        if (type(row) is not list or len(row) != 3 or type(row[0]) is not int or row[0] < 0
                or not (row[1] is None or (type(row[1]) is int and row[1] >= 0))):
            raise _bad(path, 'bad face tuple')
        out.append((row[0], row[1], _decode_rational(path, row[2])))
    return out


def _decode_float_hex(path, value):
    if type(value) is not str:
        raise _bad(path, 'expected hex float string')
    try:
        out = float.fromhex(value)
    except ValueError as error:
        raise _bad(path, f'bad hex float: {error}') from error
    if math.isnan(out):
        raise _bad(path, 'unexpected NaN float')
    return out


def _decode_float_hex_seq(path, seq, check):
    if type(seq) is not list:
        raise _bad(path, 'expected hex float list')
    out = []
    for n, value in enumerate(seq):
        if n & 4095 == 0:
            JSON.check(check)
        out.append(_decode_float_hex(path, value))
    return out


def _decode_tagged(path, node, check, _counter=None):
    if _counter is None:
        _counter = [0]
    _counter[0] += 1
    if _counter[0] & 4095 == 0:
        JSON.check(check)
    kind = type(node)
    if node is None or kind in (bool, int, str):
        return node
    if kind is float:
        if not math.isfinite(node):
            raise _bad(path, 'non-finite JSON float')
        return node
    if kind is list:
        return [_decode_tagged(path, item, check, _counter) for item in node]
    if kind is dict:
        if '__q__' in node:
            if len(node) != 1:
                raise _bad(path, 'invalid __q__ tag')
            return _decode_rational(path, node['__q__'])
        if '__f__' in node:
            if len(node) != 1:
                raise _bad(path, 'invalid __f__ tag')
            return _decode_float_hex(path, node['__f__'])
        if '__t__' in node:
            if len(node) != 1 or type(node['__t__']) is not list:
                raise _bad(path, 'invalid __t__ tag')
            return tuple(_decode_tagged(path, item, check, _counter) for item in node['__t__'])
        return {k: _decode_tagged(path, v, check, _counter) for k, v in node.items()}
    raise _bad(path, f'unsupported JSON type: {kind.__name__}')


def _decode_bounds_check(path, node, check, cell_count=None):
    if type(node) is not dict or set(node) != {'exact_pass', 'actual_public_pass', 'enthalpy_j', 'temperature_k'}:
        raise _bad(path, 'bad bounds check dictionary')
    if type(node['exact_pass']) is not bool or type(node['actual_public_pass']) is not bool:
        raise _bad(path, 'bounds check flags must be bool')
    enthalpy = _decode_float_hex_seq(path, node['enthalpy_j'], check)
    temperature = _decode_float_hex_seq(path, node['temperature_k'], check)
    if cell_count is not None and (len(enthalpy) != cell_count or len(temperature) != cell_count):
        raise _bad(path, 'bounds check vector length mismatch')
    return dict(exact_pass=node['exact_pass'], actual_public_pass=node['actual_public_pass'],
                enthalpy_j=enthalpy, temperature_k=temperature)


def _decode_correction(path, raw, check, cell_count=None):
    if type(raw) is not dict or set(raw) != _CORRECTION_KEYS:
        raise _bad(path, 'bad correction evidence dictionary')
    if type(raw['branch']) is not str:
        raise _bad(path, 'correction branch must be str')
    full_candidate = _decode_rational_seq(path, raw['full_candidate'], check, non_empty=True)
    n = len(full_candidate)
    if cell_count is not None and n != cell_count:
        raise _bad(path, 'full_candidate length mismatch')
    full_check = _decode_bounds_check(path, raw['full_candidate_check'], check, n)
    final_check = _decode_bounds_check(path, raw['final_check'], check, n)
    unchanged_bounds = _decode_tagged(path, raw['unchanged_bounds'], check)
    contraction = _decode_tagged(path, raw['public_rounding_contraction'], check)
    fallbacks = raw['public_edge_fallbacks']
    share = _decode_tagged(path, raw['surviving_correction_share'], check)
    if (type(unchanged_bounds) is not tuple or len(unchanged_bounds) != 2
            or not (contraction is None or type(contraction) is dict)
            or not (fallbacks is None or (type(fallbacks) is int and fallbacks >= 0))
            or not (share is None or type(share) is float)):
        raise _bad(path, 'bad correction evidence scalar/bound fields')
    for flag in ('exact_low_ledger_preserved', 'fixed_exterior_transfers_preserved',
                 'one_antisymmetric_transfer_per_physical_face',
                 'no_change_to_reconstruction_or_exact_degree3_moments'):
        if type(raw[flag]) is not bool:
            raise _bad(path, f'{flag} must be bool')
    full_pres = raw['full_admission_preserves_all_permitted_high_face_transfers']
    if not (full_pres is None or type(full_pres) is bool):
        raise _bad(path, 'full_admission_preserves_all_permitted_high_face_transfers must be bool or None')
    return dict(
        branch=raw['branch'], unchanged_bounds=unchanged_bounds, full_candidate=full_candidate,
        full_candidate_check=full_check, final_check=final_check,
        public_rounding_contraction=contraction, public_edge_fallbacks=fallbacks,
        surviving_correction_share=share,
        exact_low_ledger_preserved=raw['exact_low_ledger_preserved'],
        fixed_exterior_transfers_preserved=raw['fixed_exterior_transfers_preserved'],
        one_antisymmetric_transfer_per_physical_face=raw['one_antisymmetric_transfer_per_physical_face'],
        full_admission_preserves_all_permitted_high_face_transfers=full_pres,
        no_change_to_reconstruction_or_exact_degree3_moments=raw[
            'no_change_to_reconstruction_or_exact_degree3_moments'],
    )


def _decode_predictor(path, kind, found):
    if type(found) is not dict or found.get('schema') != SCHEMA:
        raise ValueError(f'{path.name}: a saved predictor file of another format')
    body = found.get('views')
    if (type(body) is not dict or set(body) != set(KINDS[kind]) or type(body['low']) is not dict
            or 'energy' not in body['low']):
        raise ValueError(f'{path.name}: a saved predictor file without the views FINISH reads')
    try:
        return {name: DOOR._decoded_view(body[name]) for name in KINDS[kind]}
    except (KeyError, TypeError, IndexError, AttributeError) as error:
        raise ValueError(f'{path.name}: a saved predictor view that does not decode: {error}') from error


def _decode_finish(path, stage, found, check):
    if type(found) is not dict or found.get('schema') != FINISH_SCHEMA or found.get('stage') != stage:
        raise _bad(path, 'wrong schema or stage')
    if set(found) != _FINISH_EXPECTED_KEYS[stage]:
        raise _bad(path, 'missing or unexpected fields')
    limited = found['limited']
    if type(limited) is not int or limited < 0:
        raise _bad(path, 'limited must be non-negative int')
    stage_inventories = _decode_tagged(path, found['stage_inventories'], check)
    if type(stage_inventories) is not list or any(type(entry) is not dict for entry in stage_inventories):
        raise _bad(path, 'stage_inventories must be a list of dicts')
    if stage in ('correction', 'guard'):
        corrected = _decode_rational_seq(path, found['corrected'], check, non_empty=True)
        faces = _decode_faces(path, found['faces'], check)
        correction = _decode_correction(path, found['correction'], check, len(corrected))
        out = dict(corrected=corrected, faces=faces, limited=limited,
                   correction=correction, stage_inventories=stage_inventories)
        if stage == 'guard':
            theta = _decode_rational(path, found['theta'])
            certificate = _decode_tagged(path, found['certificate'], check)
            if (type(certificate) is not dict or 'schema' not in certificate
                    or type(certificate.get('passed')) is not bool
                    or type(certificate.get('flags')) is not dict
                    or type(certificate.get('stock_conservation_certificate')) is not dict):
                raise _bad(path, 'invalid closed guard certificate')
            selection = _decode_tagged(path, found['selection'], check)
            if (type(selection) is not dict or 'status' not in selection
                    or type(selection.get('evaluations')) is not list):
                raise _bad(path, 'invalid closed guard selection')
            out.update(theta=theta, certificate=certificate, selection=selection)
        return out
    rid = found['result_id']
    if type(rid) is not str or len(rid) != 64 or any(c not in _HEX_DIGITS for c in rid):
        raise _bad(path, 'invalid result_id')
    sealed_str = found['sealed']
    if (type(sealed_str) is not str or len(sealed_str) < 2
            or not (sealed_str.startswith('{') and sealed_str.endswith('}'))):
        raise _bad(path, 'invalid sealed result text')
    try:
        sealed = sealed_str.encode('ascii')
    except UnicodeEncodeError as error:
        raise _bad(path, 'non-ASCII sealed result text') from error
    low_defect = _decode_rational(path, found['low_pair_defect'])
    high_defect = _decode_rational(path, found['high_pair_defect'])
    correction = _decode_correction(path, found['correction'], check)
    stability = _decode_tagged(path, found['stability'], check)
    if type(stability) is not dict or type(stability.get('closed_source_free')) is not bool or 'kind' not in stability:
        raise _bad(path, 'invalid stability')
    selection = _decode_tagged(path, found['closed_guard_selection'], check)
    if stability['closed_source_free']:
        if ('scalar' not in stability or type(stability.get('certificate')) is not dict
                or type(selection) is not dict):
            raise _bad(path, 'closed stability requires scalar, certificate and selection')
    elif selection is not None:
        raise _bad(path, 'open stability requires None closed_guard_selection')
    custody = _decode_tagged(path, found['input_conversion_custody'], check)
    if type(custody) is not dict:
        raise _bad(path, 'invalid input_conversion_custody')
    return dict(result_id=rid, sealed=sealed, low_pair_defect=low_defect, high_pair_defect=high_defect,
                limited=limited, stability=stability, correction=correction, closed_guard_selection=selection,
                stage_inventories=stage_inventories, input_conversion_custody=custody)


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

    def _read_json(self, kind, *, budget, read_category, decode_category, decode, check=None):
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
            text.enter_context(METER.burst(budget, st_size) if metered
                               else budget.reserve(st_size, category=read_category))
            data = path.read_bytes()
            cost = JSON.json_cost(data, check)
            if metered:
                text.close()
            # One json.loads and its decoding, no safe point inside: in a metered heat a declared single step
            # (geometry_inventory's pattern), whose closing reading brings the lease to what the process keeps.
            size = cost.decode_peak_bytes+cost.decode_retained_bytes
            with (METER.burst(budget, size) if metered
                  else budget.reserve(size, category=decode_category)):
                found = json.loads(data)
                data = None
                result = decode(path, found)
                found = None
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
