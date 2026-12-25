"""Control mode: "open / move X on <screen>" acts at once when the whole order is just that, the screen is there, and X is
one open window ("this": the one in front) or one installed program that is closed (25 Dec 2026). Everything else
still goes to Claude. Nothing real is touched."""
import unittest
from unittest import mock

import fake_tools  # noqa: F401
from jarvis import quicklane, stage
from test_control_talk import PC_NOW, TalkBase

NAMES = ["Spotify", "Google Chrome", "Excel", "Notepad", "Task Manager", "Word", "Brave", "Paint"]
SCREENS = [{"number": 1, "name": "left, 144 Hz"}, {"number": 2, "name": "middle, 240 Hz, main"},
           {"number": 3, "name": "right, projector"}]


class ScreenOrder(TalkBase):
    scene = dict(PC_NOW, screens=SCREENS, windows=PC_NOW["windows"] + [
        {"id": "w3", "exe": "Spotify.exe", "title": "Spotify", "screen": 1},
        {"id": "w4", "exe": "chrome.exe", "title": "News - Google Chrome", "screen": 2},
        {"id": "w5", "exe": "notepad.exe", "title": "a.txt - Notepad"},
        {"id": "w6", "exe": "notepad.exe", "title": "b.txt - Notepad"},
        {"id": "w7", "exe": "Taskmgr.exe", "title": "Task Manager"}])

    def setUp(self):
        super().setUp()
        quicklane.enable(True, names=lambda: NAMES)
        self.addCleanup(quicklane.enable, False)
        self.begin()

    def hit(self, text, alt=None):
        got = self.talk.local(text, alt or text)
        if got and got[0] == "arrange":
            return "arrange", got[1]["items"][0]["id"], got[1]["items"][0]["screen"]
        return got and (got[0], got[1].get("name"), got[1].get("monitor"))

    def test_an_open_window_is_moved(self):
        for text, want in (("open Spotify on the third monitor", ("arrange", "w3", 3)),
                           ("Hey Jarvis, please open Spotify on monitor 3.", ("arrange", "w3", 3)),
                           ("put Chrome on the left screen", ("arrange", "w4", 1)),
                           ("move Spotify to the projector", ("arrange", "w3", 3)),
                           ("shift Excel to the second monitor", None),
                           ("move this to the second monitor", ("arrange", "w1", 2)),
                           ("move this window to the right screen", ("arrange", "w1", 3)),
                           ("open Task Manager on the third monitor", ("arrange", "w7", 3))):
            self.assertEqual(self.hit(text), want, text)

    def test_a_closed_program_is_opened_there(self):
        self.assertEqual(self.hit("open Excel on the third monitor"), ("open_app", "Excel", 3))
        self.assertEqual(self.hit("open Paint on the left screen"), ("open_app", "Paint", 1))

    def test_near_misses_are_claudes(self):
        for text in ("don't move this to the second monitor",
                     "do not open Spotify on the third monitor",
                     "why did you move Chrome to the left screen",
                     "is Spotify on the third monitor",
                     "which monitor is Chrome on",
                     "should I move this to the second monitor",
                     "what's playing on the third monitor",
                     "move Notepad to the second monitor",                  # two windows
                     "open Spotify on the fourth monitor",                  # no such screen
                     "move this to the big monitor",                        # which one is big isn't known
                     "move this to the main screen",
                     "open Spotify on the screen",
                     "move this to the second",
                     "move this tab to the second monitor",
                     "move it to the second monitor",
                     "move this to the second monitor and play it",
                     "open Spotify on the third monitor and play jazz",
                     "open Spotify and Chrome on the third monitor",
                     "put the volume on the second screen",
                     "move this file to the second folder",
                     "move the mouse to the second monitor",
                     "open YouTube on the second monitor",                  # a page
                     "open WhatsApp on the second monitor",                 # closed: a chat
                     "open Claude on the second monitor",
                     "open the Rohan chat on the second monitor",
                     "play Spotify on the third monitor",
                     "tell Rohan to open Spotify on the third monitor",
                     "put Chrome on the left",
                     "put Excel on the left half of screen 2",
                     "open Photoshop on the third monitor"):                # not installed
            self.assertNotIn((self.hit(text) or ("",))[0], ("arrange", "open_app"), text)

    def test_two_hearings_that_differ_are_claudes(self):
        self.assertIsNone(self.hit("open Spotify on the third monitor", "open Spotify on the second monitor"))
        self.assertIsNone(self.hit("move this to the second monitor", "move this to the second monitor and close it"))

    def test_a_tab_of_the_same_name_makes_open_claudes(self):
        next(t for t in self.fake.tabs if t.id == "t1").site_name = "Spotify"       # his web player
        self.world.forget()
        self.assertIsNone(self.hit("open Spotify on the third monitor"))
        self.assertEqual(self.hit("move Spotify to the third monitor"), ("arrange", "w3", 3))    # a move is a window

    def test_without_the_quick_lane_all_is_claudes(self):
        quicklane.enable(False)
        self.assertIsNone(self.hit("move this to the second monitor"))

    def test_while_a_game_runs_all_is_claudes(self):
        with mock.patch("jarvis.games.is_playing", return_value=True):
            self.assertIsNone(self.hit("move this to the second monitor"))

    def test_it_is_moved_without_claude(self):
        self.tell("open Spotify on the third monitor")
        self.assertEqual(next(w.screen for w in self.fake.windows if w.id == "w3"), 3)
        self.tell("move this to the second monitor")
        self.assertIn(("arrange", "w3", "screen", 2), self.fake.log)    # Spotify is the one in front by now
        self.assertEqual(self.claude.requests, [])
        row = self.log_rows()[-1]
        self.assertEqual((row["tool"], row["source"]), ("arrange", "fast"))
        self.assertIn("on screen 2", row["outcome"])

    def test_a_window_that_stays_is_not_called_done(self):
        self.fake.stuck.add("w3")
        self.claude.replies["move spotify to the third monitor"] = [[("say", {"text": "It won't move."})]]
        self.say("move Spotify to the third monitor")
        self.idle()
        self.assertIn("couldn't", str(self.claude.requests[-1]["messages"][-1]))


class Words(unittest.TestCase):
    def test_placing(self):
        self.assertEqual(stage.placing("open Spotify on the third monitor"), (True, "spotify", "3"))
        self.assertEqual(stage.placing("put Chrome on the left screen"), (False, "chrome", "left"))
        for text in ("open Spotify on all screens", "open Spotify on this screen", "open Spotify on my phone",
                     "open Spotify", "put this on hold"):
            self.assertIsNone(stage.placing(text), text)


if __name__ == "__main__":
    unittest.main()
