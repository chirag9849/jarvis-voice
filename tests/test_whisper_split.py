"""The Hindi pass goes to its own (turbo) server with a short timeout (2026-11-18: large-v3
in Hindi mode took 5.6 s on an English command, and the command waited 3.3 s)."""
import unittest
from unittest import mock

import numpy as np

from jarvis import whisper


class SplitTest(unittest.TestCase):
    def make(self, hindi_url="http://127.0.0.1:8767"):
        w = whisper.Whisper({"port": 8766, "exe": "x", "model": "x", "timeout": 3.0,
                             "hindi_timeout": 1.5})
        w.hindi_url = hindi_url
        return w

    def test_english_and_hindi_go_to_their_own_servers(self):
        w = self.make()
        calls = []
        with mock.patch.object(whisper.Whisper, "_post",
                               side_effect=lambda url, a, lang, t: calls.append((url, lang, t))
                               or "ok"):
            w.transcribe(np.zeros(1600, np.float32))
            w.transcribe(np.zeros(1600, np.float32), language="hi")
        self.assertEqual(calls, [("http://127.0.0.1:8766", None, 3.0),
                                 ("http://127.0.0.1:8767", "hi", 1.5)])

    def test_without_the_hindi_server_the_main_one_does_it_quickly(self):
        w = self.make(hindi_url=None)
        calls = []
        with mock.patch.object(whisper.Whisper, "_post",
                               side_effect=lambda url, a, lang, t: calls.append((url, lang, t))
                               or "ok"):
            w.transcribe(np.zeros(1600, np.float32), language="hi")
        self.assertEqual(calls, [("http://127.0.0.1:8766", "hi", 1.5)])


if __name__ == "__main__":
    unittest.main()
