"""Conducted heat on the fixed Y=0 faces during a moving contact solve."""
from copy import copy
from fractions import Fraction as Q
from itertools import pairwise
import math
from types import SimpleNamespace

import numpy as np

from atlas_tectonics.regional.execution3d import _cancel
from .contact_interior import fixed_tiles, tile_heat
from .contact_layer import Refused


def _rectangle(corners):
    x, y, z = np.asarray(corners).T
    a, b, c, d = x.min(), x.max(), z.min(), z.max()
    # A cut can leave extra vertices along a side. Every edge must follow the perimeter.
    vertical = ((x == a) | (x == b)) & (x == np.roll(x, 1))
    horizontal = ((z == c) | (z == d)) & (z == np.roll(z, 1))
    if y.any() or not (vertical | horizontal).all():
        raise Refused('fixed heat needs rectangular cuts on Y=0')
    return a, b, c, d


def _windows(step, x, seams, first, last):
    """Times when a moving s edge crosses an X edge, for the interval's constant angular speed."""
    times = {step.start, step.end}
    if first != last:
        low, high = sorted((first, last))
        for edge in x:
            for seam in seams:
                angle = math.atan(-seam/edge)
                if low < angle < high:
                    times.add(step.start+(step.end-step.start)*((angle-first)/(last-first)))
    return pairwise(sorted(times))


class FixedTiles:
    """Pass as watch to contact_field.solve for one interval.

    by_face[face] and windows[face, start, end] hold (I, dI) in J out of the
    first owner. The sums are exact over quadrature estimates, without an error bound.
    Only the face extents and results survive the callback.
    """

    def __init__(self, faces, collar_index, cancel):
        self.cancel = cancel
        self.tiles = {face: (sign, *_rectangle(faces[face][0]))
                      for face, (_, _, sign) in fixed_tiles(faces, collar_index).items()}
        self.windows, self.by_face = {}, {}

    def asks(self, case, start, end):
        """The calls of the inner side that this step will make. None depends on an answer, so go through it with zeros."""
        found = []

        def nothing(x, y, z, f, only=None):
            return None, np.zeros((*np.broadcast_shapes(np.shape(x), np.shape(z)), 3))

        def note(*ask):
            found.append(ask)
            return nothing(*ask)

        dry, still = copy(self), copy(case)
        dry.windows, dry.by_face, still.inner = {}, {}, note
        dry(SimpleNamespace(case=still, start=start, end=end, cuts=tuple(axis.edges for axis in case.axes), at=nothing))
        return found

    def __call__(self, step):
        case = step.case
        xs, ss, zs = map(np.asarray, step.cuts)
        angles = case.turned(step.start), case.turned(step.end)
        turns = [-math.tan(angle) for angle in angles]
        for face, (sign, a, b, c, d) in self.tiles.items():
            across = [edge*t for t in turns for edge in (a, b)]
            low, high = min(across), max(across)
            if not (case.base <= a < b <= case.far and -case.side <= c < d <= case.side
                    and ss[0] <= low and high <= ss[-1]):
                raise Refused('fixed heat face beyond the field')
            x = np.r_[a, xs[(a < xs) & (xs < b)], b]
            z = np.r_[c, zs[(c < zs) & (zs < d)], d]
            seams = ss[(low < ss) & (ss < high)]
            dz = np.diff(z)

            def slopes(u, v, f):
                # Map the unit square onto every piece. X widths change with f, Z widths do not.
                _cancel(self.cancel)
                t = -math.tan(case.turned(f))
                cuts = x
                if t and seams.size:
                    extra = seams/t
                    cuts = np.sort(np.r_[x, extra[(a < extra) & (extra < b)]])
                dx = np.diff(cuts)
                xx = cuts[:-1, None, None, None]+dx[:, None, None, None]*u
                zz = z[:-1, None, None]+dz[:, None, None]*v
                area = dx[:, None]*dz
                first = np.einsum('ij,ijuv->uv', area, case.inner(xx, 0., zz, f, 1)[1][..., 1])
                return first, np.einsum('ij,ijuv->uv', area, step.at(xx, 0., zz, f)[1][..., 1])

            total, change = self.by_face.get(face, (Q(0), Q(0)))
            for start, end in _windows(step, x, seams, *angles):
                pair = tile_heat(sign, (0, 1), (0, 1), (start, end), slopes)
                self.windows[face, start, end] = pair
                total += pair[0]
                change += pair[1]
            self.by_face[face] = total, change


_REACH = 60000.  # fixed physical Y, leaving clearance in the moving 70 km strip


def _sink_windows(lo, hi, a, b, bottom2, top2, start, turn):
    """Birth meridian crossing a world-aligned box. Other cuts need their own events.

    The radial coordinate R on the meridian projects to (R cos t, R sin t).
    In R,Z the shell, rays and Z slab are fixed. Their radial extrema occur
    at corners or at a shell's equator. Keep squared radii exact until atan2.
    The meridian has turned by start before this interval and doesn't cross Y=0 in it.
    """
    if not turn:
        return ((0., 1.),)
    xs, ys, zs = zip(lo, hi, strict=True)
    radii = set()
    for shell in (bottom2, top2):
        if zs[0] <= 0 <= zs[1]:
            radii.add(shell)
        for z in zs:
            radii.add(shell-z*z)
        for x, _, z in (a, b):
            radii.add(shell*x*x/(x*x+z*z))
    for x, _, z in (a, b):
        if z:
            radii.update((height*x/z)**2 for height in zs)
    times = {0., 1.}

    def meet(x, y):
        fraction = (math.atan2(y, x)-start)/turn
        if 0. < fraction < 1.:
            times.add(fraction)

    for x in xs:
        for y in ys:
            meet(x, y)
        for r2 in radii:
            if r2 > x*x:
                meet(x, math.copysign(math.sqrt(r2-x*x), 2*start+turn))
    for y in ys:
        for r2 in radii:
            if r2 > y*y:
                meet(math.sqrt(r2-y*y), y)
    return tuple(pairwise(sorted(times)))


def _outside_boxes(opening):
    """World X,Z limits from the exterior opening, which already includes the buried block."""
    from .contact_field import _AWAY
    from .contact_layer import _q

    base, far, length = map(_q, opening)
    side, reach = length/2, Q(float(_AWAY[-1]))
    return ((far, far+reach, -side-reach, side+reach),
            (base, far, -side-reach, -side),
            (base, far, side, side+reach))


def posed_sink_windows(support, receipt, target, budget, *, opening=None):
    """One selected outward trench segment in one interval, world X,Y,Z.

    The caller matches the support and left donor to this export and uses
    the same right-plate turn in the field. The support's rays keep every
    earlier turn, so a continued trench needs no other history. Keep the voxel bounds for
    _covered. section(f) gives the exact linear ring before shell clipping,
    squared shell radii, and the uniquely rounded positive cosine.
    """
    from contextlib import ExitStack

    from atlas_tectonics.integration.geometry import differential_geometry as D
    from atlas_tectonics.integration.geometry import wall_measures as W
    from atlas_tectonics._private.integration.geometry.partition_routing_patch import _interface_operand

    with ExitStack() as held:
        origin = _interface_operand(support, held)
        record, component, layer, cell = D._support_component(origin, receipt['logical_cell_id'], budget)
    with D.B._arithmetic(cell._geometry(), budget):
        lo, hi = cell._bounds()
        planes = D.O._box_planes(cell)
    boxes = [(lo, hi)]
    if opening is not None:
        # Disjoint pieces of the field outside the collar. These are only
        # integration limits. The original voxel planes still clip each pose.
        boxes = []
        for x0, x1, z0, z1 in _outside_boxes(opening):
            lower = max(lo[0], x0), lo[1], max(lo[2], z0)
            upper = min(hi[0], x1), hi[1], min(hi[2], z1)
            if lower[0] < upper[0] and lower[2] < upper[2]:
                boxes.append((lower, upper))
        if not boxes:
            return ()
    name = receipt['constraint_name']
    cuts = record['constraints']
    edge = cuts[name]
    if edge['kind'] != 'moving-ray-edge':
        raise Refused('sink requires a two-ray trench')
    rays = D._constraint_edge_ray_paths(edge)
    path = D._rigid_plane_path(edge, decoded_rays=rays)
    rock = D._load_vec(record['material_angular_velocity_rad_s'])
    if path is None or any(rock[:2]) or any(d[1] or any(w[:2]) for d, w, _ in rays):
        raise Refused('sink needs one axial turn from the birth meridian')
    # A stationary pole can have a different stored rate to the other ray.
    normal, before, rate = path
    a, b = (d for d, _, _ in rays)
    sign = next(s for key, s in component['constraints'] if key == name)
    literals = tuple((key, s) for key, s in component['constraints'] if key != name)
    cuts = {key: cuts[key] for key, _ in literals}
    normal_y = normal[1]
    if -sign*normal_y*(rock[2]-rate[2]) <= 0:
        raise Refused('sink needs outward relative motion at positive X')
    duration = W._decode(record['duration_s'])
    if boxes[0][0][0] <= 0:
        raise Refused('sink voxel crosses the rotation axis')
    face = ((0, 0, 0), (1, 0, 0), (0, 0, 1))

    bottom, top = layer.bottom_radius_m**2, layer.top_radius_m**2

    def section(f, bounds, extrema):
        t = Q(f)*duration
        with D.B._Arena(budget) as arena:
            turned = tuple(a+t*w for a, w in zip(before, rate, strict=True))
            (x, y, _), e = W._pose_vector((Q(1), Q(0), Q(0)), turned, Q(1), Q(1), 24, arena)
            if x <= e:
                raise Refused('sink no longer a graph over X,Z')
            cosine = x-e, x+e
            if float(cosine[0]) != float(cosine[1]):
                raise Refused('unresolved sink shell projection')
            slope = D._product((y-e, y+e), (1/cosine[1], 1/cosine[0]))
            inner = outer = W._rectangle(bounds)

            def clip(u, v, offset, sign):
                nonlocal inner, outer
                lower, upper = D._boxed_constraint_lines(face, extrema, (u, (0, 0), v), offset, sign)
                inner = W._clip2(inner, lower, arena)
                outer = W._clip2(outer, upper, arena)

            # Nonnegative coefficients of the two rays in the meridian.
            for ray, direction in ((a, normal_y), (b, -normal_y)):
                factor = -ray[0]
                # A positive cosine factor cancels on a horizontal ray.
                v = D._wp23_scale(cosine, factor) if ray[2] else (factor, factor)
                clip((ray[2], ray[2]), v, 0, 1 if direction > 0 else -1)

            def halfspace(normal, error, offset, sign):
                nx, ny, nz = normal
                low, high = D._product((ny-error, ny+error), slope)
                clip((nx-error+low, nx+error+high), (nz-error, nz+error), offset, sign)

            for plane in planes:
                halfspace(plane[:3], 0, plane[3], -1)
            for key, side in literals:
                if not outer:
                    break
                halfspace(*D._constraint_pose(cuts[key], t, t, 24, arena), side)
            if inner != outer:
                raise Refused('sink edge needs a non-rational or unresolved pose')
            return outer, bottom, top, float(cosine[0])

    from functools import partial
    import weakref
    from atlas_tectonics.integration.coupling.regional_inventory import _width

    patches = []
    box_args = []
    for lower, upper in boxes:
        bounds = ((lower[0], upper[0]), (lower[2], upper[2]))
        extrema = D._face_coordinate_extrema(face, bounds)
        cut = partial(section, bounds=bounds, extrema=extrema)
        windows = _sink_windows(lower, upper, a, b, bottom, top, float(before[2]), float(rate[2]*duration))
        if windows:
            box_args.append((bounds, extrema))
            patches.extend(dict(kind='sink', target=target, section=cut, window=window,
                                x_m=bounds[0], z_m=bounds[1]) for window in windows)
    if patches:
        kept = (cuts, planes, literals, a, b, normal_y, before, rate, duration, bottom, top)
        retained = _width(kept) + sum(_width(arg) for arg in box_args)
        lease = budget.reserve(retained, category='s8-sink-cut')
        lease.__enter__()
        try:
            weakref.finalize(section, lease.__exit__, None, None, None)
        except BaseException:
            lease.__exit__(None, None, None)
            raise
    return tuple(patches)


def support_lookup(supports):
    """Support id -> the support, with compact handles kept for as long as this is."""
    from functools import cache
    from atlas_tectonics._private.integration.geometry.partition_native_patch import _Supports
    from atlas_tectonics._private.integration.geometry.partition_routing_patch import retain_compact_by_id

    if type(supports) is _Supports:
        return cache(lambda identity: retain_compact_by_id(supports.view, identity))
    return (supports if isinstance(supports, dict) else {s.support_id: s for s in supports}).__getitem__


def trench_sinks(row, graph, exchanges, supports, budget, cancel):
    """Bind every export of the sinking plate in any interval to its issued segment, before closing the partition."""
    from atlas_tectonics._private.codecs import compact_restart_patch as codec
    from atlas_tectonics._private.integration.coupling.s8_layer import _STOCK_PREFIX
    from atlas_tectonics._private.integration.geometry.live_spatial_patch import ReceiptSpan

    lineages = {item['stock_id'].removeprefix(_STOCK_PREFIX): item['stock_lineage']
                for item in graph.get('selected_finite_inventory_volumes') or ()}
    selected = []
    for ex in exchanges:
        stock_id = ex['stock_id'].removeprefix(_STOCK_PREFIX)
        line = lineages[stock_id]
        if (line['kind'] == 'declared-finite-trench-export'
                and line['source_context']['plate_id'] == row['plates'][0]):
            node = _STOCK_PREFIX + stock_id
            selected.append((ex['physical_certificate_id'], (ex['face_id'], ex['physical_cell_id'], node)))
    if not selected:
        return []
    receipts = graph['physical_measure_receipts']
    if isinstance(receipts, ReceiptSpan):
        cached = receipts.spans or {}
        missing = {key for key, _ in selected if key not in cached}
        found = (codec.member_spans(receipts.view, missing,
                                    check=lambda: _cancel(cancel), budget=budget)
                 if missing else {})
    lookup = support_lookup(supports)          # keeps selected handles until all their segments have been cut
    patches = []
    for key, target in selected:
        _cancel(cancel)
        if isinstance(receipts, ReceiptSpan):
            start = (cached if key in cached else found)[key][0]
            receipt = codec.read_object_members(receipts.view, ('support_id', 'logical_cell_id', 'constraint_name'),
                                                start=start, check=lambda: _cancel(cancel), budget=budget)
        else:
            receipt = receipts.get(key)
        patches.extend(posed_sink_windows(lookup(receipt['support_id']), receipt, target, budget,
                                          opening=row['layer']['opening']))
    return patches


def shell_span(section, z):
    """Positive world X interval of the shell at each Z in the field quadrature.

    X² / cos²(turn) + Z² = radius². Intersect with the straight ring separately.
    """
    ring, bottom, top, cosine = section
    if not ring:
        return np.zeros_like(z, dtype=float), np.zeros_like(z, dtype=float)
    square = np.square(z, dtype=float)
    return tuple(cosine*np.sqrt(np.maximum(0., float(radius2)-square)) for radius2 in (bottom, top))


def birth_walls(faces, collar, interior, turn):
    """Split the first interval's end faces into field patches and outstanding cuts.

    The only moving edge is the trench. It starts on the fixed Y seam
    and cannot cross it again in this one constant-rate interval.
    """
    from .contact_field import STRIP

    dx, dy, dz = interior.step
    far = interior.middle[0]+dx
    reach = _REACH
    slope = math.tan(turn)
    if abs(turn) >= math.pi/2 or abs(far*slope) > min(STRIP-reach, dy-STRIP):
        raise Refused('the field cannot cover this moving strip inside the collar')
    near, outside = [], []
    for face, (corners, owners) in faces.items():
        if len(owners) != 2 or (owners[0][0] in collar) == (owners[1][0] in collar):
            continue
        x, y, z = corners.T
        if abs(y[0]) == dy and (y == y[0]).all():
            if len(corners) != 4 or len(set(x)) != 2 or len(set(z)) != 2:
                raise Refused('the end needs a rectangular cut')
            outside.append(dict(target=face, wall='y+' if y[0] > 0 else 'y-', window=(0., 1.),
                                x_m=(x.min(), x.max()), z_m=(z.min(), z.max())))
            continue
        if (x == far).all():
            wall, along = 'x+', z
        elif abs(z[0]) == dz and (z == z[0]).all():
            wall, along = ('z+' if z[0] > 0 else 'z-'), x
        else:
            raise Refused('unsupported collar wall')
        # A tilted edge has different Y coordinates at the two ends on Z walls.
        # Keep its identity instead of extending the end polygon's bounding box.
        edges = {}
        for radius, ordinate, place in zip(x, y, along, strict=True):
            if ordinate in (-dy, 0., dy):
                edge = ordinate
            elif ordinate*turn > 0 and abs(ordinate-radius*slope) <= 1e-9*radius:
                edge = None
            else:
                raise Refused('additional cut on a moving wall')
            edges.setdefault(edge, set()).add(place)
        if len(edges) != 2 or len(corners) != 4 or any(len(v) != 2 or v != set(along) for v in edges.values()):
            raise Refused('the wall needs a complete span between its edges')
        a, b = sorted(edges, key=lambda v: far*slope if v is None else v)
        patch = dict(kind='wall', target=face, wall=wall, window=(0., 1.), span_m=(along.min(), along.max()))
        if a == -dy:
            outside.append(dict(patch, y_m=(a, -reach)))
            a = -reach
        if b == dy:
            outside.append(dict(patch, y_m=(reach, b)))
            b = reach
        near.append(dict(patch, y_m=(a, b)))
    return near, outside


def continuation_walls(faces, collar, interior, start_turn, end_turn):
    """Validate start_turn and sign continuity, then delegate end_turn splitting to birth_walls."""
    from .contact_field import STRIP

    dx, dy, _ = interior.step
    far = interior.middle[0]+dx
    limit = min(STRIP-_REACH, dy-STRIP)
    t0, t1 = float(start_turn), float(end_turn)
    if abs(t0) >= math.pi/2 or abs(far*math.tan(t0)) > limit:
        raise Refused('the field cannot cover this moving strip inside the collar')
    if t0*t1 < 0:
        raise Refused('contact reverses across Y=0 within one interval; window split required')
    if t0 != 0. and t1 == 0.:
        raise Refused('contact retreats onto Y=0 within one interval; window split required')
    return birth_walls(faces, collar, interior, t1)


def _max_tile_points(tiles, field_record, degree):
    """Worst-case quadrature point count across FixedTiles callbacks for one interval."""
    from . import contact_field

    if not tiles.tiles:
        return 0
    base, far, length = (float(v) for v in map(contact_field._q, field_record['opening']))
    xs, ss, zs = (axis.edges for axis in contact_field._axes(base, far, length / 2, degree))
    worst = 0
    for _, a, b, c, d in tiles.tiles.values():
        nx = int(np.count_nonzero((a < xs) & (xs < b))) + 1 + len(ss)
        nz = int(np.count_nonzero((c < zs) & (zs < d))) + 1
        worst = max(worst, 36 * nx * nz)
    return worst


def _contact_patches(opening, partitions, field_record, degree):
    """Assign the moving s=0 correction by end-face footprint in world X,Z."""
    from atlas_tectonics.integration.geometry.wall_measures import _clip2

    lease = getattr(partitions, 'lease', None)
    if lease is not None:
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        from .contact_field import _axes
        from .contact_layer import _q

        base, far, length = (float(_q(v)) for v in field_record['opening'])
        x, _, z = _axes(base, far, length/2, degree)
        raw, kept, scratch, clip_bytes = lease.count, 0, 0, 0
    boxes = _outside_boxes(opening)
    for face, pieces in partitions.items():
        for ring, inner, outer, cosine in pieces:
            if lease is not None:
                # The raw ring stays live while four half-plane clips
                # form a section. Only one such workset at a time.
                need = 65536 + 16384*len(ring)
                if need > clip_bytes:
                    clip_bytes = need
                    lease.resize(raw + kept + clip_bytes)
            for a, b, c, d in boxes:
                cut = ring
                for line in ((1, 0, -a), (-1, 0, b), (0, 1, -c), (0, -1, d)):
                    cut = _clip2(cut, line)
                    if not cut:
                        break
                if cut:
                    section = (cut, inner, outer, cosine)
                    if lease is not None:
                        # Include the callback, both patch dicts, time grouping and result slot.
                        kept += 4096 + 2*_width(section)
                        # _section_moment holds all Z cuts and Gauss nodes, then
                        # works one Z slab at a time in the field workspace.
                        nx = len(x.edges)
                        levels = len(z.edges) + 4*nx + len(cut)*(nx+5)
                        scratch = max(scratch, levels*(256+64*(degree+2)))
                        lease.resize(raw + kept + clip_bytes)
                    yield dict(kind='contact', target=face, window=(0., 1.), x_m=(float(a), float(b)),
                               z_m=(float(c), float(d)), section=lambda f, piece=section: piece)
    if lease is not None:
        # _pass gathers the s derivative once per time node.
        if kept:
            scratch += 8*len(x.x)*len(z.x)*(degree+3)
        partitions.cut_bytes = kept + scratch


def from_stage(row, source_flow_stage, contrast_k, budget, cancel, *,
               graph, exchanges, supports):
    """Private trial for birth or, from its saved opening, for interval two.

    Build supplies end faces as it computes the isolated crossing. The issued
    trench rays already carry the previous turn.
    """
    from .contact_interior import Interior

    age = row['layer']['age']
    if age not in (0, 1):
        raise Refused('the field supports only birth and the following interval')
    if age:
        from .contact_basal_entry import restore_birth_entry
        from .contact_history import restore_wall_restart

        history = restore_wall_restart(row)
        if history is None:
            raise Refused('the saved opening predates wall restart history')
    interior = Interior(source_flow_stage)
    patches = trench_sinks(row, graph, exchanges, supports, budget, cancel)
    if not age:
        trial = BirthTrial(interior, patches, None, contrast_k, None, cancel,
                           plates=row['plates'], budget=budget)
    else:
        entry = restore_birth_entry(row.get('birth_entry'), history.prior_interiors[0], history.turns, cancel)
        trial = LaterTrial(interior, patches, None, contrast_k, None, cancel,
                           plates=row['plates'], budget=budget, prior_profile=row['profile'],
                           birth_entry=entry, **history.later_trial_kwargs())
    trial.end_faces = {}
    return trial


class BirthTrial:
    """Private first-interval field input for contact_build.build, one per opening.

    The stage factory supplies sink cuts and build supplies the contact partition. Each patch names its receiving
    face or directed sink triple in target. Keep separate cuts even when the
    same face recurs. targets(sheet, tiles, streams) supplies scaled isolated
    end shares in J and absolute bounds in K. When ``budget`` (or a budget-backed
    ``lease``) is supplied, transient callback scratch and solver workspace are
    reserved for the solve lifetime and released on exit/refusal, while the
    returned ``solved.profile`` is retained on ``budget`` until released.
    plates are the left and right plate's ids. carried tells which errors in
    streams.charge_j are certain.
    outside.error_j retains the per-face estimates for tails and Y ends.
    They do not cover the split source timing or certify deformation.
    """

    fresh = prior_limits = limits = before = None
    single_opening = False
    end_faces = wall_session = None
    prior_stock = stock_history = origin_err = None

    def __init__(self, interior, patches, targets, contrast_k, lease, cancel, *, plates, incoming=None, budget=None):
        self.interior, self.patches, self.targets = interior, tuple(patches), targets
        self.incoming, self.plates = incoming, plates
        self.contrast_k, self.lease, self.cancel = contrast_k, lease, cancel
        budgets = getattr(lease, 'budgets', ())
        self.budget = budget if budget is not None else (budgets[0] if budgets else None)

    def solve(self, layer, top, on, contact, graph, index, home, faces, cuts, *,
              group=None, opening=None, births=None, names=None, stock_outlet_k=None, budget=None):
        from . import contact_outer
        from .contact_interior import BirthSheet

        sheet = BirthSheet(self.interior, layer, self.cancel, incoming=self.incoming)
        collar = {r['cell_id']: r['index'] for r in graph['cells'] if r['kind'] == 'collar'}
        turn = float(on)
        near, outside_patches = birth_walls(faces, collar, self.interior, turn)
        outside = contact_outer.Beyond(layer, self.interior, plates=contact_outer.rigid(layer, top, turn))
        return self._run(layer, top, since=0, turned=lambda f: f*turn, sheet=sheet, near=near,
                         outside_patches=outside_patches, outside=outside, contact=contact,
                         graph=graph, index=index, home=home, faces=faces, cuts=cuts,
                         collar=collar, budget=budget,
                         group=group, opening=opening, births=births, names=names, stock_outlet_k=stock_outlet_k)

    def _run(self, layer, top, *, since, turned, sheet, near, outside_patches, outside,
             contact, graph, index, home, faces, cuts, collar, budget=None,
             prior_profile=None, prior_travel=0., birth_entry=None,
             group=None, opening=None, births=None, names=None, stock_outlet_k=None):
        from contextlib import ExitStack, nullcontext
        import weakref
        from atlas_shared.execution.budgets import _ResizableLease
        from . import contact_field, contact_outer, contact_streams
        from .contact_rock import CarriedRock

        active_budget = self.budget if self.budget is not None else budget
        degree = contact_field.DEGREE if prior_profile is None else prior_profile['degree']
        field_record = sheet.field_record(layer)
        self.tiles = FixedTiles(faces, collar, self.cancel)
        with ExitStack() as stack:
            field_lease = self.lease
            owned_field_lease = False
            profile_lease = None
            handed_off = False
            if active_budget is not None:
                max_pts = _max_tile_points(self.tiles, field_record, degree)
                one_prof = contact_field.profile_upper_bytes(field_record, degree)
                total_above = contact_field.collar_scratch_bytes(
                    field_record, degree=degree, max_tile_points=max_pts, has_prior=prior_profile is not None,
                    has_carried_rock=True,
                )
                profile_lease = _ResizableLease(active_budget, category='s8-collar-retained-profile')
                profile_lease.__enter__()
                stack.callback(lambda: None if handed_off else profile_lease.__exit__(None, None, None))
                profile_lease.resize(one_prof)
                stack.enter_context(active_budget.reserve(
                    total_above - one_prof, category='s8-collar-callback-scratch',
                ))
                if field_lease is None:
                    owned_field_lease = True
                    field_lease = stack.enter_context(_ResizableLease(active_budget, category='s8-collar-field'))
            if prior_profile is not None and field_lease is not None:
                field_lease.resize(contact_field.WORKSPACE)
            # Decode only under the field and prior-profile reservations. Live trials already own arrays.
            if prior_profile is not None and isinstance(prior_profile['change'], dict):
                from . import contact_profile
                prior_profile = contact_profile.decode(prior_profile)
            course = (contact_outer.changed(prior_profile['outer'], since, top, self.cancel)
                      if prior_profile is not None else None)
            rock = None
            keep_course = False
            try:
                self.outside = outside
                if hasattr(outside, '_jump_cache'):
                    outside._jump_cache = self.jump_cache
                self.near, self.outside_patches = near, outside_patches
                wall, crossing, sink = {}, {}, {}
                self.streams = contact_streams.extract(graph, index, home, faces, cuts, collar, self.contrast_k)
                # The route scorer needs the mixed birth baseline separately from the signed anomaly in m.
                self.birth_temperature_k = births
                self.stock_outlet_k = stock_outlet_k
                if (self.incoming is None and stock_outlet_k is not None
                        and (not since or (since == 1 and birth_entry is not None))):
                    from .contact_basal_entry import BasalEntry
                    from .contact_entrant import TrenchEntry
                    if self.fresh is not None or self.prior_limits is not None:
                        from .contact_mixing import stock_limits
                        self.limits = stock_limits(
                            self.streams, index, stock_outlet_k, self.interior.power,
                            fresh=self.fresh, prior=self.prior_limits, origin_err=self.origin_err)
                    # The trial uses mixed birth temperatures and zero anomaly. The
                    # signed return is only known after book(), not a feedback bound.
                    trench = TrenchEntry(layer, top, turned, self.cancel, course=course)
                    if since:
                        # Targets still sample this course after rock.book(). Drop the
                        # transient inlet before ExitStack releases the field memory.
                        keep_course = course is not None
                        stack.callback(setattr, sheet, 'incoming', None)
                        stack.callback(setattr, trench, 'course', None)
                    sheet.incoming = BasalEntry(self.interior, self.streams, stock_outlet_k, self.streams.m,
                                                trench, birth=birth_entry)
                self.rock = rock = CarriedRock(sheet, self.outside, self.streams, faces,
                                               {p: i for i, p in enumerate(self.plates)}, top, turned, self.cancel,
                                               course=course, prior_travel=prior_travel)

                def watch(step):
                    self.tiles(step)
                    rock(step)

                patches = [*near, *self.patches]
                if self.end_faces is not None:
                    patches.extend(_contact_patches(layer['opening'], self.end_faces, field_record, degree))
                    self.end_faces.clear()
                    if self.end_faces.lease is not None:
                        self.end_faces.lease.resize(self.end_faces.cut_bytes)
                if field_lease is not None:
                    field_lease.resize(contact_field.WORKSPACE)             # before anything optional
                early = None
                if since == 1 and self.wall_session is not None and self.jump_cache is not None:
                    # The cache's owner can stop these walls when required work runs short. At birth they are too short to gain.
                    from .contact_wall_bound import _wall_moves
                    early = _wall_moves(outside), list(dict.fromkeys(p['wall'] for p in near))
                with (nullcontext({}) if self.wall_session is None or not hasattr(self.interior, 'to_saved')
                      else self.wall_session.field_helpers(sheet, contact_field.WORKSPACE, early)) as faster:
                    if faster.get('ahead'):
                        faster['asks'] = self.tiles.asks
                    solved = contact_field.solve(
                        field_record, prior=prior_profile, since=since, top_m=top, turned=turned,
                        inner=sheet, rock=self.interior.rock, patches=[dict(p, key=i) for i, p in enumerate(patches)],
                        watch=watch, lease=field_lease, cancel=self.cancel, course=course, degree=degree, **faster)
                self.carried = rock.book(self.before)
                self.opening, self.collar = opening, collar
                basal = self._book_streams(index, group, opening)
            finally:
                course = None
                if rock is not None:
                    rock.course = None
            skip_prefetch = False
            if profile_lease is not None:
                retained = contact_field.profile_bytes(solved.profile)
                if self.end_faces is not None:
                    from atlas_tectonics.integration.coupling.regional_inventory import _width
                    retained += _width(solved.patches)
                skip_prefetch = owned_field_lease and not keep_course and retained > profile_lease.count
                if not skip_prefetch:
                    profile_lease.resize(retained)
            wall_session = getattr(self, 'wall_session', None)
            if wall_session is not None and not skip_prefetch:
                from .contact_wall_bound import _wall_moves

                wall_session.prefetch(
                    _wall_moves(outside),
                    list(dict.fromkeys(p['wall'] for p in near)),
                )
            for patch in outside_patches:
                if wall_session is not None:
                    wall_session.poll(refill=False)
                else:
                    _cancel(self.cancel)
                key = patch['target']
                wall[key] = wall.get(key, Q(0))+Q(outside(patch))
            if profile_lease is not None:
                if skip_prefetch:
                    field_lease.resize(0)
                    profile_lease.resize(retained)
                weakref.finalize(solved.profile['change'], profile_lease.__exit__, None, None, None)
                handed_off = True
            if owned_field_lease and not keep_course and not skip_prefetch:
                field_lease.resize(0)
            self.solved = solved
            # Convert to first-owner out once, before adding windows. A positive
            # sink correction already means more heat removed from the donor.
            across = dict(contact.faces)
            for i, patch in enumerate(patches):
                key = patch['target']
                if i < len(near):
                    dest, sign = wall, 1
                elif patch['kind'] == 'contact':
                    dest, sign = crossing, across[key]
                elif patch['kind'] == 'sink':
                    dest, sign = sink, 1
                else:
                    raise Refused('unsupported collar field patch')
                dest[key] = dest.get(key, Q(0))+sign*Q(self.solved.patches[i])
            for key in wall:
                if faces[key][1][0][0] not in collar:
                    wall[key] = -wall[key]
            targets = self.targets
            if targets is None and (not since or sheet.incoming is not None):
                from .contact_targets import collar_targets
                targets = collar_targets(layer, graph, faces, births=births or {}, start=group['h_by_cell'],
                                         names=names, moves=outside.total_moves)
            end, limits = targets(sheet, self.tiles, self.streams)
        self.booked = dict(W=wall, dX=crossing, dS=sink, m=self.streams.m,
                           stream_gap_j=sum(self.streams.charge_j.values(), Q(0)),
                           I={k: v[0] for k, v in self.tiles.by_face.items()},
                           dI={k: v[1] for k, v in self.tiles.by_face.items()},
                           inner_j=end, share_bounds_k=limits)
        if basal is not None:
            self.booked['basal'] = basal
        return self.booked

    def _book_streams(self, index, group, opening):
        """Finish the port book while the course is live and before evaluating walls."""
        from . import contact_mixing, contact_motion, contact_streams
        from .contact_layer import _q

        basal = None
        moves = self.carried.m
        if self.streams.basal:
            if group is None:
                raise Refused('basal returns need the opening contact group')
            # Only the opening owns this field. Other layers book zero with unknown omission.
            inlets = {key: Q(0) for node in self.streams.basal
                      for key in index[3].get(node, ()) if key[2] == node}
            incoming = dict.fromkeys(group['layers'], inlets)
            incoming[opening] = moves
            errors = {key: self.carried.error_j[key] for key in inlets if self.carried.bound[key]}
            basal = contact_streams.aggregate_basal(
                self.streams, index, group, incoming, incoming_error_j={opening: errors})
            moves = moves | basal.outlet_j
        charges = self.streams.charge_j | self.carried.error_j
        self.streams = self.streams._replace(m=moves, charge_j=charges)
        fresh, self.fresh = self.fresh, None
        if self.limits is None:
            return basal
        plates = tuple(_q(self.outside.record[key]) for key in ('T_L', 'T_R'))
        if self.single_opening:
            self.stream_terms = contact_motion.stream(self, before=self.before, stock_k=self.limits.stock_k)
        if self.single_opening and (fresh is not None or self.prior_stock is not None):
            own = {node: plates[self.limits.sides[node]] for node in self.streams.basal}
            if fresh is not None:
                seeds = fresh[0]
                history = ({node: (seeds[node]-t,)*2 for node, t in own.items() if index[2][node]},)
            else:
                history = self.prior_stock
            found = contact_mixing.supplied(self, index, self.stream_terms, own, *history)
            saved = found.swing_k
            if self.origin_err is not None:
                # Unknown swings stay absent so they still take the fallback.
                saved = {node: contact_mixing.retained_hull(pair, self.origin_err, node, own[node])
                         for node, pair in saved.items()}
            self.stock_history = saved, found.returned
            self.stream_terms.update(found.terms)
            for key, causes in found.terms.items():
                if all(term.bound and term.interval_j is not None for term in causes.values()):
                    charges[key] = sum(term.interval_j for term in causes.values())
            if self.limits.outlets.keys() <= found.swing_k.keys():
                self.outside.entry_k = float(max((abs(v) for node in self.limits.outlets
                                                  for v in found.swing_k[node]), default=0))
                return basal
        self.outside.entry_k = float(self.limits.entry_k(*plates))
        return basal


class LaterTrial(BirthTrial):
    """Private age >= 1 continuation field input sharing BirthTrial's solve and booked contract.

    ``turns`` holds cumulative contact angles up to the start of this interval (length
    ``since + 1``); ``solve(..., on, ...)`` appends ``turns[-1] + float(on)``.
    ``prior_travel`` is the required sum of prior ``|top_m|`` (m). ``course`` is computed
    inside ``_run`` after ``field_lease`` reservation. For interval two pass the
    birth trial's rock.sheet.incoming as birth_entry to use both stock histories
    through target evaluation. Longer histories require an explicit incoming
    and lack per-interval travel for bounded far walls.
    Inactive component; ``BirthTrial`` stays unchanged for age == 0.
    """

    jump_cache = None

    def __init__(self, interior, patches, targets, contrast_k, lease, cancel, *,
                 plates, prior_interiors, prior_profile, turns, prior_travel,
                 incoming=None, budget=None, birth_entry=None, prior_limits=None, prior_stock=None, before=None):
        self.prior_stock = prior_stock
        self.prior_limits, self.before = prior_limits, before
        self.birth_entry = birth_entry
        super().__init__(interior, patches, targets, contrast_k, lease, cancel,
                         plates=plates, incoming=incoming, budget=budget)
        self.prior_interiors = tuple(prior_interiors)
        self.prior_profile = prior_profile
        self.turns = tuple(float(t) for t in turns)
        self.prior_travel = float(prior_travel)

    def solve(self, layer, top, on, contact, graph, index, home, faces, cuts, *,
              group=None, opening=None, births=None, names=None, stock_outlet_k=None, budget=None):
        from .contact_interior import CarriedSheet
        from .contact_later_far_walls import LaterBeyond
        from .contact_outer import rigid

        since = int(layer['age'])
        sheet = CarriedSheet(self.interior, self.prior_interiors, layer, self.cancel, incoming=self.incoming)
        turns_full = (*self.turns, self.turns[-1]+float(on)) if self.turns else ()
        # Only at interval two is prior_travel the travel of a single stage.
        plates = None
        if since == 1 and len(self.turns) == 2:
            plates = (rigid(layer, self.prior_travel, self.turns[1]-self.turns[0]),
                      rigid(layer, top, on))
        outside = LaterBeyond(layer, self.interior, self.prior_interiors, turns=turns_full, plates=plates,
                              jump_cache=self.jump_cache)
        turn_start, turn_end = turns_full[-2], turns_full[-1]
        collar = {r['cell_id']: r['index'] for r in graph['cells'] if r['kind'] == 'collar'}
        near, outside_patches = continuation_walls(faces, collar, self.interior, turn_start, turn_end)
        return self._run(layer, top, since=since, turned=lambda f: turn_start+f*(turn_end-turn_start),
                         sheet=sheet, near=near, outside_patches=outside_patches, outside=outside,
                         prior_profile=self.prior_profile, prior_travel=self.prior_travel, birth_entry=self.birth_entry,
                         contact=contact, graph=graph, index=index, home=home, faces=faces,
                         cuts=cuts, collar=collar, budget=budget,
                         group=group, opening=opening, births=births, names=names, stock_outlet_k=stock_outlet_k)
