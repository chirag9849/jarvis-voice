"""jarvis.askgate: words that carry no request are ignored before the model. Made-up
words only; no model, no files."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jarvis import askgate  # noqa: E402


def drop(a, b=None, hi=None, **kw):
    return askgate.check(a, b, hi, **kw)[0]


class CheckTest(unittest.TestCase):
    def test_talk_and_false_wakes_are_dropped(self):
        for a, b in [("Yeah.", None), ("Yeah.", "Bye."), ("Okay.", "Thank you."),
                     ("Otherwise", None), ("Buzz!", "Boys"), ("It's also fun.", None),
                     ("Mm-hmm.", "Yeah."), ("- Lovely.", "Yeah."), ("That's right.", "That's right."),
                     ("I'm not sure.", None), ("Oops.", "Good luck.")]:
            self.assertTrue(drop(a, b), (a, b))

    def test_anything_that_could_be_a_request_goes_to_the_model(self):
        cases = [
            ("Play.", "Later."),                      # one hearing has the command word
            ("Late.", "Play"),
            ("See you next time!", "Netflix."),       # a thing Jarvis knows by name
            ("Open second rain.", None), ("Shift my clot to third monitor", None),
            ("What time is it?", None), ("How much did I spend?", None),
            ("I want some music", None), ("Could you help", None),
            ("Kesariya chalao", None), ("gaana bajao", None),
            ("Forty", "40"),                          # a number (a volume, an answer)
            ("OpenSpotify", None), ("Pausing", None),
            ("Popcorn.", None), ("Jarvis?", None),
            ("Review my day.", "Review my day."),
            ("Allowed, allowed.", "Aloud aloud"),
        ]
        for a, b in cases:
            self.assertFalse(drop(a, b), (a, b))

    def test_a_hard_tier_request_is_never_dropped(self):
        # The normal path refuses these in red; the gate must not ignore them silently.
        for a, b in [("pay the electricity bill", None), ("buy it", None),
                     ("format the c drive", None), ("post this on twitter", None),
                     ("Okay.", "pay the bill")]:
            ok, why = askgate.check(a, b)
            self.assertFalse(ok, (a, b))
            self.assertIn("hard-tier", why)

    def test_an_answer_to_jarvis_is_never_dropped(self):
        self.assertFalse(drop("Yeah.", "Yeah.", pending=True))
        self.assertFalse(drop("Kesariya", None, pending=True))

    def test_long_talk_is_left_to_the_model(self):
        long = "well I was thinking about the thing from before and honestly not sure"
        self.assertFalse(drop(long))
        self.assertTrue(askgate.check(long, cfg={"max_words": 30})[0])

    def test_the_hindi_hearing_is_one_more_hearing(self):
        # English talk written in Hindi letters by the Hindi pass: still nothing asks.
        self.assertTrue(drop("Yeah.", "Yeah", "या"))
        # A Hindi command keeps its verb in the Hindi hearing ("gaana chalao").
        self.assertFalse(drop("Ghana Charlo", None, "गाना चलाओ"))
        # Hindi letters in a main hearing: can't judge, the model decides.
        self.assertFalse(drop("क्या हुआ", None))

    def test_names_he_uses_can_be_added(self):
        self.assertTrue(drop("Zorvak", None))
        askgate.learn_names(["Zorvak playlist"])
        try:
            self.assertFalse(drop("Zorvak", None))
        finally:
            askgate._NAMES.clear()

    def test_no_words(self):
        self.assertFalse(drop("", None))
        self.assertFalse(drop(None, None))


class LiveGateTest(unittest.TestCase):
    def tearDown(self):
        askgate.disable()

    def test_off_by_default(self):
        self.assertFalse(askgate.DEFAULTS["enabled"])
        askgate.enable({})
        self.assertFalse(askgate.nothing_asks("Yeah.", "Bye."))
        self.assertEqual(askgate.LAST["why"], "off")

    def test_on(self):
        askgate.enable({"enabled": True})
        self.assertTrue(askgate.nothing_asks("Yeah.", "Bye."))
        self.assertTrue(askgate.LAST["drop"])
        self.assertFalse(askgate.nothing_asks("Play Netflix.", "Play Netflix."))
        self.assertFalse(askgate.nothing_asks("Yeah.", "Bye.", pending=True))

    def test_shadow_only_reports(self):
        askgate.enable({"shadow": True})
        self.assertFalse(askgate.nothing_asks("Yeah.", "Bye."))
        self.assertTrue(askgate.LAST["drop"])
        self.assertTrue(askgate.LAST["shadow"])


if __name__ == "__main__":
    unittest.main()
