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
from unittest import mock

import numpy as np

from jarvis import app as app_mod
from jarvis import guided, realtime, tools
from test_rewake import real_app

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import mic_test  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
