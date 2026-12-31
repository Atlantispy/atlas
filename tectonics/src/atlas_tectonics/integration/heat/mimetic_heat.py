"""Conservative hybrid-mimetic diffusion on a source-issued metric complex.

This is the diffusion operator, not a physical mesh certificate. The exterior
geometry producer must establish support, non-overlap and geometric error.
Exact metric identities here establish linear consistency and paired incidence.
Method: Droniou (2014), section 4, equations 42--44 (HFV/HMM formulation).
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, field
from fractions import Fraction as Q
import hashlib
import json
import math
from typing import Any, cast
import weakref

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import cg, LinearOperator

from atlas_shared.exact.exact_arithmetic import reduced_fraction
from atlas_tectonics._exact_runtime import selected
from atlas_tectonics._validation import TectonicsError, _float_quanta, scalar
from atlas_tectonics.integration.coupling.regional_inventory import _width
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
from atlas_tectonics.regional.heat3d import _cancel
from atlas_tectonics.integration.resources import canonical_json as _json, json_sha256 as _hash
from atlas_shared.execution.budgets import _ResizableLease
from atlas_tectonics.mechanics.stokes_execution import _native_lease

ALGEBRA = 1e-11                    # same linear/energy gate as native 3-D heat
# Cell-centred extremum-preserving discretisation (integration_extremum_heat):
# selected explicitly, it replaces the hybrid-mimetic solve for that plan.
EXTREMUM = 'extremum-multipoint'

_lib = selected.library()
_MPQ = None if _lib is None else _lib.mpq


def _q(pair, exact=Q):
    try:
        result = exact(int(pair[0], 16), int(pair[1], 16))
    except (ValueError, ZeroDivisionError) as exc:
        raise TectonicsError('invalid exact thermal metric') from exc
    return result


def _enc(value):
    kind = type(value)
    if kind is Q or (_MPQ is not None and kind is _MPQ):
        return [hex(value.numerator), hex(value.denominator)]
    if kind is int:
        return [hex(value), '0x1']
    value = Q(value)
    return [hex(value.numerator), hex(value.denominator)]


def _vector(value, exact=Q):
    if exact is Q:
        return tuple(map(_q, value))
    return tuple(_q(pair, exact) for pair in value)


def _dot(a, b, zero=Q(0)):
    return sum((x*y for x, y in zip(a, b)), zero)


def _moment_fails(vectors, centres, indexes, volume):
    """Exact reference first moments, after the caller's area-closure check."""
    return any(sum(n[i]*centres[fi][j] for n, fi in zip(vectors, indexes, strict=False)) !=
               (volume if i == j else 0) for i in range(3) for j in range(3))


_MOMENT_REFERENCE = _moment_fails


def _admitted_moment_fails(vectors, centres, indexes, volume, budget):
    """One complete bool-only operation; wrapped reference helpers stay visible."""
    if _moment_fails is not _MOMENT_REFERENCE:
        return _moment_fails(vectors, centres, indexes, volume)
    from atlas_tectonics.integration.geometry import volume_bounds as B
    kernel = B._resident()
    if kernel is B:
        return _moment_fails(vectors, centres, indexes, volume)
    return kernel._mimetic_moment_fails(vectors, centres, indexes, volume, budget)


def _retain(obj, size, budget):
    lease = budget.reserve(size, category='mimetic-heat-retained')
    lease.__enter__()
    weakref.finalize(obj, lease.__exit__, None, None, None)



def _positive_binary64_ratio(numerator, denominator):
    """One half-even projection, without overflowing either exact total."""
    exponent = numerator.bit_length()-denominator.bit_length()
    if exponent >= 0:
        if numerator < denominator << exponent:
            exponent -= 1
    elif numerator << -exponent < denominator:
        exponent -= 1
    quantum = max(exponent-52, -1074)
    if quantum >= 0:
        scaled, divisor = numerator, denominator << quantum
    else:
        scaled, divisor = numerator << -quantum, denominator
    significand, remainder = divmod(scaled, divisor)
    twice = remainder << 1
    if twice > divisor or twice == divisor and significand & 1:
        significand += 1
    if quantum > 971 or quantum == 971 and significand == 1 << 53:
        # Use NumPy's IEEE overflow operation so its active warn/raise/call/log
        # policy is retained; a Python big-int conversion must not select it.
        return float(np.float64(float.fromhex('0x1p1023'))/np.float64(.5))
    if quantum == -1074 and remainder and (
            significand < 1 << 52 or scaled << 2 < ((1 << 54)-1)*divisor):
        # Tininess is rounded to 53 bits with an unbounded exponent. Just
        # below minimum normal this includes values below N-u/4, even when
        # final binary64 rounding gives N. The tie at N-u/4 rounds to N.
        # The signalling operation does not supply or change the result.
        np.float64(float.fromhex('0x1p-1022'))/np.float64(3.)
    return math.ldexp(float(significand), quantum)


def _minimum_reference_positions(geometry):
    best, positions = None, []
    for ci, row in enumerate(geometry._cells):
        # Equal centres give the same order for face centres and offsets.
        # Borrow decoded rational vectors and preserve repeated face metrics.
        faces = tuple(sorted(zip(row[4], row[5], strict=False)))
        key = row[1], row[0], faces
        if best is None or key < best:
            best, positions = key, [ci]
        elif key == best:
            positions.append(ci)
    return tuple(positions)


def _prepare_reference_positions(geometry, budget):
    """Admit the exact-key scan, then retain only its minimum member positions."""
    from atlas_tectonics.integration.coupling.spatial_transport import _integer_storage
    from atlas_shared.execution.budgets import _preserve_workspace
    largest = faces = 1
    for row in geometry._cells:
        faces = max(faces, len(row[2]))
        for value in (row[0], *row[1]):
            largest = max(largest, value.numerator.bit_length(), value.denominator.bit_length())
        for vectors in (row[4], row[5]):
            for vector in vectors:
                for value in vector:
                    largest = max(largest, value.numerator.bit_length(), value.denominator.bit_length())
    nc = len(geometry._cells)
    retained = 1024+nc*(8+_integer_storage(nc.bit_length()))
    # Best/current sorted descriptors, list/tuple overlap, member positions,
    # and exact-comparison cross-products are simultaneously covered.
    scratch = 65536+512*faces+16*nc+8*_integer_storage(2*largest+1)
    owner = ExitStack()
    try:
        lease = owner.enter_context(_ResizableLease(budget, category='mimetic-reference-plan'))
        lease.resize(retained+scratch)
        positions = _minimum_reference_positions(geometry)
        lease.resize(retained)
        return positions, owner
    except BaseException as error:
        _failure_owner = _preserve_workspace(error, owner)
        raise


def _reference_temperature(old, capacity, positions, budget, cancel):
    """One physical caloric datum for binary and all precision/nonlinear routes."""
    try:
        if len(positions) == 1:
            return float(old[positions[0]]/capacity[positions[0]])
        from atlas_tectonics.integration.coupling.spatial_transport import _integer_storage
        from atlas_shared.execution.budgets import _workspace
        bits = 2098+(len(positions)-1).bit_length()
        # Both totals and their prior generations, term shifts/ratios, division
        # workspace, quotient/remainder/tie test and the final small conversion.
        work = (8192+12*_integer_storage(bits)+16*_integer_storage(bits+1077)+
                8*_integer_storage(1075))
        with _workspace(budget, work, 'mimetic-reference-step'):
            energy = capacitance = 0
            for at, ci in enumerate(positions):
                if not at % 32:
                    _cancel(cancel)
                energy += _float_quanta(old[ci])
                capacitance += _float_quanta(capacity[ci])
            return _positive_binary64_ratio(energy, capacitance)
    finally:
        # The plan owns these positions; an escaping frame must not borrow them.
        del positions


def _stream_encoding_capacity(record, budget):
    """Canonical bytes plus only the active iterencode path/token workspace."""
    from atlas_tectonics.integration.coupling.spatial_transport import _json_encoding_capacity
    from atlas_shared.execution.budgets import _workspace, _GrowingLease
    encoded, _ = _json_encoding_capacity(record, budget)
    active = set()
    largest = 32
    path_work = deepest = 0
    with _workspace(budget, 65536, 'mimetic-json-stream-scan') as workspace:
        scan = workspace.enter_context(_GrowingLease(budget))
        def visit(node, depth, entries):
            nonlocal largest, path_work, deepest
            if depth > deepest:
                scan.add(2048*(depth-deepest), category='mimetic-json-stream-scan')
                deepest = depth
            if isinstance(node, (dict, list, tuple)):
                identity = id(node)
                active.add(identity)
                if isinstance(node, dict):
                    entries += len(node)
                path_work = max(path_work, 2048*depth+128*entries)
                try:
                    if isinstance(node, dict):
                        for key, value in node.items():
                            visit(key, depth+1, entries)
                            visit(value, depth+1, entries)
                    else:
                        for value in node:
                            visit(value, depth+1, entries)
                finally:
                    active.remove(identity)
            elif isinstance(node, str):
                # ensure_ascii emits at most six bytes per BMP code point,
                # twelve per non-BMP point. This does not format/copy tokens.
                largest = max(largest, 2+(6 if node.isascii() else 12)*len(node))
            elif isinstance(node, int):
                largest = max(largest, 4+(abs(node).bit_length()*30103)//100000)
        visit(record, 1, 0)
    # One mutable full-output buffer; immutable returned bytes are funded by
    # the caller. Two successive Unicode tokens and their ASCII conversion
    # can overlap. Sorted-key tables persist along the whole ancestor path.
    return encoded, 65536+encoded+4*largest+path_work


def _stream_json(record, encoded_capacity, scratch, budget):
    """Same canonical bytes, without the C encoder's all-chunk accumulation."""
    from atlas_shared.execution.budgets import _workspace
    with _workspace(budget, scratch, 'mimetic-metric-encoding'):
        output = bytearray(encoded_capacity-64)
        view = memoryview(output)
        offset = 0
        encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), allow_nan=False)
        for chunk in encoder.iterencode(record):
            part = chunk.encode('ascii')
            end = offset+len(part)
            view[offset:end] = part
            offset = end
        return bytes(view[:offset])


def _metric_profile_capacity(cell_count, face_count, cells, faces, budget,
                             *, read_context=nullcontext, cleared=False, include_offsets=True):
    """The shared exact metric capacity arithmetic, over projected widths.

    With ``cleared`` each face also keeps the integers of ``_with_distances``.
    Without ``include_offsets`` ``retained`` has the face centres in place of the
    slot-4 offsets, and still the distances, for the caller that fills them.
    """
    from atlas_tectonics.integration.coupling.spatial_transport import (_rational_storage, _difference_bits,
        _sum_profile_bits, _add_profile)
    from atlas_tectonics.integration.resources import _integer_storage
    from atlas_shared.execution.budgets import _workspace
    with _workspace(budget, 65536+2048*face_count, 'mimetic-metric-capacity-scan'):
        with read_context():
            profiles = {}
            face_work = face_ids = face_centres = largest_parse = largest_claim = 0
            for key, id_width, centre, normal, claimed_count in faces:
                face_ids += id_width
                normal_storage = 0
                for at, bits in enumerate((*centre, *normal)):
                    storage = _rational_storage(bits)
                    face_work += storage
                    largest_parse = max(largest_parse, 8*storage+sum(bits))
                    if at >= 3:
                        normal_storage += storage
                    elif not include_offsets:
                        face_centres += storage
                if cleared:
                    # The area vector and its product with the centre, over the products of the denominators.
                    scale, area_scale = (sum(d for _, d in v) for v in (centre, normal))
                    area = max(n-d for n, d in normal)+area_scale
                    along = max(n-d+m-e for (n, d), (m, e) in zip(normal, centre, strict=True))+area_scale+scale+2
                    face_work += 256+3*_integer_storage(area)+sum(map(_integer_storage, (along, scale, area_scale)))
                if key is not None:
                    profiles[key] = centre, normal, normal_storage
                largest_claim = max(largest_claim, 256*claimed_count)
            retained = 8192+256*(cell_count+face_count)+face_ids+face_centres
            scratch = 65536+1024*face_count+512*cell_count+face_work+largest_claim
            arithmetic = 0
            for volume, centre, linked_count, linked in cells:
                retained += 512
                for bits in (volume, *centre):
                    storage = _rational_storage(bits)
                    retained += storage
                    largest_parse = max(largest_parse, 8*storage+sum(bits))
                sums = [[0, 0, 0] for _ in range(12)]
                for key in linked:
                    profile = profiles.get(key)
                    if profile is None:
                        face_centre = normal = ((1, 1),)*3
                        normal_storage = 3*_rational_storage((1, 1))
                    else:
                        face_centre, normal, normal_storage = profile
                    offset = tuple(_difference_bits(a, b) for a, b in zip(face_centre, centre))
                    distance_profile = [0, 0, 0]
                    for i in range(3):
                        _add_profile(sums[i], normal[i])
                        for j in range(3):
                            product = normal[i][0]+offset[j][0], normal[i][1]+offset[j][1]
                            _add_profile(sums[3+3*i+j], product)
                            if i == j:
                                _add_profile(distance_profile, product)
                    distance = _sum_profile_bits(distance_profile)
                    retained += (512+normal_storage+
                        (sum(map(_rational_storage, offset)) if include_offsets else 0)+
                        _rational_storage(distance))
                    arithmetic = max(arithmetic, 32*_rational_storage(
                        (2*distance[0]+2, 2*distance[1]+2)))
                for profile in sums:
                    bits = _sum_profile_bits(profile)
                    # Includes cross-products against the exact volume and GCD work.
                    arithmetic = max(arithmetic, 32*_rational_storage(
                        (2*max(bits[0], volume[0])+2, 2*max(bits[1], volume[1])+2)))
                scratch += 512+256*linked_count
            result = retained, scratch+arithmetic+largest_parse
            profiles.clear()
    return result


def _metric_allocation_capacity(record, budget):
    """Project legacy widths without changing its malformed-item defaults."""
    from atlas_tectonics.integration.coupling.spatial_transport import _hex_pair_bits

    def vector_bits(value):
        if type(value) is not list or len(value) != 3:
            return ((1, 1),)*3
        return tuple(_hex_pair_bits(pair) for pair in value)

    def faces():
        for row in record['faces']:
            key = row['face_id']
            id_width = _width(key)
            centre, normal = vector_bits(row['centroid_m']), vector_bits(row['area_vector_m2'])
            claimed = row.get('owners')
            yield (key if type(key) is str else None, id_width, centre, normal,
                   len(claimed) if type(claimed) in (list, tuple, dict, str) else 0)

    def cells():
        for row in record['cells']:
            row['cell_id']
            volume = _hex_pair_bits(row['volume_m3'])
            centre = vector_bits(row['centroid_m'])
            linked = row['faces'] if type(row['faces']) is list else ()
            keys = (item[0] for item in linked if type(item) in (list, tuple)
                    and len(item) == 2 and type(item[0]) is str)
            yield volume, centre, len(linked), keys

    return _metric_profile_capacity(len(record['cells']), len(record['faces']), cells(), faces(), budget)


def _compact_metric_allocation_capacity(view, budget, *, include_offsets=True):
    from atlas_tectonics._private.codecs.mesh_tables import CompactMesh
    read_context = view._read_context() if isinstance(view, CompactMesh) else nullcontext
    return _metric_profile_capacity(view.cell_count, view.face_count,
        (view.cell_metric_profile(i) for i in range(view.cell_count)),
        view._face_metric_profiles(), budget, read_context=read_context, cleared=True,
        include_offsets=include_offsets)


def _pack_cell(volume, centre, indexes, signs, offsets, vectors, distances, py_centres, exact, budget, zero):
    """Check closure and moments when given record centres. Store Python fractions."""
    if py_centres is not None and any(sum((n[j] for n in vectors), zero) != 0 for j in range(3)):
        raise TectonicsError('exact thermal face vectors do not close')
    # Closure makes the first moment independent of the chosen cell centre.
    if exact is Q:
        py_volume, py_vectors = volume, vectors
    else:
        py_volume = reduced_fraction(volume)
        py_vectors = [tuple(map(reduced_fraction, v)) for v in vectors]
    if py_centres is not None and _admitted_moment_fails(py_vectors, py_centres, indexes, py_volume, budget):
        raise TectonicsError('thermal metric moments violate the exact divergence identity')
    if exact is not Q:
        centre = tuple(map(reduced_fraction, centre))
        offsets = [tuple(map(reduced_fraction, o)) for o in offsets] if offsets else ()
        distances = [reduced_fraction(d) for d in distances]
    return (py_volume, centre, tuple(indexes), tuple(signs), tuple(offsets),
            tuple(py_vectors), tuple(distances))


def _append_compact_face(view, index, faces, centres, normals, *, exact):
    """Consume one owned metric row; only its immutable centre values escape."""
    owned = view._face_metrics(index)
    row = owned.value
    key = row['face_id']
    faces[key] = index
    centres.append(tuple(row['centre']))
    normals.append(tuple(map(exact, row['normal'])))


def _with_distances(cells, centres, cancel=None):
    """``cells`` with slot 6: each face's distance from the cell's metric point, times its area.

    ``centres`` holds a centre for each face. A distance is computed in integers
    and reduced once. The two cells of a face hold opposite area vectors.
    """
    from atlas_tectonics.integration.geometry.wall_measures import _cleared
    lib = selected.library()
    exact, gcd = (Q, math.gcd) if lib is None else (lib.mpq, lib.gcd)
    half_used, filled = {}, []
    for cell in cells:
        _cancel(cancel)
        at, centre_scale = _cleared(tuple(map(exact, cell[1])), lib)
        distances = []
        for fi, vector in zip(cell[2], cell[5], strict=True):
            sign, terms = -1, half_used.pop(fi, None)
            if terms is None:
                area, area_scale = _cleared(tuple(map(exact, vector)), lib)
                face_at, scale = _cleared(tuple(map(exact, centres[fi])), lib)
                sign, terms = 1, (area, _dot(area, face_at, 0), scale, area_scale)
                half_used[fi] = terms
            area, along, scale, area_scale = terms
            common = gcd(scale, centre_scale)
            up, down = centre_scale//common, scale//common
            distances.append(reduced_fraction(
                exact(sign*(along*up-_dot(area, at, 0)*down), area_scale*scale*up)))
        filled.append((*cell[:6], tuple(distances)))
    return tuple(filled)


def _append_compact_cell(view, ci, centres, normals, incidence, decoded, *, exact, include_offsets=True):
    """Decode a cell and collect its signed face incidences, without its distances.

    When ``include_offsets`` is true, offsets stay rational: their subtraction only
    looks for factors shared with the short denominator of the face centre.
    """
    owned = view._cell_metrics(ci)
    row = owned.value
    zero = exact(0)
    volume, centre = exact(row['volume']), tuple(map(exact, row['centre']))
    indexes, signs, offsets, vectors = [], [], [] if include_offsets else (), []
    for fi, sign in zip(row['face_indices'], row['signs'], strict=True):
        normal = normals[fi]
        vector = normal if sign == 1 else tuple(-v for v in normal)
        indexes.append(fi); signs.append(sign)
        if include_offsets:
            offsets.append(tuple(exact(x)-y for x, y in zip(centres[fi], centre, strict=True)))
        vectors.append(vector)
        incidence[fi].append((ci, sign))
    decoded.append(_pack_cell(volume, centre, indexes, signs, offsets, vectors, (),
                              py_centres=None, exact=exact, budget=None, zero=zero))


class MimeticGeometry:
    """Immutable exact metric complex, with no invented physical certification.

    A record contains cells with cell_id, volume_m3, centroid_m and signed face
    references; faces contain face_id, centroid_m and area_vector_m2. Other
    producer provenance and physical approximation bounds are retained verbatim.
    Each planar control cell must have a strict star-shaped centre, with the
    complete first-moment identity. Producers may supply convex
    cells or exact unions with cancelled internal facets and a proved kernel.
    The metric point need not equal the volume centroid (Droniou2014, §4).
    """
    _undistanced = None                # face centres and the booking to fill slot 6, while it is empty

    def __init__(self, record, *, budget):
        # Borrowed source provenance is already owned by the caller. Only
        # the immutable encoding, decoded metrics and real work are admitted.
        # Lazy imports avoid transport's existing import of this module's _q.
        from atlas_shared.execution.budgets import _workspace, _preserve_workspace
        encoded_capacity, encoding_scratch = _stream_encoding_capacity(record, budget)
        metric_retained, metric_scratch = _metric_allocation_capacity(record, budget)
        retained = ExitStack()
        committed = False
        try:
            live = retained.enter_context(_ResizableLease(budget, category='mimetic-heat-retained'))
            live.resize(encoded_capacity)
            encoded = _stream_json(record, encoded_capacity, encoding_scratch, budget)
            live.resize(64+len(encoded))
            live.resize(64+len(encoded)+metric_retained)
            with _workspace(budget, metric_scratch, 'mimetic-metric-validation'):
                lib = selected.library()
                exact = Q if lib is None else lib.mpq
                zero = exact(0)
                faces, centres, normals = {}, [], []
                for i, row in enumerate(record['faces']):
                    key = row.get('face_id')
                    faces[key] = i
                    centres.append(_vector(row['centroid_m'], exact))
                    normal = _vector(row['area_vector_m2'], exact)
                    normals.append(normal)
                py_centres = centres if exact is Q else [tuple(map(reduced_fraction, c)) for c in centres]
                incidence = [[] for _ in faces]
                keys, decoded = set(), []
                for ci, row in enumerate(record['cells']):
                    key = row.get('cell_id')
                    keys.add(key)
                    volume, centre = _q(row['volume_m3'], exact), _vector(row['centroid_m'], exact)
                    indexes, signs, offsets, vectors, distances = [], [], [], [], []
                    for face, sign in row['faces']:
                        fi = faces[face]
                        is_integer = type(sign) is int
                        if is_integer and sign == 1:
                            vector = normals[fi]
                        elif is_integer and sign == -1:
                            vector = tuple(-v for v in normals[fi])
                        else:
                            vector = tuple(sign*v for v in normals[fi])
                        offset = tuple(x-y for x, y in zip(centres[fi], centre))
                        distance = _dot(vector, offset, zero)
                        indexes.append(fi); signs.append(sign); offsets.append(offset)
                        vectors.append(vector); distances.append(distance)
                        incidence[fi].append((ci, sign))
                    decoded.append(_pack_cell(volume, centre, indexes, signs, offsets, vectors, distances,
                                              py_centres, exact, budget, zero))
                self._encoded, self._cells, self._incidence = encoded, tuple(decoded), tuple(map(tuple, incidence))
                self._face_ids, self._budget = tuple(faces), budget
                self._cell_count = len(decoded)
                incidence_retained = (64+len(encoded)+8192+256*(self._cell_count+len(self._face_ids))
                                      +sum(64+len(str(fid)) for fid in self._face_ids))
                self._cells_lease = (live, incidence_retained)
                self.geometry_id = hashlib.sha256(encoded).hexdigest()
                # Clear mutable construction containers before releasing work.
                del faces, centres, py_centres, normals, incidence, keys, decoded
                del indexes, signs, offsets, vectors, distances
                del normal, centre, vector, offset, distance, volume
                weakref.finalize(self, retained.close)
                committed = True
        except BaseException as error:
            _failure_owner = _preserve_workspace(error, retained)
            raise
        finally:
            if not committed:
                retained.close()

    @classmethod
    def from_compact(cls, view, *, budget, include_offsets=True):
        """Read exact metrics from an Atlas-produced compact mesh.

        Closure and first moments follow from the exact convex pieces or
        are checked during aggregation. We retain the incidence check here.
        Without ``include_offsets``, slots 4 and 6 stay ``()``: the predictor
        beside the assembly computes the distances for itself, and a caller that
        reads them here calls ``fill_distances`` first. This does not certify
        physical coverage or a heat solution.
        """
        from atlas_shared.execution.budgets import _workspace, _preserve_workspace
        metric_retained, metric_scratch = _compact_metric_allocation_capacity(
            view, budget, include_offsets=include_offsets)
        self = object.__new__(cls)
        retained = ExitStack()
        committed = False
        try:
            if view.scope is not None:
                retained.callback(view._owner.retain().close)
            live = retained.enter_context(_ResizableLease(budget, category='mimetic-heat-retained'))
            live.resize(metric_retained+4096)
            with _workspace(budget, metric_scratch, 'mimetic-metric-validation'):
                lib = selected.library()
                exact = Q if lib is None else lib.mpq
                faces, centres, normals = {}, [], []
                for i in range(view.face_count):
                    _append_compact_face(view, i, faces, centres, normals, exact=exact)
                incidence = [[] for _ in faces]
                decoded = []
                for ci in range(view.cell_count):
                    _append_compact_cell(view, ci, centres, normals, incidence, decoded,
                                         exact=exact, include_offsets=include_offsets)
                for fi, linked in enumerate(incidence):
                    if len(linked) not in (1, 2) or (len(linked) == 2 and linked[0][1]+linked[1][1] != 0):
                        raise TectonicsError('thermal face requires one boundary owner or opposite paired owners')
                if include_offsets:
                    decoded = _with_distances(decoded, centres)
                else:
                    self._undistanced = tuple(centres), metric_scratch
                self._indexed = view
                self._encoded = None
                self._cells, self._incidence = tuple(decoded), tuple(map(tuple, incidence))
                self._face_ids, self._budget = tuple(faces), budget
                self._cell_count = len(decoded)
                incidence_retained = (4096+8192+256*(self._cell_count+len(self._face_ids))
                                      +sum(64+len(str(fid)) for fid in self._face_ids))
                self._cells_lease = (live, incidence_retained)
                self.geometry_id = view.geometry_id
                del faces, centres, normals, incidence, decoded, linked
                weakref.finalize(self, retained.close)
                committed = True
                return self
        except BaseException as error:
            _failure_owner = _preserve_workspace(error, retained)
            raise
        finally:
            if not committed:
                retained.close()

    @property
    def cell_count(self):
        return self._cell_count if self._cells is None else len(self._cells)

    def fill_distances(self, cancel=None):
        """Give the cells their slot-6 distances if ``from_compact`` left them out."""
        if self._undistanced is None:
            return
        from atlas_shared.execution.budgets import _workspace
        centres, scratch = self._undistanced
        with _workspace(self._budget, scratch, 'mimetic-metric-validation'):
            self._cells = _with_distances(self._cells, centres, cancel)
        self._undistanced = None

    def _release_cells(self):
        """Drop decoded cell metric tuples after heat assembly; keep incidence, face IDs and cell_count."""
        self._cells = self._undistanced = None
        lease = getattr(self, '_cells_lease', None)
        if lease is not None:
            self._cells_lease = None
            from atlas_shared.execution import process_meter as METER
            live, kept = lease
            # The booking exceeds what the process really gives back: keep it until a reading has seen the release.
            if live.count > kept:
                with METER.burst(live.budgets[0], live.count-kept):
                    live.resize(kept)
            else:
                live.resize(kept)

    def cell_id(self, index):
        """Failure diagnostics must not expand the entire indexed mesh."""
        indexed = getattr(self, '_indexed', None)
        if indexed is not None:
            owned = indexed.cell(index)
            return owned.value['cell_id']
        return self.record()['cells'][index]['cell_id']

    def legacy_record(self):
        """Explicit charged export; retain its owner while borrowing .value."""
        indexed = getattr(self, '_indexed', None)
        return cast(Any, indexed).legacy_record()

    def record(self):
        return json.loads(self._encoded)


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class MimeticHeatResult:
    """Actual issued solve, with the exact binary input arrays it consumed."""
    _snapshot: RegionalMechanicalSnapshot = field(repr=False)
    _budget: object = field(repr=False, compare=False)
    _geometry: MimeticGeometry = field(repr=False)
    _plan_definition: bytes = field(repr=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('mimetic heat results are issued by their prepared solver')

    @property
    def result_id(self):
        return self._snapshot.result_id

    @property
    def nbytes(self):
        return self._snapshot.nbytes

    @property
    def array_names(self):
        return self._snapshot.array_names

    def descriptor(self):
        return self._snapshot.descriptor()

    def plan_descriptor(self):
        """Immutable issuing-plan evidence, outside the unchanged result identity."""
        encoded = getattr(self, '_plan_definition', None)
        return json.loads(cast(bytes, encoded))

    def array(self, name):
        return self._snapshot.array(name)


class PreparedMimeticHeat3D:
    """One paired implicit diffusion solve, including the actual finite cells.

    Face temperatures are retained unknowns, not a two-point approximation on
    oblique cells. Capacities come from the CURRENT advected material each step.
    The sparse operator is prepared once for unchanged geometry/conductivity;
    no dense all-pairs matrix or unbounded factor cache is constructed.
    """
    def __init__(self, geometry, conductivity_w_m_k, *, budget, positivity_method='refuse'):
        self._guard = None
        self._reference_owner, self._reference_positions = None, ()
        self._closed, self._active = False, False
        self._positivity_method = positivity_method
        self._geometry, self._budget = geometry, budget
        self._nc, self._nf = len(geometry._cells), len(geometry._incidence)
        self._n = self._nc+self._nf
        entries = sum((len(row[2])+1)**2 for row in geometry._cells)
        self._guard = budget.reserve(2*1024**2+96*entries+2048*self._n, category='mimetic-heat-plan')
        self._guard.__enter__()
        try:
            conductivity = np.broadcast_to(np.asarray(conductivity_w_m_k, dtype=float), (self._nc,)).copy()
            self._reference_positions, self._reference_owner = _prepare_reference_positions(geometry, budget)
            if positivity_method == EXTREMUM:
                self._prepare_extremum(conductivity)
                return
            rows, cols, values, local = [], [], [], []
            patch_roundoff = 0.
            lib = selected.library()
            exact = Q if lib is None else lib.mpq
            zero = exact(0)
            coerce = (lambda v: v) if lib is None else exact
            with _native_lease(), np.errstate(over='raise', invalid='raise', divide='raise'):
                for ci, (volume, _, faces, signs, offsets, vectors, distances) in enumerate(geometry._cells):
                    m = len(faces)
                    indices = np.asarray((ci, *(self._nc+f for f in faces)), dtype=int)
                    G = np.zeros((3, m+1))
                    vol_q = coerce(volume)
                    vecs_q = vectors if lib is None else tuple(tuple(exact(v) for v in n) for n in vectors)
                    G[:, 1:] = np.asarray([[float(v/vol_q) for v in n] for n in vecs_q]).T
                    # Exact closure makes the cell coefficient identically zero;
                    # do not manufacture a small gradient from summation roundoff.
                    dx = np.asarray([[float(q) for q in x] for x in offsets])
                    S = np.column_stack((-np.ones(m), np.eye(m)))-dx@G
                    k_q = exact(float(conductivity[ci]))
                    gamma = np.asarray([float(k_q*_dot(n, n, zero)/coerce(d))
                                        for n, d in zip(vecs_q, distances)])
                    K = float(volume)*conductivity[ci]*(G.T@G)+S.T@(gamma[:, None]*S)
                    # Derive cell entries from the face block, preserving the
                    # constant nullspace algebraically instead of discarding it.
                    K[0, 1:] = -np.sum(K[1:, 1:], axis=0)
                    K[1:, 0] = K[0, 1:]
                    K[0, 0] = -np.sum(K[0, 1:])
                    # Precision selection, not a changed physical criterion.
                    # On an affine temperature the exact face action is k*n.g
                    # and the cell action is zero. Near-coincident planes can
                    # make this O(1) identity disappear in a binary64 Gram
                    # matrix even when a subsequent relative residual is tiny.
                    # Compare against the physical affine flux, not against
                    # the arbitrarily large stabilisation coefficients.
                    affine = np.vstack((np.zeros((1, 3)), dx))
                    expected = np.vstack((np.zeros((1, 3)),
                        conductivity[ci]*np.asarray(vectors, dtype=float)))
                    flux_scale = np.max(np.abs(expected), axis=0)
                    patch_roundoff = max(patch_roundoff,
                        float(np.max(np.abs(K@affine-expected)/flux_scale)))
                    local.append((indices, K, signs))
                    rows.extend(np.repeat(indices, m+1)); cols.extend(np.tile(indices, m+1)); values.extend(K.ravel())
                matrix = sparse.coo_matrix((values, (rows, cols)), shape=(self._n, self._n)).tocsr()
                matrix.sum_duplicates(); matrix.eliminate_zeros()
            self._matrix, self._local = matrix, tuple(local)
            self._conductivity = conductivity
            self._decimal_required = patch_roundoff > ALGEBRA
            self._definition = dict(schema='atlas.mimetic-heat-plan.v1', geometry_id=geometry.geometry_id,
                conductivity_w_m_k=conductivity.tolist(), cells=self._nc, faces=self._nf,
                method='hybrid mimetic mixed; exact metric consistency plus positive normal-distance stabilisation',
                time_method='backward Euler on current advected capacities',
                linear_method='symmetric CG with diagonal preconditioner; same-form matrix-free precision fallback; no dense factor',
                linear_relative_tolerance=ALGEBRA, energy_relative_tolerance=ALGEBRA,
                binary64_affine_patch_relative_error=patch_roundoff,
                arithmetic_policy='binary64 unless local affine consistency or current-capacity addition loses the existing algebra tolerance; then decimal80; minimum exact physical anchor class, tied exact total E/C projected once to binary64',
                positivity_method=positivity_method,
                positivity_policy='original refusal by default; explicit experimental opt-in enables insulated Scheme 2; active correction has unverified thin-cell accuracy and no second-order claim',
                boundary='declared whole-domain thermal boundary; omitted faces explicitly insulated',
                geometric_accuracy='producer owns physical support and approximation bounds; metric identities alone do not certify it')
            self.plan_id = _hash(self._definition)
            self._stats = dict(advances=0, cg_iterations=0, matrix_builds=1,
                               precision_fallback_advances=0, precision_factor_builds=0,
                               nonlinear_fallback_advances=0)
            self._verify()
        except BaseException:
            self.close()
            raise

    def _verify(self):
        if self._closed:
            raise TectonicsError('closed or changed mimetic diffusion source')

    @contextmanager
    def _operation(self, cancel):
        self._verify(); _cancel(cancel)
        self._active = True
        try:
            with _native_lease():
                yield
        finally:
            self._active = False

    def descriptor(self):
        self._verify(); return json.loads(_json(self._definition))

    def statistics(self):
        return dict(self._stats)

    def advance(self, enthalpy_j, capacity_j_k, duration_s, *, state_id,
                source_w=0., boundary=None, cancel=None):
        """Boundary values are ('temperature', K) or ('power', outward watts)."""
        dt = scalar(duration_s, 'heat duration', positive=True)
        if self._positivity_method == EXTREMUM:
            return self._advance_extremum(enthalpy_j, capacity_j_k, dt, state_id, source_w, boundary, cancel)
        with self._operation(cancel), self._budget.reserve(2*1024**2+1024*self._n+32*self._matrix.nnz,
                category='mimetic-heat-step'):
            def cells(value, label, positive=False):
                result = np.broadcast_to(np.asarray(value, dtype=float), (self._nc,)).copy()
                return result
            old, capacity = cells(enthalpy_j, 'enthalpy', True), cells(capacity_j_k, 'capacity', True)
            source = cells(source_w, 'source power')
            boundary = {} if boundary is None else dict(boundary)
            reference = _reference_temperature(old, capacity, self._reference_positions, self._budget, cancel)
            initial = old-capacity*reference
            rhs = np.r_[initial+dt*source, np.zeros(self._nf)]
            A = dt*self._matrix+sparse.diags(np.r_[capacity, np.zeros(self._nf)], format='csr')
            fixed, fixed_values = [], []
            ids = {name: i for i, name in enumerate(self._geometry._face_ids)}
            for name, entry in boundary.items():
                kind, value = entry
                value = scalar(value, 'thermal boundary value')
                fi = ids[name]
                if kind == 'temperature':
                    fixed.append(self._nc+fi); fixed_values.append(value-reference)
                elif kind == 'power':
                    rhs[self._nc+fi] -= dt*value
                else:
                    raise TectonicsError('thermal boundary must declare temperature or outward power')
            fixed = np.asarray(fixed, dtype=int)
            free = np.ones(self._n, dtype=bool); free[fixed] = False
            solution = np.zeros(self._n); solution[fixed] = fixed_values
            # A thin but positive cell can also have a perfectly represented
            # affine stiffness yet lose its finite capacity when C is added
            # to dt*K. Select arithmetic from that roundoff bound, not from a
            # dimensional cell-size cutoff or a changed physical tolerance.
            high_precision = self._decimal_required or bool(np.any(
                np.spacing(dt*self._matrix.diagonal()[:self._nc]) > ALGEBRA*capacity))
            arithmetic = dict(precision='binary64')
            factor_builds = int(high_precision)
            if high_precision:
                from atlas_tectonics.integration.heat.mimetic_precision import solve
                precise = solve(self._geometry, self._conductivity, old, capacity,
                    dt, source, boundary, reference, budget=self._budget, cancel=cancel)
                solution = precise['solution']
                new = precise['enthalpy']
                raw = precise['raw']
                iterations = [precise['iterations']]
                relative, norm, rhs_norm = (precise[k] for k in ('linear_relative', 'rhs_max', 'rhs_norm'))
                arithmetic = precise['evidence']
            else:
                reduced = A[free][:, free].tocsr()
                reduced_rhs = rhs[free]-A[free][:, fixed]@solution[fixed]
                diag = reduced.diagonal()
                iterations = [0]
                def callback(_):
                    iterations[0] += 1
                    _cancel(cancel)
                inverse = LinearOperator(reduced.shape, matvec=lambda x: x/diag, dtype=float)
                # CG stops in the 2-norm; derive its internal tolerance from the
                # existing infinity-norm acceptance gate, not a fitted threshold.
                rhs_norm = float(np.linalg.norm(reduced_rhs))
                solver_rtol = (ALGEBRA*float(np.max(np.abs(reduced_rhs)))/rhs_norm if rhs_norm else ALGEBRA)
                answer, info = cg(reduced, reduced_rhs, M=inverse, rtol=solver_rtol, atol=0.,
                                  maxiter=max(200, 2*self._n), callback=callback)
                _cancel(cancel)
                residual = reduced@answer-reduced_rhs
                norm = max(float(np.max(np.abs(reduced_rhs), initial=0.)),
                           float(np.max(np.abs(reduced@answer), initial=0.)))
                relative = float(np.max(np.abs(residual), initial=0.))/norm if norm else 0.
                if info != 0 or not np.isfinite(answer).all() or relative > ALGEBRA:
                    raise TectonicsError('mimetic heat linear solve failed the existing relative heat gate')
                solution[free] = answer
                new = old+(capacity*solution[:self._nc]-initial)
            insulated = all(kind == 'power' and value == 0 for kind, value in boundary.values())
            faces_absolute = (precise['absolute_temperature'][self._nc:] if high_precision
                              else solution[self._nc:]+reference)
            experimental = self._positivity_method != 'refuse'
            correction_scope = insulated or (self._positivity_method in ('experimental-kss', 'experimental-bounded-kss')
                and all(kind == 'temperature' and value > 0 or kind == 'power' and value == 0
                        for kind, value in boundary.values()))
            invalid = np.any(new <= 0) or (experimental and correction_scope and np.any(faces_absolute <= 0))
            if experimental and invalid and np.isfinite(new).all() and np.isfinite(solution).all():
                from atlas_tectonics.integration.heat.mimetic_precision import solve_monotone
                offsets = (precise['evidence']['solution_offset_decimal'] if high_precision
                           else list(map(str, solution)))
                precise = solve_monotone(self._geometry, self._conductivity, old, capacity,
                    dt, source, boundary, reference, offsets, budget=self._budget, cancel=cancel,
                    method={'experimental-kss': 'kss', 'experimental-bounded-kss': 'bounded-kss'}.get(
                        self._positivity_method, 'scheme2'))
                solution, new, raw = (precise[k] for k in ('solution', 'enthalpy', 'raw'))
                iterations = [precise['iterations']]
                relative, norm, rhs_norm = (precise[k] for k in ('linear_relative', 'rhs_max', 'rhs_norm'))
                arithmetic = precise['evidence']
                faces_absolute = precise['absolute_temperature'][self._nc:]
                if not np.isfinite(faces_absolute).all() or np.any(faces_absolute <= 0):
                    raise TectonicsError('nonlinear HMM face temperature lost positivity in output projection')
                factor_builds += arithmetic['nonlinear']['iterations']
                high_precision = True
            if not np.isfinite(new).all() or np.any(new <= 0):
                raise TectonicsError('mimetic heat would create nonpositive/nonfinite absolute enthalpy')
            # Assemble one oriented interface amount for both owners. Any
            # difference from the two solved local traces remains algebraic
            # residual, never additional heat or a changed temperature.
            if not high_precision:
                raw = [[] for _ in range(self._nf)]
                for ci, (indices, K, signs) in enumerate(self._local):
                    out = -dt*(K@solution[indices])[1:]
                    for fi, sign, amount in zip(self._geometry._cells[ci][2], signs, out):
                        raw[fi].append((ci, sign, float(amount)))
            return self._issue(old, new, capacity, source, boundary, dt, state_id, raw, faces_absolute,
                               iterations, relative, norm, rhs_norm, arithmetic, high_precision, factor_builds, cancel)


    def _prepare_extremum(self, conductivity):
        """Plan identity of the cell-centred method; no hybrid-mimetic matrix is built."""
        self._matrix, self._local, self._conductivity = None, (), conductivity
        self._decimal_required, self._extremum = False, None
        self._definition = dict(schema='atlas.mimetic-heat-plan.v1', geometry_id=self._geometry.geometry_id,
            conductivity_w_m_k=conductivity.tolist(), cells=self._nc, faces=self._nf,
            method='cell-centred extremum-preserving nonlinear finite volume; one transfer per face: two-point '
                   'part plus harmonic-limited two-sided remainder with certified nonnegative weights',
            time_method='backward Euler on current advected capacities',
            linear_method='bounded frozen-weight M-matrix steps and Newton trials; subtraction-free binary64 '
                          'elimination applied and refined in decimal80; no dense factor',
            linear_relative_tolerance=ALGEBRA, energy_relative_tolerance=ALGEBRA,
            arithmetic_policy='decimal80 for every advance; minimum exact physical anchor class, tied exact total E/C projected once to binary64',
            positivity_method=EXTREMUM,
            positivity_policy='explicit selection; with zero boundary power every cell and face temperature '
                              'stays within the range of the backward-Euler loads and prescribed temperatures; '
                              'an unconverged or out-of-range state is refused, never clipped',
            boundary='declared whole-domain thermal boundary; omitted faces explicitly insulated',
            geometric_accuracy='producer owns physical support and approximation bounds; metric identities alone do not certify it')
        self.plan_id = _hash(self._definition)
        self._stats = dict(advances=0, cg_iterations=0, matrix_builds=0, precision_fallback_advances=0,
                           precision_factor_builds=0, nonlinear_fallback_advances=0, stencil_builds=0,
                           stencil_seconds=0., solve_seconds=0.)
        self._verify()

    def _release_extremum(self):
        if getattr(self, '_extremum', None) is not None:
            # Surviving solver/error frames keep the one static lease alive.
            # Normal cache release still frees it at the last stencil reference.
            self._extremum = None

    def _advance_extremum(self, enthalpy_j, capacity_j_k, dt, state_id, source_w, boundary, cancel):
        """The same issued result and accounts, from the cell-centred discretisation."""
        from . import extremum_heat as X
        from atlas_shared.execution.budgets import _workspace
        with self._operation(cancel), self._budget.reserve(2*1024**2+1024*self._n, category='mimetic-heat-step'):
            def cells(value, label, positive=False):
                result = np.broadcast_to(np.asarray(value, dtype=float), (self._nc,)).copy()
                return result
            old, capacity = cells(enthalpy_j, 'enthalpy', True), cells(capacity_j_k, 'capacity', True)
            source = cells(source_w, 'source power')
            boundary = {} if boundary is None else dict(boundary)
            reference = _reference_temperature(old, capacity, self._reference_positions, self._budget, cancel)
            ids = {name: i for i, name in enumerate(self._geometry._face_ids)}
            fixed = set()
            for name, entry in boundary.items():
                kind, value = entry
                value = scalar(value, 'thermal boundary value')
                if kind == 'temperature':
                    fixed.add(ids[name])
                elif kind != 'power':
                    raise TectonicsError('thermal boundary must declare temperature or outward power')
            fixed = frozenset(fixed)
            if self._extremum is None or self._extremum[0] != fixed:
                # Stencils depend on geometry, conductivity and WHICH faces hold a
                # temperature, never on a boundary value, capacity or duration.
                self._release_extremum()
                with _workspace(self._budget, X.workspace_bytes(self._geometry), 'extremum-heat-stencil'):
                    prepared = X.prepare(self._geometry, self._conductivity, fixed, budget=self._budget, cancel=cancel)
                    lease = self._budget.reserve(prepared.bytes, category='extremum-heat-retained')
                    lease.__enter__()
                    try:
                        weakref.finalize(prepared, lease.__exit__, None, None, None)
                    except BaseException:
                        lease.__exit__(None, None, None)
                        raise
                self._extremum = (fixed, prepared, lease)
                self._stats['stencil_builds'] += 1
                self._stats['stencil_seconds'] += prepared.seconds
            precise = X.solve(self._geometry, self._conductivity, old, capacity, dt, source, boundary, reference,
                              budget=self._budget, cancel=cancel, prepared=self._extremum[1])
            new = precise['enthalpy']
            self._stats['solve_seconds'] += precise['statistics']['seconds']
            arithmetic = precise['evidence']
            return self._issue(old, new, capacity, source, boundary, dt, state_id, precise['raw'],
                               precise['absolute_temperature'][self._nc:], [precise['iterations']],
                               precise['linear_relative'], precise['rhs_max'], precise['rhs_norm'], arithmetic,
                               True, arithmetic['nonlinear']['eliminations'], cancel)

    def _issue(self, old, new, capacity, source, boundary, dt, state_id, raw, faces_absolute,
               iterations, relative, norm, rhs_norm, arithmetic, high_precision, factor_builds, cancel):
        """One oriented transfer per face, exact accounts and the issued result."""
        lib = selected.library()
        exact = Q if lib is None else lib.mpq
        zero = exact(0)
        dt_q = exact(dt)
        paired = np.zeros(self._nf); pairing_residual = np.zeros(self._nf)
        cell_out = np.zeros(self._nc)
        exact_cell_out = [zero]*self._nc
        exact_face = []
        for fi, rows in enumerate(raw):
            paired[fi] = math.fsum(sign*amount for _, sign, amount in rows)/len(rows)
            pairing_residual[fi] = math.fsum(amount for _, _, amount in rows) if len(rows) == 2 else 0.
            amount = exact(float(paired[fi]))
            if len(rows) == 1:
                kind, value = boundary.get(self._geometry._face_ids[fi], ('power', 0.))
                if kind == 'power':
                    # A natural boundary specifies the physical transfer,
                    # including exact insulation. Its solved local trace
                    # differs by algebraic residual, not external heat.
                    # Retain dt*power exactly, even when its binary report
                    # cannot represent that product without rounding.
                    ci, sign, raw_amount = rows[0]
                    amount = sign*dt_q*exact(float(value))
                    paired[fi] = float(amount)
                    pairing_residual[fi] = float(exact(raw_amount)-sign*amount)
            exact_face.append(amount)
            for ci, sign, _ in rows:
                cell_out[ci] += sign*paired[fi]
                exact_cell_out[ci] += sign*amount
        boundary_energy = math.fsum(rows[0][1]*paired[i] for i, rows in enumerate(raw) if len(rows) == 1)
        change = math.fsum(float(b)-float(a) for a, b in zip(old, new))
        supplied = math.fsum(float(dt*q) for q in source)
        balance = change+boundary_energy-supplied
        scale = max(math.fsum(old), math.fsum(new), abs(boundary_energy), abs(supplied))
        if abs(balance)/scale > ALGEBRA:
            raise TectonicsError('mimetic heat energy residual exceeds the existing heat gate: '+
                json.dumps(dict(balance_j=balance, energy_scale_j=scale, relative=abs(balance)/scale,
                    linear_relative=relative, cg_iterations=iterations[0],
                    rhs_norm=rhs_norm, rhs_max=norm, boundary_energy_j=boundary_energy,
                    storage_change_j=change), sort_keys=True))
        # Sum the SAME represented face amount exactly on both owners.
        # Summing already-rounded cell totals would reintroduce unpaired
        # energy even though the face exchange itself is shared.
        exact_source = [dt_q*exact(float(s)) for s in source]
        exact_boundary = sum((rows[0][1]*exact_face[i] for i, rows in enumerate(raw)
                              if len(rows) == 1), zero)
        exact_cell = [exact(float(b))-exact(float(a))+j-s
                      for a, b, j, s in zip(old, new, exact_cell_out, exact_source)]
        metadata = dict(schema='atlas.mimetic-heat-advance.v1', plan_id=self.plan_id,
            geometry_id=self._geometry.geometry_id, state_id=state_id, duration_s=dt,
            boundary=boundary, cg_iterations=iterations[0], linear_relative_residual=relative,
            arithmetic=arithmetic,
            energy_balance_error_j=balance, energy_balance_relative_residual=abs(balance)/scale,
            exact_cell_storage_residual_j=list(map(_enc, exact_cell)),
            exact_source_energy_j=_enc(sum(exact_source, zero)),
            exact_outward_boundary_energy_j=_enc(exact_boundary),
            exact_paired_face_energy_j=list(map(_enc, exact_face)),
            source_energy_j=supplied, outward_boundary_energy_j=boundary_energy,
            accounting='one paired face amount; prescribed natural flux exact; storage/projection residual retained separately')
        snapshot = RegionalMechanicalSnapshot(metadata, dict(enthalpy_j=new, temperature_k=new/capacity,
            input_enthalpy_j=old, input_capacity_j_k=capacity, input_source_w=source,
            face_temperature_k=faces_absolute, paired_face_energy_j=paired,
            unpaired_local_flux_residual_j=pairing_residual, cell_outward_energy_j=cell_out))
        result = object.__new__(MimeticHeatResult)
        object.__setattr__(result, '_snapshot', snapshot)
        object.__setattr__(result, '_budget', self._budget)
        object.__setattr__(result, '_geometry', self._geometry)
        plan_definition = _json(self._definition)
        object.__setattr__(result, '_plan_definition', plan_definition)
        _retain(result, 8192+snapshot.nbytes+len(plan_definition), self._budget)
        self._verify(); _cancel(cancel)
        self._stats['advances'] += 1; self._stats['cg_iterations'] += iterations[0]
        if high_precision:
            self._stats['precision_fallback_advances'] += 1
            self._stats['precision_factor_builds'] += factor_builds
        if 'nonlinear' in arithmetic:
            self._stats['nonlinear_fallback_advances'] += 1
        return result

    def close(self):
        if not self._closed:
            self._closed = True
            self._matrix, self._local = None, ()
            self._release_extremum()
            self._reference_positions = ()
            if self._reference_owner is not None:
                self._reference_owner.close(); self._reference_owner = None
            if self._guard is not None:
                self._guard.__exit__(None, None, None); self._guard = None

    def __enter__(self):
        self._verify(); return self

    def __exit__(self, *_):
        self.close()
