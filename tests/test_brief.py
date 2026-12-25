""""Brief me" and "what can I say here?" (owner item 4, 2026-11-20).

Fakes only: a fake requests.get for the Guardian, orchestrator, equity agent and
Open-Meteo (no network, not even localhost), temp files for the city, memory and command
log, fake tab titles, fake paused videos, spend / credit patched, a fake window in front.
"""
import json
import logging
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from jarvis import brief as B, credit, guardian, spend

logging.getLogger("jarvis.brief").setLevel(logging.CRITICAL)
logging.getLogger("jarvis.guardian").setLevel(logging.CRITICAL)
logging.getLogger("jarvis.equity").setLevel(logging.CRITICAL)

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 20, 16, 0, tzinfo=IST)


class Resp:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return self.data


def gstate():
    return {"generated_at": NOW.isoformat(), "agent": {"status": "Watching", "errors": {}},
            "kpis": {}, "mail": [],
            "tasks": [{"id": "1", "title": "Submit medical form", "priority": "P1",
                       "status": "open", "due": "2026-11-20", "slot": None},
                      {"id": "2", "title": "L2 scholarship", "priority": "P2", "status": "open",
                       "due": "2026-11-21",
                       "slot": {"start": "2026-11-20T17:15:00+05:30",
                                "end": "2026-11-20T18:15:00+05:30", "label": ""}}],
            "day": {"events": [{"kind": "meeting", "title": "Finance club sync",
                                "start": "2026-11-20T17:30:00+05:30",
                                "end": "2026-11-20T18:00:00+05:30", "done": False}]}}


OVERVIEW = {"agents": [], "spoken_summary": "Today your agents pinged you 3 times and "
            "handled 20 things.", "generated_at": NOW.isoformat()}
EQUITY = {"generated_at": NOW.isoformat(),
          "markets": {"india": {"name": "India", "benchmark": {"name": "Nifty 50",
                                                               "chg_pct": 0.42},
                                "stocks": [{"symbol": "ITC", "chg_pct": 1.5},
                                           {"symbol": "TCS", "chg_pct": -0.8}]}}}
GEO = {"results": [{"name": "Pune", "latitude": 18.52, "longitude": 73.86, "country": "India"}]}
WEATHER = {"current": {"temperature_2m": 27.4, "weather_code": 2},
           "daily": {"temperature_2m_max": [31.2], "temperature_2m_min": [18.6],
                     "precipitation_probability_max": [10]}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.down = set()           # sources that fail: "guardian", "orch", "equity", "geo", "weather"
        self.slow = set()
        self.calls = []

        def get(url, params=None, timeout=None):
            self.calls.append((url, params))
            key = ("guardian" if ":8781" in url else "orch" if ":8780" in url else
                   "equity" if ":8784" in url else "geo" if "geocoding" in url else
                   "weather" if "forecast" in url else "?")
            if key in self.slow:
                time.sleep(0.6)
            if key in self.down:
                raise ConnectionError("down")
            return Resp({"guardian": gstate(), "orch": OVERVIEW, "equity": EQUITY,
                         "geo": GEO, "weather": WEATHER}[key])
        guardian.enable({"state_file": str(self.tmp / "none.json"),
                         "orchestrator_file": str(self.tmp / "none2.json"),
                         "equity_file": str(self.tmp / "none3.json")}, get=get)
        B.enable({"source_timeout_s": 0.4}, get=get)
        self.titles = ["(3) WhatsApp", "Inbox (12) - someone@example.com - Gmail", "YouTube"]
        self.paused = [(12 * 60, "YouTube in Brave (Tea talk)")]
        patches = [
            mock.patch.object(B, "FILE", self.tmp / "brief.json"),
            mock.patch.object(B, "MEMORY_FILE", self.tmp / "memory.json"),
            mock.patch.object(B, "COMMAND_LOG", self.tmp / "command_log.jsonl"),
            mock.patch.object(B, "_tab_titles", lambda: list(self.titles)),
            mock.patch.object(B, "_paused_videos", lambda within: list(self.paused)),
            mock.patch.object(spend, "summarize",
                              lambda scope=None, *a, **k: {"usd": 0.05 if scope["period"] == "today"
                                                           else 1.5}),
            mock.patch.object(spend, "paused", lambda api: False),
            mock.patch.object(credit, "remaining", lambda: 80.0),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        B.disable()
        guardian.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def set_city(self, city="Pune", lat=True):
        d = {"city": city}
        if lat:
            d.update(lat=18.52, lon=73.86, country="India")
        (self.tmp / "brief.json").write_text(json.dumps(d), encoding="utf-8")


class TestWords(unittest.TestCase):
    def test_brief_requests(self):
        for said in ["brief me", "Hey Jarvis, give me my brief", "morning brief",
                     "give me the morning briefing", "what's my day look like",
                     "what does my day look like today", "how's my day looking",
                     "catch me up", "anything I should know", "daily brief please",
                     "aaj ka brief do"]:
            with self.subTest(said=said):
                self.assertEqual(B.match(said), ("brief", {}))

    def test_a_city_has_a_capital(self):
        for said in ["My city is flooded.", "My town is boring.", "I live in fear."]:
            with self.subTest(said=said):
                self.assertIsNone(B.match(said))
        self.assertEqual(B.match("Hey Jarvis, I live in New Delhi."), ("brief", {"set_city": "New Delhi"}))

    def test_not_ours(self):
        for said in ["brief me on India", "give me the brief on the US", "market brief",
                     "the brief was long", "I was brief", "what's next", "what can I say",
                     "what's on my plate", "tell me all commands", "summarize my day",
                     "I live in a flat", "my city is the best", ""]:
            with self.subTest(said=said):
                self.assertIsNone(B.match(said))

    def test_clock(self):
        # 2026-11-22: asked 8 times, Claude answered each time; now the PC clock, free.
        for said in ["What time is it?", "Hey Jarvis, what's the time", "what time is it now",
                     "what is the date today", "what's today's date", "what day is it",
                     "kitne baje hain", "time kya hua", "aaj kya date hai"]:
            with self.subTest(said=said):
                self.assertEqual(B.match(said), ("clock", {}))
        for said in ["what time is it in Tokyo", "time", "what time does the match start",
                     "the time machine", "what's the date of the election", "what is time",
                     "the time", "what time", "okay the time"]:
            with self.subTest(said=said):
                self.assertIsNone(B.match(said))
        self.assertIsNone(B.match("What time is it?", "We had a time."))
        self.assertEqual(B.match("What time is it?", "what time is it"), ("clock", {}))
        self.assertEqual(B.clock(datetime(2026, 11, 22, 0, 5)), "12:05 am, Sunday 22 November")
        self.assertEqual(B.clock(datetime(2026, 11, 22, 13, 41)), "1:41 pm, Sunday 22 November")
        B.enable({})
        try:
            self.assertEqual(B.plan("clock", {}).run(), B.clock())
        finally:
            B.disable()

    def test_city(self):
        self.assertEqual(B.match("my city is Pune"), ("brief", {"set_city": "Pune"}))
        self.assertEqual(B.match("set my city to new delhi"), ("brief", {"set_city": "New Delhi"}))
        self.assertEqual(B.match("I live in Mumbai"), ("brief", {"set_city": "Mumbai"}))
        self.assertIsNone(B.match("my city is Pune", alt="my sister is cute"))

    def test_help(self):
        for said in ["what can I say here", "what can I do here", "what commands work here",
                     "help with this app", "what can you do here", "yahan kya bol sakta hoon"]:
            with self.subTest(said=said):
                self.assertEqual(B.match(said), ("what_can_i_say", {}))

    def test_commands_say_lines_really_match(self):
        for c in B.COMMANDS:
            for said in c["say"]:
                with self.subTest(said=said):
                    got = B.match(said)
                    self.assertIsNotNone(got, said)
                    self.assertEqual(got[0], c["action"])


class TestBrief(Base):
    def test_full_brief(self):
        self.set_city()
        out = B.brief(NOW)
        self.assertIn("Your brief, Fri 20 Nov, 4:00 pm.", out)
        self.assertIn("Next meeting: Finance club sync at 5:30 pm.", out)
        self.assertIn("Next focus block: L2 scholarship at 5:15 pm.", out)
        self.assertIn("Top tasks: Submit medical form (P1, due today)", out)
        self.assertIn("Agents: Today your agents pinged you 3 times", out)
        self.assertIn("Markets: India: Nifty 50 +0.42%.", out)
        self.assertIn("Paused 12 min ago: YouTube in Brave (Tea talk).", out)
        self.assertIn("Unread: WhatsApp 3, Gmail 12.", out)
        self.assertNotIn("someone@example.com", out)
        self.assertIn("Spent on APIs: Rs 4.4 today, Rs 132 this month.", out)
        self.assertIn("Claude credit left: about Rs 7,040.", out)
        self.assertNotIn("$", out)
        self.assertIn("Weather in Pune: 27°C now, partly cloudy, 19 to 31°C today, "
                      "10% chance of rain.", out)
        self.assertNotIn("\u2014", out)

    def test_each_source_failing_is_skipped(self):
        self.set_city()
        full = B.brief(NOW)
        for down, gone in [("guardian", ("Next meeting", "Next focus", "Top tasks")),
                           ("orch", ("Agents:",)), ("equity", ("Markets:",)),
                           ("weather", ("Weather in",))]:
            with self.subTest(down=down):
                self.down = {down}
                out = B.brief(NOW)
                for g in gone:
                    self.assertNotIn(g, out)
                self.assertGreater(len(out.split("\n")), 4)
                if down == "weather":           # it failed: said (2026-12-25)
                    self.assertIn("I couldn't check: the weather.", out)
                for line in full.split("\n")[1:]:
                    if not line.startswith(gone):
                        self.assertIn(line, out)
        self.down = set()
        with mock.patch.object(B, "_tab_titles", side_effect=RuntimeError("uia")):
            self.assertNotIn("Unread", B.brief(NOW))
        with mock.patch.object(B, "_paused_videos", side_effect=RuntimeError("media")):
            self.assertNotIn("Paused", B.brief(NOW))
        with mock.patch.object(spend, "summarize", side_effect=OSError("ledger")):
            self.assertNotIn("Spent on APIs", B.brief(NOW))

    def test_slow_source_never_blocks(self):
        self.set_city()
        self.slow = {"weather"}
        t = time.monotonic()
        out = B.brief(NOW)
        self.assertLess(time.monotonic() - t, 0.58)
        self.assertNotIn("Weather in", out)
        self.assertIn("Next meeting", out)

    def test_everything_down(self):
        self.down = {"guardian", "orch", "equity", "geo", "weather"}
        self.titles, self.paused = [], []
        with mock.patch.object(spend, "summarize", side_effect=OSError("x")):
            out = B.brief(NOW)
        self.assertIn(B.NO_CITY, out)

    def test_no_city_asks_once_and_never_guesses(self):
        out = B.brief(NOW)
        self.assertIn(B.NO_CITY, out)
        self.assertFalse(any("geocoding" in u or "forecast" in u for u, _ in self.calls))

    def test_city_flow(self):
        p = B.plan("brief", {"set_city": "pune"})
        self.assertEqual(p.run(), "Saved: your city is Pune, India. Your brief will have its weather.")
        saved = json.loads((self.tmp / "brief.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["city"], saved["lat"], saved["lon"]), ("Pune", 18.52, 73.86))
        self.calls.clear()
        out = B.brief(NOW)
        self.assertIn("Weather in Pune", out)
        geo = [c for c in self.calls if "geocoding" in c[0]]
        self.assertEqual(geo, [])                       # coordinates only from now on
        wx = [c for c in self.calls if "forecast" in c[0]][0][1]
        self.assertEqual((wx["latitude"], wx["longitude"]), (18.52, 73.86))

    def test_city_not_found(self):
        with mock.patch.dict(GEO, {"results": []}):
            out = B.set_city("Qwzx")
        self.assertIn("couldn't find a place called Qwzx", out)
        self.assertFalse((self.tmp / "brief.json").exists())

    def test_city_offline_saves_name_and_geocodes_later(self):
        self.down = {"geo"}
        said = B.set_city("pune")
        self.assertIn("Saved: your city is Pune", said)
        self.assertNotIn("will have its weather", said)       # not known yet (2026-12-25)
        self.down = set()
        self.assertIn("Weather in Pune", B.weather_line())
        saved = json.loads((self.tmp / "brief.json").read_text(encoding="utf-8"))
        self.assertIn("lat", saved)

    def test_city_from_a_memory_fact(self):
        (self.tmp / "memory.json").write_text(json.dumps({"facts": ["my city is Bengaluru"]}),
                                              encoding="utf-8")
        self.assertEqual(B.city()["city"], "Bengaluru")

    def test_unconfirmed_from_command_log(self):
        rows = [{"t": "2026-11-20 14:02:00", "heard": "(no answer)",
                 "answering": "Send \"hi\" to Mom on WhatsApp? Say 'allowed, allowed'.",
                 "confirmed": False, "outcome": "not confirmed (silence)"},
                {"t": "2026-11-20 14:10:00", "answering": "Close this tab? Say 'allowed, allowed'.",
                 "confirmed": False, "outcome": "not confirmed (silence)"},
                {"t": "2026-11-20 14:11:00", "answering": "Close this tab? Say 'allowed, allowed'.",
                 "confirmed": True, "outcome": "done"},
                {"t": "2026-11-19 09:00:00", "answering": "Old? Say 'allowed, allowed'.",
                 "confirmed": False, "outcome": "not confirmed (silence)"}]
        (self.tmp / "command_log.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        out = B.brief(NOW)
        self.assertIn("Not confirmed at 14:02: Send \"hi\" to Mom on WhatsApp? Ask again", out)
        self.assertNotIn("Close this tab", out)
        self.assertNotIn("Old?", out)

    def test_unread_counts_only(self):
        self.assertEqual(B.unread_counts(["(5) WhatsApp", "(2) Instagram • Messages",
                                          "News - Brave", "Inbox (3) - a@b.com - Gmail"]),
                         "Unread: WhatsApp 5, Instagram 2, Gmail 3.")
        self.assertIsNone(B.unread_counts(["WhatsApp", "Gmail"]))

    def test_off(self):
        B.disable()
        self.assertEqual(B.plan("brief", {}).run(), B.OFF)


class TestWhatCanISay(Base):
    def run_help(self, app, title="x", catalog=None):
        with mock.patch.object(B, "_front_app", lambda: (app, title)), \
                mock.patch.object(B, "_catalog_examples",
                                  (lambda b, a: list(catalog)) if catalog is not None else
                                  (lambda b, a: [])):
            return B.plan("what_can_i_say", {}).run()

    def test_spotify_with_taught_rules(self):
        (self.tmp / "memory.json").write_text(json.dumps({"rules": [
            "When I say play my mix, play Discover Weekly on Spotify",
            "Netflix always in English"]}), encoding="utf-8")
        out = self.run_help("spotify")
        lines = out.split("\n")
        self.assertEqual(lines[0], "In Spotify you can say:")
        self.assertTrue(3 <= sum(1 for l in lines if l.startswith("- ")) - 1 <= 5)
        self.assertIn("Discover Weekly", out)
        self.assertNotIn("Netflix always", out)
        self.assertEqual(lines[-1], B.ALL_COMMANDS)

    def test_each_app_has_3_to_5(self):
        for app in B.APP_HELP:
            with self.subTest(app=app):
                out = self.run_help(app)
                n = sum(1 for l in out.split("\n") if l.startswith("- "))
                self.assertTrue(3 <= n <= 5, (app, n))
                self.assertTrue(out.endswith(B.ALL_COMMANDS))

    def test_catalog_examples_come_first(self):
        out = self.run_help("netflix", catalog=["pause Netflix", "netflix next episode"])
        lines = [l for l in out.split("\n") if l.startswith("- ")]
        self.assertEqual(lines[0], "- pause Netflix")
        self.assertEqual(lines[1], "- netflix next episode")
        self.assertEqual(len(lines), 5)

    def test_catalog_module_missing_is_fine(self):
        self.assertIsInstance(B._catalog_examples("music", "spotify"), list)

    def test_app_of(self):
        self.assertEqual(B.app_of("brave.exe", "Tea - YouTube - Brave", ""), "youtube")
        self.assertEqual(B.app_of("brave.exe", "Netflix", "netflix.com/browse"), "netflix")
        self.assertEqual(B.app_of("brave.exe", "x", "web.whatsapp.com/"), "whatsapp")
        self.assertEqual(B.app_of("brave.exe", "Inbox - Gmail", "mail.google.com/mail"), "gmail")
        self.assertEqual(B.app_of("brave.exe", "x", "www.primevideo.com/"), "prime")
        self.assertEqual(B.app_of("brave.exe", "JioHotstar", "www.hotstar.com/in"), "hotstar")
        self.assertEqual(B.app_of("brave.exe", "Wiki", "en.wikipedia.org"), "brave")
        self.assertEqual(B.app_of("spotify.exe", "Spotify", ""), "spotify")
        self.assertEqual(B.app_of("vlc.exe", "x.mkv - VLC", ""), "vlc")
        self.assertEqual(B.app_of("explorer.exe", "Downloads", ""), "explorer")
        self.assertEqual(B.app_of("code.exe", "x", ""), "other")

    def test_front_unreadable(self):
        with mock.patch.object(B, "_front_app", side_effect=RuntimeError("no window")):
            out = B.what_can_i_say()
        self.assertTrue(out.startswith("Here you can say:"))


if __name__ == "__main__":
    unittest.main()
