"""Connected owned uniform-k physical-face reconstruction, private successor.

Same polygons, point/power observations, dyadic basis, exact complete-shell
policy, jump, rank fallback and precision defaults as FUNCTIONALS r1. A caller
must own the supplied decoded payload and full native geometry validation.
Every created stage has prospective accounted ownership; this is not a GMP
allocator/RSS proof, native route or whole-forward resource certificate.

The observer receives only before-face metadata and completed owned rows, not
transient matrices. Completed rows are borrowed until the returned owner closes.
No raw temporary may escape and silently invalidate a released-stage claim.

R4 retains completed rows through owned value r3. It also shrinks the
reservation of the call's prepared geometry once ``_prepare`` has returned:
that reservation is sized for the widest intermediate of the preparation in
every slot, and it used to be held for the whole call. What ``_prepare`` built
then exists and is counted (counted blocks r1); the reservation falls to that.
No arithmetic, order, support or precision differs.

R5 can hand the loop over the selected faces to worker processes (functionals
parallel r1). It does so only while the call is metered (process meter r1), at
least that module's minimum of faces has to be reconstructed (a face with a
prescribed power is not counted) and no observer is given; otherwise the loop
runs here as in R4. A worker calls this module's own
``_face`` with the same inputs, so the rows, their order and every census field
but the wall-clock seconds are R4's, and so is every reservation formula. What
is not the same (the ledger's timeline, object sharing between rows and the
prepared geometry) is listed in that module.
"""
from fractions import Fraction
import sys
from time import perf_counter
from typing import cast

from atlas_tectonics._private.integration.heat import functionals_kernel as F
from atlas_tectonics._private.integration.heat import certification_resources as I
from atlas_tectonics._private.integration.heat import counted_blocks as COUNT
from atlas_tectonics._private.integration.heat import exact_growth as E
from atlas_tectonics._private.integration.heat import support_basis_resources as B
from atlas_tectonics._private.integration.heat import polygon_moment_inventory as MOMENT
from atlas_tectonics._private.integration.heat import functional_bounds_kernel as FUNCTIONAL
from atlas_tectonics._private.integration.heat import retained_record_blocks as RETAIN
from atlas_tectonics._private.integration.heat import decimal_sparse_core as P
from atlas_tectonics._private.integration.heat import functionals_parallel as PARALLEL

G = F.G
PRECISIONS = F.K.PRECISIONS


def _prepare(payload, boundary_point_faces, boundary_power_faces, conductivity, *, budget, cancelled):
    cells, faces = payload['cells'], payload['faces']
    # Counts and hex widths only; no int/mpq decode before admission.
    incidence = largest_bits = 1
    for cell in cells:
        I.check(cancelled)
        incidence += len(cell['faces'])
    for records, fields in ((cells, ('centroid_m',)), (faces, ('centroid_m', 'area_vector_m2'))):
        for record in records:
            for field in fields:
                raw = record[field]
                for pair in raw:
                    if type(pair) is G.mpq:
                        largest_bits = max(largest_bits, 8*sys.getsizeof(pair))
                    else:
                        largest_bits = max(largest_bits, 4*len(pair[0]), 4*len(pair[1]))
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    metadata = 262144+I.D.CONTAINER_UNIT*(24*len(cells)+48*len(faces)+16*incidence+256)
    work = R.OwnedWorkspace(budget, metadata, category='heat-functional-geometry', cancelled=cancelled)
    work.__enter__()
    try:
        arena = E.Arithmetic(work, G, scalar_slots=3*len(cells)+8*len(faces)+128,
            container_bytes=metadata, initial_bits=max(largest_bits, 8*B._coordinate(conductivity)), cancelled=cancelled)
        def decode(pair):
            if type(pair) is G.mpq:
                arena.reserve(max(pair.numerator.bit_length(), pair.denominator.bit_length(), 1))
                return pair
            arena.reserve(max(4*len(pair[0]), 4*len(pair[1]), 1))
            return G.mpq(int(pair[0], 16), int(pair[1], 16))
        def vector(raw):
            return tuple(decode(pair) for pair in raw)
        def total(values):
            result = arena.q(0)
            for value in values:
                result = arena.rational('add', result, value)
            return result
        ids = {cell['cell_id']: i for i, cell in enumerate(cells)}
        face_ids = {face['face_id'] for face in faces}
        dirichlet, neumann = set(boundary_point_faces), set(boundary_power_faces)
        if type(conductivity) is Fraction:
            k = G.mpq(conductivity.numerator, conductivity.denominator)
        else:
            k = arena.q(conductivity)
        points, linked, owners_of = {}, {}, {}
        for i, cell in enumerate(cells):
            I.check(cancelled)
            points['cell', i] = vector(cell['centroid_m'])
            for fid, sign in cell['faces']:
                linked[fid, i] = sign
                owners_of.setdefault(fid, set()).add(i)
        indexed_view = payload.get('_indexed')
        geometry, face_data = {}, {}
        for face in faces:
            I.check(cancelled)
            fid = face['face_id']
            owners = sorted((ids[cid], linked[fid, ids[cid]]) for cid in face['owners'])
            centre, normal = vector(face['centroid_m']), vector(face['area_vector_m2'])
            geometry[fid] = dict(centre=centre, normal=normal, owners=owners)
            face_data[fid] = (dict(face, _indexed_view=indexed_view)
                              if indexed_view is not None and '_indexed_view' not in face else face)
            if fid in dirichlet:
                points['wall', fid] = centre
            elif fid in neumann:
                points['power', fid] = centre
                i, sign = owners[0]
                squared = total(arena.rational('multiply', a, a) for a in normal)
                distance = arena.rational('multiply', sign, total(
                    arena.rational('multiply', a, arena.rational('subtract', b, c))
                    for a, b, c in zip(normal, centre, points['cell', i], strict=True)))
                geometry[fid]['beta'] = arena.rational('divide', distance, arena.rational('multiply', k, squared))
        return P.OwnedSolve(dict(points=points, geometry=geometry, face_data=face_data,
            face_ids=face_ids, dirichlet=dirichlet, neumann=neumann, conductivity=k), work)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise


PREPARED_KEYS = frozenset(('points', 'geometry', 'face_data', 'face_ids', 'dirichlet', 'neumann', 'conductivity'))
PREPARED_OWNER = 8192


def _prepared_bytes(prepared, cancelled):
    """What the objects ``_prepare`` created occupy, once it has returned.

    Its arithmetic arena, scratch and local maps are gone by then; what is left
    is this graph. The points and the per-face geometry are counted object by
    object, aliases each time. The face records and the identifiers held by the
    sets belong to the caller's decoded payload: only the containers that hold
    them are counted. Returns None for a graph this count does not know.
    """
    if type(prepared) is not dict or set(prepared) != PREPARED_KEYS:
        return None
    total = COUNT.own_bytes(prepared, G)+PREPARED_OWNER
    for name in prepared:
        total += COUNT.own_bytes(name, G)
    for name in ('points', 'geometry'):
        pending = [prepared[name]]
        while pending:
            item = pending.pop()
            I.check(cancelled)
            if type(item) not in (dict, list, tuple, str, int, G.mpq):
                return None
            total += COUNT.own_bytes(item, G)
            if type(item) is dict:
                for key, child in item.items():
                    pending.append(key)
                    pending.append(child)
            elif type(item) in (list, tuple):
                pending.extend(item)
    for name in ('face_data', 'face_ids', 'dirichlet', 'neumann'):
        if type(prepared[name]) not in (dict, set, frozenset):
            return None
        total += COUNT.own_bytes(prepared[name], G)
    if type(prepared['conductivity']) is not G.mpq:
        return None
    return total+COUNT.own_bytes(prepared['conductivity'], G)


def _face(fid, data, prepared, moment, *, budget, cancelled, certification_precisions):
    """All per-face numerical frames vanish before transfer of completed row."""
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    points, geometry = prepared['points'], prepared['geometry']
    metadata = 262144+I.D.CONTAINER_UNIT*(24*len(points)+256)
    work = R.OwnedWorkspace(budget, metadata, category='heat-functional-face', cancelled=cancelled)
    work.__enter__()
    try:
        centre, normal, owners = data['centre'], data['normal'], data['owners']
        if fid in prepared.get('two_point', ()):    # a small cell's face: the low stage's exact two-point row
            exact = prepared['two_point'][fid]
            bounds = {key: (G.mpq(lo.numerator, lo.denominator), G.mpq(hi.numerator, hi.denominator))
                      for key, (lo, hi) in exact['bounds'].items()}
            return P.OwnedSolve(dict(row=dict(face_id=fid, owners=owners, ordered_keys=list(exact['ordered_keys']),
                                              bounds=bounds),
                diagnostics=dict(face_id=fid, two_point_exact=True, samples=0,
                                 moment_identity_kind='small-cell-two-point')), work)
        if fid in prepared['neumann']:
            key, value = ('power', fid), G.mpq(owners[0][1])
            return P.OwnedSolve(dict(row=dict(face_id=fid, owners=owners, ordered_keys=[key], bounds={key: (value, value)}),
                diagnostics=dict(face_id=fid, prescribed_power_exact=True, samples=1,
                                 moment_identity_kind='prescribed-exact-transfer')), work)
        target_moment = moment(fid)
        pool = prepared.get('pool')    # a worker's observations, prepared once for all its faces
        screen_owner = work.stack.enter_context(B.support(list(points.items()) if pool is None else pool, centre,
                                                        budget=budget, minimum=40, cancelled=cancelled))
        screen = screen_owner.value
        ranked, full_order = list(screen.shell), False
        count = len(ranked)
        basis_owner = work.stack.enter_context(B.basis(centre, [p for _, _, p in ranked], budget=budget, cancelled=cancelled))
        basis, k = basis_owner.value, prepared['conductivity']
        def observation(key):
            I.check(cancelled)
            if key[0] != 'power':
                if cancelled is None or prepared.get('_owned_guard', False):
                    if key == ki:
                        return pi
                    if key == kj:
                        return pj
                return basis.point(points[key])
            observed = geometry[key[1]]
            oriented = basis.flux(observed['centre'], observed['normal'], moment(key[1]), k)
            factor = basis.op('multiply', observed['beta'], observed['owners'][0][1])
            return basis.multiply(oriented, factor)
        gradient = basis.flux(centre, normal, target_moment, k)
        i, sign = owners[0]
        ki = ('cell', i)
        kj = ('cell', owners[1][0]) if len(owners) == 2 else ('wall', fid)
        denominator = basis.op('multiply', sign, basis.total(basis.op('multiply', a, basis.op('subtract', b, c))
            for a, b, c in zip(normal, points[kj], points[ki], strict=True)))
        tau = basis.op('divide', basis.op('multiply', k, basis.total(basis.op('multiply', a, a) for a in normal)), denominator)
        signed_tau = basis.op('multiply', sign, tau)
        pi, pj = basis.point(points[ki]), basis.point(points[kj])
        target = basis.target(gradient, pi, pj, signed_tau)
        matrix = [observation(key) for _, key, _ in ranked[:count]]
        attempts, expansions = [], 0
        rank_upper_bound = None
        while True:
            I.check(cancelled)
            # Attempts retain their audits; reserve new keys/conversion/list
            # generations before constructing this declared complete shell.
            metadata += I.D.CONTAINER_UNIT*(4*count+64)
            work.resize_before_allocation_or_after_drop(metadata)
            keys = [key for _, key, _ in ranked[:count]]
            conversion = [geometry[key[1]]['beta'] if key[0] == 'power' else G.mpq(1) for key in keys]
            owner = work.stack.enter_context(FUNCTIONAL.functional_bounds(matrix, target, keys,
                (ki, kj), signed_tau, conversion, gradient=gradient, base_observations=(pi, pj),
                budget=budget, cancelled=cancelled, certification_precisions=certification_precisions,
                _rank_upper_bound=rank_upper_bound))
            audit = owner.value['evidence']
            attempts.append(audit)
            if owner.value['status'] == 'CERTIFIED':
                result = owner.value['row']
                break
            if not full_order:
                ranked, full_order = list(screen.full_ranking()), True
            cutoff, end = ranked[count][0], count+1
            while end < len(ranked) and ranked[end][0] == cutoff:
                end += 1
            # The basis and prefix stay fixed. Each appended row can add at most one rank.
            rank = audit['rank']
            rank_upper_bound = rank + (end - count) if rank is not None else None
            matrix.extend(observation(key) for _, key, _ in ranked[count:end])
            count, expansions = end, expansions+1
        row = dict(face_id=fid, owners=owners, **result)
        census = dict(face_id=fid, samples=count, rank=audit['rank'], expanded_shells=expansions,
            power_observations=sum(key[0] == 'power' for _, key, _ in ranked[:count]),
            support_screen=dict(screen.diagnostics), functional_attempts=attempts,
            moment_identity_kind=audit['moment_identity_kind'])
        return P.OwnedSolve(dict(row=row, diagnostics=census), work)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise


def reconstruct(payload, *, boundary_point_faces, boundary_power_faces, budget,
                conductivity=1, cancelled=None, selected_faces=None, observe=None,
                certification_precisions=PRECISIONS, two_point_rows=None):
    """Owner.value is (rows, evidence); selected rows preserve payload order.

The decoded payload/full geometry are caller-owned. This covers newly created
geometry metadata, moments, supports, basis rows, rank/interval/exact work and
retained rows/proofs. Observers may borrow completed rows only while owner lives.
"""
    F.K._require_gmp()
    I.check(cancelled)
    began = perf_counter()
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    metadata = 262144+I.D.CONTAINER_UNIT*(24*len(payload['faces'])+256)
    work = R.OwnedWorkspace(budget, metadata, category='heat-functional-retained-rows', cancelled=cancelled)
    work.__enter__()
    try:
        prepared_owner = work.stack.enter_context(_prepare(payload, boundary_point_faces,
            boundary_power_faces, conductivity, budget=budget, cancelled=cancelled))
        prepared = prepared_owner.value
        if COUNT.supported(G):
            # _prepare has returned: its arena, scratch and local maps are gone,
            # and what it built exists. Hold that, not the worst case for it.
            settled = _prepared_bytes(prepared, cancelled)
            if settled is not None and settled < prepared_owner._workspace.lease.count:
                prepared_owner._workspace.resize_before_allocation_or_after_drop(settled)
        prepared['two_point'] = dict(two_point_rows or {})
        face_ids, partial = prepared['face_ids'], selected_faces is not None
        if partial:
            requested = tuple(selected_faces)
            selected = set(requested)
        else:
            selected = face_ids
        moments = {}
        def moment(fid):
            if fid not in moments:
                owned = work.stack.enter_context(
                    PARALLEL._acquire_moment(MOMENT, fid, prepared['face_data'][fid], budget=budget, cancel=cancelled))
                moments[fid] = owned.value['moment']
            return moments[fid]
        rows, census = [], []
        # Zero is the unchanged loop. An observer is promised its faces in order, one at a time.
        # A face with a prescribed power needs no reconstruction and is not counted.
        wanted = None
        if observe is None and len(selected) >= PARALLEL.MIN_FACES and cast(int, PARALLEL.starting()) >= 2:
            wanted = len(selected-prepared['neumann']-set(prepared['two_point']))
            shared = cast(int, PARALLEL.workers(budget, wanted))
        else:
            shared = 0
        pooled, taken = shared >= 2, 0
        def needs_worker(fid):
            return fid not in prepared['neumann'] and fid not in prepared['two_point']

        if pooled:
            pool_rows, pool_census, validated = PARALLEL.reconstruct_faces(sys.modules[__name__], prepared,
                (face['face_id'] for face in payload['faces'] if face['face_id'] in selected
                 and needs_worker(face['face_id'])),
                budget=budget, cancelled=cancelled, certification_precisions=certification_precisions,
                work=work, retain=RETAIN, _wanted=wanted)
        else:
            validated = moments
        for face in payload['faces']:
            fid = face['face_id']
            if fid not in selected:
                continue
            I.check(cancelled)
            if pooled and needs_worker(fid):     # the pool's next row, in this same payload order
                rows.append(pool_rows[taken])
                census.append(pool_census[taken])
                taken += 1
                continue
            if observe is not None:
                observe('before-face', dict(face_id=fid, rows_completed=len(rows)))
            temporary = _face(fid, prepared['geometry'][fid], prepared, moment, budget=budget,
                cancelled=cancelled, certification_precisions=certification_precisions)
            try:
                retained = RETAIN.transfer(temporary, budget=budget, cancelled=cancelled)
            except BaseException:
                temporary.__exit__(*sys.exc_info())
                raise
            work.stack.enter_context(retained)
            rows.append(retained.value['row'])
            census.append(retained.value['diagnostics'])
            if observe is not None:
                observe('certified-row', dict(row=rows[-1], diagnostics=census[-1]))
        interval_faces = exact_faces = exact_attempts = 0
        for entry in census:
            if entry.get('prescribed_power_exact') or entry.get('two_point_exact'):
                continue
            attempts = entry['functional_attempts']
            exact_attempts += sum(bool(item['exact_fallback']) for item in attempts)
            interval_faces += attempts[-1]['route'] in ('interval', 'interval-reduced')
            exact_faces += attempts[-1]['route'] in ('exact-fallback', 'exact-reduced-zero')
        evidence = dict(seconds=perf_counter()-began, basis_dimension=20,
            all_twenty_integrated_moment_identities_certified=True,
            all_twenty_integrated_moment_checks_exact=interval_faces == 0, census=census,
            interval_certified_faces=interval_faces, exact_fallback_faces=exact_faces,
            exact_fallback_attempts=exact_attempts, coefficient_output='exact-rational-enclosures',
            assembly_requirement='Enclose exact cross-face sums before Decimal80 rounding',
            moment_certificate_note='Interval route is an algebraic identity, not materialised rational coefficient checks',
            nearest_shell_rule='conservative interval screening, exact complete shell, full exact rank-expansion fallback',
            power_input_convention='outward face-integrated watts',
            power_scaling='normal_distance/(conductivity*face_area), exact area-vector ratio',
            exterior_temperature_samples=len(prepared['dirichlet']), prescribed_power_faces=len(prepared['neumann']),
            two_point_faces=len(prepared['two_point']),
            general_planar_convex_face_moments=True, stability_proven=False,
            production_resource_accounting=False, partial_reconstruction=partial,
            physical_functional_equations_and_precision_unchanged=True,
            exact_cubic_basis_frame='nearby binary64 dyadic origin and power-of-two scale',
            physical_geometry_rounded=False, functional_cancellation_per_scalar=True,
            reconstruction_scope='SELECTED_FACES_ONLY' if partial else 'ALL_PHYSICAL_FACES',
            full_incidence_metadata_checked=True, full_polygon_geometry_validated=not partial,
            full_geometry_acceptance=False, selected_face_ids=[row['face_id'] for row in rows],
            total_physical_faces=len(payload['faces']), polygon_moments_computed=len(validated),
            prospective_stage_ownership=True, allocator_or_rss_bound=False,
            decoded_payload_and_full_native_geometry_caller_owned=True, whole_forward_admission=False,
            observer_scope='before-face metadata and completed owned rows; no transient matrices')
        I.check(cancelled)
        return P.OwnedSolve((rows, evidence), work)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise


