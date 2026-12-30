"""Represented heat split, background temperature and moving contact history (#138)."""
from fractions import Fraction as Q
import math
import unittest
from unittest import mock

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.integration.heat import (
    checkpoint_consumer,
    contact_history,
    contact_layer,
    forward_kernel as F,
    functionals_parallel as FP,
    heat_interval_spec as HIS,
    native_projection,
)
from atlas_tectonics._private.integration.heat.hho_k2_finish import LayersOutside, LayersUnplaced
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q

if __package__ == 'integration':
    from fixtures.heat_fixtures import heat_fixture
    from integration.test_heat_inward_finish import _equations as restored_equations
else:
    from ..fixtures.heat_fixtures import heat_fixture
    from .test_heat_inward_finish import _equations as restored_equations

DT = 2.**-6
CAPACITY = 3.
ROCK = dict(duration_s=94672800000., conductivity=3.3, heat_capacity=3960000)


def _moving_state(cell_ids, *, htr=None, hmid=None, hfinal_l=None, hfinal_r=None,
                  hfinal_extra=None, share_bounds_k=None, capacity_j_k=None, birth_temperature_k=None,
                  flows=None, p_faces=None, dp=None, rpre=None, closed_faces=(),
                  contacts=(), kind='trench', t_l=1000, t_r=1100, t_new=None,
                  d_l_prior=None, extra_contact=None, group_id='grp-0'):
    layer_rec = dict(kind=kind, T_L=_enc(Q(t_l)), T_R=_enc(Q(t_r)),
                     T_low=_enc(Q(min(t_l, t_r))), T_high=_enc(Q(max(t_l, t_r))))
    if t_new is not None:
        layer_rec['T_new'] = _enc(Q(t_new))
        layer_rec['T_low'] = _enc(Q(min(t_l, t_r, t_new)))
        layer_rec['T_high'] = _enc(Q(max(t_l, t_r, t_new)))
    shares_l = {c: _enc(Q(v)) for c, v in (hfinal_l or {}).items()}
    shares_r = {c: _enc(Q(v)) for c, v in (hfinal_r or {}).items()}
    c0_rec = dict(plates=['L', 'R'], layer=layer_rec, shares=[shares_l, shares_r])
    if d_l_prior is not None:
        c0_rec['d_L'] = _enc(Q(d_l_prior))
    layers = {'c0': c0_rec}
    if extra_contact is not None:
        layers['c1'] = extra_contact
    hfinal_total, default_births = {}, {}
    for row in layers.values():
        lrec = row['layer']
        for side_idx, side in enumerate(('L', 'R')):
            bk = _q(lrec['T_' + side])
            for c, enc in row['shares'][side_idx].items():
                hfinal_total[c] = hfinal_total.get(c, Q(0)) + _q(enc)
                default_births.setdefault(c, bk)
    for c, v in (hfinal_extra or {}).items():
        hfinal_total[c] = hfinal_total.get(c, Q(0)) + Q(v)
        default_births.setdefault(c, Q(t_l))
    caps_map = ({c: _enc(Q(CAPACITY)) for c, v in hfinal_total.items() if v}
                if capacity_j_k is None else {c: _enc(Q(v)) for c, v in capacity_j_k.items()})
    births_map = ({c: _enc(default_births[c]) for c, v in hfinal_total.items() if v}
                  if birth_temperature_k is None else {c: _enc(Q(v)) for c, v in birth_temperature_k.items()})
    group_rec = dict(
        members=['c0'],
        age=1,
        contacts=[[fid, 1] for fid in contacts],
        h_by_cell={c: _enc(Q(v)) for c, v in (htr or {}).items()},
        layers=layers,
        Rwall={},
    )
    g_fields = dict(
        Hmid={c: _enc(Q(v)) for c, v in (hmid or {}).items()},
        Hfinal={c: _enc(v) for c, v in hfinal_total.items() if v},
        capacity_j_k=caps_map,
        birth_temperature_k=births_map,
        k={},
        K={},
        unpaid={},
        A={},
        Rpre={c: _enc(Q(v)) for c, v in (rpre or {}).items()},
        closed_faces=list(closed_faces),
        P={fid: _enc(Q(v)) for fid, v in (p_faces or {}).items()},
        DP={c: _enc(Q(v)) for c, v in (dp or {}).items()},
        flows={fid: _enc(Q(v)) for fid, v in (flows or {}).items()},
        changed={},
        past_j=_enc(Q(0)),
        short_j=_enc(Q(0)),
        rounding_j=_enc(Q(0)),
        contacts={},
    )
    if share_bounds_k is not None:
        g_fields['share_bounds_k'] = {c: [_enc(Q(lo)), _enc(Q(hi))] for c, (lo, hi) in share_bounds_k.items()}
    return dict(sources=[], active={group_id: group_rec}, retired={}, groups={group_id: g_fields})


class RangeCheckOne(unittest.TestCase):
    """Check (issued - delta)/C from hho_k2_finish through projection and checkpoint consumption."""

    def setUp(self):
        self.grid, self.geometry, _, _, self.budget = heat_fixture(2, Q(0))
        self.addCleanup(FP.configure, workers=FP.configure())
        FP.configure(workers=1)
        plate = [cell['index'][0] for cell in self.grid['cells']]
        self.owners = dict(zip(self.geometry._face_ids, self.geometry._incidence, strict=True))
        self.inner = {fid for fid, linked in self.owners.items() if len(linked) == 2}
        self.contact = {fid for fid in self.inner if len({plate[i] for i, _ in self.owners[fid]}) == 2}
        self.cell_ids = [cell['cell_id'] for cell in self.grid['cells']]

    def _project_and_verify(self, result, old_combined, walls=None):
        with native_projection._project(
            result, self.geometry, cell_ids=self.cell_ids,
            enthalpy_j=old_combined, capacity_j_k=[CAPACITY]*8, source_w=[0.]*8,
            duration_s=DT, state_id='s0', absolute_residual_target=Q(HIS.TARGET),
            budget=self.budget,
        ) as proj_owner:
            projected, _ = proj_owner.value
            meta = projected['metadata']
            arrays = dict(
                input_enthalpy_j=np.asarray(old_combined, dtype=np.float64),
                input_capacity_j_k=np.asarray([CAPACITY]*8, dtype=np.float64),
                input_source_w=np.zeros(8, dtype=np.float64),
                enthalpy_j=np.asarray(projected['arrays']['enthalpy_j'], dtype=np.float64),
                temperature_k=np.asarray(projected['arrays']['temperature_k'], dtype=np.float64),
            )
            restored_equations(projected, self.geometry, walls or {}, DT, self.budget)
            return meta, arrays

    def test_exact_signed_delta_allows_sound_cell_just_past_background_range(self):
        # Uniform background B = 3000 J (1000 K). Cell 0 has Hmid = 0 and a tiny negative split delta
        # (Etr slightly below B by 1 ULP), pushing issued slightly below B while (issued - delta) == B.
        bg = [3000.]*8
        combined = list(bg)
        combined[0] = math.nextafter(3000., 0.)
        delta = [Q(e) - Q(b) for e, b in zip(combined, bg, strict=True)]
        self.assertLess(delta[0], 0)
        layers = F.Layers(frozenset(self.contact), combined, {}, background=bg, delta=delta)
        with F.advance(
            self.geometry, bg, [CAPACITY]*8, DT, [0.]*8, {}, conductivity=1.,
            absolute_residual_target=HIS.TARGET, budget=self.budget, _layers=layers,
        ) as owner:
            result, _ = owner.value
            meta, _ = self._project_and_verify(result, combined)
            self.assertIn('layer_loaded_enthalpy_j', meta)
            self.assertIn('layer_split_delta_j', meta)

    def test_zero_delta_cell_outside_background_range_is_refused_despite_warm_combined_cell(self):
        # Background B is uniform 3000 J (1000 K), while cell 4 carries a large positive Hmid = +600 J
        # (Etr[4] = 3600 J). A move that pushes cell 5 above 3000 J with delta[5] == 0 MUST be refused
        # against the B hull [1000, 1000] even though 3010/3 < 3600/3.
        bg = [3000.]*8
        combined = [3000.]*8
        combined[4] = 3600.
        delta = [Q(0)]*8
        # Pick an inner face between cell 4 and cell 5 (same plate, not closed).
        fid_45 = next(fid for fid, owners in self.owners.items()
                      if len(owners) == 2 and {owners[0][0], owners[1][0]} == {4, 5})
        sign = 1 if self.owners[fid_45][0][0] == 4 else -1
        moves = {fid_45: Q(sign * 10)}
        layers = F.Layers(frozenset(self.contact), combined, moves, background=bg, delta=delta)
        with self.assertRaises(LayersOutside) as ctx:
            with F.advance(
                self.geometry, bg, [CAPACITY]*8, DT, [0.]*8, {}, conductivity=1.,
                absolute_residual_target=HIS.TARGET, budget=self.budget, _layers=layers,
            ):
                pass
        self.assertIn(5, ctx.exception.cells)

    def test_legacy_snapshot_without_layer_split_metadata_stays_readable(self):
        old = [3000.]*4 + [3300.]*4
        with F.advance(
            self.geometry, old, [CAPACITY]*8, DT, [0.]*8, {}, conductivity=1.,
            absolute_residual_target=HIS.TARGET, budget=self.budget,
        ) as owner:
            result, _ = owner.value
            meta, _ = self._project_and_verify(result, old)
            self.assertNotIn('layer_loaded_enthalpy_j', meta)
            self.assertNotIn('layer_split_delta_j', meta)

    def test_readback_refuses_tampered_out_of_range_combined_enthalpy(self):
        # Background B is uniform 3000 J (1000 K), while cell 4 carries +600 J layer heat (combined 3600 J).
        # Tampering zero-delta cell 1 to 3001 J stays inside combined [3000, 3600] but leaves B [3000, 3000].
        bg = [3000.]*8
        combined = list(bg)
        combined[4] = 3600.
        delta = [Q(e) - Q(b) for e, b in zip(combined, bg, strict=True)]
        layers = F.Layers(frozenset(self.contact), combined, {}, background=bg, delta=delta)
        with F.advance(
            self.geometry, bg, [CAPACITY]*8, DT, [0.]*8, {}, conductivity=1.,
            absolute_residual_target=HIS.TARGET, budget=self.budget, _layers=layers,
        ) as owner:
            result, _ = owner.value
            with native_projection._project(
                result, self.geometry, cell_ids=self.cell_ids,
                enthalpy_j=combined, capacity_j_k=[CAPACITY]*8, source_w=[0.]*8,
                duration_s=DT, state_id='s0', absolute_residual_target=Q(HIS.TARGET),
                budget=self.budget,
            ) as proj_owner:
                projected, _ = proj_owner.value
                tampered = dict(
                    metadata=dict(projected['metadata'],
                                  exact_corrected_enthalpy_j=list(projected['metadata']['exact_corrected_enthalpy_j'])),
                    arrays=dict(projected['arrays'],
                                enthalpy_j=list(projected['arrays']['enthalpy_j']),
                                temperature_k=list(projected['arrays']['temperature_k'])),
                )
                tampered['metadata']['exact_corrected_enthalpy_j'][1] = _enc(Q(3001))
                tampered['arrays']['enthalpy_j'][1] = 3001.
                tampered['arrays']['temperature_k'][1] = 3001. / CAPACITY
                with self.assertRaisesRegex(ValueError, 'leaves original loaded bounds'):
                    restored_equations(tampered, self.geometry, {}, DT, self.budget)


class MovingRepresentedSplitAndHistory(unittest.TestCase):
    """Moving group preparation, wall response, background and share bounds, and naming."""

    def setUp(self):
        self.grid, self.geometry, _, _, _ = heat_fixture(2, Q(0))
        self.cell_ids = [cell['cell_id'] for cell in self.grid['cells']]
        self.owners = dict(zip(self.geometry._face_ids, self.geometry._incidence, strict=True))
        plate = [cell['index'][0] for cell in self.grid['cells']]
        self.inner = [fid for fid, linked in self.owners.items() if len(linked) == 2]
        self.contact_faces = [fid for fid in self.inner if len({plate[i] for i, _ in self.owners[fid]}) == 2]
        self.wall_face = next(fid for fid in self.inner if fid not in self.contact_faces)

    def _values(self, enthalpy, capacity=None):
        return dict(
            enthalpy_j=list(enthalpy),
            capacity_j_k=[CAPACITY]*len(enthalpy) if capacity is None else list(capacity),
            source_w=[0.]*len(enthalpy),
        )

    def test_moving_prepare_uses_hmid_and_builds_closed_and_l_plus_p_without_second_solve(self):
        c0, c1 = self.cell_ids[0], self.cell_ids[1]
        # Htr differs from Hmid (k != 0): prepare MUST split with Hmid, never Htr.
        state = _moving_state(
            self.cell_ids,
            htr={c0: 50},
            hmid={c0: 30},
            hfinal_l={c0: 20},
            flows={self.contact_faces[0]: 10},
            p_faces={self.wall_face: -4},
            dp={c0: -4, c1: 4},
            closed_faces=(self.wall_face,),
            contacts=(self.contact_faces[0],),
        )
        values = self._values([3030.] + [3000.]*7)
        with mock.patch.object(contact_layer, 'step', side_effect=AssertionError('must not re-solve moving layer')):
            loaded, layers, _ = contact_history.prepare(
                state, self.cell_ids, values, ROCK['duration_s'], ROCK['conductivity'],
                ROCK['heat_capacity'], boundary={},
            )
        self.assertEqual(loaded[0], 3000.)
        self.assertEqual(layers.closed, frozenset({self.contact_faces[0], self.wall_face}))
        self.assertEqual(layers.moves[self.contact_faces[0]], Q(10))
        self.assertEqual(layers.moves[self.wall_face], Q(-4))
        self.assertEqual(layers.background, loaded)
        self.assertEqual(layers.delta[0], Q(0))

    def test_point3_refuses_non_positive_background_or_post_dp_floor_before_solve(self):
        c0 = self.cell_ids[0]
        # Case A: B_loaded <= 0
        state_a = _moving_state(self.cell_ids, hmid={c0: 3000}, hfinal_l={c0: 3000}, contacts=(self.contact_faces[0],))
        with self.assertRaises(contact_history.Unresolved) as ctx_a:
            contact_history.prepare(
                state_a, self.cell_ids, self._values([3000.]*8), ROCK['duration_s'],
                ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
            )
        self.assertEqual(set(ctx_a.exception.reasons), {'grp-0'})

        # Case B: low * C_real + delta + min(0, Hfinal - DP) <= 2**-1075 (with Dirichlet boundary lowering low)
        state_b = _moving_state(
            self.cell_ids, hmid={c0: 0}, hfinal_l={c0: -10}, dp={c0: 20},
            contacts=(self.contact_faces[0],),
        )
        # B_loaded = 3000 -> 1000 K, but Dirichlet boundary sets 10 K -> low * 3 = 30 J, Hfinal - DP = -30 J -> 0 <= 2**-1075!
        ext_face = next(fid for fid, owners in self.owners.items() if len(owners) == 1)
        with self.assertRaises(contact_history.Unresolved) as ctx_b:
            contact_history.prepare(
                state_b, self.cell_ids, self._values([3000.]*8), ROCK['duration_s'],
                ROCK['conductivity'], ROCK['heat_capacity'],
                boundary={ext_face: ('temperature', 10.)},
            )
        self.assertEqual(set(ctx_b.exception.reasons), {'grp-0'})

        # Case C: zero-capacity cell with non-zero moving anomaly
        state_c = _moving_state(self.cell_ids, hmid={c0: 1}, hfinal_l={c0: 1}, contacts=(self.contact_faces[0],))
        with self.assertRaises(contact_history.Unresolved) as ctx_c:
            contact_history.prepare(
                state_c, self.cell_ids, self._values([3000.]*8, capacity=[0.] + [CAPACITY]*7),
                ROCK['duration_s'], ROCK['conductivity'], ROCK['heat_capacity'],
                boundary={},
            )
        self.assertEqual(set(ctx_c.exception.reasons), {'grp-0'})

    def test_point4_refuses_non_positive_remaining_background_after_heat(self):
        c0 = self.cell_ids[0]
        state = _moving_state(self.cell_ids, hmid={c0: 100}, hfinal_l={c0: 200}, contacts=(self.contact_faces[0],))
        _, _, finish = contact_history.prepare(
            state, self.cell_ids, self._values([3100.] + [3000.]*7), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        # Issued[0] = 200.0 > 0, but remaining_bg = 200 - 200 = 0 <= 2**-1075 -> MUST refuse via Unresolved!
        with self.assertRaises(contact_history.Unresolved) as ctx:
            finish([200.] + [3000.]*7)
        self.assertEqual(set(ctx.exception.reasons), {'grp-0'})

    def test_range_check_two_refuses_joint_share_outside_birth_range(self):
        c0 = self.cell_ids[0]
        # Two contacts sharing c0: c0 birth range [1000, 1100], c1 birth range [1000, 1100].
        # Each share alone is +180 J (+60 K -> 1060 K in [1000, 1100]), but together +360 J (+120 K -> 1120 K > 1100 K)!
        c1 = dict(
            plates=['L', 'R2'],
            layer=dict(kind='trench', T_L=_enc(Q(1000)), T_R=_enc(Q(1100)),
                       T_low=_enc(Q(1000)), T_high=_enc(Q(1100))),
            shares=[{c0: _enc(Q(180))}, {}],
        )
        state = _moving_state(
            self.cell_ids, hmid={c0: 100}, hfinal_l={c0: 180}, extra_contact=c1,
            contacts=(self.contact_faces[0],),
        )
        _, _, finish = contact_history.prepare(
            state, self.cell_ids, self._values([3100.] + [3000.]*7), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        with self.assertRaises(contact_history.Unresolved) as ctx:
            finish([3360.] + [3000.]*7)
        self.assertEqual(set(ctx.exception.reasons), {'grp-0'})

    def test_range_check_two_refuses_uncovered_collar_share_and_missing_exact_inputs(self):
        c0, collar = self.cell_ids[0], self.cell_ids[4]
        # 1. Collar share in Hfinal alone (not in plate shares) MUST be refused unless share_bounds_k covers it.
        state_uncovered = _moving_state(
            self.cell_ids, hmid={c0: 30}, hfinal_l={c0: 30}, hfinal_extra={collar: 600},
            contacts=(self.contact_faces[0],),
        )
        _, _, finish_u = contact_history.prepare(
            state_uncovered, self.cell_ids, self._values([3030.] + [3000.]*7), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        with self.assertRaises(contact_history.Unresolved) as ctx_u:
            finish_u([3030., 3000., 3000., 3000., 3600., 3000., 3000., 3000.])
        self.assertEqual(set(ctx_u.exception.reasons), {'grp-0'})

        # 2. Collar share with share_bounds_k: passes inside bounds, refuses outside bounds.
        state_in = _moving_state(
            self.cell_ids, hmid={c0: 30}, hfinal_l={c0: 30}, hfinal_extra={collar: 150},
            share_bounds_k={collar: (1000, 1100)}, contacts=(self.contact_faces[0],),
        )
        _, _, finish_in = contact_history.prepare(
            state_in, self.cell_ids, self._values([3030.] + [3000.]*7), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        finish_in([3030., 3000., 3000., 3000., 3150., 3000., 3000., 3000.])

        state_out = _moving_state(
            self.cell_ids, hmid={c0: 30}, hfinal_l={c0: 30}, hfinal_extra={collar: 600},
            share_bounds_k={collar: (1000, 1100)}, contacts=(self.contact_faces[0],),
        )
        _, _, finish_out = contact_history.prepare(
            state_out, self.cell_ids, self._values([3030.] + [3000.]*7), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        with self.assertRaises(contact_history.Unresolved):
            finish_out([3030., 3000., 3000., 3000., 3600., 3000., 3000., 3000.])

        # 3. Missing exact capacity_j_k or birth_temperature_k MUST be refused (no projected fallback).
        for missing_key in ('capacity_j_k', 'birth_temperature_k'):
            with self.subTest(missing_key=missing_key):
                state_m = _moving_state(
                    self.cell_ids, hmid={c0: 30}, hfinal_l={c0: 30},
                    contacts=(self.contact_faces[0],), **{missing_key: {}},
                )
                _, _, finish_m = contact_history.prepare(
                    state_m, self.cell_ids, self._values([3030.] + [3000.]*7), ROCK['duration_s'],
                    ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
                )
                with self.assertRaises(contact_history.Unresolved):
                    finish_m([3030.] + [3000.]*7)

        # 4. Mixed-origin birth_temperature_k (1050 K + 180/3 = 1110 K > 1100 K) MUST be refused.
        state_mix = _moving_state(
            self.cell_ids, hmid={c0: 30}, hfinal_l={c0: 180},
            birth_temperature_k={c0: 1050}, contacts=(self.contact_faces[0],),
        )
        _, _, finish_mix = contact_history.prepare(
            state_mix, self.cell_ids, self._values([3030.] + [3000.]*7), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        with self.assertRaises(contact_history.Unresolved):
            finish_mix([3180.] + [3000.]*7)

        # 5. Exact producer capacity_j_k (3 + 1/7 J/K > mesh 3.0) admits 100*(3 + 1/7) J at the upper edge;
        #    using the smaller mesh capacity 3.0 would falsely refuse it.
        exact_cap = Q(22, 7)
        edge_share = 100 * exact_cap
        state_cap = _moving_state(
            self.cell_ids, hmid={c0: 30}, hfinal_l={c0: edge_share},
            capacity_j_k={c0: exact_cap}, contacts=(self.contact_faces[0],),
        )
        _, _, finish_cap = contact_history.prepare(
            state_cap, self.cell_ids, self._values([3030.] + [3000.]*7), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        finish_cap([3000. + float(edge_share)] + [3000.]*7)

    def test_mixed_static_contact_beside_moving_group_does_not_fail_check_two(self):
        # A fixed contact and a disjoint moving group in the same state: Range Check 2 inspects
        # moving_total_hfinal only, so fixed-contact cells without moving capacity_j_k pass cleanly.
        cf_s, cf_m = self.contact_faces[0], self.contact_faces[1]
        s_l, s_r = (self.cell_ids[idx] for idx, _ in self.owners[cf_s])
        m_l = self.cell_ids[self.owners[cf_m][0][0]]
        static_pair = contact_layer.birth(Q(1), Q(1000), Q(1100), low=Q(1000), high=Q(1100))
        static_pair.update(
            age=0, mixed=False, contact=[cf_s, 1], face_id=cf_s,
            cells_L=[[s_l, _enc(Q(100000)), cf_s, 1]],
            cells_R=[[s_r, _enc(Q(100000)), cf_s, -1]],
            h_by_cell={s_l: _enc(Q(0)), s_r: _enc(Q(0))},
            d_L=_enc(Q(0)), d_R=_enc(Q(0)), error_j=_enc(Q(0)), reference_j=_enc(Q(0)),
        )
        state = _moving_state(
            self.cell_ids, hmid={m_l: 0}, hfinal_l={}, contacts=(cf_m,),
        )
        state['active']['static-0'] = static_pair
        big_cap = 1e14
        combined = [1000. * big_cap] * 8
        combined[self.cell_ids.index(s_r)] = 1100. * big_cap
        _, _, finish = contact_history.prepare(
            state, self.cell_ids, self._values(combined, capacity=[big_cap] * 8), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        after = finish(combined)
        self.assertIn('grp-0', after['active'])
        self.assertIn('static-0', after['active'])

    def test_commit_replaces_thermal_shares_and_keeps_signed_reservoir_holdings(self):
        left, right = self.cell_ids[:2]
        stocks = {'finite-stock:a': Q(-17, 3), 'finite-stock:b': Q(5, 7)}
        state = _moving_state(
            self.cell_ids, htr={left: 30, **stocks}, hmid={left: 30},
            hfinal_l={left: 60}, hfinal_r={right: -30}, contacts=(self.contact_faces[0],),
        )
        lineage = {'origin': {node: dict(retained_j=_enc(heat), retained_error_j=_enc(Q(0)), mixing_error_j=None)
                              for node, heat in stocks.items()}}
        record = state['active']['grp-0']
        record['basal_by_lineage'] = lineage
        loaded, _, finish = contact_history.prepare(
            state, self.cell_ids, self._values([3030., 3300.] + [3000.]*6), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        self.assertEqual(loaded, [3000., 3300.] + [3000.]*6)
        history = contact_history.committed(finish([3060., 3270.] + [3000.]*6), 'choice', 'heat')
        group = history['active']['grp-0']
        self.assertEqual({node: _q(heat) for node, heat in group['h_by_cell'].items()},
                         {left: 60, right: -30, **stocks})
        self.assertEqual(group['basal_by_lineage'], lineage)
        self.assertEqual(record['h_by_cell'][left], _enc(30))

    def test_committed_history_selects_one_transport_and_heat_ledger(self):
        key = contact_history.KEY
        plan = {key: 'parent', 's8-disposition': 'choice'}
        transport = dict(s8_layer_binding=dict(parent_state_id='parent', disposition_id='choice'))
        state = _moving_state(self.cell_ids, hmid={self.cell_ids[0]: 30}, contacts=(self.contact_faces[0],))
        _, _, finish = contact_history.prepare(
            state, self.cell_ids, self._values([3030.] + [3000.]*7), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        after = finish([3000.]*8)
        current = {key: contact_history.committed(after, 'choice', 'heat')}
        self.assertNotIn('exchange', state)
        self.assertNotIn('exchange', after)
        self.assertEqual(current[key]['groups']['grp-0']['Hmid'], state['groups']['grp-0']['Hmid'])
        select = contact_history.authenticate
        select('parent', plan, transport, current, 'heat')
        with self.assertRaisesRegex(ValueError, 'parent'):
            select('other', plan, transport, current, 'heat')
        with self.assertRaisesRegex(ValueError, 'transport'):
            select('parent', plan, {}, current, 'heat')
        with self.assertRaisesRegex(ValueError, 'exchange'):
            select('parent', plan, transport, current, 'other')
        with self.assertRaisesRegex(ValueError, 'exchange'):
            select('parent', plan, transport, {key: after}, 'heat')
        select('parent', plan, {}, {key: dict(active={}, retired={}, sources=[])}, 'heat')
        select(None, {}, {}, {}, 'heat')

    def test_rwall_updates_after_heat_and_subtracts_for_trench_only_never_ridge(self):
        c0, c1 = self.cell_ids[0], self.cell_ids[1]
        for kind in ('trench', 'ridge'):
            with self.subTest(kind=kind):
                state = _moving_state(
                    self.cell_ids, kind=kind, t_l=1000, t_r=1100,
                    t_new=1050 if kind == 'ridge' else None,
                    hmid={c0: 30}, hfinal_l={c0: 60},
                    rpre={c0: 15}, dp={c0: 5, c1: -5},
                    contacts=(self.contact_faces[0],),
                )
                # Background at c0 is 3015 J (1005 K = birth 1000 K + Rpre 15 J / 3).
                # After heat, issued[0] = 3070 J -> remaining_bg = 3010 J = birth 3000 + Rpost 10 J!
                _, _, finish = contact_history.prepare(
                    state, self.cell_ids, self._values([3045.] + [3000.]*7), ROCK['duration_s'],
                    ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
                )
                after = finish([3070.] + [3000.]*7)
                grp = after['active']['grp-0']
                self.assertEqual(grp['Rwall'][c0], _enc(Q(10)))
                self.assertEqual(grp['Rwall'][c1], _enc(Q(5)))
                self.assertEqual(grp['h_by_cell'], {c0: _enc(Q(60))})
                self.assertNotIn('background_j', after)
                # Trench subtracts Rpre/Rpost -> offset is 0 K; ridge never subtracts Rwall -> offset is 5 K!
                d_l = _q(grp['layers']['c0']['d_L'])
                self.assertEqual(d_l, Q(0) if kind == 'trench' else Q(5))

        # Ridge with Rpre = 0 and nonzero DP -> Rpost = -15 J; remaining_bg = 2985 J (995 K):
        # trench would subtract Rpost (-15) -> 0 K, ridge MUST NOT subtract Rpost -> 5 K!
        state_ridge_post = _moving_state(
            self.cell_ids, kind='ridge', t_l=1000, t_r=1100, t_new=1050,
            hmid={c0: 30}, hfinal_l={c0: 60}, rpre={}, dp={c0: 15, c1: -15},
            contacts=(self.contact_faces[0],),
        )
        _, _, finish_rp = contact_history.prepare(
            state_ridge_post, self.cell_ids, self._values([3030.] + [3000.]*7), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        after_rp = finish_rp([3045.] + [3000.]*7)
        self.assertEqual(_q(after_rp['active']['grp-0']['layers']['c0']['d_L']), Q(5))

        # Prior interval's d_L maximum (12 K) MUST be preserved when current offsets are smaller.
        state_prior = _moving_state(
            self.cell_ids, kind='trench', t_l=1000, t_r=1100, d_l_prior=12,
            hmid={c0: 30}, hfinal_l={c0: 60}, contacts=(self.contact_faces[0],),
        )
        _, _, finish_p = contact_history.prepare(
            state_prior, self.cell_ids, self._values([3030.] + [3000.]*7), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        after_p = finish_p([3060.] + [3000.]*7)
        self.assertEqual(_q(after_p['active']['grp-0']['layers']['c0']['d_L']), Q(12))

        # An older save has no offsets for its first interval. The second must not start a history without them.
        state_prior['active']['grp-0']['age'] = 2
        _, _, finish_p = contact_history.prepare(
            state_prior, self.cell_ids, self._values([3030.] + [3000.]*7), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        self.assertNotIn('offset_history', finish_p([3060.] + [3000.]*7)['active']['grp-0']['layers']['c0'])

    def test_moving_naming_blames_implicated_moving_group_on_unplaced_and_outside(self):
        c0 = self.cell_ids[0]
        state = _moving_state(
            self.cell_ids, hmid={c0: 30}, hfinal_l={c0: 60},
            flows={self.contact_faces[0]: 10}, closed_faces=(self.wall_face,),
            contacts=(self.contact_faces[0],),
        )
        with self.assertRaises(contact_history.Unresolved) as ctx_u:
            with contact_history.naming(state['active'], self.cell_ids, groups=state['groups']):
                raise LayersUnplaced([self.wall_face])
        self.assertEqual(set(ctx_u.exception.reasons), {'grp-0'})

        with self.assertRaises(contact_history.Unresolved) as ctx_o:
            with contact_history.naming(state['active'], self.cell_ids, groups=state['groups']):
                raise LayersOutside([0], [self.contact_faces[0]])
        self.assertEqual(set(ctx_o.exception.reasons), {'grp-0'})

    def test_signed_ordinary_wall_moves_pass_real_advance_projection_and_restore(self):
        # End-to-end moving prepare -> F.advance -> native_projection -> checkpoint_consumer -> finish
        # with both positive and negative P (W/dX/dI) face moves on inner faces.
        c0, c1 = self.cell_ids[0], self.cell_ids[1]
        inner_list = sorted(set(self.inner) - {self.contact_faces[0]})
        f_pos, f_neg = inner_list[0], inner_list[1]
        pos_owners = [self.cell_ids[idx] for idx, _ in self.owners[f_pos]]
        neg_owners = [self.cell_ids[idx] for idx, _ in self.owners[f_neg]]
        dp = {}
        for cell, sign in zip(pos_owners, (1, -1), strict=True):
            dp[cell] = dp.get(cell, 0) + sign * 6
        for cell, sign in zip(neg_owners, (1, -1), strict=True):
            dp[cell] = dp.get(cell, 0) - sign * 4
        # Background spans [1000 K, 1100 K] ([3000, 3300] J) with intermediate 3150 J cells so
        # both positive and negative P transfers stay strictly inside the background range.
        cf = self.contact_faces[0]
        cf_cells = [self.cell_ids[idx] for idx, _ in self.owners[cf]]
        state = _moving_state(
            self.cell_ids, kind='trench', t_l=1000, t_r=1100,
            hmid={cf_cells[0]: 30, cf_cells[1]: -20},
            hfinal_l={cf_cells[0]: 20}, hfinal_r={cf_cells[1]: -10},
            rpre={c0: 12}, dp=dp, flows={cf: 10}, p_faces={f_pos: 6, f_neg: -4},
            closed_faces=(f_pos,), contacts=(cf,),
        )
        combined = [3150.] * 8
        combined[0] = 3000.
        combined[7] = 3300.
        # Avoid putting P on the extremal cells 0 and 7 if they aren't interior to [3000, 3300]:
        for idx, cid in enumerate(self.cell_ids):
            if cid in dp:
                combined[idx] = 3150.
        # Keep at least one 3000 J cell and one 3300 J cell outside dp.
        free = [i for i, cid in enumerate(self.cell_ids) if cid not in dp and cid not in cf_cells]
        combined[free[0]], combined[free[-1]] = 3000., 3300.
        combined[self.cell_ids.index(cf_cells[0])] = 3180.
        combined[self.cell_ids.index(cf_cells[1])] = 3130.
        old_bg, layers, finish = contact_history.prepare(
            state, self.cell_ids, self._values(combined), ROCK['duration_s'],
            ROCK['conductivity'], ROCK['heat_capacity'], boundary={},
        )
        budget = WorkBudget(1 << 30)
        with F.advance(
            self.geometry, old_bg, [CAPACITY]*8, DT, [0.]*8, {},
            conductivity=ROCK['conductivity'],
            absolute_residual_target=HIS.TARGET, budget=budget, _layers=layers,
        ) as owned:
            result, _ = owned.value
            with native_projection._project(
                result, self.geometry, cell_ids=self.cell_ids,
                enthalpy_j=combined, capacity_j_k=[CAPACITY]*8, source_w=[0.]*8,
                duration_s=DT, state_id='s0', absolute_residual_target=Q(HIS.TARGET),
                budget=budget,
            ) as proj_owner:
                projected, _ = proj_owner.value
                restored_equations(projected, self.geometry, {}, DT, budget)
                after = finish(projected['arrays']['enthalpy_j'])
                self.assertNotIn('background_j', after)
                expected_c0 = Q(12) - Q(dp.get(c0, 0))
                self.assertEqual(_q(after['active']['grp-0']['Rwall'].get(c0, _enc(0))), expected_c0)
                if c1 in dp:
                    self.assertEqual(_q(after['active']['grp-0']['Rwall'].get(c1, _enc(0))), -Q(dp[c1]))


if __name__ == '__main__':
    unittest.main()
