"""Hindi / Punjabi names (design note: "Sidhe Maut" was heard as "and see them
out" / "See they want"). Whisper's Hindi pass keeps their sound; the AI gets all hearings."""
import unittest
from unittest import mock

from jarvis import brain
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


class HindiHearingTest(unittest.TestCase):
    def brain(self):
        b = brain.Brain.__new__(brain.Brain)
        seen = {}

        def ask(prompt, text, **kw):
            seen.update(prompt=prompt, **kw)
            return "ignore", {}
        b._ask_model = ask
        return b, seen

    def test_all_hearings_side_by_side(self):
        b, seen = self.brain()
        b.decide("Play and see them out on Spotify.", None,
                 alt="Play C them out on Spotify.", hindi="प्ले सीधे मौत ऑन स्पॉटिफाई")
        p = seen["prompt"]
        self.assertIn('1. English: "Play and see them out on Spotify."', p)
        self.assertIn('2. English, second recogniser: "Play C them out on Spotify."', p)
        self.assertIn("सीधे मौत", p)
        self.assertIn('"ple sidhe maut on', p)
        # The after-checks see the Hindi words in Roman letters.
        self.assertIn("sidhe maut", seen["alt"])

    def test_no_hindi_hearing_keeps_the_old_prompt(self):
        b, seen = self.brain()
        b.decide("Play Netflix", None, alt="Play Netflix.")
        self.assertIn("Request: Play Netflix", seen["prompt"])
        self.assertNotIn("Hindi", seen["prompt"])

    def test_a_title_from_the_hindi_hearing_counts_as_said(self):
        ctx = ('Right now: Paused: Spotify (Don Toliver - You).\nEarlier the user said: '
               '"Play and see them out on Spotify.". You asked: "Which song or artist should '
               'I play on Spotify?". The request below is their answer; combine both and act.')
        out = brain.sanity_check("See they want.", "spotify_play",
                                 {"query": "Sidhe Maut", "kind": "track"}, ctx,
                                 alt="See them what? sidhe maut", answering=True)
        self.assertEqual(out, ("spotify_play", {"query": "Sidhe Maut", "kind": "track"}))
        # Without the Hindi hearing, the same answer names nothing that was said.
        self.assertEqual(brain.sanity_check("See they want.", "spotify_play",
                                            {"query": "Sidhe Maut"}, ctx,
                                            alt="See them what?", answering=True)[0], "ignore")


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
