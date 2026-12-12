"""#126: a pool's launch width under a core booking or ceiling counts the machine's free cores, not the booking's."""
import os
import unittest
from unittest import mock

from atlas_shared.execution import budgets as R
from atlas_shared.machine import resources_gate as RG
from atlas_shared.machine import resources_monitor as MON
from atlas_tectonics._private.integration.parallel import interface_worker_selection as IWS
from atlas_tectonics.integration.parallel import selection as SEL

GIB = 1 << 30


def _machine(busy, physical=8):
    return {'physical_cores': physical, 'logical_cpus': 2*physical, 'busy_cores': busy, 'load_percent': 0.0,
            'available_bytes': 24*GIB, 'total_bytes': 32*GIB}


def _width(busy, environ, physical=8):
    machine = _machine(busy, physical)
    chosen = RG.setting(machine, environ)
    real, RG.os.environ = RG.os.environ, environ     # run_cores reads the booking from the environment
    try:
        return RG.launch_width(machine, chosen, 256 << 20)
    finally:
        RG.os.environ = real


class LaunchWidth(unittest.TestCase):
    def test_other_work_on_the_machine_does_not_empty_a_booking(self):
        # 8 cores, 1.712 busy with other work: 6.8 are free, so four booked cores keep their three workers
        self.assertEqual(_width(1.712, {RG.BOOKED: '4'}), 3)
        self.assertEqual(_width(1.712, {RG.SETTING: 'adaptive,cores=4'}), 3)

    def test_the_booking_is_still_a_ceiling_and_a_busy_machine_still_steps_down(self):
        self.assertEqual(_width(0.0, {RG.BOOKED: '4'}), 3)
        self.assertEqual(_width(5.5, {RG.BOOKED: '4'}), 2)      # 8-5 = 3 free: the parent and two workers
        self.assertEqual(_width(7.9, {RG.BOOKED: '4'}), 1)      # never below one

    def test_without_a_booking_the_width_is_unchanged(self):
        self.assertEqual(_width(1.712, {}), 5)                  # 8-1.212 = 6.8 free: the parent and five workers
        self.assertEqual(_width(0.0, {}), 7)

    def test_select_composed_and_automatic_resources_use_available_cores(self):
        parent = {'real_peak_bytes': 0, 'logical_peak_bytes': 0}
        series = {'median_percent': 0.0}
        for env, busy, iws_expected, auto_ok, auto_workers in (
            ({RG.BOOKED: '4'}, 1.712, 3, True, 3),
            ({RG.SETTING: 'adaptive,cores=4'}, 1.712, 3, True, 3),
            ({RG.BOOKED: '4'}, 5.5, 2, True, 2),
            ({RG.BOOKED: '4'}, 7.9, 1, False, 0),
        ):
            machine = _machine(busy)
            self.assertAlmostEqual(RG.available_cores(machine, 4), min(4, RG.free_cores(machine, 8)))
            with mock.patch.dict(os.environ, env, clear=False), \
                 mock.patch.object(MON, 'reading', return_value=machine), \
                 mock.patch.object(MON, 'load_series', return_value=series):
                os.environ.pop(RG.BOOKED if RG.BOOKED not in env else RG.SETTING, None)
                decision = IWS.select_composed(parent=parent, logical_budget_bytes=32*GIB)
                self.assertEqual(decision['chosen'], iws_expected)

                probe = SEL._Automatic()
                probe.policy = SEL.InterfaceParallelPolicy(mode='auto', workers=4, stage='ale', child_bytes=320 << 20)
                probe.budget = R.WorkBudget(32*GIB, max_predicate_work_units=1 << 40)
                probe.workers = 4
                self.assertIs(probe._resources(), auto_ok)
                if auto_ok:
                    self.assertEqual(probe.workers, auto_workers)
                else:
                    self.assertEqual(probe.decision['gates'][0]['value']['workers'], auto_workers)


if __name__ == '__main__':
    unittest.main()
