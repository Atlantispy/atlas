"""#91: a native differential thermal mesh, saved whole as it completes and taken by a later run of the same build.

The file holds the mesh's own canonical record (ExteriorMesh._json), named by what the mesh is built from: the
endpoint, the funding, the bounds and the closure by their content identities, the supports' identities and every
option that enters the build. A run reopened in the save folder the restart selected (the heat saves' folder,
functionals_parallel.FACES_VARIABLE, so a package change keeps or parks it with the heat faces) takes the mesh
instead of building it. Resume never redoes: an absent file is unfinished work and is built; a committed file that
cannot be read or booked stops the run (the save stays for the next resume). Without the folder nothing is saved.

The file is the record's length (eight bytes) and its zlib stream (#147: about a third of the text), committed whole by
save_points.atomic_write, so a stop never leaves a part file under the name. A plain .json of an earlier build is still
taken. Ruling (#91): the save format's own checks only, no resume-time digest. The native bytes are taken as
written (the native mesh is its own encoding); a compact record is parsed and its supports checked (restored_record).
"""
import hashlib
import json
import os
import time
import zlib
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path

from atlas_shared.execution import process_meter as METER
from atlas_shared.execution import save_points as SP
from atlas_tectonics.integration.resources import canonical_json

from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics._private.integration.heat import issuer_resources as JSON

SCHEMA = 'atlas.private.differential-mesh-save.r1'
_RUN: ContextVar[dict | None] = ContextVar('atlas_mesh_save_run', default=None)


@contextmanager
def capture(record):
    """Attach events to this workload's next normal receipt write, including on failure."""
    token = _RUN.set(record)
    try:
        yield
    finally:
        _RUN.reset(token)


def open_save(funding, bounds, support_ids, *, endpoint, closed_graph, options, compact):
    """The save of one mesh build, or None: no folder set. ``support_ids()`` gives the supports' identifiers in the
order the builder records them, asked only when a folder is set. A compact build saves its record before packing."""
    folder = os.environ.get(FP.FACES_VARIABLE, '')
    if not folder or not Path(folder).is_absolute():
        return None
    name = dict(schema=SCHEMA, endpoint=endpoint, funding_id=funding.funding_id, bounds_id=bounds.bounds_id,
                support_ids=support_ids(), compact=compact,
                closed_graph_id=None if closed_graph is None else closed_graph.geometry_id,
                # Typed: the string '1' is not the integer 1, so a warm save never admits what a cold build refuses.
                options={key: [type(value).__name__, str(value)] for key, value in sorted(options.items())})
    key = hashlib.sha256(json.dumps(name, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
    return MeshSave(Path(folder), key, endpoint=endpoint, compact=compact)


def encoded_record(record):
    """A compact build's record as canonical JSON, its shared supports named by identity (the caller re-supplies
    them, live_mesh_patch.support_table)."""
    tables = dict(record['support_tables'], differential_supports=sorted(record['support_tables']['differential_supports']))
    return canonical_json(dict(record, support_tables=tables))


def restored_record(data, support_table, budget):
    """The record encoded_record saved, with this build's supports in place; a save of other supports refuses."""
    cost = JSON.json_cost(data)
    # One json.loads, no safe point inside: metered, a declared single step (predictor_saves.take's pattern).
    with (METER.burst(budget, cost.decode_peak_bytes) if METER.active(budget) is not None
          else budget.reserve(cost.decode_peak_bytes, category='differential-thermal-mesh-save-decode')):
        record = json.loads(data)
        data = None
    tables = record['support_tables']
    if tables['differential_supports'] != sorted(support_table):
        raise ValueError('a saved differential mesh of other supports')
    tables['differential_supports'] = support_table
    return record


def _compress(data, file):
    """Write the length and the zlib stream a piece at a time, so the compressed text is never held."""
    file.write(len(data).to_bytes(8, 'little'))
    packer, view = zlib.compressobj(1), memoryview(data)
    for at in range(0, len(data), 1 << 20):
        file.write(packer.compress(view[at:at+(1 << 20)]))
    file.write(packer.flush())


class MeshSave:
    def __init__(self, folder, key, *, endpoint, compact):
        self.folder, self.key = folder, key
        self.endpoint, self.compact = endpoint, compact
        self.path = folder/f'{key}.mesh-r1.z'
        self.plain = folder/f'{key}.mesh-r1.json'       # an earlier build's

    def _record(self, status, **details):
        record = _RUN.get()
        if record is not None:
            record.setdefault('mesh_saves', []).append(dict(
                endpoint=self.endpoint, compact=self.compact, key=self.key, status=status, **details))

    def note_restored(self, size):
        """Only the consumer knows when the saved bytes have become a usable mesh."""
        self._record('restored', bytes=size)

    def take(self, budget):
        """The saved record's bytes, or None when there is none. A committed file that cannot be read or booked, or
is empty, raises. Metered, the read is a declared step whose closing reading brings the lease to the
bytes kept; the caller books them for their life (differential_mesh._owned_mesh, restored_record)."""
        try:
            SP.plain_path(self.folder, directory=True)
            packed = os.path.lexists(self.path)
            path = SP.plain_path(self.path if packed else self.plain, directory=False)
        except FileNotFoundError:                           # no save: unfinished work; any other error stops
            return None
        size = path.stat().st_size
        with path.open('rb') as file, ExitStack() as held:
            length = int.from_bytes(file.read(8), 'little') if packed else 0
            held.enter_context(METER.burst(budget, size+length) if METER.active(budget) is not None
                               else budget.reserve(size+length, category='differential-thermal-mesh-save-read'))
            data = file.read()
            if packed:
                try:                                        # sized once: a decompressobj would hold the text twice
                    data = zlib.decompress(data, bufsize=max(length, 1))
                except zlib.error as error:
                    raise ValueError(f'{path.name}: a damaged saved differential mesh') from error
            if not data or packed and length != len(data):  # atomic_write never commits an empty record
                raise ValueError(f'{path.name}: an empty or damaged saved differential mesh')
            return data

    def save(self, data):
        """Commit the record whole (atomic_write) and report its write cost; a disk error is reported and the run
goes on without the save."""
        cost, began = SP.WriteCost(), time.perf_counter()
        try:
            SP.ordinary_path(self.folder.parent, existing=True)
            self.folder.mkdir(exist_ok=True)
            SP.plain_path(self.folder, directory=True)
            SP.atomic_write(self.path, lambda file: _compress(data, file), encoding=None)
            stored = self.path.stat().st_size
        except (OSError, SP.SavePointRefused) as error:
            self._record('not saved', error=type(error).__name__)
            print(json.dumps(dict(stage='differential mesh save', saved=False,
                                  error=f'{type(error).__name__}: {error}')), flush=True)
            return
        cost.add(stored, began)
        written = cost.record()
        self._record('saved', bytes=len(data), stored_bytes=written['written_bytes'], write_seconds=written['write_seconds'])
        print(json.dumps(dict(stage='differential mesh save', saved=True, **written)), flush=True)
