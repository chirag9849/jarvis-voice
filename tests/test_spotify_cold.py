"""Spotify from a cold start (design note: "Spotify always is very laggy when it opens
the first time if the app is closed ... automatically detects when the screen is on, and
then it searches and plays").

2026-11-20 11:38 "Open Spotify and play Sexy Magic": the search link went ~1.3 s after
Spotify's window showed, Spotify (still loading) dropped it and after 18 s the eyes
started. Now jarvis.spotify waits, read-only through UI Automation, until Spotify's own UI
is drawn (page, search box, player bar), then searches, sending the link again when no
search page shows.

A made-up Spotify built from plain objects shaped like the real UI Automation tree (read
live 2026-11-21, read-only): the CEF frame's unnamed panes, then the page's Document with
the top bar ("Go back", "Home", the "What do you want to play?" box), the sidebar with
"Your Library", "Now playing bar" > "Player controls" > Play / Pause, then the page.
A fake clock, a fake process list, a fake launcher. Never the real Spotify, windows,
keys, media, network or data/."""
import threading
import unittest
import urllib.parse
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

from jarvis import spotify, tools, winfocus


class Ctrl:
    """A control: kind, name, children (a list or a function). Invoking one with no
    on_invoke is a mistake the world records (the page's "Play Daily Mix 1" etc.)."""

    def __init__(self, kind, name="", kids=(), on_invoke=None, world=None):
        self.ControlTypeName = kind
        self.Name = name
        self._kids = kids
        self._on_invoke = on_invoke
        self._world = world
        self.parent = None
        self.NativeWindowHandle = 4242
        if not callable(kids):
            for k in kids:
                k.parent = self

    def GetChildren(self):
        kids = list(self._kids() if callable(self._kids) else self._kids)
        for k in kids:
            k.parent = self
        return kids

    # uiautomation.WalkControl (spotify._top_result) walks by first child / next sibling
    def GetFirstChildControl(self):
        kids = self.GetChildren()
        return kids[0] if kids else None

    def GetNextSiblingControl(self):
        if self.parent is None:
            return None
        sibs = self.parent.GetChildren()
        for i, s in enumerate(sibs):
            if s is self:
                return sibs[i + 1] if i + 1 < len(sibs) else None
        return None

    def GetInvokePattern(self):
        ctrl = self

        class Invoke:
            def Invoke(self):
                if ctrl._on_invoke is None:
                    if ctrl._world is not None:
                        ctrl._world.wrong.append(ctrl.Name)
                    raise AssertionError(f"invoked {ctrl.Name!r}")
                ctrl._on_invoke()
        return Invoke()


class World:
    """A Spotify on a fake clock. Started at `launched` (None: not running): its window
    shows `window_after` s later, its UI is drawn `draw_after` s later. A search link
    that comes before it's drawn is dropped (what happened live), as are the first
    `drop_links` after. The search page shows `page_after` s after a link is taken, its
    results `results_after` s after."""

    def __init__(self, *, running=False, age=3600.0, window_after=1.0, draw_after=6.0,
                 player=True, drop_links=0, page_after=0.3, results_after=1.0,
                 never_draw=False, never_window=False, hidden=False, minimized=False,
                 early_press_until=None, playing=None):
        self.t = 0.0
        self.running = running
        self.launched = -age if running else None
        self.window_after, self.draw_after = window_after, draw_after
        self.player = player
        self.drop_links, self.dropped = drop_links, 0
        self.page_after, self.results_after = page_after, results_after
        self.never_draw, self.never_window = never_draw, never_window
        self.hidden = hidden                     # running, window in the tray
        self.minimized = minimized               # started minimized: draws once shown
        self.early_press_until = early_press_until
        self.playing = playing
        self.search = None                       # (query, time the link was taken)
        self.links = []                          # (time, link, taken)
        self.fronts = []                         # times Spotify was brought up
        self.fronts_undrawn = []                 # ... while it wasn't drawn yet
        self.said = []
        self.presses = []                        # times the player's Play was pressed
        self.wrong = []                          # controls that must never be invoked
        self.on_sleep = None
        self._cache = {}

    # ---- clock, process, window ----
    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s
        if self.on_sleep:
            self.on_sleep()

    def age(self):
        return None if not self.running else self.t - self.launched

    def has_window(self):
        return (self.running and not self.never_window and not self.hidden
                and self.t >= self.launched + self.window_after)

    def drawn(self):
        return (self.has_window() and not self.never_draw and not self.minimized
                and self.t >= self.launched + self.draw_after)

    def window(self):
        if not self.has_window():
            return None
        name = f"{self.playing} - Some Artist" if self.playing else "Spotify Premium"
        return Ctrl("WindowControl", name, self._window_kids)

    def front(self, win=None):
        self.fronts.append(self.t)
        if not self.drawn():
            self.fronts_undrawn.append(self.t)
        self.minimized = False

    # ---- links ----
    def open(self, uri):
        low = str(uri).lower()
        if low == "spotify:" or low.endswith("spotify.exe"):
            self.links.append((self.t, uri, True))
            if not self.running:
                self.running, self.launched = True, self.t
            self.hidden = False
            return
        if low.startswith("spotify:search:"):
            q = urllib.parse.unquote(uri[len("spotify:search:"):])
            taken = self.drawn()
            if taken and self.dropped < self.drop_links:
                self.dropped += 1
                taken = False
            self.links.append((self.t, uri, taken))
            if taken:
                self.search = (q, self.t)
            return
        raise AssertionError(f"unexpected link {uri!r}")

    def search_links(self):
        return [x for x in self.links if x[1].startswith("spotify:search:")]

    # ---- the tree ----
    def _title(self):
        if not self.drawn():
            return ""
        if self.search and self.t >= self.search[1] + self.page_after:
            return f"Search for {self.search[0]} | Spotify"
        return "Spotify - Home"

    def _results(self):
        return bool(self.search) and self.t >= self.search[1] + self.results_after

    def _window_kids(self):
        key = (self.drawn(), self._title(), self._results(), self.playing, self.player)
        if key not in self._cache:
            self._cache[key] = self._build()
        return self._cache[key]

    def _press(self):
        self.presses.append(self.t)
        if self.early_press_until is not None and self.t < self.early_press_until:
            return                               # pressed too early: Spotify ignores it
        self.playing = "Last Song"

    def _play(self, q):
        self.playing = q

    def _build(self):
        w = self
        frame = [Ctrl("PaneControl", "") for _ in range(6)]
        if not self.drawn():
            return [Ctrl("PaneControl", "", frame + [Ctrl("DocumentControl", "")])]
        top = [Ctrl("ButtonControl", "Go back", world=w), Ctrl("ButtonControl", "Home", world=w),
               Ctrl("ComboBoxControl", "What do you want to play?")]
        lib = Ctrl("GroupControl", "Main", [
            Ctrl("DataGridControl", "Your Library",
                 [Ctrl("DataItemControl", f"List {i}") for i in range(40)])])
        btn = Ctrl("ButtonControl", "Pause" if self.playing else "Play", on_invoke=self._press)
        # player=False: an update renamed the whole player bar (both groups).
        bar = Ctrl("GroupControl", "Now playing bar" if self.player else "Bottom bar", [
            Ctrl("GroupControl", "Player controls" if self.player else "Controls", [
                Ctrl("ButtonControl", "Previous", world=w), btn,
                Ctrl("ButtonControl", "Next", world=w)])])
        title = self._title()
        if title.startswith("Search for"):
            content = []
            if self._results():
                q = self.search[0]
                content = [Ctrl("GroupControl", "Top result", [
                    Ctrl("TextControl", q),
                    Ctrl("ButtonControl", f"Play {q}", on_invoke=lambda: self._play(q))])]
        else:
            content = [Ctrl("ButtonControl", "Play", world=w),       # a page's big Play
                       Ctrl("GroupControl", "Made for you",
                            [Ctrl("ButtonControl", "Play Daily Mix 1", world=w)]),
                       Ctrl("DataGridControl", "Recently played",
                            [Ctrl("DataItemControl", f"{i} Play Song {i}")
                             for i in range(1, 300)])]
        doc = Ctrl("DocumentControl", title, top + [lib, bar] + content)
        return [Ctrl("PaneControl", "", frame + [doc])]


@contextmanager
def faked(w):
    """Everything jarvis.spotify reaches outside itself, faked by the world."""
    with mock.patch.object(spotify, "_spotify_window", side_effect=w.window) as find, \
            mock.patch.object(spotify, "_age", side_effect=w.age), \
            mock.patch.object(spotify, "_minimized", side_effect=lambda win: w.minimized), \
            mock.patch.object(spotify, "_bring_to_front", side_effect=w.front), \
            mock.patch.object(spotify, "_say",
                              side_effect=lambda st, tx=None: w.said.append(st)), \
            mock.patch.object(spotify, "_launch", side_effect=lambda: w.open("spotify:")), \
            mock.patch.object(spotify.os, "startfile", side_effect=w.open):
        yield find


def play(w, query="Sexy Magic", kind="track", **kw):
    with faked(w):
        return spotify.play(query, kind, sleep=w.sleep, clock=w.now, opener=w.open, **kw)


class Base(unittest.TestCase):
    def setUp(self):
        spotify.bind_stop(None)

    def tearDown(self):
        spotify.bind_stop(None)


# ---- what "drawn" means ------------------------------------------------------------------

class SignalsTest(Base):
    def test_a_starting_window_has_nothing_drawn(self):
        w = World(running=True, age=2.0, draw_after=6.0)
        sig = spotify.ui_signals(w.window())
        self.assertEqual((sig["page"], sig["search"], sig["nav"], sig["player"]),
                         ("", False, False, False))
        self.assertFalse(spotify.is_ready(sig))

    def test_a_drawn_window_has_page_search_nav_and_player(self):
        w = World(running=True)
        sig = spotify.ui_signals(w.window())
        self.assertEqual(sig["page"], "Home")
        self.assertTrue(sig["search"] and sig["nav"] and sig["player"])
        self.assertTrue(spotify.is_ready(sig))

    def test_a_look_never_reads_the_lists(self):
        # 300 song rows on the page and 40 library rows: one look stops at the player
        # bar and never enters a grid (one look ~115 ms on the real Spotify).
        w = World(running=True)
        sig = spotify.ui_signals(w.window())
        self.assertLess(sig["count"], 30)

    def test_the_pages_big_play_button_is_not_the_player(self):
        w = World(running=True, player=False)
        sig = spotify.ui_signals(w.window())
        self.assertFalse(sig["player"])
        self.assertFalse(spotify.is_ready(sig))
        self.assertEqual(spotify._partly(sig), (True, True, False))

    def test_a_title_still_saying_spotify_is_no_page(self):
        doc = Ctrl("DocumentControl", "Spotify", [Ctrl("ButtonControl", "Home")])
        sig = spotify.ui_signals(Ctrl("WindowControl", "Spotify Premium", [doc]))
        self.assertEqual(sig["page"], "")
        self.assertIsNone(spotify._partly(sig))


# ---- "play X on Spotify" ------------------------------------------------------------------

class ColdPlayTest(Base):
    def test_cold_start_waits_for_the_ui_then_searches_once(self):
        w = World(draw_after=6.0)
        desc = play(w)
        self.assertEqual(w.playing, "Sexy Magic")
        self.assertEqual(desc, "Sexy Magic")
        self.assertEqual(w.links[0][1], "spotify:")                # started it
        searches = w.search_links()
        self.assertEqual(len(searches), 1)                         # no resend needed
        self.assertTrue(searches[0][2])                            # taken, not dropped
        self.assertGreaterEqual(searches[0][0], 6.0)               # only once drawn
        self.assertLess(w.t, 6.0 + 2.5)                            # played soon after
        self.assertEqual(w.said, ["Starting Spotify", "Searching Spotify"])
        self.assertEqual(w.fronts_undrawn, [])                     # never up while starting
        self.assertTrue(w.fronts)                                  # up before the link
        self.assertLessEqual(w.fronts[0], searches[0][0])
        self.assertEqual(w.wrong, [])

    def test_the_11_38_case_with_a_slow_start(self):
        # Spotify took longer than the old fixed wait (window at 2.5 s, UI at 12 s).
        w = World(window_after=2.5, draw_after=12.0)
        play(w)
        self.assertEqual(w.playing, "Sexy Magic")
        self.assertGreaterEqual(w.search_links()[0][0], 12.0)

    def test_a_dropped_link_is_sent_again(self):
        w = World(draw_after=6.0, drop_links=1)
        play(w)
        self.assertEqual(w.playing, "Sexy Magic")
        s = w.search_links()
        self.assertEqual([x[2] for x in s], [False, True])
        self.assertGreaterEqual(s[1][0] - s[0][0], spotify.RESEND_AFTER)

    def test_resends_are_capped(self):
        w = World(draw_after=1.0, drop_links=99)
        with self.assertRaises(TimeoutError):
            play(w)
        self.assertEqual(len(w.search_links()), 1 + spotify.RESEND_MAX)

    def test_a_slow_draw_gets_more_time(self):
        w = World(draw_after=30.0)                    # past READY_TIMEOUT, window up
        play(w)
        self.assertEqual(w.playing, "Sexy Magic")
        self.assertGreaterEqual(w.search_links()[0][0], 30.0)

    def test_never_drawn_still_tries_then_gives_up(self):
        w = World(never_draw=True)
        with self.assertRaises(TimeoutError) as e:
            play(w)
        self.assertIn("result to play", str(e.exception))
        limit = spotify.READY_TIMEOUT + spotify.READY_EXTEND + spotify.SEARCH_WAIT_UNREADY
        self.assertLess(w.t, limit + 2.0)
        self.assertIsNone(w.playing)

    def test_no_window_at_all_fails_fast_and_clearly(self):
        w = World(never_window=True)
        with self.assertRaises(TimeoutError) as e:
            play(w)
        self.assertIn("didn't open", str(e.exception))
        self.assertEqual(w.search_links(), [])
        self.assertLess(w.t, spotify.READY_TIMEOUT + 1.0)       # no extension, no search

    def test_a_partly_drawn_ui_counts_once_steady(self):
        # A Spotify update renamed the player bar: page + search + nav, steady 1.5 s.
        w = World(draw_after=6.0, player=False)
        play(w)
        self.assertEqual(w.playing, "Sexy Magic")
        first = w.search_links()[0][0]
        self.assertGreaterEqual(first, 6.0 + spotify.READY_SETTLE)
        self.assertLess(first, 6.0 + spotify.READY_SETTLE + 1.0)

    def test_the_window_is_found_again_only_now_and_then(self):
        w = World(draw_after=6.0)
        with faked(w) as find:
            spotify.ensure_ready(sleep=w.sleep, clock=w.now)
        # ~25 looks over 6 s; a fresh lookup only while there's no window, then every 4th
        self.assertLess(find.call_count, 12)


class WarmPlayTest(Base):
    def test_warm_spotify_plays_as_before_with_no_look(self):
        w = World(running=True, age=3600.0)
        with mock.patch.object(spotify, "ui_signals", wraps=spotify.ui_signals) as look:
            play(w)
            look.assert_not_called()
        self.assertEqual(w.playing, "Sexy Magic")
        self.assertEqual(w.said, [])
        self.assertEqual(len(w.search_links()), 1)
        self.assertLess(w.t, 2.0)
        self.assertEqual(w.links[0][1][:15], "spotify:search:")  # never started again

    def test_drawn_but_young_spotify_needs_one_look_only(self):
        w = World(running=True, age=20.0, draw_after=5.0)
        play(w)
        self.assertEqual(w.said, [])                              # no "Starting Spotify"
        self.assertEqual(w.playing, "Sexy Magic")

    def test_spotify_he_just_opened_is_waited_for(self):
        w = World(running=True, age=2.0, window_after=0.5, draw_after=5.0)   # drawn at 3 s
        play(w)
        self.assertEqual(w.said[0], "Waiting for Spotify")
        self.assertGreaterEqual(w.search_links()[0][0], 3.0)
        self.assertEqual([x[1] for x in w.links if x[1] == "spotify:"], [])   # not started
        self.assertEqual(w.playing, "Sexy Magic")

    def test_in_the_tray_it_is_shown_and_used(self):
        w = World(running=True, age=3600.0, hidden=True, window_after=0.0)
        play(w)
        self.assertEqual(w.links[0][1], "spotify:")
        self.assertEqual(w.playing, "Sexy Magic")
        self.assertLess(w.t, 3.0)

    def test_a_minimized_window_that_never_drew_is_shown(self):
        w = World(running=True, age=30.0, minimized=True, draw_after=5.0)
        play(w)
        self.assertEqual(w.fronts_undrawn[:1], [0.0])   # restored at once, so it draws
        self.assertEqual(w.playing, "Sexy Magic")


class StopTest(Base):
    def test_terminate_ends_the_wait_and_nothing_is_searched(self):
        w = World(draw_after=20.0)
        stop = threading.Event()
        w.on_sleep = lambda: stop.set() if w.t >= 3.0 else None
        spotify.bind_stop(stop)
        with self.assertRaises(spotify.Stopped):
            play(w)
        self.assertLess(w.t, 3.6)
        self.assertEqual(w.search_links(), [])

    def test_the_tool_binds_its_stop_and_stays_quiet_when_stopped(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cancel = threading.Event()
        with mock.patch.object(spotify, "play", side_effect=spotify.Stopped("stopped")), \
                mock.patch.object(tools, "_spotify_eyes",
                                  side_effect=AssertionError("eyes after a stop")):
            self.assertIsNone(t._spotify_play("Sexy Magic").run())
        self.assertIs(spotify._stop, t.cancel)
        for name, plan in (("resume", t._spotify_resume()), ("play_liked", t._spotify_liked()),
                           ("play_nth", t._pick_song(2)), ("play_top", t._spotify_top("X"))):
            with mock.patch.object(spotify, name, side_effect=spotify.Stopped("stopped")), \
                    mock.patch.object(tools, "_spotify_eyes",
                                      side_effect=AssertionError("eyes after a stop")), \
                    mock.patch("jarvis.progress.say"):
                self.assertIsNone(plan.run(), name)

    def test_an_unset_stop_changes_nothing(self):
        spotify.bind_stop(threading.Event())
        w = World(draw_after=4.0)
        play(w)
        self.assertEqual(w.playing, "Sexy Magic")


# ---- "play Spotify" (resume) ---------------------------------------------------------------

class ResumeTest(Base):
    def resume(self, w):
        with faked(w):
            return spotify.resume(sleep=w.sleep, clock=w.now)

    def test_cold_resume_waits_then_presses_the_players_play(self):
        w = World(draw_after=6.0)
        self.assertEqual(self.resume(w), "playing")
        self.assertEqual(len(w.presses), 1)
        self.assertGreaterEqual(w.presses[0], 6.0)
        self.assertEqual(w.playing, "Last Song")
        self.assertEqual(w.wrong, [])                    # never the page's big Play
        self.assertEqual(w.said, ["Starting Spotify"])

    def test_a_press_too_early_is_pressed_again(self):
        w = World(draw_after=6.0, early_press_until=7.0)
        self.assertEqual(self.resume(w), "playing")
        self.assertEqual(len(w.presses), 2)
        self.assertGreaterEqual(w.presses[1] - w.presses[0], 2.9)
        self.assertEqual(w.playing, "Last Song")

    def test_warm_resume_already_playing_is_left_alone(self):
        w = World(running=True, playing="Tum Hi Ho")
        self.assertEqual(self.resume(w), "already playing")
        self.assertEqual(w.presses, [])

    def test_warm_resume_presses_once_without_waiting(self):
        w = World(running=True)
        self.assertEqual(self.resume(w), "playing")
        self.assertEqual(len(w.presses), 1)
        self.assertLess(w.t, 0.5)

    def test_a_renamed_player_bar_falls_back_to_the_first_plain_play(self):
        w = World(running=True, player=False)
        self.assertEqual(self.resume(w), "playing")
        self.assertEqual(len(w.presses), 1)
        self.assertEqual(w.wrong, [])                    # the bar's Play, not the page's


# ---- "open Spotify" ------------------------------------------------------------------------

class OpenTest(Base):
    APP = {"Name": "Spotify", "AppID": r"C:\Users\Someone\AppData\Roaming\Spotify\Spotify.exe"}

    def launch(self, w, stop=None):
        real = spotify.wait_opened
        with faked(w), \
                mock.patch.object(winfocus, "app_windows",
                                  side_effect=lambda exe: [w.window()] if w.window() else []), \
                mock.patch.object(winfocus, "bring_up", return_value=True) as up, \
                mock.patch.object(tools.subprocess, "Popen",
                                  side_effect=AssertionError("a second start")), \
                mock.patch.object(spotify, "wait_opened", side_effect=lambda s=None: real(
                    s, sleep=w.sleep, clock=w.now)):
            out = tools.Tools._launch_app(self.APP, stop)
        return out, up

    def test_open_spotify_says_starting_and_shows_it_when_drawn(self):
        w = World(draw_after=6.0)
        out, up = self.launch(w)
        self.assertIsNone(out)
        self.assertEqual(w.said, ["Starting Spotify"])
        self.assertTrue(w.fronts)
        self.assertGreaterEqual(w.fronts[0], 6.0)
        self.assertEqual(w.fronts_undrawn, [])
        up.assert_not_called()

    def test_open_running_spotify_just_comes_up(self):
        w = World(running=True)
        out, up = self.launch(w)
        self.assertIsNone(out)
        up.assert_called_once()
        self.assertEqual(w.said, [])
        self.assertEqual(w.links, [])

    def test_open_spotify_that_never_draws_says_so(self):
        w = World(never_draw=True)
        out, _ = self.launch(w)
        self.assertIn("still loading", out)

    def test_open_app_passes_the_commands_stop(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg, t._apps, t.cancel = {}, [dict(self.APP)], threading.Event()
        with mock.patch.object(tools.Tools, "_launch_app", return_value=None) as launch:
            t._open_app("Spotify").run()
        launch.assert_called_once_with(t._apps[0], t.cancel)


# ---- optional: start it minimized with Jarvis ---------------------------------------------

class PrewarmTest(Base):
    def test_prewarm_starts_it_minimized_only_when_needed(self):
        started = []
        self.assertEqual(spotify.prewarm(running=lambda: True, gaming=lambda: False,
                                         exe="S.exe", start=started.append),
                         "already running")
        self.assertIn("game", spotify.prewarm(running=lambda: False, gaming=lambda: True,
                                              exe="S.exe", start=started.append))
        self.assertIn("not found", spotify.prewarm(running=lambda: False,
                                                   gaming=lambda: False, exe="",
                                                   start=started.append))
        self.assertEqual(started, [])
        self.assertIn("minimized", spotify.prewarm(running=lambda: False,
                                                   gaming=lambda: False, exe="S.exe",
                                                   start=started.append))
        self.assertEqual(started, ["S.exe"])

    def test_the_minimized_flag(self):
        with mock.patch.object(spotify.subprocess, "Popen") as popen:
            spotify._start_minimized("S.exe")
        self.assertEqual(popen.call_args.args[0], ["S.exe", "--minimized"])

    def test_startup_is_off_by_default_and_reads_the_settings(self):
        keep = (spotify.READY_TIMEOUT, spotify.SEARCH_WAIT_COLD, spotify.PREWARM,
                spotify.PREWARM_DELAY)
        keep_unblank = spotify.UNBLANK_ON
        self.addCleanup(setattr, spotify, "UNBLANK_ON", keep_unblank)   # never left on
        try:
            from jarvis.config import DEFAULTS
            self.assertFalse(DEFAULTS["spotify"]["prewarm"])
            with mock.patch.object(spotify, "prewarm",
                                   side_effect=AssertionError("prewarm while off")):
                self.assertIsNone(spotify.startup(DEFAULTS))
            slept = []
            with mock.patch.object(spotify, "prewarm", return_value="started") as pw:
                t = spotify.startup({"spotify": {"prewarm": True, "prewarm_delay_s": 7,
                                                 "ready_timeout": 30}}, sleep=slept.append)
                t.join(2.0)
                pw.assert_called_once()
            self.assertEqual(slept, [7.0])
            self.assertEqual(spotify.READY_TIMEOUT, 30.0)
            spotify.configure({"spotify": {"ready_timeout": "soon"}})   # bad value: kept
            self.assertEqual(spotify.READY_TIMEOUT, 30.0)
        finally:
            (spotify.READY_TIMEOUT, spotify.SEARCH_WAIT_COLD, spotify.PREWARM,
             spotify.PREWARM_DELAY) = keep


# ---- the other Spotify actions start it the same way ---------------------------------------

class OtherActionsTest(Base):
    def test_play_liked_waits_for_the_ui_and_resends_its_link(self):
        w = World(draw_after=4.0, drop_links=0)
        liked = Ctrl("ButtonControl", "Play Liked Songs", on_invoke=lambda: w._play("Liked"))
        shown = {"t": None}

        def open_link(uri):
            if uri == "spotify:collection:tracks":
                w.links.append((w.t, uri, w.drawn()))
                if w.drawn() and shown["t"] is None and len(
                        [x for x in w.links if x[1] == uri]) >= 2:
                    shown["t"] = w.t      # the first link is lost; the second opens it
                return
            w.open(uri)

        def walk(win, maxDepth=40):
            return [(liked, 1)] if shown["t"] is not None else []
        with faked(w), mock.patch.object(spotify.os, "startfile", side_effect=open_link), \
                mock.patch.object(spotify.time, "sleep", side_effect=w.sleep), \
                mock.patch.object(spotify.time, "monotonic", side_effect=w.now), \
                mock.patch("uiautomation.WalkControl", side_effect=walk), \
                mock.patch.object(spotify, "_open_window", side_effect=lambda *a, **k:
                                  spotify.ensure_ready(sleep=w.sleep, clock=w.now).win):
            self.assertEqual(spotify.play_liked(), "playing")
        links = [x for x in w.links if x[1] == "spotify:collection:tracks"]
        self.assertEqual(len(links), 2)
        self.assertGreaterEqual(links[0][0], 4.0)
        self.assertEqual(w.playing, "Liked")


if __name__ == "__main__":
    unittest.main()
