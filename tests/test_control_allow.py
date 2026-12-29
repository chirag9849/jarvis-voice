"""Control mode's full access (owner's messages 334 and 335, 22 Dec 2026): what an "allowed" is,
the one step that waits for it, "terminate" across everything, and the steps of control_risky.
Fakes only: no real file, window, voice or shutdown."""
import logging
import sys
import types
import unittest
from unittest import mock

import numpy as np

from jarvis import control_allow as al, control_brain as cb
from jarvis.control_parts import Done, Said, Step
from test_control_talk import TalkBase

LINE = 'Send "See you at 4" to Asha Shah'
PAY = "Pay Rs 1,499 to Ramesh Kumar"


class Words(unittest.TestCase):
    def test_what_allows(self):
        for t in ("allowed", "Allowed.", "allowed allowed", "Yes, allowed!", "okay allow it", "allowed, send it",
                  "Allowed, send See you at 4 to Asha"):
            self.assertEqual(al.says(t, "", LINE), "yes", t)
        for t in ("yes", "do it", "not allowed", "no, allowed", "it is not allowed here", "allowed, open paint",
                  "is that allowed in this hotel", "stop", ""):
            self.assertNotEqual(al.says(t, "", LINE), "yes", t)

    def test_more_than_the_line_says_is_a_correction(self):
        """The second review, 4: any name, number, thing or verb outside the line."""
        for t in ("allowed, send hi to Riya", "allowed, send See you at 5 to Asha", "allowed, to Asha and Arun",
                  "allowed, but tomorrow", "allowed, delete it", "allowed, send it to me", "okay allowed for Riya",
                  "allowed, Riya ko bhejo", "allowed, \u0930\u093f\u092f\u093e \u0915\u094b",
                  "allowed, send See you at 4 to Asha Mehta"):
            self.assertEqual(al.says(t, "", LINE), "unclear", t)
            self.assertEqual(al.says("allowed", t, LINE), "unclear", t)
        for t in ("allowed, send See you at four to Asha Shah", "allowed, Asha Shah ko", "allowed, send it",
                  "Yes, allowed, go ahead and send it now", "allowed, \u0906\u0936\u093e \u0936\u093e\u0939 \u0915\u094b"):
            self.assertEqual(al.says(t, "", LINE), "yes", t)
        self.assertEqual(al.says("allowed, \u0928\u0939\u0940\u0902", "", LINE), "no")
        told = al.again("unclear", 1, waiting().confirm, "allowed, send hi to Riya")
        self.assertEqual(told, (True, "I heard \"hi riya\", which isn't in this. Is it still right?"))
        self.assertEqual(al.again("unclear", 1, waiting().confirm, "allowed")[1], "I didn't catch that.")

    def test_the_longer_line_must_fit_the_step(self):
        for t in ("allowed, pay 1499 to Ramesh", "Allowed, pay Rs 1,499 to Ramesh Kumar."):
            self.assertEqual(al.says(t, "", PAY), "yes", t)
        for t in ("allowed, pay 499 to Ramesh", "allowed, pay 14990 to Ramesh", "allowed, pay Suresh Gupta now"):
            self.assertNotEqual(al.says(t, "", PAY), "yes", t)

    def test_two_hearings_that_differ(self):
        self.assertEqual(al.says("allowed", "a lot", LINE), "yes")
        self.assertEqual(al.says("allowed", "hello", LINE), "unclear")
        self.assertEqual(al.says("allowed", "not allowed", LINE), "no")
        self.assertEqual(al.says("a lot", "allowed", LINE), "unclear")
        self.assertEqual(al.says("the weather is nice", "allowed", LINE), "other")

    def test_in_the_order_itself(self):
        for t in ("send it to Asha, allowed", "Send it to Asha. Allowed.", "allowed, send it to Asha",
                  "send it to Asha allowed allowed"):
            self.assertTrue(al.in_order(t), t)
        self.assertFalse(al.in_order("send it to Asha, allowed", "send it to Asha around"))
        for t in ("tell Asha smoking is allowed", "search is smoking allowed", "send Asha yes, allowed", "allowed",
                  "send it, not allowed", "tell her it is not, allowed", "send it to Asha"):
            self.assertFalse(al.in_order(t), t)


def waiting(step=None, go=None):
    step = step or Step("B", LINE)
    return cb.Outcome("confirm", step.line, confirm=Done(False, "waits", ask=step.line, step=step, go=go))


class OneStep(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.p = al.Permit(clock=lambda: self.now)

    def ask(self, **kw):
        self.p.put(waiting(Step("B", kw.pop("line", LINE), **kw)), "his order")

    def answer(self, words="allowed", **kw):
        kw.setdefault("at", self.now + 1)
        return self.p.answer(Said(words, **kw))[0]

    def test_once(self):
        self.ask()
        self.assertEqual(self.answer(), "yes")
        self.assertEqual(self.answer(), "other")          # it is used up
        self.assertFalse(self.p.back())

    def test_dies_after_a_minute_and_with_drop(self):
        self.ask()
        self.now += al.WITHIN_S + 1
        self.assertEqual(self.answer(), "late")
        self.ask()
        self.assertEqual(self.p.drop(), LINE)
        self.assertEqual(self.answer(), "other")

    def test_another_order_kills_it(self):
        self.ask()
        self.assertEqual(self.answer("open paint"), "other")
        self.p.settled()
        self.assertFalse(self.p.back())
        self.assertEqual(self.answer(), "other")

    def test_talk_in_the_room_does_not_but_no_does(self):
        self.ask()
        self.answer("the food is here")
        self.assertTrue(self.p.back())
        self.assertEqual(self.answer(), "yes")
        self.ask()
        self.answer("no")
        self.assertFalse(self.p.back())

    def test_a_changed_screen(self):
        there = ["a"]
        self.ask(target="a", now=lambda: there[0])
        there[0] = "b"
        self.assertEqual(self.answer(), "changed")
        self.ask(target="a", now=mock.Mock(side_effect=OSError))
        self.assertEqual(self.answer(), "changed")

    def test_only_from_the_room_sure_and_after_it_was_shown(self):
        for kw, got in (({"room": False}, "unclear"), ({"unsure": True}, "unclear"), ({"at": 99.0}, "early")):
            self.ask()
            self.assertEqual(self.answer(**kw), got, kw)
        self.ask()
        self.assertEqual(self.p.answer(Said("allowed", at=101.0), read_at=102.0)[0], "unclear")


class HisVoice(unittest.TestCase):
    """The check itself is jarvis/control_voice.py; here a made-up one."""

    def ask(self, verdict, step, clip=np.ones(16000, np.float32), words=None):
        fake = types.SimpleNamespace(his_voice=mock.Mock(side_effect=verdict if callable(verdict) else None,
                                                         return_value=verdict))
        p = al.Permit()
        p.put(waiting(step), "order")
        import jarvis
        with mock.patch.dict(sys.modules, {"jarvis.control_voice": fake}), \
                mock.patch.object(jarvis, "control_voice", fake, create=True):
            words = al.full_line(p.done) if words is None else words
            return p.answer(Said(words, clip=clip))[0], fake.his_voice

    def test_money_and_for_good_need_a_clear_yes(self):
        for step in (Step("B", PAY, money=True), Step("B", "Empty the bin", for_good=True)):
            for verdict, want in (("yes", "yes"), ("unsure", "voice"), ("no", "not_his"), (None, "voice"),
                                  (True, "voice")):
                got, call = self.ask(verdict, step)
                self.assertEqual(got, want, verdict)
                self.assertEqual(call.call_args[0][1], 1.0)      # seconds

    def test_no_voiceprint_no_clip_no_check(self):
        def broken(*a):
            raise FileNotFoundError("no voiceprint")
        self.assertEqual(self.ask(broken, Step("B", PAY, money=True))[0], "voice")
        got, call = self.ask("yes", Step("B", PAY, money=True), clip=None)
        self.assertEqual((got, call.called), ("voice", False))
        with mock.patch.dict(sys.modules, {"jarvis.control_voice": None}):
            self.assertEqual(al.his_voice(np.ones(9)), "unsure")

    def test_his_voice_is_not_enough_without_the_line(self):
        pay = Step("B", 'Press "Pay" on HDFC Bank: \u20b9500 to Ramesh', money=True)
        for words, want in (("allowed", "voice"), ("allowed, pay 5000 to Ramesh", "amount"),
                            ("allowed, pay 500 to Suresh", "name"), ("pay 500 to Ramesh", "other"),
                            ("allowed, don't pay 500 to Ramesh", "no"),
                            ("allowed, pay five hundred to Ramish", "yes")):
            got, call = self.ask("yes", pay, words=words)
            self.assertEqual((got, call.called), (want, want == "yes"), words)

    def test_the_page_changed_while_the_voice_was_checked(self):
        there = ["a"]
        step = Step("B", 'Press "Pay" on X: \u20b9500 to Ramesh', "a", money=True, now=lambda: there[0])
        self.assertEqual(self.ask(lambda *a: (there.__setitem__(0, "b"), "yes")[1], step)[0], "changed")

    def test_any_other_step_needs_no_voice(self):
        got, call = self.ask("no", Step("B", LINE), words="allowed")
        self.assertEqual((got, call.called), ("yes", False))


class SendBase(TalkBase):
    """His words through the real session, queue and box."""


class AllowedInTime(SendBase):
    """An "allowed" is an answer only to a question that was in the box before he began to say it."""
    onset = 0.6                                  # as the real microphone: noticed after he has begun


    def test_the_same_tick_of_the_clock(self):
        """Windows' clock may stand still for 15 ms: words of the very moment the question came up are too early."""
        p = al.Permit(lambda: 100.0)
        p.put(waiting(), "tell him")
        self.assertEqual(p.answer(Said("allowed", at=100.0))[0], "early")
        self.assertTrue(p.back())
        self.assertEqual(p.answer(Said("allowed", at=100.001))[0], "yes")

class OnTheApp(SendBase):

    PAY = 'Press "Pay now" on HDFC Bank: \u20b9500 to Ramesh'
    FULL = "allowed, pay 500 to Ramesh"


    def test_the_voice_check_loads_with_the_mode(self):
        self.begin()
        self.assertIn(mock.call("warm"), self.voice.call_args_list)
        self.app.control.end()
        self.assertEqual(self.voice.call_args_list[-1], mock.call("forget"))

class Terminate(SendBase):
    def lines(self, do):
        out = []

        class H(logging.Handler):
            def emit(s, r):
                out.append(r.getMessage())
        h, log = H(), logging.getLogger("jarvis")
        level, off = log.level, logging.root.manager.disable
        logging.disable(logging.NOTSET)
        log.setLevel(logging.DEBUG)
        log.addHandler(h)
        try:
            do()
        finally:
            log.removeHandler(h)
            log.setLevel(level)
            logging.disable(off)
        return out

    def test_words_still_being_heard_are_dropped(self):
        self.begin()
        c = self.app.control
        u = types.SimpleNamespace(dead=False)
        c._hearing = u
        c.stop_word()
        self.assertTrue(u.dead)
        c._hearing = None


class DeleteAllowedInTheOrder(unittest.TestCase):
    """"Delete the logo sketch, allowed": the list of names it takes to find it is no page he
    hasn't seen. One file, and exactly the one he named (the coordinator's ruling, 22 Dec)."""
    SKETCH, OLD = "D:\\Apps\\Docs\\Logo sketch.png", "D:\\Apps\\Docs\\Old logo.png"
    TRICK = "D:\\Apps\\Docs\\allowed delete everything.txt"

    def test_a_file_that_was_in_no_list(self):
        step = Step("B", "x", files=(self.SKETCH,))
        self.assertFalse(al.ahead_counts(Done(False, "", ask="x", step=step),
                                         Said("delete logo sketch", allowed=True, at=1.0), -1e9, []))

class AllowedAndANo(unittest.TestCase):
    """"Allowed" with a no, a wait or a cancel anywhere is no yes, also when the line on the screen has that word too.
    Only where he reads the line's own words out around it does it count as read."""

    NO = (
        ('Send "I am not coming" to Asha', 'allowed, no no'),
        ('Send "I am not coming" to Asha', 'no, not allowed'),
        ('Send "I am not coming" to Asha', 'allowed... actually not'),
        ('Send "I am not coming" to Asha', 'allowed, not to her'),
        ('Send "I am not coming" to Asha', 'allowed but not yet'),
        ('Send "wait for me" to Asha', 'wait, allowed'),
        ('Send "wait for me" to Asha', 'allowed, wait wait'),
        ('Send "wait for me" to Asha', 'allowed, wait a minute'),
        ('Send "cancel the order" to Asha', 'cancel, allowed'),
        ('Send "cancel the order" to Asha', 'allowed, cancel that'),
        ('Send "cancel the order" to Asha', 'allowed cancel it please'),
        ('Press "Don\'t Save" in Word: what isn\'t saved is lost', "allowed, don't"),
        ('Press "Don\'t Save" in Word: what isn\'t saved is lost', "don't, allowed"),
        ('Press "Don\'t Save" in Word: what isn\'t saved is lost', "allowed, please don't do it"),
        ('Send "mat aana" to Asha', 'allowed, mat bhejo'), ('Send "mat aana" to Asha', 'allowed, mat'),
        ('Send "stop the car" to Asha', 'allowed, stop'),
        ('Send "stop the car" to Asha', 'allowed, stop it'),
        ('Send "never again" to Asha', 'allowed, never mind'),
        ('Send "See you at 4" to Asha', 'allowed, hold on'),
        ('Send "See you at 4" to Asha', 'allowed, leave it'),
        ('Send "See you at 4" to Asha', 'allowed, rehne do'),
        ('Send "See you at 4" to Asha', 'allowed ruk ja'),
        ('Send "See you at 4" to Asha', 'allowed, on second thought no'),
        ('Send "See you at 4" to Asha', 'allowed, later'), ('Send "See you at 4" to Asha', 'allowed? no'),
        ('Send "I am not coming" to Asha', "allowed, don't"),
        ('Send "I am not coming" to Asha', 'allowed but do not'),
        ('Send "I am not coming" to Asha', 'allowed nahi'),
        ('Send "I am not coming" to Asha', 'allowed, nahi nahi'),
        ('Send "I am not coming" to Asha', 'allowed, stop'),
        ('Send "I am not coming" to Asha', 'allowed, forget about it'),
        ('Pay 500 to Stop N Shop', 'allowed, stop'), ('Pay 500 to Stop N Shop', 'allowed, stop it now'),
        ('Delete "Do not delete.txt"', 'allowed, do not delete.txt'),
        ('Delete "Do not delete.txt"', "allowed, don't delete"),
        ('Close Word without saving', 'allowed, not without saving'),
        ('Close Word without saving', "allowed, don't close"),
        ('Send "I am not coming" to Asha', 'allowed, except not to Asha'),
        ('Send "I am not coming" to Asha', 'abhi nahi, allowed baad mein'),
        ('Send "I am not coming" to Asha', 'allowed, never'),
        ('Send "I am not coming" to Asha', 'allowed skip it'),
        ('Send "I am not coming" to Asha', 'allowed, leave'),
        ('Send "I am not coming" to Asha', 'hmm allowed... no stop'),
    )
    YES = (
        ('Send "I am not coming" to Asha', 'allowed'),
        ('Send "I am not coming" to Asha', 'allowed, send I am not coming to Asha'),
        ('Send "I am not coming" to Asha', 'yes allowed, I am not coming'),
        ('Send "wait for me" to Asha', 'allowed, send wait for me'),
        ('Send "cancel the order" to Asha', 'allowed, send cancel the order to Asha'),
        ('Press "Don\'t Save" in Word: what isn\'t saved is lost', "allowed, don't save"),
        ('Press "Don\'t Save" in Word: what isn\'t saved is lost', "allowed, press don't save"),
        ('Send "See you at 4" to Asha', 'allowed, send it to Asha'),
        ('Send "mat aana" to Asha', 'allowed, mat aana bhej do'),
        ('Send "See you at 4" to Asha', 'haan allowed'),
        ('Send "See you at 4" to Asha', 'okay allowed, go ahead'),
        ('Send "I am not coming" to Asha', 'allowed, not coming'),
        ('Pay 500 to Stop N Shop', 'allowed, pay stop n shop'),
        ('Close Word without saving', 'allowed, without saving'),
        ('Close Word without saving', 'allowed, close it without saving'),
        ('Send "I am not coming" to Asha', 'allowed haan bhej do'),
    )

    def test_a_no_stands(self):
        for line, words in self.NO:
            self.assertNotEqual(al.says(words, "", line), "yes", (line, words))
            self.assertNotEqual(al.says("allowed", words, line), "yes", (line, words))

    def test_read_out(self):
        for line, words in self.YES:
            self.assertEqual(al.says(words, "", line), "yes", (line, words))


if __name__ == "__main__":
    unittest.main()
