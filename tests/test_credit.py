"""The Claude credit count and its low-credit note (design note: "give me a text
warning when only $2 or $3 remains in my Claude API"). Never the owner's real file."""
import datetime
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import commands, credit


def usage(i=1000, cached=10000, written=0, out=100):
    return SimpleNamespace(input_tokens=i, cache_read_input_tokens=cached,
                           cache_creation_input_tokens=written, output_tokens=out)


class CreditTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch.object(credit, "FILE", Path(tmp.name) / "credit.json")
        p.start()
        self.addCleanup(p.stop)

    def test_cost_at_haiku_prices(self):
        # 1000 in, 10000 cached, 100 out: 0.1 + 0.1 + 0.05 per million = $0.00025
        self.assertAlmostEqual(credit.cost(usage()), 0.00025)

    def test_nothing_until_a_balance_is_set(self):
        credit.charge(usage())
        self.assertIsNone(credit.remaining())
        self.assertIsNone(credit.warning())
        self.assertFalse(credit.FILE.exists())

    def test_the_last_day_of_the_credit(self):
        def says(y, m, d, h=10):
            return credit.warning(now=datetime.datetime(y, m, d, h).timestamp())
        self.assertIsNone(says(2027, 1, 1))                       # no date set: nothing
        self.addCleanup(setattr, credit.spend, "credit_ends", credit.spend.credit_ends)
        credit.spend.credit_ends = "2027-01-02"
        self.assertIsNone(says(2026, 12, 26))                     # 7 days left: not yet
        self.assertIn("in 6 days, on 2 January", says(2026, 12, 27))
        self.assertIsNone(says(2026, 12, 27, 20))                 # once a day
        self.assertIn("tomorrow", says(2027, 1, 1))
        self.assertIn("today", says(2027, 1, 2))
        self.assertIsNone(says(2027, 1, 3))
        credit.spend.credit_ends = "2 Jan"
        self.assertIsNone(says(2027, 1, 2, 12))                   # not a date: nothing

    def test_the_last_day_comes_from_the_settings(self):
        self.addCleanup(setattr, credit.spend, "credit_ends", credit.spend.credit_ends)
        self.addCleanup(credit.spend.disable)
        d = Path(credit.FILE).parent
        for cfg, end in (({"credit_ends": "2027-01-02"}, "2027-01-02"), ({}, ""), (None, "")):
            credit.spend.enable(cfg, ledger=d / "l", state=d / "s", command_log=d / "c")
            self.assertEqual(credit.spend.credit_ends, end)

    def test_count_down_and_warn_once_per_dollar_or_3_hours(self):
        credit.set_balance(3.2)
        for _ in range(10):
            credit.charge(usage(i=0, cached=0, out=50_000))       # 10 x $0.025 = $0.25
        self.assertAlmostEqual(credit.remaining(), 2.95, places=6)
        note = credit.warning(now=1000.0)
        self.assertIn("$2.95 of Claude credit left", note)
        self.assertIn("platform.claude.com", note)
        self.assertIsNone(credit.warning(now=1100.0))           # not on every command
        credit.set_balance(1.9)                                   # below the next dollar
        self.assertIsNotNone(credit.warning(now=1200.0))
        self.assertIsNone(credit.warning(now=1300.0))
        self.assertIsNotNone(credit.warning(now=1300.0 + credit.WARN_EVERY_S))

    def test_plenty_left_says_nothing(self):
        credit.set_balance(40)
        self.assertIsNone(credit.warning())

    def test_ran_out(self):
        err = Exception("Error code: 400 - Your credit balance is too low to access the "
                        "Anthropic API. Please go to Plans & Billing to upgrade or purchase "
                        "credits.")
        self.assertTrue(credit.out_of_credit(err))
        self.assertFalse(credit.out_of_credit(TimeoutError("slow network")))
        credit.mark_empty()
        self.assertIn("empty_at", credit._load())
        # The box line comes from jarvis.spend's pause (off here; test_spend checks it),
        # not from a second copy in credit.py (review 2026-11-18).
        self.assertEqual(credit.note(now=10_000.0), (None, False))
        credit.clear_empty()
        self.assertNotIn("empty_at", credit._load())

    def test_the_spoken_phrases(self):
        for said, want in [
                ("Hey Jarvis, my Claude credit is 87 dollars.", ("credit", {"set": "87.00"})),
                ("my cloud credit is $87.50", ("credit", {"set": "87.50"})),
                ("set my Claude balance to 12 dollars and 5 cents", ("credit", {"set": "12.05"})),
                ("How much Claude credit is left?", ("credit", {})),
                ("what's my claude balance", ("credit", {}))]:
            self.assertEqual(commands.match(said, "model"), want, said)
        self.assertIsNone(commands.match("play the music", "model"))

    def test_the_action(self):
        from jarvis import tools
        t = tools.Tools.__new__(tools.Tools)
        self.assertIn("don't know your Claude balance", t.plan("credit", {}).run())
        self.assertIn("$87.50", t.plan("credit", {"set": "87.50"}).run())
        self.assertIn("About $87.50", t.plan("credit", {}).run())

    def test_shown_after_a_command_only(self):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a._pending = None
        a._flash = mock.Mock()
        a._credit_note({"outcome": "done"})
        a._flash.assert_not_called()                 # tests and dry runs: off
        a.credit_check = True
        credit.set_balance(1.5)
        a._credit_note({"outcome": "ignored"})        # a false wake: nothing
        a._flash.assert_not_called()
        a._credit_note({"outcome": "done"})
        self.assertIn("$1.50", a._flash.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
