"""After a window, sound or pause step Jarvis looks whether it really happened, and says so in
the box when it didn't (2026-12-25: 86 of 88 window commands said "done" and nobody had looked)."""
from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis import control, livestate, media, stage, tools, winfocus
from jarvis.confirm import _PROBLEM
from jarvis.media import Session


class Win32:
    """user32 for one window, as measured on real Windows 11 (own windows on a desktop that is
    never shown, 25 Dec 2026): placing a minimised window doesn't change where it comes back."""

    def __init__(self, screen=1, small=False, zoomed=False, obeys=True, late=0):
        self.screen, self.small, self.zoomed, self.obeys = screen, small, zoomed, obeys
        self.late, self.front, self.did = late, 0, []

    def IsIconic(self, h):
        return int(self.small)

    def IsZoomed(self, h):
        return int(self.zoomed and not self.small)

    def IsWindowVisible(self, h):
        return 1

    def GetForegroundWindow(self):
        return self.front

    def GetWindowRect(self, h, ref):
        return 1

    def ShowWindow(self, h, cmd):
        self.did.append(cmd)
        if self.obeys:
            self.zoomed = cmd == 3 or self.zoomed and (cmd == 6 or self.small)
            self.small = cmd == 6

    def SetWindowPos(self, h, after, x, y, w, hh, flags):
        if self.obeys and not self.small and not flags & 0x0002:
            self.screen = 1 + x // 1920

    def monitor_of(self, h, mons=None):
        if self.late and self.screen != 1:              # Windows tells of it a moment later
            self.late -= 1
            return 1
        return self.screen


class Base(unittest.TestCase):
    def use(self, u):
        def up(h, force=False):
            if u.obeys:
                u.small, u.front = False, h
            return u.front == h
        mons = [{"number": n, "work": (1920 * (n - 1), 0, 1920 * n, 1040)} for n in (1, 2, 3)]
        world = mock.Mock()                                 # no game, nothing frozen
        world.game.return_value = world.hung.return_value = False
        world.row.side_effect = lambda h: stage.Row(h, 50, "vlc.exe", "", "VLC")
        world.screens.return_value, world.screen_of.side_effect = mons, u.monitor_of
        world.rows.return_value = []
        for p in (mock.patch.object(stage, "WORLD", world), mock.patch.object(control, "_title", lambda h: ""),
                  mock.patch.object(control, "user32", u),
                  mock.patch.object(control, "monitors", lambda: mons),
                  mock.patch.object(control, "monitor_of", u.monitor_of),
                  mock.patch.object(control, "_is_full", lambda h: False), mock.patch.object(control, "as_admin", lambda h: False),
                  mock.patch.object(control, "_exe", lambda h: "vlc.exe"),
                  mock.patch.object(control, "find_window", lambda app: 5),
                  mock.patch.object(control, "bring_to_front", up),
                  mock.patch.object(control.timing, "effect"),
                  mock.patch.object(control.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)
        return u


class Move(Base):
    def test_a_minimised_window_really_goes_there(self):
        for zoomed in (False, True):
            u = self.use(Win32(small=True, zoomed=zoomed))
            self.assertIsNone(control.window("move", "vlc", 3))
            self.assertEqual((u.screen, u.small, u.zoomed), (3, False, zoomed))

    def test_one_that_is_there_already_comes_into_sight(self):
        u = self.use(Win32(screen=3, small=True))
        self.assertIsNone(control.window("move", "vlc", 3))
        self.assertEqual((u.small, u.front), (False, 5))

    def test_one_that_stays_is_told(self):
        self.use(Win32(obeys=False))
        said = control.window("move", "vlc", 3)
        self.assertIn("didn't move", said)
        self.assertIn("screen 1", said)
        self.assertTrue(_PROBLEM.search(said))          # so nothing is learned from it

    def test_an_ordinary_one_says_nothing_and_is_placed_once(self):
        for late in (0, 5):
            u = self.use(Win32(late=late))
            self.assertIsNone(control.window("move", "vlc", 2))
            self.assertEqual((u.screen, u.did), (2, []))


class Show(Base):
    def test_told_when_it_did_not_happen(self):
        for action in ("maximize", "minimize", "restore", "front"):
            self.use(Win32(obeys=False, zoomed=action == "restore"))
            said = control.window(action, "vlc")
            self.assertTrue(said and _PROBLEM.search(said), (action, said))

    def test_nothing_said_when_it_did(self):
        for action, start in (("maximize", {}), ("minimize", {}), ("restore", {"zoomed": True}), ("front", {}),
                              ("restore", {"small": True, "zoomed": True})):
            self.use(Win32(**start))
            self.assertIsNone(control.window(action, "vlc"), action)

    def test_by_its_id_too(self):
        class World(livestate._World):
            def bring_up(self, h):
                return True
        wc = mock.Mock()
        wc.foreground.return_value, wc.exe_of.return_value, wc.windows.return_value = 5, "vlc.exe", []
        for obeys in (True, False):
            self.use(Win32(obeys=obeys))
            said = livestate.window_op("minimize", world=World(), wc=wc)
            self.assertEqual(said == "Minimized VLC.", obeys, said)
            self.assertEqual(bool(_PROBLEM.search(said)), not obeys)


class Sound(unittest.TestCase):
    def switch(self, now):
        t = tools.Tools.__new__(tools.Tools)
        t.memory = mock.Mock(data={})
        t.output_devices = lambda: [("Desk speakers", "A"), ("Big speaker", "B")]
        with mock.patch.object(tools, "set_outputs"), mock.patch.object(tools.time, "sleep"), \
                mock.patch.object(stage, "on", return_value=True), \
                mock.patch.object(tools, "default_outputs", return_value=now):
            return t.plan("audio_output", {"device": "Big speaker"}).run()

    def test_the_output_is_read_again(self):
        self.assertIsNone(self.switch({1: "B", 2: "B"}))
        self.assertIsNone(self.switch({}))              # not readable: nothing claimed
        self.assertIn("didn't switch", self.switch({1: "A", 2: "A"}))


class Pause(unittest.TestCase):
    def run_it(self, action, before, after):
        """after: the statuses Windows lists from the step on, one per look (the last stays)."""
        looks = [before, *after]

        class Player(media.MediaSessions):
            def sessions(self):
                s = looks.pop(0) if len(looks) > 1 else looks[0]
                return [Session("Spotify.exe", s, "Song", "Band")] if s else []

            def act(self, cmd, s):
                return True
        t = tools.Tools.__new__(tools.Tools)
        with mock.patch.object(media, "shared", return_value=Player()), \
                mock.patch.object(media, "_paused_by_jarvis", (0.0, set())), \
                mock.patch.object(media.time, "sleep"), \
                mock.patch("jarvis.pcaudio.process_peak", return_value=0.3 if action == "pause" else 0.0), \
                mock.patch("jarvis.control.player_playing", return_value=False):
            return t.plan("media", {"action": action, "app": "spotify"}).run()

    def test_one_that_goes_on_is_told(self):
        said = self.run_it("pause", "Playing", ["Playing"])
        self.assertIn("didn't pause", said)
        # Silent and listed as paused is also Spotify waking up: nothing is claimed.
        self.assertIsNone(self.run_it("play", "Paused", ["Paused"]))

    def test_one_that_obeys_or_is_gone_says_nothing(self):
        for action, before, after in (("pause", "Playing", ["Paused"]), ("pause", "Playing", ["Playing", "Paused"]),
                                      ("pause", "Playing", [""]), ("play", "Paused", ["Paused", "Playing"]),
                                      ("play", "Paused", [""])):
            self.assertIsNone(self.run_it(action, before, after), (action, after))


class OwnDialog(Base):
    """Its own dialog in front is that program in front."""

    def dialog(self, screen=1):
        u = self.use(Win32(screen=screen))
        u.front, u.GetAncestor = 9, lambda h, how: 5 if (h, how) == (9, 3) else h
        p = mock.patch.object(control, "bring_to_front", lambda h, force=False: False)
        p.start()
        self.addCleanup(p.stop)
        return u

    def test_front_by_name(self):
        self.dialog()
        self.assertIsNone(control.window("front", "vlc"))

    def test_there_already(self):
        self.dialog(screen=3)
        stage.WORLD.bring_up.return_value = False
        self.assertEqual(control.window("move", "vlc", 3), "VLC is already on screen 3.")

    def test_by_its_id(self):
        self.dialog()
        world, wc = mock.Mock(), mock.Mock()
        world.bring_up.return_value = False
        wc.foreground.return_value, wc.exe_of.return_value, wc.windows.return_value = 5, "vlc.exe", []
        self.assertEqual(livestate.window_op("focus", world=world, wc=wc), "Brought up VLC.")

    def test_opening_it(self):
        self.dialog()
        win = mock.Mock(NativeWindowHandle=5)
        with mock.patch.object(tools, "_app_exe", return_value=tools.whichbrowser.exe()), \
                mock.patch.object(winfocus, "app_windows", return_value=[win]), \
                mock.patch.object(winfocus, "bring_up", return_value=False):
            self.assertIsNone(tools.Tools._launch_app({"Name": "Browser", "AppID": "x"}))


class StillMinimised(Base):
    def test_on_that_screen_but_not_out_of_the_taskbar(self):
        self.use(Win32(screen=3, small=True, obeys=False))
        said = control.window("move", "vlc", 3)
        self.assertIn("didn't move", said or "")
        self.assertTrue(_PROBLEM.search(said))


class Saw(unittest.TestCase):
    def look(self, *after, stop=None):
        """after: what Windows lists, one per look (the last stays)."""
        looks, asked = list(after), []

        class Player(media.MediaSessions):
            def sessions(self):
                asked.append(1)
                s = looks.pop(0) if len(looks) > 1 else looks[0]
                return [Session("Spotify.exe", s, "Song", "Band")] if s else []

            def act(self, cmd, x):
                return True
        kw = {} if stop is None else {"stop": stop}
        with mock.patch.object(media.timing, "saw") as saw, mock.patch.object(media.time, "sleep"), \
                mock.patch("jarvis.pcaudio.process_peak", return_value=0.3):
            said = media.pause_checked(Player(), [Session("Spotify.exe", "Playing", "Song", "Band")], **kw)
        return said, [c.args[0] for c in saw.call_args_list], len(asked)

    def test_true_only_when_found_paused(self):
        self.assertEqual(self.look("Paused")[1], [True])
        self.assertEqual(self.look("")[1], [None])                  # gone from the list
        self.assertEqual(self.look("Stopped")[1], [None])

    def test_a_cancel_ends_the_looking(self):
        stop = threading.Event()
        stop.set()
        said, saw, asked = self.look("Playing", stop=stop)
        self.assertEqual((said, saw, asked), (None, [None], 0))

    def test_the_commands_cancel_reaches_it(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cancel = threading.Event()
        for action, status in (("pause", "Playing"), ("play", "Paused")):
            ms = mock.Mock()
            ms.sessions.return_value = [Session("Spotify.exe", status, "Song", "Band")]
            with mock.patch.object(media, "shared", return_value=ms), \
                    mock.patch.object(media, "_paused_by_jarvis", (0.0, set())), \
                    mock.patch.object(media, f"{action}_checked", return_value=None) as checked:
                t.plan("media", {"action": action, "app": "spotify"}).run()
            self.assertIs(checked.call_args.kwargs.get("stop"), t.cancel, action)


class CallsKeepTheirSpeaker(unittest.TestCase):
    """Role 1 (the sound) is what he asked for; role 2 (calls) may stay where it was."""

    def test_switched_and_undo_saved(self):
        out = {1: "A", 2: "A"}
        t = tools.Tools.__new__(tools.Tools)
        t.memory = mock.Mock(data={})
        t.output_devices = lambda: [("Desk speakers", "A"), ("Big speaker", "B")]
        with mock.patch.object(tools, "set_outputs", lambda o: out.update({1: o[1]})), \
                mock.patch.object(tools.time, "sleep"), mock.patch.object(stage, "on", return_value=True), \
                mock.patch.object(tools, "default_outputs", lambda roles=(1, 2): {r: out[r] for r in roles}), \
                mock.patch.object(stage, "note") as note:
            self.assertIsNone(t.plan("audio_output", {"device": "Big speaker"}).run())
            self.assertEqual(out, {1: "B", 2: "A"})
            _, _, still_so, back = note.call_args.args
            self.assertTrue(still_so())
            self.assertEqual(back(), "Sound is back on Desk speakers.")
            self.assertEqual(out[1], "A")


class Open(unittest.TestCase):
    def test_a_browser_kept_behind_is_told(self):
        win = mock.Mock(NativeWindowHandle=5)
        with mock.patch.object(tools, "_app_exe", return_value=tools.whichbrowser.exe()), \
                mock.patch.object(winfocus, "app_windows", return_value=[win]), \
                mock.patch.object(winfocus, "bring_up", return_value=False):
            said = tools.Tools._launch_app({"Name": "Browser", "AppID": "x"})
        self.assertIn("didn't come to the front", said)


if __name__ == "__main__":
    unittest.main()
