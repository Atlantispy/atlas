"""JSON records for one accepted moving group's scores and physical supports."""
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from .contact_score import Term


def _identity(value):
    """Only patch sets are unordered. Keep wall coordinates exact, including mesh binary64 values."""
    if isinstance(value, tuple):
        return [_identity(item) for item in value]
    if isinstance(value, frozenset):
        return {'faces': sorted(value)}
    if value is None or type(value) in (str, int):
        return value
    return {'q': _enc(value)}


def _restore(value):
    if isinstance(value, list):
        return tuple(map(_restore, value))
    if isinstance(value, dict):
        return _q(value['q']) if 'q' in value else frozenset(value['faces'])
    return value


def _put(value):
    return None if value is None else _enc(value)


def _get(value):
    return None if value is None else _q(value)


def encode(judged, supports):
    """Pair contact_score.judge results with contact_remap.supports before closing the mesh."""
    records = []
    for key in sorted(judged, key=lambda k: (k[0] or '', k[1], k[2])):
        row = judged[key]
        terms = {cause: [_put(t.interval_j), _put(t.since_birth_j), t.bound] for cause, t in row['terms'].items()}
        saved = dict(row, terms=terms, heat_j=_put(row['heat_j']), scale_j=list(map(_put, row['scale_j'])),
                     error_j=list(map(_enc, row['error_j'])))
        if 'capacity_j_k' in row:
            saved['capacity_j_k'] = _enc(row['capacity_j_k'])
        records.append([_identity(key), saved, _identity(supports.get(key))])
    return records


def decode(records):
    """Return before, old for contact_remap.remap(rows, before, old, current, cell_map)."""
    before, old = {}, {}
    for raw, saved, support in records:
        key = _restore(raw)
        terms = {cause: Term(_get(now), _get(total), bound) for cause, (now, total, bound) in saved['terms'].items()}
        row = dict(saved, terms=terms, heat_j=_get(saved['heat_j']), scale_j=tuple(map(_get, saved['scale_j'])),
                   error_j=tuple(map(_q, saved['error_j'])))
        if 'capacity_j_k' in saved:
            row['capacity_j_k'] = _q(saved['capacity_j_k'])
        before[key] = row
        if support is not None:
            old[key] = _restore(support)
    return before, old
