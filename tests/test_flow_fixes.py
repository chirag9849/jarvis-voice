"""2026-11-18 probes of the brain's decisions (flow, everyday PC, media, hearing): talk
that started playback, multi-step replies turned into searches, answers and corrections
dropped, Hinglish dropped, screens taken as names, refusals, reminders, misheard names.
Everything here is offline: no Claude, no windows, no sleeps."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.fakesmall import FakeSmall  # noqa: E402
from jarvis import brain, credit, tools
from jarvis.memory import Memory
from jarvis.tools import Plan

_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")


def setUpModule():
    _CREDIT.start()


def tearDownModule():
    _CREDIT.stop()


SCR = ("Screens (the user's numbers): 1 = right, 144 Hz; 2 = middle, 240 Hz, main; 3 = "
       "left, projector. The window in front is on screen 2.")
YT = ("Right now: Playing: YouTube in Brave (Funniest ohnepixel Clips This Year so Far... "
      "(2026)). Paused: Spotify (Post Malone - Chemical). In front: Brave (YouTube), Funniest "
      "ohnepixel Clips This Year so Far... (2026). YouTube videos open in Brave (* = the tab "
      "on screen): * Funniest ohnepixel Clips This Year so Far... (2026) | SIDEMEN FIRST TO "
      "ESCAPE THE MANSION | AI Just Crossed the Terrifying Line - Now What? " + SCR)
NF = ("Right now: Playing: Netflix in Brave. Paused: Spotify (Don Toliver - You). In front: "
      "Brave, Netflix. No YouTube videos are open in Brave. " + SCR)


class TalkIsNotARequestTest(unittest.TestCase):
    """Class 1: one asking word was enough; now the words must be a request to Jarvis."""

    def test_the_judgement_itself(self):
        self.assertTrue(brain.asks_jarvis("bhai koi accha sa lofi laga do", True))
        self.assertTrue(brain.asks_jarvis("uh can you like put something chill on", True))
        self.assertFalse(brain.asks_jarvis("Put it on the big screen, he said.", True))
        self.assertFalse(brain.asks_jarvis("Mom, did you see my charger?"))
        self.assertFalse(brain.asks_jarvis("The video was so funny yesterday.", True))
        self.assertTrue(brain.talks_to_others("Okay, so now we're done here"))
        self.assertFalse(brain.talks_to_others("open the tab that we have"))


class KnownNamesTest(unittest.TestCase):
    """Classes 24, 25, 27: names he said before, both hearings as equals."""

    def memory(self):
        d = tempfile.mkdtemp(dir=_TMP.name)
        return Memory(Path(d) / "memory.json")

    def test_agreed_names(self):
        self.assertEqual(brain.agreed_name("Think School", "open think school",
                                           "open thinkschool"), "Think School")
        self.assertEqual(brain.agreed_name("Think School", "open things school",
                                           "open think school"), "")
        self.assertEqual(brain.agreed_name("how to make paneer tikka", "how to make paneer "
                                           "tikka", "how to make paneer tikka"), "")
        self.assertEqual(brain.agreed_name("Kesariya", "play kesariya", None), "")


def make_app(decided):
    from jarvis import app as app_mod
    a = app_mod.Jarvis.__new__(app_mod.Jarvis)
    a.cfg = {"general": {"stop_word": "terminate"}, "commands": {"mode": "model"},
             "overlay": {"hold_ms": 0}}
    a.brain = mock.Mock()
    a.brain.decide.return_value = decided
    a.small = FakeSmall(a)
    a.tools = tools.Tools.__new__(tools.Tools)
    a.overlay = mock.Mock()
    a.memory = mock.Mock()
    a._cancel = threading.Event()
    a._pending = None
    a._duck = None
    a.follow_up = None
    a.dry_run = True
    return a, app_mod


class AppFlowTest(unittest.TestCase):
    """Classes 7 and 11 in app.py; the last command for corrections."""

    def test_unsure_wake_talk_gets_no_question(self):
        a, app_mod = make_app(("ask", {"question": "Want me to play one of his clips?"}))
        entry = {}
        with mock.patch.object(app_mod.time, "sleep"):
            a._decide_and_act("Ohnepixel is so funny.", 0, None, entry,
                              {"strong": True, "unsure": True})
        self.assertEqual(entry["outcome"], "ignored")
        self.assertIsNone(a.follow_up)
        self.assertIsNone(a._pending)
        # A real request on an unsure wake is told why; the screen is left alone.
        entry = {}
        with mock.patch.object(app_mod.time, "sleep"), mock.patch.object(a, "_flash") as told:
            a._decide_and_act("Play a video.", 0, None, entry, {"strong": True, "unsure": True})
        self.assertEqual(entry["outcome"], "ignored (unsure wake: no screen task)")
        told.assert_called_once()
        a.brain.decide.assert_not_called()

    def test_an_ignored_line_keeps_the_question_once(self):
        a, app_mod = make_app(("ignore", {}))
        pending = {"request": "Play a video.", "question": "Which video?", "rounds": 1,
                   "at": app_mod.time.monotonic()}
        entry = {}
        a._decide_and_act("He joined us.", 0, pending, entry, {"strong": True})
        self.assertEqual(entry["outcome"], "ignored (question kept)")
        self.assertEqual(a.follow_up, "Which video?")
        self.assertTrue(a._pending["kept"])
        a.follow_up = None
        entry = {}
        with mock.patch.object(app_mod.time, "sleep"):
            a._decide_and_act("No way.", 0, a._pending, entry, {"strong": True})
        self.assertEqual(entry["outcome"], "ignored")              # not twice
        self.assertIsNone(a.follow_up)

    def test_misheard_shut_down_from_the_second_hearing(self):
        a, app_mod = make_app(("answer", {"text": "I can't shut down the computer."}))
        a.small = FakeSmall(a)
        a.tools = mock.Mock()
        a.tools.plan.return_value = Plan("Turning off", lambda: None, shutdown=True)
        a.shutdown = mock.Mock()
        entry = {}
        a._decide_and_act("Shut town.", 0, None, entry, {"alt": "Shut down."})
        a.brain.decide.assert_not_called()
        self.assertEqual(entry["tool"], "jarvis_shutdown")
        a.shutdown.assert_called_once()

if __name__ == "__main__":
    unittest.main()
