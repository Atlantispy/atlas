"""A group of moving contacts in interval 1's start state (#138)."""
from contextlib import ExitStack
from fractions import Fraction as Q
import hashlib
import json
from types import SimpleNamespace
import unittest

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_shared.execution.world_spec import RULES, validate_world_spec
from atlas_tectonics._private.codecs import mesh_tables
from atlas_tectonics._private.integration import fresh_interval_driver as DRIVER
from atlas_tectonics._private.integration.coupling import s8_layer
from atlas_tectonics._private.integration.heat import (
    contact_build, contact_history, contact_mesh, initial_spatial_owner as SPATIAL, runtime_radial_fixture as RF)
from atlas_tectonics._private.integration.heat.contact_layer import DURATION, REACH
from atlas_tectonics._private.integration.runtime_initial_metrics import initial_metrics
from atlas_tectonics.integration.coupling.spatial_owner import PreparedSpatialOwner
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from atlas_tectonics.integration.resources import canonical_json

if __package__:
    from . import test_contact_build as cb
else:
    import test_contact_build as cb

KEY = contact_history.KEY
saved = lambda record: json.loads(canonical_json(record))


class EarthWorld(unittest.TestCase):
    """The producer's own preparation of the E1-D2 world, up to the owner that holds the start state."""

    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        cls.budget = WorkBudget(4 << 30)
        world = validate_world_spec(dict(
            kind='seeded-planetary-partition', radius_m=6371000., seed=42, plate_count=3, collar_cells=[2, 2, 2],
            boundary_classification_rule=RULES[3], depth_range_m=[0., 660000.], lengths_m=[300000.]*3))
        cls.case = stack.enter_context(RF.differential_fixture_for_world(
            world, budget=cls.budget, preset=RF.E1_D2_PRESET, capture_birth=True, **DRIVER.FIXTURE))
        _, cls.partition = SPATIAL.initial_partition(cls.case, **DRIVER.INITIAL_PARTITION)
        cls.policy = dict(dict(initial_relative_error=Q(1, 10), max_relative_material_error=Q(1), max_relative_rebase=Q(1)),
                          **cls.case['measure_policy_widths'])
        cls.bounds, cls.mesh = initial_metrics(cls.case, cls.partition, measure_policy=cls.policy, **dict(
            DRIVER.INITIAL_METRICS, **cls.case['initial_metrics']))

    def owner(self, **request):
        return SPATIAL.initial_spatial_owner(self.case, self.partition, self.bounds, self.mesh,
                                             measure_policy=self.policy, **request)

    def test_a_moving_birth_reaches_the_start_state_and_survives_a_save(self):
        with self.owner(s8_footprints='moving') as owner:
            definition, state = owner.descriptor(), owner.initial_state
            record, arrays, identity = saved(state.record()), state.arrays(), state.state_id
            owner_id = definition.pop('owner_id')
            record.pop('state_id', None)
            with PreparedSpatialOwner.from_saved(self.case['funding'], self.case['collar'], saved(definition),
                                                 budget=self.budget) as again:
                state = again.restore(record, arrays)
                self.assertEqual((again.owner_id, state.state_id), (owner_id, identity))
                history = saved(state.record())[KEY]
        # The boundary between the two plates at 1573 K has no layer. The other two share plate 0.
        self.assertEqual(history['retired'], {})
        (group_id, group), = history['active'].items()
        self.assertEqual((group['group_id'], group['members'], group['age'], group['h_by_cell']),
                         (group_id, ['boundary-m00', 'boundary-m03'], 0, {}))
        self.assertNotIn(group_id, group['members'])
        self.assertEqual(group['equal_joins'], [['plate-000002', 'plate-000001']])
        self.assertEqual(_q(group['birth_time_s']), 0)
        ridge, trench = (group['layers'][name] for name in group['members'])
        kelvin = lambda row: [None if row['layer'][k] is None else _q(row['layer'][k])
                              for k in ('T_L', 'T_R', 'T_low', 'T_high', 'T_new')]
        self.assertEqual((ridge['layer']['kind'], ridge['plates'], kelvin(ridge), ridge['layer']['opening']),
                         ('ridge', ['plate-000001', 'plate-000000'], [1573, 1473, 1473, 1573, 1523], None))
        self.assertEqual((trench['layer']['kind'], trench['plates'], kelvin(trench)),
                         ('trench', ['plate-000000', 'plate-000002'], [1473, 1573, 1473, 1573, None]))
        self.assertEqual([_q(v) for v in trench['layer']['opening']], [5853500, 6191000, 300000])
        for row in (ridge, trench):
            self.assertEqual([_q(v) for v in row['layer']['ring']], [5711000, 6371000])
            self.assertEqual((row['axis'], _q(row['turned']), row['shares'], row['layer']['age']), (None, 0, [{}, {}], 0))
        # `contact_mesh` reads the same faces and signs from this mesh once it is packed.
        blobs = {}
        meta, arrays = mesh_tables.pack_mesh(self.mesh.record(), support_writer=blobs.__setitem__, budget=self.budget)
        view = mesh_tables.CompactMesh(meta, arrays, support_reader=lambda key, _: blobs[key],
                                       expected_geometry_id=meta['geometry_id'], budget=self.budget)
        home, faces, _ = contact_mesh.read(view, {p for row in (ridge, trench) for p in row['plates']})
        self.assertEqual(group['contacts'], [pair for row in (ridge, trench) for pair in contact_mesh.contact(
            home, faces, *row['plates'], (0, 0, 1)).faces])
        # Each ray is a corner of the boundary off the poles, on the side of the axis where the contact lies.
        network = self.case['source'][0].network
        corners = {tuple(Q(float(v)) for v in at) for at in network.vertex_direction}
        for row in (ridge, trench):
            ray = tuple(map(_q, row['birth_ray']))
            self.assertIn(ray, corners)
            away = contact_mesh.contact(home, faces, *row['plates'], (0, 0, 1)).away
            flat = np.array(ray[:2], float)
            np.testing.assert_allclose(flat/np.linalg.norm(flat), away[:2], rtol=0, atol=1e-9)
        self.assertEqual({(p, j): _q(k) for p, j, k in history['sources']}, contact_history.source_table(self.case))

    def test_without_the_request_there_is_no_layer(self):
        with self.owner() as owner:
            self.assertNotIn(KEY, owner.descriptor())
            self.assertNotIn(KEY, owner.initial_state.record())


def start(home, faces, kelvin, contacts):
    """What the owner hands to `birth` for plates of one temperature each, saved and read back."""
    allocated = {cell: dict(source_key=(plate, 0)) for cell, plate in home.items()}
    cells = [dict(logical_cell_id=cell, plate_id=plate, faces=[[f, s] for f, (_, own) in faces.items() for c, s in own if c == cell])
             for cell, plate in sorted(home.items(), key=lambda item: item[0] != 'R1n')]     # `world` lists it first
    # A cell without rock has no temperature, and a collar cell no plate.
    cells += [dict(cells[0], logical_cell_id='empty', faces=[['bare', 1]]), dict(logical_cell_id='collar', faces=[['box', 1]])]
    table = {(plate, 0): Q(k) for plate, k in kelvin.items() if k is not None}
    return saved(contact_history.birth(table, contacts, allocated, 0., cells))


def contact(kind, left='L', right='R', *, name=None, new_k=None, opening=None):
    return contact_history.MovingContact(SimpleNamespace(
        boundary_id=name or kind, kind=kind, left_plate_id=left, right_plate_id=right,
        subducting_side='left' if kind == 'trench' else None), cb.RING, opening, new_k)


class FirstInterval(unittest.TestCase):
    def test_a_ridge_is_built_and_joins_the_transport_plan(self):
        world = cb.Produce()
        world.setUp()
        view = world.inputs['mesh']._compact
        home, faces, _ = contact_build.read(view, {'L', 'R'})
        history = start(home, faces, dict(L=0, R=100), [contact('ridge', new_k=50)])
        (key, group), = history['active'].items()
        proved, refused = world.produce(history['active'])
        self.assertEqual(refused, {})
        origins = world.origins                         # `produce` replaces it
        by_hand = world.produce({'g': cb.group('ridge')})[0]['g']
        self.assertEqual(proved[key]['post_record']['layers'], by_hand['post_record']['layers'])
        self.assertEqual(proved[key]['group_fields'], by_hand['group_fields'])
        plan = s8_layer.prepare_transport_disposition(
            history, world.graph, finite_exchanges=world.exchanges, transfer_index=world.inputs['transfer_index'],
            proved_transfers_by_pair=proved, origin_state=origins)
        self.assertEqual((plan.active_pairs, plan.retired_pairs), ((key,), ()))
        self.assertEqual(plan.post_transport_state['active'][key]['age'], 1)

    def test_a_trench_with_the_collar_and_a_ridge_on_its_plate_are_one_group(self):
        # L sinks under R in the lower slices and spreads from B in the upper ones.
        graph, exchanges, home, faces = cb.world('trench')
        graph['cells'].append(dict(cell_id='box', kind='collar', end_volume_m3=_enc(Q(10)**15)))
        graph['transfers'].append(dict(face_id='in', donor='L0n', receiver='box', volume_m3=_enc(Q(10)**12)))
        graph['selected_finite_inventory_volumes'] += cb.world('ridge')[0]['selected_finite_inventory_volumes'][:2]
        exchanges += [row for row in cb.world('ridge')[1] if row['physical_cell_id'][1:] in ('3n', '4n', '5n')]
        home |= {cell: 'B' for cell in home if cell[0] == 'R' and cell[1] in '345'}
        opening = 5900000, 6000000, 100000
        history = start(home, faces, dict(L=0, R=100, B=100), [
            contact('trench', opening=opening), contact('ridge', right='B', new_k=50), contact('transform', 'R', 'B')])
        self.assertEqual(history['retired'], {})
        group, = history['active'].values()
        self.assertEqual(group['members'], ['ridge', 'trench'])
        self.assertEqual(sorted(group['contacts']), sorted(
            pair for right in 'BR' for pair in contact_mesh.contact(home, faces, 'L', right, (0, 0, 1)).faces))
        walls = dict(m={('in', 'L0n', 'box'): Q(10)**20}, I={}, inner_j={'box': Q(10)**20})
        after = cb.build(group, graph, exchanges, home, faces, None, walls, **cb.ROCK)
        by_hand = cb.group('trench')
        by_hand['layers']['trench']['layer']['opening'] = [_enc(Q(v)) for v in opening]
        by_hand['layers']['ridge'] = dict(cb.group('ridge')['layers']['ridge'], plates=['L', 'B'])
        self.assertEqual(after['post_record']['layers'],
                         cb.build(by_hand, graph, exchanges, home, faces, None, walls, **cb.ROCK)['post_record']['layers'])

    def test_plates_apart_make_groups_apart_and_a_contact_without_a_layer_says_why(self):
        _, _, home, faces = cb.world('trench')
        home = {cell: plate+('' if cell[1] in '012' else '2') for cell, plate in home.items()}
        pairs = [contact('trench'), contact('trench', 'L2', 'R2', name='other')]
        apart = start(home, faces, dict(L=0, R=100, L2=0, R2=100), pairs)
        self.assertEqual(sorted(row['members'] for row in apart['active'].values()), [['other'], ['trench']])
        self.assertEqual(sorted(len(row['contacts']) for row in apart['active'].values()), [3, 3])
        # Contacts that others join together are one group, in whatever order they come.
        joined = start(home, faces, dict(L=0, R=100, L2=0, R2=100), [
            contact('trench'), contact('ridge', 'R', 'R2', name='a', new_k=50), contact('ridge', 'L', 'L2', name='z', new_k=50)])
        self.assertEqual([row['members'] for row in joined['active'].values()], [['a', 'trench', 'z']])
        # Plate L2 has more than one temperature, and the plates of the last contact slide.
        mixed = start(home, faces, dict(L=0, R=100, L2=None, R2=0),
                      [*pairs, contact('transform', 'R', 'R2')])
        self.assertEqual([row['members'] for row in mixed['active'].values()], [['trench']])
        self.assertEqual({k: (row['status'], row['reason'], row['provenance']['plates']) for k, row in mixed['retired'].items()}, {
            'other': ('UNRESOLVED', 'uncertified birth', ['L2', 'R2']),
            'transform': ('UNRESOLVED', 'plates that slide along a transform have no moving layer', ['R', 'R2'])})
        # Equally warm plates need a layer only where the new rock is of another temperature.
        for new_k, there in ((0, False), (50, True)):
            alike = start(home, faces, dict(L=0, R=0, L2=0, R2=0), [contact('ridge', new_k=new_k), contact('trench', 'L2', 'R2')])
            self.assertEqual([row['members'] for row in alike['active'].values()] if there else alike, [['ridge']] if there else None)


class Stationary(unittest.TestCase):
    def test_a_stationary_birth_keeps_its_bytes(self):
        side = lambda name: [(name+'0', REACH/2, 'f'+name, 1), (name+'1', REACH, None, 1)]
        foot = SimpleNamespace(pair_id='p', row_l='l', row_r='r', cells_L=side('L'), cells_R=side('R'), area_m2=Q(7),
                               length_m=Q(3), offset_m=Q(1, 3), cadence_s=DURATION, contact=('face', 1))
        bare = SimpleNamespace(**dict(vars(foot), pair_id='q', contact=()))
        allocated = {name+i: dict(source_key=(name, 0)) for name in 'LR' for i in '01'}
        history = contact_history.birth({('L', 0): Q(1473), ('R', 0): Q(1573)}, (foot, bare), allocated, 5.)
        self.assertEqual(hashlib.sha256(canonical_json(history)).hexdigest(), '1d3fa91aec9c5cc64407ca512456732dd0c94455ffc85577a2f73a914c8960f7')


if __name__ == '__main__':
    unittest.main()
