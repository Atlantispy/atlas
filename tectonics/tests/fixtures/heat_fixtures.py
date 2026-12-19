"""Manufactured sheared grids and the compact heat fixture built on them."""
from fractions import Fraction as Q
import hashlib

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.codecs import mesh_tables
from atlas_tectonics.integration.heat import mimetic_heat as MH


def sheared_grid(n=2, shear=Q(1, 4), *, indexed=False):
    """Valid MimeticGeometry record with non-dyadic rationals."""
    h = Q(1, n)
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
                    area = h*h
                    normal = ((area, -shear*area, Q(0)), (Q(0), area, Q(0)), (Q(0), Q(0), area))[axis]
                    centre = point(tuple((i if j == axis else i+Q(1, 2))*h for j, i in enumerate(fi)))
                    faces[fid] = dict(face_id=fid, centroid_m=list(map(MH._enc, centre)),
                                      area_vector_m2=list(map(MH._enc, normal)))
                    if indexed:
                        vertices = []
                        for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                            v = list(fi)
                            v[(axis+1) % 3] += a
                            v[(axis+2) % 3] += b
                            vertices.append(list(map(MH._enc, point([i*h for i in v]))))
                        faces[fid].update(vertices_m=vertices, owners=[])
                if indexed:
                    faces[fid]['owners'].append(cid)
                linked.append([fid, -1 if end == 0 else 1])
        centre = point(tuple((i+Q(1, 2))*h for i in index))
        cells.append(dict(cell_id=cid, volume_m3=MH._enc(h**3), centroid_m=list(map(MH._enc, centre)), faces=linked))
        if indexed:
            cells[-1].update(kind='collar', index=list(index), physical_cell_id=cid,
                             physical_support={'voxel_id': cid})
    return dict(schema='test.mimetic-metric.v1', cells=cells, faces=list(faces.values()))


def heat_fixture(n, shear):
    budget = WorkBudget(1 << 30)
    grid = sheared_grid(n, shear, indexed=True)
    grid['support_tables'] = {}
    meta, arrays = mesh_tables.pack_mesh(grid, support_writer=None, budget=budget)
    view = mesh_tables.CompactMesh(meta, arrays, support_reader=None,
                                   expected_geometry_id=meta['geometry_id'], budget=budget)
    geometry = MH.MimeticGeometry.from_compact(view, budget=budget)
    capacity = [float(MH._q(c['volume_m3'])) for c in grid['cells']]
    walls = {f['face_id']: ('temperature', 300.+float(MH._q(f['centroid_m'][1])))
             for f in grid['faces'] if shear and len(f['owners']) == 1}
    return grid, geometry, capacity, walls, budget
