"""Control mode asks only for the riskiest steps, and "allowed" is caught (owner, messages 367, 368 and 378, 23 Dec 2026)."""
import time
import unittest

import tests  # noqa: F401  (Windows stubs)
from jarvis import control_allow as al, control_mode as cm, control_tier as tier
from jarvis.control_parts import Said, Step
from test_control_allow import SendBase, waiting
from test_control_unforeseen import PRESS, Steps
from test_control_world import Base as WorldBase, YT


def few(case) -> None:
    tier.set_from({"asks": "few"})
    case.addCleanup(tier.set_from, {})


class Rule(unittest.TestCase):
    def test_off_unless_asked_for(self):
        self.assertEqual(cm.DEFAULTS["asks"], "careful")
        tier.set_from(cm.DEFAULTS)
        self.assertFalse(tier.few())
        self.assertFalse(tier.goes("unknown", False, False))

    def test_which_steps_go(self):
        few(self)
        for kind in ("unknown", "unnamed", "terms", "type", "choose", "key", "rename", "download", "submit",
                     "account", "run", "send", "post", "delete", "call", "new one"):       # message 378; "delete": to the Bin
            self.assertTrue(tier.goes(kind, False, False, "opens"), kind)
            for leads in ("buys", "deletes", "access") if kind in ("unknown", "unnamed") else ():
                self.assertFalse(tier.goes(kind, False, False, leads), (kind, leads))
            self.assertFalse(tier.goes(kind, False, True), kind)
            self.assertFalse(tier.goes(kind, True, False), kind)
        for kind in ("pay", "security", "access", "unsaved", "loses"):
            self.assertFalse(tier.goes(kind, False, False, "opens"), kind)
        self.assertTrue(tier.goes("unknown", True, False, "shows"))      # any button of a shop's page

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

    def test_claude_is_told_that_a_call_is_the_deed(self):
        from jarvis import control_brain as cb
        self.assertRegex(cb.SYSTEM, cb._HARD)
        self.assertIn("your call is the deed", cb._HARD.sub(lambda m: cb.FEW, cb.SYSTEM))

    def test_what_waits_all_the_same(self):
        few(self)
        self.assertTrue(tier.passes(Step("B", "Open setup.exe")))
        for step in (None, Step("C", "Type the code"), Step("B", "Pay Rs 900", money=True), Step("B", "Empty the bin", for_good=True),
                     Step("B", "Turn the PC off", must=True)):
            self.assertFalse(tier.passes(step), step)
        tier.set_from({})
        self.assertFalse(tier.passes(Step("B", "Open setup.exe", easy="do")))


class Answer(unittest.TestCase):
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


class Heard(SendBase):
    """The real session, microphone and queue: what became of his "allowed"."""
    settings = {"asks": "few"}

    def setUp(self):
        super().setUp()
        self.addCleanup(tier.set_from, {})

    def ask(self):
        self.begin(must=True)
        self.tell("message asha hi", [("send", {})])
        self.assertTrue(self.talk.permit.waits)
        time.sleep(0.05)

    def test_the_box_asks_for_it_twice(self):
        self.ask()
        self.assertIn('Say "allowed, allowed"', self.box.of("question")[-1][1])

    def test_a_short_one_that_only_this_pc_caught(self):
        for live, final in (("allowed", ""), ("", "Aloud."), ("a loud", "hello")):
            with self.subTest(live=live, final=final):
                self.ask() if not self.part.sent else self.tell("message asha hi", [("send", {})])
                n = len(self.part.sent)
                time.sleep(0.05)
                self.say("allowed", live=live, final=final, cloud="")
                self.until(lambda: len(self.part.sent) == n + 1, "the message")
                self.idle()

    def test_over_a_video(self):
        self.ask()
        self.pc.is_playing = True
        self.say("allowed")                      # once, over sound: it may be the video's
        self.idle()
        self.assertEqual((self.part.sent, self.talk.permit.waits), ([], True))
        self.say("allowed allowed")
        self.until(lambda: self.part.sent == ["Asha"], "the message")

    def test_other_words_are_no_yes(self):
        self.ask()
        self.pc.is_playing = True
        for t in ("not allowed", "a video talks about what is allowed"):
            self.say(t)
            self.idle()
        self.assertEqual(self.part.sent, [])


class Presses(Steps):
    def setUp(self):
        super().setUp()
        few(self)

    def test_a_button_nobody_knows_goes(self):
        did, out = self.go("get me past this", PRESS, label="Zorp gate")
        self.assertEqual(did, [("press", "Zorp gate")], out.text)

    def test_a_kind_it_says_is_risky_still_asks(self):
        for leads in ("buys", "deletes", "access"):
            did, out = self.go("get me past this", [("click", {"id": "e1", "leads_to": leads})], label="Zorp gate")
            self.assertEqual((did, out.kind), ([], "confirm"), leads)

    def test_paying_still_asks(self):
        did, out = self.go("sort this out", PRESS, label="Pay Rs 900")
        self.assertEqual((did, out.kind), ([], "confirm"))

    def test_a_password_change_still_asks(self):
        did, out = self.go("sort this out", PRESS, label="Reset password")
        self.assertEqual((did, out.kind), ([], "confirm"))


for _n in [n for n in dir(Steps) if n.startswith("test_") and n not in vars(Presses)]:
    setattr(Presses, _n, None)                   # those are about the careful way


class Closing(WorldBase):
    def setUp(self):
        super().setUp()
        few(self)

    def test_tabs_go_at_once(self):
        self.make(YT)
        got = self.do("close", {"ids": ["t1", "t2", "t4"]}, "close the tabs that you just opened")
        self.assertEqual(got.ask, "")
        self.assertTrue(got.ok, got.text)

    def test_a_whole_browser_only_by_its_name(self):
        self.make(YT)
        self.do("close", {"ids": ["w1"]}, "close this tab")
        self.assertIn("w1", self.ids())
        self.assertIn("with all 3 tabs", self.do("close", {"ids": ["w1"]}, "tidy up").ask)
        self.assertEqual(self.do("close", {"ids": ["w1"]}, "close brave").ask, "")


if __name__ == "__main__":
    unittest.main()
