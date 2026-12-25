"""jarvis.pricealert: "tell me if Nvidia drops below 130" (2026-12-25). A made-up Equity state, a fake
request and a fake clock; the real agent, the real data folder, boxes and the screen are not touched."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import catalog, commands, control_gate, extras, guardian, idlereplay, split
from jarvis import pricealert as P

from test_extras_wiring import app_with_extras, decide  # noqa: E402

T0 = 1_798_200_000.0


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now, self.shown, self.game, self.held, self.idle, self.away = T0, [], False, None, 0.0, False
        # (price, seconds the quote is older than the agent's round, freshness) by symbol
        self.stocks = {"NVDA": ("Nvidia", 140.0), "ITC": ("ITC", 300.0), "HDFCBANK": ("HDFC Bank", 1600.0),
                       "HDFCLIFE": ("HDFC Life", 700.0), "M&M": ("Mahindra & Mahindra", 3300.0),
                       "BAJFINANCE": ("Bajaj Finance", 900.0), "META": ("Meta Platforms", 600.0)}
        self.fresh, self.lag, self.made_ago, self.down, self.splits = "delayed", 600.0, 300.0, False, {}
        self.asked = []

        def hold(text, owner=True, **kw):
            if self.held not in (None, owner):
                return
            self.held = owner
            self.shown.append(text)

        hooks = SimpleNamespace(
            app=SimpleNamespace(is_away=lambda: self.away, held_by=lambda: self.held), busy=lambda: False,
            is_gaming=lambda: self.game, show=lambda text, **kw: self.shown.append(text), show_until_input=hold)
        self.hooks = hooks
        self.saved = Path(tmp.name) / "state.json"                  # the agent's own save
        self.save()
        guardian.enable({"equity_file": str(self.saved)}, get=self.get)
        self.addCleanup(guardian.disable)
        for p in (mock.patch.object(P, "FILE", Path(tmp.name) / "pricealerts.json"),
                  mock.patch.object(P, "clock", lambda: self.now),
                  mock.patch.object(P, "_start"),                       # the test looks itself
                  mock.patch("jarvis.chats._full_screen", lambda: False),
                  mock.patch.object(idlereplay, "idle_input_seconds", lambda: self.idle)):
            p.start()
            self.addCleanup(p.stop)
        P.enable({}, hooks=hooks)
        self.addCleanup(P.stop)

    def state(self, saved=False):
        """What /api/state serves; saved=True: the agent's file, which alone keeps the splits."""
        made = self.now - self.made_ago
        stocks = [{"symbol": sym, "name": name, **({"splits": self.splits[sym]} if saved and sym in self.splits else {}),
                   "now": {"at": iso(made - self.lag), "freshness": self.fresh, "price": price}}
                  for sym, (name, price) in self.stocks.items()]
        us = [s for s in stocks if s["symbol"] in ("NVDA", "META")]
        bench = {"symbol": "^NSEI", "name": "Nifty 50",
                 "now": {"at": iso(made - self.lag), "freshness": self.fresh, "price": 24000.0}}
        return {"generated_at": iso(made), "markets": {
            "india": {"currency": "INR", "stocks": [s for s in stocks if s not in us], "benchmark": bench},
            "us": {"currency": "USD", "stocks": us}}}

    def get(self, url, **kw):
        self.asked.append(url)
        if self.down:
            raise ConnectionError("no agent")
        st = self.state()
        return SimpleNamespace(status_code=200, json=lambda: st)

    def save(self):
        """The agent's own file, as its round leaves it."""
        self.saved.write_text(json.dumps(self.state(saved=True)), encoding="utf-8")

    def price(self, sym, value):
        self.stocks[sym] = (self.stocks[sym][0], value)

    def say(self, text):
        got = P.match(text)
        self.assertIsNotNone(got, text)
        out = P.plan(*got).run()
        return getattr(out, "box", out)

    def later(self, seconds=900.0):
        self.now += seconds
        self.shown.clear()
        P.tick()
        return "\n".join(getattr(x, "box", x) for x in self.shown)


def want(way, value=None, pct=None, stock="nvidia"):
    return ("price_alert", {"do": "set", "stock": stock, "way": way, "value": value, "pct": pct})


class Words(Base):
    SET = {
        "tell me if Nvidia drops below 130": want("below", 130.0),
        "Hey Jarvis, tell me if Nvidia drops below $130.": want("below", 130.0),
        "let me know when Nvidia goes under one hundred thirty": want("below", 130.0),
        "alert me if Nvidia's share price falls to 132.50 dollars": want("below", 132.5),
        "tell me when ITC goes above 310": want("above", 310.0, stock="itc"),
        "tell me when ITC crosses rs 3,400": want("above", 3400.0, stock="itc"),
        "when ITC is above 310 rupees, tell me": want("above", 310.0, stock="itc"),
        "tell me if HDFC Bank falls 5 percent": want("below", pct=5.0, stock="hdfc bank"),
        "tell me if HDFC Bank goes up by 2.5%": want("above", pct=2.5, stock="hdfc bank"),
        "notify me when Meta rises two point five percent": want("above", pct=2.5, stock="meta"),
        "tell me if Nvidia drops below one thirty": want("below", 130.0),
        "tell me if Nvidia drops below one hundred and thirty": want("below", 130.0),
        "tell me if Nvidia drops below one oh five": want("below", 105.0),
        "tell me when ITC goes above three ten": want("above", 310.0, stock="itc"),
        "tell me when ITC goes above fourteen fifty rupees": want("above", 1450.0, stock="itc"),
        "tell me when Nifty goes above twenty five thousand two hundred": want("above", 25200.0, stock="nifty"),
        "tell me if Tesla falls below 200": want("below", 200.0, stock="tesla"),
        "set a price alert if Mahindra & Mahindra drops below three thousand": want(
            "below", 3000.0, stock="mahindra and mahindra"),
    }
    OTHER = {"what price alerts do I have": ("price_alert", {"do": "list"}),
             "show my stock alerts": ("price_alert", {"do": "list"}),
             "do I have any price alerts": ("price_alert", {"do": "list"}),
             "stop all price alerts": ("price_alert", {"do": "stop", "stock": "", "all": True}),
             "cancel my price alerts": ("price_alert", {"do": "stop", "stock": "", "all": True}),
             "stop the price alert": ("price_alert", {"do": "stop", "stock": "", "all": False}),
             "stop the Nvidia alert": ("price_alert", {"do": "stop", "stock": "nvidia", "all": False}),
             "delete the price alert on HDFC Bank": ("price_alert", {"do": "stop", "stock": "hdfc bank",
                                                                     "all": False})}
    # These go where they went before.
    NOT = ["tell me when Claude is done", "tell me when the shortlist is up on this page",
           "tell me when this page changes", "tell me when the download finishes", "turn it down below 50",
           "turn the volume down below 50", "tell me when the volume goes above 50",
           "tell me if the battery drops below 20", "tell me if my battery falls below 20 percent",
           "tell me if my credit drops below 5 dollars", "tell me when it goes above 5",
           "tell me if the price drops below 500", "tell me if the price goes below 500 on this page",
           "tell me when the temperature goes above 40", "remind me to sell if Nvidia drops below 130",
           "set a timer for 5 minutes", "tell me when 5 minutes are over", "stop the timer",
           "stop the alarm", "stop the timer alert", "stop all alerts", "stop the alert",
           "did Nvidia drop below 130", "is Nvidia below 130", "don't tell me if Nvidia drops below 130",
           "tell me if Nvidia drops below 130 and then close Brave", "tell me if Nvidia drops",
           "tell me if Nvidia drops below one thirty thousand", "tell me if Nvidia drops below one two",
           "tell me if Nvidia drops below 1 30", "tell me if HDFC Bank falls one thirty percent", "tell me if Nvidia drops below 130 for 10 minutes",
           "what alerts do I have", "how are my stocks", "any news on Nvidia", "Nvidia drops below 130",
           "tell me when the time is past 5", "tell me when the clock is past 5",
           "tell me when ITC goes above 3:10", "tell me if Nvidia drops below 1:30"]

    def test_words(self):
        for t, got in {**self.SET, **self.OTHER}.items():
            self.assertEqual(P.match(t), got, t)
        for t in self.NOT:
            self.assertIsNone(P.match(t), t)

    def test_no_other_rule_or_module_takes_the_words_and_others_keep_theirs(self):
        mods = [m for m in extras.modules() if m is not P and hasattr(m, "_on")]
        with mock.patch.object(extras, "_on", True):
            for m in mods:
                p = mock.patch.object(m, "_on", True)
                p.start()
                self.addCleanup(p.stop)
            for t in [*self.SET, *self.OTHER]:
                self.assertIsNone(commands.match(t, "model"), t)
                got = extras.match(t, None)
                self.assertEqual(got and got[0], "price_alert", t)
            for t in self.NOT:
                got = commands.match(t, "model") or extras.match(t, None)
                self.assertNotEqual(got and got[0], "price_alert", t)
            self.assertEqual(extras.match("tell me when Claude is done", None)[0], "chats")
            self.assertEqual(extras.match("tell me when the shortlist is up on this page", None)[0], "page_watch")
            self.assertEqual(extras.match("remind me in 5 minutes to check Nvidia", None)[0], "timer")

    def test_two_hearings(self):
        t = "tell me if Nvidia drops below 130"
        self.assertEqual(P.match(t, "tell me if Nvidia drops below $130"), want("below", 130.0))
        self.assertEqual(P.match(t, "tell me if in video drops below 130"), want("below", 130.0))
        self.assertIs(P.match(t, "tell me if Nvidia drops below 113"), False)
        self.assertIs(P.match(t, "tell me if ITC drops below 130"), False)
        self.assertIsNone(P.match(t, "don't tell me if Nvidia drops below 130"))
        self.assertIsNone(P.match(t, "how was the pretty account"))

    def test_the_app_runs_it_without_claude(self):
        a, mod = app_with_extras()
        with mock.patch.object(extras, "_on", True):
            entry = decide(a, mod, "tell me if Nvidia drops below 130")
        a.brain.decide.assert_not_called()
        self.assertEqual(entry["tool"], "price_alert")

    def test_wired(self):
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.pricealert"], P.ACTIONS)
        self.assertIsNone(control_gate.tool("price_alert", {"do": "set"}, feature=True))
        app = SimpleNamespace(cfg={"commands": {}}, _extras_on=lambda: True, _local_lanes=lambda w: None)
        with mock.patch.object(extras, "_on", True):
            self.assertIsNone(split._local(app, "tell me if Nvidia drops below 130", None, None, True))


class Setting(Base):
    def test_the_box_says_the_level_the_price_and_its_time(self):
        out = self.say("tell me if HDFC Bank falls 5 percent")
        at = f"{datetime.fromtimestamp(T0 - 900).astimezone():%H:%M, %d %b}"
        self.assertEqual(out, "I'll tell you when HDFC Bank falls 5%, to \u20b91,520.00.\n"
                              f"Now \u20b91,600.00 ({at}, delayed).\n"
                              "Once only; the alert ends by itself after 90 days.")
        self.assertIn("goes below $130.00", self.say("tell me if Nvidia drops below 130"))
        self.assertIn("goes above \u20b925,000.00", self.say("tell me when Nifty goes above 25000"))

    def test_true_already_is_said_and_not_set(self):
        self.assertIn("Nvidia is already below $150.00: $140.00", self.say("tell me if Nvidia drops below 150"))
        self.assertIn("ITC is already above", self.say("tell me when ITC goes above 290"))
        self.assertEqual(P._alerts, [])

    def test_names(self):
        self.assertIn("doesn't follow Tesla", self.say("tell me if Tesla falls below 200"))
        self.assertIn("Equity page", self.say("tell me if ITC Hotels falls below 100"))
        self.assertIn("HDFC Bank or HDFC Life?", self.say("tell me if HDFC drops below 100"))
        self.assertIn("Did you mean HDFC Bank?", self.say("tell me if HDFC Bonk drops below 100"))
        self.assertEqual(P._alerts, [])
        for text, name in (("tell me if invidia drops below 100", "Nvidia"),
                           ("tell me if M and M drops below 100", "Mahindra & Mahindra"),
                           ("tell me if Mahindra drops below 90", "Mahindra & Mahindra")):
            self.assertIn(f"when {name} goes", self.say(text))

    def test_an_old_or_missing_price_sets_nothing(self):
        t = "tell me if Nvidia drops below 130"
        self.made_ago = P.OLD_S + 60
        self.assertIn("prices are old", self.say(t))
        self.made_ago, self.lag = 300.0, P.OLD_S + 60                 # open market, a stuck quote
        self.assertIn("price for it is old", self.say(t))
        self.lag, self.fresh = 3 * 86400, "last close"                # a weekend's close is fine
        self.assertIn("I'll tell you", self.say(t))
        P._alerts.clear()
        self.lag = 8 * 86400
        self.assertIn("price for it is old", self.say(t))
        self.lag, self.fresh = 600.0, "unavailable"
        self.assertIn("no price for it", self.say(t))
        self.down = True                                             # and no saved state
        self.saved.unlink()
        self.assertEqual(self.say(t), "I haven't set a price alert: the equity agent isn't running.")
        self.assertEqual(P._alerts, [])

    def test_twenty_at_most_and_the_same_one_once(self):
        for i in range(P.MAX_ALERTS):
            self.say(f"tell me if Nvidia drops below {100 + i}")
        self.assertEqual(self.say("tell me if Nvidia drops below 90"), P.FULL)
        self.assertIn("I'll tell you", self.say("tell me if Nvidia drops below 100"))
        self.assertEqual(len(P._alerts), P.MAX_ALERTS)


class Watching(Base):
    def test_fires_once_and_ends(self):
        self.say("tell me if Nvidia drops below 130")
        self.price("NVDA", 130.0)                                    # at it is not below it
        self.assertEqual(self.later(), "")
        self.price("NVDA", 128.4)
        out = self.later()
        at = f"{datetime.fromtimestamp(self.now - 900).astimezone():%H:%M, %d %b}"
        self.assertEqual(out, f"Nvidia is below $130.00.\nPrice $128.40 at {at} (delayed).\nThe alert is done.")
        self.assertEqual((P._alerts, self.later()), ([], ""))
        self.assertNotRegex(out, r"(?i)\b(buy|sell)\b")

    def test_a_percent_from_the_price_when_set(self):
        self.say("tell me if HDFC Bank falls 5 percent")
        self.price("HDFCBANK", 1521.0)
        self.assertEqual(self.later(), "")
        self.price("HDFCBANK", 1520.0)
        out = self.later()
        self.assertIn("HDFC Bank fell 5% from \u20b91,600.00.", out)
        self.assertIn("Your level: \u20b91,520.00.", out)

    def test_never_on_a_stale_price_and_he_is_told_once(self):
        self.say("tell me if Nvidia drops below 130")
        self.price("NVDA", 100.0)
        self.made_ago = 6 * 3600
        self.assertEqual(self.later(), "")                           # not yet: a restart or a slow round
        out = self.later(P.BLIND_S)
        self.assertIn("I can't check your price alerts on Nvidia: the equity agent's prices are old", out)
        self.assertEqual(self.later(P.BLIND_S), "")                  # once
        self.assertEqual(len(P._alerts), 1)
        self.made_ago = 300.0
        self.assertIn("Nvidia is below", self.later())

    def test_the_agent_not_answering(self):
        self.say("tell me if Nvidia drops below 130")
        self.down = True
        self.price("NVDA", 100.0)     # not in its save
        self.later()
        self.later(P.BLIND_S)                                        # its save is old from here
        out = self.later(P.BLIND_S)
        self.assertIn("the equity agent's prices are old", out)
        self.assertNotIn("is below", out)
        self.saved.unlink()
        P._alerts[0]["told"] = False
        self.assertIn("the equity agent isn't running", self.later())

    def test_a_split_ends_it_instead_of_firing(self):
        self.say("tell me if HDFC Bank falls 5 percent")
        self.price("HDFCBANK", 800.0)
        self.now += 2 * 86400
        self.splits["HDFCBANK"] = [[datetime.fromtimestamp(self.now).date().isoformat(), 2.0]]
        self.save()
        self.assertNotIn("splits", json.dumps(self.state()))         # the served answer has none
        out = self.later()
        self.assertIn("shares were split", out)
        self.assertNotIn("fell", out)
        self.assertEqual(P._alerts, [])

    def test_a_split_the_day_after_a_us_close_read_in_ist(self):
        """The agent writes times in IST: a US close (21:00 UTC) already reads as the next day there,
        which is the day the split takes effect."""
        ist = timezone(timedelta(hours=5, minutes=30))
        with mock.patch(f"{__name__}.iso", lambda t: datetime.fromtimestamp(t, ist).isoformat()):
            close = T0 + 9 * 3600                                    # T0 is 12:00 UTC
            self.now, self.fresh = close + self.lag + self.made_ago, "last close"
            self.save()
            self.say("tell me if Nvidia drops below 130")
            self.now += 86400
            self.splits["NVDA"] = [[datetime.fromtimestamp(close + 86400, timezone.utc).date().isoformat(), 10.0]]
            self.price("NVDA", 14.0)
            self.save()
            out = self.later()
        self.assertIn("shares were split", out)
        self.assertNotIn("is below", out)

    def test_no_firing_while_the_saved_file_cannot_be_read(self):
        self.say("tell me if Nvidia drops below 130")
        self.saved.write_text("{half a fi", encoding="utf-8")
        with mock.patch.object(P.E, "_saved", side_effect=AssertionError("read before it was needed")):
            self.assertEqual(self.later(), "")                       # level not reached: not read
        self.price("NVDA", 120.0)
        self.assertEqual(self.later(), "")
        self.assertEqual(len(P._alerts), 1)
        out = self.later(P.BLIND_S)
        self.assertIn("I can't check your price alerts on Nvidia: the equity agent's saved file", out)
        self.assertNotIn("is below", out)
        self.save()
        self.assertIn("Nvidia is below $130.00.", self.later())

    def test_ninety_days(self):
        self.say("tell me if Nvidia drops below 130")
        self.price("NVDA", 100.0)
        self.assertIn("ended: the 90 days are over", self.later(P.KEEP_DAYS * 86400))
        self.assertEqual(P._alerts, [])

    def test_survives_a_restart(self):
        self.say("tell me if Nvidia drops below 130")
        P.stop()
        self.assertEqual(P._alerts, [])
        P.enable({}, hooks=self.hooks)
        P.start(self.hooks)
        self.price("NVDA", 120.0)
        self.assertIn("Nvidia is below", self.later())
        self.assertEqual(json.loads(Path(P.FILE).read_text(encoding="utf-8")), {"alerts": [], "notes": []})

    def test_the_list_and_stop(self):
        self.assertEqual(self.say("what price alerts do I have"), P.NONE)
        self.assertEqual(self.say("stop the Nvidia alert"), P.NONE)
        self.say("tell me if Nvidia drops below 130")
        self.say("tell me if HDFC Bank falls 5 percent")
        out = self.say("what price alerts do I have")
        self.assertIn("2 price alerts:\n1. Nvidia, below $130.00; now $140.00", out)
        self.assertIn("2. HDFC Bank, a 5% fall to \u20b91,520.00; now \u20b91,600.00", out)
        self.assertIn("90 days left", out)
        self.down = True
        self.saved.unlink()
        self.assertIn("can't check: the equity agent isn't running", self.say("what price alerts do I have"))
        self.assertIn("Which one: Nvidia, HDFC Bank?", self.say("stop the price alert"))
        self.assertIn("no price alert on Itc", self.say("stop the ITC price alert"))     # no save to name it from
        self.save()
        self.assertIn("no price alert on ITC", self.say("stop the ITC price alert"))
        self.assertEqual(self.say("stop the Nvidia alert"), "OK, I stopped the alert: Nvidia, below $130.00.")
        self.assertEqual(len(P._alerts), 1)
        self.say("stop all price alerts")
        self.assertEqual(json.loads(Path(P.FILE).read_text(encoding="utf-8"))["alerts"], [])

    def test_the_news_waits_out_a_game_and_stays_until_he_is_back(self):
        self.say("tell me if Nvidia drops below 130")
        self.price("NVDA", 120.0)
        self.game = True
        self.assertEqual(self.later(), "")
        self.game, self.idle = False, 3600.0
        self.assertIn("Nvidia is below", self.later())
        self.assertEqual(self.held, P.OURS)
        self.assertEqual(self.later(), "")                           # still up
        P.stop()                                                     # a restart: the box is gone
        self.held = None
        P.enable({}, hooks=self.hooks)
        self.assertIn("Nvidia is below", self.later())
        self.held, self.idle = None, 0.0                             # his key closed it
        self.assertEqual(self.later(), "")
        self.assertEqual(P._notes, [])

    def test_another_held_box_is_left_alone(self):
        self.say("tell me if Nvidia drops below 130")
        self.price("NVDA", 120.0)
        self.held = True
        self.assertEqual(self.later(), "")
        self.held = None
        self.assertIn("Nvidia is below", self.later())

    def test_no_thread_without_an_alert(self):
        with mock.patch.object(P, "_start", REAL_START), mock.patch.object(P.threading, "Thread") as thread:
            P.start(self.hooks)
            thread.assert_not_called()
            self.say("tell me if Nvidia drops below 130")
            thread.assert_called_once()


REAL_START = P._start

if __name__ == "__main__":
    unittest.main()
