"""Moves between screens, screens that are off, the main display, a speaker that sleeps and a late
media list (25 Dec 2026). Fakes only: no real window, screen or sound."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis import control, livestate, media, pace, pcaudio, pccontrol, stage, tg_buttons, tools
from jarvis.confirm import _PROBLEM
from jarvis.media import Session
from test_primary_monitor import Screens

RATES = {1: 144, 2: 240, 3: 60}


class Desk:
    """user32 for one window on three 1920 px screens; time runs only in sleep()."""

    def __init__(self, screen=1, zoomed=False, scale=None, full=False, bar=True, late=0.0):
        self.t, self.slept, self.did = 0.0, 0.0, []
        self.zoomed, self.small, self.full, self.bar = zoomed, False, full, bar
        self.scale, self.late, self.due = scale or {}, late, None
        self.box = [100, 100, 1060, 740]                    # its normal place
        self.go(screen)

    def go(self, n):
        w, x = self.box[2] - self.box[0], (n - 1) * 1920 + 100
        self.box[0], self.box[2] = x, x + w

    @property
    def screen(self):
        return 1 + self.box[0] // 1920

    def sleep(self, s):
        self.t += s
        self.slept += s
        if self.due and self.t >= self.due[0]:
            self.box, self.due = self.due[1], None

    def IsIconic(self, h):
        return int(self.small)

    def IsZoomed(self, h):
        return int(self.zoomed and not self.full)

    def monotonic(self):
        return self.t

    def GetForegroundWindow(self):
        return 5

    def GetAncestor(self, h, how):
        return h

    def ShowWindow(self, h, cmd):
        self.did.append(cmd)
        self.zoomed = cmd == 3
        self.maxed_on = self.screen if cmd == 3 else None

    def GetWindowRect(self, h, ref):
        r, x = ref._obj, (self.screen - 1) * 1920
        r.left, r.top, r.right, r.bottom = (x, 0, x + 1920, 1080) if self.full else \
            (x - 8, -8, x + 1928, 1088 if not self.bar else 1048) if self.zoomed else self.box
        return 1

    def MonitorFromWindow(self, h, how):
        return self.screen

    def GetMonitorInfoW(self, mon, ref):
        x, m = (mon - 1) * 1920, ref._obj.rcMonitor
        m.left, m.top, m.right, m.bottom = x, 0, x + 1920, 1080
        return 1

    def SetWindowPos(self, h, after, x, y, w, ht, flags):
        if flags & 0x0002:
            return 1
        was, now = self.screen, 1 + x // 1920
        k = self.scale.get(now, 1) / self.scale.get(was, 1)      # the program rescales itself once
        box = [x, y, x + int(w * k), y + int(ht * k)]
        if self.late:
            self.due = (self.t + self.late, box)
        else:
            self.box = box
        return 1

    def monitors(self):
        return [{"number": n, "handle": n, "rect": ((n - 1) * 1920, 0, n * 1920, 1080), "primary": n == 2,
                 "device": f"D{n}", "work": ((n - 1) * 1920, 0, n * 1920, 1040)} for n in (1, 2, 3)]


class World:
    """stage's real calls, over the same window."""

    def __init__(self, desk, game=False, hung=0, exe="vlc.exe"):
        self.desk, self.is_game, self.is_hung, self.exe, self.ups = desk, game, hung, exe, []

    screens = lambda self: self.desk.monitors()
    screen_of = lambda self, h, mons: self.desk.screen
    row = lambda self, h: stage.Row(h, 50, self.exe, "", "VLC")
    rows = lambda self: [self.row(5)]
    game = lambda self, r: self.is_game

    def hung(self, h):
        """No answer to the first `hung` looks; each takes half a second."""
        self.is_hung -= 1
        self.desk.sleep(0.5 if self.is_hung >= 0 else 0)
        return self.is_hung >= 0

    def bring_up(self, h):
        raise AssertionError("minimised and restored")


class Base(unittest.TestCase):
    def patch(self, *a, **kw):
        p = mock.patch.object(*a, **kw)
        p.start()
        self.addCleanup(p.stop)

    def use(self, desk, exe="vlc.exe", world=None):
        self.world = world or World(desk)
        self.patch(control, "user32", desk)
        self.patch(control, "monitors", desk.monitors)
        self.patch(control, "_exe", lambda h: exe)
        self.patch(control, "_title", lambda h: "")
        self.patch(control, "find_window", lambda app: 5)
        self.patch(control, "bring_to_front", lambda h: self.world.ups.append(h) or True)
        self.patch(control, "time", SimpleNamespace(sleep=desk.sleep, monotonic=desk.monotonic))
        self.patch(stage, "WORLD", self.world)
        return desk


class Moving(Base):
    def test_a_maximised_window_has_no_fixed_wait(self):
        d = self.use(Desk(zoomed=True))
        self.assertIsNone(control.window("move", "vlc", 3))
        self.assertEqual((d.screen, d.zoomed, d.did), (3, True, [9, 3]))
        self.assertLess(d.slept, 0.05)                       # was 0.25 s, always

    def test_it_is_maximised_only_once_it_is_there(self):
        d = self.use(Desk(zoomed=True, late=0.3))
        self.assertIsNone(control.window("move", "vlc", 3))
        self.assertEqual((d.screen, d.maxed_on), (3, 3))

    def test_a_snapped_window_keeps_its_size_on_a_screen_of_another_scale(self):
        d = self.use(Desk(scale={3: 1.25}))
        d.box = [0, 0, 960, 1040]                            # snapped left on screen 1
        self.assertIsNone(control.window("move", "vlc", 3))
        self.assertEqual((d.screen, d.box[2] - d.box[0], d.box[3] - d.box[1]), (3, 960, 1040))

    def test_there_already_is_said_and_brought_up(self):
        self.use(Desk(screen=3))
        self.assertEqual(control.window("move", "vlc", 3), "VLC is already on screen 3.")
        self.assertEqual(self.world.ups, [5])

    def test_a_game_or_a_frozen_program_is_left(self):
        for kw, words in (({"game": True, "exe": "cs2.exe"}, "game"), ({"hung": 99}, "didn't move")):
            d = Desk()
            self.use(d, world=World(d, **kw))
            self.assertIn(words, control.window("move", "vlc", 3))
            self.assertEqual((d.screen, d.did), (1, []))
            self.assertLessEqual(d.t, 3.01)

    def test_a_program_that_is_still_loading_is_waited_for(self):
        d = Desk()
        self.use(d, world=World(d, hung=4))
        self.assertIsNone(control.window("move", "vlc", 3))
        self.assertEqual(d.screen, 3)

    def test_a_film_about_the_game_is_no_game(self):
        for exe in ("vlc.exe", next(iter(livestate.BROWSER_EXES))):
            d = Desk()
            self.use(d, world=World(d, game=True, exe=exe))
            self.assertIsNone(control.window("move", "vlc", 3), exe)
            self.assertEqual(d.screen, 3)

    def test_the_top_window_is_the_one_he_means(self):
        class Two(World):
            at = {5: 3, 6: 1}
            rows = lambda self: [self.row(5), self.row(6)]
            screen_of = lambda self, h, mons: self.at[h]
        d = Desk(screen=3)
        self.use(d, world=Two(d))
        with mock.patch.object(control, "move_to_monitor", side_effect=AssertionError("over the film")):
            self.assertEqual(control.window("move", "vlc", 3), "VLC is already on screen 3.")

    def test_opening_something_never_moves_the_game_in_front(self):
        d = Desk()
        d.GetClassNameW = lambda h, buf, n: 0
        self.use(d, world=World(d, game=True, exe="cs2.exe"))
        self.assertRegex(control.move_front_to(3, 0), _PROBLEM)
        self.assertEqual(d.screen, 1)

    def test_by_its_id_there_already_is_not_moved(self):
        self.use(Desk(screen=3))
        wc = mock.Mock()
        wc.foreground.return_value, wc.exe_of.return_value, wc.windows.return_value = 5, "vlc.exe", []
        self.assertEqual(livestate.window_op("move", monitor=3, world=livestate._World(), wc=wc),
                         "VLC is already on screen 3.")


class FullScreen(Base):
    def video(self, comes_back=True):
        d = self.use(Desk(full=True))
        self.keys = []

        def keys(app, action):
            self.keys.append(action)
            d.full = action == "full_screen" and comes_back
        self.patch(control, "app_control", keys)
        return d, control.window("move", "vlc", 3)

    def test_goes_over_and_comes_back_full_screen(self):
        d, said = self.video()
        self.assertIsNone(said)
        self.assertEqual((d.screen, d.full, self.keys), (3, True, ["exit_full_screen", "full_screen"]))
        self.assertLess(d.slept, 0.3)                        # was 0.8 s, always

    def test_waits_until_it_really_left(self):
        d = self.use(Desk(full=True))
        moved, real = [], control.user32.SetWindowPos

        def place(h, after, x, y, w, ht, flags):
            if not flags & 0x0002:
                moved.append(d.full)
            return real(h, after, x, y, w, ht, flags)

        def sleep(s, real=d.sleep):
            real(s)
            d.full = d.full and d.t < 0.3                    # F11 takes a moment
        self.patch(d, "SetWindowPos", place)
        self.patch(control.time, "sleep", sleep)
        self.patch(control, "app_control", lambda app, action: setattr(d, "full", True))
        control.window("move", "vlc", 3)
        self.assertTrue(moved)
        self.assertNotIn(True, moved)

    def test_told_when_it_did_not_come_back(self):
        d, said = self.video(comes_back=False)
        self.assertEqual(d.screen, 3)
        self.assertRegex(said, _PROBLEM)
        self.assertIn("full screen", said)

    def test_maximised_without_a_taskbar_is_not_full_screen(self):
        d = self.use(Desk(zoomed=True, bar=False))
        self.assertFalse(control._is_full(5))
        self.patch(control, "app_control", side_effect=AssertionError("a key was pressed"))
        self.assertIsNone(control.window("move", "vlc", 3))
        self.assertEqual((d.screen, d.zoomed), (3, True))
        self.use(Desk(full=True, bar=False))
        self.assertTrue(control._is_full(5))

    def test_leaving_waits_only_as_long_as_it_takes(self):
        for takes, f11, most in ((0.0, False, 0.05), (0.3, False, 0.4), (9.0, True, 0.7)):
            d = self.use(Desk(full=True))
            pressed = []
            self.patch(control, "_press", lambda h, m, key, n, site=None: pressed.append(key))
            self.patch(control, "target_window", lambda app: 5)
            self.patch(control, "_is_full", lambda h: not pressed or d.t < takes)
            control.app_control("brave", "exit_full_screen")
            self.assertEqual("f11" in pressed, f11, takes)
            self.assertLessEqual(d.slept, most)


class Numbers(unittest.TestCase):
    def numbers(self, on, order=(144, 240, 60)):
        """The numbers of these screens (refresh rates, left to right)."""
        class U:
            def EnumDisplayMonitors(self, a, b, cb, c):
                for i in range(len(on)):
                    cb(i + 1, None, None, None)

            def GetMonitorInfoW(self, h, ref):
                i = h.value - 1
                ref._obj.rcMonitor[:] = ref._obj.rcWork[:] = [i * 1920, 0, i * 1920 + 1920, 1080]
                ref._obj.szDevice = str(on[i])
                return 1
        with mock.patch.object(control, "user32", U()), mock.patch.object(control, "_refresh", int), \
                mock.patch.object(control, "SCREEN_ORDER", list(order)):
            return {m["hz"]: m["number"] for m in control.monitors()}

    def test_a_screen_that_is_off_moves_no_other_number(self):
        self.assertEqual(self.numbers([240, 144, 60]), {144: 1, 240: 2, 60: 3})
        self.assertEqual(self.numbers([240, 144]), {144: 1, 240: 2})
        self.assertEqual(self.numbers([240, 60]), {240: 2, 60: 3})       # 60 was "screen 2"

    def test_screens_nobody_listed(self):
        self.assertEqual(self.numbers([75, 100], order=()), {75: 1, 100: 2})
        self.assertEqual(self.numbers([240, 144, 60, 75]), {144: 1, 240: 2, 60: 3, 75: 4})
        self.assertEqual(self.numbers([144, 75]), {144: 1, 75: 2})

    def test_59_hz_is_the_60_hz_screen(self):                # 59.94: Windows says 59
        self.assertEqual(self.numbers([240, 59]), {240: 2, 59: 3})
        self.assertEqual(self.numbers([59, 144], order=(59, 144)), {59: 1, 144: 2})

    def test_the_phone_offers_the_numbers_there_are(self):
        with mock.patch.object(control, "monitors", return_value=[{"number": 2}, {"number": 3}]):
            _, kb = tg_buttons.move_panel([SimpleNamespace(app="Brave", screen=2)])
        self.assertEqual([b["text"] for row in kb["inline_keyboard"] for b in row], ["Brave to 3"])

    def test_the_line(self):
        two = [{"number": 1}, {"number": 2}]
        self.assertEqual(control.no_screen(3, two), "Screen 3 (the projector) isn't on. Windows only sees 1 and 2.")
        self.assertEqual(control.no_screen(5, two), "You have 2 screens: say 1 to 2.")


class MainDisplay(unittest.TestCase):
    def switch(self, late):
        w, t = Screens(), [0.0]
        real, w.shown = w.monitors, 2

        def monitors():
            now, w.primary = w.primary, w.primary if t[0] >= late else 2
            got = real()
            w.primary = now
            return got

        def sleep(s):
            t[0] += s
        pccontrol.enable(monitors=monitors, set_primary=w.set_primary, front_hwnd=lambda: 5,
                         monitor_of=lambda h, m: 1, sleep=sleep)
        self.addCleanup(pccontrol.disable)
        return pccontrol.set_primary_screen("3"), t[0]

    def test_seen_soon_after_it_happened(self):
        self.addCleanup(setattr, livestate.WORLD, "_mons", None)
        livestate.WORLD._mons = (9e9, [])                    # places counted from the old main one
        said, took = self.switch(0.06)
        self.assertIsNone(livestate.WORLD._mons)
        self.assertEqual(said, "Screen 3 is now your main display.")
        self.assertLessEqual(took, 0.11)                     # was looked at every 0.3 s

    def test_told_when_it_never_does(self):
        said, took = self.switch(99)
        self.assertEqual(said, "Windows didn't make screen 3 your main display.")
        self.assertAlmostEqual(took, 3.0, 1)


class Sleeping(unittest.TestCase):
    def ask(self, device, asleep):
        t = tools.Tools.__new__(tools.Tools)
        t.memory = mock.Mock(data={})
        t.output_devices = lambda: [("Speakers (Desk Audio)", "A"), ("Headphones (WH-1000XM4)", "B")]
        states = [(n, "Unplugged") for n in asleep] + [("Speakers (Old card)", "Disabled")]
        with mock.patch.object(pcaudio, "output_states", return_value=states), \
                mock.patch.object(tools, "set_outputs", side_effect=AssertionError("switched")):
            plan = t._audio_output(device)
            return plan.ask or plan.run()

    def test_a_speaker_that_is_off_is_named(self):
        for said in ("Sound Slick", "Sound Slick 4", "SoundClick 4"):
            got = self.ask(said, ["Headphones (Sound Slick IV)"])
            self.assertIn("Sound Slick IV", got)
            self.assertRegex(got, _PROBLEM)

    def test_anything_else_asks_as_before(self):
        self.assertTrue(self.ask("the kitchen one", ["Headphones (Sound Slick IV)"]).startswith("Which speaker"))
        self.assertTrue(self.ask("Sound Slick", []).startswith("Which speaker"))


class LateList(unittest.TestCase):
    """Windows' list can be more than 2 s behind: a wrong "didn't pause" is worse than none."""

    def run_it(self, step, status, peak, others=(), look=0.0, app="Spotify.exe"):
        t, asked = [0.0], []
        s = Session(app, status, "Song", "Band")

        class Player(media.MediaSessions):
            def sessions(self):
                asked.append(1)
                t[0] += look
                return [s, *others]

            def act(self, cmd, x):
                return True
        clock = SimpleNamespace(monotonic=lambda: t[0], sleep=lambda x: t.__setitem__(0, t[0] + x))
        heard = {"side_effect": peak} if isinstance(peak, Exception) else {"return_value": peak}
        with mock.patch.object(media, "time", clock), mock.patch.object(pcaudio, "process_peak", **heard):
            said = media.pause_checked(Player(), [s]) if step == "pause" else media.play_checked(Player(), s)
        return said, t[0], len(asked)

    def test_told_only_when_it_is_still_heard(self):
        self.assertIn("didn't pause", self.run_it("pause", "Playing", 0.3)[0])

    def test_a_late_list_says_nothing(self):
        self.assertIsNone(self.run_it("pause", "Playing", 0.0)[0])        # listed as playing, silent
        self.assertIsNone(self.run_it("play", "Paused", 0.3)[0])          # listed as paused, audible
        self.assertIsNone(self.run_it("play", "Paused", 0.0)[0])          # Spotify still waking up

    def test_unsure_says_nothing(self):
        self.assertIsNone(self.run_it("pause", "Playing", OSError("no meters"))[0])
        self.assertIsNone(self.run_it("play", "Paused", OSError("no meters"))[0])
        other = Session("Spotify.exe", "Playing", "Another", "Band")      # its sound, maybe
        self.assertIsNone(self.run_it("pause", "Playing", 0.3, [other])[0])
        self.assertIsNone(self.run_it("pause", "Playing", 0.3, app="Brave")[0])   # another tab's, maybe

    def test_a_slow_list_does_not_hold_him_up(self):
        _, took, asked = self.run_it("pause", "Playing", 0.0, look=0.9)
        self.assertLess(took, 4.5)                                        # 20 looks were 20 s
        self.assertLess(asked, 6)


class Pace(unittest.TestCase):
    def test_a_window_by_its_id_waits_no_longer_than_by_name(self):
        for op in ("move", "focus", "minimize", "maximize", "restore"):
            self.assertEqual(pace.timing("window_ctl", {"op": op})[0], 0.0, op)
        self.assertEqual(pace.timing("window_ctl", {"op": "close"})[0], 0.9)
        self.assertEqual(pace.timing("window_ctl", {"op": "move"}, {"unsure": True})[0], 0.9)


if __name__ == "__main__":
    unittest.main()
