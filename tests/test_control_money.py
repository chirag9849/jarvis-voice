"""Control mode on Sonnet (his choice of 23 Dec 2026), without a limit: he is told at every Rs 50."""
import time
import unittest
from unittest import mock

from jarvis import control_mode, control_talk as ct, spend

NOON = time.mktime((2026, 12, 23, 12, 0, 0, 0, 0, -1))


class EveryFifty(unittest.TestCase):
    def make(self, *lines, step=50.0):
        self.now = NOON
        return ct.Money(step, lambda: list(lines), lambda: self.now)

    def spend(self, m, rs):
        m.add(rs / spend._rate)
        return m.tell()

    def test_he_is_told_at_each_fifty_and_only_then(self):
        m = self.make()
        got = [self.spend(m, 10) for _ in range(11)]
        self.assertEqual([i for i, t in enumerate(got) if t], [4, 9])
        self.assertIn("\u20b950 spent so far", got[4])
        self.assertIn("\u20b9100 spent so far", got[9])

    def test_a_new_month_starts_again(self):
        m = self.make()
        self.spend(m, 45)
        self.now += 20 * 86400
        self.assertEqual(self.spend(m, 45), "")

    def test_off_and_a_ledger_that_cannot_be_read(self):
        self.assertEqual(self.spend(self.make(step=0), 500), "")
        m = ct.Money(50, mock.Mock(side_effect=OSError("gone")))
        with self.assertLogs("jarvis", "ERROR"):
            m.begin()
        self.assertTrue(self.spend(m, 51))

    def test_his_step(self):
        self.assertEqual(control_mode.DEFAULTS["remind_rs"], 50.0)


if __name__ == "__main__":
    unittest.main()
