"""Control mode on Sonnet (his choice of 23 Dec 2026), without a limit: he is told at every Rs 50."""
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import tests  # noqa: F401
from jarvis import control_brain as cb, control_live, control_mode, control_talk as ct, spend
from tests.test_control_talk import TalkBase, opens

SONNET = cb.MODELS["sonnet"]
NOON = time.mktime((2026, 12, 23, 12, 0, 0, 0, 0, -1))


def line(rs, at=NOON, purpose="control"):
    return {"ts": at, "usd": rs / spend._rate, "model": SONNET, "purpose": purpose, "api": "anthropic"}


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

    def test_it_goes_on_from_this_months_ledger(self):
        m = self.make(line(45), line(500, NOON - 40 * 86400), line(500, purpose="eyes"))
        self.assertIn("\u20b950 ", self.spend(m, 6))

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


class InASession(TalkBase):
    settings = {"switches": "model=sonnet"}

    def test_sonnet_goes_on_and_the_box_tells_him_once(self):
        self.begin()
        self.talk.money.add(120 / spend._rate)
        self.tell("get the calculator up", opens("calculator"))
        said = lambda: [c for c in self.box.calls if "\u20b9100 spent so far" in str(c)]
        self.until(said, "the reminder")
        self.tell("get paint up", opens("paint"))
        self.assertTrue(self.new("paint"))
        self.assertEqual({r["model"] for r in self.claude.requests}, {SONNET})
        self.assertEqual(len(said()), 1)

    def test_every_call_counts_and_no_sum_stops_him(self):
        self.begin()
        usage = SimpleNamespace(input_tokens=1000, output_tokens=100, cache_read_input_tokens=0,
                                cache_creation_input_tokens=0)
        before = self.talk.money._usd
        with mock.patch("jarvis.credit.charge"):
            paid = sum(self.talk._count(usage, m, w) for m in (SONNET, cb.MODEL) for w in (True, False))
        self.assertAlmostEqual(self.talk.money._usd - before, paid)
        self.app.control.month.add(10 * control_live.NOWAKE_RS_MONTH / spend.USD_TO_INR)
        self.assertTrue(self.talk._may_ask(False))


class Usual(TalkBase):
    def test_without_the_switch_it_is_haiku(self):
        self.begin()
        self.tell("get the calculator up", opens("calculator"))
        self.assertEqual({r["model"] for r in self.claude.requests}, {cb.MODEL})


if __name__ == "__main__":
    unittest.main()
