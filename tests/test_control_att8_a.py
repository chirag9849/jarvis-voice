"""Control mode, 22 Dec 2026, a day of ordinary use: "band karo" as the answer to a close question, and an
order said before "exit control mode". Fakes only."""
import time
import types
import unittest

import tests  # noqa: F401
from jarvis import control_allow as allow, control_doubt, control_live, control_mode as cm
from test_control_talk import TalkBase, closes, opens

LEAVE = ("leave_control_mode", {})
ASKED = "Close Paint?"


class CloseVerbIsAYes(unittest.TestCase):
    def test_yes(self):
        for t in ("haan band karo", "haan band kar do", "band kar do", "band karo", "haan isko band karo", "yes close it",
                  "close it", "yes, close it please", "Haan, band kar do.", "ok shut it"):
            self.assertTrue(control_doubt.agrees(t), t)

    def test_no(self):
        for t in ("haan", "stop", "ruko", "mat band karo", "band mat karo", "nahi band karo", "don't close it", "wait close it",
                  "band karo yeh sab bakwaas", "close Excel", "close it and open Word", "music band karo", ""):
            self.assertFalse(control_doubt.agrees(t), t)
        self.assertFalse(control_doubt.agrees("band karo", "band mat karo"))      # the other hearing says no

    def test_only_at_a_close_where_nothing_is_lost(self):
        self.assertTrue(allow.only_closes("Close Paint?") and allow.only_closes("Close Brave with all 3 tabs?"))
        for line in ("Send Riya \"hi\"?", "Close notes.txt in Notepad without saving? What isn't saved is lost.",
                     "Close Gmail? In Gmail a message isn't sent yet.", "Save the changes to x.docx?", "Shut the PC down?"):
            self.assertFalse(allow.only_closes(line), line)


class WhatStandsBefore(unittest.TestCase):
    def test_an_order(self):
        for t, order in (("close paint and exit control mode", "close paint"), ("paint band karo aur control mode band karo", "paint band karo"),
                         ("open spotify then exit control mode", "open spotify"),
                         ("set a timer for five minutes and close control mode", "set a timer for five minutes")):
            self.assertEqual(cm.order_first(t, control_live.judge), order, t)

    def test_none(self):
        for t in ("exit control mode", "control mode band karo", "yes, arre yaar, it's not working, exit control mode", "ok bas exit control mode",
                  "thank you, exit control mode", "stop it and exit control mode", "close this exit control mode",
                  "close paint, terminate and exit control mode", "how do I exit control mode", "close paint"):
            self.assertEqual(cm.order_first(t, control_live.judge), "", t)


class InTheMode(TalkBase):
    def paint(self):
        self.begin()
        self.tell("open paint", opens("paint"))
        return self.new("paint")

    def gone(self, wid):
        return wid not in self.open_ids()[0]

    def out(self):
        self.until(lambda: self.app.control is None, "the mode to end")
        self.until(lambda: any("Control mode" in m for m in self.box.messages()), "the last line")
        return self.box.messages()[-1]

    def test_the_order_then_out_and_the_box_says_both(self):
        for i, end in enumerate(([], [LEAVE])):      # Claude may forget the exit: he said it
            with self.subTest(end=end):
                if i:
                    self.doCleanups()
                    self.setUp()
                wid = self.paint()
                text = "close paint and exit control mode"
                self.claude.replies[text] = [closes(wid) + end]
                self.say(text, settle=False)
                last = self.out()
                self.assertTrue(self.gone(wid))
                self.assertIn("Paint", last)
                self.assertIn("Control mode is off.", last)

    def test_live_words_wait_only_for_an_order(self):
        self.paint()
        c, u = self.app.control, types.SimpleNamespace(stop_only=False, elsewhere=False, wake=False, pc_sound=False)
        self.assertTrue(c._order_first(u, "close paint and exit control mode"))
        self.assertFalse(c._order_first(u, "exit control mode"))
        u.stop_only = True                           # in a call: out at once, the order isn't taken
        self.assertFalse(c._order_first(u, "close paint and exit control mode"))

    def test_his_order_is_never_read(self):
        self.paint()
        c = self.app.control
        c._first, c.talk.last_line, c.session.leaving = "close paint", "", True
        self.assertIn('ended before "close paint" was done', self.out())

    def test_an_order_that_asks_waits_for_his_answer(self):
        self.begin()
        text = "close brave and exit control mode"
        self.tell(text, closes("w1"))
        self.assertTrue(self.talk.permit.waits)
        self.assertIsNotNone(self.app.control)
        self.say("haan band karo", settle=False)
        self.assertIn("Control mode is off.", self.out())
        self.assertTrue(self.gone("w1"))

    def test_dont_exit(self):
        self.begin()
        self.app.control.session.leaving = True
        self.app.control.session.hear(cm.Heard("don't exit control mode", time.monotonic(), time.monotonic(), wake=True))
        self.assertFalse(self.app.control.session.leaving)


if __name__ == "__main__":
    unittest.main()
