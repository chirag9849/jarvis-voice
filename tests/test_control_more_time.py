"""He gets more time to finish an order, and what he adds after a breath belongs to it (owner, 23 Dec 2026:
"it needs to give a little bit more time ... it should also keep listening"). Fakes only."""
import threading
import unittest

import tests  # noqa: F401
from jarvis import control_mode as cm
from test_control_live import WAIT, Live, QuietNow, Scribe
from test_control_talk import TalkBase, opens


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

    def test_the_first_step_waits_while_he_adds_to_it(self):
        self.begin_with(more_s=5.0)
        self.claude.first_s = 0.3
        whole = "open calculator and also paint please"
        self.claude.replies["open calculator"] = [opens("calculator")]
        self.claude.replies[whole] = [opens("calculator", "paint")]
        self.say("open calculator")
        self.say("and also paint please")
        self.idle()
        self.assertEqual(self.claude.said(self.claude.requests[-1])[0], whole)
        titles = [w.title.lower() for w in self.fake.windows]
        self.assertEqual(sum("calc" in t for t in titles), 1, titles)
        self.assertEqual(sum("paint" in t for t in titles), 1, titles)

    def test_he_is_still_speaking_as_the_answer_comes(self):
        """The first step holds while he speaks, and is never done when what he adds changes the order."""
        self.begin_with(more_s=5.0)
        self.claude.first_s = 0.3
        self.claude.replies["open calculator"] = [opens("calculator")]
        self.claude.replies["open calculator no i meant paint"] = [opens("paint")]
        self.say("open calculator")
        self.speak("no i meant paint")
        threading.Event().wait(0.6)                      # the answer to the first piece is here by now
        self.assertEqual(self.open_ids()[0], {"w1", "w2"})
        self.blocks(3)
        self.settle()
        self.idle()
        titles = " ".join(self.titles().values()).lower()
        self.assertIn("paint", titles)
        self.assertNotIn("calc", titles)

    def test_words_for_the_room_let_it_go_on(self):
        self.begin_with(more_s=5.0)
        self.claude.first_s = 0.3
        self.claude.replies["open calculator"] = [opens("calculator")]
        self.say("open calculator")
        self.app.control.session.room = lambda t: True
        self.app.control.session.gate = lambda t: False
        self.say("she said dinner is ready")
        self.idle()
        self.assertIn("calc", " ".join(self.titles().values()).lower())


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

    def test_asked_for_while_he_still_has_time(self):
        self.begin_with(pause_s=30.0)
        self.claude.replies["open calculator and paint"] = [opens("calculator", "paint")]
        self.speak("open calculator and paint")
        self.assertEqual(self.fed()[-1].asked, 0)
        self.blocks(3)
        live = self.fed()[-1]
        self.assertEqual(live.asked, 1)
        self.assertIsNotNone(self.app.control._u)        # his turn all the same
        sent = live.sent
        live.comes()
        self.blocks(3)
        self.assertEqual(live.sent, sent)                # no silence after it
        self.ends()
        self.settle()
        self.idle()
        self.assertEqual(len(self.fed()), 1)
        self.assertIn("paint", " ".join(w.title for w in self.fake.windows).lower())

    def test_he_goes_on_and_it_is_heard_in_one_piece(self):
        self.begin_with(pause_s=30.0)
        whole = "open calculator and also paint please"
        self.claude.replies[whole] = [opens("calculator", "paint")]
        self.speak("open calculator and also")
        self.blocks(3)
        first = self.fed()[-1]
        first.comes("open calculator and also")
        self.speak(whole)
        self.assertTrue(first.cancelled)
        self.blocks(3)
        second = self.fed()[-1]
        self.assertIsNot(second, first)
        self.assertGreater(second.sent, first.sent)      # from his first word on
        second.comes()
        self.ends()
        self.settle()
        self.idle()
        self.assertEqual(self.claude.said(self.claude.requests[-1])[0], whole)
        titles = [w.title.lower() for w in self.fake.windows]
        self.assertEqual(sum("calc" in t for t in titles), 1, titles)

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

    def test_nothing_was_heard_yet_in_the_short_pause(self):
        """No live text of the cloud and no local Whisper in the short pause, so Claude wasn't asked then: it is asked
        as the final text comes, not when the longer silence is over (0.6 s of 2 of 6 orders, his PC, 25 Dec 2026)."""
        self.quiet = QuietNow(self.lis.vad)
        self.lis.voice.cfg, self.lis.voice.enrolled = {"enabled": False}, False      # as his is
        self.begin_with(pause_s=30.0)
        self.claude.replies["open calculator and paint"] = [opens("calculator", "paint")]
        self.speak("open calculator and paint")
        self.blocks(3)
        threading.Event().wait(0.2)
        self.assertEqual(self.claude.requests, [])
        self.fed()[-1].comes()
        self.until(lambda: self.claude.requests, "Claude to be asked while he still has time")
        self.assertIsNotNone(self.app.control._u)        # his turn all the same
        self.assertEqual(self.open_ids()[0], {"w1", "w2"})       # and nothing is done yet
        self.ends()
        self.settle()
        self.idle()
        self.assertEqual(sum(self.claude.said(r) == ("open calculator and paint", 0) for r in self.claude.requests), 1)
        self.assertIn("paint", " ".join(w.title for w in self.fake.windows).lower())

    def test_talk_in_the_room_is_not_asked_then_either(self):
        self.quiet = QuietNow(self.lis.vad)
        self.lis.voice.cfg, self.lis.voice.enrolled = {"enabled": False}, False      # as his is
        self.begin_with(pause_s=30.0)
        self.speak("open calculator and paint")
        self.blocks(3)
        asked = []
        self.app.control.gate = lambda t: bool(asked.append(t))
        self.fed()[-1].comes("she said dinner is ready")
        threading.Event().wait(0.2)
        self.assertEqual((len(asked), self.claude.requests), (1, []))
        self.ends()

    def test_off_without_a_longer_silence(self):
        self.begin_with(pause_s=0.0)
        self.speak("open calculator and paint")
        self.blocks(1)
        self.assertLessEqual(self.fed()[-1].asked, 1)    # only as it ended
        self.assertFalse(getattr(self.app.control._u, "committed", False))
        self.fed()[-1].comes()

    def test_the_cloud_fails_and_the_order_still_runs(self):
        self.begin_with(pause_s=30.0)
        self.claude.replies["open calculator and paint"] = [opens("calculator", "paint")]
        self.speak("open calculator and paint")
        self.blocks(3)
        self.fed()[-1].cancel("lost")
        self.fed()[-1].fail = RuntimeError("lost")
        self.fed()[-1].comes()
        self.ends()
        self.settle()
        self.idle()
        self.assertIn("paint", " ".join(w.title for w in self.fake.windows).lower())


if __name__ == "__main__":
    unittest.main()
