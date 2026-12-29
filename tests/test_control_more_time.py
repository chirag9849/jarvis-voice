"""He gets more time to finish an order, and what he adds after a breath belongs to it (owner, 23 Dec 2026:
"it needs to give a little bit more time ... it should also keep listening"). Fakes only."""
import threading
import unittest

from jarvis import control_mode as cm
from test_control_live import WAIT, Live, Scribe
from test_control_talk import TalkBase


class Went(unittest.TestCase):
    """The rule alone: which words are the rest of the order before them."""

    def session(self, **cfg):
        s = cm.Session(lambda t: None, lambda t: False, {"enabled": True, "more_s": 3.0, **cfg})
        s.gate = lambda t: True
        t = cm.Task(1, "open the budget file")
        t.heard, t.state = cm.Heard("open the budget file", 97.0, 99.0), "running"
        s.current = t
        return s, t

    def went(self, s, words, at=100.0, wake=False):
        return s._went_on(cm.Heard(words, at, at + 1, wake=wake), cm.meaning(words)[0])

    def test_a_breath_and_the_rest(self):
        s, t = self.session()
        self.assertIs(self.went(s, "from last week"), t)

    def test_too_late_or_off(self):
        s, _ = self.session()
        self.assertIsNone(self.went(s, "from last week", at=103.0))
        s, _ = self.session(more_s=0.0)
        self.assertIsNone(self.went(s, "from last week"))

    def test_once_something_is_done_it_is_the_next_thing(self):
        s, t = self.session()
        t.done.append("opened budget.xlsx")
        self.assertIsNone(self.went(s, "from last week"))

    def test_a_stop_a_new_wake_and_the_room_are_not_the_rest(self):
        s, _ = self.session()
        for words in ("stop", "terminate", "exit control mode"):
            self.assertIsNone(self.went(s, words), words)
        self.assertIsNone(self.went(s, "from last week", wake=True))
        s.room = lambda t: True
        self.assertIsNone(self.went(s, "from last week"))

    def test_an_order_of_its_own_stays_its_own(self):
        s, _ = self.session()
        s.judge = lambda t: object()
        self.assertIsNone(self.went(s, "volume 30"))


class Time(TalkBase):
    def begin_with(self, **cfg):
        self.begin()
        self.app.control.cfg.update(cfg)
        self.app.control.session.cfg.update(cfg)

    def speak(self, text):
        self.lis.online.text = self.final.now = text
        self.blocks(12, speech=True)

    def test_a_short_silence_does_not_end_it(self):
        self.begin_with(pause_s=30.0)
        c = self.app.control
        self.speak("open calculator and paint")
        self.blocks(3)
        self.assertIsNotNone(c._u)                       # still his turn
        c.cfg["pause_s"] = 0.0
        self.blocks(1)
        self.assertIsNone(c._u)

class Slow(Live):
    """The final text comes only when the test says so, as from the real cloud."""
    def __init__(self, text, error=None):
        super().__init__(text, error)
        self.asked, self.came = 0, threading.Event()

    def finish(self):
        self.asked += 1

    def comes(self, text=None):
        self.answer = self.answer if text is None else text
        super().finish()
        self.came.set()

    def wait(self, s):
        self.came.wait(min(s, WAIT))
        return self.done


class Early(Time):
    """The cloud's final text is asked for as the longer silence starts, not when it is over (24 Dec 2026)."""

    def setUp(self):
        super().setUp()
        self.app.scribe = sc = Scribe()

        def open_live(memory=None):
            sc.calls.append(Slow(sc.now, sc.error))
            return sc.calls[-1]
        sc.open_live = open_live

    def speak(self, text):
        self.app.scribe.now = text
        super().speak(text)

    def ends(self):
        """The longer silence is over."""
        self.app.control.cfg["pause_s"] = 0.0
        self.blocks(1)
        self.assertIsNone(self.app.control._u)

    def fed(self):
        return [x for x in self.app.scribe.calls if x.sent]

    def test_after_three_breaths_it_is_asked_at_the_end(self):
        self.begin_with(pause_s=30.0)
        for _ in range(6):
            self.speak("open calculator and paint")
            self.blocks(3)
        self.assertEqual(len(self.fed()), 4)
        self.assertEqual(self.fed()[-1].asked, 0)
        self.ends()
        self.assertEqual(self.fed()[-1].asked, 1)
        self.fed()[-1].comes()

    def test_off_without_a_longer_silence(self):
        self.begin_with(pause_s=0.0)
        self.speak("open calculator and paint")
        self.blocks(1)
        self.assertLessEqual(self.fed()[-1].asked, 1)    # only as it ended
        self.assertFalse(getattr(self.app.control._u, "committed", False))
        self.fed()[-1].comes()

if __name__ == "__main__":
    unittest.main()
