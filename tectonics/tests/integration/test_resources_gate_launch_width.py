"""#126: a pool's launch width under a core booking or ceiling counts the machine's free cores, not the booking's."""
import unittest

from atlas_shared.machine import resources_gate as RG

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


if __name__ == '__main__':
    unittest.main()
