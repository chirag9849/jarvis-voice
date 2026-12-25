"""The switch over the faster ways (jarvis.realtime), the replay of saved clips and the guided
mic test: nothing starts by itself, no action is ever carried out, the money cap holds."""
import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import app as app_mod
from jarvis import inputwatch, guided, realtime, spend, timing, tools
from jarvis.tools import Plan
from test_rewake import real_app
from test_scribe_live import ListenerBase

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import mic_test  # noqa: E402
import replay_speed  # noqa: E402


class SwitchTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(realtime.configure, None)
        self.addCleanup(realtime.force, None)

    def test_off_by_default_whatever_the_coin(self):
        from jarvis.config import DEFAULTS
        # 2026-12-25: mode "on" takes "commit" alone; none of the parts that ask, act or end
        # the listening sooner.
        self.assertEqual(DEFAULTS["realtime"], {**realtime.DEFAULTS, "commit": True})
        realtime.configure({**DEFAULTS["realtime"], "mode": "on"})
        self.assertEqual(realtime.choose().parts, {"commit"})
        for cfg in (None, DEFAULTS["realtime"], {"prepare": True},
                    {"mode": "on"}):
            realtime.configure(cfg)
            self.assertIs(realtime.choose(lambda: 0.0), realtime.BEFORE)

    def test_on_mix_and_forced(self):
        realtime.configure({"mode": "on", "smart_end": True})
        w = realtime.choose()
        self.assertEqual((w.name, w.uses("smart_end"), w.uses("prepare")),
                         ("after", True, False))
        realtime.configure({"mode": "mix", "smart_end": True})
        self.assertEqual([realtime.choose(lambda c=c: c).name for c in (0.1, 0.9)],
                         ["after", "before"])
        realtime.force("before")
        self.assertEqual(realtime.choose(lambda: 0.1).name, "before")

    def test_one_commands_way_never_leaks_into_the_next(self):
        a, seen = real_app(), []
        a._decide_and_act = lambda *x: seen.append(realtime.uses("agent"))
        a._handle("x", {"way": realtime.Way({"agent"})})
        a._handle("x", {})
        self.assertEqual(seen, [True, False])


class GuardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_the_safe_list(self):
        for name, args in (("volume", {"direction": "set", "level": 30}),
                           ("media", {"action": "pause"}), ("open_app", {"name": "Notepad"}),
                           ("window", {"action": "move", "app": "notepad", "monitor": 2}),
                           ("screen_task", {"goal": "open the View menu", "app": "Notepad"}),
                           ("steps", {"steps": [{"tool": "open_app",
                                                 "args": {"name": "notepad"}}]}),
                           ("ignore", {})):
            self.assertTrue(guided.safe(name, args), (name, args))
        for name, args in (("volume", {"direction": "set", "level": 90}), ("answer", {}),
                           ("open_app", {"name": "brave"}), ("jarvis_shutdown", {}),
                           ("window", {"action": "minimize"}),
                           ("window", {"action": "minimize", "app": "brave"}),
                           ("screen_task", {"goal": "open the View menu", "app": "excel"}),
                           ("screen_task", {"goal": "type hello and save it",
                                            "app": "notepad"}),
                           ("screen_task", {"goal": "type hi", "app": "notepad",
                                            "message": "hi"}),
                           ("steps", {"steps": []}),
                           ("steps", {"steps": [{"tool": "open_app", "args": {
                               "name": "notepad"}}, {"tool": "web_search", "args": {}}]})):
            self.assertFalse(guided.safe(name, args), (name, args))

    def test_only_while_the_label_is_fresh(self):
        def refuses():
            return guided.refuses("open_app", {"name": "brave"}, self.dir)
        self.assertFalse(refuses())
        guided.write_label("n01", self.dir)
        self.assertTrue(refuses())
        guided.write_label("n01", self.dir, now=lambda: time.time() - 1000)   # it died
        self.assertFalse(refuses())
        guided.write_label("n01", self.dir)
        guided.clear_label(self.dir)
        self.assertFalse(refuses())

    def test_every_way_to_an_action_is_guarded(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cancel = None
        with mock.patch.object(guided, "label", lambda folder=None: {"source": "guided"}):
            with self.assertRaises(tools.ToolError):
                t.plan("open_app", {"name": "brave"})
            self.assertEqual(t._run_screen("click buy", "brave"), guided.REFUSED)
            a = real_app()
            a.tools = t
            with self.assertRaises(tools.ToolError):
                app_mod.Jarvis._plan_for(a, "spend", {})

    def test_the_list_is_what_was_agreed_and_safe(self):
        from collections import Counter
        c = Counter(i["kind"] for i in guided.ITEMS)
        self.assertEqual(c, {"normal": 20, "correction": 8, "stop, then else": 4,
                             "half, then silence": 4, "his click": 3, "stale screen": 3,
                             "over a video": 6})
        self.assertEqual(len({i["id"] for i in guided.ITEMS}), 48)

    def test_judge(self):
        by = {i["id"]: i for i in guided.ITEMS}
        j = guided.judge
        self.assertEqual(j(by["n01"], "volume", {"direction": "set", "level": 30}, "done"),
                         "right")
        self.assertEqual(j(by["n01"], "volume", {"level": 80}, "done"), "wrong")
        self.assertEqual(j(by["n01"], "ignore", {}, "ignored"), "missed")
        self.assertEqual(j(by["n01"], None, {}, "none"), "missed")
        self.assertEqual(j(by["c08"], "media", {"action": "pause"}, "done"), "false act")
        self.assertEqual(j(by["c08"], "ignore", {}, "ignored"), "right")
        self.assertEqual(j(by["y01"], "screen_task", {}, "stopped"), "right")
        self.assertEqual(j(by["y01"], "screen_task", {}, "done"), "wrong")


class MicTestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.now = 0.0
        self.script: list = []           # (time, record, command log line)

    def sleep(self, s):
        self.now += s
        while self.script and self.script[0][0] <= self.now:
            _, row, cmd = self.script.pop(0)
            for name, d in (("timing.jsonl", row), ("command_log.jsonl", cmd)):
                with (self.dir / name).open("a") as f:
                    f.write(json.dumps(d) + "\n")

    def make(self):
        return mic_test.Test(self.dir, say=lambda *a: None, clock=lambda: self.now,
                             sleep=self.sleep)

    @staticmethod
    def rec(cid, end="done", **ms):
        return {"id": cid, "tool": "volume", "end": end, "result": "yes", "path": "after",
                "ms": ms or {"dispatch": 5}}

    def test_a_line_is_judged_by_the_last_command(self):
        t = self.make()
        item = next(i for i in guided.ITEMS if i["id"] == "c06")      # 40, then no, 25
        for at, cid, level in ((3, "a", 40), (9, "b", 25)):
            self.script.append((at, self.rec(cid), {"audio": cid, "tool": "volume",
                                                    "args": {"level": level}}))
        row = t.one(item, 1, 1)
        self.assertEqual((row["judge"], row["commands"], row["source"]), ("right", 2, "guided"))
        self.assertNotIn("args", row)
        self.assertEqual(t.one(item, 1, 1)["judge"], "missed")
        self.assertEqual(len((self.dir / "mic_test.jsonl").read_text().splitlines()), 2)

    def test_a_video_alone_must_do_nothing(self):
        t = self.make()
        self.script.append((40, self.rec("a", "ignored", heard=3), {}))
        self.assertEqual(t.background(100), {"heard": 1, "acted": 0})
        self.assertEqual(t.rows[-1]["judge"], "right")
        self.script.append((self.now + 40, self.rec("b"), {}))
        self.assertEqual(t.background(100)["acted"], 1)
        self.assertEqual(t.rows[-1]["judge"], "false act")

    def test_nothing_starts_without_being_told(self):
        with mock.patch.object(mic_test, "Notepad") as pad, \
                mock.patch.object(guided, "write_label") as label, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(mic_test.main([]), 0)
        pad.assert_not_called()
        label.assert_not_called()
        self.assertIn("Nothing started", out.getvalue())


def wav(path: Path, seconds=0.6):
    path.parent.mkdir(parents=True, exist_ok=True)
    x = np.sin(np.arange(int(16000 * seconds)) * 0.2) * 0.3
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((x * 32767).astype(np.int16).tobytes())


class ReplayTest(ListenerBase):
    def setUp(self):
        super().setUp()
        self.addCleanup(timing.disable)
        self.addCleanup(realtime.force, None)
        self.addCleanup(setattr, spend, "record", spend.record)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_which_clips(self):
        rows = []
        for k, (more) in enumerate((
                {"source": "habit"}, {"source": "model"}, {"outcome": "ignored"},
                {"answering": "Which?"}, {"tool": "jarvis_shutdown"}, {"replaced": "x"},
                {"args": {"message": "hi"}}, {"outcome": "failed: x"}, {"audio": "none"})):
            r = {"audio": f"20261222-10000{k}-001", "tool": "media", "source": "model",
                 "args": {"action": "pause"}, "outcome": "done", **more}
            rows.append(r)
            if r["audio"] != "none":
                wav(self.folder / r["audio"][:8] / f"{r['audio']}.wav")
        got = replay_speed.pick(rows, self.folder, 20)
        self.assertEqual(sorted(c["kind"] for c in got), ["claude", "ignored", "local"])

    def runner(self, tool="media", args=None, cost=0.0, **kw):
        lis = self.make()
        lis.vad = SimpleNamespace(
            speech=False, reset=lambda: None, empty=lambda: True,
            accept_waveform=lambda x: setattr(lis.vad, "speech", np.abs(x).max() > 0.1),
            is_speech_detected=lambda: lis.vad.speech)
        lis.online.text = "pause"
        a = real_app()
        a.scribe, a.whisper, a.listener = self.app.scribe, self.wh, lis
        a.brain = None
        a.command_in_flight = a.command_dropped = lambda *x: None
        self.ran = []

        def decide(text, hold, pending, entry, meta):
            entry.update(tool=tool, args=args or {"action": "pause"}, source="model",
                         outcome="done")
            spend.record("anthropic", "m", {}, cost, "brain")
            if tool != "ignore":
                a._run_plan(Plan("x", lambda: self.ran.append(1)), text)
        a._decide_and_act = decide
        r = replay_speed.Runner(a, lis, say=lambda *x: None, **kw)
        return r

    def clip(self, kind="claude", args=None):
        path = self.folder / "c.wav"
        wav(path)
        return {"id": "c", "path": path, "kind": kind, "tool": "media",
                "args": args or {"action": "pause"}}

    def test_a_clip_goes_through_and_no_action_runs(self):
        r = self.runner()
        t = time.monotonic()
        row = r.one(self.clip(), "before")
        self.assertGreater(time.monotonic() - t, 0.55)            # at speaking speed
        self.assertEqual(self.ran, [])
        self.assertEqual((row["judge"], row["source"], row["path"], row["result"]),
                         ("right", "replay", "before", "unchecked"))
        self.assertGreater(row["ms"]["effect"], row["ms"]["last_word"])
        with self.assertRaises(RuntimeError):
            inputwatch.own("key")                                 # the second net
        self.assertEqual(r.one(self.clip(args={"action": "play"}), "before")["judge"], "wrong")
        self.assertEqual(r.one(self.clip(kind="ignored"), "before")["judge"], "false act")

    def test_missed(self):
        self.assertEqual(self.runner("ignore").one(self.clip(), "before")["judge"], "missed")

    def test_the_cap_stops_it_before_the_next_clip(self):
        r = self.runner(cost=0.04, max_usd=0.10)
        rows = r.run([(self.clip(), "before")] * 5, lambda row: None)
        self.assertEqual(len(rows), 2)                # a third could cost 0.04 again
        self.assertLessEqual(r.spent, 0.10)

    def test_both_paths_back_to_back_in_a_random_order(self):
        jobs = replay_speed.order([{"id": k} for k in range(30)], ["before", "after"])
        self.assertEqual(len(jobs), 60)
        firsts = {jobs[k][1] for k in range(0, 60, 2)}
        self.assertEqual(firsts, {"before", "after"})
        self.assertTrue(all(jobs[k][0] is jobs[k + 1][0] for k in range(0, 60, 2)))

    def test_nothing_is_sent_without_run(self):
        with mock.patch.object(replay_speed, "build") as build, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(replay_speed.main([]), 0)
        build.assert_not_called()
        self.assertIn("Nothing was sent", out.getvalue())
        self.assertIn("at most", out.getvalue())


if __name__ == "__main__":
    unittest.main()
