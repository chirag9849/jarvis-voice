"""jarvis.stage: "put Excel on the left and Brave on the right" (half_windows). Fakes only:
never his real windows or screens."""
from __future__ import annotations

import sys
import unittest
from unittest import mock

from jarvis import (brain, catalog, control_gate, control_pc, control_talk, extras, learnlocal,
                    quicklane, selflearn, stage)

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
import test_stage as ts  # noqa: E402

LEFT, RIGHT = (0, 0, 960, 1040), (960, 0, 1920, 1040)      # from the screen's corner
BOTH = {"left": "excel", "right": "brave"}


class Fake(ts.Fake):
    """A taskbar of 40 pixels on each screen; `refuse` keeps a window where it is, `least` is
    the smallest width it takes."""
    least: dict = {}

    def screens(self):
        return [dict(m, work=(*m["rect"][:3], 1040)) for m in super().screens()]

    def snap(self, hwnd, side, work):
        w = self.w(hwnd)
        self.did.append(("snap", hwnd, side))
        if w.hung:
            raise AssertionError("a hung window was asked to move")
        if not w.refuse:
            x, y, cx, cy = control_pc.half(work, side)
            cx = max(cx, self.least.get(hwnd, 0))
            self.place(hwnd, (x, y, x + cx, y + cy), False)
            self.did.pop()
        self.after()


def desk():
    return Fake(ts.Win(1, "brave.exe", "Some page - Brave", 2, zoomed=True),
                ts.Win(2, "claude.exe", "Claude", 1), ts.Win(3, "excel.exe", "Budget.xlsx - Excel", 1),
                ts.Win(4, "notepad.exe", "list.txt - Notepad", 3))


class Base(ts.Base):
    def setUp(self):
        super().setUp()
        self.use(desk())
        self.first = self.places()

    def at(self, hwnd):
        w = self.world.w(hwnd)
        return w.screen, w.off, w.zoomed

    def still(self):
        self.assertEqual(self.world.did, [])
        self.assertEqual(self.places(), self.first)


class Words(Base):
    def test_both_sides(self):
        for text in ("Put Excel on the left and Brave on the right.", "put Brave on the right and Excel on the left",
                     "Put Excel on the left, Brave on the right", "move Excel to the left and move Brave to the right",
                     "keep the Excel window on the left side and the browser on the right side",
                     "snap Excel left and Brave right", "Excel and Brave side by side",
                     "put Excel and Brave side by side", "show me Excel and Brave side by side please",
                     "Excel ko left mein aur Brave ko right mein rakho", "excel left me aur brave right me kar do",
                     "Excel aur Brave ko side by side laga do"):
            name, args = extras.match(text) or ("", {})
            self.assertEqual(name, "half_windows", text)
            self.assertEqual({k: v.replace("browser", "brave") for k, v in args.items()}, BOTH, text)

    def test_one_side_and_the_screen(self):
        for text, want in (
                ("put Brave on the left half", {"left": "brave"}),
                ("put Excel on the right half of the screen", {"right": "excel"}),
                ("put Brave on the left half of screen 2", {"left": "brave", "screen": "2"}),
                ("Brave ko screen 2 ke left half mein rakho", {"left": "brave", "screen": "2"}),
                ("put Excel on the left and Brave on the right on the third monitor", {**BOTH, "screen": "3"}),
                ("put Excel on the left half of the projector and Brave on the right half", {**BOTH, "screen": "projector"}),
                ("Excel and Brave side by side on screen 1", {**BOTH, "screen": "1"}),
                ("Excel aur Brave ko screen 1 pe side by side rakho", {**BOTH, "screen": "1"})):
            self.assertEqual(extras.match(text), ("half_windows", want), text)

    def test_other_words_are_left_alone(self):
        for text in ("put Excel on the left screen", "put Excel on the left", "put Excel on the left side screen",
                     "put Excel on the left screen and Brave on the right screen",
                     "put Excel on the left and Brave on the right screen",
                     "excel ko left screen pe aur brave ko right mein rakho",
                     "put Excel on the left and Brave on the left", "put this on the left and Brave on the right",
                     "put Excel on the left of screen 1 and Brave on the right of screen 2",
                     "put Excel on the left and Brave on the right and open Netflix",
                     "Excel, Brave and Claude side by side", "Excel on the left and Brave on the right",
                     "put the title on the left and the picture on the right",
                     "put the sauce on the left and the rice on the right",
                     "why did you put Excel on the left and Brave on the right", "side by side"):
            self.assertNotEqual((extras.match(text) or ("",))[0], "half_windows", text)

    def test_the_left_screen_is_still_a_screen(self):
        self.assertEqual(extras.match("put Notepad on the left screen"),
                         ("move_windows", {"which": "name", "name": "notepad", "screen": "left"}))

    def test_two_hearings(self):
        text = "put Excel on the left and Brave on the right"
        for alt in ("put Claude on the left and Brave on the right", "put Brave on the left and Excel on the right",
                    "put Excel on the left half", "put Excel on the left screen", "put this on the left and Brave on the right",
                    "put Excel on the left and Brave on the right of screen 2",
                    "put WhatsApp on the left and Brave on the right"):
            self.assertIs(stage.match(text, alt), False, alt)
            self.assertIsNone(extras.match(text, alt), alt)
            self.assertIsNone(extras.match(alt, text), alt)
        for alt in ("put axle on the left and brave on the right", "put Excel on the left and rave on the right",
                    "put excel on the left and the browser on the right"):
            self.assertEqual(extras.match(text, alt), ("half_windows", BOTH), alt)
        self.assertEqual(extras.match("put axle on the left and brave on the right", text), ("half_windows", BOTH))

    def test_a_rule_he_taught_wins(self):
        with mock.patch.object(brain, "taught_first", lambda *a: True):
            self.assertIsNone(extras.match("put Excel on the left and Brave on the right"))

    def test_open_with_a_closed_one_is_claudes(self):
        for text in ("open Spotify and Claude side by side", "kholo Spotify aur Claude side by side",
                     "Spotify aur Claude ko side by side kholo", "launch Spotify and Claude side by side",
                     "open Spotify and Claude side by side on screen 2"):
            self.assertIsNone(stage.match(text), text)
            self.assertIsNone(extras.match(text), text)
        said, bare = "open Spotify and Claude side by side", "Spotify and Claude side by side"
        self.assertIsNone(extras.match(said, bare))
        self.assertIsNone(extras.match(bare, said))
        self.assertEqual(extras.match("open Excel and Claude side by side"),       # both are open
                         ("half_windows", {"left": "excel", "right": "claude"}))
        self.still()

    def test_an_app_that_is_closed_is_still_an_app(self):
        with mock.patch.object(quicklane, "_NAMES", lambda: ("Audacity 4.0",)):
            self.assertEqual(self.say("put Audacity on the left half"),
                             "I couldn't find an open window called audacity. Nothing was moved.")
        self.assertIsNone(extras.match("put Audacity on the left half"))
        self.still()


class Moving(Base):
    def test_both_sides_on_the_left_ones_screen_and_back(self):
        self.assertEqual(self.say("put Excel on the left and Brave on the right"),
                         "Excel is on the left half and Brave is on the right half of screen 1.")
        self.assertEqual((self.at(3), self.at(1)), ((1, LEFT, False), (1, RIGHT, False)))
        self.assertEqual(self.world.fg, 1)                       # he was in Brave
        self.assertEqual(self.say("undo"), "Put 2 windows back.")
        self.assertEqual(self.places(), self.first)
        self.assertIsNone(extras.match("undo"))

    def test_named_screen(self):
        self.say("put Excel on the left and Brave on the right of screen 3")
        self.assertEqual((self.at(3), self.at(1)), ((3, LEFT, False), (3, RIGHT, False)))
        self.world.did = []
        now = self.places()
        self.assertIn("4 screens" if self.world.n == 4 else "3 screens", self.say("Excel and Brave side by side on screen 4"))
        self.assertEqual((self.world.did, self.places()), ([], now))

    def test_one_side_and_back_on_the_same_screen(self):
        self.assertEqual(self.say("put Brave on the left half"), "Brave is on the left half of screen 2.")
        self.assertEqual(self.at(1), (2, LEFT, False))
        self.assertEqual(self.say("undo that"), "Put 1 window back.")
        self.assertEqual(self.places(), self.first)

    def test_missing_app_moves_nothing(self):
        self.assertEqual(self.say("put Excel on the left and Spotify on the right"),
                         "I couldn't find an open window called spotify. Nothing was moved.")
        self.still()

    def test_two_matches_move_nothing(self):
        self.world.wins.append(ts.Win(9, "excel.exe", "Other.xlsx - Excel", 2))
        self.first = self.places()
        self.assertEqual(self.say("put Excel on the left and Brave on the right"),
                         "There are 2 open windows called excel. Nothing was moved.")
        self.still()

    def test_one_window_with_both_names(self):
        self.world.w(1).title = "YouTube - Brave"
        self.assertIn("the same Brave window", self.say("put YouTube on the left and Brave on the right"))
        self.still()

    def test_frozen_window_is_named(self):
        self.world.w(1).hung = True
        self.assertEqual(self.say("put Excel on the left and Brave on the right"),
                         "Excel is on the left half of screen 1. Brave didn't go to the right half.")
        self.assertEqual(self.at(1), self.first[1])
        self.assertEqual(self.say("undo"), "Put 1 window back.")
        self.assertEqual(self.places(), self.first)

    def test_refused_and_too_wide(self):
        self.world.w(3).refuse, self.world.least = True, {1: 1300}
        self.assertEqual(self.say("put Excel on the left and Brave on the right"),
                         "Excel didn't go to the left half. Brave didn't go to the right half.")
        self.assertEqual(self.at(1)[0], 1)                       # it did move, so undo knows it
        self.world.w(1).screen = 1
        self.assertEqual(self.say("undo"), "Put 1 window back.")
        self.assertEqual(self.places(), self.first)

    def test_undo_leaves_the_one_he_moved(self):
        for change in (lambda w: setattr(w, "off", (300, 200, 900, 700)), lambda w: setattr(w, "screen", 3)):
            self.use(desk())
            self.say("put Excel on the left and Brave on the right")
            change(self.world.w(3))
            his = self.at(3)
            self.assertEqual(self.say("undo"), "Put 1 window back. Excel changed since: left alone.")
            self.assertEqual((self.at(3), self.at(1)), (his, self.first[1]))

    def test_undo_that_did_not_work_is_said(self):
        self.say("put Brave on the left half")
        self.world.place = lambda *a: None
        self.assertEqual(self.say("undo"), "Nothing was put back. Brave didn't move.")

    def test_saying_it_twice_keeps_the_first_place(self):
        for _ in range(2):
            self.assertIn("Brave is on the right half", self.say("put Excel on the left and Brave on the right"))
        self.say("undo")
        self.assertEqual(self.places(), self.first)

    def test_games_and_shows(self):
        self.world.wins.append(ts.Win(9, "somegame.exe", "Some Game", 1, full=True))
        self.first = self.places()
        words = "put Excel on the left and Brave on the right"
        self.assertEqual(self.say(words), "Somegame is full screen on screen 1, so I changed nothing.")
        self.world.fg = 9
        self.assertEqual(self.say(words + " of screen 2"), "Somegame is full screen in front, so I changed nothing.")
        self.world.wins.pop()
        self.world.fg, self.world.w(1).full = 1, True
        self.first = self.places()
        self.assertEqual(self.say(words), "Brave: full screen or a game, so I changed nothing.")
        self.still()

    def test_terminate_half_way(self):
        self.world.after = lambda: setattr(self, "cancel", True)
        self.assertEqual(self.say("put Excel on the left and Brave on the right"),
                         "Stopped: 1 of 2 windows moved. Say undo to put them back.")
        self.cancel = False
        self.assertEqual(self.say("undo"), "Put 1 window back.")
        self.assertEqual(self.places(), self.first)


class Lists(Base):
    def test_listed_everywhere(self):
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.stage"], stage.ACTIONS)
        self.assertIn("half_windows", learnlocal.NEVER_LOCAL)
        self.assertIn("half_windows", selflearn.NEVER)
        self.assertIn("half_windows", control_talk.TO_CLAUDE)
        self.assertEqual(control_gate.TOOLS["half_windows"], control_gate.UNDOABLE)

    def test_the_card(self):
        card = next(c for c in stage.COMMANDS if c["action"] == "half_windows")
        for text in card["say"]:
            self.assertEqual((extras.match(text) or ("",))[0], "half_windows", text)

    def test_claude_is_not_told(self):
        from jarvis import tools
        self.assertNotIn("half_windows", {s["name"] for s in tools.SPECS})


if __name__ == "__main__":
    unittest.main()
