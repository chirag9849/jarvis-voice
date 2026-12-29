"""Parakeet v3 with his names as hotwords, and the way back to v2 by itself (2026-12-25).

Fake recognisers and temp folders only: no model, no sherpa-onnx decode, no data/."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import speechmodels, config, listener, vocab
from tests.test_stress_helpers import make_listener

LETTERS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'-.,")


class Hotwords(unittest.TestCase):
    def names(self, *names):
        text, n, bad = vocab.hotwords(names, LETTERS)
        return [h.rsplit(" :", 1)[0] for h in text.split("/")], n, bad

    def test_apps_and_saved_names_each_with_the_score(self):
        text, n, bad = vocab.hotwords(["Blue Lantern"], LETTERS)
        self.assertTrue(all(h.endswith(f" :{vocab.HOTWORD_SCORE}") for h in text.split("/")))
        got, n, bad = self.names("Blue Lantern")
        self.assertEqual(got, [*vocab.APP_NAMES, *vocab.LIBRARY_APPS, "Blue Lantern"])
        self.assertEqual((n, bad), (len(got), 0))

    def test_one_the_model_cannot_spell_is_dropped_alone(self):
        got, n, bad = self.names("Good Name", "Bad*Name", "नाम", "Caf\u00e9 Uno", "Other Name")
        self.assertIn("Good Name", got)
        self.assertIn("Other Name", got)
        self.assertEqual((len(got), bad), (n, 3))

    def test_letters_that_mean_something_to_sherpa_never_get_in(self):
        got, _, _ = self.names("Salt & Pepper", "AC/DC :9")
        self.assertIn("Salt and Pepper", got)
        self.assertIn("AC DC 9", got)

    def test_long_sentences_doubles_and_tiny_ones_stay_out(self):
        got, _, bad = self.names("a name of far too many words", "Spotify", "ab")
        self.assertEqual(got, [*vocab.APP_NAMES, *vocab.LIBRARY_APPS])
        self.assertEqual(bad, 2)


class Loading(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for name in ("v3", "v2"):
            (self.dir / name).mkdir()
            for f in config.FINAL_FILES:
                (self.dir / name / f).write_text("a 0\nb 1\n<blk> 2\n", encoding="utf-8")
        (self.dir / "v3" / "bpe.vocab").write_text("a\t0\n", encoding="utf-8")
        self.calls = []
        self.fail = lambda kw: False

    def load(self, version="2.0.4", **stt):
        def fake(**kw):
            self.calls.append((Path(kw["encoder"]).parent.name, "bpe_vocab" in kw))
            if self.fail(kw):
                raise RuntimeError("broken")
            return SimpleNamespace(kw=kw)
        lis = listener.Listener.__new__(listener.Listener)
        lis.stt = {"final_dir": str(self.dir / "v3"), "final_fallback": str(self.dir / "v2"),
                   "final_hotwords": True, "threads": 4, **stt}
        with mock.patch.object(listener.sherpa_onnx, "__version__", version), \
                mock.patch.object(listener.sherpa_onnx, "OfflineRecognizer",
                                  SimpleNamespace(from_transducer=fake)), \
                self.assertLogs("jarvis", "INFO") as logs:
            lis.final = lis._load_final()
        self.logs = "\n".join(logs.output)
        return lis

    def test_v3_with_hotwords_on_the_new_package(self):
        lis = self.load()
        self.assertEqual(self.calls, [("v3", True)])
        self.assertEqual(lis._pieces, {"a", "b", "<blk>"})

    def test_v3_without_them_on_the_old_package(self):
        lis = self.load("2.0.1")
        self.assertEqual(self.calls, [("v3", False)])
        self.assertIsNone(lis._pieces)
        lis._refresh_hotwords(SimpleNamespace(memory=None))
        self.assertEqual(lis._hot, "")

    def test_switched_off_in_the_config(self):
        self.load(final_hotwords=False)
        self.assertEqual(self.calls, [("v3", False)])

    def test_an_encoder_without_its_weights_file_is_a_half_copy(self):
        (self.dir / "v3" / "encoder.int8.onnx").write_bytes(b"graph location encoder.int8.weights")
        self.load()
        self.assertEqual(self.calls, [("v2", False)])
        self.assertIn("not complete", self.logs)
        self.calls.clear()
        (self.dir / "v3" / "encoder.int8.weights").write_bytes(b"w")
        self.load()
        self.assertEqual(self.calls, [("v3", True)])

    def test_a_missing_file_means_v2_and_a_log_line(self):
        for f in ("encoder.int8.onnx", "tokens.txt"):
            with self.subTest(f):
                self.calls.clear()
                (self.dir / "v3" / f).unlink()
                self.load()
                self.assertEqual(self.calls, [("v2", False)])
                self.assertIn("not complete", self.logs)

    def test_a_cut_off_tokens_file_means_v2(self):
        (self.dir / "v3" / "tokens.txt").write_text("a 0\nb", encoding="utf-8")
        self.load()                      # sherpa-onnx would end the whole process on it
        self.assertEqual(self.calls, [("v2", False)])

    def test_hotwords_that_fail_leave_v3_plain(self):
        self.fail = lambda kw: "bpe_vocab" in kw
        lis = self.load()
        self.assertEqual(self.calls, [("v3", True), ("v3", False)])
        self.assertIsNone(lis._pieces)

    def test_a_v3_that_does_not_load_leaves_v2(self):
        self.fail = lambda kw: "v3" in kw["encoder"]
        self.load()
        self.assertEqual(self.calls[-1], ("v2", False))
        self.assertIn("didn't load", self.logs)

    def test_nothing_there_says_so(self):
        for name in ("v3", "v2"):
            (self.dir / name / "tokens.txt").unlink()
        with self.assertRaises(FileNotFoundError):
            self.load()


class Hearing(unittest.TestCase):
    def listener(self, *texts, pieces=None, hot=""):
        lis = listener.Listener.__new__(listener.Listener)
        lis._pieces, lis._hot = pieces, hot
        self.heard, texts = [], iter(texts)

        def create_stream(**kw):
            st = SimpleNamespace(result=SimpleNamespace(text=""))
            st.accept_waveform = lambda rate, a: self.heard.append((len(a), kw))
            return st

        def decode_stream(st):
            st.result.text = next(texts)
        lis.final = SimpleNamespace(create_stream=create_stream, decode_stream=decode_stream)
        return lis

    def test_the_names_go_with_the_clip(self):
        lis = self.listener("open spotify", pieces=LETTERS, hot="Spotify :1.5")
        self.assertEqual(lis._hear_final(np.ones(1600, np.float32)), "open spotify")
        self.assertEqual(self.heard, [(1600, {"hotwords": "Spotify :1.5"})])

    def test_nothing_heard_is_tried_once_more_with_silence_in_front(self):
        lis = self.listener("", "open spotify", pieces=LETTERS, hot="Spotify :1.5")
        self.assertEqual(lis._hear_final(np.ones(1600, np.float32)), "open spotify")
        self.assertEqual([n for n, _ in self.heard], [1600, 1600 + 4800])

    def test_without_hotwords_it_is_as_before(self):
        lis = self.listener("")
        self.assertEqual(lis._hear_final(np.ones(1600, np.float32)), "")
        self.assertEqual(self.heard, [(1600, {})])

    def test_another_script_is_no_hearing(self):
        self.assertEqual(self.listener("\u041f\u0440\u0438\u0432\u0435\u0442")._hear_final(
            np.ones(1600, np.float32)), "")
        self.assertEqual(self.listener("Caf\u00e9 \u2019s")._hear_final(
            np.ones(1600, np.float32)), "Caf\u00e9 \u2019s")


class OnTheWay(unittest.TestCase):
    """The names go with each command; a change in them is picked up after one."""

    def refresh(self, lis, names):
        lis._refresh_hotwords(SimpleNamespace(memory=SimpleNamespace(
            known_names=lambda: list(names))))

    def test_worked_out_once_until_the_names_change(self):
        lis = make_listener()
        lis._pieces = LETTERS
        names = ["Blue Lantern"]
        with mock.patch.object(listener, "hotwords", wraps=vocab.hotwords) as made:
            self.refresh(lis, names)
            self.refresh(lis, names)
            self.assertEqual(made.call_count, 1)
            self.assertIn("Blue Lantern :", lis._hot)
            names.append("Red Kettle")
            self.refresh(lis, names)
        self.assertEqual(made.call_count, 2)
        self.assertIn("Red Kettle :", lis._hot)


class OnDemandModel(unittest.TestCase):
    def test_loaded_at_first_use_and_let_go_unless_held(self):
        loads = []
        m = speechmodels.OnDemand("m", lambda: loads.append(1) or SimpleNamespace(f=lambda: "ok"), 0.05)
        self.assertEqual((m.loaded, loads), (False, []))
        self.assertEqual((m.f(), m.f(), loads), ("ok", "ok", [1]))
        time.sleep(0.3)
        self.assertFalse(m.loaded)
        m.hold(True)                                # control mode on
        time.sleep(0.3)
        self.assertEqual((m.loaded, loads), (True, [1, 1]))
        m.hold(False)
        time.sleep(0.3)
        self.assertFalse(m.loaded)


if __name__ == "__main__":
    unittest.main()
