"""Two things in one request, "the second video", and Netflix full screen (design note). Nothing here touches the owner's real Brave, keys or screen."""
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import tempfile
from pathlib import Path

from jarvis import browser, credit
from jarvis.tools import Plan, Question

# Fake Claude calls must never come off the owner's real credit count.
_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")


def setUpModule():
    _CREDIT.start()


def tearDownModule():
    _CREDIT.stop()

SIDEMEN = "SIDEMEN FIRST TO ESCAPE THE MANSION"
REAL_NETFLIX_FULL_SCREEN = browser.netflix_full_screen     # before any test module fakes it


class PickOnPageTest(unittest.TestCase):
    """browser.pick_on_page on a page that can't be read: only there the eyes are paid for.
    What it does with a page it reads: tests/test_pick_and_open.py."""

    def test_list_pages(self):
        self.assertTrue(browser.is_youtube_list("youtube.com/results?search_query=a+b"))
        self.assertTrue(browser.is_youtube_list("www.youtube.com/@ThinkSchool/videos"))
        self.assertTrue(browser.is_youtube_list("youtube.com/"))
        self.assertFalse(browser.is_youtube_list("youtube.com/watch?v=abc"))
        self.assertFalse(browser.is_youtube_list("studio.youtube.com/channel/x"))
        self.assertFalse(browser.is_youtube_list("youtube.com/account"))
        self.assertFalse(browser.is_youtube_list("notyoutube.com/results"))


class TabNamedTest(unittest.TestCase):
    """browser.tab_named on fake Brave tabs (21:57: two tabs have "Think School")."""

    def tab(self, name, selected=False):
        sel = SimpleNamespace(IsSelected=selected)
        return SimpleNamespace(ControlTypeName="TabItemControl", Name=name,
                               GetSelectionItemPattern=lambda: sel)

    def named(self, said, tabs):
        import uiautomation as auto
        with mock.patch.object(browser, "app_windows", return_value=["win"]), \
                mock.patch.object(auto, "WalkControl",
                                  return_value=[(t, 1) for t in tabs]):
            return browser.tab_named(said)

    def test_mostly_those_words_wins(self):
        tabs = [self.tab("SIDEMEN FIRST TO ESCAPE THE MANSION - YouTube", selected=True),
                self.tab("review video from Think School - YouTube - Memory usage - 90 MB"),
                self.tab("(3) Think School video - YouTube")]
        self.assertEqual(self.named("think school", tabs)["title"], "Think School video")
        self.assertEqual(self.named("thinkschool", tabs)["title"], "Think School video")
        self.assertEqual(self.named("sideman", tabs)["title"],
                         "SIDEMEN FIRST TO ESCAPE THE MANSION")
        self.assertIsNone(self.named("cooking", tabs))


def make_app(plans):
    from jarvis import app as app_mod
    a = app_mod.Jarvis.__new__(app_mod.Jarvis)
    a.overlay = mock.Mock()
    a.memory = mock.Mock()
    a.tools = mock.Mock()
    a.tools.plan.side_effect = lambda name, args: plans[name]
    a.dry_run = False
    a._cancel = threading.Event()
    a._duck = None
    a._pending = None
    a.follow_up = None
    a.SLOW_S = 5.0
    return a


class RunStepsTest(unittest.TestCase):
    STEPS = [{"tool": "app_control", "args": {"action": "exit_full_screen"}},
             {"tool": "video", "args": {"query": SIDEMEN}}]

    def test_both_run_in_order_with_the_box_up_till_the_end(self):
        ran = []
        a = make_app({"app_control": Plan("Exit full screen", lambda: ran.append(1)),
                      "video": Plan("▶  SIDEMEN", lambda: ran.append(2))})
        entry = {}
        a._run_steps("exit full screen and play the second video", self.STEPS, 0, None, entry)
        self.assertEqual(ran, [1, 2])
        self.assertEqual(entry["outcome"], "done")
        names = [c[0] for c in a.overlay.method_calls]
        self.assertEqual(names, ["final", "hide"])               # one box, hidden at the end
        self.assertEqual(a.overlay.method_calls[0][1][1], "Exit full screen  ·  then  ▶  SIDEMEN")

    def test_a_question_in_the_second_step_after_the_first_ran(self):
        ran = []
        a = make_app({"app_control": Plan("Exit full screen", lambda: ran.append(1)),
                      "video": Plan("▶  Video", lambda: Question("Which one: A, or B?"))})
        with mock.patch.object(type(a), "_ask_back") as ask:
            a._run_steps("exit full screen and play a video", self.STEPS, 0, None, {})
        self.assertEqual(ran, [1])
        self.assertEqual(ask.call_args.args[1], "Which one: A, or B?")

    def test_messages_are_shown_at_the_end(self):
        from jarvis import app as app_mod
        a = make_app({"app_control": Plan("Exit full screen", lambda: "It isn't full screen."),
                      "video": Plan("▶  SIDEMEN", lambda: None)})
        entry = {}
        with mock.patch.object(app_mod.time, "sleep"):
            a._run_steps("x", self.STEPS, 0, None, entry)
        self.assertEqual(entry["outcome"], "done: It isn't full screen.")
        self.assertEqual(a.overlay.method_calls[-2][0], "message")


class NetflixFullScreenTest(unittest.TestCase):
    def tools(self):
        from jarvis import tools
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {}}
        return t

    def test_only_after_it_started(self):
        t = self.tools()
        with mock.patch.object(browser, "netflix_full_screen", return_value=None) as full:
            self.assertIsNone(t._then_full_screen(lambda: None)())
            full.assert_called_once()
            self.assertEqual(t._then_full_screen(lambda: "Netflix didn't start.")(),
                             "Netflix didn't start.")
            self.assertIsInstance(t._then_full_screen(lambda: Question("Which show?"))(),
                                  Question)
            full.assert_called_once()                            # not after those
        t.cfg = {"general": {"video_full_screen": False}}
        with mock.patch.object(browser, "netflix_full_screen") as full:
            t._then_full_screen(lambda: None)()
            full.assert_not_called()

if __name__ == "__main__":
    unittest.main()
