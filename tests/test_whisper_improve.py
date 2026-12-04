"""Improving the local Whisper on his confirmed clips (design note): the
pure logic (jarvis.whisper_tune) and the graphics-card handshake (jarvis.gpu_lend).
The trainer itself (scripts/whisper_improve.py) needs torch and runs in its own venv; it
isn't imported here. Temp folders and fake kernels only; one test uses real Windows
events under unique names (never Jarvis's or a real trainer's)."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

from jarvis import gpu_lend
from jarvis import whisper_tune as wt

ROOT = Path(__file__).resolve().parents[1]


def touch(p: Path) -> str:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"RIFF0000WAVE")
    return str(p)


class WordsTest(unittest.TestCase):
    def test_words_like_tonights_comparisons_plus_numbers(self):
        self.assertEqual(wt.words("Play some Lo-Fi music, on Spotify!"),
                         ["play", "some", "lofi", "music", "on", "spotify"])
        self.assertEqual(wt.words("go forward thirty seconds"), wt.words("Go forward 30 seconds."))
        self.assertEqual(wt.words("twenty five past nine"), ["25", "past", "9"])
        self.assertEqual(wt.words("CarryMinati's new video"), ["carryminati's", "new", "video"])

    def test_word_errors_and_score(self):
        self.assertEqual(wt.word_errors("open whatsapp", "Open WhatsApp."), 0)
        self.assertEqual(wt.word_errors("open whatsapp", "hope it works"), 3)
        self.assertEqual(wt.word_errors("play kesariya by arijit singh", "play by arijit"), 2)
        s = wt.score([("open whatsapp", "Open WhatsApp."), ("open whatsapp", "hope it works")])
        self.assertEqual((s["clips"], s["ref_words"], s["errors"], s["exact"]), (2, 4, 3, 1))
        self.assertAlmostEqual(s["wer"], 0.75)
        self.assertAlmostEqual(s["mean_clip_wer"], 0.75)
        self.assertEqual(wt.score([])["wer"], 0.0)

    def test_label_text_in_whispers_style(self):
        self.assertEqual(wt.label_text("open  whatsapp"), " Open whatsapp.")
        self.assertEqual(wt.label_text("Hey Jarvis, what's the time?"), " Hey Jarvis, what's the time?")
        self.assertEqual(wt.label_text(""), "")


class SplitTest(unittest.TestCase):
    def test_same_words_same_split_whatever_the_id_or_mic(self):
        a = {"id": "enroll_lenovo/cmd_13", "text": "Play some lofi music on Spotify",
             "source": "enroll_lenovo"}
        b = {"id": "phrase_x_07", "text": "play some lo-fi music on spotify.",
             "source": "phrase_train"}
        self.assertEqual(wt.assign_split(a), wt.assign_split(b))

    def test_regression_sources_never_train(self):
        for src in wt.REGRESSION_SOURCES:
            self.assertEqual(wt.assign_split({"id": "x", "text": "hello there", "source": src}),
                             "regression")

    def test_shares_roughly_right_and_stable(self):
        rows = [{"id": str(i), "text": f"line number {i} about thing {i * 7}", "source": "p"}
                for i in range(2000)]
        first = [wt.assign_split(r) for r in rows]
        self.assertEqual(first, [wt.assign_split(r) for r in rows])     # stable
        share = {k: first.count(k) / len(first) for k in ("train", "dev", "heldout")}
        self.assertAlmostEqual(share["heldout"], wt.HELDOUT_SHARE, delta=0.03)
        self.assertAlmostEqual(share["dev"], wt.DEV_SHARE, delta=0.03)
        by_id = {wt.assign_split(r, key="id") for r in rows}
        self.assertEqual(by_id, {"train", "dev", "heldout"})


class ManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_manifest_checks_and_dedupes(self):
        a = touch(self.d / "a.wav")
        b = touch(self.d / "b.wav")
        c = touch(self.d / "c.wav")
        reg = touch(self.d / "r.wav")
        rows = [
            {"id": "1", "audio": a, "text": "open whatsapp", "source": "phrase_train"},
            {"id": "1", "audio": b, "text": "open youtube", "source": "phrase_train"},  # dup id
            {"id": "2", "audio": a, "text": "open whatsapp", "source": "voice_log"},    # same file
            {"id": "3", "audio": str(self.d / "gone.wav"), "text": "x y", "source": "p"},
            {"id": "4", "audio": c, "text": "  ...  ", "source": "p"},
            {"id": "5", "audio": c, "text": "play it", "source": "p", "confirmed": False},
            {"id": "6", "audio": c, "text": "Hey, what's going on", "source": "voice_log"},
            {"id": "r", "audio": reg, "text": "Hey, what's going on", "source": "owner_talk"},
        ]
        kept, skipped = wt.build_manifest(rows)
        self.assertEqual([r["id"] for r in kept], ["1", "6", "r"])
        self.assertEqual(sorted(s["why"] for s in skipped),
                         ["audio missing", "duplicate id", "no words", "not confirmed",
                          "same audio twice"])
        by = {r["id"]: r for r in kept}
        self.assertNotIn(by["6"]["split"], ("train", "dev"))     # a regression sentence
        self.assertEqual(by["r"]["split"], "regression")
        self.assertEqual(sum(sum(v.values()) for v in wt.counts(kept).values()), 3)

    def test_labelled_clips_are_tonights_32(self):
        data = self.d / "data"
        rows = wt.labelled_clips(data, ROOT / "jarvis")
        self.assertEqual(len(rows), 32)
        src = [r["source"] for r in rows]
        self.assertEqual((src.count("enroll_lenovo"), src.count("enroll_nvidia"),
                          src.count("owner_talk")), (10, 10, 12))
        first = rows[0]
        self.assertEqual(first["text"], "Play some lofi music on Spotify")
        self.assertEqual(Path(first["audio"]), data / "enroll" / "cmd_13.wav")
        self.assertTrue(any(Path(r["audio"]) == data / "backup_nvidia_broadcast" / "enroll" /
                            "cmd_22.wav" for r in rows))
        self.assertTrue(any(Path(r["audio"]) == data / "wake_train" / "neg_12.wav" for r in rows))

    def test_manifest_rows_relative_paths_and_unconfirmed(self):
        m = self.d / "exp" / "whisper_manifest.jsonl"
        m.parent.mkdir()
        m.write_text("\n".join(json.dumps(r) for r in [
            {"id": "c1", "audio": "clips/1.wav", "text": "open netflix", "source": "voice_log",
             "split": "train"},
            {"id": "c2", "audio": "clips/2.wav", "text": "open spotify", "source": "voice_log",
             "status": "wrong"},
            {"id": "c3", "audio": "clips/3.wav", "text": "", "source": "voice_log"},
        ]) + "\nnot json\n", encoding="utf-8")
        rows = wt.manifest_rows(m)
        self.assertEqual([r["id"] for r in rows], ["c1"])
        self.assertEqual(Path(rows[0]["audio"]), m.parent / "clips" / "1.wav")
        self.assertEqual(rows[0]["given_split"], "train")

    def test_phrase_clips_in_the_recorders_format(self):
        root = self.d / "phrase_train"
        f1, f2 = "20261118-0215", "20261119-2100"
        w1 = touch(root / f1 / "01.wav")
        touch(root / f1 / "02.wav")
        touch(root / f2 / "01.wav")

        def row(folder, n, text, quality="ok", lid="mu05"):
            return {"batch": 1, "folder": folder, "n": n, "id": lid, "text": text,
                    "command": text, "audio": f"{folder}/{n:02d}.wav", "quality": quality,
                    "source": "phrase_train", "confirmed": True}
        idx = [row(f1, 1, "Hey Jarvis, play Brown Munde by AP Dhillon."),
               row(f1, 2, "Hey Jarvis, pause the video.", quality="low: cut off"),
               row(f2, 1, "Hey Jarvis, play Brown Munde by AP Dhillon.")]   # same line again
        (root / "index.jsonl").write_text("".join(json.dumps(r) + "\n" for r in idx),
                                          encoding="utf-8")
        (root / f1 / "index.jsonl").write_text("".join(json.dumps(r) + "\n" for r in idx[:2]),
                                               encoding="utf-8")
        (root / "manifest.jsonl").write_text(json.dumps(
            {"id": f"phrase_{f1}_01", "audio": str(Path(w1).resolve()),
             "text": idx[0]["text"], "source": "phrase_train", "split": "test"}) + "\n",
            encoding="utf-8")
        (root / "history.jsonl").write_text('{"batch": 1, "result": "x"}\n', encoding="utf-8")
        rows = wt.phrase_clips(root)
        self.assertEqual(sorted(r["id"] for r in rows), [f"phrase_{f1}_01", f"phrase_{f2}_01"])
        self.assertTrue(all(os.path.isfile(r["audio"]) for r in rows))
        self.assertTrue(all(r["text"].startswith("Hey Jarvis") for r in rows))
        self.assertEqual(wt.phrase_clips(self.d / "nothing"), [])
        kept, skipped = wt.build_manifest(rows)
        self.assertEqual(len(kept), 2)
        self.assertEqual(kept[0]["split"], kept[1]["split"])    # the same line, one side

    def test_tts_clips(self):
        folder = self.d / "tts"
        touch(folder / "david_01.wav")
        wt.write_manifest(folder / "index.jsonl", [{"id": "tts/david_01", "audio": "david_01.wav",
                                                    "text": wt.TTS_SENTENCES[0]}])
        rows = wt.tts_clips(folder)
        self.assertEqual(rows[0]["source"], "tts")
        kept, _ = wt.build_manifest(rows)
        self.assertEqual(kept[0]["split"], "regression")


def sc(errors, ref_words=100, clips=20):
    return {"clips": clips, "ref_words": ref_words, "errors": errors,
            "wer": errors / ref_words, "mean_clip_wer": errors / ref_words, "exact": 0}


class DecideTest(unittest.TestCase):
    def test_kept_when_fewer_held_out_errors_and_speech_not_worse(self):
        d = wt.decide({"heldout": sc(22), "regression": sc(4)},
                      {"heldout": sc(18), "regression": sc(4)})
        self.assertTrue(d["keep"])
        self.assertEqual(wt.result_line(d),
                         "Whisper: 22% -> 18% words wrong on clips it didn't train on, kept")

    def test_not_kept_when_not_fewer(self):
        d = wt.decide({"heldout": sc(22), "regression": sc(4)},
                      {"heldout": sc(22), "regression": sc(3)})
        self.assertFalse(d["keep"])
        self.assertEqual(wt.result_line(d), "Whisper: 22% -> 22% words wrong on clips it "
                                            "didn't train on, not better, kept the current one")

    def test_not_kept_when_ordinary_speech_worse(self):
        d = wt.decide({"heldout": sc(22), "regression": sc(4)},
                      {"heldout": sc(18), "regression": sc(6)})
        self.assertFalse(d["keep"])
        self.assertIn("ordinary speech got worse (4% -> 6%)", wt.result_line(d))
        self.assertTrue(wt.decide({"heldout": sc(22), "regression": sc(4)},
                                  {"heldout": sc(18), "regression": sc(5)},
                                  regression_slack=1)["keep"])

    def test_too_few_held_out_clips(self):
        d = wt.decide({"heldout": sc(9, 10, 2), "regression": sc(4)},
                      {"heldout": sc(5, 10, 2), "regression": sc(4)})
        self.assertFalse(d["keep"])
        self.assertIn("too few to judge", wt.result_line(d))

    def test_must_beat_the_last_kept_candidate_too(self):
        d = wt.decide({"heldout": sc(22), "regression": sc(4)},
                      {"heldout": sc(18), "regression": sc(4)},
                      previous={"heldout": sc(17), "regression": sc(4)})
        self.assertFalse(d["keep"])
        self.assertTrue(any("last kept" in w for w in d["why"]))

    def test_close_numbers_get_a_decimal_and_not_run_line(self):
        d = wt.decide({"heldout": sc(181, 1000)}, {"heldout": sc(179, 1000)})
        self.assertIn("18.1% -> 17.9%", wt.result_line(d))
        self.assertEqual(wt.result_line(None, "a game was running"),
                         "Whisper: not trained this time (a game was running), kept the current one")

    def test_recipe(self):
        r = wt.recipe(40, 5, "turbo")
        self.assertEqual((r["lora_r"], r["lr"], r["patience"], r["encoder_top_layers"]),
                         (8, 1e-4, 2, 0))
        self.assertEqual(r["steps_per_epoch"], 10)
        self.assertEqual(wt.recipe(40, 0, "tiny")["patience"], 0)
        self.assertGreater(wt.recipe(40, 0, "tiny")["lr"], r["lr"])


class FilesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_run_dirs_never_reused(self):
        t = time.mktime((2026, 11, 18, 2, 30, 0, 0, 0, -1))
        a, b = wt.run_dir(self.d, t), wt.run_dir(self.d, t)
        self.assertEqual((a.name, b.name), ("20261118-0230", "20261118-0230-2"))

    def test_history_and_last_kept(self):
        model = touch(self.d / "m.bin")
        wt.append_history(self.d, {"run": "a", "base": "turbo", "keep": True, "model": model})
        wt.append_history(self.d, {"run": "b", "base": "turbo", "keep": False, "model": model})
        wt.append_history(self.d, {"run": "c", "base": "turbo", "keep": True,
                                   "model": str(self.d / "deleted.bin")})
        wt.append_history(self.d, {"run": "d", "base": "tiny", "keep": True, "model": model})
        self.assertEqual(wt.last_kept(self.d, "turbo")["run"], "a")
        self.assertIsNone(wt.last_kept(self.d, "small"))

    def test_result_files_for_the_phrase_learner(self):
        self.assertIsNone(wt.read_result("20261118-0215", self.d))
        wt.write_result(self.d, r"E:\x\data\phrase_train\20261118-0215\\", "Whisper: line",
                        {"keep": True})
        got = wt.read_result("20261118-0215", self.d)
        self.assertEqual((got["line"], got["keep"]), ("Whisper: line", True))
        self.assertEqual(wt.read_result(None, self.d)["line"], "Whisper: line")
        self.assertEqual(wt.batch_name(None), "manual")
        self.assertEqual(wt.batch_name("a b/c?d"), "c_d")

    def test_summary_text(self):
        d = wt.decide({"heldout": sc(22), "regression": sc(4)},
                      {"heldout": sc(18), "regression": sc(4)})
        text = wt.summary_text({"line": wt.result_line(d), "decision": d,
                                "counts": {"train": {"p": 30}, "heldout": {"p": 8}},
                                "scores": {"current": {"heldout": sc(22)},
                                           "candidate": {"heldout": sc(18)}},
                                "model": "C:\\m.bin"})
        self.assertIn("30 trained on", text)
        self.assertIn("  candidate: held out 18.0% words wrong", text)
        self.assertIn("Kept as a candidate", text)
        self.assertNotIn("\u2014", text)

    def test_nvidia_smi_and_ports(self):
        self.assertEqual(wt.parse_nvidia_smi("12282, 9276, 2734\nbad line\n"),
                         [{"total": 12282, "used": 9276, "free": 2734}])
        self.assertEqual(wt.parse_nvidia_smi(""), [])
        self.assertEqual(wt.pick_port(lambda p: p >= 8792), 8792)
        self.assertIsNone(wt.pick_port(lambda p: True, candidates=(8765, 8766, 8767)))
        self.assertIsNone(wt.pick_port(lambda p: False))


# ---- the graphics-card handshake -----------------------------------------------------------

class FakeKernel:
    """Named mutexes and manual-reset events in memory (threading.Event)."""

    def __init__(self):
        self.mutexes: dict = {}
        self.events: dict = {}
        self.handles: dict = {}
        self.n = 0
        self.lock = threading.Lock()

    def _h(self, kind, name):
        with self.lock:
            self.n += 1
            self.handles[self.n] = (kind, name)
            return self.n

    def mutex_exists(self, name):
        return self.mutexes.get(name, 0) > 0

    def create_mutex(self, name):
        existed = self.mutex_exists(name)
        self.mutexes[name] = self.mutexes.get(name, 0) + 1
        return self._h("m", name), existed

    def event(self, name):
        self.events.setdefault(name, threading.Event())
        return self._h("e", name)

    def _ev(self, h):
        return self.events[self.handles[h][1]]

    def set(self, h):
        self._ev(h).set()

    def reset(self, h):
        self._ev(h).clear()

    def wait(self, h, ms):
        return self._ev(h).wait(ms / 1000)

    def is_set(self, h):
        return self._ev(h).is_set()

    def close(self, h):
        kind, name = self.handles.pop(h, (None, None))
        if kind == "m":
            self.mutexes[name] -= 1


class HandshakeTest(unittest.TestCase):
    def setUp(self):
        self.k = FakeKernel()
        self.names = gpu_lend.Names()

    def tearDown(self):
        while gpu_lend._jarvis.count:
            gpu_lend.jarvis_done_with_gpu(kernel=self.k)

    def req_set(self):
        return self.k.mutex_exists(self.names.request)

    def test_no_trainer_go_ahead_at_once_and_the_request_stays_until_done(self):
        t = time.monotonic()
        self.assertTrue(gpu_lend.jarvis_needs_gpu(5.0, kernel=self.k))
        self.assertLess(time.monotonic() - t, 1.0)
        self.assertTrue(self.req_set())             # a trainer starting now waits
        self.assertTrue(gpu_lend.jarvis_needs_gpu(5.0, kernel=self.k))    # nested
        gpu_lend.jarvis_done_with_gpu(kernel=self.k)
        self.assertTrue(self.req_set())
        gpu_lend.jarvis_done_with_gpu(kernel=self.k)
        self.assertFalse(self.req_set())
        gpu_lend.jarvis_done_with_gpu(kernel=self.k)     # extra: harmless
        self.assertFalse(gpu_lend.trainer_running(kernel=self.k))

    def test_idle_trainer_answers_at_once(self):
        with gpu_lend.TrainerSession(kernel=self.k) as s:
            self.assertTrue(gpu_lend.trainer_running(kernel=self.k))
            self.assertTrue(gpu_lend.jarvis_needs_gpu(2.0, kernel=self.k))
            self.assertTrue(s.should_yield())
            gpu_lend.jarvis_done_with_gpu(kernel=self.k)
            self.assertFalse(s.should_yield())
        self.assertFalse(gpu_lend.trainer_running(kernel=self.k))

    def test_busy_trainer_steps_aside_then_jarvis_goes_ahead(self):
        with gpu_lend.TrainerSession(kernel=self.k) as s:
            s.gpu_taken()
            freed = threading.Event()

            def trainer():
                while not s.should_yield():
                    time.sleep(0.005)
                s.gpu_released()              # checkpoint saved, worker ended
                freed.set()
            th = threading.Thread(target=trainer, daemon=True)
            th.start()
            self.assertTrue(gpu_lend.jarvis_needs_gpu(5.0, kernel=self.k))
            self.assertTrue(freed.is_set())
            th.join(2)
            gpu_lend.jarvis_done_with_gpu(kernel=self.k)
            self.assertFalse(s.should_yield())   # it may take the card again

    def test_timeout_when_the_trainer_doesnt_answer(self):
        with gpu_lend.TrainerSession(kernel=self.k) as s:
            s.gpu_taken()
            t = time.monotonic()
            self.assertFalse(gpu_lend.jarvis_needs_gpu(0.05, kernel=self.k))
            self.assertLess(time.monotonic() - t, 1.0)
            self.assertTrue(s.should_yield())    # it still sees the request

    def test_a_request_ends_with_the_process_that_made_it(self):
        with gpu_lend.TrainerSession(kernel=self.k) as s:
            gpu_lend.jarvis_needs_gpu(0.0, kernel=self.k)
            self.assertTrue(s.should_yield())
            self.k.close(gpu_lend._jarvis.req)       # Jarvis crashed: Windows closes it
            self.assertFalse(s.should_yield())
            gpu_lend._jarvis.count, gpu_lend._jarvis.req = 0, None
            gpu_lend._jarvis.yielded = gpu_lend._jarvis.kernel = None

    def test_one_trainer_at_a_time_and_exit_frees(self):
        with gpu_lend.TrainerSession(kernel=self.k) as s:
            with self.assertRaises(gpu_lend.AlreadyTraining):
                gpu_lend.TrainerSession(kernel=self.k).__enter__()
            s.gpu_taken()
            self.assertFalse(self.k.events[self.names.yielded].is_set())
        self.assertTrue(self.k.events[self.names.yielded].is_set())
        self.assertEqual(self.k.handles, {})

    def test_worker_side_check(self):
        self.assertFalse(gpu_lend.yield_requested(kernel=self.k))
        gpu_lend.jarvis_needs_gpu(0.0, kernel=self.k)
        self.assertTrue(gpu_lend.yield_requested(kernel=self.k))
        gpu_lend.jarvis_done_with_gpu(kernel=self.k)
        self.assertFalse(gpu_lend.yield_requested(kernel=self.k))


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class PauserTest(unittest.TestCase):
    def test_reasons_in_order_and_rate_limited(self):
        clock = Clock()
        state = {"req": False, "game": None, "free": 4000}
        calls = {"game": 0, "free": 0}

        def game():
            calls["game"] += 1
            return state["game"]

        def free():
            calls["free"] += 1
            return state["free"]
        p = gpu_lend.Pauser(lambda: state["req"], game, free, min_free_mb=500, clock=clock)
        self.assertIsNone(p.reason())
        state["req"] = True
        self.assertEqual(p.reason(), "Jarvis needs the graphics card")
        state["req"] = False
        state["game"] = "cs2.exe"
        self.assertIsNone(p.reason())                 # checked < 2 s ago
        clock.t = 2.0
        self.assertEqual(p.reason(), "cs2.exe is running")
        state["game"] = True
        clock.t = 4.0
        self.assertEqual(p.reason(), "a game is running")
        state["game"] = None
        state["free"] = 200
        clock.t = 6.0
        self.assertIsNone(p.reason())                 # memory checked < 10 s ago
        clock.t = 10.0
        self.assertEqual(p.reason(), "graphics memory is short (200 MB free)")
        self.assertEqual(calls["free"], 2)

    def test_broken_checks_dont_stop_training(self):
        def boom():
            raise RuntimeError("x")
        p = gpu_lend.Pauser(lambda: False, boom, boom, clock=Clock())
        self.assertIsNone(p.reason())
        self.assertIsNone(p.blocking(1000))

    def test_blocking_is_fresh_and_counts_memory(self):
        state = {"req": False, "game": False, "free": 1500}
        p = gpu_lend.Pauser(lambda: state["req"], lambda: state["game"], lambda: state["free"],
                            clock=Clock())
        self.assertIsNone(p.blocking(1000))
        self.assertEqual(p.blocking(2000), "only 1500 MB of graphics memory free (needs 2000)")
        state["game"] = "FC 26"
        self.assertEqual(p.blocking(0), "FC 26 is running")
        state["req"] = True
        self.assertEqual(p.blocking(0), "Jarvis is using the graphics card")

    def test_wait_until_clear(self):
        clock = Clock()
        reasons = iter(["a game is running", "a game is running", "Jarvis is using it", None])
        told = []
        got = gpu_lend.wait_until_clear(lambda: next(reasons), max_wait_s=100, poll_s=5,
                                        sleep=clock.sleep, clock=clock, on_wait=told.append)
        self.assertIsNone(got)
        self.assertEqual(told, ["a game is running", "Jarvis is using it"])
        self.assertEqual(clock.t, 15)
        clock2 = Clock()
        got = gpu_lend.wait_until_clear(lambda: "a game is running", max_wait_s=12, poll_s=5,
                                        sleep=clock2.sleep, clock=clock2)
        self.assertEqual(got, "a game is running")
        self.assertEqual(clock2.t, 15)


@unittest.skipUnless(sys.platform == "win32", "Windows events")
class RealWindowsEventsTest(unittest.TestCase):
    """The real kernel32 calls (argument types, 64-bit handles), under unique names."""

    def test_round_trip(self):
        tag = uuid.uuid4().hex[:12]
        names = gpu_lend.Names(trainer=f"Local\\JarvisTest-{tag}-t",
                               request=f"Local\\JarvisTest-{tag}-r",
                               yielded=f"Local\\JarvisTest-{tag}-y")
        k = gpu_lend.Win32()
        self.assertFalse(gpu_lend.trainer_running(kernel=k, names=names))
        try:
            with gpu_lend.TrainerSession(kernel=k, names=names) as s:
                self.assertTrue(gpu_lend.trainer_running(kernel=k, names=names))
                s.gpu_taken()

                def trainer():
                    deadline = time.monotonic() + 5
                    while not s.should_yield() and time.monotonic() < deadline:
                        time.sleep(0.005)
                    s.gpu_released()
                th = threading.Thread(target=trainer, daemon=True)
                th.start()
                self.assertTrue(gpu_lend.jarvis_needs_gpu(5.0, kernel=k, names=names))
                th.join(5)
                self.assertTrue(gpu_lend.yield_requested(kernel=k, names=names))
                gpu_lend.jarvis_done_with_gpu(kernel=k, names=names)
                self.assertFalse(s.should_yield())
                with self.assertRaises(gpu_lend.AlreadyTraining):
                    gpu_lend.TrainerSession(kernel=k, names=names).__enter__()
        finally:
            while gpu_lend._jarvis.count:
                gpu_lend.jarvis_done_with_gpu(kernel=k, names=names)
        self.assertFalse(gpu_lend.trainer_running(kernel=k, names=names))


if __name__ == "__main__":
    unittest.main()
