"""Full screen after Jarvis opens a video (design note: "when I ask it to play
some YouTube video, after it opens the video, it also should automatically full screen
like it does in Netflix. And similar goes for VLC player or any other player.").

Everything that touches windows, keys, the mouse or the eyes is faked: Brave's page,
the window in front, the key presses, the full-screen check, the eyes and the clock."""
import unittest
from unittest import mock

from jarvis import browser, control

# The real functions, before any other test module fakes them.
REAL_YOUTUBE_FULL_SCREEN = browser.youtube_full_screen
REAL_FULL_SCREEN_WHEN_OPEN = control.full_screen_when_open


class Clock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Win:
    def __init__(self, hwnd, name):
        self.NativeWindowHandle = hwnd
        self.Name = name


class FakeUser32:
    """The window in front, and the window a Store app's frame holds."""
    def __init__(self, front, inner=None):
        self.front = front
        self.inner = inner or {}

    def GetForegroundWindow(self):
        return self.front

    def FindWindowExW(self, parent, after, cls, name):
        return self.inner.get(parent, 0)


class Screen:
    """Full screen or not. `takes_on`: the press number (1, 2...) that makes it full
    screen (None: no key does), `late_after`: full screen once _is_full was asked this
    many times (a key that took effect late)."""
    def __init__(self, full=False, takes_on=None, late_after=None):
        self.full = full
        self.takes_on = takes_on
        self.late_after = late_after
        self.presses = []
        self.checks = 0

    def is_full(self, hwnd):
        self.checks += 1
        if self.late_after is not None and self.checks > self.late_after:
            self.full = True
        return self.full

    def press(self, hwnd, mods, key, times, site=None):
        self.presses.append((hwnd, list(mods), key, times, site))
        if self.takes_on is not None and len(self.presses) == self.takes_on:
            self.full = True


class PlayerFullScreenTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(control._full_key, clear=True)      # what a player took last time
        p.start()
        self.addCleanup(p.stop)

    def test_the_key_that_worked_is_tried_first_next_time(self):
        exe = "potplayermini64.exe"
        self.run_player({exe: [Win(9, "Rick S02E05")]}, Screen(takes_on=2), front=9)
        screen = Screen(takes_on=1)
        out, _ = self.run_player({exe: [Win(9, "Rick S02E05")]}, screen, front=9)
        self.assertTrue(out)
        self.assertEqual(self.keys(screen), [(("alt",), "enter")])

    def run_player(self, windows, screen, front, exes=None, inner=None, name="Rick S02E05",
                   wait_s=10.0, comes_front=True, press_error=None):
        """The real control.full_screen_when_open. windows: exe -> [Win]; exes: hwnd ->
        exe for the window in front (and a Store app's inner window)."""
        clock = Clock()
        user32 = FakeUser32(front, inner)
        exes = exes or {}

        def bring(hwnd, force=False):
            if comes_front:
                user32.front = hwnd
            return comes_front

        press = mock.Mock(side_effect=press_error or screen.press)
        bring_mock = mock.Mock(side_effect=bring)
        with mock.patch.object(control, "user32", user32), \
                mock.patch.object(control, "app_windows",
                                  side_effect=lambda exe: list(windows.get(exe, []))), \
                mock.patch.object(control, "_exe", side_effect=lambda h: exes.get(h, "")), \
                mock.patch.object(control, "_is_full", side_effect=screen.is_full), \
                mock.patch.object(control, "_press", press), \
                mock.patch.object(control, "bring_to_front", bring_mock):
            out = REAL_FULL_SCREEN_WHEN_OPEN(name, wait_s=wait_s, sleep=clock.sleep,
                                             clock=clock.monotonic)
        return out, {"press": press, "bring": bring_mock, "clock": clock}

    def keys(self, screen):
        return [(tuple(p[1]), p[2]) for p in screen.presses]

    def test_matched_by_title(self):
        screen = Screen(takes_on=1)
        vlc = Win(9, "Rick S02E05.mkv - VLC media player")
        out, c = self.run_player({"vlc.exe": [vlc]}, screen, front=9)
        self.assertTrue(out)
        c["press"].assert_called_once_with(9, [], "f", 1)
        c["bring"].assert_not_called()
        self.assertLess(c["clock"].t, 3.0)          # no wait for the front fallback

    def test_matched_by_title_behind_another_window(self):
        screen = Screen(takes_on=1)
        vlc = Win(9, "Rick S02E05.mkv - VLC media player")
        out, c = self.run_player({"vlc.exe": [vlc]}, screen, front=50)
        self.assertTrue(out)
        c["bring"].assert_called_once_with(9)
        self.assertEqual(self.keys(screen), [((), "f")])

    def test_player_in_front_without_the_name_in_its_title(self):
        # Windows 11's Media Player: a Store app, its frame belongs to
        # ApplicationFrameHost.exe, its title is just "Media Player".
        screen = Screen(takes_on=1)
        out, c = self.run_player({}, screen, front=20, inner={20: 21},
                                 exes={20: "applicationframehost.exe",
                                       21: "microsoft.media.player.exe"})
        self.assertTrue(out)
        self.assertEqual(self.keys(screen), [((), "f11")])
        self.assertGreaterEqual(c["clock"].t, control.FRONT_AFTER_S)   # title first
        # Films & TV in a frame explorer.exe owns (some frames are, on this PC).
        screen = Screen(takes_on=1)
        out, _ = self.run_player({}, screen, front=60, inner={60: 61},
                                 exes={60: "explorer.exe", 61: "video.ui.exe"})
        self.assertTrue(out)
        self.assertEqual(self.keys(screen), [(("alt",), "enter")])
        # The legacy Windows Media Player, its own window.
        screen = Screen(takes_on=1)
        out, _ = self.run_player({"wmplayer.exe": [Win(30, "Windows Media Player")]},
                                 screen, front=30, exes={30: "wmplayer.exe"})
        self.assertTrue(out)
        self.assertEqual(self.keys(screen), [(("alt",), "enter")])

    def test_another_app_in_front_is_never_keyed(self):
        screen = Screen(takes_on=1)
        out, c = self.run_player({}, screen, front=40, exes={40: "brave.exe"},
                                 wait_s=5.0)
        self.assertFalse(out)
        c["press"].assert_not_called()
        # A Store app that isn't a player (Calculator) doesn't count either.
        out, c = self.run_player({}, screen, front=20, inner={20: 21}, wait_s=5.0,
                                 exes={20: "applicationframehost.exe",
                                       21: "calculatorapp.exe"})
        self.assertFalse(out)
        c["press"].assert_not_called()

    def test_each_player_gets_its_own_key(self):
        cases = {"vlc.exe": ((), "f"), "mpv.exe": ((), "f"),
                 "mpc-hc64.exe": (("alt",), "enter"), "mpc-be64.exe": (("alt",), "enter"),
                 "potplayermini64.exe": ((), "enter"), "wmplayer.exe": (("alt",), "enter"),
                 "microsoft.media.player.exe": ((), "f11"),
                 "video.ui.exe": (("alt",), "enter")}
        for exe, key in cases.items():
            with self.subTest(exe=exe):
                screen = Screen(takes_on=1)
                win = Win(9, "Rick S02E05.mkv - Player")
                out, _ = self.run_player({exe: [win]}, screen, front=9)
                self.assertTrue(out)
                self.assertEqual(self.keys(screen), [key])

    def test_next_key_after_the_first_one_failed(self):
        for exe, want in (("microsoft.media.player.exe", [((), "f11"), (("alt",), "enter")]),
                          ("potplayermini64.exe", [((), "enter"), (("alt",), "enter")])):
            with self.subTest(exe=exe):
                screen = Screen(takes_on=2)
                out, _ = self.run_player({exe: [Win(9, "Rick S02E05")]}, screen, front=9)
                self.assertTrue(out)
                self.assertEqual(self.keys(screen), want)

    def test_every_key_failed(self):
        screen = Screen()
        out, _ = self.run_player({"potplayermini64.exe": [Win(9, "Rick S02E05")]}, screen,
                                 front=9)
        self.assertFalse(out)
        self.assertEqual(self.keys(screen), [((), "enter"), (("alt",), "enter")])  # once each
        screen = Screen()
        out, c = self.run_player({"vlc.exe": [Win(9, "Rick S02E05 - VLC")]}, screen, front=9)
        self.assertFalse(out)
        c["press"].assert_called_once_with(9, [], "f", 1)       # VLC's F11 is never tried

    def test_late_full_screen_stops_the_next_key(self):
        # F11 took effect only after its check gave up: Alt+Enter would toggle it back.
        steps = round(control.FULL_CHECK_S / 0.25) + 1
        screen = Screen(late_after=1 + steps)
        out, _ = self.run_player({"microsoft.media.player.exe": [Win(9, "Rick S02E05")]},
                                 screen, front=9)
        self.assertTrue(out)
        self.assertEqual(self.keys(screen), [((), "f11")])

    def test_already_full_screen_means_no_key(self):
        screen = Screen(full=True)
        out, c = self.run_player({"vlc.exe": [Win(9, "Rick S02E05 - VLC")]}, screen, front=9)
        self.assertTrue(out)
        c["press"].assert_not_called()

    def test_no_player_at_all(self):
        out, c = self.run_player({}, Screen(), front=0, wait_s=10.0)
        self.assertFalse(out)
        c["press"].assert_not_called()
        c["bring"].assert_not_called()
        self.assertGreaterEqual(c["clock"].t, 10.0)
        self.assertLess(c["clock"].t, 11.0)

    def test_player_that_wont_come_to_the_front_is_not_keyed(self):
        out, c = self.run_player({"vlc.exe": [Win(9, "Rick S02E05 - VLC")]}, Screen(),
                                 front=50, comes_front=False)
        self.assertFalse(out)
        c["press"].assert_not_called()

    def test_never_raises(self):
        out, _ = self.run_player({"vlc.exe": [Win(9, "Rick S02E05 - VLC")]}, Screen(),
                                 front=9, press_error=RuntimeError("not in front"))
        self.assertFalse(out)


class PlayerKeysTableTest(unittest.TestCase):
    def test_every_player_has_keys_jarvis_can_press(self):
        self.assertEqual(set(control.PLAYER_FULL_KEYS), set(control.PLAYERS))
        for exe, combos in control.PLAYER_FULL_KEYS.items():
            for combo in combos:
                mods, key = control.parse_keys(combo)
                self.assertIn(key, control.NAMED, (exe, combo))
                self.assertTrue(set(mods) <= set(control.MODIFIERS), (exe, combo))

    def test_mpv_never_gets_enter(self):
        # Enter is mpv's "next file", not full screen.
        self.assertNotIn("enter", control.PLAYER_FULL_KEYS["mpv.exe"])

    def test_the_model_still_cant_press_enter(self):
        for keys in ("enter", "alt+enter", "Alt + Enter", "return"):
            with self.subTest(keys=keys), self.assertRaises(control.BadKeys):
                control.validate_keys("video player", keys)
            with self.subTest(keys=keys), self.assertRaises(control.BadKeys):
                control.resolve("video player", "other", keys=keys)


if __name__ == "__main__":
    unittest.main()
