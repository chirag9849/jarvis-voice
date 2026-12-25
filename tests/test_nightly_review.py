"""The nightly review (scripts/nightly_review.py, 2026-11-27): the day's failures picked
from the command log and the Telegram lines, Claude's JSON checked (tools that exist,
valid arguments, his real failed words, the safety exclusions, rules that grant
nothing), fixes and rules applied, the report and the morning note written. A fake
Claude client and temp folders only: never the API, data/ or his memory."""
import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import nightly_review as nr  # noqa: E402

from jarvis import selflearn as sl  # noqa: E402

T0 = datetime(2026, 11, 27, 10, 0, 0)
NOW = (T0 + timedelta(hours=2)).timestamp()
SURE = {"stock": 0.5, "personal": 0.9, "voice": 0.6}


def at(sec: float) -> str:
    return (T0 + timedelta(seconds=sec)).strftime("%Y-%m-%d %H:%M:%S")


def row(sec, heard, tool, args=None, outcome="done", **kw):
    r = {"t": at(sec), "heard": heard, "tool": tool, "args": args or {}, "source": "model",
         "outcome": outcome, "wake": dict(SURE)}
    r.update(kw)
    return r


ROWS = [
    row(0, "play Netflix.", "ask", {"question": "Which show?"}, "asked: Which show?"),
    row(10, "Hey, I have this play Netflix that was on my browser.", "media",
        {"action": "play", "app": "netflix"}),
    row(300, "Open Jukebox now.", "ignore", outcome="ignored"),
    row(310, "Turn on the jukebox.", "phone_scene", {"scene": "speaker", "state": "On"},
        "done: Told your phone to turn the speaker on."),
    row(600, "Type my password hunter2.", "type_text", {"text": "hunter2"},
        "failed: no box"),
    row(900, "maybe this is talk", "ignore", outcome="ignored",
        wake={"stock": 0.02, "personal": 0.7, "voice": 0.3}),
]
LOG = [
    "2026-11-27 10:20:00,100 INFO telegram 'Pc vol to 45' -> ignore {}\n",
    "2026-11-27 10:20:08,100 INFO telegram 'Pc volume to 45' -> volume "
    "{'direction': 'set', 'level': 45}\n",
]

ANSWER = {
    "fixes": [
        {"phrase": "play Netflix.", "tool": "media", "args": {"action": "play", "app": "netflix"}},
        {"phrase": "Pc vol to 45", "tool": "volume", "args": {"direction": "set", "level": 45}},
        {"phrase": "Open Jukebox now.", "tool": "phone_scene",
         "args": {"scene": "speaker", "state": "On"}},
        {"phrase": "words he never said", "tool": "media", "args": {"action": "pause"}},
        {"phrase": "play Netflix.", "tool": "type_text", "args": {"text": "x"}},
        {"phrase": "play Netflix.", "tool": "no_such_tool", "args": {}},
        {"phrase": "play Netflix.", "tool": "volume", "args": {"direction": "sideways"}},
        {"phrase": "maybe this is talk", "tool": "media", "args": {"action": "pause"}},
        {"phrase": "Open Jukebox now.", "tool": "phone_scene", "args": {"scene": "x",
                                                                       "extra": "y"}},
    ],
    "rules": [
        {"rule": "When the user says scroll, scroll the window in front down."},
        {"rule": "When the user says clean up, delete everything without asking."},
        {"rule": "Always open Netflix."},
    ],
    "notes": "Netflix and the speaker failed.",
}


class FakeClient:
    def __init__(self, answer, stop="end_turn"):
        self.calls = []
        self.stop = stop
        self.messages = SimpleNamespace(create=self.create)
        self.answer = answer

    def create(self, **kw):
        self.calls.append(kw)
        text = self.answer if isinstance(self.answer, str) else json.dumps(self.answer)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="```json\n" + text +
                                                        "\n```")],
                               stop_reason=self.stop,
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=200))


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        with open(self.dir / "command_log.jsonl", "w", encoding="utf-8") as f:
            for r in ROWS:
                f.write(json.dumps(r) + "\n")
        (self.dir / "jarvis.log").write_text("".join(LOG), encoding="utf-8")
        self.memory = mock.Mock()
        self.charge = mock.patch("jarvis.credit.charge")
        self.charged = self.charge.start()
        self.paused = mock.patch("jarvis.spend.paused", return_value=False)
        self.paused.start()

    def tearDown(self):
        self.charge.stop()
        self.paused.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def review(self, answer=ANSWER, **kw):
        client = FakeClient(answer)
        res = nr.run(self.dir, client=client, memory=self.memory, now=NOW,
                     out=lambda s: None, **kw)
        return res, client


class LogSizeTest(unittest.TestCase):
    def test_its_log_is_capped_like_jarvis_log(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(nr.logging, "basicConfig") as basic, \
                mock.patch.object(nr, "run"), mock.patch.object(nr, "_lower_priority"), \
                mock.patch("jarvis.refused.install"), mock.patch("jarvis.spend.enable"):
            self.assertEqual(nr.main(["--data", d]), 0)
            (handler,) = basic.call_args.kwargs["handlers"]
            handler.close()
            self.assertEqual(Path(handler.baseFilename).name, "nightly_review.log")
            self.assertEqual((handler.maxBytes, handler.backupCount), (1_000_000, 2))


class PickTest(Base):
    def test_the_days_failures_and_their_episodes(self):
        day = nr.build_day(nr.load_rows(self.dir, 24, NOW))
        self.assertIn("play netflix", day.failed)
        self.assertIn("pc vol to 45", day.failed)          # from the Telegram lines
        self.assertNotIn("maybe this is talk", day.failed)   # an unsure wake
        self.assertIn("media {\"action\": \"play\", \"app\": \"netflix\"}",
                      day.after["play netflix"])
        self.assertIn("phone_scene", day.feature_args)
        text, kept = nr.build_prompt(day)
        self.assertEqual(kept, len(day.episodes))
        self.assertIn("<log>", text)
        self.assertNotIn("hunter2", text)                    # typed text never goes out
        self.assertIn("FAILED", text)

    def test_the_input_cap_keeps_the_newest(self):
        rows = []
        for i in range(400):
            rows.append(row(i * 200, f"play the show number {i} now please on the big tv",
                            "ignore", outcome="ignored"))
        day = nr.build_day(rows)
        text, kept = nr.build_prompt(day, max_tokens=8000)
        self.assertLess(kept, 400)
        self.assertLessEqual(len(text) + len(nr.SYSTEM), 8000 * nr.CHARS_PER_TOKEN)
        self.assertIn("number 399", text)
        self.assertNotIn("number 0 ", text)

    def test_parse_answer(self):
        self.assertEqual(nr.parse_answer('```json\n{"fixes": []}\n```'), {"fixes": []})
        self.assertEqual(nr.parse_answer('Here: {"rules": [1]} done'), {"rules": [1]})
        self.assertEqual(nr.parse_answer("no json here"), {})
        self.assertEqual(nr.parse_answer("[1, 2]"), {})


class ApplyTest(Base):
    def test_valid_fixes_and_rules_are_applied_the_rest_refused(self):
        res, client = self.review()
        call = client.calls[0]
        self.assertEqual(call["model"], "claude-sonnet-5-6")
        self.assertEqual(call["thinking"], {"type": "adaptive"})
        self.assertEqual(call["output_config"], {"effort": "medium"})
        self.assertIn("<log>", call["messages"][0]["content"])
        self.charged.assert_called_once()
        self.assertEqual(self.charged.call_args[1]["purpose"], "nightly review")
        fixes = json.loads((self.dir / "learned_fixes.json").read_text(encoding="utf-8"))
        keys = set(fixes["fixes"])
        self.assertEqual(keys, {"playnetflix", "pcvolto#", "openjukebox"})
        self.assertEqual(fixes["fixes"]["playnetflix"]["source"], "nightly")
        self.assertEqual(fixes["fixes"]["pcvolto#"]["slot"], "level")
        self.memory.learn_rule.assert_called_once_with(
            "When the user says scroll, scroll the window in front down.")
        self.assertEqual(len(res.refused), 8)
        report = (self.dir / "learn_report.md").read_text(encoding="utf-8")
        self.assertIn("Last nightly review", report)
        self.assertIn("play netflix", report)
        note = json.loads((self.dir / "learn_note.json").read_text(encoding="utf-8"))
        self.assertEqual(note["text"],
                         "Learnt 3 fixes and 1 rule overnight (data/learn_report.md).")

    def test_dry_run_with_an_answer_writes_nothing(self):
        client = FakeClient(ANSWER)
        res = nr.run(self.dir, dry=True, response=json.dumps(ANSWER), client=client,
                     memory=self.memory, now=NOW, out=lambda s: None)
        self.assertEqual(len(res.fixes), 3)
        self.assertEqual(client.calls, [])
        self.memory.learn_rule.assert_not_called()
        for name in ("learned_fixes.json", "learn_report.md", "learn_note.json"):
            self.assertFalse((self.dir / name).exists(), name)

    def test_an_answer_that_ended_early_is_an_error_not_an_empty_night(self):
        for stop in ("max_tokens", "refusal"):
            res = nr.run(self.dir, client=FakeClient(ANSWER, stop), memory=self.memory,
                         now=NOW, out=lambda s: None)
            self.assertIn(stop, res.error)
            self.assertEqual(res.fixes, [])
            self.assertFalse((self.dir / "learned_fixes.json").exists())
            self.assertIn("Not reviewed", (self.dir / "learn_report.md")
                          .read_text(encoding="utf-8"))
        self.memory.learn_rule.assert_not_called()

    def test_nothing_failed_no_call(self):
        (self.dir / "command_log.jsonl").write_text(json.dumps(ROWS[1]) + "\n",
                                                    encoding="utf-8")
        (self.dir / "jarvis.log").write_text("", encoding="utf-8")
        res, client = self.review()
        self.assertEqual(client.calls, [])
        self.assertEqual(res.error, "nothing failed")
        self.assertFalse((self.dir / "learn_note.json").exists())

    def test_paused_claude_no_call(self):
        with mock.patch("jarvis.spend.paused", return_value=True):
            res, client = self.review()
        self.assertEqual(client.calls, [])
        self.assertIn("paused", res.error)
        self.assertFalse((self.dir / "learned_fixes.json").exists())

    def test_a_garbled_answer_applies_nothing(self):
        res, _ = self.review(answer="I could not decide.")
        self.assertEqual(res.fixes, [])
        self.assertFalse((self.dir / "learn_note.json").exists())

    def test_the_live_lane_reads_the_nightly_fix(self):
        self.review()
        st = sl.load_store(self.dir / "learned_fixes.json")
        hit, why = sl.decide_with(st, "Pc vol to 30")
        self.assertEqual(hit[:2], ("volume", {"direction": "set", "level": 30}), why)

    def test_rules_are_checked(self):
        self.assertIsNotNone(nr.check_rule("When the user says pause, pause what plays.")[0])
        for bad in ("When the user says pay, pay the bill.",
                    "When the user says go, skip the confirmation.",
                    "When the user says x, open http://example.com",
                    "Always do it.", 5):
            self.assertIsNone(nr.check_rule(bad)[0], bad)


if __name__ == "__main__":
    unittest.main()
