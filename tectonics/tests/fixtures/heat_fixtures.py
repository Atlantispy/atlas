"""Manufactured sheared grids and compact heat fixtures with shared accuracy scoring."""
from fractions import Fraction as Q
from itertools import accumulate, pairwise
import hashlib
import math

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.codecs import mesh_tables
from atlas_tectonics.integration.heat import mimetic_heat as MH
from atlas_tectonics.integration.coupling.regional_inventory import _q


def sheared_grid(n=2, shear=Q(1, 4), *, indexed=False, size=1):
    """Valid MimeticGeometry record with non-dyadic rationals. ``size``: the whole width, or one width per row."""
    widths = [Q(size, n)]*n if isinstance(size, int) else list(map(Q, size))
    ticks = list(accumulate(widths, initial=Q(0)))
    faces, cells = {}, []
    point = lambda x: (x[0]+shear*x[1], x[1], x[2])
    def ident(label):
        return hashlib.sha256(label.encode()).hexdigest() if indexed else label

    for index in np.ndindex((n, n, n)):
        cid = ident('cell:'+','.join(map(str, index)))
        linked = []
        for axis in range(3):
            for end in (0, 1):
                fi = tuple(i+end if j == axis else i for j, i in enumerate(index))
                fid = ident(f'face:{axis}:'+','.join(map(str, fi)))
                if fid not in faces:
                    area = math.prod(widths[i] for j, i in enumerate(index) if j != axis)
                    normal = ((area, -shear*area, Q(0)), (Q(0), area, Q(0)), (Q(0), Q(0), area))[axis]
                    centre = point(tuple(ticks[i] if j == axis else ticks[i]+widths[i]/2 for j, i in enumerate(fi)))
                    faces[fid] = dict(face_id=fid, centroid_m=list(map(MH._enc, centre)),
                                      area_vector_m2=list(map(MH._enc, normal)))
                    if indexed:
                        vertices = []
                        for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                            v = list(fi)
                            v[(axis+1) % 3] += a
                            v[(axis+2) % 3] += b
                            vertices.append(list(map(MH._enc, point([ticks[i] for i in v]))))
                        faces[fid].update(vertices_m=vertices, owners=[])
                if indexed:
                    faces[fid]['owners'].append(cid)
                linked.append([fid, -1 if end == 0 else 1])
        centre = point(tuple(ticks[i]+widths[i]/2 for i in index))
        cells.append(dict(cell_id=cid, volume_m3=MH._enc(math.prod(widths[i] for i in index)),
                          centroid_m=list(map(MH._enc, centre)), faces=linked))
        if indexed:
            cells[-1].update(kind='collar', index=list(index), physical_cell_id=cid,
                             physical_support={'voxel_id': cid})
    return dict(schema='test.mimetic-metric.v1', cells=cells, faces=list(faces.values()))


def heat_fixture(n, shear, *, reverse=False, size=1):
    budget = WorkBudget(1 << 30)
    grid = sheared_grid(n, shear, indexed=True, size=size)
    if reverse:         # each inner face is then first met from the cell its normal points into
        grid['cells'].reverse()
        for face in grid['faces']:
            face['owners'].reverse()
    grid['support_tables'] = {}
    meta, arrays = mesh_tables.pack_mesh(grid, support_writer=None, budget=budget)
    view = mesh_tables.CompactMesh(meta, arrays, support_reader=None,
                                   expected_geometry_id=meta['geometry_id'], budget=budget)
    geometry = MH.MimeticGeometry.from_compact(view, budget=budget)
    capacity = [float(MH._q(c['volume_m3'])) for c in grid['cells']]
    walls = {f['face_id']: ('temperature', 300.+float(MH._q(f['centroid_m'][1])))
             for f in grid['faces'] if shear and len(f['owners']) == 1}
    return grid, geometry, capacity, walls, budget


def flags(info):
    if info.get('route') == 'direct_hho_k2':
        return {k: info[k] for k in ('route', 'arm', 'edited_faces', 'moving_misses')}
    counts = info['small_cell_rule']
    return dict(no_fit=counts['faces_no_fit'], partial=counts['faces_blended_by_range'],
                cut=counts['faces_cut_by_guard'], limited=info['limited_nonzero_faces'],
                theta=str(info['stability']['scalar']) if 'scalar' in info['stability'] else None)


def reference(grid, n, shear, horizon):
    """End cell means and integrated outward transfers in first-owner order."""
    h = Q(1, n)
    if shear:
        initial = end = [300+(2*c['index'][1]+1)*h/2 for c in grid['cells']]
        uncertainty = 0.
    else:
        import gmpy2 as gmp

        def rational(x):
            return Q(*map(int, x.as_integer_ratio()))

        with gmp.context(precision=200):
            pi = gmp.const_pi()
            if n in (2, 4):  # Preserve the original rounded ordinates exactly.
                s = gmp.sqrt(.5)
                sine = (0, 1, 0) if n == 2 else (0, s, 1, s, 0)
            else:
                sine = [0, *(gmp.sin(k*pi/n) for k in range(1, n)), 0]
            decay = gmp.exp(-pi*pi*horizon)
            averages = [n*(b-a)/pi for a, b in pairwise(sine)]
            start_x = [rational(300+a) for a in averages]
            end_x = [rational(300+a*decay) for a in averages]
            initial = [start_x[c['index'][0]] for c in grid['cells']]
            end = [end_x[c['index'][0]] for c in grid['cells']]
            transfers = [rational(x*(1-decay)/pi/n**2) for x in sine]
        uncertainty = 1e-12

    areas = (math.hypot(1, shear)/n**2, 1/n**2, 1/n**2)
    if shear:
        transfers = [a*Q(horizon)/n**2 for a in (shear, -1, 0)]
    faces = {}
    for i, cell in enumerate(grid['cells']):
        for slot, (fid, sign) in enumerate(cell['faces']):
            if fid in faces:
                faces[fid]['second'] = i
                continue
            axis = slot//2
            if shear:
                energy = sign*transfers[axis]
            else:
                energy = sign*transfers[cell['index'][0]+slot%2] if axis == 0 else 0
            faces[fid] = dict(first=i, second=None, area=areas[axis], energy=energy)
    return initial, end, faces, uncertainty


def status(error, uncertainty):
    if uncertainty is None:
        return 'unverified'
    return 'within' if error+uncertainty <= .001 else 'outside'


def errors(rows, uncertainty):
    """ID, absolute error, weight. Both manufactured scales are one in SI units."""
    if not rows:
        return 'unexercised'
    worst, peak, _ = max(rows, key=lambda r: r[1])
    rms = math.sqrt(math.fsum(w*e*e for _, e, w in rows)/math.fsum(w for _, _, w in rows))
    return dict(count=len(rows), rms=rms, maximum=peak, worst=worst,
                rms_status=status(rms, uncertainty), max_status=status(peak, uncertainty))


def add_transfers(total, faces, record):
    if record['face_ids'] != list(faces):
        raise ValueError('physical face order changed')
    for fid, (i, j, amount) in zip(record['face_ids'], record['physical_faces'], strict=True):
        if (i, j) != (faces[fid]['first'], faces[fid]['second']):
            raise ValueError('physical face orientation changed')
        total[fid] += _q(amount)


def classes(flags, eligible, *, allow_mixed=False):
    # Counts alone cannot locate mixed flags. The study can still report global errors.
    step = flags[0]
    if step.get('route') == 'direct_hho_k2':
        if all(f.get('arm') == 'passthrough' and not f['edited_faces'] for f in flags):
            return 'direct_hho_k2'
        return 'inward'
    if any(other != step for other in flags[1:]):
        if allow_mixed:
            return 'mixed'
        raise ValueError('face decisions changed between steps')
    counts = (step['no_fit'], step['partial'], eligible-step['no_fit']-step['partial'])
    if sorted(counts) != [0, 0, eligible] or step['cut'] or step['limited']:
        if allow_mixed:
            return 'mixed'
        raise ValueError('mixed or flagged faces need individual labels')
    if allow_mixed and step['theta'] not in (None, '1'):
        return 'guarded'
    return ('unfitted', 'partial', 'full')[counts.index(eligible)]


def rate(cases, coarse, fine, *, flux=False, relative=False):
    regimes = {row['regime'] for row in cases}
    if len(regimes) != 1:
        reason = 'regime change'
    elif cases[0]['regime'] not in ('unfitted', 'full', 'direct_hho_k2'):
        reason = cases[0]['regime']
    elif any(row['uncertainty'] is None for row in cases):
        reason = 'unverified'
    else:
        if flux:
            floor = max(1e-12, *(row.get('flux_uncertainty', row['uncertainty']) for row in cases))
        else:
            floor = max(1e-13, *(max(row['projection'], row['uncertainty']) for row in cases))
        # The floor has units of K, so apply it before dividing by the exact change.
        errors = [row['temperature']['rms'] for row in cases] if relative else (coarse, fine)
        if min(errors) > floor:
            return dict(rate=math.log2(coarse/fine))
        reason = 'zero or noise floor'
    return dict(rate=None, suppressed_reason=reason)


def outside(report):
    return any(report[key][stat] not in ('within', 'diagnostic') for key, stat in (
        ('temperature', 'rms_status'), ('boundary_temperature', 'max_status'),
        ('flux', 'rms_status'), ('boundary_flux', 'max_status')))
