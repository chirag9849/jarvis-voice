"""The order of a start (2026-12-25): the speech models load from its first moment, the mic
opens as soon as they are in, and what still loads then (Claude, the local Whisper) never
costs the first command. Fakes only: no model, no mic, no network, no data/."""
import inspect
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import app, eyes, listener, speechmodels

ROOT = Path(__file__).resolve().parent.parent


class MainOrder(unittest.TestCase):
    def run_main(self, *argv, single=True):
        did = []
        jarvis = SimpleNamespace(run=lambda typed: did.append("run"))

        def build(cfg, dry_run=False):
            did.append("build")
            return jarvis
        with mock.patch.multiple(
                app, _setup_logging=lambda: None, _app_package=lambda: None,
                load_config=lambda: {"llm": {}}, _notice=lambda *a, **k: None,
                refused=SimpleNamespace(install=lambda *a: None),
                whichbrowser=SimpleNamespace(setup=lambda cfg: None),
                _single_instance=lambda: did.append("only one?") or single,
                _is_running=lambda name: False, Jarvis=build,
                _load_early=lambda cfg: did.append("load") or "models"):
            try:
                app.main(list(argv))
            except SystemExit:
                did.append("exit")
        return did, jarvis

    def test_the_models_load_before_the_app_is_built(self):
        did, jarvis = self.run_main()
        self.assertEqual(did, ["only one?", "load", "build", "run"])
        self.assertEqual(jarvis._early, "models")

    def test_a_second_jarvis_loads_nothing(self):
        self.assertEqual(self.run_main(single=False)[0], ["only one?", "exit"])

    def test_typed_mode_loads_no_speech_models(self):
        self.assertEqual(self.run_main("--type")[0], ["only one?", "build", "run"])


class Models(unittest.TestCase):
    def test_speech_and_voice_load_side_by_side(self):
        both = threading.Barrier(2, timeout=5)      # broken when one waits for the other

        def part(name):
            return lambda cfg: both.wait() is None or name
        with mock.patch.object(speechmodels, "start_models", part("speech")), \
                mock.patch("jarvis.voiceid.VoiceID", part("voice")):
            speech, voice = app._load_early({"stt": {}, "voice": {}})
            self.assertEqual((speech.result(5), voice.result(5)), ("speech", "voice"))

    def test_a_model_that_fails_is_told_to_the_start(self):
        def broken(cfg):
            raise OSError("damaged model")
        with mock.patch.object(speechmodels, "start_models", broken), \
                mock.patch("jarvis.voiceid.VoiceID", lambda cfg: "voice"):
            speech, _ = app._load_early({"stt": {}, "voice": {}})
            with self.assertRaises(OSError):
                speech.result(5)

    def test_what_loads_them_keeps_the_word_pieces(self):
        def final(self):
            self._pieces = {"a"}
            return "final"
        with mock.patch.object(speechmodels.SpeechModels, "_load_online", lambda self: "online"), \
                mock.patch.object(speechmodels.SpeechModels, "_load_final", final):
            part, online, fin, _ = speechmodels.start_models({"threads": 1})
            self.assertEqual((online.result(5), fin.result(5)), ("online", "final"))
        self.assertEqual(part._pieces, {"a"})
        self.assertIsNone(listener.Listener._pieces)

    def test_loading_them_does_not_wait_for_the_listener(self):
        code = ("import sys, jarvis.speechmodels as s\n"
                "assert 'jarvis.listener' not in sys.modules and 'sounddevice' not in sys.modules\n")
        got = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                             text=True, timeout=60)
        self.assertEqual(got.returncode, 0, got.stderr[-500:])


class StartupOrder(unittest.TestCase):
    """_startup touches the real PC, so its order is read, not run."""

    def test_lanes_then_mic_then_claude(self):
        src = inspect.getsource(app.Jarvis._startup).replace(
            "self._ready(msg, notes, brain_thread)", inspect.getsource(app.Jarvis._ready))
        at = [src.index(s) for s in (
            "make_scribe(", "self._start_learning()", "self._start_habits()",
            "from .listener import Listener", "self.extras_on = True",
            "self.listener.start(self)", "        if brain_thread:\n            brain_thread.join()",
            "self._start_replay()")]
        self.assertEqual(at, sorted(at))


class FirstCommand(unittest.TestCase):
    def setUp(self):
        self.app = app.Jarvis.__new__(app.Jarvis)
        self.app.brain, self.app._cancel = None, threading.Event()

    def starting(self, brain, after=0.3):
        def work():
            time.sleep(after)
            self.app.brain = brain
        t = self.app._brain_starting = threading.Thread(target=work, daemon=True)
        t.start()
        self.addCleanup(t.join)

    def test_it_waits_for_claude(self):
        self.starting("claude")
        self.assertTrue(self.app._brain_up())
        self.assertEqual(self.app.brain, "claude")

    def test_it_goes_on_when_claude_does_not_start(self):
        self.starting(None, 0.1)
        self.assertFalse(self.app._brain_up())

    def test_terminate_ends_the_wait(self):
        self.starting("claude", 2.0)
        threading.Timer(0.1, self.app._cancel.set).start()
        t = time.monotonic()
        self.assertFalse(self.app._brain_up())
        self.assertLess(time.monotonic() - t, 1.5)

    def test_no_wait_later_or_in_tests(self):
        self.assertFalse(self.app._brain_up())
        self.app.brain = "claude"
        self.app._brain_starting = mock.Mock(side_effect=AssertionError)
        self.assertTrue(self.app._brain_up())


    def test_control_mode_waits_for_claude_first(self):
        # It chooses its way of talking once, when it opens: without Claude it kept the old one.
        src = inspect.getsource(app.Jarvis)
        self.assertIn("self._brain_up()", src[:src.index("control_start.comes_first(")][-300:])

    def test_the_eyes_come_up_with_claude(self):
        with mock.patch.object(eyes, "_eyes", None):
            t = threading.Thread(target=lambda: (time.sleep(0.2), setattr(eyes, "_eyes", "eyes")))
            with mock.patch.object(eyes, "starting", t):
                t.start()
                self.assertTrue(eyes.ready())
        with mock.patch.object(eyes, "_eyes", None), mock.patch.object(eyes, "starting", None):
            self.assertFalse(eyes.ready())


if __name__ == "__main__":
    unittest.main()
