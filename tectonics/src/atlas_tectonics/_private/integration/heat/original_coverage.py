"""Physical coverage and lossless operands for the current ACTUATED control.

Historical cell counts are reported, not silently treated as version-invariant.
The native issuer still performs all actual endpoint and transported-stock gates.

Sequential owned coverage inspection; the R1 decisions are unchanged.

The full mesh dies before graph decoding. Its selected JSON fields survive only
under a separately admitted compact owner. Actual string lengths, integer widths
and rational input widths enter admission; 512 bytes is never an unbounded scalar
allowance. These are conservative ledger inventories, not allocator/RSS bounds.

The returned detached primitive report is caller-owned diagnostic output, as in
R1. Its long-lived allocation is outside this scientific-work ownership proof.
It contains no graph, mesh, owner or traceback aliases.

The coverage byte count sizes encoded pairs with issuer_resources.pair_shape, not the
resource facade passed in.
"""
import gzip
from hashlib import sha256
from pathlib import Path
import sys as _sys

import atlas_tectonics._identity as _atlas_identity
from atlas_tectonics._private.integration.heat import issuer_resources as _CANONICAL_SHAPES


def digest(path):
    from hashlib import file_digest
    with _atlas_identity.as_path(path).open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def copy_verified_cache(artifacts, *, cache_path, original_source_directory, historical_inputs):
    """Copy the closed same-runtime cache; native lookup revalidates every hit."""
    from atlas_tectonics._private.integration import historical_admission as H
    H._historical_inputs(historical_inputs)
    api = H._historical_inputs_api()
    cache = api._ordinary(cache_path)
    target = Path(artifacts)/'initial-measurements.sqlite'
    with cache.open('rb') as source, target.open('xb') as destination:
        for block in iter(lambda: source.read(1 << 20), b''):
            destination.write(block)


def save_operands(artifacts, **operands):
    """Stream existing immutable bytes, before a gate can discard their owners."""
    result = {}
    for name, blob in operands.items():
        path = Path(artifacts)/('preadvance-'+name+'.json.gz')
        checksum = sha256()
        with path.open('xb') as raw, gzip.GzipFile(filename='', mode='wb', fileobj=raw,
                                                  mtime=0, compresslevel=1) as stream:
            view = memoryview(blob)
            for start in range(0, len(view), 65536):
                chunk = view[start:start+65536]
                checksum.update(chunk)
                stream.write(chunk)
        result[name] = dict(path=path.name, raw_bytes=len(blob), gzip_bytes=path.stat().st_size,
                            raw_sha256=checksum.hexdigest(), gzip_sha256=digest(path))
    return result



def physical_coverage(mesh, graph, graph_id, decode):
    """The pinned R1 report, from one pass over the graph's cells and the mesh's two counts.

    R1 lists every mesh and graph identifier and every decoded volume, then uses
    only how many there were and the first smallest positive volume. The same
    figures are counted here as the rows go by, so a caller may pass any sized
    mesh collections. Callers holding decoded rows check the identifiers are
    present themselves (_project_mesh).
    """
    positive, least, smallest = 0, None, None
    for row in graph['cells']:
        volume = decode(row['end_volume_m3'])
        if volume > 0:
            positive += 1
            if least is None or volume < least:
                least, smallest = volume, row
    if smallest is None:
        raise ValueError('no cell of the closed graph has a positive booked volume')
    counts, historical = (len(mesh['cells']), len(mesh['faces'])), dict(cells=855, faces=7523)
    return dict(cells=counts[0], faces=counts[1], graph_cells=len(graph['cells']),
        positive_booked_cells=positive, required_boundary_faces=len(mesh['required_thermal_boundary_faces']),
        exact_positive_cell_coverage=True, endpoint_binding_verified=True,
        minimum_positive_booked_volume_m3=smallest['end_volume_m3'],
        historical_counts=historical, historical_counts_match=counts == tuple(historical.values()),
        historical_mesh_equality_proven=False,
        scope='current original physical fixture; historical mesh is a separate saved numerical control')

_ENDPOINTS = ('funding_id', 'support_id', 'grid_id', 'trajectory_id', 'time_s')
_UNIT = 1024


def _value_bytes(value, check):
    """Prospective copied JSON storage, including arbitrarily long primitives."""
    check()
    if type(value) is str:
        return 512 + 4 * (len(value) + 1)
    if type(value) is int:
        return 512 + _sys.int_info.sizeof_digit * (
            (value.bit_length() + _sys.int_info.bits_per_digit - 1) // _sys.int_info.bits_per_digit)
    if value is None or type(value) in (bool, float):
        return 512
    if type(value) is list:
        return _UNIT + 64 * len(value) + sum(_value_bytes(v, check) for v in value)
    if type(value) is dict:
        return _UNIT + 256 * len(value) + sum(
            _value_bytes(k, check) + _value_bytes(v, check) for k, v in value.items())
    raise TypeError('Decoded JSON primitives required for compact coverage')


def _copy_value(value, check):
    check()
    if type(value) is str:
        # Do not leave report strings aliasing a decoded graph's storage.
        return (value + '\0')[:-1]
    if type(value) is list:
        return [_copy_value(v, check) for v in value]
    if type(value) is dict:
        return {_copy_value(k, check): _copy_value(v, check) for k, v in value.items()}
    if value is None or type(value) in (bool, int, float):
        return value
    raise TypeError('Decoded JSON primitives required for compact coverage')


def _projection_size_and_missing_id(mesh, check):
    count = 32 * _UNIT
    for key in _ENDPOINTS:
        if key in mesh:
            count += _value_bytes(mesh[key], check)
    rule = mesh.get('booked_cell_rule', {})
    if type(rule) is dict:
        if 'closed_graph_id' in rule:
            count += _value_bytes(rule['closed_graph_id'], check)
    else:
        count += _value_bytes(rule, check)
    count += 3 * _UNIT                       # three counts: no row, identifier or required face is copied
    # Nothing below is copied or priced. The rows are still read as the pricing read them, so a saved
    # mesh whose rows are not records is refused at the same point and with the same error.
    missing_id = None
    for rows, keys in (('cells', ('cell_id', 'logical_cell_id')), ('faces', ('face_id',))):
        len(mesh[rows])
        for row in mesh[rows]:
            check()
            for key in keys:
                if key in row:
                    row[key]
                elif key == keys[0] and missing_id is None:
                    missing_id = key
    # Both copy generation and its largest temporary Unicode generation fit.
    return 2 * count, missing_id


def _project_mesh(mesh, check, missing_id):
    result = {key: _copy_value(mesh[key], check) for key in _ENDPOINTS if key in mesh}
    rule = mesh.get('booked_cell_rule', {})
    result['booked_cell_rule'] = (
        {key: _copy_value(rule[key], check) for key in ('closed_graph_id',) if key in rule}
        if type(rule) is dict else _copy_value(rule, check))
    # Sizing already visited every row. Preserve the refusal after compact admission.
    if missing_id is not None:
        raise KeyError(missing_id)
    for rows in ('cells', 'faces'):
        result[rows] = range(len(mesh[rows]))
    result['required_thermal_boundary_faces'] = range(len(mesh['required_thermal_boundary_faces']))
    return result


def _compact_mesh(blob, resources, budget, cancel, observe_counts):
    check = lambda: resources.check(cancel)
    with resources.decoded(blob, budget=budget, cancel=cancel) as decoded:
        if observe_counts is not None:
            observe_counts(dict(cells=len(decoded.value['cells']), faces=len(decoded.value['faces'])))
        # The observer runs before compact admission and before graph decoding.
        with resources.workspace(budget, 65536 + 4096 * _sys.getrecursionlimit(), cancel=cancel,
                                 category='private-original-coverage-sizing'):
            count, missing_id = _projection_size_and_missing_id(decoded.value, check)
        workspace = resources.workspace(budget, count, cancel=cancel,
                                        category='private-original-coverage-compact')
        workspace.__enter__()
        try:
            value = _project_mesh(decoded.value, check, missing_id)
            owner = resources.P.OwnedSolve(value, workspace)
            del value
        except BaseException:
            workspace.__exit__(*_sys.exc_info())
            raise
    # decoded.value has expired before an owner can escape this function.
    return owner


def _coverage_bytes(mesh, graph, resources, cancel):
    """Fund the unchanged lists/sets, retained Fractions and local comparison work."""
    from atlas_tectonics._private.integration.heat import gmp_resources as native_resources
    arithmetic = resources.L.RationalGrowth(resources.A.exact_library(), native_resources, cancel)
    slots = largest_encoded = 0
    for row in graph['cells']:
        resources.check(cancel)
        pair = row['end_volume_m3']
        shape = _CANONICAL_SHAPES.pair_shape(pair, hexadecimal=True)
        slots += arithmetic.slot(shape)
        largest_encoded = max(largest_encoded, sum(len(v) for v in pair))
        # Covers int conversion/gcd, canonical hex conversion and cross-products
        # in Fraction min/order comparisons, without a global denominator sum.
        arithmetic.expression_bits = max(arithmetic.expression_bits,
                                          8 * (shape.numerator + shape.denominator))
    # The mesh contributes three counts; none of its rows or required faces is listed.
    containers = _UNIT * (16 * len(graph['cells']) + 128)
    return containers + 2 * slots + arithmetic.scalar_work(rational_slots=16) + 16 * largest_encoded


def check_saved(mesh_blob, graph_blob, graph_id, resources, budget, cancel=None, observe_counts=None,
                *, issued_graph=False):
    """Check immutable saved operands without issuing native objects or writing.

    A report proves the existing physical-coverage predicates only. It does not
    prove that saved bytes are a current live owner, an accepted endpoint, or
    historically the same mesh. The caller must bind their source/provenance.

    Saved graph bytes are decoded whole: that decode is what refuses a truncated
    or malformed record. ``issued_graph`` is for the canonical bytes of a live
    closed graph, whose cells alone are then decoded.
    """
    from atlas_tectonics.integration.heat.mimetic_heat import _q
    from atlas_tectonics._private.codecs.compact_restart_patch import decoded_member
    with _compact_mesh(mesh_blob, resources, budget, cancel, observe_counts) as compact:
        with (decoded_member(graph_blob, 'cells', resources, budget, cancel, category='private-original-coverage-cells')
              if issued_graph else resources.decoded(graph_blob, budget=budget, cancel=cancel)) as decoded:
            with resources.workspace(budget, 65536 + 4096 * _sys.getrecursionlimit(), cancel=cancel,
                                     category='private-original-coverage-sizing'):
                count = _coverage_bytes(compact.value, decoded.value, resources, cancel)
            with resources.workspace(budget, count, cancel=cancel,
                                     category='private-original-coverage-check'):
                def decode(pair):
                    resources.check(cancel)
                    return _q(pair)
                result = physical_coverage(compact.value, decoded.value, graph_id, decode)
                result['minimum_positive_booked_volume_m3'] = _copy_value(
                    result['minimum_positive_booked_volume_m3'], lambda: resources.check(cancel))
                resources.check(cancel)
    return result


def inspect_preadvance(mesh, graph, bounds, resources, budget, cancel, artifacts, record, save):
    from atlas_shared.execution.profiling import diagnostic_captures_enabled
    if diagnostic_captures_enabled():
        record['preadvance_operands'] = save_operands(artifacts, mesh=mesh._json,
            closed_graph=graph._json, bounds=bounds._json)
        save()
    def observe_counts(counts):
        record['observed_preadvance_counts'] = counts
        save()
    result = check_saved(mesh._json, graph._json, graph.geometry_id, resources, budget,
                         cancel=cancel, observe_counts=observe_counts, issued_graph=True)
    record['current_physical_coverage'] = result
    save()
    return result
