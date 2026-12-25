"""The owner's own "Hey Jarvis" detector (jarvis.wakeword) and how the listener combines
it with the stock model (2026-11-17)."""
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import listener, wakeword as W

RATE = 16000


def tone(seconds, amp=0.3):
    t = np.arange(int(seconds * RATE)) / RATE
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


class CuttingTest(unittest.TestCase):
    def test_speech_end(self):
        clip = np.concatenate([np.zeros(RATE // 2, np.float32), tone(0.8),
                               np.zeros(RATE // 2, np.float32)])
        end = W.speech_end(clip)
        self.assertAlmostEqual(end / RATE, 1.3, delta=0.03)

    def test_windows_end_after_the_phrase(self):
        rng = np.random.default_rng(0)
        clip = np.concatenate([np.zeros(RATE // 2, np.float32) + 1e-4, tone(0.8),
                               np.zeros(RATE // 2, np.float32) + 1e-4])
        pos, hard = W.positive_windows([clip], rng, noises=[], per_clip=6)
        self.assertEqual(pos.shape, (6, W.WIN))
        self.assertGreater(len(hard), 0)
        # The phrase is near the end of every positive window, never cut off early.
        for w in pos:
            self.assertLess(W.WIN - W.speech_end(w), int(0.3 * RATE))

    def test_triggers_are_debounced(self):
        fired = np.zeros(200, bool)
        fired[[10, 11, 12, 100, 101, 190]] = True
        self.assertEqual(W.triggers(fired), 3)


class ListenerCombinesBothTest(unittest.TestCase):
    """Wake = stock >= its level, or personal >= its trigger while the stock model
    reacts at least `gate` (quiet) / its best over ~0.5 s reaches `play_gate` (sound)."""

    def listener(self, stocks, mine, playing=False, taken=None):
        lis = listener.Listener.__new__(listener.Listener)
        lis.state = "idle"
        mines = iter(mine if isinstance(mine, list) else [mine] * len(stocks))
        lis._ring = __import__("collections").deque(maxlen=30)
        lis._stock_recent = __import__("collections").deque(maxlen=6)
        lis.wake = mock.Mock()
        lis.wake.predict.side_effect = [{"hey_jarvis": s} for s in stocks]
        lis.wake_name = "hey_jarvis"
        lis.threshold = 0.3
        lis.personal = SimpleNamespace(score=lambda x: next(mines), threshold=0.98, gate=0.02,
                                       play_gate=0.005, last=None)
        lis._check_model_file = lambda now: None
        lis.learner = None
        lis._last_wake = 0.0
        lis._mic_hint_at = float("-inf")   # never shown (0.0 is "recent" on a machine up < 120 s)
        lis.overlay = mock.Mock()
        lis.voice = mock.Mock()
        lis.voice.score_wake.return_value = 0.8
        lis.voice.wake_is_plausible.return_value = True
        lis.pc_sound = SimpleNamespace(playing=lambda: playing, media_playing=lambda: False,
                                       mic_taken=lambda: taken)
        lis._begin = mock.Mock()
        lis._app = None
        return lis

    def woke(self, stock, mine, playing=False, taken=None, before=()):
        # The earlier steps have the stock score only; the personal model fires last.
        lis = self.listener(list(before) + [stock], [0.0] * len(before) + [mine], playing,
                            taken)
        for _ in range(len(before) + 1):
            lis._idle_step(np.zeros(1280, np.float32))
        return lis._begin.called

    def test_rule_while_quiet(self):
        self.assertTrue(self.woke(stock=0.45, mine=0.0))     # stock alone, as before
        self.assertTrue(self.woke(stock=0.03, mine=0.99))    # the owner's model, gated
        self.assertFalse(self.woke(stock=0.01, mine=0.99))   # stock silent: no
        self.assertFalse(self.woke(stock=0.1, mine=0.96))    # below the trigger: no
        # Quiet: only the stock score at that moment counts, not an earlier one.
        self.assertFalse(self.woke(stock=0.0, mine=0.99, before=[0.05]))

    def test_rule_while_sound_plays(self):
        # Under a video the stock model collapses; its best over the last ~0.5 s counts.
        self.assertTrue(self.woke(stock=0.0, mine=0.99, playing=True, before=[0.01]))
        self.assertTrue(self.woke(stock=0.006, mine=0.99, playing=True))
        self.assertFalse(self.woke(stock=0.0, mine=0.99, playing=True, before=[0.001]))

    def test_another_app_recording_means_not_for_jarvis(self):
        lis = self.listener([0.03], 0.99, taken="Wispr Flow")
        lis._idle_step(np.zeros(1280, np.float32))
        self.assertFalse(lis._begin.called)
        lis.overlay.message.assert_not_called()              # personal-only: silent
        lis = self.listener([0.6], 0.0, taken="Wispr Flow")
        lis._idle_step(np.zeros(1280, np.float32))
        self.assertFalse(lis._begin.called)
        lis.overlay.message.assert_called_once()             # a clear "Hey Jarvis": say why

    def test_no_personal_model_is_unchanged(self):
        lis = self.listener([0.1], 0.0)
        lis.personal = None
        lis._idle_step(np.zeros(1280, np.float32))
        self.assertFalse(lis._begin.called)


class RuleMathTest(unittest.TestCase):
    def test_recent_max_and_fires(self):
        s = np.array([0.0, 0.02, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], np.float32)
        np.testing.assert_allclose(W.recent_max(s, 3)[:5], [0.0, 0.02, 0.02, 0.02, 0.0])
        p = np.full(8, 0.99, np.float32)
        self.assertEqual(W.fires(p, s, 0.98, 0.01, 0.3).sum(), 1)            # same moment
        self.assertEqual(W.fires(p, s, 0.98, 0.01, 0.3, lookback=3).sum(), 3)

    def test_events_are_debounced_by_time(self):
        t = np.array([0.0, 0.5, 1.0, 10.0, 10.3, 30.0])
        self.assertEqual(W.events(t, np.ones(6, bool)), 3)
        self.assertEqual(W.events(t, np.zeros(6, bool)), 0)

    def test_old_model_files_still_load(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "m.npz"
            np.savez(f, w=np.zeros(1536, np.float32), b=np.float32(0), mean=np.zeros(1536),
                     std=np.ones(1536), threshold=np.float32(0.95))
            m = W.PersonalWake(f)
            self.assertEqual((m.gate, m.play_gate), (W.GATE, W.GATE))
            W.save({"w": np.zeros(1536, np.float32), "b": np.float32(0),
                    "mean": np.zeros(1536), "std": np.ones(1536)}, 0.98, f,
                   gate=np.float32(0.01), play_gate=np.float32(0.005))
            m = W.PersonalWake(f)
            self.assertAlmostEqual(m.threshold, 0.98, places=5)
            self.assertAlmostEqual(m.play_gate, 0.005, places=5)


    def test_model_file_is_closed_after_loading(self):
        # An open NpzFile locks the model file on Windows: a retrain couldn't replace it
        # and the listener's reload (a new PersonalWake when the file changes) failed.
        import tempfile
        from pathlib import Path
        from unittest import mock
        import sys
        import types
        opened = []
        real = np.load
        fake = types.ModuleType("openwakeword.utils")
        # the streaming extractor isn't used here
        fake.AudioFeatures = lambda **k: types.SimpleNamespace(raw_data_buffer=[])
        mods = {"openwakeword": types.ModuleType("openwakeword"), "openwakeword.utils": fake}

        def spy(*a, **k):
            f = real(*a, **k)
            opened.append(f)
            return f
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "m.npz"
            W.save({"w": np.ones(1536, np.float32), "b": np.float32(0),
                    "mean": np.zeros(1536), "std": np.ones(1536)}, 0.9, f)
            with mock.patch.dict(sys.modules, mods), mock.patch.object(W.np, "load", spy):
                m = W.PersonalWake(f)
            self.assertTrue(opened)
            self.assertTrue(all(z.fid is None for z in opened))     # closed
            self.assertEqual(float(m.m["w"].sum()), 1536.0)          # values still in memory
            self.assertEqual(m.dim, 1536)
            # The file can be replaced and loaded again (the listener's reload).
            f.unlink()
            W.save({"w": np.zeros(1536, np.float32), "b": np.float32(0),
                    "mean": np.zeros(1536), "std": np.ones(1536)}, 0.7, f)
            with mock.patch.dict(sys.modules, mods):
                self.assertAlmostEqual(W.PersonalWake(f).threshold, 0.7, places=5)

if __name__ == "__main__":
    unittest.main()
