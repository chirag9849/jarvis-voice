"""One local Whisper (design note: free graphics memory): large-v3-turbo for
the English and the Hindi pass on one server; "two" brings back large-v3 + a turbo Hindi
server. And no graphics card while he plays (owner 02:10, a hard rule): a GPU game stops
the server, its end starts it again.

Fakes only: no whisper-server is started (launch and wait are faked), no GPU, no real
games module, files in a temp folder."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import spend, whisper
from jarvis.config import DEFAULTS

WAIT = 5.0
REAL_WAIT_UP = whisper.Whisper._wait_up


def wait_for(cond, timeout=WAIT):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return cond()


class FakeProc:
    def __init__(self, model, port):
        self.model, self.port, self.pid = Path(model).name, port, 4242
        self.ended = False

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.ended = True


class FakeGames:
    """jarvis.games' face: gpu_game() -> name or None."""

    def __init__(self, game=None):
        self.game = game

    def gpu_game(self):
        if isinstance(self.game, Exception):
            raise self.game
        return self.game


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        for f in ("whisper-server.exe", "turbo.bin", "large.bin"):
            (d / f).write_bytes(b"x")
        self.cfg = {"exe": str(d / "whisper-server.exe"), "setup": "one",
                    "model": str(d / "turbo.bin"), "large_model": str(d / "large.bin"),
                    "hindi_model": str(d / "turbo.bin"), "port": 8766, "hindi_port": 8767,
                    "timeout": 3.0, "hindi_timeout": 1.5, "game_check_s": 0.01,
                    "upkeep_s": 0.01, "hindi_idle_s": 0.05}
        self.dir = d
        self.launched: list[FakeProc] = []
        self.up_ok = True

        def launch(w, model, port):
            p = FakeProc(model, port)
            self.launched.append(p)
            return p
        for p in (mock.patch.object(whisper.Whisper, "_launch", launch),
                  mock.patch.object(whisper.Whisper, "_wait_up",
                                    lambda w, proc, url, s: self.up_ok)):
            p.start()
            self.addCleanup(p.stop)

    def make(self, games=None, **cfg):
        with mock.patch.object(whisper, "_games", return_value=games):
            w = whisper.Whisper(dict(self.cfg, **cfg))
            w.start()
        self.addCleanup(w.stop)
        return w


class Setups(Base):
    def test_the_defaults_are_large_v3_with_hindi_on_demand(self):
        d = DEFAULTS["stt"]["whisper"]           # design note
        self.assertEqual((d["setup"], d["hindi_on_demand"], d["hindi_idle_s"]),
                         ("two", True, 2.5))
        self.assertTrue(d["large_model"].endswith("ggml-large-v3-q5_0.bin"))
        self.assertTrue(d["hindi_model"].endswith("ggml-large-v3-turbo-q5_0.bin"))
        self.assertTrue(d["model"].endswith("ggml-large-v3-turbo-q5_0.bin"))   # "one"

    def test_one_server_does_both_passes(self):
        w = self.make()
        self.assertEqual([(p.model, p.port) for p in self.launched], [("turbo.bin", 8766)])
        self.assertTrue(w.ready)
        self.assertTrue(w.shared)
        calls = []
        with mock.patch.object(whisper.Whisper, "_post", side_effect=lambda url, a, lang, t:
                               calls.append((url, lang, t)) or "ok"):
            w.transcribe(np.zeros(1600, np.float32))
            w.transcribe(np.zeros(1600, np.float32), language="hi")
        self.assertEqual(calls, [("http://127.0.0.1:8766", None, 3.0),
                                 ("http://127.0.0.1:8766", "hi", 1.5)])

    def test_two_always_on_is_large_v3_plus_a_turbo_hindi_server(self):
        w = self.make(setup="two", hindi_on_demand=False)
        self.assertEqual([(p.model, p.port) for p in self.launched],
                         [("large.bin", 8766), ("turbo.bin", 8767)])
        self.assertFalse(w.shared)
        self.assertEqual(w.hindi_url, "http://127.0.0.1:8767")

    def test_a_failed_start_leaves_nothing_running(self):
        self.up_ok = False
        w = whisper.Whisper(dict(self.cfg))
        with mock.patch.object(whisper, "_games", return_value=None):
            with self.assertRaises(RuntimeError):
                w.start()
        self.assertFalse(w.ready)
        self.assertTrue(all(p.ended for p in self.launched))


class Games(Base):
    def test_no_games_module_means_no_game_and_no_watcher(self):
        w = self.make(games=None)
        self.assertTrue(w.ready)
        self.assertIsNone(w._watcher)
        with mock.patch.object(whisper, "_games", return_value=None):
            self.assertIsNone(whisper.game_now())

    def test_a_game_at_start_leaves_it_off_until_the_game_ends(self):
        games = FakeGames("cs2.exe")
        w = self.make(games=games)
        self.assertEqual(self.launched, [])           # the GPU stays the game's
        self.assertFalse(w.ready)
        self.assertEqual(w.gaming, "cs2.exe")
        with self.assertRaises(whisper.WhisperOff):   # nothing waits on it
            w.transcribe(np.zeros(1600, np.float32))
        games.game = None                              # he stopped playing
        self.assertTrue(wait_for(lambda: w.ready))
        self.assertEqual(len(self.launched), 1)
        self.assertIsNone(w.gaming)
        self.assertIsNotNone(w.restart_s)
        with mock.patch.object(whisper.Whisper, "_post", return_value="ok"):
            self.assertEqual(w.transcribe(np.zeros(1600, np.float32)), "ok")

    def test_a_game_starting_stops_it_and_its_end_starts_it_again(self):
        games = FakeGames(None)
        w = self.make(games=games)
        first = self.launched[0]
        games.game = "FortniteClient-Win64-Shipping.exe"
        self.assertTrue(wait_for(lambda: first.ended))
        self.assertFalse(w.ready)
        self.assertIsNone(w.proc)
        with self.assertRaises(whisper.WhisperOff):
            w.transcribe(np.zeros(1600, np.float32))
        games.game = None
        self.assertTrue(wait_for(lambda: w.ready))
        self.assertEqual(len(self.launched), 2)
        self.assertFalse(self.launched[1].ended)

    def test_a_failed_start_after_the_game_is_tried_again_later(self):
        games = FakeGames("cs2.exe")
        w = self.make(games=games)
        self.up_ok = False
        games.game = None
        self.assertTrue(wait_for(lambda: len(self.launched) == 1))
        self.assertTrue(wait_for(lambda: self.launched[0].ended))
        self.assertFalse(w.ready)
        self.assertIsNone(w.gaming)
        time.sleep(0.1)
        self.assertEqual(len(self.launched), 1)        # not every check: 30 s later
        with self.assertRaises(whisper.WhisperOff):
            w.transcribe(np.zeros(1600, np.float32))

    def test_a_broken_games_module_counts_as_no_game(self):
        w = self.make(games=FakeGames(RuntimeError("boom")))
        self.assertTrue(w.ready)
        time.sleep(0.05)
        self.assertTrue(w.ready)
        self.assertEqual(len(self.launched), 1)

    def test_is_gaming_alone_is_enough(self):
        games = SimpleNamespace(is_gaming=lambda: True)
        self.assertEqual(whisper.game_now(games), "a game")
        self.assertIsNone(whisper.game_now(SimpleNamespace(is_gaming=lambda: False)))

    def test_stop_ends_the_watch(self):
        games = FakeGames(None)
        w = self.make(games=games)
        w.stop()
        w._watcher.join(WAIT)
        self.assertFalse(w._watcher.is_alive())
        self.assertTrue(self.launched[0].ended)


class StartsAgain(Base):
    """A server that failed to start or died is started again (20 Dec 2026: one failed
    start at sign-in left it off for 12.5 hours). _game_step by hand, with a fake clock."""

    def setUp(self):
        super().setUp()
        self.now = 1000.0
        p = mock.patch.object(whisper.time, "monotonic", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(whisper.Whisper, "_upkeep")    # no thread of its own here
        q.start()
        self.addCleanup(q.stop)

    def begin(self, games=None):
        with mock.patch.object(whisper, "_games", return_value=games):
            w = whisper.Whisper(dict(self.cfg))
            w.start(keep_trying=True)
        self.addCleanup(w.stop)
        return w

    def running(self):
        return [p for p in self.launched if not p.ended]

    def test_a_failed_start_is_tried_again_with_growing_pauses(self):
        self.up_ok = False
        w = self.begin()
        self.assertFalse(w.ready)
        self.assertIsNotNone(w._watcher)
        with self.assertRaises(whisper.WhisperOff):          # nothing waits on it
            w.transcribe(np.zeros(1600, np.float32))
        at, starts = w._later(), []
        for _ in range(3600):                                # two hours, 2 s apart
            before = len(self.launched)
            at = w._game_step(at)
            if len(self.launched) > before:
                starts.append(self.now)
            self.assertLessEqual(len(self.running()), 1)
            self.now += 2
        gaps = [b - a for a, b in zip([1000.0] + starts, starts)]
        self.assertEqual(gaps[:7], [30, 60, 120, 240, 480, 600, 600])
        self.up_ok = True
        self.now = at
        w._game_step(at)
        self.assertTrue(w.ready)
        self.assertEqual(len(self.running()), 1)

    def test_a_server_that_died_is_started_again(self):
        w = self.begin()
        self.assertTrue(w.ready)
        at = w._game_step(0.0)
        self.assertEqual(len(self.launched), 1)              # it runs: nothing to do
        self.launched[0].ended = True                        # it crashed
        at = w._game_step(at)
        self.assertFalse(w.ready)                            # no command waits on it
        self.now = at - 1
        at = w._game_step(at)
        self.assertEqual(len(self.launched), 1)
        self.now += 1
        w._game_step(at)
        self.assertTrue(w.ready)
        self.assertEqual(len(self.running()), 1)

    def test_one_that_keeps_dying_waits_longer_each_time(self):
        w, at, pauses = self.begin(), 0.0, []
        for _ in range(3):
            self.launched[-1].ended = True
            at = w._game_step(at)
            pauses.append(at - self.now)
            self.now = at
            at = w._game_step(at)
        self.assertEqual(pauses, [30, 60, 120])
        self.now += whisper.STEADY_S                         # then it ran fine for a while
        self.launched[-1].ended = True
        self.assertEqual(w._game_step(at) - self.now, 30)

    def test_never_started_while_a_game_runs(self):
        games = FakeGames(None)
        self.up_ok = False
        w = self.begin(games)
        at = w._later()
        games.game, self.up_ok, self.now = "cs2.exe", True, at + 1000
        at = w._game_step(at)
        self.assertEqual(len(self.launched), 1)              # only the first, failed one
        games.game = None
        w._game_step(at)
        self.assertTrue(w.ready)

    def test_a_game_that_begins_during_a_start_ends_that_start(self):
        w, games = self.begin(FakeGames(None)), FakeGames("cs2.exe")
        w._games = games
        with mock.patch.object(whisper.Whisper, "_post", side_effect=AssertionError):
            self.assertFalse(REAL_WAIT_UP(w, FakeProc("m", 1), "u", 30.0))

    def test_a_leftover_server_ends_before_the_next_starts(self):
        w = self.begin()
        w.ready = False                                      # up, but its start went wrong
        w._game_step(0.0)
        self.assertEqual(len(self.launched), 2)
        self.assertEqual(self.running(), [self.launched[1]])


class StartsAgainWatch(Base):
    def test_the_watch_itself_brings_it_back(self):
        self.up_ok = False
        with mock.patch.object(whisper, "RETRY_S", 0.02),                 mock.patch.object(whisper, "_games", return_value=None):
            w = whisper.Whisper(dict(self.cfg))
            w.start(keep_trying=True)
        self.addCleanup(w.stop)
        self.assertFalse(w.ready)
        self.up_ok = True
        self.assertTrue(wait_for(lambda: w.ready))
        self.launched[-1].ended = True                       # and after a crash
        n = len(self.launched)
        self.assertTrue(wait_for(lambda: len(self.launched) > n and w.ready))


class HindiOnDemand(Base):
    """The Hindi server only when the Hindi line can matter (design note)."""

    def setUp(self):
        super().setUp()
        for name in ("LEDGER", "STATE", "COMMAND_LOG"):
            q = mock.patch.object(spend, name, getattr(spend, name))
            q.start()
            self.addCleanup(q.stop)
        spend.enable({}, ledger=self.dir / "spend.jsonl", state=self.dir / "state.json",
                     command_log=self.dir / "log.jsonl", notify=lambda *a: None)
        self.addCleanup(spend.disable)

    def hindi(self):
        return [p for p in self.launched if p.port == 8767]

    def test_only_the_english_server_at_start(self):
        w = self.make(setup="two")
        self.assertEqual([(p.model, p.port) for p in self.launched], [("large.bin", 8766)])
        self.assertTrue(w.hindi_on_demand)
        self.assertFalse(w.shared)
        self.assertFalse(w.hindi_ready)
        with self.assertRaises(whisper.WhisperOff):   # never large-v3 in Hindi mode
            w.transcribe(np.zeros(1600, np.float32), language="hi")

    def test_loaded_when_wanted_and_unloaded_after_its_idle_time(self):
        w = self.make(setup="two")
        self.assertTrue(w.want_hindi("ElevenLabs didn't answer in time").wait(WAIT))
        self.assertTrue(w.hindi_ready)
        self.assertEqual([(p.model, p.port) for p in self.hindi()], [("turbo.bin", 8767)])
        with mock.patch.object(whisper.Whisper, "_post", return_value="हिंदी") as post:
            self.assertEqual(w.transcribe(np.zeros(1600, np.float32), language="hi"), "हिंदी")
        self.assertEqual(post.call_args.args[0], "http://127.0.0.1:8767")
        self.assertTrue(wait_for(lambda: not w.hindi_ready))   # hindi_idle_s after use
        self.assertTrue(self.hindi()[0].ended)
        self.assertTrue(w.ready)                               # English stays loaded

    def test_kept_loaded_while_elevenlabs_is_paused_for_credit(self):
        w = self.make(setup="two")
        spend.pause("elevenlabs", "quota_exceeded")
        self.assertTrue(wait_for(lambda: w.hindi_ready))       # preloaded, nobody asked
        time.sleep(0.2)                                         # well past hindi_idle_s
        self.assertTrue(w.hindi_ready)
        self.assertEqual(len(self.hindi()), 1)
        spend.resume("elevenlabs")
        self.assertTrue(wait_for(lambda: not w.hindi_ready))   # unloaded after he resumes

    def test_never_loaded_during_a_game(self):
        games = FakeGames("cs2.exe")
        w = self.make(setup="two", games=games)
        self.assertTrue(w.want_hindi("ElevenLabs didn't answer in time").wait(WAIT))
        self.assertFalse(w.hindi_ready)
        spend.pause("elevenlabs", "quota_exceeded")
        time.sleep(0.1)
        self.assertEqual(self.launched, [])

    def test_a_game_unloads_it_with_the_english_server(self):
        games = FakeGames(None)
        w = self.make(setup="two", games=games)
        spend.pause("elevenlabs", "quota_exceeded")
        self.assertTrue(wait_for(lambda: w.hindi_ready))
        games.game = "FIFA.exe"
        self.assertTrue(wait_for(lambda: not w.ready and not w.hindi_ready))
        self.assertTrue(all(p.ended for p in self.launched))
        time.sleep(0.1)
        self.assertEqual(len(self.hindi()), 1)                 # not reloaded while he plays

    def test_a_slow_load_is_one_load(self):
        w = self.make(setup="two")
        gate = threading.Event()
        self.addCleanup(gate.set)
        with mock.patch.object(whisper.Whisper, "_wait_up",
                               lambda w_, proc, url, s: gate.wait(WAIT)):
            first = w.want_hindi("a")
            second = w.want_hindi("b")
            self.assertIs(first, second)
            self.assertFalse(first.wait(0.05))                  # still loading
            gate.set()
            self.assertTrue(first.wait(WAIT))
        self.assertEqual(len(self.hindi()), 1)


if __name__ == "__main__":
    unittest.main()
