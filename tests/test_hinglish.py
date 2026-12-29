"""Hindi / Punjabi names (design note: "Sidhe Maut" was heard as "and see them
out" / "See they want"). Whisper's Hindi pass keeps their sound; the AI gets all hearings."""
import unittest
from unittest import mock

from jarvis.hinglish import has_hindi, romanize


class RomanizeTest(unittest.TestCase):
    def test_everyday_spelling(self):
        for hi, want in (("केसरिया", "kesariya"), ("सीधे मौत", "sidhe maut"),
                         ("तुम ही हो", "tum hi ho"), ("गाना चलाओ", "gana chalao"),
                         ("दिल", "dil")):
            self.assertEqual(romanize(hi), want)

    def test_other_text_is_left_alone(self):
        self.assertEqual(romanize("Play प्ले 42"), "Play ple 42")
        self.assertTrue(has_hindi("Play सीधे"))
        self.assertFalse(has_hindi("Play Netflix"))


class WhisperHindiPassTest(unittest.TestCase):
    def test_language_is_sent_only_when_asked(self):
        import numpy as np

        from jarvis import whisper
        w = whisper.Whisper({"port": 1})
        with mock.patch.object(whisper.requests, "post") as post:
            post.return_value.json.return_value = {"text": " सीधे मौत "}
            self.assertEqual(w.transcribe(np.zeros(1600, np.float32), language="hi"), "सीधे मौत")
            self.assertEqual(post.call_args.kwargs["data"]["language"], "hi")
            w.transcribe(np.zeros(1600, np.float32))
            self.assertNotIn("language", post.call_args.kwargs["data"])


if __name__ == "__main__":
    unittest.main()
