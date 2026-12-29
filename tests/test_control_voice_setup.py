"""The voice setup for control mode's "allowed" lines (jarvis.control_voice_setup). The mic,
the clock, the box and the voice model are fakes; files go to a temp folder only."""
import fnmatch
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from jarvis import control_voice as cv
from jarvis import control_voice_setup as cs
from tests.test_phrase_train import Clock, FakeOverlay, FakeRec, speech_take

ROOT = Path(__file__).resolve().parent.parent
DIM = 64


def vec(old, new, k):
    """A line's voice: `old` like the saved voiceprint, `new` shared by the lines of this
    session, the rest its own."""
    v = np.zeros(DIM, np.float32)
    v[0], v[1], v[2 + k % (DIM - 2)] = old, new, (1 - old * old - new * new) ** 0.5
    return v


HIS = (0.70, 0.50)          # each line 0.70 like the voiceprint, 0.84 like the new lines
OFF_DAY = (0.55, 0.65)      # not enough for the old one, 0.85 like the new lines
OTHER = (0.20, 0.80)


def forget():
    """No model and no voiceprint loaded."""
    cv._voice = cv._loading = None


class FakeVoice:
    enrolled = True

    def __init__(self, vecs=()):
        self.vecs, self.n = list(vecs), 0
        self.cmd_ref = vec(1.0, 0.0, 0)
        self.wake_ref = vec(1.0, 0.0, 0)
        self.cfg = {"model": "models/m.onnx"}

    def embed(self, clip):
        kind = self.vecs.pop(0) if self.vecs else HIS
        self.n += 1
        return vec(*kind, self.n)

    def score_cmd(self, clip):
        return float(np.dot(self.embed(clip), self.cmd_ref))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.file = self.dir / "control_voice.npz"
        p = mock.patch.object(cv, "LINES_FILE", self.file)
        p.start()
        self.addCleanup(p.stop)

    def record(self, voice=None, takes=None):
        clock, self.ov = Clock(), FakeOverlay()
        takes = [speech_take(i * 10, 3.0) for i in range(60)] if takes is None else takes
        self.rec = FakeRec(takes, clock)
        return cs.run(self.ov, {}, rec=self.rec, voice=voice or FakeVoice(),
                      sleep=lambda s: None, clock=clock)

    def said(self):
        return " ".join(c[1] for c in self.ov.texts("message"))

    def notes(self):
        return " ".join(str(c[3]) for c in self.ov.texts("prompt"))


class LinesTest(unittest.TestCase):
    def test_eight_lines_and_two_held_back_half_in_hinglish(self):
        self.assertEqual((len(cs.LINES), len(cs.HELD_BACK)), (8, 2))
        every = cs.LINES + cs.HELD_BACK
        self.assertEqual(len(set(every)), 10)
        self.assertTrue(all(x.startswith("Allowed, ") for x in every))
        hindi = [x for x in every if {"ko", "ka", "ke", "do"} & set(x.lower().split())]
        self.assertEqual(len(hindi), 5)


class RecordTest(Base):
    def test_a_good_session_saves_the_eight_lines_only(self):
        r = self.record()
        self.assertEqual((r["kept"], r["passed"], r["saved"]), (8, 2, True))
        self.assertEqual([p.name for p in self.dir.iterdir()], ["control_voice.npz"])
        with np.load(self.file) as d:
            self.assertEqual(sorted(d.files), ["lines", "model", "voice"])     # no sound, no bar
            self.assertEqual(d["lines"].shape, (8, DIM))
        self.assertIn("Both", self.said())

    def test_too_quiet_or_too_short_is_said_again(self):
        good = [speech_take(i * 10, 3.0) for i in range(20)]
        r = self.record(takes=[speech_take(900, 3.0, amp=0.02), speech_take(910, 0.6)] + good)
        self.assertEqual(r["kept"], 8)
        self.assertIn("too quiet", self.notes())
        self.assertIn("too short", self.notes().replace("cut short", "too short"))

    def test_another_voice_is_said_again_and_never_kept(self):
        r = self.record(FakeVoice([OTHER, HIS]))
        self.assertEqual(r["kept"], 8)
        self.assertIn("another voice", self.notes())
        with np.load(self.file) as d:
            self.assertGreater(float(d["lines"][:, 0].min()), 0.5)

    def test_another_person_all_the_way_saves_nothing(self):
        r = self.record(FakeVoice([OTHER] * 99))
        self.assertFalse(r["saved"])
        self.assertFalse(self.file.exists())
        self.assertIn("Nothing was saved", self.said())

    def test_somebody_a_bit_like_him_saves_nothing(self):
        """Each line gets by, but eight together show it is not his saved voice."""
        r = self.record(FakeVoice([(0.45, 0.80)] * 99))
        self.assertEqual((r["kept"], r["saved"]), (8, False))
        self.assertFalse(self.file.exists())

    def test_no_saved_voice_records_nothing(self):
        v = FakeVoice()
        v.enrolled = False
        r = self.record(v)
        self.assertFalse(r["saved"])
        self.assertEqual(self.ov.texts("prompt"), [])
        self.assertIn("Voice Setup", self.said())

    def test_he_walks_away_and_the_old_file_stays(self):
        self.file.write_bytes(b"old")
        r = self.record(takes=[speech_take(1, 3.0)])
        self.assertFalse(r["saved"])
        self.assertEqual(self.file.read_bytes(), b"old")
        self.assertIn("Nothing was saved", self.said())

    def test_an_error_is_said_and_the_box_closes(self):
        v = FakeVoice()
        v.embed = mock.Mock(side_effect=RuntimeError("x"))
        self.ov = None
        with self.assertLogs("jarvis", "ERROR"), \
                mock.patch.object(FakeOverlay, "message", lambda s, t, status="", error=False:
                                  s.calls.append(("message", t, status))):
            r = self.record(v)
        self.assertFalse(r["saved"])
        self.assertIn("failed", self.said())
        self.assertEqual(self.ov.calls[-1], ("close",))


class HeldBackTest(Base):
    def test_lines_that_fail_are_reported_and_the_bar_stays(self):
        bar = cv.YES_AT
        r = self.record(FakeVoice([HIS] * 8 + [(0.40, 0.20), HIS]))
        self.assertEqual((r["passed"], r["saved"]), (1, True))
        self.assertIn("1 of the 2", self.said())
        self.assertEqual(cv.YES_AT, bar)

    def test_a_held_back_line_is_not_repeated_until_it_passes(self):
        v = FakeVoice([HIS] * 8 + [OTHER, OTHER, HIS, HIS])
        self.assertEqual(self.record(v)["passed"], 0)
        self.assertEqual(v.n, 10)

    def test_a_held_back_line_with_too_little_speech_counts_as_failed(self):
        takes = [speech_take(i * 10, 3.0) for i in range(8)] + \
                [speech_take(800, 1.1), speech_take(810, 3.0)]
        self.assertEqual(self.record(takes=takes)["passed"], 1)

    def test_the_new_file_is_dropped_when_the_saved_voice_does_better(self):
        r = self.record(FakeVoice([(0.70, 0.60)] * 8 + [(0.70, -0.60)] * 2))
        self.assertEqual((r["passed"], r["passed_before"], r["saved"]), (0, 2, False))
        self.assertFalse(self.file.exists())


class UseTest(Base):
    """control_voice with and without the file."""

    def setUp(self):
        super().setUp()
        with cv._scoring:       # a slow one of test_control_voice still runs: "unsure" at once
            pass

    def load(self, voice):
        with mock.patch.object(cv, "_base", lambda: voice):
            return cv._load()

    def ask(self, kind):
        forget()
        self.addCleanup(forget)
        with mock.patch.object(cv, "_base", lambda: FakeVoice([kind])):
            cv.warm(wait=True)
            return cv.his_voice(speech_take(5, 3.0), 4.8)

    def test_without_the_file_todays_behaviour_stays(self):
        v = FakeVoice()
        ref = v.cmd_ref
        self.assertIs(self.load(v).cmd_ref, ref)
        self.assertEqual(self.ask(OFF_DAY), "unsure")

    def test_with_the_file_his_line_passes_and_another_voice_does_not(self):
        self.assertTrue(self.record()["saved"])
        self.assertEqual(self.ask(OFF_DAY), "yes")
        self.assertNotEqual(self.ask((0.10, 0.30)), "yes")

    def test_a_damaged_or_foreign_file_is_ignored(self):
        good = np.stack([vec(*HIS, k) for k in range(8)])
        bad = good.copy()
        bad[0, 0] = np.nan
        for lines, model in ((good[:3], "m.onnx"), (bad, "m.onnx"), (good * 0, "m.onnx"),
                             (good[:, :10], "m.onnx"), (good[0], "m.onnx"),
                             (good, "another.onnx")):
            np.savez(self.file, lines=lines, model=model)
            v = FakeVoice()
            ref = v.cmd_ref
            self.assertIs(self.load(v).cmd_ref, ref)
        self.file.write_bytes(b"not a file")
        v = FakeVoice()
        ref = v.cmd_ref
        self.assertIs(self.load(v).cmd_ref, ref)

    def used(self, voice):
        before = voice.cmd_ref.copy()
        return not np.array_equal(self.load(voice).cmd_ref, before)

    def test_a_new_voice_setup_ends_the_old_lines(self):
        self.record()
        self.assertTrue(self.used(FakeVoice()))
        again = FakeVoice()
        again.cmd_ref = vec(*OFF_DAY, 3)         # the same man, read again: another voiceprint
        self.assertFalse(self.used(again))

    def test_a_file_from_before_goes_by_its_age(self):
        from jarvis import voiceid
        print_ = self.dir / "voiceprint.npz"
        print_.write_bytes(b"x")
        np.savez(self.file, lines=np.stack([vec(*HIS, k) for k in range(8)]), model="m.onnx")
        with mock.patch.object(voiceid, "VOICEPRINT", print_):
            for age, want in ((-60, True), (60, False)):      # seconds the voiceprint is newer
                t = self.file.stat().st_mtime + age
                os.utime(print_, (t, t))
                self.assertEqual(self.used(FakeVoice()), want, age)

    def test_the_file_alone_is_never_enough(self):
        self.record()
        v = FakeVoice()
        v.enrolled = False
        self.assertFalse(self.load(v).enrolled)

    def test_the_setup_measures_against_the_normal_voiceprint(self):
        """Not against its own earlier file, or it could drift away from him."""
        self.record()
        with mock.patch.object(cv, "_base", lambda: FakeVoice()):
            self.assertEqual(float(cs.saved_voice().cmd_ref[0]), 1.0)


class PrivateTest(unittest.TestCase):
    def test_the_file_is_in_data_and_goes_nowhere(self):
        self.assertEqual(cv.LINES_FILE.parent, ROOT / "data")
        got = subprocess.run(["git", "check-ignore", "-q", "data/control_voice.npz"], cwd=ROOT)
        self.assertEqual(got.returncode, 0)
        pushed = ROOT / ".claude" / "personal_files.txt"
        if pushed.exists():
            for g in pushed.read_text(encoding="utf-8").splitlines():
                self.assertFalse(fnmatch.fnmatch("data/control_voice.npz", g.strip()), g)


class ShortcutTest(unittest.TestCase):
    def test_it_goes_in_the_training_folder_and_starts_this_setup(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(cs, "SHORTCUT_DIR", Path(d) / "Jarvis_training"), \
                mock.patch.object(cs, "_make_shortcut") as made:
            lnk = cs.make_shortcut()
        self.assertEqual((lnk.parent.name, lnk.suffix), ("Jarvis_training", ".lnk"))
        self.assertEqual(made.call_args[0][2], "-m jarvis.control_voice_setup")


if __name__ == "__main__":
    unittest.main()
