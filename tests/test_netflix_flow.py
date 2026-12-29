"""Netflix by its known states, without the eyes in the common cases (design note:
"you know the 2-3 states Netflix is in, in which you have to do what"). Everything here
is fake: the desktop (Brave, the media list, the mouse), the clock, the eyes. Nothing
may touch the owner's real Brave, mouse, keys or data/ files."""
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import browser, eyes, netflix_flow as nf, tools
from jarvis.media import Session

ON = Session("Brave", "Playing", "Netflix")
OFF = Session("Brave", "Paused", "Netflix")
WATCH = "netflix.com/watch/81234567?trackId=255824129"

# Safety nets for anything that reaches the real desktop by mistake. The real click is
# kept aside for RealDesktopTest, which fakes the mouse underneath it.
_REAL_CLICK = nf.Desktop.click_play
_REAL_WARM = nf.Desktop.warm
_NO_FULL_SCREEN = mock.patch.object(browser, "netflix_full_screen", return_value=None)
_NO_CLICK = mock.patch.object(nf.Desktop, "click_play", return_value=False)
_NO_OCR = mock.patch.object(nf.Desktop, "warm")         # no real OCR helper process
_NO_TABS = mock.patch.object(nf.Desktop, "site_sounding", return_value=False)  # his tabs


def setUpModule():
    _NO_FULL_SCREEN.start()
    _NO_CLICK.start()
    _NO_OCR.start()
    _NO_TABS.start()


def tearDownModule():
    _NO_FULL_SCREEN.stop()
    _NO_CLICK.stop()
    _NO_OCR.stop()
    _NO_TABS.stop()


class Win:
    def __init__(self, hwnd=77):
        self.NativeWindowHandle = hwnd


class FakeDesk:
    """A made-up Brave + Windows media list + mouse with a fake clock. `plays` says what
    each click does: "play" = a playing player shows up `start_after` s later, "pause" =
    a paused one, None = nothing."""

    def __init__(self, url=WATCH, sessions=(), front=77, brave=True, title="Netflix",
                 plays=("play",), start_after=0.3, up=True, nf_hwnd=77,
                 sound=0.0):
        self.t = 1000.0
        self.start = self.t
        self.url_now = url
        self.sess = None if sessions is None else list(sessions)   # None: no media list
        self.later = []                    # (time, sessions or url change)
        self.front_hwnd = front
        self.brave = brave
        self.title_now = title
        self.plays = list(plays)
        self.start_after = start_after
        self.up = up
        self.nf_hwnd = nf_hwnd
        self.sound = sound
        self.events = []
        self.clicks = 0

    # time
    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def elapsed(self):
        return self.t - self.start

    def at(self, delay, sessions=None, url=None):
        self.later.append((self.t + delay, sessions, url))

    def _advance(self):
        for item in list(self.later):
            when, sessions, url = item
            if when <= self.t:
                if sessions is not None:
                    self.sess = list(sessions)
                if url is not None:
                    self.url_now = url
                self.later.remove(item)

    # the desktop
    def say(self, status, text):
        pass

    def warm(self):
        self.events.append(("warm",))

    def sessions(self):
        self._advance()
        return None if self.sess is None else list(self.sess)

    def brave_sound(self):
        return self.sound

    def pause(self, ss):
        self.events.append(("pause", len(ss)))
        self.sess = [OFF if s.playing else s for s in self.sess]

    def url(self, win):
        self._advance()
        return self.url_now

    def title(self, hwnd):
        return self.title_now

    def front(self):
        return self.front_hwnd

    def is_brave(self, hwnd):
        return self.brave

    def bring_up(self, win):
        self.events.append(("up", win.NativeWindowHandle))
        return self.up

    def window(self, hwnd):
        return Win(hwnd)

    def netflix_window(self, wait_s):
        self.events.append(("netflix_window",))
        return self.nf_hwnd

    def play_paused(self, s):
        self.events.append(("play_paused", s.status))
        return "played the paused one"

    page_says = None          # the OCR read "Who's watching?" etc.: click_play's text

    def click_play(self, win):
        if self.page_says is not None:
            self.events.append(("looked", win.NativeWindowHandle))
            return self.page_says
        self.clicks += 1
        self.events.append(("click", win.NativeWindowHandle))
        what = self.plays.pop(0) if self.plays else None
        if what == "play":
            self.at(self.start_after, sessions=[ON])
        elif what == "pause":
            self.at(self.start_after, sessions=[OFF])
        return True


class PageTest(unittest.TestCase):
    def test_states_from_the_address(self):
        for url, kind, vid in (
                (WATCH, "watch", "81234567"),
                ("https://www.netflix.com/watch/80057281", "watch", "80057281"),
                ("www.netflix.com/title/80057281", "details", "80057281"),
                ("netflix.com/in/title/80057281", "details", "80057281"),
                ("netflix.com/browse?jbv=80057281", "details", "80057281"),
                ("netflix.com/search?q=dark&jbv=80100172", "details", "80100172"),
                ("netflix.com/search?q=dark", "search", ""),
                ("netflix.com/browse", "browse", ""),
                ("www.netflix.com/", "browse", ""),
                ("netflix.com", "browse", ""),
                ("netflix.com/ProfilesGate", "never", ""),
                ("netflix.com/YourAccount", "never", ""),
                ("netflix.com/login", "never", ""),
                ("netflix.com/SignOut", "never", ""),
                ("youtube.com/watch?v=x", "other", ""),
                ("netflix.com.evil.com/watch/1", "other", ""),
                ("google.com/search?q=netflix.com/watch/1", "other", ""),
                ("", "none", "")):
            with self.subTest(url=url):
                p = nf.page(url)
                self.assertEqual((p.kind, p.id), (kind, vid))

    def test_sleeping_tabs(self):
        self.assertFalse(nf.tab_asleep(SimpleNamespace(Name="Netflix - Memory usage - 300 MB")))
        self.assertTrue(nf.tab_asleep(SimpleNamespace(Name="Netflix")))
        self.assertFalse(nf.tab_asleep(mock.Mock()))          # a name that isn't text
        self.assertFalse(nf.tab_asleep(None))
        self.assertEqual(nf.wait_after_switch(SimpleNamespace(Name="Netflix")), nf.ASLEEP_WAIT_S)
        self.assertEqual(nf.wait_after_switch(None), nf.SWITCH_WAIT_S)


class ResumeTest(unittest.TestCase):
    """State 2: /watch/ with no player listed."""

    def test_showing_tab_one_click_plays_well_under_two_seconds(self):
        d = FakeDesk()
        self.assertIsNone(nf.resume(Win(), wait_s=0.0, d=d))
        self.assertEqual(d.clicks, 1)
        self.assertLess(d.elapsed(), 1.0)                     # 2026-11-21: was ~8 s + $
        self.assertEqual(d.events[0], ("warm",))              # the look gets ready first

    def test_background_tab_starts_by_itself_no_click(self):
        d = FakeDesk()
        d.at(0.3, sessions=[ON])
        self.assertIsNone(nf.resume(Win(), wait_s=nf.SWITCH_WAIT_S, d=d))
        self.assertEqual(d.clicks, 0)

    def test_background_tab_no_player_clicks_after_the_short_wait(self):
        d = FakeDesk()
        self.assertIsNone(nf.resume(Win(), wait_s=nf.SWITCH_WAIT_S, d=d))
        self.assertEqual(d.clicks, 1)
        self.assertLess(d.elapsed(), 2.0)

    def test_sleeping_tab_waits_longer_for_autoplay(self):
        d = FakeDesk()
        d.at(3.0, sessions=[ON])                              # the reload plays by itself
        self.assertIsNone(nf.resume(Win(), wait_s=nf.ASLEEP_WAIT_S, d=d))
        self.assertEqual(d.clicks, 0)

    def test_a_paused_player_goes_to_play_session(self):
        d = FakeDesk()
        d.at(0.2, sessions=[OFF])
        self.assertEqual(nf.resume(Win(), wait_s=1.0, d=d), "played the paused one")
        self.assertIn(("play_paused", "Paused"), d.events)
        self.assertEqual(d.clicks, 0)

    def test_a_slow_start_never_gets_a_second_click(self):
        # 2026-11-22 12:48: Netflix started ~3 s after the click; the 2 s check missed it
        # and the second click paused it ("played it, and then paused it").
        d = FakeDesk(start_after=3.2)
        self.assertIsNone(nf.resume(Win(), d=d))
        self.assertEqual(d.clicks, 1)

    def test_second_click_when_the_first_did_nothing(self):
        d = FakeDesk(plays=(None, "play"))
        self.assertIsNone(nf.resume(Win(), d=d))
        self.assertEqual(d.clicks, 2)

    def test_a_paused_player_after_the_click_gets_one_more_click(self):
        d = FakeDesk(plays=("pause", "play"))
        self.assertIsNone(nf.resume(Win(), d=d))
        self.assertEqual(d.clicks, 2)

    def test_clicks_that_do_nothing_say_so(self):
        d = FakeDesk(plays=(None, None))
        self.assertEqual(nf.resume(Win(), d=d), browser.NETFLIX_STUCK)
        self.assertEqual(d.clicks, nf.CLICKS)

    def test_brave_not_brought_up_no_click(self):
        d = FakeDesk(up=False)
        self.assertEqual(nf.resume(Win(), d=d), browser.NETFLIX_STUCK)
        self.assertEqual(d.clicks, 0)

    def test_another_window_in_front_no_click(self):
        d = FakeDesk(front=5)
        self.assertEqual(nf.resume(Win(), d=d), browser.NETFLIX_STUCK)
        self.assertEqual(d.clicks, 0)

    def test_not_brave_no_click(self):
        d = FakeDesk(brave=False)
        nf.resume(Win(), d=d)
        self.assertEqual(d.clicks, 0)

    def test_only_on_the_player_page(self):
        for url in ("netflix.com/browse", "netflix.com/search?q=x", "youtube.com/watch?v=1",
                    "netflix.com/title/80057281"):
            with self.subTest(url=url):
                d = FakeDesk(url=url)
                self.assertEqual(nf.resume(Win(), d=d), browser.NETFLIX_STUCK)
                self.assertEqual(d.clicks, 0)

    def test_full_screen_hides_the_address_title_decides(self):
        d = FakeDesk(url="", title="Netflix")
        self.assertIsNone(nf.resume(Win(), d=d))
        self.assertEqual(d.clicks, 1)
        d = FakeDesk(url="", title="Something - YouTube")
        nf.resume(Win(), d=d)
        self.assertEqual(d.clicks, 0)

    def test_never_clicks_a_netflix_that_plays(self):
        d = FakeDesk(sessions=None, sound=0.2)            # no media list; Brave sounds
        self.assertIsNone(nf.resume(Win(), d=d))
        self.assertEqual(d.clicks, 0)

    def test_a_bounce_back_to_paused_is_not_playing(self):
        d = FakeDesk(plays=("play", "play"))
        real = d.click_play

        def click(win):
            ok = real(win)
            if d.clicks == 1:                    # plays for a moment, then pauses again
                d.at(0.35, sessions=[OFF])
            return ok
        d.click_play = click
        self.assertIsNone(nf.resume(Win(), d=d))
        self.assertEqual(d.clicks, 2)

    def test_the_stop_word_before_anything_no_click(self):
        import threading
        stop = threading.Event()
        stop.set()
        d = FakeDesk()
        self.assertEqual(nf.resume(Win(), wait_s=0.5, d=d, cancel=stop), nf.STOPPED)
        self.assertEqual(d.clicks, 0)

    def test_a_stop_after_the_first_click_no_second_click(self):
        import threading
        stop = threading.Event()
        d = FakeDesk(plays=(None, "play"))
        real = d.click_play

        def click(win):
            ok = real(win)
            stop.set()                                  # his own click / "terminate"
            return ok
        d.click_play = click
        self.assertEqual(nf.resume(Win(), d=d, cancel=stop), nf.STOPPED)
        self.assertEqual(d.clicks, 1)

    def test_the_page_turning_into_the_profile_gate_after_a_click(self):
        d = FakeDesk(plays=(None,))
        real = d.click_play

        def click(win):
            d.at(0.4, url="netflix.com/ProfilesGate")
            return real(win)
        d.click_play = click
        out = nf.resume(Win(), d=d)
        self.assertEqual(out, browser.NETFLIX_STUCK)
        self.assertEqual(d.clicks, 1)


class ClickPausedTest(unittest.TestCase):
    """State 1 after space did nothing: one checked click."""

    def test_click_plays_it(self):
        d = FakeDesk(sessions=[OFF])
        self.assertTrue(nf.click_paused(Win(), d=d))
        self.assertEqual(d.clicks, 1)

    def test_already_playing_no_click(self):
        d = FakeDesk(sessions=[ON])
        self.assertTrue(nf.click_paused(Win(), d=d))
        self.assertEqual(d.clicks, 0)

    def test_click_does_nothing(self):
        d = FakeDesk(sessions=[OFF], plays=(None,))
        self.assertFalse(nf.click_paused(Win(), d=d))
        self.assertEqual(d.clicks, 1)


class SoundAfterClickTest(unittest.TestCase):
    """2026-11-21 20:30: Windows' media list still said Paused while Netflix played, and
    the eyes ran 9 s for nothing. After a click Brave's own sound counts too."""

    def test_brave_sound_counts_after_a_click(self):
        d = FakeDesk(sessions=[OFF], plays=(None,), sound=0.05)
        d.other_brave_playing = lambda: False
        self.assertTrue(nf.click_paused(Win(), d=d))
        self.assertEqual(d.clicks, 1)

    def test_not_when_another_brave_video_plays(self):
        d = FakeDesk(sessions=[OFF], plays=(None,), sound=0.05)
        d.other_brave_playing = lambda: True
        self.assertFalse(nf.click_paused(Win(), d=d))

    def test_a_sounding_netflix_tab_is_never_clicked(self):
        # no Netflix in Windows' media list, but its tab has Brave's "Audio playing"
        d = FakeDesk(sessions=[OFF], plays=("pause",))
        d.site_sounding = lambda: True
        self.assertTrue(nf.click_paused(Win(), d=d))
        self.assertEqual(d.clicks, 0)           # a click would have paused it

    def test_before_a_click_only_the_media_list_counts(self):
        d = FakeDesk(sessions=[OFF], plays=("play",), sound=0.05)
        d.other_brave_playing = lambda: False
        self.assertTrue(nf.click_paused(Win(), d=d))
        self.assertEqual(d.clicks, 1)           # the sound didn't skip the click


def plain_tools(mem=None):
    t = tools.Tools.__new__(tools.Tools)
    t.memory = mem if mem is not None else SimpleNamespace(show=lambda title: None)
    return t


class ToolsWiringTest(unittest.TestCase):
    """tools._netflix_play / _netflix_open use the states; everything real is faked."""



    def test_background_watch_tab_waits_by_how_awake_it_is(self):
        import threading
        for name, wait in (("Netflix - Memory usage - 300 MB", nf.SWITCH_WAIT_S),
                           ("Netflix", nf.ASLEEP_WAIT_S)):
            t = plain_tools()
            t.cancel = threading.Event()
            win = Win()
            with mock.patch.object(browser, "netflix_tab",
                                   return_value=(win, SimpleNamespace(Name=name))), \
                    mock.patch.object(browser, "netflix_page", return_value=(win, WATCH)), \
                    mock.patch.object(nf, "resume", return_value=None) as res:
                t._netflix_play().run()
            self.assertEqual(res.call_args.kwargs["wait_s"], wait, name)
            self.assertIs(res.call_args.kwargs["cancel"], t.cancel)    # "terminate" reaches it

    def test_profile_page_is_never_clicked_and_says_so(self):
        from jarvis import winfocus
        t = plain_tools()
        win = Win()
        with mock.patch.object(browser, "netflix_tab", return_value=(win, None)), \
                mock.patch.object(browser, "active_url", return_value="netflix.com/ProfilesGate"), \
                mock.patch.object(winfocus, "bring_to_front") as front, \
                mock.patch.object(nf, "resume") as res, \
                mock.patch.object(browser, "netflix_full_screen") as full:
            plan = t._netflix_play()
            self.assertIsNone(plan.ask)
            out = plan.run()
        self.assertIsInstance(out, tools.Failed)              # the small agent goes on
        front.assert_called_once()
        res.assert_not_called()
        full.assert_not_called()


class PlaySessionTest(unittest.TestCase):
    """browser.play_session for a paused Netflix: space, then the click, then the small agent."""

    def run_it(self, key_starts=False, click_plays=False):
        import ctypes

        from jarvis import control

        class Clock:
            t = 1000.0

            def monotonic(self):
                return self.t

            def sleep(self, s):
                self.t += s
        state = {"s": OFF}

        class MS:
            def sessions(self):
                return [state["s"]]

            def act(self, cmd, s):
                return True

        def key(vk, *a):
            if a[1] == 0 and key_starts:
                state["s"] = ON
        u = ctypes.windll.user32
        with mock.patch.object(browser, "show_session", return_value=Win()), \
                mock.patch.object(browser, "time", Clock()), \
                mock.patch.object(browser, "bring_to_front"), \
                mock.patch.object(browser, "_netflix_sessions", side_effect=lambda: [state["s"]]), \
                mock.patch.object(control, "_focus_page"), \
                mock.patch.object(control, "_exe", return_value="claude.exe"), \
                mock.patch.object(u, "GetForegroundWindow", return_value=77), \
                mock.patch.object(u, "keybd_event", side_effect=key), \
                mock.patch.object(nf, "click_paused", return_value=click_plays) as click:
            out = browser.play_session(MS(), OFF)
        return out, click

    def test_space_works_no_click(self):
        out, click = self.run_it(key_starts=True)
        self.assertIsNone(out)
        click.assert_not_called()

    def test_space_fails_the_click_plays(self):
        out, click = self.run_it(click_plays=True)
        self.assertIsNone(out)
        click.assert_called_once()

    def test_space_and_click_fail(self):
        out, click = self.run_it()
        self.assertEqual(out, browser.NETFLIX_STUCK)
        click.assert_called_once()
        self.assertIsInstance(out, tools.Failed)


def line(text, *words):
    return {"t": text, "w": [list(w) for w in words]}


class JudgeWordsTest(unittest.TestCase):
    """What the local OCR read in the middle of the page decides the click."""

    REGION = (420, 325, 1700, 1010)

    def test_whos_watching_and_profiles_are_never_clicked(self):
        for words in (["Who's watching?"], ["Who’s watching?"], ["Whos watching?"],
                      ["Sam", "Kids", "Manage Profiles"], ["Add Profile"]):
            with self.subTest(words=words):
                self.assertEqual(nf.judge_words([line(t) for t in words], self.REGION),
                                 ("gate", None))

    def test_account_and_plan_messages(self):
        for t in ("Your Netflix account is in use on too many devices",
                  "Upgrade your plan to watch on more screens", "Sign In",
                  "Your device isn't part of the Netflix Household for this account"):
            with self.subTest(t=t):
                self.assertEqual(nf.judge_words([line(t)], self.REGION)[0], "account")

    def test_continue_watching_button_is_the_point(self):
        lines = [line("Are you still watching?"),
                 line("Continue Watching", ("Continue", 500, 300, 120, 30),
                      ("Watching", 630, 300, 130, 30)),
                 line("Back to Browse")]
        self.assertEqual(nf.judge_words(lines, self.REGION), ("continue", (1050, 640)))

    def test_plain_player_text_clicks_the_middle(self):
        for lines in ([], [line("A chemistry teacher turns to a life of crime.")],
                      [line("Continue Watching for Sam")], [{"bad": 1}, "junk"]):
            self.assertEqual(nf.judge_words(lines, self.REGION), ("", None))


class RealDesktopTest(unittest.TestCase):
    """The real Desktop's own guards, with user32, the window rect, the OCR and the clock
    faked."""

    def click(self, front=77, rect=(100, 50, 2020, 1130), doc=(100, 165, 2020, 1130),
              lines=(), ocr_error=None):
        u = mock.Mock()
        u.GetForegroundWindow.return_value = front
        ocr = mock.Mock(return_value=list(lines), side_effect=ocr_error)
        with mock.patch.object(nf, "user32", u), \
                mock.patch.object(nf.time, "sleep"), \
                mock.patch.object(eyes, "_per_monitor_dpi"), \
                mock.patch.object(eyes, "window_rect", return_value=rect), \
                mock.patch.object(nf, "_doc_rect", return_value=doc), \
                mock.patch.object(nf.Desktop, "ocr", ocr), \
                _NO_CLICK_OFF():
            ok = nf.Desktop().click_play(Win())
        self.ocr = ocr
        return ok, u

    def test_clicks_the_middle_of_the_page_and_puts_the_cursor_back(self):
        ok, u = self.click()
        self.assertIs(ok, True)
        self.assertEqual(self.ocr.call_args.args[-1], (420, 325, 1700, 1010))   # read first
        self.assertEqual(u.SetCursorPos.call_args_list[0], mock.call(1060, 647))
        self.assertEqual(u.mouse_event.call_count, 2)
        self.assertEqual(u.SetCursorPos.call_count, 2)          # put back afterwards

    def test_whos_watching_on_the_page_no_click(self):
        ok, u = self.click(lines=[line("Who's watching?")])
        self.assertFalse(ok)
        u.mouse_event.assert_not_called()
        ok, u = self.click(lines=[line("Upgrade your plan")])
        self.assertEqual(ok, nf.ACCOUNT_NOTE)
        u.mouse_event.assert_not_called()

    def test_continue_watching_is_clicked_on_its_button(self):
        ok, u = self.click(lines=[line("Continue Watching", ("Continue", 500, 300, 120, 30),
                                       ("Watching", 630, 300, 130, 30))])
        self.assertIs(ok, True)
        self.assertEqual(u.SetCursorPos.call_args_list[0], mock.call(1050, 640))

    def test_no_look_no_click(self):
        ok, u = self.click(ocr_error=RuntimeError("OCR helper didn't answer"))
        self.assertIs(ok, False)
        u.mouse_event.assert_not_called()

    def test_no_click_when_brave_isnt_in_front(self):
        ok, u = self.click(front=5)
        self.assertFalse(ok)
        u.mouse_event.assert_not_called()

    def test_window_too_small_or_odd_page_rect(self):
        ok, u = self.click(rect=(0, 0, 150, 100))
        self.assertFalse(ok)
        u.mouse_event.assert_not_called()
        self.ocr.assert_not_called()
        ok, u = self.click(doc=(-5000, 0, 10, 10))              # not inside: window middle
        self.assertTrue(ok)
        self.assertEqual(u.SetCursorPos.call_args_list[0], mock.call(1060, 590))

    def test_one_ocr_helper_shared_with_labels(self):
        from jarvis import labels
        mine = mock.Mock()
        with mock.patch.object(labels, "_inst",
                               SimpleNamespace(_desk=SimpleNamespace(ocr_helper=mine))):
            self.assertIs(nf._ocr_helper(), mine)
        fake_class = mock.Mock(return_value="own helper")       # never a real process
        with mock.patch.object(labels, "_inst", None), \
                mock.patch.object(labels, "OcrHelper", fake_class), \
                mock.patch.object(nf, "_OCR", None):
            self.assertEqual(nf._ocr_helper(), "own helper")
            self.assertEqual(nf._ocr_helper(), "own helper")
        fake_class.assert_called_once()

    def test_warm_starts_the_helper_once_in_the_background(self):
        helper = SimpleNamespace(_proc=None, recognize=mock.Mock())
        started = []

        class Now:                                  # runs the thread's work right away
            def __init__(self, target, daemon=None, name=None):
                self.target = target
                started.append(name)

            def start(self):
                self.target()
        with mock.patch.object(nf, "_ocr_helper", return_value=helper), \
                mock.patch("threading.Thread", Now), \
                mock.patch.object(nf.Desktop, "warm", _REAL_WARM):
            nf.Desktop().warm()
            helper.recognize.assert_called_once()
            helper._proc = object()                 # running: nothing more to do
            nf.Desktop().warm()
            helper.recognize.assert_called_once()
        self.assertEqual(started, ["netflix-ocr-warm", "netflix-ocr-warm"])

    def test_reads_go_through_browser(self):
        d = nf.Desktop()
        with mock.patch.object(browser, "_netflix_sessions", return_value=[ON]):
            self.assertEqual(d.sessions(), [ON])
        with mock.patch.object(browser, "active_url", return_value=mock.Mock()):
            self.assertEqual(d.url(Win()), "")                  # never a non-text address
        with mock.patch.object(browser, "active_url", side_effect=RuntimeError):
            self.assertEqual(d.url(Win()), "")


class NetflixTabTest(unittest.TestCase):
    """browser.netflix_tab with a fake Brave (UI Automation faked): which Netflix tab."""

    def find(self, windows):
        import uiautomation as auto
        wins = [SimpleNamespace(Name=title, NativeWindowHandle=i, tabs=[
            SimpleNamespace(ControlTypeName="TabItemControl", Name=n) for n in names])
            for i, (title, names) in enumerate(windows)]
        with mock.patch.object(browser, "app_windows", return_value=wins), \
                mock.patch.object(auto, "WalkControl",
                                  side_effect=lambda w, maxDepth=14: [(c, 1) for c in w.tabs]):
            found = browser.netflix_tab()
        if found is None:
            return None
        win, tab = found
        return win.NativeWindowHandle, (tab.Name if tab is not None else None)

    def test_the_showing_one_wins(self):
        self.assertEqual(self.find([("Gmail - Brave", ["Gmail", "Netflix"]),
                                    ("Netflix - Brave", ["Netflix"])]), (1, None))

    def test_the_one_playing_sound_then_the_newest(self):
        self.assertEqual(self.find([("Gmail - Brave", [
            "Netflix - Audio playing - Memory usage - 300 MB", "Gmail", "Netflix"])]),
            (0, "Netflix - Audio playing - Memory usage - 300 MB"))
        self.assertEqual(self.find([("Gmail - Brave", ["Netflix - old", "Gmail",
                                                       "Netflix - new"])]),
                         (0, "Netflix - new"))

    def test_a_youtube_video_about_netflix_is_not_netflix(self):
        self.assertIsNone(self.find([("Top 10 Netflix shows - YouTube - Brave",
                                      ["Top 10 Netflix shows - YouTube"])]))
        self.assertIsNone(self.find([]))


class DocRectTest(unittest.TestCase):
    def test_the_largest_page_is_the_one_clicked(self):
        import uiautomation as auto

        def doc(l, t, r, b):
            return SimpleNamespace(ControlTypeName="DocumentControl",
                                   BoundingRectangle=SimpleNamespace(left=l, top=t, right=r,
                                                                     bottom=b))
        ctrls = [doc(1500, 115, 1920, 1032), doc(0, 115, 1500, 1032)]   # side panel first
        with mock.patch.object(auto, "WalkControl",
                               return_value=[(c, 7) for c in ctrls]):
            self.assertEqual(nf._doc_rect(Win()), (0, 115, 1500, 1032))
        with mock.patch.object(auto, "WalkControl", side_effect=RuntimeError):
            self.assertIsNone(nf._doc_rect(Win()))


def _NO_CLICK_OFF():
    """The module keeps Desktop.click_play faked; RealDesktopTest needs the real
    method back (with the mouse itself faked)."""
    return mock.patch.object(nf.Desktop, "click_play", _REAL_CLICK)


# ---- 2026-11-27: Brooklyn Nine-Nine (19:31, 23:09, 23:58) ---------------------------------

class GrayTest(unittest.TestCase):
    """The picture OCR reads: until 2026-11-27 its 16-bit sums wrapped round, so white
    came out as 58 and dark pages had almost no contrast."""

    def test_bright_pixels_stay_bright(self):
        import numpy as np
        rgb = np.array([[[255, 255, 255], [128, 128, 128], [20, 20, 20], [0, 0, 0]]],
                       np.uint8)
        g = nf.gray_of(rgb)
        self.assertEqual(g.dtype, np.uint8)
        self.assertEqual(g.tolist(), [[255, 128, 20, 0]])
        v = np.arange(256, dtype=np.uint8)
        ramp = nf.gray_of(np.stack([v, v, v], -1)[None])[0]
        self.assertTrue((np.diff(ramp.astype(int)) >= 0).all())     # never folds back

    def test_desktop_ocr_sends_the_fixed_gray(self):
        import numpy as np
        rgb = np.full((40, 60, 3), 20, np.uint8)
        rgb[10:20, 10:50] = 255
        helper = mock.Mock()
        helper.recognize.return_value = []
        d = nf.Desktop()
        with mock.patch.object(eyes, "capture", return_value=rgb), \
                mock.patch.object(nf, "_ocr_helper", return_value=helper):
            d.ocr((0, 0, 60, 40))
        sent = helper.recognize.call_args.args[0]
        self.assertEqual(int(sent.max()), 255)


if __name__ == "__main__":
    unittest.main()
