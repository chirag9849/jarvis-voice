"""Is the voice that said "allowed" his? (jarvis.control_voice). Made-up sound and made-up
scores only: no model, no voiceprint, no real clip."""
import threading
import time
import unittest
from unittest import mock

import numpy as np

from jarvis import control_voice as cv

RATE = cv.RATE


def talk(seconds, level=0.1, before=0.0, after=0.0):
    rng = np.random.default_rng(1)
    quiet = lambda s: rng.normal(0, 0.0002, int(s * RATE))  # noqa: E731
    return np.concatenate([quiet(before), rng.normal(0, level, int(seconds * RATE)),
                           quiet(after)]).astype(np.float32)


def forget():
    """No model and no voiceprint loaded."""
    cv._voice = cv._loading = None


class FakeVoice:
    def __init__(self, score=0.9, enrolled=True, slow=0.0, error=None):
        self.score, self.enrolled, self.slow, self.error = score, enrolled, slow, error
        self.heard = []

    def score_cmd(self, audio):
        self.heard.append(audio)
        time.sleep(self.slow)
        if self.error:
            raise self.error
        return self.score


class Base(unittest.TestCase):
    def setUp(self):
        with cv._scoring:           # a slow one of the test before has ended
            forget()
        self.addCleanup(forget)

    def ask(self, voice, audio=None, seconds=None):
        audio = talk(3.0) if audio is None else audio
        seconds = len(audio) / RATE if seconds is None else seconds
        forget()
        with mock.patch.object(cv, "_load", lambda: voice):
            cv.warm(wait=True)
            return cv.his_voice(audio, seconds)


class AnswerTest(Base):
    def test_a_clear_match_on_a_long_line_is_yes(self):
        self.assertEqual(self.ask(FakeVoice(0.80)), "yes")

    def test_at_the_bar_is_yes_and_just_under_is_unsure(self):
        self.assertEqual(self.ask(FakeVoice(cv.YES_AT)), "yes")
        self.assertEqual(self.ask(FakeVoice(cv.YES_AT - 0.001)), "unsure")

    def test_a_middling_score_is_unsure(self):
        for s in (cv.NO_UNDER, 0.4, 0.5, 0.6):
            self.assertEqual(self.ask(FakeVoice(s)), "unsure", s)

    def test_a_clear_stranger_is_no(self):
        for s in (-0.2, 0.0, cv.NO_UNDER - 0.01):
            self.assertEqual(self.ask(FakeVoice(s)), "no", s)

    def test_the_bar_is_above_every_stranger_measured_against_his_voiceprint(self):
        self.assertGreaterEqual(cv.YES_AT, 0.65)

    def test_the_general_voice_check_being_off_changes_nothing(self):
        """The bar is its own: not voice.enabled, not the voiceprint's own threshold."""
        v = FakeVoice(0.5)
        v.cfg, v.threshold = {"enabled": False}, 0.1
        self.assertEqual(self.ask(v), "unsure")


class FailClosedTest(Base):
    def test_no_voiceprint(self):
        # VoiceID scores 1.0 when nothing is enrolled: that must never be a yes.
        v = FakeVoice(1.0, enrolled=False)
        self.assertEqual(self.ask(v), "unsure")
        self.assertEqual(v.heard, [])

    def test_no_model(self):
        self.assertEqual(self.ask(None), "unsure")

    def test_loading_fails(self):
        def broken():
            raise OSError("no such file")
        with mock.patch.object(cv, "_load", broken):
            cv.warm(wait=True)
            self.assertEqual(cv.his_voice(talk(3), 3.0), "unsure")

    def test_an_error_while_scoring(self):
        self.assertEqual(self.ask(FakeVoice(error=RuntimeError("x"))), "unsure")

    def test_a_score_that_is_no_real_number(self):
        for s in (float("nan"), float("inf"), 1.5, None, "0.9", True):
            self.assertEqual(self.ask(FakeVoice(s)), "unsure", s)

    def test_bad_audio(self):
        bad = talk(3.0)
        bad[100] = np.nan
        for a in (None, [], np.zeros(0, np.float32), "abc", bad, np.zeros((RATE, 2)),
                  np.zeros(3 * RATE, np.float32)):
            v = FakeVoice(0.99)
            forget()
            with mock.patch.object(cv, "_load", lambda v=v: v):
                cv.warm(wait=True)
                self.assertEqual(cv.his_voice(a, 3.0), "unsure")
            self.assertEqual(v.heard, [])

    def test_bad_seconds(self):
        for s in (None, 0, -1, float("nan"), "x"):
            v = FakeVoice(0.99)
            forget()
            with mock.patch.object(cv, "_load", lambda v=v: v):
                cv.warm(wait=True)
                self.assertEqual(cv.his_voice(talk(3), s), "unsure", s)


class EnoughSpeechTest(Base):
    def test_one_word_is_never_yes_however_high_it_scores(self):
        v = FakeVoice(0.99)
        self.assertEqual(self.ask(v, talk(0.6)), "unsure")
        self.assertEqual(v.heard, [])             # not even scored

    def test_one_word_is_never_no_either(self):
        self.assertEqual(self.ask(FakeVoice(-0.1), talk(0.6)), "unsure")

    def test_silence_around_one_word_does_not_make_it_longer(self):
        self.assertEqual(self.ask(FakeVoice(0.99), talk(0.6, before=2, after=2)), "unsure")

    def test_the_caller_cannot_make_it_longer_or_shorter_than_it_is(self):
        self.assertEqual(self.ask(FakeVoice(0.99), talk(0.6), seconds=5.0), "unsure")
        self.assertEqual(self.ask(FakeVoice(0.99), talk(3.0), seconds=0.5), "unsure")

    def test_a_very_long_clip_is_unsure(self):
        """It may hold other people's talk around the one line."""
        self.assertEqual(self.ask(FakeVoice(0.99), talk(cv.MAX_CLIP_S + 1)), "unsure")

    def test_long_silence_is_cut_as_in_voice_setup(self):
        v = FakeVoice(0.9)
        self.assertEqual(self.ask(v, talk(2.5, before=2, after=2)), "yes")
        self.assertLess(len(v.heard[0]) / RATE, 2.5 + cv.LEAD_S + cv.TAIL_S + 0.1)

    def test_whole_number_sound_is_scaled(self):
        v = FakeVoice(0.9)
        self.assertEqual(self.ask(v, (talk(3) * 32767).astype(np.int16)), "yes")
        self.assertLessEqual(float(np.abs(v.heard[0]).max()), 1.0)


class QuickTest(Base):
    def setUp(self):
        super().setUp()
        self.assertEqual(cv.WAIT_S, 2.0)
        p = mock.patch.object(cv, "WAIT_S", 0.3)
        p.start()
        self.addCleanup(p.stop)

    def test_a_slow_model_is_unsure_once_the_wait_is_over(self):
        v = FakeVoice(0.99, slow=1.5)
        t = time.monotonic()
        self.assertEqual(self.ask(v), "unsure")
        self.assertLess(time.monotonic() - t, 1.2)

    def test_while_one_is_still_scored_the_next_is_unsure_at_once(self):
        v = FakeVoice(0.99, slow=1.5)
        self.ask(v)
        with mock.patch.object(cv, "_load", lambda: v):
            t = time.monotonic()
            self.assertEqual(cv.his_voice(talk(3), 3.0), "unsure")
            self.assertLess(time.monotonic() - t, 0.3)
        self.assertEqual(len(v.heard), 1)

    def test_a_late_yes_is_never_used(self):
        slow = FakeVoice(0.99, slow=0.6)
        self.assertEqual(self.ask(slow), "unsure")
        with cv._scoring:                        # it has ended by now
            pass
        slow.score, slow.slow = 0.1, 0.0
        self.assertEqual(self.ask(slow), "no")

    def test_not_loaded_yet_is_unsure_and_starts_loading(self):
        go = threading.Event()
        v = FakeVoice(0.99)

        def load():
            go.wait(5)
            return v
        with mock.patch.object(cv, "_load", load):
            t = time.monotonic()
            self.assertEqual(cv.his_voice(talk(3), 3.0), "unsure")
            self.assertLess(time.monotonic() - t, 0.3)
            go.set()
            cv.warm(wait=True)
            self.assertEqual(cv.his_voice(talk(3), 3.0), "yes")

    def test_other_threads_run_on_while_it_is_scored(self):
        """The "terminate" ear is another thread; nothing here holds it."""
        ticks, stop = [], threading.Event()

        def ear():
            while not stop.wait(0.01):
                ticks.append(1)
        th = threading.Thread(target=ear)
        th.start()
        with mock.patch.object(cv, "WAIT_S", 2.0):
            self.ask(FakeVoice(0.9, slow=0.4))
        stop.set()
        th.join()
        self.assertGreater(len(ticks), 15)


class PrivacyTest(Base):
    def test_only_the_answer_and_the_score_are_logged(self):
        with self.assertLogs("jarvis", "DEBUG") as got:
            self.ask(FakeVoice(0.81))
        self.assertEqual([r.getMessage() for r in got.records],
                         ["allowed, his voice: yes (score 0.81)"])
        with self.assertLogs("jarvis", "DEBUG") as got:
            self.ask(FakeVoice(error=RuntimeError("secret")))
        self.assertEqual([r.getMessage() for r in got.records],
                         ["allowed, his voice: unsure (no score)"])
        self.assertIsNone(got.records[0].exc_info)

    def test_nothing_is_written_and_no_clip_is_kept(self):
        v = FakeVoice(0.9)
        with mock.patch("builtins.open", side_effect=AssertionError("wrote a file")), \
                mock.patch.object(np, "save", side_effect=AssertionError), \
                mock.patch.object(np, "savez", side_effect=AssertionError):
            self.assertEqual(self.ask(v), "yes")
        kept = [k for k, x in vars(cv).items() if isinstance(x, np.ndarray)]
        self.assertEqual(kept, [])

    def test_the_callers_clip_is_not_changed(self):
        a = talk(3)
        b = a.copy()
        self.ask(FakeVoice(0.9), a)
        np.testing.assert_array_equal(a, b)


class LoadTest(Base):
    def test_a_missing_model_file_never_reaches_the_voice_library(self):
        """The library can end the whole program over a missing file."""
        with mock.patch("jarvis.config.load_config",
                        return_value={"voice": {"model": "models/not_there.onnx"}}):
            self.assertIsNone(cv._load())


class TimeScriptTest(unittest.TestCase):
    def test_three_numbers_and_nothing_else(self):
        import contextlib
        import io

        from scripts import control_voice_time as tm
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            tm.report(lambda clip: None, times=5)
        self.assertRegex(out.getvalue(), r"\A\d+ \d+ \d+\n\Z")


class CheckScriptTest(unittest.TestCase):
    """scripts/control_voice_check.py on made-up clips in a temp folder."""

    def test_groups_and_counts(self):
        import json
        import tempfile
        from pathlib import Path

        from jarvis.testaudio import read_wav, write_wav
        from scripts import control_voice_check as chk
        with tempfile.TemporaryDirectory() as tmp:
            data, models = Path(tmp, "data"), Path(tmp, "models")
            for f, s in (("stop_train/pos_01.wav", 0.6), ("phrase_train/b1/01.wav", 2.5),
                         ("voice_log/20261201/20261201-1.wav", 0.6),
                         ("voice_log/20261201/20261201-2.wav", 2.5)):
                (data / f).parent.mkdir(parents=True, exist_ok=True)
                write_wav(data / f, talk(s))
            rows = [{"id": "20261201-1", "heard": "Allowed, allowed."},
                    {"id": "20261201-2", "heard": "open the first one please"},
                    {"id": "20261201-3", "heard": "open the first one please", "dropped": "x"}]
            (data / "voice_log/index.jsonl").write_text(
                "\n".join(map(json.dumps, rows)) + "\nbroken\n", encoding="utf-8")
            before = sorted(Path(tmp).rglob("*"))
            got = {k: chk.count(v, FakeVoice(0.7), read_wav, 50)
                   for k, v in chk.groups(data, models).items()}
            self.assertEqual(sorted(Path(tmp).rglob("*")), before)      # writes nothing
        self.assertEqual([(r["clips"], r["yes"], r["unsure"]) for r in got.values()],
                         [(1, 0, 1), (1, 1, 0), (1, 0, 1), (1, 1, 0), (0, 0, 0)])

    def test_setup_lines_leave_themselves_out(self):
        from scripts.control_voice_check import setup_lines
        self.assertEqual([round(x, 3) for x in setup_lines(np.eye(3))], [0, 0, 0])


if __name__ == "__main__":
    unittest.main()
