"""#91 Slice 2: the forward kernel's LOW and LOW+HIGH predictors, saved as each completes.

#91 Slice 2b (11 Dec): a save game. A restart of the same heat call (the same ``call_id``, the call
snapshot's content identity) in the save folder the restart selected takes the LOW and HIGH pair and runs only
FINISH and what follows it, or takes LOW alone and runs the rest without the LOW solve. FINISH, projection and publication always run live. Each file holds the predictor fields FINISH consumes, in the
heat door's exact encoding (door._view; floats are not saved: FINISH's other inputs are recomputed). Files sit
beside the saved faces (functionals_parallel.FACES_VARIABLE) as plain JSON written whole (atomic_write), so a file
that exists is complete and is read back as it is, not hashed again. Resume never redoes: an absent file is
unfinished work and is computed; a committed file that cannot be read, decoded or held within the budget stops the
heat (recoverable: the save stays for the next resume). Without the folder or
an identity nothing is saved or taken.
"""
import hashlib
import json
import os
from pathlib import Path
from time import perf_counter

from atlas_shared.execution import save_points as SP
from atlas_shared.execution.budgets import MemoryLimitError

from atlas_tectonics._private.integration.heat import door as DOOR
from atlas_tectonics._private.integration.heat import functionals_parallel as FP

SCHEMA = 'atlas.private.heat-predictor-save.r4'
KINDS = {'low': ('low',), 'low-high': ('low', 'high')}
CHUNK = 1 << 20                  # bytes of text held before each write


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

    def _path(self, kind):
        return self.folder/f'{self.key}.heat-{kind}.json'

    def take(self, kind, *, budget):
        """{name: FINISH view} of a saved predictor set, or None when there is none. A committed file that cannot be
read, decoded or booked raises (MemoryLimitError, OSError or ValueError): it is never recomputed in its place. The
caller records the kind in ``taken`` once it keeps the views and skips the stages they replace.

The caller books the views it keeps (held()); the text and its parse are booked here while held: the door's
ALLOWANCE an entry, and an entry takes at least 8 bytes of text."""
        path = self._path(kind)
        try:
            SP.plain_path(self.folder, directory=True)      # a folder reached through a link is refused, as in save()
            SP.plain_path(path, directory=False)
        except FileNotFoundError:                           # no save: unfinished work; any other error stops
            return None
        size = path.stat().st_size
        with budget.reserve((DOOR.COPIES+DOOR.ALLOWANCE//8)*size, category='heat-predictor-save-read'):
            found = json.loads(path.read_bytes())
            if type(found) is not dict or found.get('schema') != SCHEMA:
                raise ValueError(f'{path.name}: a saved predictor file of another format')
            body = found.get('views')
            found = None
            if (type(body) is not dict or set(body) != set(KINDS[kind]) or type(body['low']) is not dict
                    or 'energy' not in body['low']):
                raise ValueError(f'{path.name}: a saved predictor file without the views FINISH reads')
            try:
                views = {name: DOOR._decoded_view(body[name]) for name in KINDS[kind]}
            except (KeyError, TypeError, IndexError, AttributeError) as error:
                raise ValueError(f'{path.name}: a saved predictor view that does not decode: {error}') from error
        return views

    def save(self, kind, views, *, budget, view_bytes=0, check=None):
        """Write the FINISH views; ``views`` may be a callable making them, ``view_bytes`` then the bytes they take.

A refused booking or a disk error is noted, never raised: the heat goes on without the save. ``check`` (the heat's
guard) runs after every CHUNK written, so the process meter keeps reading through a long save; what it raises
stops the heat as anywhere else."""
        stopped = []
        try:
            booking = budget.reserve(view_bytes, category='heat-predictor-save-views')
            booking.__enter__()
        except MemoryLimitError as error:
            self.notes.append(f'{kind}: not saved, the budget refused the booking: {error}')
            return
        try:
            views = views() if callable(views) else views
            # Streamed a CHUNK at a time: a whole text and the body's small lists, freed at once, left their
            # arenas resident above the returned booking, and the process meter refused the heat (aiv345-live).
            with budget.reserve(2*CHUNK, category='heat-predictor-save-text'):
                self.folder.mkdir(exist_ok=True)
                SP.plain_path(self.folder, directory=True)      # a folder reached through a link is refused
                began = perf_counter()
                written = [0]

                def write(stream):
                    buffer = bytearray()

                    def put(text):
                        buffer.extend(text.encode('utf-8'))
                        if len(buffer) >= CHUNK:
                            stream.write(buffer)
                            written[0] += len(buffer)
                            buffer.clear()
                            if check is not None:
                                try:
                                    check()
                                except BaseException as error:
                                    stopped.append(error)
                                    raise
                    put('{"schema":'+json.dumps(SCHEMA)+',"views":{')
                    for n, name in enumerate(sorted(views)):
                        put(('' if n == 0 else ',')+json.dumps(name)+':')
                        DOOR.write_view(put, views[name], name == 'low')
                    put('}}')
                    stream.write(buffer)
                    written[0] += len(buffer)
                SP.atomic_write(self._path(kind), write, encoding=None)
                self.cost.add(written[0], began)
            self.written.append(kind)
        except MemoryLimitError as error:
            if stopped:
                raise
            self.notes.append(f'{kind}: not saved, the budget refused the text: {error}')
        except (OSError, ValueError) as error:      # ValueError: the refusal of a folder that is not plain
            if stopped:
                raise
            self.notes.append(f'{kind}: not saved: {type(error).__name__}: {error}')
        finally:
            booking.__exit__(None, None, None)

    def record(self):
        return dict(key=self.key, taken=self.taken, written=self.written, notes=self.notes, **self.cost.record())


def held(views):
    """Bytes the views take, as the door books them (texts plus ALLOWANCE an entry)."""
    return sum(text+DOOR.ALLOWANCE*entries
               for text, entries in (DOOR.view_text(view, name == 'low') for name, view in views.items()))
