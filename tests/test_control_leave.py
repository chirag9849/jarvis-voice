"""Control mode, 22 Dec 2026, after a practice run in his own way of speaking: leaving it in any words,
"save it" at a program's save question, "close all three" right after three were shown, the way to a
place by a plain search. Fakes only."""
import unittest

import test_control_talk2 as T2
from jarvis import control_live, control_mode as cm

class LooseWaysOut(unittest.TestCase):
    pass


    def test_the_mode_named_with_a_word_for_out(self):
        for t in ("bas ab control mode se nikal", "okay we're done with control mode, get out of it",
                  "control mode off kar de yaar", "chal ab control mode band", "kontrol mode se bahar aa ja",
                  "controls mode off", "I don't need control mode anymore", "can you turn off control mode",
                  "that's it for control mode", "why are you still on, turn control mode off"):
            self.assertTrue(cm.goes_out(t), t)

    def test_what_only_talks_about_it(self):
        for t in ("how do I get out of control mode", "control mode kaise band karte hain", "is control mode still on",
                  "Riya said control mode is off", "tell Riya to turn off control mode", "don't turn off control mode",
                  "control mode band mat karna", "close the control mode video", "band kar de woh mode wala video",
                  "get out of full screen", "stay in control mode and close Word", "turn off dark mode",
                  "write a note that says exit control mode", "open the page about leaving control mode"):
            self.assertFalse(cm.goes_out(t), t)


class WhatRunsEnds(T2.WhileItRuns):
    pass


for _n in [n for n in dir(T2.WhileItRuns) if n.startswith("test_")]:
    setattr(WhatRunsEnds, _n, None)              # those run in their own file


RUNS = ("stop right now", "stop there", "hey stop", "band karo", "no no no", "nahi", "ruk ja", "bas", "just stop", "that's enough",
        "bandh karo", "band kar do abhi", "stop what you're doing", "rok do", "ruko ruko", "bas ho gaya", "stopp", "mat karo")
ORDERS = ("stop the music", "no, the second one", "no, that one", "gaana band karo", "no, the other one", "band karo woh tab", "nahi wo wala nahi, dusra", "awaaz band karo",
          "stop the timer", "bas volume kam kar", "no problem, open Excel", "stop at the next page", "rok do gaana")


class FullStop(unittest.TestCase):
    """His 334: it has to stop instantly. A short line of nothing but stop, no and little words ends what runs
    and what waits; with a thing of its own it is an order or a correction."""
    def after(self, words):
        s = cm.Session(control_live.judge, lambda t: False)
        s.on, s.gate = True, lambda t: True
        for i, t in enumerate(("message asha hi", "open the downloads folder", words), 1):
            h = cm.Heard(t, float(i), i + 0.5, uid=f"u{i}")
            self.assertTrue(s.wants(h), t)
            s.hear(h)
            if i == 1:
                s.next()
        return s

    def test_everything_ends(self):
        for w in RUNS:
            with self.subTest(w):
                s = self.after(w)
                self.assertEqual((s.current, s.waiting, s.next()), (None, [], None))
                self.assertTrue(control_live.doubts(w))

    def test_an_order_with_a_thing_does_not(self):
        for w in ORDERS:
            with self.subTest(w):
                s = self.after(w)
                self.assertTrue(s.current or s.waiting)

    def test_wait_keeps_the_queue_and_starts_none_of_it(self):
        for w in ("wait wait wait", "hold it"):
            with self.subTest(w):
                s = self.after(w)
                self.assertEqual((s.current, len(s.waiting), s.next()), (None, 1, None))

    def test_leave_it_and_cancel_it_end_the_queue_too(self):
        """Changed 22 Dec 2026 (sixth review): these two kept the queue for "continue". A line that gives something up
        and names nothing of its own now ends all."""
        for w in ("leave it leave it", "cancel it please yaar"):
            with self.subTest(w):
                s = self.after(w)
                self.assertEqual((s.current, s.waiting, s.next()), (None, [], None))


if __name__ == "__main__":
    unittest.main()
