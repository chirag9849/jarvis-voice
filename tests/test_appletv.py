"""Apple TV in its own Windows app, never tv.apple.com in Brave (design note:
"Apple TV should run on the Apple TV app on my PC, not the Apple TV browser").

A made-up Apple TV built from plain objects shaped like a WinUI app in UI Automation (a
NavigationView pane with Home / Store / Library and the search box, a results grid, a
title's page with Play / Buy / Rent, the player's buttons), on a fake clock, with a fake
launcher, fake media sessions, fake keys, clicks and focus. Never the real Apple TV,
windows, keys, mouse, media, network or data/."""
from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import appletv, brain, catalog, control, extras, media, tools

HWND = 4711
APP = "AppleInc.AppleTVWin_nzyj5cx40ttqa!App"


class Ctrl:
    """A control: kind, name, children (a list or a function), its own invoke / click
    handlers. No invoke handler = no Invoke pattern."""

    def __init__(self, kind, name="", kids=(), *, aid="", invoke=None, click=None,
                 value=None, rect=None, offscreen=False, world=None, focus_key=None):
        self.ControlTypeName = kind
        self.Name = name
        self.AutomationId = aid
        self.HelpText = ""
        self.IsOffscreen = offscreen
        self.IsEnabled = True
        self._kids = kids
        self._invoke = invoke
        self._click = click if click is not None else invoke
        self._value = value
        self._world = world
        self._focus_key = focus_key
        r = rect or (0, 0, 120, 40)
        self.BoundingRectangle = SimpleNamespace(left=r[0], top=r[1], right=r[2], bottom=r[3])

    def GetChildren(self):
        return list(self._kids() if callable(self._kids) else self._kids)

    def GetInvokePattern(self):
        if self._invoke is None:
            return None
        return SimpleNamespace(Invoke=self._invoke)

    def GetValuePattern(self):
        return self._value

    def GetSelectionItemPattern(self):
        return None

    def GetScrollItemPattern(self):
        return None

    @property
    def HasKeyboardFocus(self):
        return self._world is not None and self._world.focus_on == self._focus_key

    def SetFocus(self):
        if self._world is not None:
            self._world.focus_on = self._focus_key


class Value:
    def __init__(self, world):
        self.world = world

    @property
    def Value(self):
        return self.world.query

    def SetValue(self, text):
        self.world.query = text


class FakeSession:
    def __init__(self, status, title="Ted Lasso", app=APP):
        self.app, self.status, self.title, self.artist = app, status, title, ""

    @property
    def playing(self):
        return self.status == "Playing"


MONEY = re.compile(r"(?i)buy|rent|trial|subscribe|try it free|sign in|₹")


class World:
    """Apple TV on a fake clock, and the Desktop jarvis.appletv talks to."""

    def __init__(self, *, running=True, window_after=0.0, ui_after=0.0, page="home",
                 signin=False, results=None, details=None, live_search=False):
        self.t = 0.0
        self.running = running
        self.started_at = -100.0 if running else None
        self.window_after, self.ui_after = window_after, ui_after
        self.page = page
        self.signin = signin
        self.query = ""
        self.searched = []
        # results: [(own name, title text, invokable)]
        self.results = results if results is not None else [
            ("Ted Lasso: Behind the Scenes", "", True), ("Ted Lasso", "", True),
            ("Teddy", "", True)]
        self.details = details if details is not None else {
            "Ted Lasso": ["Back", "Play S1, E1", "Play Trailer", "Buy Season 1 ₹490"]}
        self.opened = None
        self.sessions_list: list = []
        self.full = False
        self.front_hwnd = HWND if running else 0
        self.keys: list[str] = []
        self.clicks: list[str] = []
        self.said: list[tuple] = []
        self.invoked: list[str] = []
        self.wrong: list[str] = []
        self.launches = 0
        self.focus = ("PaneControl", "", True)
        self.focus_on = None
        self.sound_level = 0.0
        self.age_s = 100.0
        self.query_button = True
        self.full_button = True
        self.f11_works = False
        self.eyes_works = False
        self.eyes_calls = 0
        self.media_ok = True
        self.play_delay = 1.0
        self.started_play_at = None
        self.live_search = live_search
        self.skip_buttons = True
        self.minimized_ = False
        self.bring_ok = True

    # ---- Desktop -------------------------------------------------------------------
    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s
        self._tick()

    def _tick(self):
        if self.started_play_at is not None and self.t - self.started_play_at >= self.play_delay:
            self.sessions_list = [FakeSession("Playing", self.opened or "Ted Lasso")]
            self.page = "player"
            self.started_play_at = None

    def say(self, status, text=None):
        self.said.append((status, text))

    def age(self):
        if not self.running:
            return None
        return self.age_s if self.started_at < 0 else self.t - self.started_at

    def window(self):
        if not self.running or self.t - self.started_at < self.window_after:
            return 0
        return HWND

    def root(self, hwnd):
        assert hwnd == HWND
        return Ctrl("WindowControl", "Apple TV", self._tree)

    def launch(self):
        self.launches += 1
        if not self.running:
            self.running = True
            self.started_at = self.t
            self.front_hwnd = HWND

    def minimized(self, hwnd):
        return self.minimized_

    def bring_up(self, hwnd):
        if self.bring_ok:
            self.front_hwnd = hwnd
            self.minimized_ = False
        return self.bring_ok

    def front(self):
        return self.front_hwnd

    def front_is_app(self):
        return self.front_hwnd == HWND

    def is_full(self, hwnd):
        return self.full

    def press(self, hwnd, keys):
        if self.front_hwnd != hwnd:
            return False
        self.keys.append(keys)
        if keys == "enter" and self.focus_on == "search":
            self._submit()
        if keys == "space" and self.sessions_list:
            s = self.sessions_list[0]
            s.status = "Paused" if s.status == "Playing" else "Playing"
        if keys == "f11" and self.f11_works:
            self.full = True
        if keys == "esc":
            self.full = False
        return True

    def focused(self):
        return self.focus

    def has_focus(self, ctrl):
        return ctrl.HasKeyboardFocus

    def set_focus(self, ctrl):
        ctrl.SetFocus()
        return True

    def set_value(self, ctrl, text):
        p = ctrl.GetValuePattern()
        if p is None:
            return False
        p.SetValue(text)
        if self.live_search:
            self._submit()
        return True

    def sessions(self):
        return list(self.sessions_list) if self.media_ok else None

    def act(self, cmd, s):
        if not self.media_ok:
            return False
        if cmd == "pause":
            s.status = "Paused"
        elif cmd == "play":
            s.status = "Playing"
        elif cmd in ("next", "previous"):
            self.invoked.append(f"media {cmd}")
        return True

    def sound(self, seconds):
        self.t += seconds
        return self.sound_level

    def click(self, hwnd, ctrl):
        if self.front_hwnd != hwnd:
            return False
        self.clicks.append(ctrl.Name)
        if ctrl._click is None:
            return False
        ctrl._click()
        return True

    def eyes_full_screen(self, hwnd):
        self.eyes_calls += 1
        if self.eyes_works:
            self.full = True
        return self.eyes_works

    # ---- the app's UI ----------------------------------------------------------------
    def _submit(self):
        self.searched.append(self.query)
        self.page = "search"

    def _press(self, name, then=None):
        def go():
            self.invoked.append(name)
            if MONEY.search(name):
                self.wrong.append(name)
                raise AssertionError(f"pressed {name!r}")
            if then is not None:
                then()
        return go

    def _open(self, title):
        def go():
            self.opened = title
            self.page = "details"
        return go

    def _play(self):
        self.started_play_at = self.t

    def _tree(self):
        if self.t - self.started_at < self.ui_after:
            return []
        if self.signin:
            return [Ctrl("TextControl", "Sign in with your Apple Account"),
                    Ctrl("ButtonControl", "Sign In", invoke=self._press("Sign In"))]
        box = Ctrl("EditControl", "Search", aid="TextBox", value=Value(self), world=self,
                   focus_key="search", rect=(10, 10, 200, 40))
        qb = [Ctrl("ButtonControl", "Search", aid="QueryButton",
                   invoke=self._press("search button", self._submit))] \
            if self.query_button else []
        pane = Ctrl("PaneControl", "", [
            Ctrl("GroupControl", "", [box] + qb),
            Ctrl("ListItemControl", "Home", invoke=self._press("Home")),
            Ctrl("ListItemControl", "Apple TV+", invoke=self._press("Apple TV+")),
            Ctrl("ListItemControl", "Store", invoke=self._press("Store")),
            Ctrl("ListItemControl", "Library", invoke=self._press("Library")),
            Ctrl("ListItemControl", "Ted Lasso", invoke=self._press("sidebar Ted Lasso")),
        ], aid="PaneRoot")
        return [pane, Ctrl("PaneControl", "", self._content, aid="ContentRoot")]

    def _content(self):
        if self.page == "home":
            return [Ctrl("TextControl", "Up Next"),
                    Ctrl("ButtonControl", "Play", invoke=self._press("hero Play"),
                         rect=(300, 100, 400, 140))]
        if self.page == "search":
            out = []
            for i, (own, text, inv) in enumerate(self.results):
                title = text or own
                kids = [Ctrl("TextControl", text, rect=(300, 100 + 60 * i, 500, 130 + 60 * i))] \
                    if text else []
                out.append(Ctrl("ListItemControl", own, kids,
                                invoke=self._open(title) if inv else None,
                                click=self._open(title),
                                rect=(300, 100 + 60 * i, 500, 150 + 60 * i)))
            return [Ctrl("ListControl", "Top Results", out)]
        if self.page == "details":
            names = self.details.get(self.opened, [])
            return [Ctrl("TextControl", self.opened or "")] + [
                Ctrl("ButtonControl", n, rect=(300, 200 + 50 * i, 420, 240 + 50 * i),
                     invoke=self._press(n, self._play if re.match(
                         r"(?i)^(?:play|resume|continue)", n) else None))
                for i, n in enumerate(names)]
        if self.page == "player":
            playing = bool(self.sessions_list) and self.sessions_list[0].playing
            btns = [Ctrl("ButtonControl", "Pause" if playing else "Play",
                         invoke=self._press("player " + ("Pause" if playing else "Play"),
                                            self._toggle))]
            if self.full_button:
                btns.append(Ctrl("ButtonControl", "Exit Full Screen" if self.full else
                                 "Full Screen", invoke=self._press("full", self._full)))
            if self.skip_buttons:
                btns += [Ctrl("ButtonControl", "Skip Forward 15 Seconds",
                              invoke=self._press("skip fwd")),
                         Ctrl("ButtonControl", "Skip Back 15 Seconds",
                              invoke=self._press("skip back"))]
            return btns
        return []

    def _toggle(self):
        if self.sessions_list:
            s = self.sessions_list[0]
            s.status = "Paused" if s.status == "Playing" else "Playing"

    def _full(self):
        self.full = not self.full


class Base(unittest.TestCase):
    def setUp(self):
        appletv._done_asking()
        self.addCleanup(appletv._done_asking)

    def use(self, w):
        p = mock.patch.object(appletv, "DESKTOP", w)
        p.start()
        self.addCleanup(p.stop)
        return w


# ---- the words ----------------------------------------------------------------------

class WordsTest(Base):
    def setUp(self):
        super().setUp()
        self.w = self.use(World())
        self.w.front_hwnd = 1                      # something else in front

    def m(self, text, alt=None):
        return appletv.match(text, alt)

    def test_open(self):
        for t in ("open Apple TV", "Hey Jarvis, open Apple TV.", "launch the Apple TV app",
                  "start Apple TV", "Apple TV kholo", "switch to Apple TV",
                  "Jarvis could you open apple tv please", "go to tv.apple.com",
                  "open AppleTV"):
            self.assertEqual(self.m(t), ("appletv", {"op": "open"}), t)

    def test_play_a_title_keeps_his_spelling(self):
        cases = {
            "play Ted Lasso on Apple TV": "Ted Lasso",
            "Play Ted Lasso on Apple TV+.": "Ted Lasso",
            "watch Severance on apple tv plus": "Severance",
            "open Apple TV and play Slow Horses": "Slow Horses",
            "Apple TV pe Severance chalao": "Severance",
            "Severance Apple TV pe lagao": "Severance",
            "on Apple TV, play The Morning Show": "The Morning Show",
            "put on Silo on Apple TV": "Silo",
            "play the show Severance on Apple TV": "Severance",
            "Hey Jarvis play Mr. Robot on Apple TV": "Mr Robot",
        }
        for t, title in cases.items():
            self.assertEqual(self.m(t), ("appletv", {"op": "play_title", "title": title}), t)

    def test_search_and_open_a_title(self):
        self.assertEqual(self.m("search Apple TV for Severance"),
                         ("appletv", {"op": "search", "title": "Severance"}))
        self.assertEqual(self.m("search for the morning show on apple tv"),
                         ("appletv", {"op": "search", "title": "the morning show"}))
        self.assertEqual(self.m("open Silo on Apple TV"),
                         ("appletv", {"op": "open_title", "title": "Silo"}))

    def test_nothing_named_is_play(self):
        for t in ("play Apple TV", "resume Apple TV", "continue watching on Apple TV",
                  "play something on Apple TV", "play it on Apple TV", "Apple TV chalao"):
            got = self.m(t)
            self.assertEqual(got, ("appletv", {"op": "play"}), t)

    def test_player_requests_named(self):
        cases = {
            "pause Apple TV": {"op": "pause"}, "Apple TV pause karo": {"op": "pause"},
            "stop Apple TV": {"op": "pause"},
            "Apple TV full screen": {"op": "full_screen"},
            "make Apple TV full screen": {"op": "full_screen"},
            "exit full screen on Apple TV": {"op": "exit_full_screen"},
            "skip 30 seconds on Apple TV": {"op": "forward", "seconds": 30},
            "rewind 10 seconds on apple tv": {"op": "back", "seconds": 10},
            "next episode on Apple TV": {"op": "next"},
        }
        for t, args in cases.items():
            self.assertEqual(self.m(t), ("appletv", args), t)

    def test_volume_is_its_own_level(self):
        self.assertEqual(self.m("Apple TV volume 40"),
                         ("volume", {"direction": "set", "app": "apple tv", "level": 40}))
        self.assertEqual(self.m("turn Apple TV down"),
                         ("volume", {"direction": "down", "app": "apple tv"}))

    def test_not_requests_or_not_ours(self):
        for t in ("Apple TV is so expensive", "is Severance on Apple TV",
                  "I watched Ted Lasso on Apple TV yesterday", "close Apple TV",
                  "play Netflix", "pause", "full screen", "open Prime Video", "Apple TV"):
            self.assertIsNone(self.m(t), t)

    def test_unnamed_player_keys_only_with_apple_tv_in_front(self):
        self.assertIsNone(self.m("full screen"))
        self.w.front_hwnd = HWND
        self.assertEqual(self.m("full screen"), ("appletv", {"op": "full_screen"}))
        self.assertEqual(self.m("skip 30 seconds"),
                         ("appletv", {"op": "forward", "seconds": 30}))
        self.assertEqual(self.m("exit full screen"), ("appletv", {"op": "exit_full_screen"}))
        # Play / pause / volume with no app named stay the fast lane's (what plays).
        for t in ("pause", "play", "volume up", "next song"):
            self.assertIsNone(self.m(t), t)

    def test_second_hearing(self):
        got = ("appletv", {"op": "play_title", "title": "Ted Lasso"})
        self.assertEqual(self.m("play Ted Lasso on Apple TV",
                                "Play Ted Lasso on Apple TV+"), got)
        # The other hearing names Apple TV but in other words: still Apple TV.
        self.assertEqual(self.m("play Ted Lasso on Apple TV", "play ted lasso apple tv"), got)
        # A TV line said something else entirely: Claude decides.
        self.assertIsNone(self.m("play Ted Lasso on Apple TV", "the weather is nice today"))
        self.assertIsNone(self.m("pause Apple TV", "open Apple TV"))

    def test_titles(self):
        self.assertEqual(appletv.clean_title("the show Severance on Apple TV"), "Severance")
        self.assertEqual(appletv.core_title("Ted Lasso season 2"), "Ted Lasso")
        self.assertEqual(appletv.core_title("Severance S2E3"), "Severance")
        self.assertEqual(appletv.core_title("Silo"), "Silo")
        self.assertTrue(appletv.names_it("Apple TV+"))
        self.assertTrue(appletv.names_it("tv.apple.com"))
        self.assertFalse(appletv.names_it("Apple Music"))
        self.assertFalse(appletv.names_it(None))

    def test_score(self):
        self.assertEqual(appletv.score("ted lasso", "Ted Lasso, Comedy, TV Show"), 1.0)
        self.assertEqual(appletv.score("slow horses", "Slow Horses - Season 4"), 1.0)
        self.assertGreaterEqual(appletv.score("ted lass so", "Ted Lasso"), appletv.MIN_SCORE)
        self.assertGreaterEqual(appletv.score("morning show", "The Morning Show"),
                                appletv.MIN_SCORE)
        self.assertLess(appletv.score("the morning show", "Morning Show Mysteries"),
                        appletv.MIN_SCORE)
        self.assertLess(appletv.score("silo", "Sicario"), appletv.MIN_SCORE)


class AnswerTest(Base):
    def test_which_show_then_his_answer_plays_it(self):
        w = self.use(World(page="home"))
        out = appletv.play(w)
        self.assertIsInstance(out, tools.Question)
        self.assertEqual(out.text, "Which show or film on Apple TV?")
        self.assertEqual(w.invoked, [])                  # the home page's Play untouched
        self.assertTrue(appletv.title_pending())
        self.assertEqual(appletv.match("Ted Lasso"),
                         ("appletv", {"op": "play_title", "title": "Ted Lasso"}))
        self.assertFalse(appletv.title_pending())        # one answer only
        self.assertIsNone(appletv.match("Ted Lasso"))

    def test_answer_forms(self):
        self.assertEqual(appletv.answer_title("Play Ted Lasso"), "Ted Lasso")
        self.assertEqual(appletv.answer_title("Severance please"), "Severance")
        self.assertEqual(appletv.answer_title("The Morning Show on Apple TV"),
                         "The Morning Show")
        for t in ("never mind", "nothing", "open Spotify", "Spotify chalao",
                  "what time is it", "pause", "something", "terminate"):
            self.assertIsNone(appletv.answer_title(t), t)

    def test_answer_window_ends(self):
        w = self.use(World())
        appletv._ask_title(w)
        w.t += appletv.ANSWER_S + 1
        self.assertFalse(appletv.title_pending())
        self.assertIsNone(appletv.match("Ted Lasso"))

    def test_a_new_command_isnt_an_answer(self):
        w = self.use(World())
        appletv._ask_title(w)
        self.assertEqual(appletv.match("pause Apple TV"), ("appletv", {"op": "pause"}))
        self.assertFalse(appletv.title_pending())


# ---- Claude's choices land on the app -------------------------------------------------

class RouteTest(Base):
    def setUp(self):
        super().setUp()
        self.w = self.use(World())
        self.w.front_hwnd = 1

    def test_claude_choices(self):
        r = appletv.route
        self.assertEqual(r("put Severance on in Apple TV", "netflix_open",
                           {"title": "Severance"}),
                         ("appletv", {"op": "play_title", "title": "Severance"}))
        self.assertEqual(r("can you get Apple TV going", "open_app", {"name": "Apple TV"}),
                         ("appletv", {"op": "open"}))
        self.assertEqual(r("Apple TV, pause it", "media", {"action": "pause",
                                                          "app": "apple tv"}),
                         ("appletv", {"op": "pause"}))
        self.assertEqual(r("Apple TV ko bada karo", "app_control",
                           {"app": "video player", "action": "full_screen"}),
                         ("appletv", {"op": "full_screen"}))
        self.assertEqual(r("whatever is on apple tv, next one", "next_episode", {}),
                         ("appletv", {"op": "next"}))
        # Only the model said Apple TV: opening it, nothing else.
        self.assertEqual(r("open the TV app", "open_app", {"name": "Apple TV"}),
                         ("appletv", {"op": "open"}))
        self.assertIsNone(r("play Ted Lasso", "netflix_open", {"title": "Ted Lasso"}))

    def test_questions_stay_web_searches_and_other_tools_stay(self):
        r = appletv.route
        self.assertIsNone(r("what's new on Apple TV", "web_search",
                            {"query": "new on Apple TV"}))
        self.assertIsNone(r("turn on subtitles in Apple TV", "screen_task",
                            {"goal": "turn on subtitles", "app": "apple tv"}))
        self.assertIsNone(r("move Apple TV to screen 2", "window",
                            {"action": "move", "app": "Apple TV", "monitor": 2}))

    def test_several_actions_each_by_its_own_tool(self):
        text = "open Apple TV and play Ted Lasso"
        self.assertEqual(appletv.route(text, "open_app", {"name": "Apple TV"}, multi=True),
                         ("appletv", {"op": "open"}))
        self.assertEqual(appletv.route(text, "netflix_open", {"title": "Ted Lasso"},
                                       multi=True),
                         ("appletv", {"op": "play_title", "title": "Ted Lasso"}))

    def test_answer_through_claude(self):
        appletv._ask_title(self.w)
        self.assertEqual(appletv.route("Ted Laso", "netflix_open", {"title": "Ted Lasso"},
                                       answering=True),
                         ("appletv", {"op": "play_title", "title": "Ted Lasso"}))
        self.assertIsNone(appletv.route("Ted Laso", "netflix_open", {"title": "Ted Lasso"},
                                        answering=True))      # asked once, answered once

    def test_brain_sanity_check(self):
        with mock.patch("jarvis.secondbrain.is_running", return_value=False):
            got = brain.sanity_check("put Severance on in Apple TV", "netflix_open",
                                     {"title": "Severance"})
            self.assertEqual(got, ("appletv", {"op": "play_title", "title": "Severance"}))
            got = brain.sanity_check("open Apple TV", "open_app", {"name": "Apple TV"})
            self.assertEqual(got, ("appletv", {"op": "open"}))
            # Talk about Apple TV isn't a request (a design rule).
            got = brain.sanity_check("Apple TV is so overpriced", "open_app",
                                     {"name": "Apple TV"})
            self.assertNotEqual(got[0], "appletv")


# ---- tools / control / media wiring -------------------------------------------------

class WiringTest(Base):
    def setUp(self):
        super().setUp()
        self.w = self.use(World())

    def t(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {"video_full_screen": True}}
        return t

    def test_open_app_is_the_app_never_the_website(self):
        self.assertIsNone(tools.web_app("Apple TV"))
        self.assertIsNone(tools.web_app("apple tv plus"))
        t = self.t()
        for name in ("Apple TV", "apple tv app", "Apple TV+", "tv.apple.com"):
            plan = t.plan("open_app", {"name": name})
            self.assertEqual(plan.label, "Opening Apple TV", name)
        with mock.patch("subprocess.Popen") as popen, \
                mock.patch("os.startfile") as start:
            self.w.front_hwnd = 1
            self.assertIsNone(t.plan("open_app", {"name": "Apple TV"}).run())
            popen.assert_not_called()
            start.assert_not_called()
        self.assertEqual(self.w.front_hwnd, HWND)

    def test_internal_spec_and_validation(self):
        spec = tools.SPEC_BY_NAME["appletv"]
        self.assertTrue(spec.get("internal"))
        self.assertEqual(tools.validate("appletv", {"op": "play_title", "title": "Silo"}),
                         {"op": "play_title", "title": "Silo"})
        with self.assertRaises(tools.ToolError):
            tools.validate("appletv", {"op": "buy"})
        visible = {s["name"] for s in tools.SPECS if not s.get("internal")}
        self.assertNotIn("appletv", visible)              # never a Claude tool
        with self.assertRaises(tools.ToolError):
            appletv.make_plan("buy")

    def test_media_naming_apple_tv_goes_to_the_app(self):
        t = self.t()
        with mock.patch.object(media, "shared", side_effect=AssertionError("real media")):
            self.assertEqual(t.plan("media", {"action": "pause", "app": "Apple TV"}).label,
                             "Pause  ·  Apple TV")
            self.assertEqual(t.plan("media", {"action": "play", "app": "apple tv"}).label,
                             "▶  Apple TV")

    def test_media_play_of_its_session_goes_full_screen(self):
        s = media.Session(APP, "Paused", "Severance")
        fake = mock.Mock()
        fake.sessions.return_value = [s]
        fake.act.return_value = True
        t = self.t()
        self.w.page = "player"
        with mock.patch.object(media, "shared", return_value=fake), \
                mock.patch.object(media, "recently_paused", return_value=set()), \
                mock.patch("jarvis.control._exe", return_value="claude.exe"):
            plan = t.plan("media", {"action": "play"})
            self.assertEqual(plan.label, "Play  ·  Apple TV (Severance)")
            self.assertIsNone(plan.run())
        self.assertTrue(self.w.full)                      # rule 53, its own button

    def test_volume_is_apple_tvs_process(self):
        self.assertEqual(tools.volume_app("Apple TV"), ({"appletv.exe"}, "Apple TV"))

    def test_session_label_and_names(self):
        s = media.Session(APP, "Playing", "Ted Lasso")
        self.assertEqual(s.label(), "Apple TV (Ted Lasso)")
        self.assertTrue(s.matches("apple tv") and s.matches("video"))
        self.assertFalse(s.matches("youtube") or s.matches("netflix") or s.browser)
        self.assertIn("appletv", media.MEDIA_IDS)
        self.assertTrue(any(m in APP.lower() for m in media.MEDIA_IDS))
        music = media.Session("AppleInc.AppleMusicWin_nzyj5cx40ttqa!App", "Playing", "x")
        self.assertFalse(music.matches("apple tv"))

    def test_control_keys_and_names(self):
        self.assertEqual(control.APP_NAMES["apple tv"], "Apple TV")
        self.assertEqual(control.FRIENDLY["appletv.exe"], "Apple TV")
        self.assertEqual(control.resolve("apple tv", "volume_up"), (["ctrl"], "up", 1))
        self.assertEqual(control.resolve("apple tv", "forward", 30), ([], "right", 3))
        # No new action names: the model's app_control list stays as it was.
        before = {a for app, table in control.ACTIONS.items() if app != "apple tv"
                  for a in table}
        self.assertTrue(set(control.ACTIONS["apple tv"]) <= before)
        with mock.patch("jarvis.control._exe", return_value="appletv.exe"):
            self.assertEqual(control.pick_app("video player", "full_screen"), "apple tv")
        with mock.patch("jarvis.control._exe", return_value="vlc.exe"):
            self.assertEqual(control.pick_app("video player", "full_screen"), "video player")

    def test_app_control_full_screen_is_the_players_button(self):
        with mock.patch.object(appletv, "full_screen", return_value=None) as fs, \
                mock.patch.object(appletv, "exit_full_screen", return_value=None) as ex, \
                mock.patch("jarvis.control.target_window",
                           side_effect=AssertionError("no keys")):
            self.assertIsNone(control.app_control("apple tv", "full_screen"))
            self.assertIsNone(control.app_control("apple tv", "exit_full_screen"))
        fs.assert_called_once()
        ex.assert_called_once()

    def test_screen_agent_gets_its_window(self):
        self.assertEqual(tools.Tools._screen_window("Apple TV"), (HWND, None))
        self.w.running = False
        self.assertEqual(tools.Tools._screen_window("apple tv"), (None, "Apple TV isn't open."))

    def test_catalog_card(self):
        self.assertIn("appletv", catalog.all_actions())
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.appletv"], appletv.ACTIONS)
        self.assertEqual(catalog.bucket_for("Apple TV"), "videos")
        for e in appletv.COMMANDS:
            self.assertIsNotNone(catalog.clean(e))
            self.assertNotIn(chr(0x2014), " ".join([e["does"], *e["say"], *e["notes"]]))

    def test_extras_router(self):
        self.assertIn("appletv", extras.MODULES)
        self.assertLess(extras.MODULES.index("appletv"), extras.MODULES.index("fastlane"))
        with mock.patch.object(extras, "_on", True):
            self.w.front_hwnd = 1
            got = extras.match("play Ted Lasso on Apple TV")
            self.assertEqual(got, ("appletv", {"op": "play_title", "title": "Ted Lasso"}))
            self.assertIsNotNone(extras.plan(*got))


# ---- the flows ------------------------------------------------------------------------

class OpenTest(Base):
    def test_running_comes_to_the_front(self):
        w = self.use(World())
        w.front_hwnd = 1
        self.assertIsNone(appletv.open_app(w))
        self.assertEqual((w.front_hwnd, w.launches, w.said), (HWND, 0, []))

    def test_cold_start_waits_for_its_own_ui(self):
        w = self.use(World(running=False, window_after=2.0, ui_after=5.0))
        self.assertIsNone(appletv.open_app(w))
        self.assertEqual(w.launches, 1)
        self.assertEqual(w.said[0], ("Starting Apple TV", None))
        self.assertGreaterEqual(w.t, 5.0)
        self.assertLess(w.t, 6.0)
        self.assertEqual(w.front_hwnd, HWND)

    def test_never_opens(self):
        w = self.use(World(running=False, window_after=99.0))
        self.assertEqual(appletv.open_app(w), "Apple TV didn't open.")
        self.assertGreaterEqual(w.t, appletv.READY_TIMEOUT)

    def test_sign_in_screen_is_his(self):
        w = self.use(World(running=False, signin=True))
        out = appletv.open_app(w)
        self.assertTrue(getattr(out, "restricted", False))
        self.assertIn("sign in", out)
        self.assertEqual(w.wrong, [])

    def test_terminate_while_waiting(self):
        w = self.use(World(running=False, window_after=99.0))
        stop = SimpleNamespace(is_set=lambda: w.t > 1.0)
        self.assertEqual(appletv.open_app(w, stop), appletv.STOPPED)
        self.assertLess(w.t, 2.0)

    def test_unknown_ui_that_is_drawn_counts_once_steady(self):
        w = self.use(World())
        w._tree = lambda: [Ctrl("PaneControl", f"part {i}") for i in range(40)]
        w.front_hwnd = 1
        w.minimized_ = True                              # so open looks at its UI
        w.age_s = 5.0                                    # just started by hand
        self.assertIsNone(appletv.open_app(w))
        self.assertGreaterEqual(w.t, appletv.READY_SETTLE)


class PlayTitleTest(Base):
    def run_plan(self, w, op, title="", cfg=None):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = cfg or {"general": {"video_full_screen": True}}
        return appletv.make_plan(op, title, tools=t, d=w).run()

    def test_search_best_result_play_full_screen(self):
        w = self.use(World())
        self.assertIsNone(self.run_plan(w, "play_title", "Ted Lasso"))
        self.assertEqual(w.searched, ["Ted Lasso"])
        self.assertEqual(w.opened, "Ted Lasso")             # not the behind-the-scenes one
        self.assertIn("Play S1, E1", w.invoked)
        self.assertNotIn("Play Trailer", w.invoked)
        self.assertNotIn("sidebar Ted Lasso", w.invoked)    # the sidebar is never a result
        self.assertEqual(w.wrong, [])
        self.assertTrue(w.full)                             # its own full-screen button
        self.assertIn("full", w.invoked)
        self.assertEqual(w.keys, [])

    def test_full_screen_off_in_settings(self):
        w = self.use(World())
        self.assertIsNone(self.run_plan(w, "play_title", "Ted Lasso",
                                        cfg={"general": {"video_full_screen": False}}))
        self.assertFalse(w.full)

    def test_money_only_is_refused_red(self):
        w = self.use(World(details={"Ted Lasso": ["Back", "Buy ₹490", "Rent ₹120",
                                                  "Play Trailer"]}))
        out = self.run_plan(w, "play_title", "Ted Lasso")
        self.assertTrue(getattr(out, "restricted", False))
        self.assertIn("never pay or subscribe", out)
        self.assertEqual(w.wrong, [])
        self.assertNotIn("Play Trailer", w.invoked)
        self.assertEqual(w.sessions_list, [])

    def test_subscription_offer_is_refused(self):
        w = self.use(World(details={"Ted Lasso": ["Accept Free Trial", "Try It Free"]}))
        out = appletv.play_title("Ted Lasso", w)
        self.assertTrue(getattr(out, "restricted", False))
        self.assertEqual(w.wrong, [])

    def test_resume_wins_and_money_beside_it_is_untouched(self):
        w = self.use(World(details={"Ted Lasso": ["Buy Season 2 ₹499", "Resume S1, E4",
                                                  "Play S1, E1"]}))
        self.assertIsNone(appletv.play_title("Ted Lasso", w))
        self.assertIn("Resume S1, E4", w.invoked)
        self.assertNotIn("Play S1, E1", w.invoked)
        self.assertEqual(w.wrong, [])

    def test_not_found(self):
        w = self.use(World(results=[("Teddy", "", True), ("Lassie", "", True)]))
        out = appletv.play_title("Ted Lasso", w)
        self.assertIsInstance(out, tools.Failed)
        self.assertIn("couldn't find Ted Lasso", out)
        self.assertIsNone(w.opened)

    def test_enter_only_into_the_search_box(self):
        w = self.use(World())
        w.query_button = False
        self.assertIsNone(appletv.play_title("Ted Lasso", w))
        self.assertEqual(w.keys[:1], ["enter"])
        self.assertEqual(w.searched, ["Ted Lasso"])

    def test_results_as_you_type(self):
        w = self.use(World(live_search=True))
        w.query_button = False
        w.set_focus = lambda ctrl: False                 # nothing to press Enter into
        self.assertIsNone(appletv.play_title("Ted Lasso", w))
        self.assertNotIn("enter", w.keys)
        self.assertEqual(w.opened, "Ted Lasso")

    def test_a_tile_named_by_its_text_and_opened_by_a_click(self):
        w = self.use(World(results=[("AMP.UI.ViewModels.ShelfItem", "Severance", False),
                                    ("AMP.UI.ViewModels.ShelfItem", "Silo", False)],
                           details={"Severance": ["Play"]}))
        self.assertIsNone(appletv.play_title("Severance", w))
        self.assertEqual(w.clicks, ["AMP.UI.ViewModels.ShelfItem"])
        self.assertEqual(w.opened, "Severance")

    def test_page_headings_and_play_buttons_are_no_results(self):
        tile = Ctrl("GroupControl", "", [Ctrl("TextControl", "Ted Lasso")])
        root = Ctrl("WindowControl", "Apple TV", [Ctrl("PaneControl", "", [
            Ctrl("TextControl", "Ted Lasso"),                       # a page's heading
            Ctrl("ButtonControl", "Play Ted Lasso", invoke=lambda: None),
            Ctrl("ButtonControl", "Buy Ted Lasso", invoke=lambda: None),
            Ctrl("PaneControl", "", [Ctrl("ListItemControl", "Home")], aid="PaneRoot"),
            tile])])
        hits = appletv.results(root, "Ted Lasso")
        self.assertEqual([h.target for h in hits], [tile])

    def test_real_uiautomation_patterns_without_the_half_second_wait(self):
        calls = []

        class Pattern:
            def Invoke(self, waitTime: float = 0.5):
                calls.append(("invoke", waitTime))

            def SetValue(self, value: str, waitTime: float = 0.5):
                calls.append(("value", value, waitTime))

        class GroupLike:                         # uiautomation's GroupControl: no getters
            Name = "tile"

            def GetPattern(self, pid):
                return Pattern() if pid in (10000, 10002) else None
        self.assertTrue(appletv._invoke(GroupLike()))
        self.assertFalse(appletv._select(GroupLike()))
        self.assertTrue(appletv.Desktop().set_value(GroupLike(), "Silo") or True)
        self.assertEqual(calls[0], ("invoke", appletv._WAIT))
        self.assertEqual(calls[1], ("value", "Silo", appletv._WAIT))

    def test_season_words_search_the_show(self):
        w = self.use(World())
        self.assertIsNone(appletv.play_title("Ted Lasso season 2", w))
        self.assertEqual(w.searched, ["Ted Lasso"])

    def test_didnt_start(self):
        w = self.use(World())
        w.play_delay = 99.0
        out = appletv.play_title("Ted Lasso", w)
        self.assertIsInstance(out, tools.Failed)
        self.assertIn("didn't start", out)

    def test_sound_counts_when_the_media_list_lags(self):
        w = self.use(World())
        w.play_delay = 99.0
        w.sound_level = 0.05
        self.assertIsNone(appletv.play_title("Ted Lasso", w))

    def test_search_only_and_open_only(self):
        w = self.use(World())
        self.assertIsNone(self.run_plan(w, "search", "Ted Lasso"))
        self.assertEqual((w.searched, w.opened, w.page), (["Ted Lasso"], None, "search"))
        w2 = self.use(World())
        self.assertIsNone(self.run_plan(w2, "open_title", "Ted Lasso"))
        self.assertEqual((w2.opened, w2.page, w2.sessions_list), ("Ted Lasso", "details", []))

    def test_cold_start_then_play(self):
        w = self.use(World(running=False, window_after=1.0, ui_after=3.0))
        self.assertIsNone(appletv.play_title("Ted Lasso", w))
        self.assertEqual(w.launches, 1)
        self.assertEqual(w.said[0][0], "Starting Apple TV")
        self.assertEqual(w.opened, "Ted Lasso")

    def test_remembered_pick_goes_first(self):
        w = self.use(World(results=[("Silo", "", True), ("Silo: The Making Of", "", True)],
                           details={"Silo": ["Play"], "Silo: The Making Of": ["Play"]}))
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(appletv, "NOTES_FILE", Path(tmp) / "appletv.json"), \
                    mock.patch.object(appletv, "_notes_on", True):
                appletv.learn("Silo", "Silo: The Making Of")
                self.assertEqual(appletv.remembered("silo"), "Silo: The Making Of")
                self.assertIsNone(appletv.play_title("Silo", w))
                self.assertEqual(w.opened, "Silo: The Making Of")

    def test_nothing_written_without_enable(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "appletv.json"
            with mock.patch.object(appletv, "NOTES_FILE", f), \
                    mock.patch.object(appletv, "_notes_on", False):
                appletv.learn("Silo", "Silo")
            self.assertFalse(f.exists())

    def test_terminate_while_searching(self):
        w = self.use(World(results=[]))
        stop = SimpleNamespace(is_set=lambda: w.t > 2.0)
        self.assertEqual(appletv.play_title("Ted Lasso", w, stop), appletv.STOPPED)


class PlayPauseTest(Base):
    def test_pause_by_its_session(self):
        w = self.use(World(page="player"))
        w.sessions_list = [FakeSession("Playing")]
        self.assertIsNone(appletv.pause(w))
        self.assertEqual(w.sessions_list[0].status, "Paused")
        self.assertEqual(w.keys, [])

    def test_pause_by_its_button_when_windows_cant(self):
        w = self.use(World(page="player"))
        w.sessions_list = [FakeSession("Playing")]
        w.act = lambda cmd, s: False
        self.assertIsNone(appletv.pause(w))
        self.assertIn("player Pause", w.invoked)

    def test_space_only_with_a_safe_focus(self):
        w = self.use(World(page="player"))
        w.full_button = w.skip_buttons = False           # no player view: no button
        w.sessions_list = [FakeSession("Playing")]
        w.act = lambda cmd, s: False
        w.focus = ("ButtonControl", "Buy ₹490", True)
        self.assertEqual(appletv.pause(w), "Apple TV didn't pause.")
        self.assertNotIn("space", w.keys)
        w.focus = ("PaneControl", "", True)
        self.assertIsNone(appletv.pause(w))
        self.assertEqual(w.keys, ["space"])

    def test_not_playing(self):
        w = self.use(World())
        self.assertEqual(appletv.pause(w), "Apple TV isn't playing.")
        w.running = False
        self.assertEqual(appletv.pause(w), "Apple TV isn't open.")

    def test_resume_a_paused_session_then_full_screen(self):
        w = self.use(World(page="player"))
        w.sessions_list = [FakeSession("Paused")]
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {}}
        self.assertIsNone(appletv.make_plan("play", tools=t, d=w).run())
        self.assertEqual(w.sessions_list[0].status, "Playing")
        self.assertTrue(w.full)

    def test_already_playing(self):
        w = self.use(World(page="player"))
        w.sessions_list = [FakeSession("Playing")]
        self.assertEqual(appletv.play(w), "Apple TV is already playing.")

    def test_play_presses_a_resume_on_screen(self):
        w = self.use(World(page="details", details={"Silo": ["Resume S2, E3", "Buy"]}))
        w.opened = "Silo"
        self.assertIsNone(appletv.play(w))
        self.assertIn("Resume S2, E3", w.invoked)
        self.assertEqual(w.wrong, [])

    def test_play_when_closed_opens_and_asks(self):
        w = self.use(World(running=False, ui_after=1.0))
        out = appletv.play(w)
        self.assertIsInstance(out, tools.Question)
        self.assertEqual(w.launches, 1)

    def test_play_pause_toggles(self):
        w = self.use(World(page="player"))
        w.sessions_list = [FakeSession("Playing")]
        self.assertIsNone(appletv.play_pause(w))
        self.assertEqual(w.sessions_list[0].status, "Paused")
        self.assertIsNone(appletv.play_pause(w))
        self.assertEqual(w.sessions_list[0].status, "Playing")


class KeysTest(Base):
    def test_full_screen_is_a_toggle(self):
        w = self.use(World(page="player"))
        w.sessions_list = [FakeSession("Playing")]
        w.full = True
        self.assertEqual(appletv.full_screen(w), "It's already full screen.")
        self.assertIsNone(appletv.full_screen(w, quiet=True))
        self.assertEqual(w.invoked, [])

    def test_full_screen_falls_back_to_f11_then_the_eyes(self):
        w = self.use(World(page="player"))
        w.full_button = False
        w.f11_works = True
        self.assertIsNone(appletv.full_screen(w))
        self.assertEqual(w.keys, ["f11"])
        w2 = self.use(World(page="player"))
        w2.full_button = False
        w2.eyes_works = True
        self.assertIsNone(appletv.full_screen(w2))
        self.assertEqual(w2.eyes_calls, 1)
        w3 = self.use(World(page="player"))
        w3.full_button = False
        self.assertEqual(appletv.full_screen(w3), "Apple TV didn't go full screen.")

    def test_exit_full_screen(self):
        w = self.use(World(page="player"))
        w.full = True
        self.assertIsNone(appletv.exit_full_screen(w))
        self.assertFalse(w.full)
        self.assertEqual(w.keys, [])
        w2 = self.use(World(page="player"))
        w2.full, w2.full_button = True, False
        self.assertIsNone(appletv.exit_full_screen(w2))
        self.assertEqual(w2.keys, ["esc"])
        self.assertEqual(appletv.exit_full_screen(w2), "It isn't full screen.")

    def test_skip_buttons_say_their_own_step(self):
        w = self.use(World(page="player"))
        self.assertIsNone(appletv.seek("forward", 30, w))
        self.assertEqual(w.invoked, ["skip fwd", "skip fwd"])       # 15 s each
        self.assertEqual(w.keys, [])

    def test_arrow_keys_without_skip_buttons(self):
        w = self.use(World(page="player"))
        w.skip_buttons = False
        self.assertIsNone(appletv.seek("back", 30, w))
        self.assertEqual(w.keys, ["left", "left", "left"])

    def test_next_by_its_session(self):
        w = self.use(World(page="player"))
        w.sessions_list = [FakeSession("Playing")]
        self.assertIsNone(appletv.skip_track("next", w))
        self.assertEqual(w.invoked, ["media next"])

    def test_plan_labels(self):
        w = self.use(World())
        labels = {op: appletv.make_plan(op, "Silo", 20, d=w).label for op in appletv.OPS}
        self.assertEqual(labels["play_title"], "▶  Apple TV  ·  Silo")
        self.assertEqual(labels["open"], "Opening Apple TV")
        self.assertEqual(labels["forward"], "Apple TV  ·  forward 20 s")
        self.assertEqual(appletv.make_plan("play_title", "something", d=w).label,
                         "▶  Apple TV")


if __name__ == "__main__":
    unittest.main()
