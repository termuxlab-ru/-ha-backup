import unittest

import android_background as bg


class ScheduleTests(unittest.TestCase):
    def simulate(self, pause=0, duration=1):
        now = 0
        calls = []

        def sleep(seconds):
            nonlocal now, pause
            now += seconds + pause
            pause = 0

        def probe():
            nonlocal now
            calls.append(now)
            now += duration

        missed, worst = bg.schedule(probe, lambda line: None, clock=lambda: now, sleep=sleep)
        return missed, worst, calls

    def test_on_time(self):
        self.assertEqual(self.simulate(), (0, 1, list(range(60, 601, 60))))

    def test_sleep_does_not_trigger_bulk_retry(self):
        self.assertEqual(self.simulate(186), (3, 136, list(range(240, 601, 60))))
        self.assertEqual(self.simulate(650), (10, 600, []))

    def test_slow_transfer_is_late(self):
        self.assertEqual(self.simulate(duration=16)[:2], (10, 16))

    def test_virtual_day(self):
        now = 0
        calls = []

        def advance(seconds):
            nonlocal now
            now += seconds

        result = bg.schedule(lambda: calls.append(now), lambda _: None, count=96,
                             interval=900, tolerance=60, clock=lambda: now, sleep=advance)
        self.assertEqual(result, (0, 0))
        self.assertEqual(calls, list(range(900, 86401, 900)))
