"""#138. The heat step with closed plate contacts and heat carried by thin contact layers."""
from contextlib import closing
from fractions import Fraction as Q
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from atlas_shared.execution.budgets import WorkBudget, _drop_preserved_workspaces
from atlas_tectonics._private.codecs import compact_contracts
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.codecs.interval_store_set import IntervalStoreSet
from atlas_tectonics._private.integration.heat import checkpoint_consumer, contact_history, contact_layer
from atlas_tectonics._private.integration.heat import finish_issue_owned, native_issuer
from atlas_tectonics._private.integration.heat import forward_kernel as F
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics._private.integration.heat import heat_interval_spec as HIS
from atlas_tectonics._private.integration.heat import native_projection
from atlas_tectonics._private.integration.heat.hho_k2_finish import LayersOutside
from atlas_tectonics.integration.coupling.regional_inventory import _q
from atlas_tectonics.integration.heat.mimetic_heat import MimeticGeometry, _enc
from atlas_tectonics.integration.reuse import ExecutionContext

if __package__ == 'integration':
    from fixtures.heat_fixtures import heat_fixture
    from integration.test_heat_inward_finish import _equations as restored_equations
else:
    from ..fixtures.heat_fixtures import heat_fixture
    from .test_heat_inward_finish import _equations as restored_equations

DT = 2.**-6
ROCK = dict(duration_s=94672800000., conductivity=3.3, heat_capacity=3960000)
CAPACITY = 3.
COLD, HOT = 901., 1199.                 # over 3 J/K: temperatures with no exact binary64 value


class Layers(unittest.TestCase):
    """Eight unit cells. The plates meet at x = 1/2: cells 0-3 on the left, 4-7 on the right."""
    def setUp(self):
        self.use(heat_fixture(2, Q(0)))
        self.addCleanup(FP.configure, workers=FP.configure())
        FP.configure(workers=1)

    def use(self, fixture):
        self.grid, self.geometry, _, _, self.budget = fixture
        self.entry = self.budget.reserved_bytes
        plate = [cell['index'][0] for cell in self.grid['cells']]
        self.left = [i for i, side in enumerate(plate) if side == 0]
        self.owners = dict(zip(self.geometry._face_ids, self.geometry._incidence, strict=True))
        self.inner = {fid for fid, linked in self.owners.items() if len(linked) == 2}
        self.contact = {fid for fid in self.inner if len({plate[i] for i, _ in self.owners[fid]}) == 2}
        self.assertEqual((len(self.inner), len(self.contact)), (12, 4))

    def stocks(self, energy):
        """One energy per cell from a function of its (x, y, z) index."""
        return [energy(*cell['index']) for cell in self.grid['cells']]

    def step(self, old, layers=None, walls=None, **options):
        with F.advance(self.geometry, old, [CAPACITY]*8, DT, [0.]*8, walls or {}, conductivity=1.,
                       absolute_residual_target=HIS.TARGET, budget=self.budget, _layers=layers, **options) as owner:
            result, info = owner.value
            return result.record(), info

    def closed(self, faces=None):
        return lambda old: F.Layers(frozenset(self.contact if faces is None else faces), old, {})

    def refused(self, error):
        """The stopped call gives back all it had booked."""
        _drop_preserved_workspaces(error)
        F.METER.settle(self.budget, F.METER_POLICY)
        self.assertEqual(self.budget.reserved_bytes, self.entry)

    def amounts(self, record):
        """Exact outward energy of each face, from its first cell."""
        return dict(zip(record['face_ids'], (_q(v) for _, _, v in record['physical_faces']), strict=True))

    def check_books(self, record, old, moves):
        """Every cell: new - old + outward == the retained residual, with the layers' heat in both."""
        total = [Q(0)]*8
        for fid, amount in self.amounts(record).items():
            (i, _), *other = self.owners[fid]
            total[i] += amount
            for j, _ in other:
                total[j] -= amount
        new = list(map(_q, record['corrected_energy_exact']))
        self.assertEqual([n-Q(e)+t for n, e, t in zip(new, old, total, strict=True)],
                         list(map(_q, record['exact_cell_residual'])))
        self.assertLessEqual(max(map(abs, map(_q, record['exact_cell_residual']))), Q(HIS.TARGET))
        self.assertTrue(moves.keys() <= self.amounts(record).keys())

    def test_uniform_plates_stay_exact_beside_an_uneven_one(self):
        uneven = lambda x, y, z: 600.+300*y+30*z
        for first in (False, True):         # the uniform plate without, then with, the mesh's reference cell 0
            with self.subTest(uniform_holds_cell_0=first):
                energy = self.stocks(lambda x, y, z, first=first: uneven(x, y, z) if x == first else HOT)
                record, info = self.step(energy, self.closed()(energy))
                amounts = self.amounts(record)
                self.assertEqual([amounts[fid] for fid in self.contact], [0]*4)
                new = list(map(_q, record['corrected_energy_exact']))
                uniform = [i for i in range(8) if (i in self.left) == first]
                self.assertEqual([new[i] for i in uniform], [Q(HOT)]*4)
                self.assertEqual([amounts[fid] for fid in self.inner-self.contact
                                  if self.owners[fid][0][0] in uniform], [0]*4)
                self.assertEqual(info['layers']['closed'], 4)
                self.check_books(record, energy, {})
                # Both plates uneven in y and z only: an open contact then carries nothing either.
                same, _ = self.step(self.stocks(uneven))
                expected = list(map(_q, same['corrected_energy_exact']))
                for i in set(range(8))-set(uniform):
                    self.assertAlmostEqual(float(new[i]/expected[i]), 1., delta=1e-13)

    def test_high_order_rounding_in_a_uniform_plate_is_counted_and_removed(self):
        from atlas_tectonics._private.integration.heat import hho_k2_solver as high
        transfer = high._transfer
        within = [f for f, fid in enumerate(self.geometry._face_ids)
                  if fid in self.inner-self.contact and self.owners[fid][0][0] not in self.left]

        def noisy(*args):
            F_ = transfer(*args)
            F_[within] = 1e-7
            return F_
        old = self.stocks(lambda x, y, z: HOT if x else 600.+300*y)
        with mock.patch.object(high, '_transfer', noisy):
            record, info = self.step(old, self.closed()(old))
        self.assertEqual(info['layers'], dict(closed=4, zeroed_transfers=4))
        self.assertEqual(list(map(_q, record['corrected_energy_exact'][4:])), [Q(HOT)]*4)

    def test_a_closed_contact_does_not_widen_the_limits(self):
        from atlas_tectonics._private.integration.heat import hho_k2_solver as high
        transfer, ids = high._transfer, self.geometry._face_ids
        old = self.stocks(lambda x, y, z: HOT if x else 600.+300*y)
        cool, warm = (next(i for i, cell in enumerate(self.grid['cells']) if cell['index'] == [0, y, 0]) for y in (0, 1))
        face = next(f for f, fid in enumerate(ids) if {i for i, _ in self.owners[fid]} == {cool, warm})
        first = self.owners[ids[face]][0][0]

        def wrong(*args):               # drives the warm cell past its own plate, but not past the hot one
            F_ = transfer(*args)
            F_[face] = 100. if first == cool else -100.
            return F_
        with mock.patch.object(high, '_transfer', wrong):
            record, info = self.step(old, self.closed()(old))
        new = list(map(_q, record['corrected_energy_exact']))
        self.assertGreater(info['edited_faces'], 0)
        self.assertLessEqual(float(max(new[i] for i in self.left)), 900.+1e-9)
        self.check_books(record, old, {})

    def test_every_face_closed_leaves_every_cell_unchanged(self):
        old = self.stocks(lambda x, y, z: HOT if x else COLD+y)
        record, _ = self.step(old, self.closed(self.inner)(old))
        self.assertEqual(list(map(_q, record['corrected_energy_exact'])), list(map(Q, old)))
        self.assertEqual(set(self.amounts(record).values()), {0})

    def test_the_child_gives_the_same_answer(self):
        old = self.stocks(lambda x, y, z: HOT if x else 600.+300*y+30*z)
        serial, serial_info = self.step(old, self.closed()(old))
        self.budget = WorkBudget(4 << 30)
        if not (F.METER.supported(self.budget) and F.METER.fits(self.budget)):
            self.skipTest('requires a supported heat process meter that fits the budget')
        FP.configure(workers=2)
        with mock.patch.object(FP, 'LOW_MIN_CELLS', 1), \
                mock.patch.dict(os.environ, {'ATLAS_HEAT_WORKERS_STRICT': '1'}):
            beside, info = self.step(old, self.closed()(old))
        self.assertTrue(info['low_beside']['consumed'])
        self.assertEqual((beside, info['layers']), (serial, serial_info['layers']))

    def test_layer_heat_joins_one_issue_over_two_calls(self):
        for sealed, proofs in ((False, False), (True, False), (True, True)):
            for reverse in (False, True):
                with self.subTest(sealed=sealed, proofs=proofs, reversed_faces=reverse), compact_contracts.proofs(proofs):
                    self.use(heat_fixture(2, Q(0), reverse=reverse))
                    self.two_calls(sealed)

    def two_calls(self, sealed):
        big = 2.**54                            # one joule is below the spacing of the stored energies here
        old = self.stocks(lambda x, y, z: big if x else 2*big)
        held = [Q(-1) if i in self.left else Q(1) for i in range(8)]
        inner = next(fid for fid in sorted(self.inner-self.contact) if self.owners[fid][0][0] in self.left)
        for _ in range(2):
            background = [float(Q(e)-h) for e, h in zip(old, held, strict=True)]
            moves = {fid: Q(10**6+n, 3)*(1 if self.owners[fid][0][0] in self.left else -1)
                     for n, fid in enumerate(sorted(self.contact))}
            moves[inner] = Q(1)
            seals = [] if sealed else None
            with mock.patch.object(finish_issue_owned, 'issue', wraps=finish_issue_owned.issue) as issue, \
                    F.advance(self.geometry, background, [CAPACITY]*8, DT, [0.]*8, {}, conductivity=1.,
                              absolute_residual_target=HIS.TARGET, budget=self.budget, _sealed_output=seals,
                              _layers=F.Layers(frozenset(self.contact), old, moves)) as owner:
                record = owner.value[0].record()
                if sealed:                      # the saved form is checked against the combined heat, not the background
                    self.assertTrue(seals)
                    with native_projection._project(owner.value[0], self.geometry, enthalpy_j=old,
                            cell_ids=[cell['cell_id'] for cell in self.grid['cells']], capacity_j_k=[CAPACITY]*8,
                            source_w=[0.]*8, duration_s=DT, state_id='0'*64, absolute_residual_target=Q(HIS.TARGET),
                            budget=self.budget, sealed_output=seals) as projection:
                        projected, _ = projection.value
                        restored_equations(projected, self.geometry, {}, DT, self.budget)
                        self.assertEqual(list(projected['arrays']['enthalpy_j']), record['enthalpy_j'])
                    self.assertFalse(seals)
            issue.assert_called_once()
            self.assertEqual(list(map(_q, record['old_energy'])), list(map(Q, old)))
            amounts = self.amounts(record)
            self.assertEqual([amounts[fid] for fid in self.contact], [moves[fid] for fid in self.contact])
            self.check_books(record, old, moves)
            for fid, amount in moves.items():
                (i, _), (j, _) = self.owners[fid]
                held[i] -= amount
                held[j] += amount
            old = record['enthalpy_j']

    def two_plates(self):
        """Cells 60 km wide, so that each layer ends inside the cells it touches; hot plate on the left."""
        self.use(heat_fixture(2, Q(0), size=120000))
        ids = [cell['cell_id'] for cell in self.grid['cells']]
        capacity, area = float(60000**3*3960000), Q(60000**2)
        old = [capacity*(1573 if i in self.left else 1473) for i in range(8)]
        pairs = {}
        for fid in sorted(self.contact):
            hot, cold = sorted((i for i, _ in self.owners[fid]), key=lambda i: i not in self.left)
            pairs[fid] = dict(contact_layer.birth(area, 1573, 1473, low=1473, high=1573), age=0, mixed=False,
                              contact=[fid, 1 if self.owners[fid][0][0] == hot else -1],
                              cells_L=[[ids[hot], _enc(Q(60000)), None, None]],
                              cells_R=[[ids[cold], _enc(Q(60000)), None, None]],
                              h_by_cell={ids[hot]: _enc(Q(0)), ids[cold]: _enc(Q(0))})
        return ids, capacity, old, pairs

    def call(self, old, capacity, pairs, execution, scope):
        """The issuer's own call for these pairs. Only the owner that supplies them is stood in for."""
        state = dict(sources=[], retired={}, active={
            pid: dict(pair, d_L=_enc(Q(0)), d_R=_enc(Q(0)), error_j=_enc(Q(0)), reference_j=_enc(Q(0)))
            for pid, pair in pairs.items()})
        rock = SimpleNamespace(density_kg_m3=3300., heat_capacity_j_kg_k=1200.)
        owner = SimpleNamespace(_collar=SimpleNamespace(_native=SimpleNamespace(_material=rock)))
        step = SimpleNamespace(layer_plan=SimpleNamespace(post_transport_state=state, pending_scores={}))
        geometry = MimeticGeometry(self.grid, budget=self.budget)
        ids = [cell['cell_id'] for cell in self.grid['cells']]
        plan = {'schema': 'atlas.private.composed-heat-plan.r1', 'method_id': native_issuer.METHOD,
                'geometry_id': geometry.geometry_id, 'conductivity_w_m_k': [3.3]*8, 's8-layer-v1': '0'*64,
                'absolute_residual_target': _enc(Q(HIS.TARGET)), 'absolute_residual_target_decimal': HIS.TARGET,
                'original_target': native_issuer._target_provenance(HIS.TARGET), 'boundary': {},
                'endpoint_face_trace_status': native_issuer.N.A.TRACE_STATUS}
        meta = dict(schema='atlas.private.composed-owner-call.r1', state_id='0'*64, duration_s=ROCK['duration_s'],
                    cell_ids=ids, source_policy='already-booked-transport; zero added heat source')
        arrays = dict(enthalpy_j=np.array(old), capacity_j_k=np.full(8, capacity), source_w=np.zeros(8))
        return native_issuer._make_call(meta, arrays, geometry, execution, plan, (owner, step), fixture=True,
                                        record_scope=scope, logical=tuple(ids))

    def test_real_layers_and_the_mesh_step_share_one_exact_account(self):
        ids, capacity, old, pairs = self.two_plates()
        held = dict.fromkeys(ids, Q(0))
        for n in range(1, 4):
            closed, moves, pairs, heat = contact_layer.step(pairs, **ROCK)
            background = [float(Q(e)-held[cell]) for e, cell in zip(old, ids, strict=True)]
            with F.advance(self.geometry, background, [capacity]*8, ROCK['duration_s'], [0.]*8, {}, conductivity=3.3,
                           absolute_residual_target=HIS.TARGET, budget=self.budget,
                           _layers=F.Layers(closed, old, moves)) as owner:
                record = owner.value[0].record()
            self.check_books(record, old, moves)
            held = {cell: _q(v) for pair in pairs.values() for cell, v in pair['h_by_cell'].items()}
            self.assertTrue(all(row['error_j'] < row['reference_j'][0]/1000 for row in heat.values()))
            old = record['enthalpy_j']
            for i, cell in enumerate(ids):      # nothing but the layer moves heat between two uniform plates
                self.assertAlmostEqual(old[i]/capacity, (1573 if i in self.left else 1473)+float(held[cell])/capacity,
                                       delta=1e-9)

    def test_a_stored_result_with_layers_is_read_back_and_checked(self):
        ids, capacity, old, pairs = self.two_plates()
        self.enterContext(compact_contracts.proofs(False))
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with (ExecutionContext('scipy') as execution,
              closing(create_retained_scope(self.budget, process_epoch='layers')) as scope,
              closing(IntervalStoreSet.create_migration(str(folder/'catalog.json'), workflow_id='1'*64,
                                                       scope=scope)) as stores,
              closing(stores.begin_interval(None, producer_identity='2'*64, runtime_identity='3'*64)) as store):
            call = self.call(old, capacity, pairs, execution, scope)
            result = native_issuer.advance(call)
            self.assertEqual({row['age'] for row in result._contact_history['active'].values()}, {1})
            receipt = checkpoint_consumer.save(store, result, call)
            with checkpoint_consumer.restore(store, receipt, call, expected_result_id=result.result_id) as saved:
                self.assertEqual(saved.value.array('enthalpy_j').tobytes(), result.array('enthalpy_j').tobytes())
                self.assertNotEqual(result.array('enthalpy_j').tolist(), old)
                for proofs in (False, True):
                    with self.subTest(proofs=proofs), compact_contracts.proofs(proofs):
                        checkpoint_consumer._validate(saved.value._snapshot, call, expected_result_id=result.result_id)

    def test_heat_beyond_the_allowed_range_names_the_contacts(self):
        ids, capacity, old, pairs = self.two_plates()
        # Both cells at one contact already hold the other plate's temperature, so its layer takes them out of range.
        wrong = min(pairs)
        hot, cold = (ids.index(pairs[wrong][side][0][0]) for side in ('cells_L', 'cells_R'))
        old[hot], old[cold] = old[cold], old[hot]
        with (ExecutionContext('scipy') as execution,
              closing(create_retained_scope(self.budget, process_epoch='layers')) as scope):
            entry = self.budget.reserved_bytes
            with self.assertRaises(contact_history.Unresolved) as caught:
                native_issuer.advance(self.call(old, capacity, pairs, execution, scope))
            _drop_preserved_workspaces(caught.exception)
            F.METER.settle(self.budget, F.METER_POLICY)
            self.assertEqual(self.budget.reserved_bytes, entry)
            self.assertEqual(caught.exception.reasons, {
                wrong: tuple(f'heat out of range at {cell}' for cell in sorted((ids[hot], ids[cold])))})

    def test_a_contact_face_missing_from_the_mesh_names_its_contact(self):
        for row, i, sign in (('contact', 0, None), ('cells_L', 2, 1)):      # the contact itself, a face behind it
            _, capacity, old, pairs = self.two_plates()
            gone = min(pairs)
            place = pairs[gone]['contact'] if sign is None else pairs[gone][row][0]
            place[i] = 'stale'
            if sign:                                    # the layer crosses it into a second cell of the same plate
                place[1], place[3] = _enc(Q(50)), sign
                other = next(r[0] for pid, pair in pairs.items() if pid != gone for r in pair[row])
                pairs[gone][row].append([other, _enc(Q(60000)), None, None])
                pairs[gone]['h_by_cell'][other] = _enc(Q(0))
            with (self.subTest(row=row), ExecutionContext('scipy') as execution,
                  closing(create_retained_scope(self.budget, process_epoch='layers')) as scope):
                with self.assertRaises(contact_history.Unresolved) as caught:
                    native_issuer.advance(self.call(old, capacity, pairs, execution, scope))
                self.assertEqual(caught.exception.reasons, {gone: ('face stale is not between two cells',)})

    def test_cells_out_of_range_beyond_the_layers_are_kept(self):
        active = {name: dict(cells_L=[[name+'L']], cells_R=[[name+'R']]) for name in ('one', 'two')}
        beyond = 'heat out of range beyond the layers at far'
        for cells, reasons in (([1], {'one': ('heat out of range at oneR',)}),
                               ([1, 4], {'one': ('heat out of range at oneR', beyond)}),
                               ([4], {'one': (beyond,), 'two': (beyond,)})):
            with self.subTest(cells=cells), self.assertRaises(contact_history.Unresolved) as caught, \
                    contact_history.naming(active, ['oneL', 'oneR', 'twoL', 'twoR', 'far']):
                raise LayersOutside(cells, [])
            self.assertEqual(caught.exception.reasons, reasons)

    def rows_deep(self, rows, size, hot, cold):
        """``rows`` rows of cells ``size`` m wide (one width, or one per row). The plates meet behind the first half."""
        widths = [size]*rows if isinstance(size, int) else size
        grid, geometry, volumes, _, budget = heat_fixture(rows, Q(0), size=widths)
        ids, across = ([cell[key] for cell in grid['cells']] for key in ('cell_id', 'index'))
        volumes = [int(v)*ROCK['heat_capacity'] for v in volumes]
        cut, at = rows//2, {tuple(index): i for i, index in enumerate(across)}
        faces = {frozenset(i for i, _ in linked): (fid, linked[0][0])
                 for fid, linked in zip(geometry._face_ids, geometry._incidence, strict=True) if len(linked) == 2}

        def behind(index, step):
            found, far = [], 0
            while True:
                i, far = at[index], far+widths[index[0]]
                index = (index[0]+step, *index[1:])
                if far >= contact_layer.REACH:
                    return [*found, [ids[i], _enc(Q(far)), None, None]]
                fid, first = faces[frozenset((i, at[index]))]
                found.append([ids[i], _enc(Q(far)), fid, 1 if first == i else -1])

        pairs = {}
        for index in at:
            if index[0] == cut-1:
                other = (cut, *index[1:])
                fid, first = faces[frozenset((at[index], at[other]))]
                left, right = behind(index, -1), behind(other, 1)
                pairs[fid] = dict(contact_layer.birth(Q(widths[index[1]]*widths[index[2]]), hot, cold, low=cold, high=hot), age=0, mixed=False,
                                  contact=[fid, 1 if first == at[index] else -1], cells_L=left, cells_R=right,
                                  h_by_cell={cell: _enc(Q(0)) for cell, *_ in left+right},
                                  **dict.fromkeys(('d_L', 'd_R', 'error_j', 'reference_j'), _enc(Q(0))))
        self.assertEqual(len(pairs), rows**2)
        old = [float(v*(hot if index[0] < cut else cold)) for v, index in zip(volumes, across, strict=True)]
        return geometry, budget, ids, list(map(float, volumes)), old, dict(sources=[], retired={}, active=pairs)

    def three_deep(self):
        """Cells 60 km wide. The plates meet at the first of three rows, so the last row has no layer."""
        return self.rows_deep(3, 60000, 1601, 1307)

    def test_rounding_does_not_refuse_sound_contacts(self):
        # A row no layer reaches; then layers that end in the second cell behind each contact, where they hold only noise;
        # then the same in cells of unequal size, whose birth temperatures all round differently.
        for (rows, size, hot, cold), intervals in (((3, 60000, 1601, 1307), 4), ((4, 23000, 1451, 1449), 3),
                                                   ((4, (26300, 24100, 27700, 25900), 1601, 1307), 3)):
            with self.subTest(rows=rows, size=size):
                geometry, budget, ids, capacity, old, state = self.rows_deep(rows, size, hot, cold)
                for _ in range(intervals):
                    before = sum(map(Q, old))
                    loaded, layers, finish = contact_history.prepare(
                        state, ids, dict(enthalpy_j=old, capacity_j_k=capacity), ROCK['duration_s'],
                        ROCK['conductivity'], ROCK['heat_capacity'])
                    with contact_history.naming(state['active'], ids), F.advance(
                            geometry, loaded, capacity, ROCK['duration_s'], [0.]*len(ids), {},
                            conductivity=3.3, absolute_residual_target=HIS.TARGET, budget=budget,
                            _layers=layers) as owner:
                        record = owner.value[0].record()
                    self.assertEqual(list(map(_q, record['old_energy'])), list(map(Q, old)))
                    old = record['enthalpy_j']
                    self.assertLess(abs(sum(map(Q, old))-before), before/2**50)
                    state = finish(old)
                self.assertEqual({pair['age'] for pair in state['active'].values()}, {intervals})

    def test_only_a_background_that_rounding_can_explain_is_moved(self):
        combined, capacity, one = [1601., 1307., 1400.], [1.]*3, np.spacing(1601.)
        index = dict(hot=0, cold=1, other=2)

        def pairs(age):
            return dict(pair=dict(age=age, T_L=_enc(Q(1601)), T_R=_enc(Q(1307)), cells_L=[['hot']], cells_R=[['cold']]))

        loaded = [1601.+one, 1307.-np.spacing(1307.), 1400.]
        self.assertEqual(contact_history._unround(loaded, pairs(0), index, combined, capacity), Q(one))
        self.assertEqual(loaded, combined)
        for away in (8*one, -8*one):                    # past the range, and inside it but off the birth temperature
            for age, moved in ((1, False), (7, True)):
                loaded = [1601.+away, 1307., 1400.]
                with self.subTest(away=away, age=age):
                    self.assertEqual(contact_history._unround(loaded, pairs(age), index, combined, capacity),
                                     Q(8*one) if moved else 0)
                    self.assertEqual(loaded[0] == 1601., moved)

    def test_a_background_past_the_range_goes_to_its_edge_when_birth_is_too_far(self):
        # Plenty of layer heat, but the birth temperature is further away than rounding can explain.
        one, birth = np.spacing(1601.), 1601.-2.**-33
        pairs = dict(pair=dict(age=0, T_L=_enc(Q(birth)), T_R=_enc(Q(1307)), cells_L=[['cell']], cells_R=[['cold']]))
        loaded = [1601.+one, 1307., 1601.]
        self.assertEqual(contact_history._unround(loaded, pairs, dict(cell=0, cold=1), [1600., 1307., 1601.], [1.]*3), one)
        self.assertEqual(loaded[0], 1601.)

    def test_moving_a_background_keeps_it_inside_the_range(self):
        # Capacities one rounding unit apart: the birth temperature lies in the range, its stored heat just below it.
        one, birth = 2.**-52, 1280
        capacity = [1.+one, 1.+5*one, 1.]
        combined = [birth+20480*one, birth+6144*one, 1600.]
        rates = [Q(e)/Q(c) for e, c in zip(combined, capacity, strict=True)]
        self.assertLess(min(rates), birth)
        self.assertLess(Q(float(birth*Q(capacity[0]))), min(rates)*Q(capacity[0]))
        pairs = dict(pair=dict(age=3, T_L=_enc(Q(1600)), T_R=_enc(Q(birth)), cells_L=[['hot']], cells_R=[['cold']]))
        loaded = [birth+4096*one, *combined[1:]]                # the rest of the cell's heat came through the layer
        self.assertGreater(contact_history._unround(loaded, pairs, dict(cold=0, hot=2), combined, capacity), 0)
        self.assertEqual(loaded[0], birth+2048*one)

    def test_a_background_moves_to_birth_no_further_than_its_layers_heat(self):
        # The combined heat stays put. Moved further than that, the mesh step could return the cell past the range's edge.
        one = np.spacing(1601.)
        birth, index = 1601.-4*one, dict(cell=0, cold=1)
        pairs = dict(pair=dict(age=9, T_L=_enc(Q(birth)), T_R=_enc(Q(1307)), cells_L=[['cell']], cells_R=[['cold']]))
        for held, moved in ((0, 0), (2*one, 0), (4*one, 4*one)):
            loaded = [1601., 1307., 1601.]
            with self.subTest(held=held):
                self.assertEqual(contact_history._unround(loaded, pairs, index, [1601.-held, 1307., 1601.], [1.]*3), moved)
                self.assertEqual(loaded[0], birth if moved else 1601.)

    def test_moving_a_background_is_charged_to_every_layer_cell(self):
        _, _, ids, capacity, old, state = self.three_deep()
        _, _, after, _ = contact_layer.step(state['active'], **ROCK)
        layers = contact_history._anomaly(after)
        new = [float(Q(e)+layers.get(cell, 0)) for cell, e in zip(ids, old, strict=True)]
        for moved, refused in ((Q(0), False), (Q(1, 5), True)):     # K; the budget is 0.294 K, and a move counts twice
            with self.subTest(moved=moved), mock.patch.object(contact_history, '_unround', return_value=moved):
                *_, finish = contact_history.prepare(
                    state, ids, dict(enthalpy_j=old, capacity_j_k=capacity), ROCK['duration_s'],
                    ROCK['conductivity'], ROCK['heat_capacity'])
                if not refused:
                    finish(new)
                    continue
                with self.assertRaises(contact_history.Unresolved) as caught:
                    finish(new)
                self.assertEqual(caught.exception.reasons, {pid: tuple(
                    f'receiving temperature budget at {cell}' for cell in sorted(pair['h_by_cell']))
                    for pid, pair in state['active'].items()})

    def test_a_cell_over_its_temperature_budget_names_every_contact_there(self):
        _, _, ids, capacity, old, state = self.three_deep()
        small = state['active'][min(state['active'])]['cells_R'][0][0]
        capacities = list(capacity)
        old = list(old)
        i = ids.index(small)
        capacities[i], old[i] = 1e8, 1e8*1307
        *_, finish = contact_history.prepare(state, ids, dict(enthalpy_j=old, capacity_j_k=capacities),
                                             ROCK['duration_s'], ROCK['conductivity'], ROCK['heat_capacity'])
        with self.assertRaises(contact_history.Unresolved) as caught:
            finish(old)
        self.assertIn(f'receiving temperature budget at {small}', caught.exception.reasons[min(state['active'])])
        self.assertEqual([pid for pid, items in caught.exception.reasons.items()
                          if any('receiving temperature budget' in item for item in items)], [min(state['active'])])

    def test_heat_beyond_the_allowed_range_stops_and_names_the_faces(self):
        old = self.stocks(lambda x, y, z: HOT if x else COLD)
        face = min(self.contact)
        (i, _), (j, _) = self.owners[face]
        with self.assertRaisesRegex(ValueError, rf'cells \[{i}, {j}\] .*{face}') as caught:
            self.step(old, F.Layers(frozenset(self.contact), old, {face: Q(1 if i in self.left else -1)}))
        self.assertEqual((caught.exception.cells, caught.exception.faces), ([i, j], [face]))
        self.refused(caught.exception)

    def test_a_face_that_is_not_between_two_cells_is_refused(self):
        old = [HOT]*8
        for name in ('stale', min(self.owners.keys()-self.inner)):
            for layers in (F.Layers(frozenset([name]), old, {}), F.Layers(frozenset(self.contact), old, {name: Q(1)})):
                with self.subTest(name=name, moved=bool(layers.moves)), self.assertRaisesRegex(ValueError, name) as caught:
                    self.step(old, layers)
                self.refused(caught.exception)

    def test_only_the_direct_route_with_insulated_walls_is_admitted(self):
        old = [HOT]*8
        wall = min(self.owners.keys()-self.inner)
        for walls in ({wall: ('temperature', 400.)}, {wall: ('power', 1.)}):
            with self.subTest(walls=walls), self.assertRaisesRegex(ValueError, 'insulated') as caught:
                self.step(old, self.closed()(old), walls=walls)
            self.refused(caught.exception)

    def test_a_saved_route_refuses_layers(self):
        class Saves:
            taken, finish_taken = [], []

            def __init__(self, kind):
                self.kind = kind

            def take_finish(self, stage, budget, check=None):
                return {} if self.kind == 'issue' else None

            def take(self, kind, *, budget, check=None):
                return {} if self.kind == kind else None
        old = [HOT]*8
        for kind in ('issue', 'low-high', 'low'):
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'direct heat route') as caught:
                F._run(self.geometry, old, [CAPACITY]*8, DT, [0.]*8, {}, Q(1), HIS.TARGET, self.budget,
                       lambda: False, lambda name: None, None, saves=Saves(kind), layers=self.closed()(old))
            self.refused(caught.exception)


if __name__ == '__main__':
    unittest.main()
