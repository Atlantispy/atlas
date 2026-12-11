"""#91 Slice 2: the forward kernel's LOW and LOW+HIGH predictors, saved as each completes.

A restart of the same heat call under the same build (the same ``call_id``, the call snapshot's content identity,
and the same execution identity, which carries the package version) takes the LOW and HIGH
pair and runs only FINISH and what follows it, or takes LOW alone and runs the rest without the LOW solve.
FINISH, projection and publication always run live. Each file holds the predictor fields FINISH consumes, in the
heat door's exact encoding (door._view; floats are not saved: FINISH's other inputs are recomputed). Files sit
beside the saved faces (functionals_parallel.FACES_VARIABLE) as one record of the faces' own format (lengths, head,
body, sha256: functionals_parallel._record), written whole (atomic_write). A file that cannot be read, fails its
sha256 or does not match is a miss and the predictor is computed; it never stops the heat. Without the folder or
an identity nothing is saved or taken.
"""
import json
import os
from pathlib import Path
from time import perf_counter

from atlas_shared.execution import save_points as SP
from atlas_shared.execution.budgets import MemoryLimitError

from atlas_tectonics._private.integration.heat import door as DOOR
from atlas_tectonics._private.integration.heat import functionals_parallel as FP

SCHEMA = 'atlas.private.heat-predictor-save.r2'
CONTRACT = 'heat-low-high-predictors-r1'
KINDS = {'low': ('low',), 'low-high': ('low', 'high')}


def open_saves(identity, execution):
    """The saves of one heat call, or None: no folder set or no call identity.

``execution``: the call's execution identity. The call_id drops it (regional.execution.CONTENT_DROPPED), so it
is keyed here: a package change never takes these files."""
    folder = os.environ.get(FP.FACES_VARIABLE, '')
    if not folder or identity is None or execution is None or not Path(folder).is_absolute():
        return None
    binding, key = SP.producer_save_key(schema=SCHEMA, contract=CONTRACT, runtime_sha256=FP.save_runtime_sha256(),
                                        ledger_ancestry={}, request=dict(kernel='forward_kernel'),
                                        inputs=dict(call_id=identity, execution=execution))
    return Saves(Path(folder), key, json.loads(binding))


class Saves:
    def __init__(self, folder, key, binding):
        self.folder, self.key, self.binding = folder, key, binding
        self.notes, self.taken, self.written, self.cost = [], [], [], SP.WriteCost()

    def _path(self, kind):
        return self.folder/f'{self.key}.heat-{kind}.json'

    def any(self):
        return any(os.path.lexists(self._path(kind)) for kind in KINDS)

    def take(self, kind, *, budget):
        """{name: FINISH view} of a saved predictor set, or None: a miss, noted when the file was unusable. The caller
records the kind in ``taken`` once it keeps the views and skips the stages they replace.

The caller books the views it keeps (held()); the text and its parse are booked here while held: the door's
ALLOWANCE an entry, and an entry takes at least 8 bytes of text."""
        path = self._path(kind)
        if not os.path.lexists(path):
            return None
        try:
            SP.plain_path(path, directory=False)
            size = path.stat().st_size
            with budget.reserve((DOOR.COPIES+DOOR.ALLOWANCE//8)*size, category='heat-predictor-save-read'):
                with path.open('rb') as stream:
                    found = FP._whole(stream, 0, size)
                if found is None or found[2] != size:
                    raise ValueError('a saved predictor file that is cut off or fails its sha256')
                head, text, _ = found
                found = None
                if type(head) is not dict or (head.get('schema'), head.get('key'), head.get('kind'),
                                              head.get('binding')) != (SCHEMA, self.key, kind, self.binding):
                    raise ValueError('a saved predictor file of another call or kind')
                body = json.loads(text)
                text = None
                if type(body) is not dict or set(body) != set(KINDS[kind]) or 'energy' not in body['low']:
                    raise ValueError('a saved predictor file without the views FINISH reads')
                views = {name: DOOR._decoded_view(body[name]) for name in KINDS[kind]}
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, MemoryLimitError) as error:
            self.notes.append(f'{kind}: saved predictors not taken: {type(error).__name__}: {error}')
            return None
        return views

    def save(self, kind, views, *, budget, view_bytes=0):
        """Write the FINISH views; ``views`` may be a callable making them, ``view_bytes`` then the bytes they take.

A refused booking or a disk error is noted, never raised: the heat goes on without the save."""
        try:
            booking = budget.reserve(view_bytes, category='heat-predictor-save-views')
            booking.__enter__()
        except MemoryLimitError as error:
            self.notes.append(f'{kind}: not saved, the budget refused the booking: {error}')
            return
        try:
            views = views() if callable(views) else views
            size = DOOR.COPIES*(view_bytes or held(views))
            with budget.reserve(size, category='heat-predictor-save-text'):
                body = {name: DOOR._view(view, name == 'low') for name, view in views.items()}
                views = None
                data = FP._record(dict(schema=SCHEMA, key=self.key, kind=kind, binding=self.binding),
                                  json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8'))
                body = None
                self.folder.mkdir(exist_ok=True)
                SP.plain_path(self.folder, directory=True)      # a folder reached through a link is refused
                began = perf_counter()
                SP.atomic_write(self._path(kind), data)
                self.cost.add(len(data), began)
            self.written.append(kind)
        except MemoryLimitError as error:
            self.notes.append(f'{kind}: not saved, the budget refused the text: {error}')
        except (OSError, ValueError) as error:      # ValueError: the refusal of a folder that is not plain
            self.notes.append(f'{kind}: not saved: {type(error).__name__}: {error}')
        finally:
            booking.__exit__(None, None, None)

    def record(self):
        return dict(key=self.key, taken=self.taken, written=self.written, notes=self.notes, **self.cost.record())


def held(views):
    """Bytes the views take, as the door books them (texts plus ALLOWANCE an entry)."""
    return sum(text+DOOR.ALLOWANCE*entries
               for text, entries in (DOOR.view_text(view, name == 'low') for name, view in views.items()))
