"""Failure-only capture of the inputs to the direct conservative heat finish."""
from contextlib import ExitStack
from fractions import Fraction
from hashlib import sha256
from itertools import count
import json
import os
from pathlib import Path
from time import time_ns

import numpy as np

from atlas_shared.execution.save_points import atomic_write, canonical

from .finish_arithmetic import rational


_schema = 'atlas.private.heat-finish-failure-bundle.r1'
_sequence = count()
_binary = ('old', 'capacity', 'source', 'dt', 'low_T', 'high_F')


class _DigestStream:
    """Non-seekable so ZIP appends descriptors instead of rewriting headers."""
    read = None  # NumPy recognises file objects by the presence of read.

    def __init__(self, stream, digest, check):
        self.stream, self.digest, self.check = stream, digest, check

    def write(self, data):
        self.check()
        self.digest.update(data)
        return self.stream.write(data)

    def flush(self):
        self.stream.flush()


def _parts(value):
    if isinstance(value, (float, np.floating)):
        return value.as_integer_ratio()
    return value.numerator, value.denominator


def _pack(arrays, name, values, reserve, check):
    """Size once, retaining offsets for direct placement of both unsigned magnitudes."""
    size = len(values)
    num = arrays[name+'_num_offsets'] = np.zeros(size+1, dtype=np.int64)
    den = arrays[name+'_den_offsets'] = np.zeros(size+1, dtype=np.int64)
    signs = arrays[name+'_signs'] = np.empty(size, dtype=np.int8)
    largest = 0
    for i, value in enumerate(values):
        if i % 4096 == 0:
            check()
        n, d = _parts(value)
        signs[i] = 0 if not n else (1 if n > 0 else -1)
        a, b = (n.bit_length()+7)//8, (d.bit_length()+7)//8
        num[i+1], den[i+1] = num[i]+a, den[i]+b
        largest = max(largest, a, b)
    reserve(int(num[-1])+int(den[-1])+8*largest)
    nb = arrays[name+'_num_bytes'] = np.empty(int(num[-1]), dtype=np.uint8)
    db = arrays[name+'_den_bytes'] = np.empty(int(den[-1]), dtype=np.uint8)
    out_n, out_d = memoryview(nb), memoryview(db)
    for i, value in enumerate(values):
        if i % 4096 == 0:
            check()
        n, d = _parts(value)
        out_n[num[i]:num[i+1]] = abs(int(n)).to_bytes(int(num[i+1]-num[i]), 'big')
        out_d[den[i]:den[i+1]] = int(d).to_bytes(int(den[i+1]-den[i]), 'big')


def capture(folder, call_id, cell_ids, method, stage, old, capacity, dt, source, walls,
            low, weights, temperature, transfers, face_ids, target, layers, budget, check):
    """Commit a fresh archive, then publish its JSON record as the completion marker."""
    with ExitStack() as leases:
        def reserve(size):
            if not leases.enter_context(budget.try_reserve(size, category='failure-capture-heat-finish')):
                raise MemoryError('Insufficient budget for heat failure capture')

        check()
        # Numeric columns, offsets, indexed identifiers, JSON encoder and ZIP metadata.
        reserve((2 << 20)+1024*(len(old)+len(face_ids)))
        face_key = sha256(canonical(face_ids)).hexdigest()
        tag = sha256(f'{call_id}:{face_key}:{method}'.encode()).hexdigest()[:16]
        stem = f'finish-{tag}-{os.getpid()}-{next(_sequence)}-{time_ns()}'
        folder = Path(folder)
        archive, record = folder/(stem+'.npz'), folder/(stem+'.json')
        arrays = {key: np.asarray(value, dtype=np.float64) for key, value in
                  zip(_binary, (old, capacity, source, dt, temperature, transfers), strict=True)}
        if len(low.get('uniform_cells', ())):
            arrays['uniform_cells'] = np.asarray(low['uniform_cells'], dtype=bool)
        faces = low['faces']
        first = arrays['face_i'] = np.empty(len(faces), dtype=np.int64)
        second = arrays['face_j'] = np.empty(len(faces), dtype=np.int64)
        flux = []
        for f, (i, j, amount) in enumerate(faces):
            if f % 4096 == 0:
                check()
            first[f], second[f] = i, -1 if j is None else j
            flux.append(amount)
        exact = dict(low_conductances=weights, low_energy=low['energy'], low_face_flux=flux,
                     low_residual=low['residual_exact'], target=[rational(target)])
        if layers is not None:
            exact['layers_moves'] = layers.moves.values()
            for field in ('old', 'background', 'delta', 'rock_bounds_k', 'wall_in_j'):
                values = getattr(layers, field)
                if values is not None:
                    exact['layers_'+field] = values
        for name, values in exact.items():
            _pack(arrays, name, values, reserve, check)

        # NumPy streams up to 16 MiB per write. Allow input, compressed output and zlib scratch.
        reserve(4*min(16 << 20, max(value.nbytes for value in arrays.values())))
        digest = sha256()

        def write(stream):
            np.savez_compressed(_DigestStream(stream, digest, check), allow_pickle=False, **arrays)

        folder.mkdir(parents=True, exist_ok=True)
        atomic_write(archive, write, encoding=None)
        try:
            check()
            data = canonical(dict(
                schema=_schema, npz_filename=archive.name, npz_sha256=digest.hexdigest(),
                call_id=call_id, producer_revision=method, stage=stage, cell_ids=cell_ids,
                face_ids=face_ids, normalized_boundary=walls, layers_present=layers is not None,
                layers_closed=[] if layers is None else sorted(layers.closed),
                layers_move_face_ids=[] if layers is None else list(layers.moves),
                has_rock_bounds_k='layers_rock_bounds_k' in exact, has_wall_in_j='layers_wall_in_j' in exact))
            atomic_write(record, data)
        except BaseException:
            try:
                archive.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return dict(status='captured', npz=str(archive), json=str(record),
                    npz_sha256=digest.hexdigest(), json_sha256=sha256(data).hexdigest())


def _unpack(arrays, name):
    if name+'_signs' not in arrays.files:
        return None
    num, den = arrays[name+'_num_offsets'], arrays[name+'_den_offsets']
    nb, db = memoryview(arrays[name+'_num_bytes']), memoryview(arrays[name+'_den_bytes'])
    return [Fraction(int(sign)*int.from_bytes(nb[num[i]:num[i+1]], 'big'),
                     int.from_bytes(db[den[i]:den[i+1]], 'big'))
            for i, sign in enumerate(arrays[name+'_signs'])]


def load_failure_bundle(json_path):
    """Return finish arguments and metadata. The replay caller supplies its own budget."""
    from .forward_kernel import Layers

    path = Path(json_path)
    meta = json.loads(path.read_bytes())
    if meta['schema'] != _schema:
        raise ValueError('Unsupported heat finish failure bundle')
    with np.load(path.with_name(meta['npz_filename']), allow_pickle=False) as arrays:
        args = {name: arrays[name].tolist() for name in _binary}
        for name in ('low_energy', 'low_conductances', 'low_residual'):
            args[name] = _unpack(arrays, name)
        args['target'], = _unpack(arrays, 'target')
        args['low_faces'] = [(int(i), None if j == -1 else int(j), amount)
                             for i, j, amount in zip(arrays['face_i'], arrays['face_j'],
                                                    _unpack(arrays, 'low_face_flux'), strict=True)]
        args['face_ids'] = meta['face_ids']
        args['normalized_boundary'] = {k: tuple(v) for k, v in meta['normalized_boundary'].items()}
        args['layers'] = None
        if meta['layers_present']:
            moves = dict(zip(meta['layers_move_face_ids'], _unpack(arrays, 'layers_moves'), strict=True))
            bounds = _unpack(arrays, 'layers_rock_bounds_k')
            args['layers'] = Layers(frozenset(meta['layers_closed']), _unpack(arrays, 'layers_old'), moves,
                                    _unpack(arrays, 'layers_background'), _unpack(arrays, 'layers_delta'),
                                    None if bounds is None else tuple(bounds), _unpack(arrays, 'layers_wall_in_j'))
    return args, meta
