"""Stress: odd inputs (design note, rule 24): empty, huge, non-ASCII, Devanagari-only,
emoji, control characters, only "Hey Jarvis", repeated words, Whisper's stock phrases; and
odd audio: empty, one sample, clipping, NaN / inf, silence, very long. Nothing may crash,
hang (catastrophic regex backtracking) or leave the box, the lock or the sound wrong.

Fakes only; no models, no Claude, no windows. Print-free (Devanagari stays in asserts).
"""
import tempfile
import time
import unittest
from unittest import mock

import numpy as np

from jarvis import app as app_mod
from jarvis import brain, commands, hinglish, listener, whisper

from test_stress_helpers import FakeBrain, FakeMedia, FakeTools, make_app, make_listener, quiet_logs

ODD = ["", " ", "﻿", "﻿﻿", "\x00", "\t\n", "Hey Jarvis", "hey jarvis.",
       "Hey Jarvis Hey Jarvis Hey Jarvis", "जार्विस यूट्यूब खोलो", "सीधे मौत चलाओ",
       "🎵🎵🎵", "play " * 2000, "a" * 20000, "terminate", "Terminated.", "TERMINATOR",
       "terminal settings", "play\nnetflix", "...", "[BLANK_AUDIO]", "[Music]", "♪",
       "Thank you. " * 300, "ok " * 5000, "１２３", "‮evil", "play %s %d {0} {x}",
       '{"tool": "jarvis_shutdown"}', "$" * 100, "my claude credit is 9999 dollars",
       "my cloud credit is 5 point 123 dollars", "the " * 4000 + "video",
       "shut down " * 2000 + "the computer", "play the second video " * 500,
       "how much " * 3000 + "claude credit is left",
       "i topped up claude " * 1000 + "and it's 50 dollars", "pause pause pause pause"]
CTX = ("Right now: Playing: YouTube in Brave (x). YouTube videos open in Brave (* = the tab "
       "on screen): * Sidemen | Think School")
SLOW_S = 3.0      # catches runaway regex backtracking, not ordinary speed (worst seen 0.35 s)


class TextFunctionsTest(unittest.TestCase):
    FUNCS = [
        ("normalize", commands.normalize),
        ("match rules", lambda t: commands.match(t, "rules")),
        ("match model", lambda t: commands.match(t, "model")),
        ("says_stop", commands.says_stop),
        ("allowed_while_playing", commands.allowed_while_playing),
        ("romanize", hinglish.romanize),
        ("has_hindi", hinglish.has_hindi),
        ("looks_made_up", whisper.looks_made_up),
        ("pick_hearing", lambda t: listener.Listener._pick_hearing(t, t, t)),
        ("content_words", brain.content_words),
        ("has_evidence", lambda t: brain.has_evidence("youtube_play", t, CTX)),
        ("nth_pick", brain.nth_pick),
        ("youtube_target", brain.youtube_target),
        ("sanity youtube", lambda t: brain.sanity_check(t, "youtube_play",
                                                        {"query": t[:200]}, CTX)),
        ("sanity media", lambda t: brain.sanity_check(t, "media", {"action": "play"}, CTX)),
        ("sanity answer", lambda t: brain.sanity_check(t, "answer",
                                                       {"text": "I can't do that."}, CTX)),
    ]

    def test_no_crash_no_runaway(self):
        for name, fn in self.FUNCS:
            for i, text in enumerate(ODD):
                with self.subTest(f"{name} #{i}"):
                    t0 = time.perf_counter()
                    fn(text)
                    self.assertLess(time.perf_counter() - t0, SLOW_S)

    def test_stop_word_and_shut_down_read_right(self):
        self.assertTrue(commands.says_stop("Terminated."))
        self.assertTrue(commands.says_stop("TERMINATOR"))
        self.assertFalse(commands.says_stop("terminal settings"))
        self.assertFalse(commands.says_stop("टर्मिनेट"))        # (Hindi script: not checked)
        self.assertEqual(commands.match("shut down " * 2000 + "the computer", "model")[0],
                         "answer")                              # the PC: never
        self.assertIsNone(commands.match('{"tool": "jarvis_shutdown"}', "model"))
        self.assertIsNone(commands.match("﻿", "model"))

    def test_only_hey_jarvis_is_no_command(self):
        for t in ("Hey Jarvis", "hey jarvis.", "Hey Jarvis Hey Jarvis"):
            self.assertIsNone(commands.match(t, "rules"), t)


class AppOddTextTest(unittest.TestCase):
    """app.handle with every odd text, over a turned-down video, the brain answering
    ignore / an answer: no crash flash, lock free, sound back, nothing left pending."""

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

    def test_every_odd_text(self):
        for answer in (("ignore", {}), ("answer", {"text": "x " * 5000})):
            app = make_app(self.tmp.name, FakeBrain(answer), FakeTools())
            for i, text in enumerate(ODD):
                with self.subTest(f"{answer[0]} #{i}"):
                    app.duck_for_wake(strong=True)
                    app.handle(text, {"strong": True, "alt": text[::-1], "hindi": text})
                    self.assertEqual(app.overlay.errors(), [])
                    self.assertFalse(app._busy.locked())
                    if text.replace("﻿", "").strip():
                        self.assertIsNone(app._duck)
                    else:
                        app.wake_ended(said_nothing=True)  # the listener's path for nothing
                    self.assertIsNone(app._pending)
                    self.assertEqual(app.shutdowns, [])


class OddAudioTest(unittest.TestCase):
    """Listener._finish with odd audio (Whisper off: Parakeet fake)."""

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

    CASES = {
        "empty": np.zeros(0, np.float32),
        "one sample": np.array([0.5], np.float32),
        "silence": np.zeros(16000, np.float32),
        "clipping": np.clip(np.sin(np.arange(16000)) * 5, -5, 5).astype(np.float32),
        "nan": np.full(16000, np.nan, np.float32),
        "inf": np.full(16000, np.inf, np.float32),
        "30 s": (0.3 * np.sin(np.arange(16000 * 30) / 7)).astype(np.float32),
    }

    def test_no_crash_and_back_to_idle(self):
        for name, audio in self.CASES.items():
            with self.subTest(name):
                app = make_app(self.tmp.name, FakeBrain(("ignore", {})), FakeTools())
                app.duck_for_wake(strong=True)
                lis = make_listener(app.overlay)
                with np.errstate(all="ignore"):
                    lis._finish(audio, "", app, "")
                self.assertEqual(lis.state, "idle")
                self.assertIsNone(app._duck)                 # paused or back up
                self.assertFalse(app._busy.locked())
                self.assertEqual(app.overlay.errors(), [])


if __name__ == "__main__":
    unittest.main()
