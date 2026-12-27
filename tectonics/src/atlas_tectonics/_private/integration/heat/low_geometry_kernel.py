"""Private LOW rows from an already issued exact native metric complex.

No probe imports, payload revalidation, solver, native issuance or full resource
admission. The caller owns the immutable geometry and must prospectively admit
the output Python/exact workset. This is the same harmonic-normal LOW, not a
claim of high-order accuracy on skew cells. No alternative geometry is built.
"""
from concurrent.futures import CancelledError
from fractions import Fraction as Q


def _binary(value, exact=Q):
    return exact(float(value))


def _check(cancel):
    if cancel is not None and cancel():
        raise CancelledError('Issued-metric LOW preparation cancelled')


def normalised_boundary(geometry, boundary, *, cancel=None):
    """Exposed faces and their binary64 values for both LOW and restored FINISH inputs."""
    exposed = {fid for fid, linked in zip(geometry._face_ids, geometry._incidence, strict=True) if len(linked) == 1}
    normalised = {}
    for fid in exposed:
        _check(cancel)
        kind, value = boundary.get(fid, ('power', 0.))
        normalised[fid] = (kind, float(_binary(value)))
    return normalised


def prepare_geometry(geometry, conductivity, boundary, *, closed=frozenset(), cancel=None):
    """LOW rows. An inner face named in ``closed`` conducts nothing."""
    from atlas_tectonics._exact_runtime import selected
    G = selected.library()
    q_type = Q if G is None else G.mpq
    zero = q_type(0)
    _check(cancel)
    count = len(geometry._cells)
    try:
        values = list(conductivity)
    except TypeError:
        values = [conductivity]*count
    k = [_binary(value, q_type) for value in values]
    face_ids, incidence = geometry._face_ids, geometry._incidence
    normalised = normalised_boundary(geometry, boundary, cancel=cancel)
    rows = []
    for fi, (fid, linked) in enumerate(zip(face_ids, incidence, strict=True)):
        _check(cancel)
        i, sign = linked[0]
        first = geometry._cells[i]
        slot = first[2].index(fi)
        normal = first[5][slot]
        if G is None:
            area_squared = sum((value*value for value in normal), zero)
            distances = [geometry._cells[owner][6][geometry._cells[owner][2].index(fi)]
                         for owner, _ in linked]
        else:
            area_squared = sum((c*c for c in (q_type(v) for v in normal)), zero)
            distances = [q_type(geometry._cells[owner][6][geometry._cells[owner][2].index(fi)])
                         for owner, _ in linked]
        if len(linked) == 2:
            j, _ = linked[1]
            conductance = zero if fid in closed else area_squared/(distances[0]/k[i]+distances[1]/k[j])
            kind, far = 'interior', ('cell', j)
        elif normalised[fid][0] == 'temperature':
            conductance = k[i]*area_squared/distances[0]
            kind, far = 'temperature', ('wall', fid)
        else:
            conductance, kind = zero, 'power'
        if kind == 'power':
            weights = [(('power', fid), q_type(sign))]
        else:
            # The weights are the conductance itself and its negative: these rationals run to 20 KB, so no third copy.
            near, other = (conductance, -conductance) if sign == 1 else (-conductance, conductance)
            weights = [(('cell', i), near), (far, other)]
        rows.append(dict(face_id=fid, owners=list(linked), kind=kind, weights=weights, conductance=conductance))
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
        rational = lambda value: value if type(value) is Q else Q(value)
        finish = lambda value: value
    else:
        mpq = G.mpq
        rational = lambda value: value if type(value) is mpq else mpq(value)
        finish = reduced_fraction
    step, cells = rational(dt), [rational(value) for value in temperature]
    raw, faces = [], []
    for row in prepared['rows']:
        _check(cancel)
        i, _ = row['owners'][0]
        kind, fid = row['kind'], row['face_id']
        if kind == 'interior':
            j = row['owners'][1][0]
            native = step*rational(row['conductance'])*(cells[i]-cells[j])
        elif kind == 'temperature':
            j = None
            native = step*rational(row['conductance'])*(cells[i]-rational(prepared['boundary'][fid][1]))
        else:
            j = None
            native = step*rational(prepared['boundary'][fid][1])
        amount = finish(native)
        if exact is not None:
            exact.append(native)
        raw.append([(owner, owner_sign, amount if owner == i else -amount)
                    for owner, owner_sign in row['owners']])
        faces.append((i, j, amount))
    return raw, faces
