"""Control mode asks only for the riskiest steps, and "allowed" is caught (owner, messages 367, 368 and 378, 23 Dec 2026)."""
import unittest

from jarvis import control_allow as al, control_tier as tier
from jarvis.control_parts import Said, Step
from test_control_allow import waiting


def few(case) -> None:
    tier.set_from({"asks": "few"})
    case.addCleanup(tier.set_from, {})


class Rule(unittest.TestCase):
    pass


    def test_the_word_however_it_is_caught(self):
        for t in ("allowed", "allowed allowed", "Allowed, allowed.", "allow", "Aloud.", "a loud", "a lot", "yes allow it", "allot",
                  "allow allowed", "ok allowed do it", "\u0905\u0932\u093e\u0909\u0921"):
            self.assertTrue(tier.quick(t), t)
        self.assertEqual(tier.quick("allowed, aloud"), 2)
        self.assertTrue(tier.quick("hello", "allowed"))                  # one hearing is enough
        for t in ("not allowed", "don't allow", "no", "", "hello", "cloud", "halloween", "is smoking allowed here", "a lot of tabs", "allowed, open paint",
                  "wait, allowed", "terminate"):
            self.assertFalse(tier.quick(t), t)
        self.assertFalse(tier.quick("allowed", "not allowed"))

    def test_an_older_parts_question(self):
        few(self)
        self.assertTrue(tier.old_goes("mixed", "Extract the zip into this folder?", "extract the zip here"))
        self.assertTrue(tier.old_goes("settings", "Turn on subtitles?", "switch on subtitles"))
        for box, text in (("Full Name Required question", "Asha Rao"), ("Email ID Required question", "someone@example.com"),
                          ("WhatsApp / Phone Number Requir", "98200 00000")):       # his form, 23 Dec 19:11: one question a box
            self.assertTrue(tier.old_goes("mixed", f'Type "{text}" into "{box}" in docs.google.com?', "fill it"), box)
        for kind, q in (("mixed", "Install the setup?"), ("chat", 'Send "hi" to Asha?'), ("new", "Do it?")):
            self.assertTrue(tier.old_goes(kind, q, "do it"), q)
        for q in ("Buy the ticket?", "Delete the file?", "Close Word without saving?", "Restart the PC?", "Forget your saved Zomato password?"):
            self.assertFalse(tier.old_goes("mixed", q, "do it"), q)

class Answer(unittest.TestCase):
    pass


    def got(self, step, text, alt=""):
        p = al.Permit(lambda: 100.0)
        p.put(waiting(step), "tell him")
        return p.answer(Said(text, alt=alt, at=101.0))[0]

    def test_one_catch_is_enough(self):
        few(self)
        step = Step("B", "Open setup.exe", must=True)
        for text, alt in (("allowed", "hello"), ("a lot", "allowed"), ("the loud", "allow"), ("allow", "")):
            self.assertEqual(self.got(step, text, alt), "yes", (text, alt))
        self.assertEqual(self.got(step, "allowed", "not allowed"), "no")

    def test_money_still_wants_the_line_and_his_voice(self):
        few(self)
        self.assertNotEqual(self.got(Step("B", "Pay Rs 900 to Ramesh", money=True), "allowed allowed", "allowed allowed"), "yes")
        self.assertNotEqual(self.got(Step("B", "Delete for good: a.txt", for_good=True), "allowed", "allowed"), "yes")


if __name__ == "__main__":
    unittest.main()
