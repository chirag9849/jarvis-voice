"""jarvis.stage: every window and any window by name. Fakes only: never his real windows or
screens."""
from __future__ import annotations

import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import brain, control, extras, habits, quicklane, selflearn, stage, tools

class Win:
    def __init__(self, hwnd, exe, title, screen, zoomed=False, full=False, mini=False, refuse=False,
                 hung=False):
        self.hwnd, self.exe, self.title, self.screen = hwnd, exe, title, screen
        self.zoomed, self.full, self.mini, self.refuse, self.hung = zoomed, full, mini, refuse, hung
        self.pid, self.off = hwnd * 10, (100, 50, 900, 650)     # place from its screen's corner


class Fake(stage._World):
    """Three screens; the windows topmost first. Every change is in `did`."""

    def __init__(self, *wins, main=2):
        self.wins, self.n, self.main_now = list(wins), 3, main
        self.t, self.did, self.fg = 1000.0, [], wins[0].hwnd if wins else 0
        self.after = lambda: None
        self.lag, self.due, self.owned = 0.0, {}, {}

    clock = lambda self: self.t

    def sleep(self, s):
        self.t += s

    def w(self, hwnd):
        return next(w for w in self.wins if w.hwnd == hwnd)

    def rows(self):
        from jarvis import livestate as ls
        return [stage.Row(w.hwnd, w.pid, w.exe, "" if ls._private(w.exe, w.title) else w.title,
                          ls._app_name(w.exe, "")) for w in self.wins if not w.mini]

    def screens(self):
        left = {n: (n - self.main_now) * 2000 for n in range(1, self.n + 1)}
        return [{"number": n, "rect": (x, 0, x + 1920, 1080), "primary": n == self.main_now,
                 "name": "projector" if n == 3 else ""} for n, x in left.items()]

    def screen_of(self, hwnd, mons):
        if hwnd in self.owned:
            return self.owned[hwnd][1]
        w = self.w(hwnd)
        if hwnd in self.due and self.t >= self.due[hwnd][0]:
            w.screen = self.due.pop(hwnd)[1]
        return w.screen

    def dialogs(self, owners):
        return [(h, o) for h, (o, _) in self.owned.items() if o in owners]

    def same(self, hwnd, pid, exe):
        return any(w.hwnd == hwnd and w.pid == pid and w.exe == exe and not w.mini for w in self.wins)

    def full(self, hwnd):
        return self.w(hwnd).full

    def zoomed(self, hwnd):
        return self.w(hwnd).zoomed

    def hung(self, hwnd):
        return self.w(hwnd).hung

    def _x(self, n):
        return self.screens()[n - 1]["rect"][0]

    def rect(self, hwnd):
        w = self.w(hwnd)
        x = self._x(w.screen)
        return (w.off[0] + x, w.off[1], w.off[2] + x, w.off[3])

    def move(self, hwnd, number, front):
        w = self.w(hwnd)
        self.did.append(("move", hwnd, number))
        if w.hung:
            raise AssertionError("a hung window was asked to move")
        if self.lag:
            self.due[hwnd] = (self.t + self.lag, number)
        elif not w.refuse:
            w.screen, w.off = number, (560, 200, 1360, 800)
            if front:
                self.fg = hwnd
        self.after()

    def place(self, hwnd, rect, zoomed):
        w = self.w(hwnd)
        self.did.append(("place", hwnd))
        w.screen = next(m["number"] for m in self.screens() if m["rect"][0] <= rect[0] < m["rect"][2])
        x = self._x(w.screen)
        w.off, w.zoomed = (rect[0] - x, rect[1], rect[2] - x, rect[3]), zoomed

    def foreground(self):
        return self.fg

    def bring_up(self, hwnd):
        self.fg = hwnd
        return True

    def game(self, r):
        return r.exe == "windowed.exe"


def desk(**kw):
    """5 windows on 3 screens, one of them there already."""
    return Fake(Win(1, "brave.exe", "Some page - Brave", 2, zoomed=True), Win(2, "claude.exe", "Claude", 1),
                Win(3, "audacity.exe", "Audacity", 2), Win(4, "steam.exe", "Steam", 3),
                Win(5, "cloudflare warp.exe", "Cloudflare WARP", 1), **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.cancel = False
        self.app = SimpleNamespace(_last_cmd=None)
        self.hooks = SimpleNamespace(cancelled=lambda: self.cancel, app=self.app)
        for p in (mock.patch.object(extras, "_on", True),
                  mock.patch.object(extras, "MODULES", ("wincontrol", "stage", "pccontrol")),
                  mock.patch.object(quicklane, "_ON", True) if hasattr(quicklane, "_ON") else
                  mock.patch.object(quicklane, "enabled", lambda: True),
                  mock.patch.object(brain, "taught_first", lambda *a: False),
                  mock.patch.object(habits, "enabled", lambda: False),
                  mock.patch.object(selflearn, "enabled", lambda: False)):
            p.start()
            self.addCleanup(p.stop)
        stage.enable({}, hooks=self.hooks)
        self.addCleanup(stage.stop)
        self.use(desk())

    def use(self, world):
        p = mock.patch.object(stage, "WORLD", world)
        p.start()
        self.addCleanup(p.stop)
        self.world = world
        return world

    def say(self, text, alt=None):
        """What the feature lane does with these words, run."""
        hit = extras.match(text, alt)
        self.assertIsNotNone(hit, text)
        return stage.plan(*hit).run()

    def places(self):
        return {w.hwnd: (w.screen, w.off, w.zoomed) for w in self.world.wins}


ALL3 = ("move_windows", {"which": "all", "screen": "3"})


class Words(Base):
    def test_his_real_requests(self):
        for text, alt in (
                ("Shift everything to third monitor.", "shift everything to cloud monitor"),
                ("Just everything to third monitor.", "gifts everything to third monitor"),
                ("Shift everything to the third monitor.", "shif everything to third order"),
                ("Shift Everyday into third monitor.", "shift-up taking the third monitor"),
                ("Move all my windows to screen 3", None), ("put every window on the third screen", None),
                ("bring everything to the third one", None), ("shif everything to third", None),
                ("everything to cloud monitor", "shift everything to third monitor")):
            self.assertEqual(extras.match(text, alt), ALL3, text)

    def test_other_words_are_left_alone(self):
        for text in ("do everything in the third monitor", "close everything", "play everything",
                     "close everything on the third monitor", "I am saying do everything in the third monitor",
                     "shift everything", "move everything to all screens", "move everything to the monitor",
                     "shift everything to the main monitor", "move everything on screen 1 to screen 3",
                     "shift everything to the third monitor and open Netflix", "shift it to the third monitor",
                     "move this tab to the third monitor", "move both Chrome tabs to the third monitor",
                     "shift the video to the third monitor", "put the song on screen 2",
                     "make third monitor my primary monitor", "move the Downloads folder to screen 2",
                     "shift Blender to the third monitor", "undo", "put everything back",
                     "big screen", "back to desk", "move both Audacity windows to the third monitor"):
            self.assertNotIn((extras.match(text) or ("",))[0], stage.ACTIONS, text)

    def test_hearings_that_ask_for_different_things(self):
        for text, alt in (
                ("shift everything to the third monitor", "shift everything to the second monitor"),
                ("shift Audacity to the third monitor", "shift Audacity to the first monitor"),
                ("shift Brave to the third monitor", "shift everything to the third monitor"),
                ("shift everything to the third monitor", "shift Brave to the third monitor"),
                ("shift everything to the third monitor", "shift it to the third monitor"),
                ("shift everything to the main monitor", "shift everything to the third monitor")):
            self.assertIsNone(extras.match(text, alt), (text, alt))

    def test_open_on_a_screen_moves_the_one_open_window(self):
        for text, alt, name, screen in (("Open Audacity in third monitor.", None, "audacity", "3"),
                                        ("open Audacity on the third screen", "open audacity", "audacity", "3"),
                                        ("open Audacity on screen 1", "move Audacity to screen 1", "audacity", "1")):
            self.assertEqual(stage.match(text, alt),
                             ("move_windows", {"which": "name", "name": name, "screen": screen}), text)

    def test_open_on_a_screen_stays_as_it_was_otherwise(self):
        for text in ("open Blender in the third monitor", "open the file I sent Rohan on the third monitor",
                     "open Claude and type hello in the second monitor", "open it on the third monitor",
                     "open Some on the third monitor", "open Audacity on the third monitor and play it",
                     "open Audacity on my phone", "open Audacity"):
            self.assertIsNone(stage.match(text), text)
        self.use(Fake(Win(1, "audacity.exe", "Audacity", 2), Win(2, "audacity.exe", "Audacity", 1)))
        self.assertIsNone(stage.match("open Audacity on the third monitor"))
        self.use(desk())
        self.assertFalse(stage.match("open Audacity on the third monitor", "open Audacity on the first monitor"))
        with mock.patch.object(habits, "enabled", lambda: True), \
                mock.patch.object(habits, "decide", lambda *a, **k: ("open_app", {})):
            self.assertFalse(stage.match("open Audacity on the third monitor"))

    def test_by_name(self):
        for text, name in (("shift Audacity to the third monitor", "audacity"),
                           ("move the cloud flare app to screen 3", "cloud flare")):
            self.assertEqual(extras.match(text), ("move_windows", {"which": "name", "name": name,
                                                                   "screen": "3"}))
        # quicklane's and habits' own apps keep their way
        self.assertIsNone(extras.match("shift Brave to the third monitor"))
        with mock.patch.object(habits, "enabled", lambda: True), \
                mock.patch.object(habits, "decide", lambda *a, **k: ("window", {})):
            self.assertIsNone(extras.match("shift Audacity to the third monitor"))
        # "cloud" is his habit for the Claude app: not the same window as Cloudflare
        with mock.patch.object(habits, "enabled", lambda: True), mock.patch.object(
                habits, "decide", lambda t, a=None: ("window", {}) if "cloud to" in t else None):
            self.assertIsNone(extras.match("shift Cloudflare to the third monitor",
                                           "shift cloud to the third monitor"))
        # two that fit: which one is Claude's to say
        self.world.wins.append(Win(6, "obs64.exe", "Audacity help", 1))
        self.assertIsNotNone(extras.match("shift Audacity to the third monitor"))     # the program wins
        self.world.wins.append(Win(7, "audacity.exe", "Take 2", 1))
        self.assertIsNone(extras.match("shift Audacity to the third monitor"))

    def test_minimised_window_by_name_is_claudes(self):
        self.world.w(3).mini = True
        self.assertIsNone(extras.match("shift Audacity to the third monitor"))

    def test_off(self):
        stage.stop()
        self.assertIsNone(extras.match("shift everything to the third monitor"))


class Moving(Base):
    def test_all_and_back(self):
        before = self.places()
        self.assertEqual(self.say("shift everything to the third monitor"), "Moved 4 windows to screen 3.")
        self.assertEqual({w.screen for w in self.world.wins}, {3})
        self.assertTrue(self.world.w(1).zoomed)
        self.assertEqual([d[1] for d in self.world.did], [5, 3, 2, 1])        # bottom up
        self.assertEqual(self.world.fg, 1)
        self.assertEqual(self.say("undo"), "Put 4 windows back.")
        self.assertEqual(self.places(), before)
        self.assertIsNone(extras.match("undo"))                               # only once

    def test_already_there(self):
        for w in self.world.wins:
            w.screen = 3
        self.assertEqual(self.say("shift everything to the third monitor"),
                         "Everything is already on screen 3.")

    def test_no_such_screen(self):
        self.assertEqual(self.say("shift everything to the fourth monitor"),
                         "You have 3 screens: say 1 to 3.")
        self.assertEqual(self.world.did, [])

    def test_refused_and_hung_are_named(self):
        self.world.w(2).refuse = self.world.w(4).refuse = True
        self.world.w(5).hung = True
        said = self.say("shift everything to the third monitor")
        self.assertEqual(said, "Moved 2 windows to screen 3. Cloudflare Warp and Claude didn't move.")

    def test_an_administrator_window_says_why(self):
        # 2026-12-25 13:02: "Task Manager didn't move." twice, and never why.
        self.world.w(2).refuse = self.world.w(4).refuse = True
        self.world.w(5).hung = True
        admin = next(r.hwnd for r in stage.WORLD.rows() if r.app == "Cloudflare Warp")
        with mock.patch.object(control, "as_admin", lambda hwnd: hwnd == admin):
            said = self.say("shift everything to the third monitor")
        self.assertIn("Cloudflare Warp runs as administrator, so Windows doesn't let me move it.", said)
        self.assertIn("Claude didn't move.", said)

    def test_minimised_and_private(self):
        self.world.w(3).mini = True
        self.world.w(1).title = "Secret thing - Brave (Private)"
        self.world.w(1).refuse = True
        self.assertIsNone(extras.match("shift secret thing to the third monitor"))
        with self.assertLogs("jarvis", "DEBUG") as logs:
            stage.log.debug("x")
            said = self.say("shift everything to the third monitor")
        self.assertEqual(said, "Moved 2 windows to screen 3. Brave didn't move.")
        self.assertNotIn("ecret", " ".join(logs.output))
        self.assertEqual(self.world.w(3).screen, 2)

    def test_games(self):
        self.world.wins.append(Win(9, "somegame.exe", "Some Game", 1, full=True))
        self.assertEqual(self.say("shift everything to the third monitor"),
                         "Moved 4 windows to screen 3. I left Somegame alone: full screen or a game.")
        self.assertEqual(self.say("shift somegame to the third monitor"),
                         "I left Somegame alone: full screen or a game.")
        self.world.fg, self.world.did = 9, []
        for words in ("shift everything to the first monitor", "shift Audacity to the first monitor"):
            self.assertIn("is full screen in front, so I changed nothing", self.say(words))
        self.assertEqual(self.world.did, [])

    def test_game_in_a_window(self):
        self.world.wins.append(Win(9, "windowed.exe", "A Game", 1))
        self.assertIn("I left Windowed alone", self.say("shift everything to the third monitor"))
        self.assertEqual(self.world.w(9).screen, 1)
        row = stage.Row(1, 1, "game.exe", "Some Game 2", "Game")
        for playing, name, want in ((True, "Some Game 2", True), (False, "Some Game 2", False),
                                    (True, "Other Game", False)):
            with mock.patch("jarvis.games.is_playing", lambda: playing), \
                    mock.patch("jarvis.games.gpu_game", lambda: name):
                self.assertEqual(stage._World().game(row), want)

    def test_full_screen_browser_moves(self):
        self.world.w(1).full = True
        self.assertEqual(self.say("shift everything to the third monitor"), "Moved 4 windows to screen 3.")

    def test_terminate_half_way(self):
        def after():
            self.cancel = len(self.world.did) == 2
        self.world.after = after
        said = self.say("shift everything to the third monitor")
        self.assertEqual(said, "Stopped: 2 of 4 windows moved. Say undo to put them back.")
        self.assertEqual([w.screen for w in self.world.wins], [2, 1, 3, 3, 3])
        self.cancel = False
        self.assertEqual(self.say("undo that"), "Put 2 windows back.")

    def test_back_leaves_what_changed_since(self):
        self.say("shift everything to the third monitor")
        self.world.w(2).screen = 2                     # he moved it himself
        self.world.w(3).pid = 77                       # the handle belongs to another program now
        self.world.w(5).mini = True
        self.world.did = []
        said = self.say("put everything back")
        self.assertEqual(said, "Put 1 window back. Cloudflare Warp, Audacity and Claude changed since: "
                               "left alone.")
        self.assertEqual(self.world.did, [("place", 1)])

    def test_undo_is_only_about_the_last_thing(self):
        self.say("shift everything to the third monitor")
        self.app._last_cmd = {"tool": "volume", "at": self.world.t + 5}
        self.assertIsNone(extras.match("undo"))
        self.app._last_cmd = {"tool": "move_windows", "at": self.world.t + 5}
        self.assertIsNotNone(extras.match("undo"))
        self.world.t += stage.UNDO_S + 1
        self.assertIsNone(extras.match("undo"))

    def test_never_asks_claude_again(self):
        for w in self.world.wins:
            w.refuse = True
        self.assertNotIsInstance(self.say("shift everything to the third monitor"), tools.Failed)


class Safety(Base):
    """The review of 25 Dec."""

    def test_dj_programs_stay_for_everything(self):
        for exe in ("rekordbox.exe", "ravescreen.exe"):
            self.use(desk()).wins.append(Win(9, exe, "Deck", 2, zoomed=True))
            said = self.say("shift everything to the third monitor")
            self.assertEqual(self.world.w(9).screen, 2)
            self.assertEqual(said, f"Moved 4 windows to screen 3. I left {exe[:-4].title()} alone: a DJ program.")
        self.assertEqual(self.say(f"shift ravescreen to the third monitor"), "Moved Ravescreen to screen 3.")

    def test_nothing_is_raised_over_a_full_screen_show(self):
        self.world.wins.append(Win(9, "show.exe", "Show", 3, full=True))
        for words in ("shift everything to the third monitor", "shift Audacity to the third monitor"):
            self.assertEqual(self.say(words), "Show is full screen on screen 3, so I changed nothing.")
        self.assertEqual(self.world.did, [])

    def test_undo_not_over_a_show_that_started_since(self):
        self.say("shift everything to the third monitor")
        self.world.wins.append(Win(9, "show.exe", "Show", 1, full=True))
        self.world.did = []
        self.assertEqual(self.say("undo"), "Show is full screen on screen 1, so I changed nothing.")
        self.assertEqual(self.world.did, [])
        self.world.wins.pop()
        self.assertEqual(self.say("undo"), "Put 4 windows back.")

    def test_a_slow_window_is_waited_for(self):
        self.world.lag = 0.8
        self.assertEqual(self.say("shift everything to the third monitor"), "Moved 4 windows to screen 3.")

    def test_a_confirmed_action_takes_undo(self):
        from tests.test_stress_helpers import make_app
        with tempfile.TemporaryDirectory() as d:
            a = make_app(d)
            a._last_cmd = None
            self.hooks.app = a
            self.say("shift everything to the third monitor")
            self.world.t = stage._last["at"]
            a._run_confirmed("allowed allowed", "tell Riya late",
                             tools.Confirm('Send "late" to Riya?', lambda: None, "send"), {}, {})
            self.assertIsNone(extras.match("undo"))

    def test_a_dialog_left_behind_is_named(self):
        self.world.owned = {90: (3, 2)}                  # a Save dialog of Audacity, on screen 2
        self.assertEqual(self.say("shift everything to the third monitor"),
                         "Moved 4 windows to screen 3. A dialog of Audacity stayed behind.")


class Real(unittest.TestCase):
    """The real calls, over a fake user32: a frozen program can't hold Jarvis."""

    def setUp(self):
        u = self.u = mock.MagicMock()
        u.zoomed, u.frozen, u.size, u.there = 1, False, [960, 1040], False
        u.IsZoomed.side_effect = lambda h: u.zoomed
        u.IsHungAppWindow.return_value = u.IsIconic.return_value = 0
        u.SendMessageTimeoutW.side_effect = lambda *a: 0 if u.frozen else 1

        def show(h, cmd):
            if not u.frozen:
                u.zoomed = int(cmd == 3)

        def rect(h, ref):
            ref._obj.left, ref._obj.top, ref._obj.right, ref._obj.bottom = 0, 0, *u.size

        def pos(h, z, x, y, w, ht, flags):               # 100% -> 125%: the program rescales itself once
            if not flags & 0x0002 and not u.frozen:
                moved = u.there
                u.there, u.size = True, [w, ht] if moved else [w * 5 // 4, ht * 5 // 4]

        u.ShowWindow.side_effect = u.ShowWindowAsync.side_effect = show
        u.GetWindowRect.side_effect = rect
        u.SetWindowPos.side_effect = pos
        mons = [{"number": n, "work": (0, 0, 1920, 1040), "rect": (0, 0, 1920, 1080)} for n in (1, 2)]
        for p in (mock.patch.object(control, "user32", u), mock.patch("ctypes.windll", mock.MagicMock(user32=u)),
                  mock.patch.object(control, "monitors", lambda: mons),
                  mock.patch.object(control, "monitor_of", lambda *a: 1),
                  mock.patch.object(control, "_is_full", lambda h: False),
                  mock.patch.object(control, "_exe", lambda h: "x.exe"),
                  mock.patch.object(control, "bring_to_front"),
                  mock.patch.object(control.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)

    def flags(self):
        return [c.args[-1] for c in self.u.SetWindowPos.call_args_list]

    def test_stage_moves_never_wait_on_the_program(self):
        stage._World().move(5, 2, False)
        self.u.ShowWindow.assert_not_called()
        self.assertEqual([c.args for c in self.u.ShowWindowAsync.call_args_list], [(5, 9), (5, 3)])
        self.assertTrue(all(f & 0x4000 for f in self.flags()), self.flags())

    def test_control_modes_own_moves_are_as_before(self):
        control.move_to_monitor(5, 2)
        self.u.ShowWindowAsync.assert_not_called()
        self.assertEqual(self.flags(), [0x0004 | 0x0010])

    def test_frozen_maximised_window_is_not_positioned(self):
        self.u.frozen = True
        stage._World().move(5, 2, False)
        self.u.SetWindowPos.assert_not_called()
        self.assertEqual(self.u.ShowWindowAsync.call_args.args, (5, 3))     # stays maximised when it wakes

    def test_half_snapped_window_fits_the_125_percent_screen(self):
        self.u.zoomed = 0
        stage._World().move(5, 2, False)
        self.assertEqual(self.u.size, [960, 1040])

    def test_put_back_never_waits_either(self):
        stage._World().place(5, (0, 0, 800, 600), True)
        self.u.ShowWindow.assert_not_called()
        self.assertEqual([c.args for c in self.u.ShowWindowAsync.call_args_list], [(5, 9), (5, 3)])
        self.assertEqual(self.flags(), [0x4014, 0x4014])

    def test_dialogs_of_the_moved_windows(self):
        w = mock.MagicMock()
        w.windows.return_value = [(90, 1, "Save as"), (91, 1, "Palette"), (92, 2, "Other")]
        w.owner.side_effect = {90: 3, 91: 3, 92: 0}.get
        w.ex_style.side_effect = {90: 0, 91: 0x80, 92: 0}.get
        with mock.patch("jarvis.livestate.WORLD", w):
            self.assertEqual(stage._World().dialogs({3}), [(90, 3)])

    def test_not_answering_counts_as_hung(self):
        self.assertFalse(stage._World().hung(5))
        self.u.frozen = True
        self.assertTrue(stage._World().hung(5))


class Rows(unittest.TestCase):
    """The real list, over livestate's fake world."""

    def test_filter(self):
        try:
            from tests.test_livestate import FakeLS, FakeWorld
        except ImportError:
            from test_livestate import FakeLS, FakeWorld
        wc = FakeWorld()
        wc.wins = [(1, 11, "Page - Brave"), (2, 12, "Hidden - Brave (Private)"), (3, 13, "Small"),
                   (4, wc.me, "Jarvis"), (5, 15, "Jarvis box"), (6, 16, "Program Manager"),
                   (7, 17, "A tool")]
        wc.exes = {11: "brave.exe", 12: "brave.exe", 13: "vlc.exe", 15: "pythonw.exe",
                   16: "explorer.exe", 17: "tool.exe"}
        wc.classes = {6: "Progman"}
        world = FakeLS(wc)
        world.mini, world.ex = {3}, {7: 0x80}
        with mock.patch("jarvis.livestate.WORLD", world):
            rows = stage._World().rows()
        self.assertEqual([(r.hwnd, r.title, r.app) for r in rows],
                         [(1, "Page - Brave", "Brave"), (2, "", "Brave")])


class Control(unittest.TestCase):
    """control.move_to_monitor(front=False) never takes the keyboard."""

    def test_front(self):
        u = mock.MagicMock()
        u.IsZoomed.return_value, u.IsIconic.return_value = 1, 0
        mons = [{"number": n, "work": (0, 0, 1920, 1040), "rect": (0, 0, 1920, 1080)} for n in (1, 2)]
        for front in (True, False):
            u.reset_mock()
            with mock.patch.object(control, "user32", u), mock.patch.object(control, "monitors", lambda: mons), \
                    mock.patch.object(control, "monitor_of", lambda *a: 1), \
                    mock.patch.object(control, "_is_full", lambda h: False), \
                    mock.patch.object(control, "_exe", lambda h: "x.exe"), \
                    mock.patch.object(control, "bring_to_front") as up, \
                    mock.patch.object(control.time, "sleep"):
                control.move_to_monitor(5, 2, **({} if front else {"front": False}))
            self.assertEqual(up.called, front)
            self.assertEqual([c.args for c in u.ShowWindow.call_args_list], [(5, 9), (5, 3)])


if __name__ == "__main__":
    unittest.main()
