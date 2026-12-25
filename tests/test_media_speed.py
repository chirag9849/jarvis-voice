"""How long the media commands take between "decided" and "done", counted on a fake clock
(2026-12-25: "play" on a browser video took 1.6 to 1.8 s, 1.45 s of it fixed waits, and the
video was only told to play after 0.95 s). Every window, key, sound and session is fake."""
import ctypes
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

from jarvis import browser, control, pcaudio, spotify, wincontrol
from jarvis.media import Session

HWND = 77
VIDEO = Session("Brave", "Paused", "Some long video name")


class Clock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Sessions:
    """Windows' media list. The video plays `starts` s after it was told to."""
    def __init__(self, clock, s, starts=0.05, obeys=True):
        self.clock, self.s, self.starts, self.obeys = clock, s, starts, obeys
        self.told = []

    def sessions(self):
        on = self.obeys and self.told and self.clock.t - self.told[0] >= self.starts
        return [replace(self.s, status="Playing") if on else self.s]

    def act(self, cmd, s):
        assert (cmd, s.app, s.title) == ("play", self.s.app, self.s.title)
        self.told.append(self.clock.t)
        return True


class PlayTest(unittest.TestCase):
    def play(self, s, obeys=True):
        clock = Clock()
        ms = Sessions(clock, s, obeys=obeys)
        self.front, self.keys, self.shown = 5, [], []

        def up(hwnd, force=False):
            self.front = hwnd
            return True
        u = ctypes.windll.user32
        with mock.patch.object(browser, "time", clock), \
                mock.patch.object(browser, "show_session", side_effect=lambda x:
                                  self.shown.append(clock.t) or SimpleNamespace(NativeWindowHandle=HWND)), \
                mock.patch.object(browser, "bring_to_front", side_effect=up), \
                mock.patch.object(u, "GetForegroundWindow", side_effect=lambda: self.front), \
                mock.patch.object(browser, "_press_page_key",
                                  side_effect=lambda w, vk: self.keys.append(vk) or True), \
                mock.patch("jarvis.eyes.fallback", return_value=(False, None)):
            out = browser.play_session(ms, s)
        return out, ms, clock.t

    def test_a_browser_video_is_told_at_once_and_still_checked(self):
        out, ms, took = self.play(VIDEO)
        self.assertIsNone(out)
        self.assertEqual(ms.told, [0.0])             # was 0.65 of waits first
        self.assertEqual((len(self.shown), self.front, self.keys), (1, HWND, []))
        self.assertLessEqual(took, 0.8)              # was 1.45; the 0.5 s "still playing" stays
        self.assertGreaterEqual(took, 0.5)

    def test_one_that_does_not_start_still_gets_its_key_and_the_eyes(self):
        out, ms, _ = self.play(VIDEO, obeys=False)
        self.assertEqual((len(ms.told), self.keys), (1, [0x4B]))
        self.assertIn("didn't start", out)

    def test_prime_and_hotstar_are_shown_first_as_before(self):
        for title in ("Prime Video: Some Show", "JioHotstar"):
            s = Session("Brave", "Paused", title)
            self.assertIsNotNone(s.site, title)
            out, ms, _ = self.play(s)
            self.assertIsNone(out)
            self.assertGreaterEqual(ms.told[0], 0.4)
            self.assertLessEqual(self.shown[0], ms.told[0])


class FullScreenTest(unittest.TestCase):
    """A new video in the YouTube tab: the old page stands there `loads` s more, the player
    takes keys (and Windows lists it) from `up` s on."""
    URL = "youtube.com/watch?v=new"

    def run_it(self, loads=1.2, up=2.0, listed=True, new="New video", left="Old video"):
        clock = Clock()
        full, self.keys = [], []
        name = lambda: f"{new if clock.t >= loads else left} - YouTube - Brave"

        class Win:
            NativeWindowHandle = HWND
            Name = property(lambda self: name())

        def press(hwnd, mods, key, times, site=None):
            self.keys.append((round(clock.t, 2), key))
            if clock.t >= up:
                full.append(1)
        if left != new or loads:
            browser._LEFT[HWND] = (left, 0.0)
        self.addCleanup(browser._LEFT.clear)
        listing = lambda title: VIDEO if listed and clock.t >= up and title == new else None
        with mock.patch.object(browser, "front_page", side_effect=lambda: {"win": Win(), "url": self.URL}), \
                mock.patch.object(browser, "_youtube_session", side_effect=listing), \
                mock.patch.object(control, "user32", SimpleNamespace(GetForegroundWindow=lambda: HWND)), \
                mock.patch.object(control, "_is_full", side_effect=lambda h: bool(full)), \
                mock.patch.object(control, "_focus_page"), \
                mock.patch.object(control, "_press", side_effect=press), \
                mock.patch("jarvis.progress.say"), \
                mock.patch("jarvis.eyes.get", return_value=None):
            out = browser.youtube_full_screen(sleep=clock.sleep, clock=clock.monotonic)
        return out, clock.t

    def test_the_first_key_waits_for_the_new_page_and_does_it(self):
        out, took = self.run_it()
        self.assertIsNone(out)
        self.assertEqual(len(self.keys), 1)          # was 2: the first went to the old page
        self.assertLessEqual(took, 2.2)              # was 3.3

    def test_the_same_video_again_and_one_windows_never_lists(self):
        out, took = self.run_it(new="Old video", up=1.0)
        self.assertEqual((out, len(self.keys)), (None, 1))
        self.assertLessEqual(took, 3.3)
        out, took = self.run_it(listed=False)
        self.assertEqual((out, len(self.keys)), (None, 1))
        self.assertLessEqual(took, 3.4)

    def test_a_page_not_just_sent_there_never_waits_longer_than_before(self):
        for listed, most in ((True, 0.0), (False, 1.11)):  # was 1.0 both times; one look over
            out, took = self.run_it(loads=0, up=0, listed=listed, left="New video")
            self.assertEqual((out, len(self.keys)), (None, 1))
            self.assertLessEqual(took, most)


class OtherWaitsTest(unittest.TestCase):
    def peak(self, level, seconds=1.0):
        clock = Clock()
        meter = SimpleNamespace(GetPeakValue=lambda: level)
        ctl = SimpleNamespace(QueryInterface=lambda i: meter, GetProcessId=lambda: 9)
        ctl.QueryInterface = lambda i: SimpleNamespace(GetProcessId=lambda: 9, GetPeakValue=lambda: level)
        mgr = SimpleNamespace(GetSessionEnumerator=lambda: SimpleNamespace(
            GetCount=lambda: 1, GetSession=lambda i: ctl))
        dev = SimpleNamespace(_dev=SimpleNamespace(Activate=lambda *a: SimpleNamespace(
            QueryInterface=lambda i: mgr)))
        with mock.patch.object(pcaudio, "time", clock), \
                mock.patch("comtypes.CoInitialize"), \
                mock.patch("pycaw.pycaw.AudioUtilities.GetAllDevices", return_value=[dev]), \
                mock.patch("psutil.Process", return_value=SimpleNamespace(name=lambda: "vlc.exe")):
            return pcaudio.process_peak(("vlc.exe",), seconds), clock.t

    def test_a_player_that_sounds_is_heard_at_once_silence_takes_the_full_time(self):
        level, took = self.peak(0.2)
        self.assertGreater(level, control.PLAYING)
        self.assertEqual(took, 0.0)                  # was 1.0
        for quiet in (0.0, 0.001, 0.004):            # near a threshold: listened to the end
            self.assertGreaterEqual(self.peak(quiet)[1], 1.0)

    def test_a_tab_switch_waits_only_when_something_follows(self):
        for more, wait in (({}, 0.0), ({"play": True}, 0.2), ({"full_screen": True}, 0.2)):
            slept = []
            hit = {"win": 1, "tab": 2, "site": "youtube", "title": "Some video", "name": "Some video"}
            world = mock.Mock(tabs=lambda: [hit], sleep=slept.append)
            world.play.return_value = world.full_screen.return_value = None
            with mock.patch.object(wincontrol, "find_named", return_value=hit):
                self.assertIn("Switched", wincontrol.switch("some video", world=world, **more))
            self.assertEqual(sum(slept), wait)

    def test_the_hidden_address_bar_of_a_full_screen_window_is_not_waited_for(self):
        for full, wait in ((True, 0), (False, 0.5)):
            for there in (True, False):
                bar = mock.Mock()
                bar.Exists.return_value = there
                bar.GetValuePattern.return_value.Value = "youtube.com/watch?v=x"
                win = SimpleNamespace(NativeWindowHandle=HWND, EditControl=lambda **k: bar)
                with mock.patch.object(control, "_is_full", return_value=full), \
                        mock.patch.object(browser.whichbrowser, "bars", return_value=("Address",)):
                    self.assertEqual(browser.active_url(win), "youtube.com/watch?v=x" if there else "")
                self.assertEqual(bar.Exists.call_args.args[0], wait)

    def test_spotify_in_front_already_gets_its_link_at_once(self):
        win = SimpleNamespace(NativeWindowHandle=HWND)
        for front, wait in ((HWND, []), (5, [0.3])):
            slept = []
            with mock.patch.object(ctypes.windll.user32, "GetForegroundWindow", return_value=front), \
                    mock.patch.object(spotify, "_bring_to_front") as up:
                spotify._front_for_link(win, slept.append)
            up.assert_called_once_with(win)
            self.assertEqual(slept, wait)


if __name__ == "__main__":
    unittest.main()
