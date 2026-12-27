"""Conducted heat on the fixed Y=0 faces during a moving contact solve."""
from fractions import Fraction as Q
from itertools import pairwise
import math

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
                return tuple(np.einsum('ij,ijuv->uv', area, field(xx, 0., zz, f)[1][..., 1])
                             for field in (case.inner, step.at))

            total, change = self.by_face.get(face, (Q(0), Q(0)))
            for start, end in _windows(step, x, seams, *angles):
                pair = tile_heat(sign, (0, 1), (0, 1), (start, end), slopes)
                self.windows[face, start, end] = pair
                total += pair[0]
                change += pair[1]
            self.by_face[face] = total, change


def birth_walls(faces, collar, interior, turn):
    """Split the first interval's end faces into field patches and outstanding cuts.

    The only moving edge is the trench. It starts on the fixed Y seam
    and cannot cross it again in this one constant-rate interval.
    """
    from .contact_field import STRIP

    dx, dy, dz = interior.step
    far = interior.middle[0]+dx
    reach = 60000.  # fixed physical Y, leaving clearance in the moving 70 km strip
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


class BirthTrial:
    """Private first-interval field input for contact_build.build, one per opening.

    Caller supplies contact and sink cuts. Each patch names its receiving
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

    def __init__(self, interior, patches, targets, contrast_k, lease, cancel, *, plates, incoming=None, budget=None):
        self.interior, self.patches, self.targets = interior, tuple(patches), targets
        self.incoming, self.plates = incoming, plates
        self.contrast_k, self.lease, self.cancel = contrast_k, lease, cancel
        budgets = getattr(lease, 'budgets', ())
        self.budget = budget if budget is not None else (budgets[0] if budgets else None)

    def solve(self, layer, top, on, contact, graph, index, home, faces, cuts, *, budget=None):
        from contextlib import ExitStack
        import weakref
        from atlas_shared.execution.budgets import _ResizableLease
        from . import contact_field, contact_outer, contact_streams
        from .contact_interior import BirthSheet
        from .contact_rock import CarriedRock

        active_budget = self.budget if self.budget is not None else budget
        sheet = BirthSheet(self.interior, layer, self.cancel, incoming=self.incoming)
        field_record = sheet.field_record(layer)
        collar = {r['cell_id']: r['index'] for r in graph['cells'] if r['kind'] == 'collar'}
        turn = float(on)
        near, outside = birth_walls(faces, collar, self.interior, turn)
        self.tiles = FixedTiles(faces, collar, self.cancel)
        with ExitStack() as stack:
            field_lease = self.lease
            owned_field_lease = False
            profile_lease = None
            handed_off = False
            if active_budget is not None:
                max_pts = _max_tile_points(self.tiles, field_record, contact_field.DEGREE)
                one_prof = contact_field.profile_upper_bytes(field_record, contact_field.DEGREE)
                total_above = contact_field.collar_scratch_bytes(
                    field_record, max_tile_points=max_pts, has_prior=False,
                    has_entrant=self.incoming is not None, has_carried_rock=True,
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
            self.outside = contact_outer.Beyond(layer, self.interior)
            wall, crossing, sink = {}, {}, {}
            for patch in outside:
                key = patch['target']
                wall[key] = wall.get(key, Q(0))+Q(self.outside(patch))
            self.streams = contact_streams.extract(graph, index, home, faces, cuts, collar, self.contrast_k)
            self.rock = CarriedRock(sheet, self.outside, self.streams, faces,
                                    {p: i for i, p in enumerate(self.plates)}, top, lambda f: f*turn, self.cancel)

            def watch(step):
                self.tiles(step)
                self.rock(step)

            patches = [*near, *self.patches]
            solved = contact_field.solve(
                field_record, prior=None, since=0, top_m=top, turned=lambda f: f*turn,
                inner=sheet, rock=self.interior.rock, patches=[dict(p, key=i) for i, p in enumerate(patches)],
                watch=watch, lease=field_lease, cancel=self.cancel)
            if owned_field_lease:
                field_lease.resize(0)
            if profile_lease is not None:
                profile_lease.resize(contact_field.profile_bytes(solved.profile))
                weakref.finalize(solved.profile['change'], profile_lease.__exit__, None, None, None)
                handed_off = True
            self.solved = solved
            self.carried = self.rock.book()
            self.streams = self.streams._replace(
                m=self.streams.m | self.carried.m, charge_j=self.streams.charge_j | self.carried.error_j)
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
            end, limits = self.targets(sheet, self.tiles, self.streams)
        self.booked = dict(W=wall, dX=crossing, dS=sink, m=self.streams.m,
                           stream_gap_j=sum(self.streams.charge_j.values(), Q(0)),
                           I={k: v[0] for k, v in self.tiles.by_face.items()},
                           dI={k: v[1] for k, v in self.tiles.by_face.items()},
                           inner_j=end, share_bounds_k=limits)
        return self.booked
