"""jarvis.wakecheck: when the paid wake check is asked. Pure functions; the fixtures are
real hearings from his data (data/voice_log, data/jarvis.log*, 18-20 Nov 2026), heard by
local Whisper (large-v3) on the wake clip."""
import unittest

import numpy as np

from jarvis import wakecheck as W

# Real wakes that only Scribe confirmed: what Whisper heard. Every one must be "maybe"
# (Scribe asked), except the two the policy gives up (11 and 6 words of other talk).
REAL_SCRIBE_ONLY = [
    "Hey, John.", "Hey, Jared West.", "Anytime, miss.", "Hey, Janice.", "Hey, Jen.",
    "Hey, guys.", "with that.", "Thank you.", "Hey, Jackness!", "Hey, John. This",
    "Hey guys, it's", "how you... Hey, Dargis.", "Hey, Douglas.", "There's our business.",
    "Age R this", "Hey, Travis.", "Anytime, Miss.", "- Cheers.", "Hey, channelers.", "-",
    "Hey, Javavis.", "Hey, Jonathan.", "He's a", "Hey, Jack.", "nervous", "Can you tell me",
    "Hey, time listeners.", "Yeah.", "Hey, journalists!", "Hey, David.", "- Hey, John.",
    "Hey John, where's", "Hey John,", "Yes, I am.", "But he, he just,", "Hey, Jared.",
    "Thank you, Diego.", "my dad and", "Hey, journalists.", "Hey Dervis!", "Hey, Chalice.",
    "out of this.", "Hands down, Grace.", "Hey, Darvish!", "I miss", "- Heaven.",
    "All right.", "You're screwed.", "I've ever seen.", "Good evening", "Hey, John, this",
    "Hey, Juggies!", "It's our list.", "",
]
REAL_GIVEN_UP = ["I don't know what you're talking about. Here's our best",
                 "- It sounds like you're changing."]
# Real wakes Whisper confirmed itself ("Jarvis" heard): yes, no paid call.
REAL_WHISPER_YES = ["Hey Jarvis!", "Hey, Jarvis.", "Hey, Javis.", "Hey Jarvis",
                    "like hey Jarvis", "Hey Jarvis,"]
# False wakes (dropped: Scribe heard no "Hey Jarvis"): Whisper's hearing -> "no" skips
# the paid call.
FALSE_NO = [
    "It's another box. I don't know anymore.", "But then I'm watching it.",
    "was more like strictly his arm is not going", "We don't know what we're doing with that.",
    "I think we're going to have a good time.", "So, here you are, Leo.",
    "Look, don't look down.", "They won't have to do this.", "I don't want to say much.",
    "I think maybe I would have in the store.", "We'll call it a day.",
    "You know what I'm saying?", "What is the name of the resume?",
    "You won't make it to the final. No.", "I mean, I don't know.",
    "PC or DLSS, blah, blah, blah, blah, blah.", "I don't know if you can hear me.",
    "You know what I mean?",
]
# False wakes the policy still pays for (short Whisper hallucinations over music look
# like his real wakes over music: "Thank you.", "Yeah.").
FALSE_MAYBE = ["Thank you.", "Yeah.", "you", "Okay.", "-", "Yes.", "Amen.", "Hello.",
               "Bye.", "I don't know.", "Oh, my God."]


class Verdict(unittest.TestCase):
    def test_real_scribe_only_wakes_ask_scribe(self):
        for t in REAL_SCRIBE_ONLY:
            with self.subTest(t=t):
                self.assertEqual(W.whisper_verdict(t), "maybe")

    def test_the_two_given_up(self):
        for t in REAL_GIVEN_UP:
            with self.subTest(t=t):
                self.assertEqual(W.whisper_verdict(t), "no")

    def test_whisper_yes(self):
        for t in REAL_WHISPER_YES:
            with self.subTest(t=t):
                self.assertEqual(W.whisper_verdict(t), "yes")

    def test_false_no(self):
        for t in FALSE_NO:
            with self.subTest(t=t):
                self.assertEqual(W.whisper_verdict(t), "no")

    def test_false_maybe(self):
        for t in FALSE_MAYBE:
            with self.subTest(t=t):
                self.assertEqual(W.whisper_verdict(t), "maybe")

    def test_their_example(self):
        self.assertEqual(W.whisper_verdict("There's our business."), "maybe")

    def test_soft_wake_hey_is_yes(self):
        # A soft wake (the stock model fired): Whisper's "Hey ..." already counts.
        self.assertEqual(W.whisper_verdict("Hey, Travis.", loose=True), "yes")
        self.assertEqual(W.whisper_verdict("Hey, Travis."), "maybe")

    def test_jarvis_like_word_in_a_long_hearing(self):
        self.assertEqual(W.whisper_verdict("so I told him that Darvis would come over"),
                         "maybe")
        self.assertTrue(W.sounds_like_jarvis("darvish"))
        self.assertFalse(W.sounds_like_jarvis("is"))
        self.assertFalse(W.sounds_like_jarvis("watching"))

    def test_hindi_letters_romanised(self):
        self.assertEqual(W.whisper_verdict("हे जार्विस"), "yes")

    def test_none_and_blank(self):
        self.assertEqual(W.whisper_verdict(None), "maybe")
        self.assertEqual(W.whisper_verdict("  ...  "), "maybe")


class Needed(unittest.TestCase):
    def test_whisper_missing_asks_scribe(self):
        # A game has the GPU (Whisper off), an error or a timeout: Scribe decides.
        self.assertTrue(W.scribe_needed(None, False))
        self.assertTrue(W.scribe_needed("I think we're going to have a good time.", False))
        self.assertTrue(W.scribe_needed(None, True))

    def test_by_verdict(self):
        self.assertFalse(W.scribe_needed("Hey Jarvis!", True))
        self.assertTrue(W.scribe_needed("There's our business.", True))
        self.assertFalse(W.scribe_needed("I think we're going to have a good time.", True))

    def test_soft_meta(self):
        self.assertFalse(W.scribe_needed("Hey, John.", True, {"soft": True}))
        self.assertTrue(W.scribe_needed("Hey, John.", True, {"soft": False}))
        self.assertTrue(W.scribe_needed("Hey, John.", True, None))


class Trim(unittest.TestCase):
    def test_default_sends_the_whole_clip(self):
        # Measured: trimming lost real wakes, so the default keeps all of it.
        a = np.arange(26880, dtype=np.float32)          # 1.68 s at 16 kHz
        self.assertIsNone(W.TAIL_S)
        self.assertEqual(len(W.trim_for_scribe(a, 16000)), len(a))

    def test_keeps_the_end(self):
        a = np.arange(26880, dtype=np.float32)
        t = W.trim_for_scribe(a, 16000, 1.1)
        self.assertEqual(len(t), 17600)
        self.assertEqual(t[-1], a[-1])
        self.assertEqual(t[0], a[-len(t)])

    def test_short_clip_whole(self):
        a = np.ones(8000, np.float32)
        self.assertEqual(len(W.trim_for_scribe(a, 16000)), 8000)

    def test_other_rate_and_dtype(self):
        a = np.zeros(48000, np.int16)
        t = W.trim_for_scribe(a, 48000, 0.5)
        self.assertEqual(len(t), 24000)
        self.assertEqual(t.dtype, np.float32)


class Keyterms(unittest.TestCase):
    def test_keyterms_list(self):
        # Measured: without "Jarvis" as a keyterm Scribe confirmed 13/81, with it 75/81.
        self.assertEqual(W.scribe_keyterms(), ["Jarvis"])
        W.scribe_keyterms().append("x")                 # a copy each time
        self.assertEqual(W.scribe_keyterms(), ["Jarvis"])


if __name__ == "__main__":
    unittest.main()
