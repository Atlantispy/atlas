"""#91 Slice 2: the forward kernel's LOW and LOW+HIGH predictors, saved as each completes.

#91 Slice 2b (11 Dec): a save game. A restart of the same heat call (the same ``call_id``, the call
snapshot's content identity) in the save folder the restart selected takes the LOW and HIGH pair and runs only
FINISH and what follows it, or takes LOW alone and runs the rest without the LOW solve. FINISH, projection and publication always run live. Each file holds the predictor fields FINISH consumes, in the
heat door's exact encoding (door._view; floats are not saved: FINISH's other inputs are recomputed). Files sit
beside the saved faces (functionals_parallel.FACES_VARIABLE) as plain JSON streamed to a temporary file and committed whole (atomic_write), so a file
that exists is complete and is read back as it is, not hashed again. Resume never redoes: an absent file is
unfinished work and is computed; a committed file that cannot be read, decoded or held within the budget stops the
heat (recoverable: the save stays for the next resume). Without the folder or
an identity nothing is saved or taken.
"""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
from time import perf_counter

from atlas_shared.execution import process_meter as METER
from atlas_shared.execution import save_points as SP
from atlas_shared.execution.budgets import MemoryLimitError

from atlas_tectonics._private.integration.heat import door as DOOR
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics._private.integration.heat import issuer_resources as JSON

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

    def take(self, kind, *, budget, check=None):
        """{name: FINISH view} of a saved predictor set, or None when there is none. A committed file that cannot be
read, decoded or booked raises (MemoryLimitError, OSError or ValueError): it is never recomputed in its place. The
caller records the kind in ``taken`` once it keeps the views and skips the stages they replace.

The caller books the views it keeps (held()); the text, its parse and the decoding are booked here while held,
from issuer_resources.json_cost of the text."""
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
                               else budget.reserve(st_size, category='heat-predictor-save-read'))
            data = path.read_bytes()
            cost = JSON.json_cost(data, check)
            if metered:
                text.close()
            # One json.loads and its decoding, no safe point inside: in a metered heat a declared single step
            # (geometry_inventory's pattern), whose closing reading brings the lease to what the process keeps.
            # The parse holds at most decode_peak_bytes; the decoded views, built while the parse is held, are no
            # larger than it (an integer is no larger than its hex text, a tuple than its list).
            size = cost.decode_peak_bytes+cost.decode_retained_bytes
            with (METER.burst(budget, size) if metered
                  else budget.reserve(size, category='heat-predictor-save-decode')):
                found = json.loads(data)
                data = None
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
                body = None
        return views

    def save(self, kind, views, *, budget, view_bytes=0, check=None):
        """Write the FINISH views; ``views`` may be a callable making them, ``view_bytes`` then the bytes they take.

A refused booking or a disk error is noted and the heat goes on without the save. The text is streamed a CHUNK at a
time and ``check`` (the heat's guard) runs after each, so the process meter keeps reading through a long save; a
refusal of the guard or of the meter itself (in a booking or in ``views``) stops the heat as anywhere else."""
        with ExitStack() as bookings:
            if not self._booked(bookings, kind, budget, view_bytes, 'heat-predictor-save-views'):
                return
            views = views() if callable(views) else views
            if not self._booked(bookings, kind, budget, 2*CHUNK, 'heat-predictor-save-text'):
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
                        if check is not None:
                            check()
                put('{"schema":'+json.dumps(SCHEMA)+',"views":{')
                for n, name in enumerate(sorted(views)):
                    put(('' if n == 0 else ',')+json.dumps(name)+':')
                    DOOR.write_view(put, views[name], name == 'low')
                put('}}')
                if buffer:
                    stream.write(buffer)
                    written[0] += len(buffer)
            try:
                self.folder.mkdir(exist_ok=True)
                SP.plain_path(self.folder, directory=True)      # a folder reached through a link is refused
                began = perf_counter()
                SP.atomic_write(self._path(kind), write, encoding=None)
            except (OSError, SP.SavePointRefused) as error:
                self.notes.append(f'{kind}: not saved: {type(error).__name__}: {error}')
                return
            self.cost.add(written[0], began)
        self.written.append(kind)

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
        return dict(key=self.key, taken=self.taken, written=self.written, notes=self.notes, **self.cost.record())


def held(views):
    """Bytes the views take, as the door books them (texts plus ALLOWANCE an entry)."""
    return sum(text+DOOR.ALLOWANCE*entries
               for text, entries in (DOOR.view_text(view, name == 'low') for name, view in views.items()))
