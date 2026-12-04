"""Phrase training (jarvis.phrase_train / phrase_learn / phrase_lines): recording a batch,
learning from it, and batches building on each other.

Everything is faked: the mic, the clock, the box, the wake models, Whisper and Scribe.
All files go to a temp folder; nothing touches data/, the real mic, the GPU or the
network."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jarvis import phrase_learn as pl  # noqa: E402
from jarvis import phrase_lines as P  # noqa: E402
from jarvis import phrase_train as pt  # noqa: E402
from jarvis.config import DATA_DIR  # noqa: E402
from jarvis.testaudio import read_wav  # noqa: E402

RATE = 16000
_REAL_OUT = DATA_DIR / "phrase_train"


def _snapshot():
    if not _REAL_OUT.exists():
        return None
    return sorted((str(p), p.stat().st_mtime) for p in _REAL_OUT.rglob("*"))


def setUpModule():
    global _BEFORE
    _BEFORE = _snapshot()


def tearDownModule():
    assert _snapshot() == _BEFORE, "a test wrote into data/phrase_train"


# ---- fakes -----------------------------------------------------------------------------------


def _noise(seconds, amp, seed):
    rng = np.random.default_rng(seed)
    return rng.uniform(-amp, amp, int(seconds * RATE)).astype(np.float32)


def speech_take(seed, seconds=2.0, amp=0.3):
    return np.concatenate([_noise(0.3, 0.0005, seed), _noise(seconds, amp, seed + 1),
                           _noise(1.5, 0.0005, seed + 2)])


def wake_clip(seed=0, wake_amp=0.8, cmd_amp=0.35):
    """0.6 s quiet, a loud 0.8 s "Hey Jarvis", 0.25 s pause, a softer 1.4 s command."""
    return np.concatenate([_noise(0.6, 0.0005, seed), _noise(0.8, wake_amp, seed + 1),
                           _noise(0.25, 0.0005, seed + 2), _noise(1.4, cmd_amp, seed + 3),
                           _noise(0.4, 0.0005, seed + 4)])


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeVad:
    """Speech while blocks are loud, until END_SILENCE_S of quiet."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.on, self.quiet = False, 0

    def accept_waveform(self, x):
        if float(np.sqrt(np.mean(x ** 2))) > 0.004:
            self.on, self.quiet = True, 0
        elif self.on:
            self.quiet += 1
            if self.quiet * 0.08 >= pt.END_SILENCE_S:
                self.on = False

    def is_speech_detected(self):
        return self.on

    def empty(self):
        return True

    def pop(self):
        pass


class FakeRec:
    """One take per flush(); reading past it gives quiet. Each read is 80 ms on the clock."""

    def __init__(self, takes, clock):
        self.takes, self.clock = list(takes), clock
        self.cur, self.pos = np.zeros(0, np.float32), 0
        self.vad = FakeVad()
        self.on_level = lambda v: None

    def flush(self):
        self.cur = self.takes.pop(0) if self.takes else np.zeros(0, np.float32)
        self.pos = 0

    def _read(self):
        self.clock.t += 0.08
        blk = self.cur[self.pos:self.pos + pt.BLOCK]
        self.pos += pt.BLOCK
        if len(blk) < pt.BLOCK:
            blk = np.concatenate([blk, _noise((pt.BLOCK - len(blk)) / RATE, 0.0005, 99)])
        return blk.astype(np.float32)


class Done:
    def wait(self, *_):
        return True


class FakeOverlay:
    def __init__(self):
        self.calls = []

    def message(self, text, status="Jarvis", error=False):
        self.calls.append(("message", text, status))

    def prompt(self, text, status, note=None):
        self.calls.append(("prompt", text, status, note))

    def thinking(self, text=None):
        self.calls.append(("thinking", text))

    def level(self, v):
        pass

    def hide(self):
        return Done()

    def close(self):
        self.calls.append(("close",))

    def texts(self, kind):
        return [c for c in self.calls if c[0] == kind]


class FakeKit:
    """The personal model reacts (p_level) on the first quiet block right after a loud
    one (the end of "Hey Jarvis"); the stock model always says 0.05."""

    def __init__(self, p_level=0.99, loud=0.3, T=0.9):
        self.p_level, self.loud, self.T, self.gate, self.level = p_level, loud, T, 0.03, 0.5

    def scores(self, audio):
        n = (len(audio) - pt.BLOCK) // pt.BLOCK + 1
        rms = [float(np.sqrt(np.mean(audio[k * pt.BLOCK:(k + 1) * pt.BLOCK] ** 2)))
               for k in range(n)]
        p = np.array([self.p_level if k and rms[k] < 0.05 and rms[k - 1] > self.loud else 0.0
                      for k in range(n)], np.float32)
        return p, np.full(n, 0.05, np.float32)

    def with_model(self, path):
        return self


def _key(audio):
    return hashlib.md5(np.round(np.asarray(audio) * 32767).astype(np.int16).tobytes()).hexdigest()


class Hearer:
    """Says back the line that was recorded (looked up by its audio), with chosen lines
    misheard: wrong[id] = what it hears instead."""

    def __init__(self, folder, wrong=None):
        self.text = {}
        for r in pt.read_jsonl(folder / "index.jsonl"):
            self.text[_key(read_wav(folder / f"{int(r['n']):02d}.wav"))] = (r["id"], r["text"])
        self.wrong = wrong or {}

    def __call__(self, audio):
        line_id, text = self.text[_key(audio)]
        return self.wrong.get(line_id, text)


class FakeScribe:
    """Batch-mode scribe: hears names right only when they're in its keyterms."""
    live = False

    def __init__(self, hearer, needs_name=("Seedhe Maut", "see them out")):
        self.hearer, self.needs_name, self.terms_seen = hearer, needs_name, []

    def keyterms(self, memory):
        return ["Jarvis", "Spotify"] + memory.known_names()

    def transcribe(self, audio, terms):
        self.terms_seen.append(list(terms))
        text = self.hearer(audio)
        name, wrong = self.needs_name
        return text if name in terms else text.replace(name, wrong)


def places(tmp: Path) -> pl.Places:
    return pl.Places(out=tmp / "phrase_train", wake_out=tmp / "wake_train",
                     stop_out=tmp / "stop_train", memory=tmp / "memory.json",
                     model_file=tmp / "wake_personal.npz",
                     wake_report=tmp / "wake_train" / "report.json")


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis_phrase_"))
        self.pl = places(self.tmp)
        self.cmdlog = self.tmp / "command_log.jsonl"
        self._out = mock.patch.object(pt, "OUT", self.pl.out)
        self._out.start()
        self._note = mock.patch("jarvis.wakelearn.note_attempt", lambda **kw: None)
        self._note.start()
        self._mutex = mock.patch.object(pl, "RETRAIN_MUTEX",
                                        f"Local\\JarvisTestRetrain_{id(self)}")
        self._mutex.start()

    def tearDown(self):
        self._mutex.stop()
        self._note.stop()
        self._out.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def record(self, takes=None, n_lines=None, learner=None):
        """One recording session with good takes; returns (result, overlay)."""
        clock = Clock()
        if takes is None:
            takes = [speech_take(1000 + i * 10) for i in range(200)]
        rec = FakeRec(takes, clock)
        ov = FakeOverlay()
        started = []
        res = pt.run(ov, {}, rec=rec, sleep=lambda s: None, clock=clock,
                     learner=learner or (lambda folder: started.append(folder) or "proc"),
                     out=self.pl.out, memory_path=self.pl.memory, command_log=self.cmdlog)
        res["started"] = started
        return res, ov

    def _batch(self, specs):
        """A batch folder with these (line, clip) pairs, as the recorder saves them."""
        folder = pt.new_folder(self.pl.out)
        pt.write_meta(folder, {"batch": 1, "folder": folder.name})
        for n, (line, clip) in enumerate(specs, 1):
            pt.save_take(folder, 1, n, {"line": line, "variant": 0, "text": line.text,
                                        "why": "batch 1"}, clip, 1, "ok", self.pl.out)
        return folder

    def learn(self, folder, wrong=None, scribe=True, kit=None, trainer=None, improve=None,
              scribe_wrong=None):
        """Whisper hears `wrong`; Scribe hears `scribe_wrong` (default: the same)."""
        hear = Hearer(folder, wrong)
        sc = FakeScribe(Hearer(folder, wrong if scribe_wrong is None else scribe_wrong))
        return pl.learn_batch(folder, {}, self.pl, whisper=hear,
                              scribe=sc if scribe else None, kit=kit,
                              trainer=trainer, improve=improve)


# ---- recording ---------------------------------------------------------------------------------


class RecordingTest(TempCase):
    def test_normal_run_records_batch_one(self):
        res, ov = self.record()
        self.assertEqual(res["batch"], 1)
        self.assertEqual(res["saved"], 40)
        folder = res["folder"]
        self.assertEqual(res["started"], [folder])                 # learning started once
        rows = pt.read_jsonl(folder / "index.jsonl")
        self.assertEqual([r["text"] for r in rows], [ln.text for ln in P.BATCH_1])
        self.assertTrue(all(r["quality"] == "ok" and r["tries"] == 1 for r in rows))
        for r in rows:
            a = read_wav(folder / f"{r['n']:02d}.wav")
            self.assertEqual(round(len(a) / RATE, 2), r["seconds"])
        self.assertEqual(len(pt.read_jsonl(self.pl.out / "index.jsonl")), 40)
        manifest = pt.read_jsonl(self.pl.out / "manifest.jsonl")
        self.assertEqual(len(manifest), 40)
        self.assertEqual(set(manifest[0]), {"id", "audio", "text", "source", "split"})
        self.assertEqual(manifest[0]["source"], "phrase_train")
        self.assertEqual(manifest[0]["text"], "Hey Jarvis, open Think School on YouTube.")
        self.assertTrue(Path(manifest[0]["audio"]).is_file())
        statuses = [c[2] for c in ov.texts("prompt")]
        self.assertIn("Batch 1, line 12 of 40", statuses)
        last = ov.texts("message")[-1][1]
        self.assertIn("in the background", last)
        self.assertIn("You can start Jarvis now", last)
        meta = pt.read_json(folder / "batch.json")
        self.assertEqual(meta["batch"], 1)
        self.assertIn("Seedhe Maut", meta["names_added"])
        self.assertEqual(ov.calls[-1], ("close",))

    def test_redo_after_too_quiet_take(self):
        quiet = speech_take(5, amp=0.02)
        takes = [quiet] + [speech_take(1000 + i * 10) for i in range(60)]
        res, ov = self.record(takes)
        rows = pt.read_jsonl(res["folder"] / "index.jsonl")
        self.assertEqual(rows[0]["tries"], 2)
        self.assertEqual(rows[0]["quality"], "ok")
        notes = [c[3] for c in ov.texts("prompt") if c[2] == "Batch 1, line 1 of 40"]
        self.assertTrue(any(n and "too quiet" in n and "Say it again" in n for n in notes))

    def test_quiet_every_time_is_kept_as_low_and_left_out_of_the_manifest(self):
        quiet = [speech_take(s, amp=0.02) for s in (5, 6, 7)]
        takes = quiet + [speech_take(1000 + i * 10) for i in range(60)]
        res, _ = self.record(takes)
        rows = pt.read_jsonl(res["folder"] / "index.jsonl")
        self.assertTrue(rows[0]["quality"].startswith("low: That was too quiet"))
        manifest = pt.read_jsonl(self.pl.out / "manifest.jsonl")
        self.assertNotIn(f"phrase_{res['folder'].name}_01", [m["id"] for m in manifest])
        self.assertEqual(len(manifest), 39)

    def test_long_silence_stops_and_learns_what_was_said(self):
        takes = [speech_take(1000 + i * 10) for i in range(3)]       # then nothing
        res, ov = self.record(takes)
        self.assertEqual(res["saved"], 3)
        self.assertEqual(len(res["started"]), 1)
        self.assertTrue(any("stopping here" in c[1] for c in ov.texts("message")))

    def test_jarvis_running_only_says_so(self):
        notices = []
        with mock.patch("jarvis.app._is_running", lambda name: True), \
                mock.patch("jarvis.app._notice", lambda cfg, text, error=True:
                           notices.append(text)), \
                mock.patch("jarvis.app._setup_logging", lambda: None), \
                mock.patch("jarvis.app._claim", side_effect=AssertionError("claimed")), \
                mock.patch("jarvis.overlay.Overlay", side_effect=AssertionError("box")), \
                mock.patch.object(sys, "argv", ["phrase_train"]):
            pt.main()
        self.assertEqual(len(notices), 1)
        self.assertIn("Jarvis is running", notices[0])
        self.assertFalse(self.pl.out.exists())

    def test_take_line_keeps_a_pause_after_hey_jarvis(self):
        clock = Clock()
        take = np.concatenate([_noise(0.4, 0.0005, 1), _noise(0.7, 0.3, 2),
                               _noise(0.6, 0.0005, 3), _noise(1.2, 0.3, 4)])
        rec = FakeRec([take], clock)
        rec.flush()
        clip, info = pt.take_line(rec, clock=clock)
        self.assertEqual(info, {})
        a, b = pt.speech_span(clip)
        self.assertGreater((b - a) / RATE, 2.3)          # both parts, the pause between

    def test_take_line_with_no_speech_waits_then_gives_up(self):
        clock = Clock()
        rec = FakeRec([], clock)
        rec.flush()
        clip, info = pt.take_line(rec, clock=clock)
        self.assertIsNone(clip)
        self.assertTrue(info["waited"])
        self.assertLess(clock.t, pt.WAIT_S + 1)

    def test_check_take(self):
        good = speech_take(1)
        self.assertEqual(pt.check_take(good, "Hey Jarvis, pause the video.", {}), (True, ""))
        self.assertIn("quiet", pt.check_take(good * 0.05, "x y", {})[1])
        loud = good.copy()
        loud[:2000] = 1.0
        self.assertIn("clipped", pt.check_take(loud, "x y", {})[1])
        short = np.concatenate([_noise(0.3, 0.0005, 1), _noise(0.4, 0.3, 2)])
        self.assertIn("cut short",
                      pt.check_take(short, "Hey Jarvis, open Think School on YouTube.", {})[1])
        self.assertFalse(pt.check_take(None, "x", {"waited": True})[0])
        self.assertIn("too long", pt.check_take(good, "x", {"cut_off": True})[1])


# ---- names -------------------------------------------------------------------------------------


class NamesTest(TempCase):
    def test_names_added_once_without_app_names(self):
        lines = P.BATCH_1
        first = pl.add_names(lines, self.pl.memory)
        self.assertIn("Seedhe Maut", first["added"])
        self.assertNotIn("Wispr Flow", first["added"])            # Scribe always has it
        again = pl.add_names(lines, self.pl.memory)
        self.assertEqual(again["added"], [])
        from jarvis.memory import Memory
        names = Memory(self.pl.memory).known_names()
        self.assertEqual(len(names), len({n.lower() for n in names}))
        self.assertEqual(sorted(names), sorted(first["added"]))

    def test_full_list_is_reported_not_pushed_out(self):
        from jarvis.memory import MAX_NAMES, Memory
        mem = Memory(self.pl.memory)
        old = [f"Old Name {i}" for i in range(MAX_NAMES - 2)]
        for n in old:
            mem.add_name(n, "YouTube")
        res = pl.add_names(P.BATCH_1, self.pl.memory)
        self.assertEqual(len(res["added"]), 2)
        self.assertTrue(res["not_added"])
        self.assertIn("full", res["note"])
        after = Memory(self.pl.memory).known_names()
        self.assertEqual(after[:len(old)], old)                     # nothing old removed
        self.assertEqual(len(after), MAX_NAMES)

    def test_not_while_jarvis_runs(self):
        res = pl.add_names(P.BATCH_1, self.pl.memory, running=True)
        self.assertEqual(res["added"], [])
        self.assertIn("Jarvis was running", res["note"])
        self.assertFalse(self.pl.memory.exists())


# ---- the wake word ------------------------------------------------------------------------------


class WakeTest(TempCase):
    def test_cut_lands_in_the_pause_after_jarvis(self):
        clip = wake_clip()
        w = pl.find_wake(FakeKit(), clip)
        self.assertTrue(w["caught"] and w["located"], w)
        self.assertGreaterEqual(w["cut"], int(1.40 * RATE))
        self.assertLessEqual(w["cut"], int(1.65 * RATE))

    def test_unsure_reaction_still_locates_but_is_not_caught(self):
        w = pl.find_wake(FakeKit(p_level=0.8), wake_clip())
        self.assertFalse(w["caught"])
        self.assertTrue(w["located"])

    def test_a_late_reaction_never_cuts_the_whole_line(self):
        # No pause after "Hey Jarvis", and the models react only when the line ends: the
        # only quiet gap is after the command, so the cut would hold the whole line.
        clip = np.concatenate([_noise(0.6, 0.0005, 1), _noise(0.5, 0.8, 2),
                               _noise(0.8, 0.35, 3), _noise(0.6, 0.0005, 4)])
        w = pl.find_wake(FakeKit(loud=0.08), clip)
        self.assertTrue(w["caught"])
        self.assertFalse(w["located"], w)
        self.assertEqual(w["why"], "nothing said after the cut")

    def test_answers_allowed_and_terminate_never_become_positives(self):
        tempting = wake_clip(7)                         # looks like "Hey Jarvis" to the kit
        specs = [(P.BY_ID["b1-01"], wake_clip(1)), (P.BY_ID["b1-28"], tempting),
                 (P.BY_ID["b1-35"], wake_clip(8)), (P.BY_ID["b1-40"], wake_clip(9))]
        folder = self._batch(specs)
        report = self.learn(folder, scribe=False, kit=FakeKit())
        pos = sorted(p.name for p in self.pl.wake_out.glob("pos_*.wav"))
        self.assertEqual(pos, [f"pos_phrase_{folder.name}_01.wav"])
        head = read_wav(self.pl.wake_out / pos[0])
        self.assertLessEqual(len(head), int(1.65 * RATE))      # the command isn't in it
        neg = sorted(p.name for p in self.pl.wake_out.glob("neg_*.wav"))
        self.assertEqual(neg, [f"neg_phrase_{folder.name}_{n:02d}.wav" for n in (1, 2, 3)])
        self.assertEqual([p.name for p in self.pl.stop_out.glob("pos_*.wav")],
                         [f"pos_phrase_{folder.name}_04.wav"])
        self.assertEqual(report["wake"]["positives"], 1)
        self.assertEqual(report["wake"]["stop_saved"], 1)
        self.assertEqual((report["wake"]["caught"], report["wake"]["lines"]), (1, 1))

    def test_talk_with_jarvis_in_a_hearing_is_not_kept(self):
        folder = self._batch([(P.BY_ID["b1-01"], wake_clip(1)),
                              (P.BY_ID["b1-35"], speech_take(3))])
        pl.learn_batch(folder, {}, self.pl, kit=FakeKit(), whisper=Hearer(
            folder, wrong={"b1-35": "Hey Jarvis, the latest one."}))
        self.assertFalse((self.pl.wake_out / f"neg_phrase_{folder.name}_02.wav").exists())
        rep = pt.read_json(folder / "report.json")
        self.assertIn("Jarvis", rep["lines"][1]["wake"]["talk_why"])

    def test_retrain_keeps_a_better_model_and_backs_up_the_old_one(self):
        self.pl.model_file.write_bytes(b"current model")
        folder = self._batch([(P.BY_ID[i], wake_clip(k)) for k, i in
                              enumerate(("b1-01", "b1-02", "b1-04", "b1-06"), 1)])
        trainer = FakeTrainer(self.pl, better=True)
        report = self.learn(folder, scribe=False, kit=FakeKit(p_level=0.8), trainer=trainer)
        rt = report["wake"]["retrain"]
        self.assertTrue(rt["kept"], rt)
        self.assertEqual(self.pl.model_file.read_bytes(), b"new model")
        backup = self.pl.wake_out / f"backup_wake_personal_phrase_{folder.name}.npz"
        self.assertEqual(backup.read_bytes(), b"current model")
        self.assertEqual(rt["fair_test"]["new"]["caught"], 4)
        self.assertEqual(rt["fair_test"]["current"]["caught"], 0)
        # This batch's clips were left out of each candidate's half.
        self.assertTrue(all(n == 12 + 2 for n in trainer.candidate_pos))

    def test_retrain_that_is_not_better_changes_nothing(self):
        self.pl.model_file.write_bytes(b"current model")
        folder = self._batch([(P.BY_ID[i], wake_clip(k)) for k, i in
                              enumerate(("b1-01", "b1-02"), 1)])
        report = self.learn(folder, scribe=False, kit=FakeKit(p_level=0.8),
                            trainer=FakeTrainer(self.pl, better=False))
        self.assertFalse(report["wake"]["retrain"]["kept"])
        self.assertIn("not better", report["wake"]["retrain"]["why"])
        self.assertEqual(self.pl.model_file.read_bytes(), b"current model")
        self.assertFalse(self.pl.model_file.with_name("wake_personal_phrase.npz").exists())

    def test_retrain_that_breaks_leaves_nothing_half_made(self):
        self.pl.model_file.write_bytes(b"current model")
        folder = self._batch([(P.BY_ID["b1-01"], wake_clip(1)),
                              (P.BY_ID["b1-02"], wake_clip(2))])

        class Broken(FakeTrainer):
            def candidate(self, *a, **k):
                Path(a[6]).write_bytes(b"half")
                raise RuntimeError("out of memory")
        with self.assertLogs("jarvis", "ERROR") as logs:
            report = self.learn(folder, scribe=False, kit=FakeKit(p_level=0.8),
                                trainer=Broken(self.pl, better=True))
        self.assertIn("wake retrain failed", logs.output[0])
        rt = report["wake"]["retrain"]
        self.assertFalse(rt["kept"])
        self.assertIn("out of memory", rt["why"])
        self.assertEqual(self.pl.model_file.read_bytes(), b"current model")
        self.assertEqual(sorted(p.name for p in self.tmp.glob("wake_personal*")),
                         ["wake_personal.npz"])
        self.assertTrue((folder / "report.json").exists())
        self.assertEqual(len(pl.load_progress(self.pl.out)), 1)

    def test_retrain_waits_its_turn(self):
        folder = self._batch([(P.BY_ID["b1-01"], wake_clip(1))])
        with pl.named_mutex(pl.RETRAIN_MUTEX) as got:
            self.assertTrue(got)
            report = pl.learn_batch(folder, {}, self.pl, kit=FakeKit(),
                                    trainer=FakeTrainer(self.pl, better=True),
                                    whisper=Hearer(folder), retrain_wait_s=0)
        self.assertFalse(report["wake"]["retrain"]["done"])
        self.assertIn("another wake retrain", report["wake"]["retrain"]["why"])

    def test_decide(self):
        fair = lambda cc, cf, nc, nf: {"lines": 4, "wake_lines": 4,           # noqa: E731
                                       "current": {"caught": cc, "fires": cf},
                                       "new": {"caught": nc, "fires": nf}}
        res = {"threshold": 0.95, "caught": 9, "held_out": 10, "false_wakes_talk": 0}
        old = {"caught": 9, "held_out": 10, "false_wakes_talk": 0}
        self.assertTrue(pl.decide(fair(2, 0, 3, 0), res, old)[0])
        self.assertTrue(pl.decide(fair(3, 1, 3, 0), res, old)[0])
        self.assertFalse(pl.decide(fair(3, 0, 3, 0), res, old)[0])          # a tie keeps
        self.assertFalse(pl.decide(fair(2, 0, 4, 1), res, old)[0])          # more false
        self.assertFalse(pl.decide(fair(2, 0, 3, 0), {**res, "caught": 5}, old)[0])
        self.assertFalse(pl.decide(fair(2, 0, 3, 0), {**res, "false_wakes_talk": 2}, old)[0])
        self.assertFalse(pl.decide({**fair(0, 0, 0, 0), "lines": 0}, res, old)[0])

    def test_named_mutex_is_real_and_released(self):
        name = f"Local\\JarvisTestMutex_{id(self)}"
        with pl.named_mutex(name) as a:
            self.assertTrue(a)
            with pl.named_mutex(name, wait_s=0) as b:
                self.assertFalse(b)
        with pl.named_mutex(name) as c:
            self.assertTrue(c)


class FakeTrainer:
    """calibrate writes "new model"; candidates catch everything (better) or are the
    current model again."""

    def __init__(self, places_, better):
        self.places, self.better, self.candidate_pos = places_, better, []

    def data(self):
        mine = [read_wav(p) for p in sorted(self.places.wake_out.glob("pos_*.wav"))]
        talk = [read_wav(p) for p in sorted(self.places.wake_out.glob("neg_*.wav"))]
        others = [_noise(1.0, 0.1, s) for s in range(12)]
        live = {"neg": np.zeros((0, 4)), "pos": np.zeros((0, 4))}
        return others + mine, talk, others[:2], others[2:4], live

    def calibrate(self, pos, talk, ot, oe, live, save_to):
        Path(save_to).write_bytes(b"new model")
        return {"threshold": 0.95, "gate": 0.03, "play_gate": 0.02, "caught": 10,
                "held_out": 10, "false_wakes_talk": 0}

    def candidate(self, pos, talk, ot, live, result, seed, path, kit):
        self.candidate_pos.append(len(pos))
        return FakeKit(p_level=0.99) if self.better else kit


# ---- the hearings and the report ----------------------------------------------------------------


class ReportTest(TempCase):
    def test_report_history_and_summary(self):
        res, _ = self.record()
        folder = res["folder"]
        agri = "Hey Jarvis, search YouTube for agri change highlights."
        report = self.learn(folder, wrong={"b1-11": "Hey Jarvis, play see them out.",
                                           "b1-04": agri}, scribe_wrong={"b1-04": agri})
        self.assertTrue(report["whisper"]["ran"])
        self.assertEqual(sorted(report["whisper"]["lines_wrong"]), [4, 11])
        self.assertGreater(report["scribe_before"]["wer"], report["scribe_after"]["wer"])
        self.assertIn(11, report["scribe_before"]["lines_wrong"])
        self.assertNotIn(11, report["scribe_after"]["lines_wrong"])
        line11 = report["lines"][10]
        self.assertEqual(line11["whisper"]["names_missed"], ["Seedhe Maut"])
        self.assertTrue(line11["failed"])
        self.assertFalse(report["lines"][0]["failed"])
        self.assertEqual(report["names"]["still_failing"], ["Angry Ginge"])
        fixed = {r["n"]: r["scribe_after"].get("fixed_phrase_ok") for r in report["lines"]}
        self.assertTrue(fixed[28] and fixed[36] and fixed[37] and fixed[40])
        self.assertEqual(json.loads((folder / "report.json").read_text("utf-8"))["batch"], 1)
        hist = pl.load_progress(self.pl.out)
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["failed_ids"], ["b1-04", "b1-11"])
        text = pl.take_summary(self.pl.out)
        self.assertTrue(text.startswith("Batch 1: Whisper "))
        self.assertIn("with your names", text)
        self.assertIsNone(pl.take_summary(self.pl.out))              # shown once

    def test_whisper_fine_tune_result_goes_in_the_summary(self):
        res, _ = self.record()
        calls = []

        def improve(folder):
            calls.append(folder)
            return {"ran": True, "code": 0, "line": "words wrong 30% -> 24%"}
        report = self.learn(res["folder"], improve=improve)
        self.assertEqual(calls, [res["folder"]])
        self.assertEqual(report["whisper_improve"]["line"], "words wrong 30% -> 24%")
        self.assertIn("Whisper training: words wrong 30% -> 24%", pl.take_summary(self.pl.out))

    def test_run_whisper_improve(self):
        venv_py = self.tmp / "python.exe"
        script = self.tmp / "whisper_improve.py"
        cmd = [str(venv_py), str(script), "--batch", "{folder}"]
        no_games = FakeGames(Clock(), [])
        r = pl.run_whisper_improve(self.tmp, command=cmd, games=no_games,
                                   popen=lambda *a, **k: self.fail("ran"))
        self.assertFalse(r["ran"])
        self.assertIn("venv", r["why"])
        venv_py.write_bytes(b"")
        script.write_text("")
        popen = FakePopen(Clock())
        r = pl.run_whisper_improve(self.tmp, command=cmd, games=no_games, popen=popen,
                                   sleep=popen.clock.sleep, clock=popen.clock)
        self.assertEqual(r, {"ran": True, "code": 0, "line": "batch done: 28% -> 21%",
                             "waited_for_game_s": 0, "stopped_for_games": 0})
        self.assertEqual(popen.started[0][-1], str(self.tmp.resolve()))


# ---- no graphics card while he plays (a design rule) ------------------------------------------------


class FakeGames:
    """jarvis.games: a GPU game runs while the fake clock is inside one of `busy`."""

    def __init__(self, clock, busy):
        self.clock, self.busy = clock, list(busy)

    def gpu_game(self):
        t = self.clock()
        return "Counter-Strike 2" if any(a <= t < b for a, b in self.busy) else None

    def is_gaming(self):
        return self.gpu_game() is not None


class FakeServer:
    """whisper.Whisper's face: start / transcribe / stop, logged in `events`."""

    def __init__(self, wcfg, events, clock, hearer=None):
        self.wcfg, self.events, self.clock, self.hearer = wcfg, events, clock, hearer
        self.running = False

    def start(self, wait_s=30.0):
        self.running = True
        self.events.append(("start", Path(self.wcfg["model"]).name))

    def transcribe(self, audio, timeout=None):
        assert self.running, "transcribed with the server stopped"
        self.events.append(("hear", self.clock()))
        self.clock.t += 0.5
        return self.hearer(audio) if self.hearer else "hey jarvis"

    def stop(self):
        if self.running:
            self.events.append(("stop", self.clock()))
        self.running = False


class FakeProc:
    def __init__(self, out, clock, polls):
        self.out, self.clock, self.polls, self.returncode = out, clock, polls, None
        out.write("loading\n")

    def poll(self):
        if self.returncode is None and self.polls <= 0:
            self.out.write("batch done: 28% -> 21%\n")
            self.returncode = 0
        self.polls -= 1
        return self.returncode

    def terminate(self):
        self.returncode = -1

    def wait(self, t=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


class FakePopen:
    def __init__(self, clock, polls=2):
        self.clock, self.polls, self.started, self.procs = clock, polls, [], []

    def __call__(self, cmd, stdout=None, **kw):
        self.started.append(list(cmd))
        self.procs.append(FakeProc(stdout, self.clock, self.polls))
        return self.procs[-1]


class GamesTest(TempCase):
    def _cfg(self, setup="one"):
        return {"stt": {"whisper": {"exe": "x.exe", "setup": setup, "port": 8766,
                                    "model": "models/ggml-large-v3-turbo-q5_0.bin",
                                    "large_model": "models/ggml-large-v3-q5_0.bin"}}}

    def _whisper(self, busy, setup="one", hearer=None):
        clock, events = Clock(), []
        lw = pl.LocalWhisper(self._cfg(setup), games=FakeGames(clock, busy), sleep=clock.sleep,
                             clock=clock, free_mb=lambda: None,
                             factory=lambda wcfg: FakeServer(wcfg, events, clock, hearer))
        return lw, events, clock

    def test_scores_with_the_model_jarvis_uses(self):
        self.assertEqual(pl.jarvis_whisper_model(self._cfg("one")),
                         "models/ggml-large-v3-turbo-q5_0.bin")
        self.assertEqual(pl.jarvis_whisper_model(self._cfg("two")),
                         "models/ggml-large-v3-q5_0.bin")
        made = []
        lw = pl.LocalWhisper(self._cfg(), games=FakeGames(Clock(), []), free_mb=lambda: None,
                             factory=lambda wcfg: made.append(wcfg) or FakeServer(
                                 wcfg, [], Clock()))
        lw(np.zeros(RATE, np.float32))
        lw.close()
        self.assertEqual(made[0]["model"], "models/ggml-large-v3-turbo-q5_0.bin")
        self.assertEqual((made[0]["setup"], made[0]["game_pause"]), ("one", False))
        self.assertNotIn(made[0]["port"], pl.SKIP_PORTS)
        self.assertEqual(lw.model_name, "ggml-large-v3-turbo-q5_0.bin")

    def test_waits_for_a_game_before_starting(self):
        lw, events, clock = self._whisper([(0, 95)])
        lw(np.zeros(RATE, np.float32))
        self.assertEqual(events[0][0], "start")
        self.assertGreaterEqual(clock.t, 95)                 # started only after the game
        self.assertEqual(lw.waited_s, 120)                   # 4 checks, 30 s apart
        lw.close()

    def test_a_game_starting_stops_the_server_at_once_and_it_carries_on(self):
        lw, events, clock = self._whisper([(0.7, 100)])
        heard = [lw(np.zeros(RATE, np.float32)) for _ in range(3)]
        lw.close()
        kinds = [e[0] for e in events]
        self.assertEqual(kinds, ["start", "hear", "hear", "stop", "start", "hear", "stop"])
        self.assertEqual(events[3][1], 1.0)                  # stopped at the next check
        self.assertEqual(events[4], ("start", "ggml-large-v3-turbo-q5_0.bin"))
        self.assertGreaterEqual(events[5][1], 100)           # heard again after the game
        self.assertEqual(lw.paused, 1)
        self.assertEqual(len(heard), 3)

    def test_gives_up_after_two_hours_and_says_so(self):
        folder = self._batch([(P.BY_ID["b1-01"], wake_clip(1)),
                              (P.BY_ID["b1-02"], wake_clip(2))])
        lw, events, clock = self._whisper([(0, 10 ** 9)])
        report = pl.learn_batch(folder, {}, self.pl, whisper=lw)
        self.assertEqual(events, [])                          # never on the graphics card
        self.assertIn("kept the graphics card for 2 h", report["whisper_why"])
        self.assertFalse(report["whisper"]["ran"])
        self.assertGreaterEqual(clock.t, pl.GAME_WAIT_S)
        self.assertIn("2 h", pt.read_json(folder / "report.json")["whisper_why"])

    def test_server_is_off_before_scribe_and_the_wake_work(self):
        folder = self._batch([(P.BY_ID["b1-01"], wake_clip(1)),
                              (P.BY_ID["b1-28"], speech_take(3))])
        hearer = Hearer(folder)
        lw, events, _ = self._whisper([], hearer=hearer)

        class Scribe(FakeScribe):
            def transcribe(self_, audio, terms):
                events.append(("scribe",))
                return super().transcribe(audio, terms)
        report = pl.learn_batch(folder, {}, self.pl, whisper=lw, scribe=Scribe(hearer),
                                kit=FakeKit())
        kinds = [e[0] for e in events]
        self.assertEqual(kinds[:4], ["start", "hear", "hear", "stop"])
        self.assertEqual(set(kinds[4:]), {"scribe"})
        self.assertIsNone(lw.server)
        self.assertEqual(report["whisper_model"], "ggml-large-v3-turbo-q5_0.bin")
        self.assertEqual(report["whisper"]["wer"], 0.0)

    def test_fine_tune_waits_for_a_game_and_restarts_after_one(self):
        venv_py, script = self.tmp / "python.exe", self.tmp / "whisper_improve.py"
        venv_py.write_bytes(b"")
        script.write_text("")
        cmd = [str(venv_py), str(script), "--batch", "{folder}"]
        clock = Clock()
        popen = FakePopen(clock, polls=5)
        # A game until 40 s, then another from 100 s to 200 s (while it trains).
        games = FakeGames(clock, [(0, 40), (100, 200)])
        r = pl.run_whisper_improve(self.tmp, command=cmd, games=games, popen=popen,
                                   sleep=clock.sleep, clock=clock)
        self.assertEqual(len(popen.started), 2)
        self.assertEqual(popen.procs[0].returncode, -1)      # stopped for the game
        self.assertEqual(r["code"], 0)
        self.assertEqual(r["line"], "batch done: 28% -> 21%")
        self.assertEqual(r["stopped_for_games"], 1)
        self.assertGreater(r["waited_for_game_s"], 100)
        self.assertTrue((self.tmp / "whisper_improve.log").exists())

    def test_fine_tune_gives_up_after_two_hours(self):
        venv_py, script = self.tmp / "python.exe", self.tmp / "whisper_improve.py"
        venv_py.write_bytes(b"")
        script.write_text("")
        clock = Clock()
        r = pl.run_whisper_improve(self.tmp, command=[str(venv_py), str(script)],
                                   games=FakeGames(clock, [(0, 10 ** 9)]),
                                   popen=lambda *a, **k: self.fail("started"),
                                   sleep=clock.sleep, clock=clock)
        self.assertFalse(r["ran"])
        self.assertIn("2 h", r["why"])

    def test_missing_or_broken_games_module_means_no_game(self):
        with mock.patch.object(pl, "_games", lambda: None):
            self.assertIsNone(pl.game_running())
            self.assertEqual(pl.wait_no_game(sleep=lambda s: self.fail("waited"),
                                             clock=lambda: 0.0), (True, 0.0, ""))

        class Broken:
            def gpu_game(self):
                raise OSError("no counters")
        self.assertIsNone(pl.game_running(Broken()))

    def test_scribe_hear_uses_the_live_path_when_scribe_has_it(self):
        class Call:
            def __init__(self, view):
                self.view, self.fed, self.text, self.error, self.skipped = view, 0, "", None, ""

            def feed(self, a):
                self.fed += len(a)

            def finish(self):
                self.text = "hey jarvis play seedhe maut"

            def wait(self, t):
                return True

            def close(self):
                self.closed = True

        class Live:
            live = True
            calls = []

            def open_live(self, view):
                Live.calls.append(Call(view))
                return Live.calls[-1]
        text, mode = pl.scribe_hear(Live(), np.zeros(RATE), ["Seedhe Maut"])
        self.assertEqual((text, mode), ("hey jarvis play seedhe maut", "realtime"))
        self.assertEqual(Live.calls[0].view.known_names(), ["Seedhe Maut"])
        self.assertEqual(Live.calls[0].fed, RATE)
        self.assertTrue(Live.calls[0].closed)

    def test_word_errors_and_names(self):
        self.assertEqual(pl.word_errors("Hey Jarvis, go forward thirty seconds.",
                                        "Hey Jarvis go forward 30 seconds"), (0, 6))
        self.assertEqual(pl.word_errors("set the speed to one and a half",
                                        "set the speed to 1.5x"), (0, 8))
        self.assertEqual(pl.word_errors("play Seedhe Maut", "play see the mount")[0], 3)
        self.assertEqual(pl.names_missed([("CarryMinati", "YouTube")],
                                         "play Carry Minati's new video"), [])
        self.assertEqual(pl.names_missed([("Don Toliver", "x")], "play some don tolliver"),
                         ["Don Toliver"])
        self.assertEqual(pl.jarvis_words("Hey Jarvis, play some Travis Scott"), 1)

    def test_fixed_phrases(self):
        self.assertTrue(P.fixed_phrase_ok(P.BY_ID["b1-40"], "Terminate."))
        self.assertFalse(P.fixed_phrase_ok(P.BY_ID["b1-40"], "Determinate."))
        self.assertTrue(P.fixed_phrase_ok(P.BY_ID["b1-28"], "Aloud, aloud."))
        self.assertTrue(P.fixed_phrase_ok(P.BY_ID["b1-37"], "Hey Jarvis, resume ElevenLabs."))
        self.assertFalse(P.fixed_phrase_ok(P.BY_ID["b1-37"], "Hey Jarvis, resume the video."))
        self.assertIsNone(P.fixed_phrase_ok(P.BY_ID["b1-01"], "anything"))


# ---- batches over time ---------------------------------------------------------------------------


def _files(folder: Path) -> dict:
    return {p.name: hashlib.md5(p.read_bytes()).hexdigest()
            for p in sorted(folder.iterdir()) if p.suffix in (".wav", ".jsonl")}


class BatchesTest(TempCase):
    def test_two_batches(self):
        res1, _ = self.record()
        b1 = res1["folder"]
        self.learn(b1, wrong={"b1-11": "Hey Jarvis, play see them out.",
                              "b1-04": "Hey Jarvis, search YouTube for agri change "
                                       "highlights."})
        before = _files(b1)
        _, plan = pt.plan_next(self.pl.out, self.pl.memory, self.cmdlog)
        self.assertEqual(plan, pt.plan_next(self.pl.out, self.pl.memory, self.cmdlog)[1])
        again = {p["line"].id: p for p in plan if p["why"] == "again"}
        self.assertEqual(set(again), {"b1-04", "b1-11"})
        self.assertEqual(again["b1-11"]["text"], "Hey Jarvis, play Seedhe Maut on Spotify.")
        ids = [p["line"].id for p in plan]
        self.assertEqual(len(ids), 40)
        self.assertEqual(len(set(ids)), 40)
        new = [i for i in ids if i not in again]
        self.assertFalse(set(new) & {ln.id for ln in P.BATCH_1})
        self.assertTrue({"cf02", "sp02"} <= set(ids))           # allowed + terminate
        cats = Counter(p["line"].cat for p in plan)
        self.assertGreaterEqual(len(cats), 14)                  # spread over categories

        res2, ov2 = self.record()
        b2 = res2["folder"]
        self.assertEqual(res2["batch"], 2)
        self.assertNotEqual(b1, b2)
        self.assertIn("Batch 2, line 1 of 40", [c[2] for c in ov2.texts("prompt")])
        self.assertEqual([r["id"] for r in pt.read_jsonl(b2 / "index.jsonl")], ids)
        self.learn(b2)
        self.assertEqual(_files(b1), before)                     # batch 1 untouched
        hist = pl.load_progress(self.pl.out)
        self.assertEqual([h["batch"] for h in hist], [1, 2])
        self.assertIn("->", pl.take_summary(self.pl.out))
        self.assertEqual(len(pt.read_jsonl(self.pl.out / "index.jsonl")), 80)
        self.assertEqual(len(pt.read_jsonl(self.pl.out / "manifest.jsonl")), 80)

    def test_three_batches_failed_lines_come_back_until_right(self):
        res1, _ = self.record()
        self.learn(res1["folder"], wrong={"b1-11": "Hey Jarvis, play see them out.",
                                          "b1-15": "Hey Jarvis, play some Don Tolliver."})
        res2, _ = self.record()
        ids2 = [r["id"] for r in pt.read_jsonl(res2["folder"] / "index.jsonl")]
        self.assertTrue({"b1-11", "b1-15"} <= set(ids2))
        # Batch 2: Seedhe Maut heard right now, Don Toliver still wrong.
        self.learn(res2["folder"], wrong={"b1-15": "Hey Jarvis, put on some Don Tolliver."})
        res3, _ = self.record()
        ids3 = [r["id"] for r in pt.read_jsonl(res3["folder"] / "index.jsonl")]
        self.assertIn("b1-15", ids3)
        self.assertNotIn("b1-11", ids3)
        self.assertEqual(set(ids3) & set(ids2), {"b1-15"})      # the rest is all new
        self.learn(res3["folder"])
        hist = pl.load_progress(self.pl.out)
        self.assertEqual([h["batch"] for h in hist], [1, 2, 3])
        self.assertEqual(len(pt.batch_dirs(self.pl.out)), 3)
        self.assertEqual(sum(1 for _ in self.pl.out.rglob("*.wav")), 120)
        self.assertEqual(len(pt.read_jsonl(self.pl.out / "index.jsonl")), 120)
        stats = pt.line_stats(pt.load_history(self.pl.out))
        self.assertEqual(stats["b1-15"]["count"], 3)
        self.assertFalse(stats["b1-15"]["latest"]["failed"])

    def test_his_real_names_come_in(self):
        self.record()
        from jarvis.memory import Memory
        mem = Memory(self.pl.memory)
        mem.add_name("Beer Biceps", "YouTube channel")
        self.cmdlog.write_text(json.dumps({"tool": "spotify_play", "source": "model",
                                           "args": {"query": "Chemical by Post Malone"}}) +
                               "\n", encoding="utf-8")
        _, plan = pt.plan_next(self.pl.out, self.pl.memory, self.cmdlog)
        yours = {p["text"]: p for p in plan if p["why"] == "yours"}
        self.assertIn("Hey Jarvis, open Beer Biceps on YouTube.", yours)
        self.assertIn("Hey Jarvis, play Chemical by Post Malone.", yours)
        # Names phrase training added itself (Seedhe Maut...) don't count as his use.
        self.assertFalse(any("Seedhe" in t for t in yours))

    def test_unlearned_batch_doesnt_count_as_failed(self):
        self.record()
        _, plan = pt.plan_next(self.pl.out, self.pl.memory, self.cmdlog)
        self.assertFalse([p for p in plan if p["why"] == "again"])
        self.assertEqual(len(pl.unlearned(self.pl.out)), 1)


# ---- the bench --------------------------------------------------------------------------------


class BenchTest(TempCase):
    def test_clean_cases_from_batch_one(self):
        cases = pl.bench_cases("clean", self.pl.out)
        self.assertEqual(len(cases), 36)                         # 40 minus 4 fixed phrases
        by_text = {c[0]: c for c in cases}
        text, tools, ctx, check, opts = by_text["exit full screen and play the second video."]
        self.assertEqual((tools, ctx), ({"steps"}, "live2113"))
        self.assertTrue(check({"steps": [{"tool": "app_control", "args": {"action":
                                          "exit_full_screen"}},
                                         {"tool": "pick_video", "args": {"n": 2}}]}))
        self.assertFalse(check({"steps": [{"tool": "pick_video", "args": {"n": 2}}]}))
        _, _, _, check, opts = by_text["The latest one."]
        self.assertEqual(opts["pending"][0], "Play a Sidemen video.")
        self.assertTrue(check({"query": "Sidemen", "newest": True}))
        self.assertIn("last", by_text["no, I meant the Think School one."][4])

    def test_heard_cases_grow_with_batches(self):
        res, _ = self.record()
        self.learn(res["folder"], wrong={"b1-11": "Hey Jarvis, play see them out."})
        heard = pl.bench_cases("heard", self.pl.out)
        self.assertEqual(len(heard), 36)
        self.assertIn("play see them out.", [c[0] for c in heard])
        self.assertIn("play see them out.", [c[4].get("alt") for c in heard])

    def test_every_pool_line_has_a_usable_expectation(self):
        ops = {"has", "not", "eq", "in", "is", "tools"}
        for ln in P.POOL:
            e = ln.expect
            if e["via"] == "brain":
                self.assertTrue(e["tools"], ln.id)
                self.assertTrue(all(c[1] in ops for c in e["checks"]), ln.id)
                self.assertIsInstance(P.check_args({}, e["checks"]), bool)
            else:
                self.assertTrue(P.fixed_phrase_ok(ln, ln.text), ln.id)
        self.assertEqual(len(P.BATCH_1), 40)
        self.assertGreaterEqual(len(P.POOL), 200)


if __name__ == "__main__":
    unittest.main()
