"""Full screen after Jarvis opens a video (design note: "when I ask it to play
some YouTube video, after it opens the video, it also should automatically full screen
like it does in Netflix. And similar goes for VLC player or any other player.").

Everything that touches windows, keys, the mouse or the eyes is faked: Brave's page,
the window in front, the key presses, the full-screen check, the eyes and the clock."""
import unittest
from unittest import mock

from jarvis import browser, control, eyes, progress

# The real functions, before any other test module fakes them.
REAL_YOUTUBE_FULL_SCREEN = browser.youtube_full_screen
REAL_FULL_SCREEN_WHEN_OPEN = control.full_screen_when_open

BRAVE = 7
VIDEO_URL = "youtube.com/watch?v=abc123"
VIDEO_TITLE = "Some Video - YouTube - Brave"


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


def page(url=VIDEO_URL, title=VIDEO_TITLE, hwnd=BRAVE):
    return {"win": Win(hwnd, title), "url": url}


class YouTubeFullScreenTest(unittest.TestCase):
    def run_yt(self, pages, screen, eyes_on=True, eyes_work=False, front=BRAVE,
               press_error=None, wait_s=8.0):
        """The real browser.youtube_full_screen with everything around it faked.
        pages: what front_page returns, call after call (the last one repeats)."""
        clock = Clock()
        calls = {"n": 0}

        def front_page():
            i = min(calls["n"], len(pages) - 1)
            calls["n"] += 1
            p = pages[i]
            if isinstance(p, Exception):
                raise p
            return p

        def fallback(job, hwnd, check=None, page_ok=None, what="it"):
            if eyes_work:
                screen.full = True
            return bool(check()), eyes.Result(ok=eyes_work)

        press = mock.Mock(side_effect=press_error or screen.press)
        fb = mock.Mock(side_effect=fallback)
        say = mock.Mock()
        ac = mock.Mock(return_value=None)
        with mock.patch.object(browser, "front_page", side_effect=front_page), \
                mock.patch.object(browser, "_youtube_session", return_value=None), \
                mock.patch.object(control, "user32", FakeUser32(front)), \
                mock.patch.object(control, "_is_full", side_effect=screen.is_full), \
                mock.patch.object(control, "_focus_page") as focus, \
                mock.patch.object(control, "_press", press), \
                mock.patch.object(control, "app_control", ac), \
                mock.patch.object(eyes, "get", return_value=object() if eyes_on else None), \
                mock.patch.object(eyes, "fallback", fb), \
                mock.patch.object(progress, "say", say):
            out = REAL_YOUTUBE_FULL_SCREEN(wait_s=wait_s, sleep=clock.sleep,
                                           clock=clock.monotonic)
        ac.assert_not_called()                     # never the tab picked again
        return out, {"press": press, "eyes": fb, "say": say, "focus": focus,
                     "clock": clock}

    def test_already_full_screen_presses_nothing(self):
        out, c = self.run_yt([page()], Screen(full=True))
        self.assertIsNone(out)
        c["press"].assert_not_called()
        c["eyes"].assert_not_called()

    def test_already_full_screen_with_the_address_bar_hidden(self):
        out, c = self.run_yt([page(url="")], Screen(full=True))
        self.assertIsNone(out)
        c["press"].assert_not_called()
        c["eyes"].assert_not_called()

    def test_key_works_first_time(self):
        screen = Screen(takes_on=1)
        out, c = self.run_yt([page()], screen)
        self.assertIsNone(out)
        self.assertEqual(screen.presses, [(BRAVE, [], "f", 1, "youtube")])
        c["focus"].assert_called_once()            # the page, never a search box
        c["eyes"].assert_not_called()
        c["say"].assert_any_call("Working on it", "YouTube: full screen")
        self.assertGreaterEqual(c["clock"].t, 1.0)  # the player got its second first

    def test_key_works_on_the_second_try(self):
        screen = Screen(takes_on=2)
        out, c = self.run_yt([page()], screen)
        self.assertIsNone(out)
        self.assertEqual([p[2] for p in screen.presses], ["f", "f"])
        c["eyes"].assert_not_called()

    def test_late_full_screen_is_not_toggled_back(self):
        # The first "f" took effect only after its check gave up: the second try sees
        # it's full screen and presses nothing. One try = the check before the key,
        # then 1.5 s of checks every 0.25 s (7).
        screen = Screen(late_after=1 + 7)
        out, c = self.run_yt([page()], screen)
        self.assertIsNone(out)
        self.assertEqual(len(screen.presses), 1)
        c["eyes"].assert_not_called()

    def test_eyes_when_the_keys_dont_do_it(self):
        screen = Screen()
        out, c = self.run_yt([page()], screen, eyes_work=True)
        self.assertIsNone(out)
        self.assertEqual(len(screen.presses), 2)
        fb = c["eyes"]
        fb.assert_called_once()
        self.assertEqual(fb.call_args.args[:2], (browser.YOUTUBE_FULL_JOB, BRAVE))
        self.assertEqual(fb.call_args.kwargs["page_ok"], browser.youtube_page_ok)
        self.assertEqual(fb.call_args.kwargs["what"], "YouTube full screen")

    def test_eyes_tried_but_failed(self):
        out, c = self.run_yt([page()], Screen(), eyes_work=False)
        self.assertEqual(out, browser.YOUTUBE_FULL_NOTE)
        c["eyes"].assert_called_once()

    def test_no_eyes_no_click(self):
        out, c = self.run_yt([page()], Screen(), eyes_on=False)
        self.assertEqual(out, browser.YOUTUBE_FULL_NOTE)
        c["eyes"].assert_not_called()

    def test_shorts_are_left_alone(self):
        for url in ("youtube.com/shorts/xyz", "https://www.youtube.com/shorts/xyz?feature=a"):
            out, c = self.run_yt([page(url=url, title="Short #shorts - YouTube - Brave")],
                                 Screen())
            self.assertIsNone(out)
            c["press"].assert_not_called()
            c["eyes"].assert_not_called()

    def test_gives_up_when_no_video_page_shows(self):
        for pages in ([page(url="youtube.com/results?search_query=x",
                            title="x - YouTube - Brave")],          # a list, not a video
                      [None],                                       # no Brave at all
                      [page(url="google.com/search?q=x", title="x - Google Search")]):
            out, c = self.run_yt(pages, Screen())
            self.assertEqual(out, browser.YOUTUBE_FULL_NOTE)
            c["press"].assert_not_called()
            c["eyes"].assert_not_called()
            self.assertGreaterEqual(c["clock"].t, 8.0)
            self.assertLess(c["clock"].t, 9.0)

    def test_waits_for_brave_in_front_and_the_page_to_load(self):
        screen = Screen(takes_on=1)
        loading = page(title="youtube.com/watch?v=abc123 - Brave")      # no title yet
        out, c = self.run_yt([None, loading, loading, page()], screen)
        self.assertIsNone(out)
        self.assertEqual(len(screen.presses), 1)

    def test_brave_behind_another_app_is_not_keyed(self):
        out, c = self.run_yt([page()], Screen(), front=99)
        self.assertEqual(out, browser.YOUTUBE_FULL_NOTE)
        c["press"].assert_not_called()

    def test_a_refused_key_stops_without_the_eyes(self):
        out, c = self.run_yt([page()], Screen(),
                             press_error=RuntimeError("The tab changed, so I stopped."))
        self.assertEqual(out, browser.YOUTUBE_FULL_NOTE)
        c["eyes"].assert_not_called()

    def test_never_raises(self):
        out, c = self.run_yt([ValueError("UI Automation broke")], Screen())
        self.assertEqual(out, browser.YOUTUBE_FULL_NOTE)
        c["press"].assert_not_called()

    def test_account_pages_are_not_videos(self):
        out, c = self.run_yt([page(url="youtube.com/account", title="Account - YouTube")],
                             Screen(), wait_s=1.0)
        self.assertEqual(out, browser.YOUTUBE_FULL_NOTE)
        c["press"].assert_not_called()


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
