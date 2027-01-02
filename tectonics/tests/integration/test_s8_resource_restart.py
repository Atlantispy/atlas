"""Collar resource limits and two-interval moving restart and rollback (#138).

The restart cases cover moving wall heat, shares and origins through CompactHeatSnapshot
and CompactRestartStore. They do not demonstrate coupled wall-profile continuation.
"""
from contextlib import closing
import copy
import gc
import inspect
import json
from pathlib import Path
import tempfile
import tracemalloc
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
from fractions import Fraction as Q

from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget, _ResizableLease
from atlas_tectonics._private.codecs import compact_contracts
from atlas_tectonics._private.codecs.compact_restart_store import CompactRestartStore
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.codecs.heat_ledger_tables import CompactHeatSnapshot
from atlas_tectonics._private.integration.heat import (
    contact_build,
    contact_field,
    contact_history,
    contact_interior,
    contact_outer,
    contact_tiles,
    heat_interval_spec as HIS,
    joined_consumer,
    restored_binding,
    restored_binding_ram_context,
)
from atlas_tectonics._private.integration.heat.contact_layer import (
    CONDUCTIVITY,
    DURATION,
    HEAT_CAPACITY,
    Refused,
    birth_moving,
)
from atlas_tectonics.integration.coupling.exterior_mesh import ExteriorMesh
from atlas_tectonics.integration.coupling.regional_workflow import CollarWorkflow
from atlas_tectonics.integration.heat.mimetic_heat import MimeticGeometry, _enc, _q
from atlas_tectonics.integration.reuse import ExecutionContext
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot

if __package__ == 'integration':
    from fixtures.heat_fixtures import heat_fixture
    from integration.test_moving_heat_split import CAPACITY, DT, ROCK, _moving_state
else:
    from ..fixtures.heat_fixtures import heat_fixture
    from .test_moving_heat_split import CAPACITY, DT, ROCK, _moving_state


class _DummyInterior:
    """Synthetic 2x2x2 collar interior at the reference dimensions."""

    def __init__(self, *, vel_x=0., vel_y=-1e-10, vel_z=0.):
        self.middle = (6041000., 0., 0.)
        self.step = np.array([150000., 150000., 150000.])
        vel = np.zeros((5, 5, 5, 3))
        vel[..., 0] = vel_x
        vel[..., 1] = vel_y
        vel[..., 2] = vel_z
        self.nodes = np.lib.stride_tricks.sliding_window_view(
            vel, (3, 3, 3), axis=(0, 1, 2)
        )[::2, ::2, ::2]
        self.power = np.full((2, 2, 2), 1e-6)

    rock = contact_interior.Interior.rock
    sample = contact_interior.Interior.sample
    _evaluate = contact_interior.Interior._evaluate
    past = contact_interior.Interior.past


def _collar_box_faces():
    """Minimal 2x2x2 collar with one X+ wall face, one Y+ wall face, and one fixed Y=0 tile."""
    dy, dz = 150000., 150000.
    x0, x1, x2 = 5891000., 6041000., 6191000.
    faces = {
        'tile_y0': (
            np.array([[x0, 0., -dz], [x1, 0., -dz], [x1, 0., 0.], [x0, 0., 0.]]),
            [('c0', 1), ('c4', -1)],
        ),
        'wall_xp': (
            np.array([[x2, 0., -dz], [x2, dy, -dz], [x2, dy, 0.], [x2, 0., 0.]]),
            [('c1', 1), ('ext_x', -1)],
        ),
        'wall_yp': (
            np.array([[x0, dy, -dz], [x1, dy, -dz], [x1, dy, 0.], [x0, dy, 0.]]),
            [('c4', 1), ('ext_y', -1)],
        ),
    }
    graph = dict(
        cells=[
            dict(cell_id='c0', kind='collar', index=0),
            dict(cell_id='c1', kind='collar', index=1),
            dict(cell_id='c4', kind='collar', index=4),
            dict(cell_id='ext_x', kind='exterior'),
            dict(cell_id='ext_y', kind='exterior'),
        ],
        transfers=[],
        selected_finite_inventory_volumes=[],
        native_directed_volumes=dict(faces=[]),
        selected_face_representatives=[],
    )
    return faces, graph


class Block13CollarResourceCover(unittest.TestCase):
    """Retained profile, callback scratch and entrant-batch WorkBudget bounds."""

    def test_profile_bytes_and_collar_scratch_bound_real_0c77_peaks(self):
        record = birth_moving(
            'trench', Q(1500), Q(1600), low=Q(1500), high=Q(1600),
            inner_m=5711000, outer_m=6371000, opening=(5891000, 6191000, 300000),
        )
        axes = contact_field._axes(5891000., 6191000., 150000., contact_field.DEGREE)
        shape = tuple(len(a.x) for a in axes)
        low, high = axes[0].at(5891000.), axes[0].at(6191000.)
        near, nxt = axes[2].at(-150000.), axes[2].at(150000.)
        x = axes[0].x[low:high + 1]
        s = axes[1].x
        z = axes[2].x[near:nxt + 1]
        profile = dict(
            change=np.zeros(shape, dtype=float),
            need={
                'x+': np.zeros((shape[1], len(z)), dtype=float),
                'z-': np.zeros((len(x), shape[1]), dtype=float),
                'z+': np.zeros((len(x), shape[1]), dtype=float),
            },
            outer=np.zeros((12, 145), dtype=float),
            degree=contact_field.DEGREE,
        )
        p_bytes = contact_field.profile_bytes(profile)
        p_upper = contact_field.profile_upper_bytes(record, contact_field.DEGREE)
        raw_arrays = (
            profile['change'].nbytes
            + sum(a.nbytes for a in profile['need'].values())
            + profile['outer'].nbytes
        )
        self.assertGreaterEqual(p_bytes, raw_arrays)
        self.assertEqual(p_bytes, p_upper)

        # Measure real tracemalloc peaks: wall, wall that rock came in through, rock, Beyond.
        interior = _DummyInterior()
        sheet = contact_interior.BirthSheet(interior, record, None)
        # Inward X velocity (-1e-7 m/s -> ~-9.5 km/interval): reverse time exits X+ cleanly on off-seam points.
        interior_in = _DummyInterior(vel_x=-1e-7, vel_y=0., vel_z=0.)
        sheet_in = contact_interior.BirthSheet(interior_in, record, None)
        s_off = s[s != 0.]
        z_off = z[(z != 0.) & (np.abs(z) < 150000.)]

        tracemalloc.start()
        try:
            tracemalloc.reset_peak()
            c0, _ = tracemalloc.get_traced_memory()
            t, g = sheet(6191000., s[:, None], z, 0.5)
            _, peak_wall = tracemalloc.get_traced_memory()
            peak_wall -= c0
            del t, g

            tracemalloc.reset_peak()
            c0, _ = tracemalloc.get_traced_memory()
            t, g = sheet_in(6190500., s_off[:, None], z_off, 0.5)
            _, peak_entry = tracemalloc.get_traced_memory()
            peak_entry -= c0
            del t, g

            tracemalloc.reset_peak()
            c0, _ = tracemalloc.get_traced_memory()
            v = interior.rock(x[:, None, None], s[None, :, None], z[None, None, :], 0.5)
            _, peak_rock = tracemalloc.get_traced_memory()
            peak_rock -= c0
            del v

            beyond = contact_outer.Beyond(record, interior)
            tracemalloc.reset_peak()
            c0, _ = tracemalloc.get_traced_memory()
            beyond(dict(target='f0', wall='y+', window=(0., 1.),
                        x_m=(5891000., 6041000.), z_m=(0., 150000.)))
            _, peak_beyond = tracemalloc.get_traced_memory()
            peak_beyond -= c0
        finally:
            tracemalloc.stop()

        bound_birth = contact_field.collar_scratch_bytes(record, max_tile_points=0, has_prior=False)
        bound_next = contact_field.collar_scratch_bytes(record, max_tile_points=0, has_prior=True)
        self.assertGreaterEqual(bound_birth, p_bytes + max(peak_wall, peak_entry, peak_rock, peak_beyond))
        self.assertEqual(bound_next - bound_birth, p_upper)

        # The half-face tile callback must cover the step.at gather.
        faces, graph = _collar_box_faces()
        collar = {r['cell_id']: r['index'] for r in graph['cells'] if r['kind'] == 'collar'}
        max_pts = contact_tiles._max_tile_points(contact_tiles.FixedTiles(faces, collar, None), record, contact_field.DEGREE)
        bound_tile = contact_field.collar_scratch_bytes(record, max_tile_points=max_pts, has_prior=False)
        self.assertGreaterEqual(bound_tile, p_bytes + 5 * max_pts * (contact_field.DEGREE + 1) ** 3 * 8)

    def test_birth_trial_exact_boundary_handoff_targets_and_refusal(self):
        interior = _DummyInterior()
        record = birth_moving(
            'trench', Q(1500), Q(1600), low=Q(1500), high=Q(1600),
            inner_m=5711000, outer_m=6371000, opening=(5891000, 6191000, 300000),
        )
        faces, graph = _collar_box_faces()
        index = (set(), {}, {}, {}, {}, set())
        home = {'ext_x': 'R', 'ext_y': 'R'}
        contact = SimpleNamespace(faces=[])
        field_record = contact_interior.BirthSheet(interior, record, None).field_record(record)
        collar = {r['cell_id']: r['index'] for r in graph['cells'] if r['kind'] == 'collar'}
        max_pts = contact_tiles._max_tile_points(
            contact_tiles.FixedTiles(faces, collar, None), field_record, contact_field.DEGREE,
        )
        self.assertGreater(max_pts, 0)
        one_prof = contact_field.profile_upper_bytes(field_record, contact_field.DEGREE)
        total_above = contact_field.collar_scratch_bytes(field_record, max_tile_points=max_pts, has_carried_rock=True)
        exact_peak = contact_field.WORKSPACE + total_above

        def make_profile():
            return dict(
                change=np.zeros((16, 16, 16), dtype=float),
                need={'x+': np.zeros((16, 8)), 'z-': np.zeros((8, 16)), 'z+': np.zeros((8, 16))},
                outer=60.,
                degree=contact_field.DEGREE,
            )

        expected_profile_b = contact_field.profile_bytes(make_profile())
        observed_solve_peaks = []
        observed_target_res = []

        def fake_solve(rec, *, prior, since, top_m, turned, inner, rock, patches, watch, lease, cancel, degree=contact_field.DEGREE, course=None):
            if lease is not None:
                lease.resize(contact_field.WORKSPACE)
            observed_solve_peaks.append(active_budget.reserved_bytes)
            return contact_field.Solved({p['key']: 0. for p in patches}, make_profile())

        def spy_targets(sheet, tiles, streams):
            observed_target_res.append(active_budget.reserved_bytes)
            return {}, {}

        # 1. Exact peak boundary (WORKSPACE + collar_scratch_bytes, 0 bytes slack) MUST succeed
        #    with zero profile double-charge, release owned WORKSPACE before targets, and retain profile.
        active_budget = WorkBudget(exact_peak)
        trial = contact_tiles.BirthTrial(
            interior, (), spy_targets, Q(100), None, None, plates='LR', budget=active_budget,
        )
        with mock.patch.object(contact_field, 'solve', side_effect=fake_solve):
            trial.solve(record, Q(60), Q(0), contact, graph, index, home, faces, {})
        self.assertEqual(observed_solve_peaks[-1], exact_peak)
        # During targets: owned WORKSPACE is released, callback scratch + retained profile are held.
        self.assertEqual(observed_target_res[-1], (total_above - one_prof) + expected_profile_b)
        self.assertEqual(active_budget.reserved_bytes, expected_profile_b)
        del trial.solved
        gc.collect()
        self.assertEqual(active_budget.reserved_bytes, 0)

        # 2. 1 byte below exact peak MUST fail with MemoryLimitError, 0 leaked bytes, and no trial.solved.
        active_budget = WorkBudget(exact_peak - 1)
        trial_tight = contact_tiles.BirthTrial(
            interior, (), spy_targets, Q(100), None, None, plates='LR', budget=active_budget,
        )
        with mock.patch.object(contact_field, 'solve', side_effect=fake_solve):
            with self.assertRaises(MemoryLimitError):
                trial_tight.solve(record, Q(60), Q(0), contact, graph, index, home, faces, {})
        self.assertEqual(active_budget.reserved_bytes, 0)
        self.assertFalse(hasattr(trial_tight, 'solved'))

        # 3. Refusal inside contact_field.solve releases profile, callback scratch, and WORKSPACE.
        def failing_solve(*args, **kwargs):
            if kwargs.get('lease') is not None:
                kwargs['lease'].resize(contact_field.WORKSPACE)
            raise Refused('synthetic solver refusal')

        active_budget = WorkBudget(exact_peak)
        trial_ref = contact_tiles.BirthTrial(
            interior, (), spy_targets, Q(100), None, None, plates='LR', budget=active_budget,
        )
        with mock.patch.object(contact_field, 'solve', side_effect=failing_solve):
            with self.assertRaisesRegex(Refused, 'synthetic solver refusal'):
                trial_ref.solve(record, Q(60), Q(0), contact, graph, index, home, faces, {})
        self.assertEqual(active_budget.reserved_bytes, 0)
        self.assertFalse(hasattr(trial_ref, 'solved'))

    def test_produce_forwards_budget_to_birth_trial_with_fixed_tile_and_keeps_produce_lease(self):
        self._produce_with_fixed_tile(False)

    def test_produce_carries_the_shell_through_to_the_score(self):
        self._produce_with_fixed_tile(True)

    def _produce_with_fixed_tile(self, scored):
        # End-to-end contact_build.produce -> contact_build.build -> BirthTrial.solve with a fixed tile.
        # Catches missing budget forwarding in produce or build, and zeroed _max_tile_points.
        interior = _DummyInterior()
        faces, box_graph = _collar_box_faces()
        # Add minimal exterior trench cells L0, R0 touching along x = 6191000, y = 0 for motion() + contact().
        x0, x2, dy, dz = 5891000., 6191000., 150000., 150000.
        faces['contact0'] = (
            np.array([[x0, 0., -dz], [x0, 0., dz], [x2, 0., dz], [x2, 0., -dz]]),
            [('L0', 1), ('R0', -1)],
        )
        faces['L0_back'] = (
            np.array([[x0, -dy, -dz], [x2, -dy, -dz], [x2, -dy, dz], [x0, -dy, dz]]),
            [('L0', 1)],
        )
        faces['R0_back'] = (
            np.array([[x0, dy, -dz], [x0, dy, dz], [x2, dy, dz], [x2, dy, -dz]]),
            [('R0', 1)],
        )
        faces['wall_xp'] = (faces['wall_xp'][0], [('c1', 1), ('R0', -1)])
        faces['wall_yp'] = (faces['wall_yp'][0], [('c4', 1), ('R0', -1)])
        home = {'L0': 'L', 'R0': 'R'}
        ring = (5711000, 6371000)
        rate_l = [_enc(Q(0)), _enc(Q(0)), _enc(Q(60 / float(ring[1] * DURATION)))]
        rate_r = [_enc(Q(0)), _enc(Q(0)), _enc(Q(0))]
        vol = _enc(Q(10) ** 20)
        sink_vol = _enc(Q(10) ** 18)
        graph = dict(
            cells=[
                *({**c, 'start_volume_m3': vol, 'end_volume_m3': vol} for c in box_graph['cells']),
                dict(cell_id='L0', kind='exterior', start_volume_m3=_enc(Q(10) ** 20 + Q(10) ** 18), end_volume_m3=vol),
                dict(cell_id='R0', kind='exterior', start_volume_m3=vol, end_volume_m3=vol),
            ],
            transfers=[],
            selected_finite_inventory_volumes=[
                dict(stock_id='slab', stock_kind='sink', start_volume_m3=_enc(Q(0)), end_volume_m3=sink_vol),
            ],
            native_directed_volumes=dict(faces=[]),
            selected_face_representatives=[],
            trajectory=dict(segments=[dict(plate_angular_velocity_rad_s=dict(L=rate_l, R=rate_r))]),
        )
        exchanges = [dict(face_id='sink0', physical_cell_id='L0', volume_m3=sink_vol, stock_id='slab', direction='export')]
        trench_row = contact_build.born(
            SimpleNamespace(kind='trench', left_plate_id='L', right_plate_id='R', subducting_side='left'),
            dict(L=1500, R=1600), ring, new_k=None, opening=(5891000, 6191000, 300000),
        )
        grp = dict(group_id='g', members=['trench'], age=0, h_by_cell={}, contacts=[], layers={'trench': trench_row})
        layers = dict(sources={}, active={'g': grp}, retired={})
        supports = {}
        if scored:
            from atlas_tectonics.integration.geometry.volume import CartesianCell
            from atlas_tectonics._private.integration.heat import contact_prefix, contact_score, contact_shares

            # The outer sphere cuts both boxes. Its X lies between R - 4 km and R across this tile.
            for cell, low, high in zip(graph['cells'][-2:], (-dy, 0), (0, dy), strict=True):
                key = cell['cell_id']
                box = CartesianCell(tuple(map(Q, (x0, low, -dz))), tuple(map(Q, (7e6, high, dz))), (Q(0),)*3)
                data = dict(interval_id='i', duration_s=_enc(DURATION), end_time_s=_enc(DURATION),
                            plate_id=home[key], source_key=[key, 0], kind='inherited', voxel=box.record(),
                            radial_layer=dict(radius_m=_enc(ring[1]), top_depth_m=_enc(0), bottom_depth_m=_enc(ring[1]-ring[0])),
                            constraints={}, components=[dict(logical_cell_id=key, constraints=[])])
                supports[key] = SimpleNamespace(support_id=key, record=lambda data=data: data, _json=json.dumps(data).encode())
                volume = Q(2*dy*dz*(ring[1]-x0-2000))
                cell.update(support_id=key, start_volume_m3=_enc(volume+(_q(sink_vol) if key == 'L0' else 0)),
                            end_volume_m3=_enc(volume), end_volume_bounds_m3=[_enc(volume+Q(s*2*dy*dz*2000)) for s in (-1, 1)])
        state = dict(
            cells=[
                dict(cell_id=c['cell_id'], exact=dict(enthalpy_j=_enc(_q(c['start_volume_m3']) * HEAT_CAPACITY * 1500)))
                for c in graph['cells'] if c['kind'] == 'exterior'
            ],
            finite_stock_state=dict(stocks=[]),
        )
        inv = np.full(8, float(_q(vol) * HEAT_CAPACITY * 1500))
        stage = SimpleNamespace(duration_s=DURATION, inventory=SimpleNamespace(array=lambda k: inv))
        mat = SimpleNamespace(conductivity_w_m_k=CONDUCTIVITY, density_kg_m3=3300, heat_capacity_j_kg_k=1200)
        view = SimpleNamespace(cell_count=7, face_count=4, _arrays={'f.vertex': np.zeros(16)})
        from atlas_tectonics._private.integration.coupling.s8_layer import _index_transfers
        index = _index_transfers(graph, exchanges)

        field_record = contact_interior.BirthSheet(interior, trench_row['layer'], None).field_record(trench_row['layer'])
        collar = {r['cell_id']: r['index'] for r in graph['cells'] if r['kind'] == 'collar'}
        expected_tile_pts = contact_tiles._max_tile_points(
            contact_tiles.FixedTiles(faces, collar, None), field_record, contact_field.DEGREE,
        )
        self.assertGreater(expected_tile_pts, 0)
        expected_above = contact_field.collar_scratch_bytes(
            field_record, max_tile_points=expected_tile_pts, has_carried_rock=True)

        budget = WorkBudget(2 << 30)
        trial = contact_tiles.BirthTrial(
            interior, (), lambda s, t, st: ({'c0': Q(0), 'c1': Q(0), 'c4': Q(0)}, {}), Q(100), None, None, plates='LR',
        )
        observed = {}

        def fake_solve(rec, *, prior, since, top_m, turned, inner, rock, patches, watch, lease, cancel, degree=contact_field.DEGREE, course=None):
            if lease is not None:
                lease.resize(contact_field.WORKSPACE)
            observed['reserved'] = budget.reserved_bytes
            observed['prod_count'] = prod_lease.count
            if scored:
                trial.tiles.by_face['tile_y0'] = Q(0), Q(0)  # zero change in the synthetic field
            prof = dict(
                change=np.zeros((8, 8, 8), dtype=float),
                need={'x+': np.zeros((8, 4)), 'z-': np.zeros((4, 8)), 'z+': np.zeros((4, 8))},
                outer=60.,
                degree=contact_field.DEGREE,
            )
            return contact_field.Solved({p['key']: 0. for p in patches}, prof)

        from contextlib import ExitStack
        with _ResizableLease(budget, category='s8-moving-contacts') as prod_lease, ExitStack() as stage_inputs:
            options = dict(walls={'g': {'field': trial}})
            if scored:
                from atlas_tectonics.integration.coupling.regional_inventory import _width

                def from_stage(*args, **kwargs):
                    observed['held'] = prod_lease.count
                    return trial

                stage_inputs.enter_context(mock.patch.object(contact_tiles, 'from_stage', side_effect=from_stage))
                stage_inputs.enter_context(mock.patch.object(contact_build, 'background_gate', return_value=(None, {})))
                shares = stage_inputs.enter_context(mock.patch.object(contact_shares, 'shares', wraps=contact_shares.shares))
                options = dict(walls={'g': dict(donor_contrast_k=Q(100), cell_contrast_k=Q(100))},
                               partition=SimpleNamespace(supports=supports), exchanges=exchanges)
            with (mock.patch.object(contact_build, 'read', return_value=(home, faces, {})),
                  mock.patch.object(contact_field, 'solve', side_effect=fake_solve)):
                proved, refused, _ = contact_build.produce(
                    layers, graph, mesh=SimpleNamespace(_compact=view), cell_map=None,
                    transfer_index=index, triggers_by_pair=None, lease=prod_lease,
                    source_flow_stage=stage, material=mat, cancel=None, state=state,
                    **options,
                )
            self.assertEqual(refused, {})
            self.assertIn('g', proved)
            # Peak during solve includes produce lease + WORKSPACE + tile-sized collar_scratch_bytes.
            self.assertGreaterEqual(
                observed['reserved'],
                observed['prod_count'] + contact_field.WORKSPACE + expected_above,
            )
            if scored:
                bodies, volumes = shares.call_args.args[-2:]
                self.assertEqual(set(bodies), set(home))
                self.assertEqual(volumes, {c['cell_id']: _q(c['end_volume_m3']) for c in graph['cells'][-2:]})
                pending = proved['g']['pending_score']
                with mock.patch.object(contact_score, 'judge', wraps=contact_score.judge) as judge:
                    contact_prefix.assess(pending, {}, Q(0), {})
                for key in home:
                    term = judge.call_args.args[0][None, 'cell', key]['terms']['shares']
                    self.assertGreater(term.interval_j, 0)
                    self.assertFalse(term.bound)  # only one contact
                state = proved['g']['post_record']['layers']['trench']['score_ref']
                self.assertLess(observed['held'], observed['prod_count'])
                self.assertEqual(prod_lease.count, observed['held'] + _width(state))
            else:
                self.assertEqual(prod_lease.count, observed['prod_count'])
        del trial.solved
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)

        # Confirm CollarWorkflow.advance_spatial exposes the s8_walls receiving hook.
        sig = inspect.signature(CollarWorkflow.advance_spatial)
        self.assertIn('s8_walls', sig.parameters)
        self.assertIsNone(sig.parameters['s8_walls'].default)

    def test_carried_rock_scratch_covers_a_collar_without_tiles(self):
        record = birth_moving(
            'trench', Q(1500), Q(1600), low=Q(1500), high=Q(1600),
            inner_m=5711000, outer_m=6371000, opening=(5891000, 6191000, 300000),
        )
        p_upper = contact_field.profile_upper_bytes(record, contact_field.DEGREE)
        base_tile_free = contact_field.collar_scratch_bytes(record, max_tile_points=0)
        with_carried = contact_field.collar_scratch_bytes(record, max_tile_points=0, has_carried_rock=True)

        # Tile-free CarriedRock cover must exceed base rock_b and bound measured 12.08 MB + step.at (7.04 MB) = 19.12 MB.
        self.assertGreater(with_carried, base_tile_free)
        self.assertGreaterEqual(with_carried - p_upper, 20_000_000)

        x, s, z, low, high, near, nxt = contact_field._collar_dims(record, contact_field.DEGREE)
        d = contact_field.DEGREE
        nx_half = (high - low + 2 * d - 1) // (2 * d) + 2
        nz_half = (nxt - near + 2 * d - 1) // (2 * d) + 2
        expected_rock_pts = 16 * max(nx_half * nz_half, nx_half * s.count, nz_half * s.count)
        expected_carried_b = expected_rock_pts * 6144 + 5 * expected_rock_pts * ((d + 1) ** 3) * 8
        self.assertEqual(with_carried, p_upper + expected_carried_b + 65536)

        # The tile-free trial reserves exactly that.
        interior = _DummyInterior()
        faces, graph = _collar_box_faces()
        del faces['tile_y0']  # tile-free collar!
        index = (set(), {}, {}, {}, {}, set())
        home = {'ext_x': 'R', 'ext_y': 'R'}
        contact = SimpleNamespace(faces=[])
        field_record = contact_interior.BirthSheet(interior, record, None).field_record(record)
        exact_peak = contact_field.WORKSPACE + contact_field.collar_scratch_bytes(
            field_record, max_tile_points=0, has_carried_rock=True,
        )
        observed_peaks = []

        def fake_solve(rec, *, prior, since, top_m, turned, inner, rock, patches, watch, lease, cancel, degree=contact_field.DEGREE, course=None):
            if lease is not None:
                lease.resize(contact_field.WORKSPACE)
            observed_peaks.append(budget.reserved_bytes)
            prof = dict(
                change=np.zeros((8, 8, 8), dtype=float),
                need={'x+': np.zeros((8, 4)), 'z-': np.zeros((4, 8)), 'z+': np.zeros((4, 8))},
                outer=60.,
                degree=contact_field.DEGREE,
            )
            return contact_field.Solved({p['key']: 0. for p in patches}, prof)

        budget = WorkBudget(exact_peak)
        trial = contact_tiles.BirthTrial(
            interior, (), lambda s, t, st: ({}, {}), Q(100), None, None,
            plates='LR', budget=budget,
        )
        with mock.patch.object(contact_field, 'solve', side_effect=fake_solve):
            trial.solve(record, Q(60), Q(0), contact, graph, index, home, faces, {})
        self.assertEqual(observed_peaks[-1], exact_peak)
        del trial.solved
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)

        # 1 byte below exact_peak refuses cleanly with 0 leaked bytes.
        tight = WorkBudget(exact_peak - 1)
        trial_tight = contact_tiles.BirthTrial(
            interior, (), lambda s, t, st: ({}, {}), Q(100), None, None,
            plates='LR', budget=tight,
        )
        with mock.patch.object(contact_field, 'solve', side_effect=fake_solve):
            with self.assertRaises(MemoryLimitError):
                trial_tight.solve(record, Q(60), Q(0), contact, graph, index, home, faces, {})
        self.assertEqual(tight.reserved_bytes, 0)


class Block14JoinedMovingRestart(unittest.TestCase):
    """Two consecutive moving intervals, normal and compact restart, and rollback."""

    def setUp(self):
        self.grid, self.geometry, _, _, _ = heat_fixture(2, Q(0))
        self.cell_ids = [cell['cell_id'] for cell in self.grid['cells']]
        self.owners = dict(zip(self.geometry._face_ids, self.geometry._incidence, strict=True))
        plate = [cell['index'][0] for cell in self.grid['cells']]
        inner = [fid for fid, linked in self.owners.items() if len(linked) == 2]
        self.contact_faces = [fid for fid in inner if len({plate[i] for i, _ in self.owners[fid]}) == 2]

    def _build_mesh_and_owner(self, budget, scope):
        mesh_record = copy.deepcopy(self.grid)
        for row in mesh_record['cells']:
            row['logical_cell_id'] = row['cell_id']
            row['kind'] = 'exterior'
        geo_id = MimeticGeometry(mesh_record, budget=budget).geometry_id
        mesh = ExteriorMesh.restore(mesh_record, geometry_id=geo_id, budget=budget)
        cp = 1200.
        owner = SimpleNamespace(
            owner_id='owner-b14',
            _budget=budget,
            _record_scope=scope,
            _funding=SimpleNamespace(funding_id='funding-b14'),
            _component_count=1,
            _definition={'conductivity_w_m_k': ROCK['conductivity']},
            _collar=SimpleNamespace(_native=SimpleNamespace(_material=SimpleNamespace(
                density_kg_m3=3300., heat_capacity_j_kg_k=cp,
            ))),
            _finite=None,
        )
        return mesh_record, mesh, owner, cp

    def _interval_step(self, *, parent_state, state_in, combined, disp_id, step_tag, time_start, budget, cp):
        transport_meta = {
            'cell_ids': list(self.cell_ids),
            'exact_stocks': {
                'enthalpy_j': [_enc(Q(v)) for v in combined],
                'component_mass_kg:0': [_enc(Q(int(CAPACITY), int(cp))) for _ in range(8)],
            },
            's8_layer_binding': {'parent_state_id': parent_state.state_id, 'disposition_id': disp_id},
        }
        transport_snap = RegionalMechanicalSnapshot(transport_meta, {})
        source_audit = RegionalMechanicalSnapshot(
            {'schema': 'audit', 'parent_state_id': parent_state.state_id,
             'start_time_s': time_start, 'duration_s': DT}, {},
        )
        graph_payload = {
            'cells': [], 'start_time_s': _enc(Q(time_start)), 'end_time_s': _enc(Q(time_start + DT)),
        }
        graph_obj = SimpleNamespace(
            geometry_id=f'graph-{step_tag}',
            _json=json.dumps(graph_payload).encode('utf-8'),
            _resource=budget,
            record=lambda: copy.deepcopy(graph_payload),
        )
        step = SimpleNamespace(
            result_id=f'step-{step_tag}',
            parent=parent_state,
            graph=graph_obj,
            result=SimpleNamespace(
                result_id=transport_snap.result_id, _snapshot=transport_snap, _budget=budget,
                record=lambda: copy.deepcopy(transport_meta),
            ),
            source=SimpleNamespace(
                result_id=f'src-{step_tag}', duration_s=DT,
                inventory=SimpleNamespace(result_id=f'inv-{step_tag}'),
                source_stage=SimpleNamespace(
                    inventory=SimpleNamespace(result_id=f'ninv-{step_tag}'),
                    source_audit=source_audit,
                ),
            ),
            layer_plan=SimpleNamespace(disposition_id=disp_id, post_transport_state=state_in, pending_scores={}),
        )
        return step, transport_meta, transport_snap, source_audit

    def _next_interval_state(self, committed_prev, *, age):
        """Carry committed s8-layer-v1 state (Rwall, shares, origins) into the next moving interval."""
        cf = self.contact_faces[0]
        cf_cells = [self.cell_ids[idx] for idx, _ in self.owners[cf]]
        prev_grp = committed_prev['active']['grp-0']
        next_grp = copy.deepcopy(prev_grp)
        next_grp['age'] = age
        hmid_0 = _q(prev_grp['h_by_cell'].get(cf_cells[0], _enc(0)))
        hmid_1 = _q(prev_grp['h_by_cell'].get(cf_cells[1], _enc(0)))
        hfin_0, hfin_1 = Q(50, 3), Q(-25, 3)
        next_grp['layers']['c0']['shares'] = [{cf_cells[0]: _enc(hfin_0)}, {cf_cells[1]: _enc(hfin_1)}]
        prev_rwall = prev_grp.get('Rwall', {})
        g_fields = copy.deepcopy(committed_prev['groups']['grp-0'])
        g_fields['Hmid'] = {cf_cells[0]: _enc(hmid_0), cf_cells[1]: _enc(hmid_1)}
        g_fields['Hfinal'] = {cf_cells[0]: _enc(hfin_0), cf_cells[1]: _enc(hfin_1)}
        g_fields['Rpre'] = copy.deepcopy(prev_rwall)
        g_fields['DP'] = {cf_cells[0]: _enc(Q(3)), cf_cells[1]: _enc(Q(-3))}
        g_fields['flows'] = {cf: _enc(Q(8))}
        out = dict(
            sources=copy.deepcopy(committed_prev['sources']),
            active={'grp-0': next_grp},
            retired=copy.deepcopy(committed_prev['retired']),
            groups={'grp-0': g_fields},
        )
        if 'retained_origins' in committed_prev:
            out['retained_origins'] = copy.deepcopy(committed_prev['retained_origins'])
            out['origin_rounding_k'] = committed_prev.get('next_origin_rounding_k', _enc(Q(0)))
            out['next_origin_rounding_k'] = _enc(_q(out['origin_rounding_k']) + Q(1, 2**61))
        return out

    def _run_two_intervals(self, *, restart_between, perturb_restored_enthalpy=0.0):
        cf = self.contact_faces[0]
        cf_cells = [self.cell_ids[idx] for idx, _ in self.owners[cf]]
        key = contact_history.KEY
        state1 = _moving_state(
            self.cell_ids, kind='trench', t_l=1000, t_r=1100,
            hmid={cf_cells[0]: Q(91, 3), cf_cells[1]: Q(-61, 3)},
            hfinal_l={cf_cells[0]: Q(61, 3)}, hfinal_r={cf_cells[1]: Q(-31, 3)},
            rpre={cf_cells[0]: 12}, dp={cf_cells[0]: 4, cf_cells[1]: -4},
            flows={cf: 10}, contacts=(cf,),
        )
        state1['retained_origins'] = {c: _enc(Q(1000)) for c in self.cell_ids}
        state1['origin_rounding_k'] = _enc(Q(0))
        state1['next_origin_rounding_k'] = _enc(Q(1, 2**61))
        combined1 = [3150.] * 8
        free = [i for i, cid in enumerate(self.cell_ids) if cid not in cf_cells]
        combined1[free[0]], combined1[free[-1]] = 3000., 3300.
        combined1[self.cell_ids.index(cf_cells[0])] = 3180.
        combined1[self.cell_ids.index(cf_cells[1])] = 3130.

        budget = WorkBudget(1 << 30)
        collar_snap = RegionalMechanicalSnapshot({'schema': 'collar'}, {})
        collar_state = SimpleNamespace(fields=collar_snap, native_state=collar_snap)
        parent0_id = '0' * 64
        parent0_snap = RegionalMechanicalSnapshot({key: state1, 'intervals': 0, 'time_s': 0.0}, {})
        parent0_state = SimpleNamespace(state_id=parent0_id, _snapshot=parent0_snap)
        run_ids = dict(producer_identity='2' * 64, runtime_identity='3' * 64)

        with (tempfile.TemporaryDirectory() as tmp,
              compact_contracts.proofs(False),
              ExecutionContext('scipy') as execution,
              closing(create_retained_scope(budget, process_epoch='moving-b14')) as scope):
            catalog_path = Path(tmp) / 'catalog.json'
            mesh_record, mesh, owner, cp = self._build_mesh_and_owner(budget, scope)
            head1_key = 'a' * 64

            # Interval 1
            disp1 = 'disp-iv1'
            step1, tr1_meta, tr1_snap, aud1 = self._interval_step(
                parent_state=parent0_state, state_in=state1, combined=combined1,
                disp_id=disp1, step_tag='iv1', time_start=0.0, budget=budget, cp=cp,
            )
            with closing(CompactRestartStore.create_migration(
                catalog_path, workflow_id='1' * 64, scope=scope, **run_ids,
            )) as store:
                live1 = joined_consumer.forward(
                    owner, step1, mesh, boundary={}, absolute_residual_target=HIS.TARGET,
                    execution=execution, store=store.candidate,
                )
                self.assertIsInstance(live1._result._snapshot, CompactHeatSnapshot)
                committed1 = contact_history.committed(live1._result._contact_history, disp1, live1.result_id)
                ref1, plan1 = live1.reference(), live1.plan_descriptor()
                live1_id = live1.result_id
                cells1 = [
                    {'cell_id': cid, 'exact': {'enthalpy_j': _enc(Q(float(e)))}}
                    for cid, e in zip(self.cell_ids, live1.array('enthalpy_j'), strict=True)
                ]
                cur1_record = {
                    key: committed1, 'intervals': 1, 'time_s': DT,
                    'thermal_mesh': mesh_record, 'cells': cells1,
                }
                ex1 = {
                    'joined_heat_plan': plan1, 'joined_heat': ref1, 'joined_heat_id': live1_id,
                    'transport': dict(tr1_meta, result_id=tr1_snap.result_id),
                }
                store.put(head1_key, {}, cur1_record)
                store.seal_and_promote(head1_key)
                if not restart_between:
                    cur1_snap = RegionalMechanicalSnapshot(cur1_record, {})
                    cur1_state = SimpleNamespace(state_id=cur1_snap.result_id, _snapshot=cur1_snap)
                    combined2 = [float(v) for v in live1.array('enthalpy_j')]
                    committed_for_iv2 = committed1
                del live1, committed1, cur1_record

            # Reopen catalog from disk for interval 2 (and authenticate + read back saved state when restarting).
            with closing(CompactRestartStore.open_catalog(catalog_path, scope=scope)) as reopened:
                if restart_between:
                    saved_head1 = reopened.metadata(head1_key)
                    cur1_snap = RegionalMechanicalSnapshot(saved_head1, {})
                    cur1_state = SimpleNamespace(state_id=cur1_snap.result_id, _snapshot=cur1_snap)
                    combined2 = None
                    for proofs in (False, True):
                        with compact_contracts.proofs(proofs):
                            with restored_binding.restore(
                                reopened.store_set, ref1['checkpoint'], owner=owner,
                                parent_spatial_state=parent0_state, parent_collar_state=collar_state,
                                spatial_state=cur1_state, collar_state=collar_state,
                                mesh=mesh, transport_snapshot=tr1_snap, source_audit=aud1,
                                exchange=ex1, execution=execution,
                                absolute_residual_target=HIS.TARGET, expected_heat_result_id=live1_id,
                                budget=budget,
                            ) as opened1:
                                self.assertEqual(opened1.value.result_id, live1_id)
                                combined2 = [float(v) for v in opened1.value.array('enthalpy_j')]
                    # Also authenticate the disk-reopened state through RAM context.
                    with restored_binding.R.workspace(budget, 0, cancel=None) as work:
                        cur1_ram, *_ = restored_binding_ram_context._context(
                            owner, parent0_state, collar_state, cur1_state, collar_state,
                            mesh, tr1_snap, aud1, ex1, execution, Q(HIS.TARGET), budget, None, work,
                        )
                    committed_for_iv2 = cur1_ram[key]
                    if perturb_restored_enthalpy:
                        combined2[0] += perturb_restored_enthalpy

                # Interval 2 on top of adopted interval 1
                state2 = self._next_interval_state(committed_for_iv2, age=2)
                disp2 = 'disp-iv2'
                step2, tr2_meta, tr2_snap, aud2 = self._interval_step(
                    parent_state=cur1_state, state_in=state2, combined=combined2,
                    disp_id=disp2, step_tag='iv2', time_start=DT, budget=budget, cp=cp,
                )
                with closing(reopened.begin_interval(**run_ids)) as st2:
                    live2 = joined_consumer.forward(
                        owner, step2, mesh, boundary={}, absolute_residual_target=HIS.TARGET,
                        execution=execution, store=st2.candidate,
                    )
                    committed2 = contact_history.committed(live2._result._contact_history, disp2, live2.result_id)
                    ref2, plan2 = live2.reference(), live2.plan_descriptor()
                    cells2 = [
                        {'cell_id': cid, 'exact': {'enthalpy_j': _enc(Q(float(e)))}}
                        for cid, e in zip(self.cell_ids, live2.array('enthalpy_j'), strict=True)
                    ]
                    cur2_snap = RegionalMechanicalSnapshot(
                        {key: committed2, 'intervals': 2, 'time_s': 2 * DT,
                         'thermal_mesh': mesh_record, 'cells': cells2},
                        {},
                    )
                    cur2_state = SimpleNamespace(state_id=cur2_snap.result_id, _snapshot=cur2_snap)
                    ex2 = {
                        'joined_heat_plan': plan2, 'joined_heat': ref2, 'joined_heat_id': live2.result_id,
                        'transport': dict(tr2_meta, result_id=tr2_snap.result_id),
                    }
                    head2_key = 'b' * 64
                    st2.put(head2_key, {}, {'interval': 2, key: committed2})
                    st2.seal_and_promote(head2_key)
                    for proofs in (False, True):
                        with compact_contracts.proofs(proofs):
                            with restored_binding.restore(
                                reopened.store_set, ref2['checkpoint'], owner=owner,
                                parent_spatial_state=cur1_state, parent_collar_state=collar_state,
                                spatial_state=cur2_state, collar_state=collar_state,
                                mesh=mesh, transport_snapshot=tr2_snap, source_audit=aud2,
                                exchange=ex2, execution=execution,
                                absolute_residual_target=HIS.TARGET, expected_heat_result_id=live2.result_id,
                                budget=budget,
                            ) as opened2:
                                self.assertEqual(opened2.value.result_id, live2.result_id)
                    result_tuple = (
                        live2.result_id,
                        live2.array('enthalpy_j').tobytes(),
                        live2.array('temperature_k').tobytes(),
                        committed2,
                        committed_for_iv2,
                    )
            for item in Path(tmp).iterdir():
                item.chmod(0o666)
            return result_tuple

    def test_two_moving_intervals_direct_vs_disk_reopened_restart_parity_and_tamper_detection(self):
        direct = self._run_two_intervals(restart_between=False)
        restarted = self._run_two_intervals(restart_between=True)
        self.assertEqual(direct, restarted)
        committed2 = restarted[3]
        self.assertEqual(committed2['active']['grp-0']['age'], 2)
        self.assertIn('exchange', committed2)
        self.assertEqual(_q(committed2['origin_rounding_k']), Q(1, 2**61))
        self.assertEqual(_q(committed2['next_origin_rounding_k']), Q(1, 2**60))
        # Rwall carried across interval 1 (12 - 4 = 8) and interval 2 (8 - 3 = 5).
        cf_cell0 = self.cell_ids[self.owners[self.contact_faces[0]][0][0]]
        self.assertEqual(_q(committed2['active']['grp-0']['Rwall'][cf_cell0]), Q(5))

        # Negative control: perturbing the restored enthalpy array MUST change interval 2's output.
        perturbed = self._run_two_intervals(restart_between=True, perturb_restored_enthalpy=5.0)
        self.assertNotEqual(perturbed[:2], direct[:2])
        # It also moves the plates' offsets. The first interval's pair is the one read back from disk.
        later, earlier = (perturbed[i]['active']['grp-0']['layers']['c0'] for i in (3, 4))
        pairs = [[row['d_L'], row['d_R']] for row in (earlier, later)]
        self.assertNotEqual(*pairs)
        self.assertEqual(later['offset_history'], pairs)

    def test_interval_two_refusal_rolls_back_atomically_preserving_interval_one_and_budget(self):
        cf = self.contact_faces[0]
        cf_cells = [self.cell_ids[idx] for idx, _ in self.owners[cf]]
        key = contact_history.KEY
        state1 = _moving_state(
            self.cell_ids, kind='trench', t_l=1000, t_r=1100,
            hmid={cf_cells[0]: Q(91, 3), cf_cells[1]: Q(-61, 3)},
            hfinal_l={cf_cells[0]: Q(61, 3)}, hfinal_r={cf_cells[1]: Q(-31, 3)},
            rpre={cf_cells[0]: 12}, dp={cf_cells[0]: 4, cf_cells[1]: -4},
            flows={cf: 10}, contacts=(cf,),
        )
        combined1 = [3150.] * 8
        free = [i for i, cid in enumerate(self.cell_ids) if cid not in cf_cells]
        combined1[free[0]], combined1[free[-1]] = 3000., 3300.
        combined1[self.cell_ids.index(cf_cells[0])] = 3180.
        combined1[self.cell_ids.index(cf_cells[1])] = 3130.

        budget = WorkBudget(1 << 30)
        collar_snap = RegionalMechanicalSnapshot({'schema': 'collar'}, {})
        collar_state = SimpleNamespace(fields=collar_snap, native_state=collar_snap)
        parent0_state = SimpleNamespace(
            state_id='0' * 64,
            _snapshot=RegionalMechanicalSnapshot({key: state1, 'intervals': 0, 'time_s': 0.0}, {}),
        )
        run_ids = dict(producer_identity='2' * 64, runtime_identity='3' * 64)
        with (tempfile.TemporaryDirectory() as tmp,
              compact_contracts.proofs(False),
              ExecutionContext('scipy') as execution,
              closing(create_retained_scope(budget, process_epoch='moving-b14-rb')) as scope,
              closing(CompactRestartStore.create_migration(
                  Path(tmp) / 'catalog.json', workflow_id='1' * 64, scope=scope, **run_ids,
              )) as store):
            mesh_record, mesh, owner, cp = self._build_mesh_and_owner(budget, scope)
            disp1 = 'disp-rb-iv1'
            step1, tr1_meta, tr1_snap, aud1 = self._interval_step(
                parent_state=parent0_state, state_in=state1, combined=combined1,
                disp_id=disp1, step_tag='rb1', time_start=0.0, budget=budget, cp=cp,
            )
            live1 = joined_consumer.forward(
                owner, step1, mesh, boundary={}, absolute_residual_target=HIS.TARGET,
                execution=execution, store=store.candidate,
            )
            committed1 = contact_history.committed(live1._result._contact_history, disp1, live1.result_id)
            ref1, plan1 = live1.reference(), live1.plan_descriptor()
            cells1 = [
                {'cell_id': cid, 'exact': {'enthalpy_j': _enc(Q(float(e)))}}
                for cid, e in zip(self.cell_ids, live1.array('enthalpy_j'), strict=True)
            ]
            cur1_record = {
                key: committed1, 'intervals': 1, 'time_s': DT,
                'thermal_mesh': mesh_record, 'cells': cells1,
            }
            cur1_snap = RegionalMechanicalSnapshot(cur1_record, {})
            cur1_state = SimpleNamespace(state_id=cur1_snap.result_id, _snapshot=cur1_snap)
            ex1 = {
                'joined_heat_plan': plan1, 'joined_heat': ref1, 'joined_heat_id': live1.result_id,
                'transport': dict(tr1_meta, result_id=tr1_snap.result_id),
            }
            head1_key = 'c' * 64
            store.put(head1_key, {}, cur1_record)
            store.seal_and_promote(head1_key)
            catalog_before = (Path(tmp) / 'catalog.json').read_bytes()
            gc.collect()
            reserved_before = budget.reserved_bytes

            # Negative control: missing s8-layer-v1 in head fails closed on restore.
            missing_layer_snap = RegionalMechanicalSnapshot(
                {k: v for k, v in cur1_record.items() if k != key}, {},
            )
            missing_state = SimpleNamespace(state_id=missing_layer_snap.result_id, _snapshot=missing_layer_snap)
            with self.assertRaisesRegex(ValueError, 'Missing committed contact history'):
                restored_binding.restore(
                    store.store_set, ref1['checkpoint'], owner=owner,
                    parent_spatial_state=parent0_state, parent_collar_state=collar_state,
                    spatial_state=missing_state, collar_state=collar_state,
                    mesh=mesh, transport_snapshot=tr1_snap, source_audit=aud1,
                    exchange=ex1, execution=execution,
                    absolute_residual_target=HIS.TARGET, expected_heat_result_id=live1.result_id,
                    budget=budget,
                )

            # Interval 2 refuses during heat (non-positive background via oversized Hmid).
            bad_state2 = self._next_interval_state(committed1, age=2)
            bad_state2['groups']['grp-0']['Hmid'][cf_cells[0]] = _enc(Q(10000))
            step2, _, _, _ = self._interval_step(
                parent_state=cur1_state, state_in=bad_state2,
                combined=[float(v) for v in live1.array('enthalpy_j')],
                disp_id='disp-rb-iv2', step_tag='rb2', time_start=DT, budget=budget, cp=cp,
            )
            with closing(store.begin_interval(**run_ids)) as st2:
                with self.assertRaises(contact_history.Unresolved):
                    joined_consumer.forward(
                        owner, step2, mesh, boundary={}, absolute_residual_target=HIS.TARGET,
                        execution=execution, store=st2.candidate,
                    )
            gc.collect()
            self.assertEqual((Path(tmp) / 'catalog.json').read_bytes(), catalog_before)
            self.assertEqual(budget.reserved_bytes, reserved_before)

            # Interval 1 still authenticates cleanly from the adopted store.
            with restored_binding.restore(
                store.store_set, ref1['checkpoint'], owner=owner,
                parent_spatial_state=parent0_state, parent_collar_state=collar_state,
                spatial_state=cur1_state, collar_state=collar_state,
                mesh=mesh, transport_snapshot=tr1_snap, source_audit=aud1,
                exchange=ex1, execution=execution,
                absolute_residual_target=HIS.TARGET, expected_heat_result_id=live1.result_id,
                budget=budget,
            ) as opened1:
                self.assertEqual(opened1.value.result_id, live1.result_id)
            for item in Path(tmp).iterdir():
                item.chmod(0o666)


if __name__ == '__main__':
    unittest.main()
