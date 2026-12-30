"""Bit-exact wall-restart persistence for Interior and contact_history (#138)."""
import copy
from fractions import Fraction as Q
import json
import math
import unittest

import numpy as np

from atlas_tectonics._private.integration.heat import (
    contact_history,
    contact_interior,
    contact_later_far_walls as fw,
)
from atlas_tectonics._private.integration.heat.contact_layer import DURATION
from atlas_tectonics._private.integration.heat.contact_mixing import StockLimits
from .test_contact_later_far_walls import _record
from .test_contact_warmed import CENTRE, FAR, HIGH, LOW, POWER
from .test_moving_heat_split import CAPACITY, ROCK, _moving_state


def _json_roundtrip(obj):
    return json.loads(json.dumps(obj))


def _make_interior(scale=1.0):
    """Build a real Interior backed by a single 5x5x5x3 world array and node views."""
    step = np.array([150e3, 150e3, 150e3], dtype=float)
    middle = tuple(float(c) for c in CENTRE)
    coords = [m + s * np.array([-1.0, -0.5, 0.0, 0.5, 1.0]) for m, s in zip(middle, step, strict=True)]
    gx, gy, gz = np.meshgrid(*coords, indexing='ij')
    x = (gx - middle[0]) / step[0]
    y = (gy - middle[1]) / step[1]
    z = (gz - middle[2]) / step[2]
    turn, left = -2.99e-6 * scale, (-2.99e-6 + 68.039 / 6191e3) * scale
    mean = np.where(y < 0, left, turn) * gx
    wave = np.array([0.0, 1.0, -1.4, 1.0, 0.0])[np.rint((z + 1.0) * 2.0).astype(int)]
    world = np.stack((
        -40.0 * scale * (1.0 - x) * (1.0 - z * z) * (1.0 - y * y),
        scale * (14.0 * (1.0 - np.abs(y)) + mean / scale * np.abs(y) + 4.0 * wave * np.abs(y)),
        np.zeros_like(x),
    ), axis=-1) / float(DURATION)
    obj = object.__new__(contact_interior.Interior)
    obj.middle = middle
    obj.step = step
    obj._world = world
    obj.nodes = contact_interior._node_views(world)
    obj.power = np.full((2, 2, 2), POWER, dtype=float)
    return obj


def _sample_limits(*, stock_k=Q(25, 2)):
    return StockLimits(
        plates=(Q(300, 1), Q(1400, 1)),
        rock=(Q(290, 1), Q(1425, 2)),
        stocks={'s0': (Q(310, 1), Q(1300, 1)), 's1': (Q(400, 1), Q(1200, 1))},
        outlets={'s0': (Q(315, 1), Q(1290, 1))},
        stock_k=stock_k,
        sides={'s0': 0, 's1': 1},
    )


def _sample_stock(*, with_returned=True):
    swing = {'s0': (Q(-1, 3), Q(2, 7)), 's1': (Q(0, 1), Q(5, 11))}
    return (swing, (Q(3, 13), Q(7, 17)) if with_returned else None)


class WallRestartHistoryTests(unittest.TestCase):
    def test_opposite_turns_in_prepare_after_reopening_the_first_prefix(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from . import test_contact_prefix as fixture
        from atlas_tectonics._private.integration.heat import contact_left_out, contact_prefix, contact_score

        case = fixture.LeftOut()
        # Right plate turns -a, then a-w. Only the exact trajectory can retain -w.
        a, w = case.A, case.TINY / 10
        case.TINY = w-a
        first, second = _make_interior(), _make_interior(.87)
        with (patch.object(fixture, 'collar', side_effect=[first, first, second]),
              patch.object(contact_prefix, 'prepare', wraps=contact_prefix.prepare) as calls):
            birth = case.prepare()
            trial = calls.call_args.args[1]
            wall = contact_history.encode_wall_restart(prior_interiors=(first,), turns=trial.outside.turns,
                                                       prior_travel=trial.rock.top)
            prefix, why = contact_prefix.assess(birth, {(None, 'cell', 'a'): dict(mesh=contact_score.Term(Q(0)))}, Q(0), {})
            self.assertIsNone(why)
            saved = dict(wall_restart=wall, prefix=prefix, segment=calls.call_args.kwargs['graph']['trajectory']['segments'][0])
            live = case.prepare(2, prefix)
        self.assertTrue(live['before'])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'birth.json'
            path.write_bytes(fixture.canonical_json(fixture._plain_json(saved)))
            opened = json.loads(path.read_bytes())
        history = contact_history.restore_wall_restart(opened)
        args, kwargs = calls.call_args
        trial = args[1]
        trial.rock.sheet.stages[0] = history.prior_interiors[0]
        trial.prior_travel = history.prior_travel
        trial.outside.turns = (*history.turns, history.turns[-1]+float(a-w))
        self.assertEqual(trial.outside.turns[-1], 0.)
        kwargs['graph']['trajectory']['segments'][0] = opened['segment']
        kwargs['previous'] = opened['prefix']
        with patch.object(contact_left_out, '_stage', wraps=contact_left_out._stage) as stage:
            reopened = contact_prefix.prepare(*args, **kwargs)
        self.assertEqual([call.args[2][1] for call in stage.call_args_list], [-a, a-w])
        self.assertEqual(reopened['before'], live['before'])
        self.assertEqual(reopened['rows'], live['rows'])

    def test_interior_bit_exact_roundtrip_and_midplanes(self):
        orig = _make_interior(scale=1.13)
        orig.power[0, 0, 0] = -0.0
        orig.power[1, 0, 1] = math.ldexp(1.0, -1050)

        saved = _json_roundtrip(orig.to_saved())
        restored = contact_interior.Interior.from_saved(saved)
        self.assertIsInstance(restored, contact_interior.Interior)
        self.assertEqual(restored.middle, orig.middle)
        self.assertTrue(np.array_equal(restored.step, orig.step))
        self.assertTrue(np.array_equal(restored._world, orig._world))
        self.assertTrue(np.array_equal(restored.nodes, orig.nodes))
        self.assertTrue(np.array_equal(restored.power, orig.power))
        self.assertEqual(float(restored.power[0, 0, 0]).hex(), '-0x0.0p+0')
        self.assertEqual(float(restored.power[1, 0, 1]).hex(), math.ldexp(1.0, -1050).hex())

        mx, my, mz = orig.middle
        dx, dy, dz = orig.step
        pts_x = np.array([mx - dx, mx - 0.37 * dx, mx, mx + 0.61 * dx, mx + dx])
        pts_y = np.array([my - dy, my, my + 0.5 * dy, my + dy])
        pts_z = np.array([mz - dz, mz, mz + 0.25 * dz, mz + dz])
        gx, gy, gz = np.meshgrid(pts_x, pts_y, pts_z, indexing='ij')
        self.assertTrue(np.array_equal(restored.rock(gx, gy, gz, 0.5), orig.rock(gx, gy, gz, 0.5)))
        for lower in np.ndindex(2, 2, 2):
            flags = tuple(bool(b) for b in lower)
            r_u, r_du, r_p = restored.sample(gx, gy, gz, lower=flags)
            o_u, o_du, o_p = orig.sample(gx, gy, gz, lower=flags)
            self.assertTrue(np.array_equal(r_u, o_u))
            self.assertTrue(np.array_equal(r_du, o_du))
            self.assertTrue(np.array_equal(r_p, o_p))

        self.assertAlmostEqual(contact_interior._endless(restored).past, 0.1)

    def test_wall_restart_roundtrip_and_later_trial_kwargs(self):
        st0 = _make_interior(scale=1.0)
        st1 = _make_interior(scale=0.87)
        turns = (0.0, -2.99e-6, -5.98e-6 + 1e-12)
        travel = 136.078125

        for limits in (None, _sample_limits(stock_k=Q(25, 2)), _sample_limits(stock_k=None)):
            for stock in (None, _sample_stock(with_returned=True), _sample_stock(with_returned=False)):
                for before in (None, 42.125):
                    enc = contact_history.encode_wall_restart(
                        prior_interiors=(st0, st1),
                        turns=turns,
                        prior_travel=travel,
                        prior_limits=limits,
                        prior_stock=stock,
                        before=before,
                    )
                    restored = contact_history.restore_wall_restart({'wall_restart': _json_roundtrip(enc)})
                    self.assertIsInstance(restored, contact_history.WallRestartHistory)
                    self.assertEqual(len(restored.prior_interiors), 2)
                    for got_st, want_st in zip(restored.prior_interiors, (st0, st1), strict=True):
                        self.assertTrue(np.array_equal(got_st.nodes, want_st.nodes))
                        self.assertTrue(np.array_equal(got_st.power, want_st.power))
                    self.assertEqual(tuple(v.hex() for v in restored.turns), tuple(v.hex() for v in turns))
                    self.assertEqual(restored.prior_travel.hex(), travel.hex())
                    self.assertEqual(restored.prior_limits, limits)
                    self.assertEqual(restored.prior_stock, stock)
                    self.assertEqual(restored.before, before)
                    self.assertEqual(
                        set(restored.later_trial_kwargs()),
                        {'prior_interiors', 'turns', 'prior_travel', 'prior_limits', 'prior_stock', 'before'},
                    )

    def test_later_beyond_warmed_bit_exact_parity(self):
        st0 = _make_interior(scale=1.0)
        st1 = _make_interior(scale=0.92)
        turns = (0.0, -2.99e-6, -5.98e-6)
        still = lambda *_: (0.0, 0.0, 0.0)
        rec = _record(age=1)
        enc = _json_roundtrip(contact_history.encode_wall_restart(
            prior_interiors=(st0,),
            turns=turns[:2],
            prior_travel=68.0,
        ))
        restored = contact_history.restore_wall_restart({'wall_restart': enc})
        live_b = fw.LaterBeyond(rec, st1, (st0,), turns=turns, plates=[still, still], entry_k=0.0)
        rt_b = fw.LaterBeyond(
            rec, st1, restored.prior_interiors,
            turns=(*restored.turns, turns[2]),
            plates=[still, still], entry_k=0.0,
        )
        for patch in (
            {'wall': 'x+', 'span_m': FAR, 'y_m': FAR},
            {'wall': 'y+', 'x_m': HIGH, 'z_m': FAR},
            {'wall': 'z+', 'span_m': LOW, 'y_m': FAR},
        ):
            self.assertEqual(rt_b.warmed(patch), live_b.warmed(patch))

    def test_prepare_finish_committed_preserves_wall_restart_on_opening_row(self):
        self.assertIsNone(contact_history.restore_wall_restart(None))
        st0 = _make_interior(scale=1.0)
        enc = contact_history.encode_wall_restart(
            prior_interiors=(st0,),
            turns=(0.0, -2.99e-6),
            prior_travel=68.0,
            prior_limits=_sample_limits(),
            prior_stock=_sample_stock(),
            before=1.5,
        )
        cell_ids = [f'c{i}' for i in range(4)]
        values = dict(enthalpy_j=[3030.] + [3000.] * 3, capacity_j_k=[CAPACITY] * 4, source_w=[0.] * 4)

        def make_state():
            return _moving_state(cell_ids, hmid={cell_ids[0]: 30}, hfinal_l={cell_ids[0]: 20})

        # Without wall_restart: existing save format stays untouched and restores as None.
        plain_state = make_state()
        plain_before = copy.deepcopy(plain_state)
        _, _, plain_finish = contact_history.prepare(
            plain_state, cell_ids, values, ROCK['duration_s'], ROCK['conductivity'], ROCK['heat_capacity'],
        )
        plain_after = contact_history.committed(plain_finish(values['enthalpy_j']), 'disp-1', 'heat-1')
        plain_rec = next(iter(plain_after['active'].values()))
        plain_row = next(iter(plain_rec['layers'].values()))
        self.assertNotIn('wall_restart', plain_row)
        self.assertIsNone(contact_history.restore_wall_restart(plain_row))
        self.assertEqual(plain_state, plain_before)

        # With wall_restart on one opening layer row: survives prepare -> finish -> committed.
        state = make_state()
        pid = next(iter(state['active']))
        cname = next(iter(state['active'][pid]['layers']))
        state['active'][pid]['layers'][cname]['wall_restart'] = copy.deepcopy(enc)
        _, _, finish = contact_history.prepare(
            state, cell_ids, values, ROCK['duration_s'], ROCK['conductivity'], ROCK['heat_capacity'],
        )
        after = contact_history.committed(finish(values['enthalpy_j']), 'disp-1', 'heat-1')
        row = _json_roundtrip(after['active'][pid]['layers'][cname])
        got = contact_history.restore_wall_restart(row)
        self.assertIsNotNone(got)
        self.assertEqual(got.prior_limits, _sample_limits())
        self.assertEqual(got.prior_stock, _sample_stock())
        self.assertEqual(got.before, 1.5)
        self.assertTrue(np.array_equal(got.prior_interiors[0].nodes, st0.nodes))


if __name__ == '__main__':
    unittest.main()
