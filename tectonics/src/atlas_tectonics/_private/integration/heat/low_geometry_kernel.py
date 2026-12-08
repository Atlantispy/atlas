"""Private LOW rows from an already issued exact native metric complex.

No probe imports, payload revalidation, solver, native issuance or full resource
admission. The caller owns the immutable geometry and must prospectively admit
the output Python/exact workset. This is the same harmonic-normal LOW, not a
claim of high-order accuracy on skew cells. No alternative geometry is built.
"""
from concurrent.futures import CancelledError
from fractions import Fraction as Q


def _binary(value):
    value = float(value)
    return Q(value)


def _check(cancel):
    if cancel is not None and cancel():
        raise CancelledError('Issued-metric LOW preparation cancelled')


def prepare_geometry(geometry, conductivity, boundary, *, cancel=None):
    from atlas_tectonics._exact_runtime import selected
    G = selected.library()
    _check(cancel)
    count = len(geometry._cells)
    try:
        values = list(conductivity)
    except TypeError:
        values = [conductivity]*count
    k = list(map(_binary, values))
    face_ids, incidence = geometry._face_ids, geometry._incidence
    exposed = {fid for fid, linked in zip(face_ids, incidence, strict=True) if len(linked) == 1}
    normalised = {}
    for fid in exposed:
        kind, value = boundary.get(fid, ('power', 0.))
        normalised[fid] = (kind, float(_binary(value)))
    rows = []
    for fi, (fid, linked) in enumerate(zip(face_ids, incidence, strict=True)):
        _check(cancel)
        i, sign = linked[0]
        first = geometry._cells[i]
        slot = first[2].index(fi)
        normal = first[5][slot]
        area_squared = sum(value*value for value in normal)
        distances = [geometry._cells[owner][6][geometry._cells[owner][2].index(fi)]
                     for owner, _ in linked]
        if len(linked) == 2:
            j, _ = linked[1]
            conductance = area_squared/(distances[0]/k[i]+distances[1]/k[j])
            weights = [(('cell', i), sign*conductance), (('cell', j), -sign*conductance)]
            kind = 'interior'
        elif normalised[fid][0] == 'temperature':
            conductance = k[i]*area_squared/distances[0]
            weights = [(('cell', i), sign*conductance), (('wall', fid), -sign*conductance)]
            kind = 'temperature'
        else:
            conductance, weights, kind = Q(0), [(('power', fid), Q(sign))], 'power'
        rows.append(dict(face_id=fid, owners=list(linked), kind=kind,
            weights=[(key, G.mpq(value.numerator, value.denominator)) for key, value in weights],
            conductance=conductance, owner_normal_distances=distances))
    _check(cancel)
    return dict(rows=rows, boundary=normalised, conductivity=k, cells=count,
                face_ids=list(face_ids), geometry_id=geometry.geometry_id)


def ledger(prepared, temperature, dt, *, cancel=None, exact=None):
    """Exact original E/C face transfers, same order as frozen LOW r5.

    Conducted transfers are computed in the selected backend's rationals (on
    the Python route, Fractions as before) and returned as the same reduced
    Fractions. A caller's ``exact`` list also receives each face's transfer as
    that backend rational, in face order.
    """
    from atlas_shared.exact.exact_arithmetic import reduced_fraction

    from atlas_tectonics._exact_runtime import selected
    G = selected.library()
    if G is None:
        rational = finish = lambda value: value
    else:
        rational, finish = (lambda value: G.mpq(value.numerator, value.denominator)), reduced_fraction
    dt = Q(dt)
    step, cells = rational(dt), [rational(value) for value in temperature]
    raw, faces = [], []
    for row in prepared['rows']:
        _check(cancel)
        i, _ = row['owners'][0]
        kind, fid = row['kind'], row['face_id']
        if kind == 'interior':
            j = row['owners'][1][0]
            native = step*rational(row['conductance'])*(cells[i]-cells[j])
            amount = finish(native)
        elif kind == 'temperature':
            j = None
            native = step*rational(row['conductance'])*(cells[i]-rational(Q(prepared['boundary'][fid][1])))
            amount = finish(native)
        else:
            j = None
            amount = dt*Q(prepared['boundary'][fid][1])
            native = rational(amount)
        if exact is not None:
            exact.append(native)
        raw.append([(owner, owner_sign, amount if owner == i else -amount)
                    for owner, owner_sign in row['owners']])
        faces.append((i, j, amount))
    return raw, faces
