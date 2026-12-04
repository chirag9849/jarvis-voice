"""Stress: long runs (design note, rule 24). Over a thousand commands and wakes through
the real app and listener code with fakes around them, a long stretch of wake learning,
hundreds of duck cycles, and many days of voice log: nothing may pile up (threads, memory,
file handles, files), and the state must come back clean after every command.

Fake clocks and patched sleeps: each test runs in seconds. Temp folders only.
"""
import gc
import json
import tempfile
import threading
import time
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import psutil

from jarvis import app as app_mod
from jarvis import duck, progress, voicelog, wakelearn
from jarvis.tools import Plan, Question, ToolError

from test_stress_helpers import (FakeBrain, FakeMedia, FakeTools, follow_question,
                                 make_app, make_listener, quiet_logs, tone)


def settle_threads(base: int, timeout: float = 5.0) -> int:
    """Wait (on events, not sleeps) for short-lived helper threads to end."""
    end = time.monotonic() + timeout
    while threading.active_count() > base and time.monotonic() < end:
        for t in threading.enumerate():
            if t is not threading.current_thread() and t.daemon:
                t.join(0.05)
    return threading.active_count()


class ThousandCommandsTest(unittest.TestCase):
    """1,200 commands through Listener._finish -> Jarvis.handle, every kind of ending:
    done, answered, ignored, a question and its answer, brain down, a tool error, an
    action that crashes, two steps, a question from the action, too quiet, 'terminate'
    while acting; a third of them over a turned-down video."""
    N, WARM = 1200, 200

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(app_mod.time, "sleep")
        p.start()
        self.addCleanup(p.stop)
        m = mock.patch("jarvis.media.shared", return_value=FakeMedia())
        m.start()
        self.addCleanup(m.stop)
        quiet_logs(self)

    def test_nothing_piles_up(self):
        i_box = {"i": 0}
        app_ref = {}

        def decide(text):
            k = i_box["i"] % 11
            if k == 3:
                raise RuntimeError("brain down")
            return {0: ("ignore", {}), 1: ("answer", {"text": "It's five."}),
                    2: ("video", {"vague": True}), 4: ("bad_tool", {}),
                    5: ("crashes", {}), 6: ("steps", {"steps": [
                        {"tool": "open_app", "args": {}}, {"tool": "volume", "args": {}}]}),
                    7: ("netflix_open", {}), 9: ("slow_stop", {})}.get(
                k, ("open_app", {"name": "youtube"}))

        def bad(args, ran):
            raise ToolError("No such app.")

        def crash():
            raise RuntimeError("Brave isn't open.")

        def stop_mid_action():
            app_ref["app"]._heard_stop()                 # 'terminate' while it runs
            return None
        special = {
            "video": lambda a, r: Plan("", lambda: None, ask="Which video?"),
            "bad_tool": bad,
            "crashes": lambda a, r: Plan("Crash", crash),
            "netflix_open": lambda a, r: Plan("Netflix", lambda: Question("Which show?")),
            "slow_stop": lambda a, r: Plan("Slow", stop_mid_action),
        }
        app = make_app(self.tmp.name, FakeBrain(decide), FakeTools(special))
        app_ref["app"] = app
        lis = make_listener(app.overlay)
        lis.voicelog = voicelog.VoiceLog(Path(self.tmp.name) / "voice_log", sync=True)
        audio, quiet = tone(0.3), np.zeros(4800, np.float32)
        proc = psutil.Process()
        base_threads = threading.active_count()
        handled = 0

        def one(i):
            nonlocal handled
            i_box["i"] = i
            if i % 3 == 0:
                app.duck_for_wake(strong=bool(i % 2))
            before = app.brain.calls
            lis._finish(quiet if i % 11 == 8 else audio, "open you", app, "open youtube")
            handled += app.brain.calls > before
            q = follow_question(lis)
            if q is not None:                              # the listener thread's _step
                lis._follow_request, lis._follow, lis.state = None, True, "listening"
            else:
                lis._follow = False
            if i % 11 == 10 and app._pending is not None:  # sometimes nobody answers
                app.cancel_follow_up()
                lis._follow = False

        for i in range(self.WARM):
            one(i)
        gc.collect()
        tracemalloc.start()
        snap0 = tracemalloc.take_snapshot()
        handles0 = proc.num_handles()
        for i in range(self.WARM, self.N):
            one(i)
        if app._pending is not None:
            app.cancel_follow_up()
        gc.collect()
        snap1 = tracemalloc.take_snapshot()
        tracemalloc.stop()
        grown = sum(s.size_diff for s in snap1.compare_to(snap0, "filename"))

        self.assertLess(grown, 2_000_000, f"memory grew {grown} bytes over 1,000 commands")
        self.assertLess(proc.num_handles() - handles0, 30)
        self.assertLessEqual(settle_threads(base_threads), base_threads + 1)
        self.assertFalse(app._busy.locked())
        self.assertIsNone(app._duck)
        self.assertEqual(app.ducker.ducks, app.ducker.restores)
        self.assertIsNone(progress._sink)
        self.assertLessEqual(len(app.memory.recent), 10)
        self.assertLess((Path(self.tmp.name) / "memory.json").stat().st_size, 20_000)
        log_lines = Path(app.cfg["commands"]["log"]).read_text(encoding="utf-8").splitlines()
        self.assertGreaterEqual(len(log_lines), handled)
        for line in log_lines:
            json.loads(line)                               # every line whole
        rows = (Path(self.tmp.name) / "voice_log" / "index.jsonl").read_text(
            encoding="utf-8").splitlines()
        self.assertEqual(len({json.loads(r)["id"] for r in rows}), len(rows))   # ids unique
        self.assertEqual(app.shutdowns, [])


class WakeLearnerLongRunTest(unittest.TestCase):
    """~30 minutes of idle listening for the learner (fake clock, 80 ms steps), with
    wakes and their outcomes now and then: its queues stay bounded and the data is
    flushed to files."""

    def test_bounded_and_flushed(self):
        clock = {"t": 1_800_000_000.0}
        with tempfile.TemporaryDirectory() as d:
            L = wakelearn.LiveLearner(Path(d), clock=lambda: clock["t"])
            feats = np.ones(wakelearn.DIM, np.float32)
            base = threading.active_count()
            peak_pending = 0
            for step in range(22_500):                  # 30 min of 80 ms steps
                clock["t"] += 0.08
                L.observe(feats, 0.5, 0.0, 0.0, 0.9)
                if step % 400 == 0:
                    L.woke(strong=step % 800 == 0)
                    L.outcome(("pos", "neg?", None)[step // 400 % 3])
                peak_pending = max(peak_pending, len(L._pending))
            L.flush(wait=True)
            self.assertLess(peak_pending, int(L.WAIT_S / 0.08 / L.HOP) + 5)
            self.assertLess(len(L._suspects), 5)
            self.assertEqual((L._neg, L._pos), ([], []))
            files = list(Path(d).glob("live_*.npz"))
            self.assertGreaterEqual(len(files), 5)
            live = wakelearn.load_live(Path(d))
            self.assertGreater(len(live["neg"]), 1000)
            self.assertLessEqual(settle_threads(base), base)


class DuckCyclesTest(unittest.TestCase):
    """500 turn-down / back-up cycles, the owner moving a slider now and then: no drift,
    nothing left down, no file left behind."""

    def test_no_drift(self):
        class Vol:
            def __init__(self, level):
                self.level = level

            def GetMasterVolume(self):
                return self.level

            def SetMasterVolume(self, v, ctx):
                self.level = v
        brave, spotify = Vol(0.8), Vol(0.53)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(duck.time, "sleep"):
            f = Path(d) / "ducked.json"
            dk = duck.Ducker(f, lister=lambda: [("brave.exe", 1, 1, brave),
                                                ("spotify.exe", 2, 1, spotify)],
                             sync=True, duck_to=0.15)
            want = 0.8
            for i in range(500):
                dk.duck()
                if i % 2:
                    dk.duck()                            # a second wake while down
                if i % 7 == 0:
                    want = round(0.3 + (i % 5) / 10, 2)  # he moves Brave's slider
                    brave.level = want
                dk.restore()
                self.assertAlmostEqual(brave.level, want, places=6)
                self.assertAlmostEqual(spotify.level, 0.53, places=6)
                self.assertFalse(dk.active)
            self.assertFalse(f.exists())


class VoiceLogManyDaysTest(unittest.TestCase):
    def test_old_days_go_and_the_cap_holds(self):
        now = {"t": 1_800_000_000.0}
        with tempfile.TemporaryDirectory() as d:
            vl = voicelog.VoiceLog(Path(d), max_mb=0.3, clock=lambda: now["t"], sync=True)
            audio = tone(1.0)                                     # ~32 KB a file
            with mock.patch.object(voicelog, "TRIM_EVERY", 5):
                for day in range(12):
                    for k in range(8):
                        vl.save(vl.new_id(), audio, {"heard": f"day {day} cmd {k}"},
                                wake=tone(0.5))
                        now["t"] += 60
                    now["t"] += 86400
            days = sorted(p.name for p in Path(d).iterdir() if p.is_dir())
            total = sum(f.stat().st_size for f in Path(d).rglob("*.wav"))
            self.assertLessEqual(len(days), 2)
            self.assertLess(total, 0.3 * 1024 * 1024 + 8 * 50_000)
            rows = (Path(d) / "index.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(rows), 96)


class LogSizeCapTest(unittest.TestCase):
    """data/command_log.jsonl and data/voice_log/index.jsonl grow by a line per command
    for ever; over the cap the file becomes <name>.1 (the older .1 goes) and a new one
    starts. Every line stays whole."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(voicelog, "LOG_MAX_BYTES", 4000)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(app_mod.time, "sleep")
        p.start()
        self.addCleanup(p.stop)
        quiet_logs(self)

    def test_command_log(self):
        app = make_app(self.tmp.name)
        log = Path(app.cfg["commands"]["log"])
        for i in range(200):
            app._log_command({"heard": f"open youtube {i}", "pad": "x" * 60})
        old = log.with_name(log.name + ".1")
        self.assertLessEqual(log.stat().st_size, 4000 + 200)
        self.assertLessEqual(old.stat().st_size, 4000 + 200)
        lines = old.read_text("utf-8").splitlines() + log.read_text("utf-8").splitlines()
        self.assertEqual(json.loads(lines[-1])["heard"], "open youtube 199")
        for line in lines:
            json.loads(line)
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()),
                         ["command_log.jsonl", "command_log.jsonl.1"])

    def test_voice_log_index(self):
        vl = voicelog.VoiceLog(Path(self.tmp.name) / "vl", sync=True)
        for i in range(60):
            vl.save(vl.new_id(), tone(0.05), {"heard": f"cmd {i}", "pad": "y" * 60})
        index = Path(self.tmp.name) / "vl" / "index.jsonl"
        self.assertLessEqual(index.stat().st_size, 4000 + 400)
        self.assertTrue(index.with_name("index.jsonl.1").exists())
        self.assertEqual(json.loads(index.read_text("utf-8").splitlines()[-1])["heard"],
                         "cmd 59")

    def test_a_missing_or_odd_path_is_left_alone(self):
        self.assertFalse(voicelog.rotate_if_big(Path(self.tmp.name) / "nope.jsonl"))
        self.assertFalse(voicelog.rotate_if_big(Path(self.tmp.name)))     # a folder


if __name__ == "__main__":
    unittest.main()
