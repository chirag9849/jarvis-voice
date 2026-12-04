"""Jarvis reads sub-agent 04, Equity Intelligence (design note): "how are my
stocks", "brief me on India", "any news on Nvidia" -> its answer in the box, read-only,
never buy / sell.

Fakes only: a temp state.json (never the agent's real folder), a fake requests.get (no
network), a fake app (no mic, no models, no Claude, no windows).
"""
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from jarvis import brain, commands, equity, guardian

from test_stress_helpers import FakeBrain, make_app, quiet_logs

SURE_META = {"stock": 0.5, "personal": 0.99, "voice": 0.7, "echo": "voice", "strong": True,
             "unsure": False}
UNSURE_META = dict(SURE_META, stock=0.03, unsure=True)


def stock(sym, name, last, chg, news=()):
    return {"symbol": sym, "name": name, "last": last, "chg_pct": chg, "chg_7d_pct": 0.5,
            "news": list(news)}


def news(at, title, material=False, why="", impact="neutral"):
    return {"at": at, "title": title, "material": material, "why": why, "impact": impact}


STATE = {
    "generated_at": "2026-11-19T19:08:49+05:30",
    "markets": {
        "india": {
            "name": "India", "currency": "INR", "next_brief_at": "2026-11-20T18:30:00+05:30",
            "benchmark": {"name": "Nifty 50", "last": 25514.3, "chg_pct": 1.14, "chg_7d_pct": 0.85},
            "stocks": [
                stock("ITC", "ITC", 301.0, 1.48, [
                    news("2026-11-19T13:18:46+05:30",
                         "ITC share price tops â‚¹300-mark after 6-month gap"),
                    news("2026-11-19T08:28:35+05:30",
                         "ITC stock: Five upgrades in 30 days; time to buy? -")]),
                stock("M&M", "Mahindra & Mahindra", 3509.0, 4.46),
                stock("VBL", "Varun Beverages", 420.5, -0.95)],
            "brief": {"at": "2026-11-19T19:07:49+05:30",
                      "headline": "Nifty reclaims 25,500 as autos and banks lead",
                      "macro": ["x"],
                      "micro": [{"symbol": "M&M", "text": "Up 4.46% with the auto rally; the "
                                                          "move tracks the sector, not news."},
                                {"symbol": "VBL", "text": "Down 0.95% on profit taking after "
                                                          "a strong week."},
                                {"symbol": "ITC", "text": "Third line, never shown."}]}},
        "us": {
            "name": "US", "currency": "USD", "next_brief_at": "2026-11-20T05:00:00+05:30",
            "benchmark": {"name": "S&P 500 (SPY)", "last": 600.0, "chg_pct": -0.31},
            "stocks": [
                stock("NVDA", "Nvidia", 150.96, -2.89, [
                    news("2026-11-18T10:00:00+05:30", "Older, not material"),
                    news("2026-11-19T09:00:00+05:30",
                         "Nvidia slides as investigations line up; Is Nvidia Stock A Sell Now?",
                         True, "Investigations raise legal risk", "negative"),
                    news("2026-11-19T08:00:00+05:30", "UBS cuts target", True, "", "negative")]),
                stock("AMZN", "Amazon", 267.74, 3.82),
                stock("NFLX", "Netflix", 59.82, 0.23)],
            "brief": None}},
    "pings": []}


class FakeResponse:
    status_code = 200

    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class Case(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis_equity_"))
        self.saved = self.tmp / "state.json"
        self.calls = []
        self.served = None

    def tearDown(self):
        guardian.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_get(self, url, params=None, timeout=None):
        self.calls.append((url, timeout))
        if self.served is None:
            raise ConnectionError("refused")
        return FakeResponse(self.served)

    def on(self, served=STATE, saved=STATE):
        self.served = served
        if saved is not None:
            self.saved.write_text(json.dumps(saved), encoding="utf-8")
        guardian.enable({"state_file": str(self.tmp / "g.json"),
                         "ledger_file": str(self.tmp / "e.jsonl"),
                         "orchestrator_file": str(self.tmp / "o.json"),
                         "equity_file": str(self.saved)}, get=self.fake_get)

    def ask(self, args):
        return guardian.plan("stocks", args).run()


class PhraseTest(Case):
    OVERVIEW = ["How are my stocks today?", "how are my stocks", "Hey Jarvis, how are my stocks?",
                "portfolio update", "give me a portfolio update", "how's the market",
                "how is the market doing today", "stock market update", "how did my stocks do"]
    BRIEF = {"Brief me on India": "india", "brief me on the US market": "us",
             "what's the India brief": "india", "India market brief": "india",
             "give me the US brief": "us", "market brief": "", "brief me on the markets": ""}
    NEWS = {"Any news on Nvidia?": "NVDA", "what's happening with Nvidia": "NVDA",
            "any news on ITC": "ITC", "how is M&M doing": "M&M",
            "what's happening with m and m": "M&M", "any news about Mahindra": "M&M",
            "what's going on with Netflix stock": "NFLX", "invidia news": "NVDA",
            "any news on varun beverages": "VBL"}
    NOT = ["what's happening with the weather", "how is it doing", "any news on Tesla",
           "how is placement doing", "open google news", "what's next",
           "how are you doing", "play the news", "any news"]

    def test_phrases(self):
        self.on()
        for said in self.OVERVIEW:
            self.assertEqual(commands.match(said, "model"), ("stocks", {"ask": "overview"}), said)
        for said, mk in self.BRIEF.items():
            self.assertEqual(commands.match(said, "model"),
                             ("stocks", {"ask": "brief", "market": mk}), said)
        for said, sym in self.NEWS.items():
            self.assertEqual(commands.match(said, "model"),
                             ("stocks", {"ask": "news", "stock": sym}), said)
        for said in self.NOT:
            m = commands.match(said, "model")
            self.assertFalse(m and m[0] == "stocks", said)

    def test_news_names_need_the_watch_list(self):
        guardian.disable()          # nothing read: a news question goes to the model
        self.assertIsNone(commands.match("any news on nvidia", "model"))
        self.assertEqual(commands.match("how are my stocks", "model"),
                         ("stocks", {"ask": "overview"}))

    def test_a_declined_rule_lets_later_rules_try(self):
        self.on()
        self.assertEqual(commands.match("what's next"), ("guardian", {"ask": "next"}))
        self.assertEqual(commands.SAFETY_RULES, 11)


class AnswerTest(Case):
    def test_overview(self):
        self.on()
        self.assertEqual(self.ask({"ask": "overview"}).splitlines(), [
            "India: Nifty 50 +1.14%. Up most: Mahindra & Mahindra +4.46%. "
            "Down most: Varun Beverages −0.95%.",
            "US: S&P 500 (SPY) −0.31%. Up most: Amazon +3.82%. Down most: Nvidia −2.89%.",
            "Last close prices."])
        self.assertEqual(self.calls[-1], (equity.EQ_URL, equity.EQ_TIMEOUT_S))

    def test_brief_one_market_and_both(self):
        self.on()
        self.assertEqual(self.ask({"ask": "brief", "market": "india"}).splitlines(), [
            "India brief (19:07): Nifty reclaims 25,500 as autos and banks lead",
            "Mahindra & Mahindra: Up 4.46% with the auto rally.",
            "Varun Beverages: Down 0.95% on profit taking after a strong week."])
        self.assertEqual(self.ask({"ask": "brief", "market": "us"}),
                         "No US brief yet today. The next one is due Fri 05:00.")
        self.assertEqual(self.ask({"ask": "brief", "market": ""}).splitlines(), [
            "India (19:07): Nifty reclaims 25,500 as autos and banks lead",
            "US: no brief yet today."])

    def test_news_material_first_no_buy_sell(self):
        self.on()
        out = self.ask({"ask": "news", "stock": "NVDA"})
        self.assertEqual(out.splitlines(), [
            "Nvidia (NVDA): $150.96, −2.89% today (last close).",
            "• 19 Nov: Nvidia slides as investigations line up. Moves the stock: "
            "Investigations raise legal risk.",
            "• 19 Nov: UBS cuts target. Moves the stock."])
        itc = self.ask({"ask": "news", "stock": "ITC"})
        self.assertIn("₹301.00, +1.48%", itc)
        self.assertIn("tops ₹300-mark", itc)             # double-encoded title repaired
        for word in ("buy", "sell", "Buy", "Sell"):
            self.assertNotIn(word, out + itc)
        self.assertIn("Doesn't move the stock.", itc)

    def test_no_news(self):
        self.on()
        self.assertEqual(self.ask({"ask": "news", "stock": "AMZN"}).splitlines()[-1],
                         "No news on Amazon in the last few days.")

    def test_saved_copy_then_down(self):
        old = dict(STATE, generated_at=(datetime.now().astimezone() -
                                        timedelta(hours=1)).isoformat())
        self.on(served=None, saved=old)
        out = self.ask({"ask": "overview"})
        self.assertTrue(out.startswith("India: Nifty 50"), out)
        self.assertIn("may be out of date", out.splitlines()[-1])
        fresh = dict(STATE, generated_at=datetime.now().astimezone().isoformat())
        self.on(served=None, saved=fresh)
        self.assertNotIn("out of date", self.ask({"ask": "overview"}))
        self.saved.unlink()
        self.assertEqual(self.ask({"ask": "overview"}), equity.EQUITY_DOWN)
        self.assertEqual(equity.EQUITY_DOWN, "The equity agent isn't running.")

    def test_off(self):
        guardian.disable()
        self.assertEqual(equity.answer("overview"), equity.OFF)


class BrainTest(Case):
    def test_after_check_routes_other_wordings(self):
        self.on()
        self.assertEqual(brain.sanity_check("any news on nvidia", "web_search",
                                            {"query": "nvidia news"}),
                         ("stocks", {"ask": "news", "stock": "NVDA"}))
        self.assertEqual(brain.sanity_check("how's the market", "answer", {"text": "..."})[0],
                         "stocks")
        got = brain.sanity_check("what's the weather", "web_search", {"query": "weather"})
        self.assertNotEqual(got[0], "stocks")


class AppTest(Case):
    def app(self, brain_=None):
        a = make_app(self.tmp, brain=brain_)
        a._flash = mock.Mock()
        return a

    def test_the_box_shows_it_without_the_model_and_no_confirm(self):
        self.on()
        brain_ = FakeBrain()
        a = self.app(brain_)
        a.handle("Hey Jarvis, how are my stocks?", dict(SURE_META))
        self.assertEqual(brain_.calls, 0)
        text, kw = a._flash.call_args[0][0], a._flash.call_args[1]
        self.assertTrue(text.startswith("India: Nifty 50 +1.14%"), text)
        self.assertEqual(kw, {"reading": True, "full": True})

    def test_quiet_after_an_unsure_wake(self):
        self.on()
        a = self.app()
        a.handle("any news on nvidia", dict(UNSURE_META))
        a._flash.assert_not_called()


if __name__ == "__main__":
    unittest.main()
