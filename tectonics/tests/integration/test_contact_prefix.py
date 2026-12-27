"""The next accepted interval sees the same scores and supports after a JSON restart."""
from fractions import Fraction as Q
import json
import unittest

import numpy as np

from atlas_tectonics._private.integration.coupling.s8_layer import _plain_json
from atlas_tectonics._private.integration.heat import contact_prefix, contact_remap, contact_score
from atlas_tectonics._private.integration.heat.contact_streams import Port
from atlas_tectonics.integration.resources import canonical_json


def interval(age, plate, face, owners, x):
    wall = 'trench', 'wall', face
    stream = 'trench', 'stream', ('rock', 'collar', plate)
    cell = None, 'cell', plate
    rows = {key: dict(age=age, heat_j=Q(15, 7), scale_j=None,
                      terms=dict.fromkeys(contact_score.CAUSES[key[1]], contact_score.Term(Q(0))))
            for key in (wall, stream, cell)}
    rows[cell].update(heat_j=None, capacity_j_k=Q(2*age, 3), scale_j=Q(10))
    corners = [(x, y, z) for y in (-150, -age) for z in (0, np.float64(0.1))]
    port = Port(Q(1), (), dict(face_id='native'), 1, None, (('b', 1), ('a', -1)))
    supports = contact_remap.supports(rows, {face: (corners, owners)}, {stream[2]: port}, {})
    return rows, supports


class ContactPrefix(unittest.TestCase):
    def test_changed_owners_keep_exact_history_and_unresolved_causes(self):
        x = Q(1) + Q(1, 2**80)
        rows, old = interval(1, 'p', 'w', [('p', -1), ('collar', 1)], x)
        wall, stream, cell = rows
        rows[wall]['terms']['outside'] = contact_score.Term(Q(1, 3000), bound=False)
        rows[cell]['terms']['mesh'] = contact_score.Term(None)
        rows[stream]['terms']['path'] = contact_score.Term(Q(1, 7000))
        judged = contact_score.judge(rows)
        payload = canonical_json(_plain_json(contact_prefix.encode(judged, old)))
        before, restored = contact_prefix.decode(json.loads(payload))
        self.assertEqual((before, restored), (judged, old))

        current, support = interval(2, 'r', 'new', [('collar', 1), ('r', -1)], x)
        names = {'p': 'r', 'collar': 'collar'}
        match = contact_remap.remap(current, before, restored, support, names)
        new_wall, new_stream, new_cell = current
        self.assertEqual((match.lost, match.missing, match.sign[new_wall]), (set(), set(), -1))
        done = contact_score.judge(current, match.before)
        self.assertEqual(done[new_stream]['terms']['path'].since_birth_j, Q(1, 7000))
        self.assertFalse(done[new_wall]['terms']['outside'].bound)
        self.assertEqual(done[new_cell]['why'], ['nobody bounded mesh since birth'])

        # This distinct span would coincide if a rational coordinate passed through float.
        _, changed = interval(2, 'r', 'new', [('collar', 1), ('r', -1)], Q(1))
        gap = contact_remap.remap(current, before, restored, changed, names)
        self.assertEqual((gap.lost, gap.missing), ({wall}, {new_wall}))
