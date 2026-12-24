"""Password lines of tests/control_sentences.json (made-up values only): every "secret" line
is taken out by jarvis.passwords and its value never comes out; no "harmless" line is."""
import json
import os
import unittest

from jarvis import passwords as P

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "control_sentences.json"),
          encoding="utf-8") as f:
    SENTENCES = json.load(f)


def setUpModule():
    P.CONTROL_ON = True


def tearDownModule():
    P.CONTROL_ON = False


class SentencesPw(unittest.TestCase):
    def test_every_secret_line_is_masked(self):
        bad = []
        for item in SENTENCES["secret"]:
            said, secret = item["say"], item["secret"]
            text, meta = P.guard(said, {"alt": said, "hindi": said})
            shown = f"{text} {meta}".lower()
            if not (P.spoken(said) and P.private(said)) or secret.lower() in shown:
                bad.append(said)
        self.assertEqual(bad, [])

    def test_no_harmless_line_is_a_secret(self):
        bad = []
        for said in SENTENCES["harmless"]:
            meta = {"alt": said}
            if P.spoken(said) or P.private(said) or P.guard(said, meta) != (said, meta):
                bad.append(said)
        self.assertEqual(bad, [])


with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "control_sentences2.json"),
          encoding="utf-8") as f:
    MORE = json.load(f)

# harmless2 lines that are still taken for secrets (a wish list: must only get shorter).
STILL_WRONG = {"the mountain pass is beautiful", "mere pass time nahi hai", "mere pass paisa hai",
               "mere pass aao", "play the pass is closed", "pin one tab",
               "pin two chats", "pin 3 messages in WhatsApp", "the security key is plugged in",
               "play Password by Fitz", "search strong password ideas",
               "the API key is required", "turn off password saving in Brave"}


class SentencesPw2(unittest.TestCase):
    def test_secret2_lines_are_masked(self):
        for item in MORE["secret2"]:
            said = item["say"]
            text, meta = P.guard(said, {"alt": said, "hindi": said})
            self.assertTrue(P.spoken(said) and P.private(said), said)
            self.assertNotIn(item["secret"].lower(), f"{text} {meta}".lower(), said)

    def test_harmless2_lines_only_the_known_ones_fail(self):
        bad = set()
        for said in MORE["harmless2"]:
            meta = {"alt": said}
            if P.spoken(said) or P.private(said) or P.guard(said, meta) != (said, meta):
                bad.add(said)
        self.assertEqual(bad - STILL_WRONG, set())


OFF_OK = ["the mountain pass is beautiful", "my pass is good2go", "search past world cup winners",
          "remind me the train pass is expiring", "pin one tab", "play Password by Fitz",
          "my pin is not working", "my password is wrong", "the pin is on the map",
          "open the downloads folder", "play some music", "what is my password manager",
          "my bus pass is in my bag", "mera pass time nahi hai", "pin two chats",
          "turn off password saving in Brave", "the API key is required",
          "search strong password ideas", "how do I reset my password", "call my mother",
          "set an alarm at five", "my phone is on the table", "the security key is plugged in",
          "play the pass is closed", "what is the otp for this order"]


class ModeOff(unittest.TestCase):
    """With control mode off only the narrow rule of main holds."""

    def setUp(self):
        P.CONTROL_ON = False
        self.addCleanup(setattr, P, "CONTROL_ON", True)

    def test_the_narrow_rule_refuses(self):
        for said in ("my netflix password is x", "my password is hunter2", "my pin is 4821",
                     "my cvv is 123", "mera password is abc"):
            text, meta = P.guard(said, {"alt": said})
            self.assertTrue(P.spoken(said), said)
            self.assertEqual(text, P.SPOKEN_WORDS, said)

    def test_ordinary_phrases_are_not_refused(self):
        bad = [s for s in OFF_OK if P.spoken(s) or P.guard(s, {"alt": s}) != (s, {"alt": s})]
        self.assertEqual(bad, [])

    def test_the_full_rules_need_the_mode(self):
        self.assertFalse(P.spoken("my otp is 4821"))
        P.CONTROL_ON = True
        self.assertTrue(P.spoken("my otp is 4821"))


if __name__ == "__main__":
    unittest.main()
