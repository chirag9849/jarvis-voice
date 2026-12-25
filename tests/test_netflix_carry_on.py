"""A plain "play Netflix" with no Netflix tab carries on the show that last played
(2026-12-25); asks "Which show?" when there is no sure one."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from jarvis import browser, eyes, netflix_flow, tools
from jarvis.memory import Memory


class CarryOn(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.t = tools.Tools.__new__(tools.Tools)
        self.t.memory = Memory(Path(self.dir.name) / "memory.json")
        self.t.cfg, self.t.cancel = {}, None
        self.played = None                       # what play_id returns
        patches = [mock.patch.object(browser, "netflix_tab", return_value=None),
                   mock.patch.object(browser, "netflix_full_screen", return_value=None),
                   mock.patch.object(netflix_flow, "saved_id", return_value="80057281"),
                   mock.patch.object(netflix_flow, "play_id", lambda *a, **k: self.played),
                   mock.patch.object(eyes, "get", return_value=None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.dir.cleanup)

    def test_nothing_played_yet_asks(self):
        self.assertEqual(self.t._netflix_play().ask, "Which show?")

    def test_the_show_that_played_goes_on_without_its_episode_number(self):
        self.assertIsNone(self.t._netflix_open("Brooklyn Nine-Nine Season 6 Episode 5").run())
        plan = self.t._netflix_play()
        self.assertIsNone(plan.ask)
        self.assertIn("Brooklyn Nine-Nine", plan.label)
        out = plan.run()
        self.assertEqual(out, "Brooklyn Nine-Nine. For another: play <name> on Netflix.")

    def test_a_show_that_did_not_play_leaves_no_sure_one(self):
        self.t._netflix_open("Brooklyn Nine-Nine").run()
        self.played = netflix_flow.STOPPED
        self.t._netflix_open("Rick and Morty").run()
        self.assertEqual(self.t._netflix_play().ask, "Which show?")

    def test_an_old_one_asks_and_it_survives_a_restart(self):
        self.t._netflix_open("Hannibal").run()
        again = Memory(Path(self.dir.name) / "memory.json")
        self.assertEqual(again.last_show(), "Hannibal")
        with mock.patch.object(time, "time", return_value=time.time() + 15 * 86400):
            self.assertEqual(self.t._netflix_play().ask, "Which show?")


if __name__ == "__main__":
    unittest.main()
