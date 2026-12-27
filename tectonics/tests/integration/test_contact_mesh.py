from fractions import Fraction as Q
import unittest

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.codecs import mesh_tables
from atlas_tectonics._private.integration.heat import contact_mesh
from atlas_tectonics._private.integration.heat.contact_layer import Refused
from tests.fixtures.heat_fixtures import sheared_grid

AXIS = np.array([0., 0., 1.])


def number(pair):
    return Q(int(pair[0], 16), int(pair[1], 16))


class ContactMesh(unittest.TestCase):
    """Eight sheared cells: the left half is one plate, the right half another, and one right cell has no plate."""

    @classmethod
    def setUpClass(cls):
        cls.grid = grid = sheared_grid(2, Q(1, 4), indexed=True)
        grid['support_tables'] = {}
        middle = sorted({number(c['centroid_m'][0]) for c in grid['cells']})
        cut = (middle[0]+middle[-1])/2
        grid['cells'].append(grid['cells'].pop(0))      # so one contact face has its right cell first
        for i, cell in enumerate(grid['cells']):
            cell['logical_cell_id'] = f'{i+100:064x}'
            cell['kind'] = 'exterior'
            cell['plate_id'] = 'left' if number(cell['centroid_m'][0]) < cut else 'right'
        collar = next(c for c in reversed(grid['cells']) if c['plate_id'] == 'right')
        collar.pop('plate_id')
        collar['kind'] = 'collar'
        cls.collar = collar
        cls.plates = {c['logical_cell_id']: c['plate_id'] for c in grid['cells'] if 'plate_id' in c}
        outer = {f['face_id']: f for f in grid['faces'] if len(f['owners']) == 1}
        left = next(c for c in grid['cells'] if c.get('plate_id') == 'left')
        rims = [f for f, _ in left['faces'] if f in outer]
        cls.cuts = {(left['logical_cell_id'], 'a'*64): rims[0], (left['logical_cell_id'], 'b'*64): None}
        for f, key in zip(rims, ('a', 'b', 'b'), strict=True):
            outer[f]['reservoir_cut'] = dict(cell_id=key*64, axis=0, end=0)
        budget = WorkBudget(1 << 30)
        meta, arrays = mesh_tables.pack_mesh(grid, support_writer=None, budget=budget)
        cls.view = mesh_tables.CompactMesh(meta, arrays, support_reader=None, expected_geometry_id=meta['geometry_id'],
                                           budget=budget)

    def expected(self, plates):
        faces = {}
        for cell in self.grid['cells']:
            for face, sign in cell['faces']:
                faces.setdefault(face, []).append((cell['logical_cell_id'], sign))
        return {face: owners for face, owners in faces.items() if any(self.plates.get(c) in plates for c, _ in owners)}

    def test_the_cells_and_faces_of_the_asked_plates_are_read_with_the_names_the_graph_uses(self):
        corners = {f['face_id']: [[float(number(x)) for x in p] for p in f['vertices_m']] for f in self.grid['faces']}
        for plates in ({'left'}, {'left', 'right'}):
            home, faces, cuts = contact_mesh.read(self.view, plates)
            self.assertEqual(cuts, self.cuts)
            self.assertEqual(home, {k: v for k, v in self.plates.items() if v in plates})
            self.assertEqual({k: owners for k, (_, owners) in faces.items()}, self.expected(plates))
            for face, (points, _) in faces.items():
                self.assertEqual(points.tolist(), corners[face])
            opened, joined, _ = contact_mesh.read(self.view, plates, include_collar=True)
            self.assertEqual(opened, home)
            self.assertEqual(list(joined)[:len(faces)], list(faces))
            self.assertEqual(joined.keys(), faces.keys() | {f for f, _ in self.collar['faces']})
            for f, sign in self.collar['faces']:
                self.assertIn((self.collar['logical_cell_id'], sign), joined[f][1])

    def test_the_contact_points_from_left_to_right_whatever_the_order_of_the_plates(self):
        home, faces, _ = contact_mesh.read(self.view, {'left', 'right'})
        there = contact_mesh.contact(home, faces, 'left', 'right', AXIS)
        back = contact_mesh.contact(home, faces, 'right', 'left', AXIS)
        between = {k for k, owners in self.expected({'left', 'right'}).items()
                   if {self.plates.get(c) for c, _ in owners} == {'left', 'right'}}
        self.assertEqual(len(between), 3)               # the fourth lies beside the cell without a plate
        self.assertEqual({k for k, _ in there.faces}, between)
        self.assertEqual([k for k, _ in there.faces], sorted(between))
        self.assertGreater(there.across[0], .9)
        np.testing.assert_allclose(back.across, -there.across, atol=1e-15)
        self.assertEqual([[k, -s] for k, s in back.faces], there.faces)
        first = {k: self.plates.get(owners[0][0]) for k, owners in self.expected({'left', 'right'}).items()}
        self.assertEqual([s for _, s in there.faces], [1 if first[k] == 'left' else -1 for k in sorted(between)])
        self.assertEqual({s for _, s in there.faces}, {1, -1})
        np.testing.assert_allclose([there.away@AXIS, there.away@there.across, there.away@there.away,
                                    there.across@there.across], [0, 0, 1, 1], atol=1e-15)
        self.assertGreater(np.mean([faces[k][0].mean(0)@there.away for k, _ in there.faces]), 0)
        np.testing.assert_array_equal(back.away, there.away)

    def test_plates_that_do_not_touch_are_refused(self):
        home, faces, _ = contact_mesh.read(self.view, {'left'})
        with self.assertRaises(Refused):
            contact_mesh.contact(home, faces, 'left', 'right', AXIS)
        self.assertEqual(contact_mesh.read(self.view, {'gone'}), ({}, {}, {}))


if __name__ == '__main__':
    unittest.main()
