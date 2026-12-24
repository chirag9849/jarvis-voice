"""Review fixes of 22 Dec 2026 for control mode (live side)."""
from types import SimpleNamespace
from unittest import mock
import unittest

from jarvis import control_live, early
from test_control_live import Base


class HouseWordsTest(unittest.TestCase):
    def test_a_household_word_beside_a_pc_word_is_a_request(self):
        for t in ("open the milk run spreadsheet", "paani wala gaana lagao",
                  "show me the weather in the morning", "open the tea folder"):
            self.assertIsNotNone(control_live.judge(t), t)
        self.assertFalse(control_live._to_people("show me the milk video"))
        self.assertTrue(control_live._to_people("send me the file by evening"))


class FixesTest(Base):
    def setUp(self):
        super().setUp()
        self.c = self.open_mode()

    def test_early_asks_do_not_use_up_the_limit_on_real_commands(self):
        ahead = control_live._Ahead(self.app, False)
        got = [ahead._allowed("x") for _ in range(22)]
        self.assertEqual(got, [True] * 20 + [False] * 2)   # a separate allowance, silent
        self.assertTrue(self.c.may_ask())                  # real commands still have theirs

    def test_a_denied_early_ask_asks_nobody(self):
        asked = []
        self.app.brain.prepare = lambda *a, **k: asked.append(a) or (("x", {}), 0.0)
        with mock.patch.object(control_live._Ahead, "_allowed", return_value=False), \
                mock.patch("jarvis.early.Waste", lambda: SimpleNamespace(
                    left=lambda cap: True, note=lambda *a: None)):
            ahead = control_live._Ahead(self.app, False)
            ahead._prepare({"round": 0}, "open the downloads folder", None)
        self.assertEqual(asked, [])

    def test_the_limit_note_stays_for_its_display_time(self):
        for _ in range(21):
            self.c.may_ask()
        self.assertTrue(self.c.noting())
        self.c._show_state()
        self.assertFalse(self.c.noting())

    def test_a_question_during_a_task_reads_the_screen(self):
        self.c.running = object()
        with mock.patch.object(self.c, "_read_context") as read:
            self.c.woke(0.9, 0.0, False, True)
        read.assert_called()

    def test_a_request_read_without_wake_reads_the_screen(self):
        u = self.c._open(wake=False)
        u.check = None
        with mock.patch.object(self.c, "_read_context") as read, \
                mock.patch.object(self.c.session, "wants", return_value=True), \
                mock.patch.object(self.c, "_connect"), mock.patch.object(self.c, "_warm"):
            self.c._partial(u, "open the downloads folder")
        read.assert_called_once()

    def test_dropped_words_meant_for_jarvis_are_said(self):
        u = self.c._open(wake=False)
        u.partial = "talk about the weather and then some"
        self.assertFalse(self.c._meant(u))
        u.partial = "open the downloads folder"
        self.assertTrue(self.c._meant(u))
        u.partial, u.wake = "blah", True
        self.assertTrue(self.c._meant(u))
        self.assertEqual(control_live.TOO_LONG, "Too long, say it again.")

    def test_a_failing_close_leaves_nothing_pending(self):
        self.app._pending = {"confirm": True, "question": "sure?"}
        with mock.patch.object(self.c.session, "close", side_effect=RuntimeError):
            self.c.end(quiet=True)
        self.assertIsNone(self.app._pending)
        self.assertIsNone(self.app.control)


if __name__ == "__main__":
    unittest.main()
