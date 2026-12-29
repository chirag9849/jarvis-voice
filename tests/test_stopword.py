"""The owner's trained "terminate" (design note: "it quickly catches my 'terminate'
word"). Fake models and fake mic frames: never the real mic, never data/."""
import tempfile
import threading
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import stopword, wakeword


class PickThresholdTest(unittest.TestCase):
    POS = np.array([0.999, 0.998, 0.995, 0.993, 0.983, 0.964, 0.728])   # 21:47, held out

    def test_nothing_of_his_over_it_and_never_below_the_floor(self):
        own = [np.array([0.1, 0.77, 0.2])]               # his talk topped at 0.77
        t, caught = stopword.pick_threshold(self.POS, own, np.array([0.5]))
        self.assertEqual((t, caught), (0.9, 6))           # the floor, not 0.78

    def test_his_talk_snippets_push_it_up(self):
        t, _ = stopword.pick_threshold(self.POS, [np.zeros(5)], np.array([0.5]),
                                       spot=np.array([0.1, 0.951]))
        self.assertEqual(t, 0.96)

    def test_one_clip_of_someone_else_is_allowed_two_are_not(self):
        t, _ = stopword.pick_threshold(self.POS, [np.zeros(5)], np.array([0.999, 0.3]))
        self.assertEqual(t, 0.9)
        t, _ = stopword.pick_threshold(self.POS, [np.zeros(5)], np.array([0.999, 0.978]))
        self.assertEqual(t, 0.98)

    def test_nothing_clean_still_gives_a_level(self):
        t, caught = stopword.pick_threshold(self.POS, [np.ones(3)], np.array([0.1]))
        self.assertEqual((t, caught), (0.999, 1))


class PersonalStopTest(unittest.TestCase):
    def test_scores_the_wake_models_features(self):
        d = 16 * 96
        model = {"w": np.ones(d, np.float32) * 0.01, "b": np.float32(-1.0),
                 "mean": np.zeros(d, np.float32), "std": np.ones(d, np.float32)}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stop.npz"
            wakeword.save(model, 0.9, path)
            m = stopword.PersonalStop(path)
        self.assertEqual(m.threshold, np.float32(0.9))
        self.assertGreater(m.score(np.full(d, 10.0)), 0.99)    # 0.01*10*1536 - 1 >> 0
        self.assertLess(m.score(np.zeros(d)), 0.5)
        self.assertEqual(m.score(None), 0.0)                   # no features yet
        self.assertEqual(m.score(np.zeros(5)), 0.0)            # another feature size


def listener(stop_score):
    from jarvis.listener import Listener
    lis = Listener.__new__(Listener)
    lis.vad = SimpleNamespace(reset=lambda: None)
    lis._ring = deque(maxlen=4)
    lis.wake = SimpleNamespace(predict=lambda x: {})
    lis.wake_name = "hey_jarvis"
    lis.personal = SimpleNamespace(score=lambda x: 0.0, last=np.zeros(3), threshold=0.9,
                                   gate=0.03, play_gate=0.03)
    lis._check_model_file = lambda now: None
    lis.learner = None
    lis._stock_recent = deque(maxlen=6)
    # Nothing else recording: since 2026-11-18 12:24 "terminate" while Wispr Flow records
    # is his words there, not a stop (test_input_and_allowed.WisprTerminateTest).
    lis.pc_sound = SimpleNamespace(playing=lambda: False, mic_taken=lambda: None)
    lis.threshold = 0.5
    lis._last_wake = 0.0
    lis.stop_model = SimpleNamespace(score=lambda f: stop_score, threshold=0.9)
    lis.on_stop = mock.Mock()
    # The speech recogniser's ear (the old one), hearing nothing here.
    stream = SimpleNamespace(accept_waveform=lambda rate, x: None)
    lis.online = SimpleNamespace(create_stream=lambda: stream, is_ready=lambda s: False,
                                 get_result=lambda s: "")
    lis._stop_stream = None
    lis._stop_sent = False
    lis.stop_word = "terminate"
    return lis


class LiveStopTest(unittest.TestCase):
    """While a command runs the listener is "busy" (app.handle runs the whole action)."""
    def test_fires_once_then_waits(self):
        lis = listener(0.97)
        x = np.zeros(1280, np.float32)
        lis._busy_step(x, app=None)
        lis._busy_step(x, app=None)               # debounced
        lis.on_stop.assert_called_once()

    def test_below_the_level_nothing(self):
        lis = listener(0.5)
        lis._busy_step(np.zeros(1280, np.float32), app=None)
        lis.on_stop.assert_not_called()

    def test_without_a_trained_model_the_old_ear_still_works(self):
        lis = listener(0.0)
        lis.stop_model = None
        lis.online.get_result = lambda s: "okay terminate"
        app = mock.Mock()
        lis._busy_step(np.zeros(1280, np.float32), app)
        app.request_stop.assert_called_once()


class NeuralModelTest(unittest.TestCase):
    def test_saved_net_scores_live_features(self):
        d = 8
        m = {"W1": np.eye(d, 4, dtype=np.float32), "b1": np.zeros(4, np.float32),
             "W2": np.ones(4, np.float32) * 3, "b2": np.float32(-2.0),
             "mean": np.zeros(d, np.float32), "std": np.ones(d, np.float32)}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stop.npz"
            np.savez(path, **m, threshold=np.float32(0.95), when="now")
            s = stopword.PersonalStop(path)
        self.assertAlmostEqual(s.threshold, 0.95, places=5)
        self.assertGreater(s.score(np.ones(d)), 0.99)            # relu(1)*3*4 - 2 = 10
        self.assertLess(s.score(np.zeros(d)), 0.2)
        self.assertEqual(s.score(np.ones(3)), 0.0)


class LearningFromUseTest(unittest.TestCase):
    def test_real_terminates_become_positives(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertIsNone(stopword.live_positives(folder))
            frames = [np.full(5, i, np.float32) for i in range(20)]
            stopword.save_live(frames, folder)
            rows = stopword.live_positives(folder)
        self.assertEqual(rows.shape, (8, 5))
        self.assertEqual(rows[0, 0], 11)                     # 0.1-0.6 s before the text
        self.assertEqual(rows[-1, 0], 18)

    def test_the_recogniser_hearing_it_saves_an_example(self):
        lis = listener(0.0)
        lis.online.get_result = lambda s: "terminate"
        lis.personal.last = np.ones(3)
        app = mock.Mock()
        with mock.patch.object(stopword, "save_live") as save:
            lis._busy_step(np.zeros(1280, np.float32), app)
        app.request_stop.assert_called_once()
        self.assertEqual(len(save.call_args.args[0]), 1)


class EarLoadTest(unittest.TestCase):
    def test_a_listen_right_after_the_start_waits_for_the_ear_still_loading(self):
        from concurrent.futures import ThreadPoolExecutor
        from jarvis.listener import Listener
        lis, ear, gate = object.__new__(Listener), object(), threading.Event()
        with ThreadPoolExecutor(1) as pool:
            lis.ear = pool.submit(lambda: gate.wait(5) and ear)
            threading.Timer(0.05, gate.set).start()
            self.assertIs(lis._stop_ear(), ear)
        self.assertIs(lis._stop_ear(), ear)


class AppStopTest(unittest.TestCase):
    def app(self):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a._busy = threading.Lock()
        a._cancel = threading.Event()
        a.overlay = mock.Mock()
        return a

    def test_stops_only_while_busy(self):
        a = self.app()
        a._heard_stop()
        self.assertFalse(a._cancel.is_set())      # idle: nothing to stop
        with a._busy:
            a._heard_stop()
        self.assertTrue(a._cancel.is_set())
        a.overlay.working.assert_called_once_with("Stopping", "Terminate")


if __name__ == "__main__":
    unittest.main()
