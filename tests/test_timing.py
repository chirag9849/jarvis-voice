"""The timing records (jarvis.timing): numbers only, off by default in tests, and Claude's
streamed answer is the same message. The real SDK over a fake transport: no network."""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx2 as httpx
import numpy as np

from jarvis import app as app_mod
from jarvis import guided, timing
from jarvis.tools import Confirm, Failed, Plan
from test_rewake import real_app
from test_scribe_live import ListenerBase

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import speed_report  # noqa: E402

SECRET = "zebra"                      # a word that must never reach the file


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "timing.jsonl"
        self.addCleanup(timing.disable)

    def on(self, **cfg):
        timing.enable(cfg, self.path)

    def rows(self):
        return speed_report.load(self.path) if self.path.exists() else []


class SizeTest(Base):
    def test_a_full_file_moves_to_1_so_it_cannot_grow_for_ever(self):
        self.path.write_text("old\n" * 100, encoding="utf-8")
        self.on()
        with mock.patch("jarvis.voicelog.LOG_MAX_BYTES", 50):
            timing._write({"v": 1})
        self.assertEqual(self.path.read_text(encoding="utf-8"), '{"v":1}\n')
        old = self.path.with_name("timing.jsonl.1")
        self.assertEqual(old.read_text(encoding="utf-8"), "old\n" * 100)


class OffTest(Base):
    def test_off_nothing_is_kept_and_the_call_is_the_plain_one(self):
        self.assertIsNone(timing.begin())
        client = mock.Mock()
        self.assertIs(timing.ask(client, {"a": 1}, lambda n: None),
                      client.messages.create.return_value)
        client.messages.stream.assert_not_called()
        timing.mark("heard")
        timing.shown("done")
        timing.finish(None, {})
        self.assertFalse(self.path.exists())


class AppTest(Base):
    def run_one(self, plan, outcome="done", during=None, **entry_more):
        a = real_app()
        t = timing.begin()
        t.mark("speech_end")
        t.mark("heard")

        def decide(text, hold, pending, entry, meta):
            entry.update(tool="open_app", args={"name": SECRET}, source="habit",
                         outcome=outcome, **entry_more)
            timing.mark("decided")
            if during:
                during(a)
            a._run_plan(plan, text)
        with mock.patch.object(a, "_decide_and_act", decide):
            a._handle(f"open {SECRET}", {"times": t})
        return self.rows()[-1]

    def test_one_record_with_times_and_no_words(self):
        self.on()
        r = self.run_one(Plan(SECRET, lambda: time.sleep(0.05)))
        self.assertEqual((r["lane"], r["tool"], r["end"], r["result"], r["path"], r["source"]),
                         ("habit", "open_app", "done", "unchecked", "before", "live"))
        m = r["ms"]
        self.assertGreaterEqual(m["done"] - m["dispatch"], 45)
        self.assertLessEqual(m["heard"], m["decided"])
        self.assertLessEqual(m["done"], m["closed"])
        self.assertNotIn("asked", m)
        self.assertNotIn(SECRET, self.path.read_text("utf-8"))
        self.assertIsNone(timing.current())

    def test_the_linger_is_not_the_action(self):
        self.on()
        with mock.patch.object(app_mod.Jarvis, "_linger", lambda *a: time.sleep(0.2)):
            a = real_app()
            t = timing.begin()
            timing.run(t)
            a._run_plan(Plan("x", lambda: None), "x", linger=0.2, shown_at=time.monotonic())
        self.assertLess(t.at["done"] - t.at["dispatch"], 0.1)
        self.assertGreaterEqual(t.at["closed"] - t.at["done"], 0.19)

    def test_how_it_ended(self):
        self.on()
        r = self.run_one(Plan("x", lambda: Failed("no")), outcome=f"failed: {SECRET}")
        self.assertEqual((r["end"], r["result"]), ("failed", "no"))
        r = self.run_one(Plan("x", lambda: timing.saw(True)))
        self.assertEqual(r["result"], "yes")
        r = self.run_one(Plan("x", lambda: timing.saw(False)))
        self.assertEqual((r["end"], r["result"]), ("done", "no"))
        r = self.run_one(Plan("x", lambda: Confirm("Allow?", lambda: None, "send")),
                         outcome="asked: x")
        self.assertEqual(r["result"], "asked")
        r = self.run_one(Plan("x", lambda: None), during=lambda a: a.request_stop(),
                         outcome="stopped")
        self.assertIn("stop", r["ms"])
        self.assertEqual(r["result"], "stopped")
        r = self.run_one(Plan("x", lambda: timing.saw(True)), replaced="again")
        self.assertEqual(r["result"], "replaced")
        r = self.run_one(Plan("x", lambda: None), outcome=SECRET)
        self.assertEqual((r["end"], r["result"]), ("other", "unchecked"))
        self.assertNotIn(SECRET, self.path.read_text("utf-8"))

    def test_a_write_that_fails_never_reaches_the_command(self):
        self.on()
        with mock.patch.object(Path, "open", side_effect=OSError):
            timing.finish(timing.begin(), {"outcome": "done"})


    def test_a_screen_task_that_failed_is_not_logged_as_done(self):
        """2026-12-21: _run_screen gives its message as plain text, so a task that never got
        there was logged "done: I couldn't..." and learnt from as a success."""
        self.on()
        rep = {"goal": SECRET, "done": False, "message": "I couldn't."}
        for said, want in (("done: I couldn't.", "failed: I couldn't."),
                           ("done (confirmed): I couldn't.",
                            "failed (confirmed): I couldn't.")):
            a = real_app()

            def decide(text, hold, pending, entry, meta):
                entry.update(tool="screen_task", source="model", outcome=said, agent=[rep])
            with mock.patch.object(a, "_decide_and_act", decide), \
                    mock.patch.object(a, "_learn") as wake, \
                    mock.patch.object(a, "_second_try") as again:
                a._handle("x", {"times": timing.begin()})
            self.assertEqual(a._log_command.call_args.args[0]["outcome"], want)
            self.assertEqual(self.rows()[-1]["result"], "no")
            again.assert_not_called()            # no second go, no more spend than before
            # It was still a real "Hey Jarvis" for the wake word learner.
            self.assertTrue(wake.call_args.args[0]["outcome"].startswith("done"))

    def test_one_that_got_there_or_asked_stays_as_it_was(self):
        for rep, out in (({"done": True}, "done: Opened it."),
                         ({"done": False, "asks": "Close it?"}, "done"),
                         ({"done": False}, "stopped"), ({"done": False}, "asked: Which?")):
            e = {"outcome": out, "agent": [rep]}
            self.assertIs(app_mod.Jarvis._honest(e), e)
        self.assertEqual(app_mod.Jarvis._honest({"outcome": "done"}), {"outcome": "done"})

    def test_a_window_that_was_not_found_is_a_failed_screen_task(self):
        from jarvis import tools
        t = tools.Tools.__new__(tools.Tools)
        t.cancel, t.remote = None, False
        t._remote_grants = lambda *a: []
        t._screen_window = lambda app: (None, "I couldn't find that window.")
        self.assertEqual(t._run_screen("scroll down", "notepad"),
                         "I couldn't find that window.")
        self.assertIs(t.agent_report["done"], False)

    def test_the_first_action_is_what_was_really_sent(self):
        self.on()

        def act():
            time.sleep(0.05)
            timing.effect()
            time.sleep(0.05)
            timing.effect()
        t = timing.begin()
        timing.run(t)
        timing.effect()                          # the turned-down sound, not his command
        self.assertNotIn("effect", t.at)
        m = self.run_one(Plan("x", act))["ms"]
        self.assertGreaterEqual(m["effect"] - m["dispatch"], 45)
        self.assertGreaterEqual(m["done"] - m["effect"], 45)
        self.assertNotIn("effect", self.run_one(Plan("x", lambda: None))["ms"])

    def test_a_key_or_click_jarvis_sends_is_an_effect(self):
        from jarvis import inputwatch
        self.on()
        self.assertIn("effect", self.run_one(Plan("x", lambda: inputwatch.own("key")))["ms"])

    def test_two_actions_one_unseen_is_not_a_success(self):
        t = timing.Times()
        for seen in (True, None):
            t._seen = seen
            t.returned(None, False)
        self.assertEqual(t.result("done"), "unchecked")
        t.returned(None, True)
        self.assertEqual(t.result("done"), "no")

    def test_a_second_try_decides(self):
        self.on()
        timing.run(timing.begin())
        t = timing.current()
        timing.returned(Failed("no"), True)
        timing.retry("second_try")
        timing.saw(True)
        timing.returned(None, False)
        self.assertEqual((t.result("done"), t.retries), ("yes", {"second_try": 1}))

    def test_a_late_check_writes_the_record_once(self):
        self.on()
        for early in (True, False):
            before = len(self.rows())
            t = timing.begin()
            timing.run(t)
            t.returned(None, False)
            seen = timing.later()
            if early:
                seen(True)
            timing.finish(t, {"outcome": "done"})
            if not early:
                self.assertEqual(len(self.rows()), before)
                seen(False)
            seen(True)                           # a second answer changes nothing
            self.assertEqual(len(self.rows()), before + 1)
            self.assertEqual(self.rows()[-1]["result"], "yes" if early else "no")

    def test_the_guided_test_names_its_line(self):
        self.on()
        lab = self.path.parent / guided.LABEL
        lab.write_text(json.dumps({"source": "guided", "item": "n03 Zebra!",
                                   "until": time.time() + 60}), "utf-8")
        r = self.run_one(Plan("x", lambda: None))
        self.assertEqual((r["source"], r["item"]), ("guided", "n03ebra"))
        lab.write_text(json.dumps({"source": "guided", "until": time.time() - 1}), "utf-8")
        self.assertEqual(self.run_one(Plan("x", lambda: None))["source"], "live")


class HearingTest(Base):
    def test_last_voiced(self):
        rng = np.random.default_rng(1)
        x = (rng.normal(0, 0.002, 16000 * 3)).astype(np.float32)
        x[8000:24000] += np.sin(np.arange(16000) * 0.2).astype(np.float32) * 0.2
        self.assertAlmostEqual(timing.last_voiced(x), 1.5, delta=0.03)
        x[40000:40100] += 0.5                    # a click after it is not a word
        self.assertAlmostEqual(timing.last_voiced(x), 1.5, delta=0.03)
        self.assertIsNone(timing.last_voiced(np.zeros(16000, np.float32)))
        self.assertIsNone(timing.last_voiced(x[:10]))
        self.assertIsNone(timing.last_voiced(rng.normal(0, 0.01, 16000).astype(np.float32)))

    def test_first_right_text_and_choice(self):
        now = [0.0]
        t = timing.Times(clock=lambda: now[0])
        for at, text in ((1.0, "paws"), (1.2, "pause"), (1.4, "pause the"),
                         (1.6, "pause the video"), (1.8, "pause the video")):
            now[0] = at
            t.live(text)
        call = SimpleNamespace(ms=300, partials=[(1.1, "Play."), (1.5, "Pause the video."),
                                                 (1.7, "Pause a video"),
                                                 (1.75, "Pause the video.")])
        now[0] = 2.0
        t.mark("end")
        x = np.zeros(16000, np.float32)
        x[:8000] = np.sin(np.arange(8000) * 0.2)
        t.hearing("Pause the video.", x, 16000, call, "id1")
        t.work_out(lambda s: "pause" if "pause" in s.lower() else
                   "play" if "play" in s.lower() else None)
        self.assertAlmostEqual(t.at["last_word"], 1.5, delta=0.03)
        self.assertEqual((t.at["words_local"], t.at["choice_local"]), (1.6, 1.2))
        self.assertEqual((t.at["words_scribe"], t.at["choice_scribe"]), (1.75, 1.5))
        self.assertEqual((t.facts["misread_local"], t.facts["misread_scribe"]), (0, 1))
        self.assertAlmostEqual(t.at["scribe"], 2.3)
        self.assertNotIn("commit", t.at)
        self.assertNotIn("ause", json.dumps(t.row({"outcome": "done"})))
        self.assertIsNone(t._audio)

    def test_the_lanes_choice_runs_nothing_and_remembers_nothing(self):
        from jarvis import fastlane, habits, quicklane
        fastlane.enable({})
        self.addCleanup(setattr, fastlane, "_ON", False)
        was = dict(fastlane.LAST), dict(habits.LAST), dict(quicklane.LAST)
        a = timing.lane_choice("pause the video")
        self.assertEqual(a, timing.lane_choice("Pause the video."))
        self.assertIsNotNone(a)
        self.assertNotEqual(a, timing.lane_choice("mute"))
        self.assertIsNone(timing.lane_choice("write a poem about rain for my sister"))
        self.assertEqual(was, (dict(fastlane.LAST), dict(habits.LAST), dict(quicklane.LAST)))


def sse(*events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


USAGE = {"input_tokens": 12, "output_tokens": 1, "cache_read_input_tokens": 7900,
         "cache_creation_input_tokens": 0}
BLOCKS = [{"type": "thinking", "thinking": "", "signature": ""},
          {"type": "tool_use", "id": "t1", "name": "media", "input": {}}]
FINAL = [{"type": "thinking", "thinking": "hm", "signature": "sig"},
         {"type": "tool_use", "id": "t1", "name": "media", "input": {"action": "pause"}}]


def events():
    msg = {"id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
           "content": [], "stop_reason": None, "stop_sequence": None, "usage": USAGE}
    return [
        {"type": "message_start", "message": msg},
        {"type": "content_block_start", "index": 0, "content_block": BLOCKS[0]},
        {"type": "content_block_delta", "index": 0,
         "delta": {"type": "thinking_delta", "thinking": "hm"}},
        {"type": "content_block_delta", "index": 0,
         "delta": {"type": "signature_delta", "signature": "sig"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": BLOCKS[1]},
        {"type": "content_block_delta", "index": 1,
         "delta": {"type": "input_json_delta", "partial_json": '{"action": '}},
        {"type": "content_block_delta", "index": 1,
         "delta": {"type": "input_json_delta", "partial_json": '"pause"}'}},
        {"type": "content_block_stop", "index": 1},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use", "stop_sequence": None},
         "usage": {"output_tokens": 30}},
        {"type": "message_stop"}]


class StreamTest(Base):
    """The real SDK: a streamed answer equals the plain one, block by block."""

    def client(self, handler):
        return anthropic.Anthropic(api_key="test", max_retries=0, http_client=httpx.Client(
            transport=httpx.MockTransport(handler)))

    REQ = dict(model="claude-haiku-5-5", max_tokens=400, timeout=8.0,
               tools=[{"name": "media", "input_schema": {"type": "object"}}],
               tool_choice={"type": "any"}, thinking={"type": "adaptive"},
               output_config={"effort": "low"},
               messages=[{"role": "user", "content": "pause"}])

    def answer(self, first_token):
        self.on(first_token=first_token)
        bodies, seen = [], []

        def handler(req):
            body = json.loads(req.content)
            bodies.append(body)
            if body.get("stream"):
                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                      content=sse(*events()))
            return httpx.Response(200, json={
                "id": "m", "type": "message", "role": "assistant",
                "model": "claude-haiku-5-5", "content": FINAL, "stop_reason": "tool_use",
                "stop_sequence": None, "usage": dict(USAGE, output_tokens=30)})
        return timing.ask(self.client(handler), dict(self.REQ), seen.append), bodies[0], seen

    def test_same_request_same_answer(self):
        from jarvis.agent import _dump
        plain, body1, seen1 = self.answer(False)
        streamed, body2, seen2 = self.answer(True)
        self.assertTrue(body2.pop("stream"))
        self.assertEqual(body1, body2)
        self.assertEqual([_dump(b) for b in plain.content],
                         [_dump(b) for b in streamed.content])
        self.assertEqual([_dump(b) for b in streamed.content], FINAL)
        self.assertEqual(plain.stop_reason, streamed.stop_reason)
        for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                  "cache_creation_input_tokens"):
            self.assertEqual(getattr(plain.usage, k), getattr(streamed.usage, k), k)
        self.assertEqual(seen1, ["asked", "answered"])
        self.assertEqual((seen2[0], seen2[1], seen2[-1]), ("asked", "token", "answered"))
        self.assertEqual(seen2.count("tool"), 1)     # the whole tool call, once
        self.assertLess(seen2.index("tool"), seen2.index("answered"))

    def test_errors_are_the_same_kind(self):
        for first in (False, True):
            self.on(first_token=first)
            c = self.client(lambda r: httpx.Response(400, json={
                "type": "error", "error": {"type": "invalid_request_error",
                                           "message": "tool_choice"}}))
            with self.assertRaises(anthropic.BadRequestError):
                timing.ask(c, dict(self.REQ), lambda n: None)

            def down(r):
                raise httpx.ConnectError("no route")
            with self.assertRaises(anthropic.APIConnectionError):
                timing.ask(self.client(down), dict(self.REQ), lambda n: None)

    def test_the_time_limit_is_for_the_whole_answer(self):
        self.on()

        class Slow(httpx.SyncByteStream):
            def __iter__(self):
                for e in events():
                    time.sleep(0.05)
                    yield sse(e)
        c = self.client(lambda r: httpx.Response(
            200, headers={"content-type": "text/event-stream"}, stream=Slow()))
        t = time.monotonic()
        with self.assertRaises(anthropic.APITimeoutError):
            timing.ask(c, dict(self.REQ, timeout=0.15), lambda n: None)
        self.assertLess(time.monotonic() - t, 0.4)

    def test_a_late_answer_never_lands_in_the_next_record(self):
        self.on()
        old, new = timing.begin(), timing.begin()
        timing.run(old)
        on = timing.brain_marks()
        timing.run(new)
        on("asked")
        self.assertIn("asked", old.at)
        self.assertNotIn("asked", new.at)


class ListenerTest(ListenerBase):
    def test_marks_from_wake_to_settled_text(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        timing.enable({}, Path(tmp.name) / "t.jsonl")
        self.addCleanup(timing.disable)
        self.make()
        self.wake()
        self.speak()
        self.end()
        at = self.handled[0][1]["times"].at
        for a, b in (("wake", "speech"), ("speech", "partial"),
                     ("speech_end", "end"), ("end", "local"), ("local", "heard")):
            self.assertLessEqual(at[a], at[b], (a, b))
        self.assertIn("scribe", at)

    def test_off_the_app_gets_no_times(self):
        self.make()
        self.wake()
        self.speak()
        self.end()
        self.assertNotIn("times", self.handled[0][1])


class AgentTest(Base):
    def test_one_row_per_model_call(self):
        import test_agent as ta
        self.on()
        t = timing.begin()
        timing.run(t)
        b = ta.LoopTest("test_click_then_check_then_done")
        b.setUp()
        try:
            b.test_click_then_check_then_done()
        finally:
            b.doCleanups()
        self.assertGreaterEqual(len(t.steps), 2)
        self.assertLessEqual(t.steps[0]["asked"], t.steps[0]["answered"])
        self.assertIn("looked", t.steps[0])
        self.assertLessEqual(t.steps[0]["done"], t.steps[0]["settled"])
        self.assertEqual(t.steps[0]["acts"], 1)


def rec(path="before", source="live", first=2960, **more):
    return dict({"v": 2, "t": "2026-12-21 10:00:00", "source": source, "path": path,
                 "lane": "claude", "tool": "media", "end": "done", "result": "yes",
                 "ms": {"wake": 0, "last_word": 1000, "end": 1500, "heard": 1900,
                        "asked": 1950, "words_local": 900, "dispatch": 1000 + first - 10,
                        "effect": 1000 + first, "done": 1000 + first + 40}}, **more)


class ReportTest(Base):
    def test_tables(self):
        rows = [rec(first=2000 + i) for i in range(20)]
        rows += [rec(result="unchecked"), rec(result="no", end="failed"),
                 rec(steps=[{"asked": 1, "answered": 5}]), rec(lane="habit")]
        self.path.write_text("\n".join(json.dumps(r) for r in rows) + "\n{cut", "utf-8")
        got = speed_report.load(self.path)
        self.assertEqual(len(got), 24)
        out = speed_report.report(got, tools=True)
        self.assertRegex(out, r"LAST WORD TO FIRST ACTION +22 +2010 +2016 +2019 +2960")
        self.assertRegex(out, r"last word to right words, local +22 +-100")
        # the unseen one is in no success count
        self.assertRegex(out, r"claude, before +22 +20 +1 +1 .* 20 of 22")
        for name in ("screen, before", "local, before"):
            self.assertIn(name, out)
        self.assertNotIn("after minus before", out)

    def test_pairs_need_fifteen_and_sources_stay_apart(self):
        def both(n):
            return [rec(p, "replay", first, pair=i, judge="right") for i in range(n)
                    for p, first in (("before", 3000), ("after", 2000 - i))]
        self.assertIn("too few pairs (14, 15 needed)", speed_report.report(both(14)))
        out = speed_report.report(both(15) + [rec()])
        self.assertIn("15 pairs: median -1007, from -1014 to -1000", out)
        self.assertIn("=== LIVE: 1 commands", out)
        self.assertIn("=== REPLAY: 30 commands", out)
        self.assertRegex(out, r"judged .* wrong +false act +missed")


class EarlyCommitTest(unittest.TestCase):
    def test_scribe_is_counted_from_its_own_commit(self):
        now = [2.0]
        t = timing.Times(clock=lambda: now[0])
        t.mark("end")
        t.hearing("Pause.", np.zeros(16000, np.float32), 16000,
                  SimpleNamespace(ms=300, partials=[], asked_at=1.8), "id1")
        self.assertAlmostEqual(t.at["commit"], 1.8)
        self.assertAlmostEqual(t.at["scribe"], 2.1)


if __name__ == "__main__":
    unittest.main()
