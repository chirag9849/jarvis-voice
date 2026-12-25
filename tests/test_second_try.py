"""An artist's top songs on Spotify, and a second try when an action didn't reach the goal
(design note: "Fred again top 10 songs" searched the whole phrase, found nothing
and stopped; it should open the artist's page, play from Popular, and if a way fails think
and try ONE other way).

Fakes only: a made-up Spotify tree shaped like the real UI Automation one, a fake Claude
client, fake media sessions, fake eyes. Nothing here touches the real Spotify, windows,
media, keys, the network or data/. Deterministic: no real sleeps, a fake clock, the
credit file in a temp folder."""
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import brain, cloud_brain, credit, second_try, spotify, tools
from jarvis.tools import Confirm, Failed, Plan, Question

_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")


def setUpModule():
    _CREDIT.start()


def tearDownModule():
    _CREDIT.stop()
    _TMP.cleanup()


# ---- a made-up Spotify ---------------------------------------------------------------

class Ctrl:
    def __init__(self, kind, name="", kids=(), on_invoke=None):
        self.ControlTypeName, self.Name, self._kids = kind, name, kids
        self._on_invoke = on_invoke
        self.invoked = 0
        self.ProcessId = 1
        self.NativeWindowHandle = 4242

    def GetChildren(self):
        return list(self._kids() if callable(self._kids) else self._kids)

    def GetInvokePattern(self):
        ctrl = self

        class Invoke:
            def Invoke(self):
                ctrl.invoked += 1
                if ctrl._on_invoke is not None:
                    ctrl._on_invoke()
        return Invoke()


def song_row(pos, title, more=None):
    play = Ctrl("ButtonControl", f"Play {title}")
    kids = [Ctrl("GroupControl", title, [Ctrl("DataItemControl", "", [play]),
                                         Ctrl("DataItemControl", title)])]
    if more is not None:
        kids.append(more)
    return Ctrl("DataItemControl", f"{pos} {title}", kids), play


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


TITLES = ["Delilah (pull me out of this)", "Rumble", "Jungle", "Leavemealone", "Places to Be",
          "Adore U", "Marea (we've lost dancing)", "Baby again..", "Danielle (smile on my face)",
          "Admit It (U Don't Wanna Go Home)"]


class World:
    """Spotify showing a search page; the artist link opens his page, whose Popular list
    shows 5 songs until "See more"."""

    def __init__(self, with_artist=True, shown=5, link="Fred again..", more_options=False):
        self.page = "search"
        self.more_buttons = {}
        self.shown = shown
        self.songs = [song_row(i + 1, t, self._more(t) if more_options else None)
                      for i, t in enumerate(TITLES)]
        self.menu_open = None
        self.queued = []
        artist = Ctrl("HyperlinkControl", link, on_invoke=self._open_artist)
        in_bar = Ctrl("HyperlinkControl", link)              # the player bar: never it
        self.artist = artist
        self.see_more = Ctrl("ButtonControl", "See more", on_invoke=self._expand)
        results = [Ctrl("GroupControl", "Top result",
                        ([artist, Ctrl("TextControl", "Artist")] if with_artist else [])
                        + [Ctrl("HyperlinkControl", "Delilah"),
                           Ctrl("ButtonControl", "Play Delilah")])]
        self.search_doc = Ctrl("DocumentControl", "Search for Fred again | Spotify", results)
        self.window = Ctrl("WindowControl", "Spotify Premium", self._window_kids)
        self._bar = Ctrl("GroupControl", "Now playing bar", [in_bar])
        self._library = Ctrl("DataGridControl", "Your Library",
                             [song_row(1, "Fred again..")[0]])

    def _more(self, title):
        def open_menu():
            self.menu_open = title
        b = Ctrl("ButtonControl", f"More options for {title}", on_invoke=open_menu)
        self.more_buttons[title] = b
        return b

    def _open_artist(self):
        self.page = "artist"

    def _expand(self):
        self.shown = 10

    def _window_kids(self):
        out = [self._bar, self._library]
        if self.page == "search":
            out.append(self.search_doc)
        else:
            grid = Ctrl("DataGridControl", "Popular",
                        [Ctrl("HeaderControl", "header")] + [r for r, _ in self.songs[:self.shown]])
            kids = [grid] + ([self.see_more] if self.shown < 10 else [])
            out.append(Ctrl("DocumentControl", "Fred again.. | Spotify", kids))
        return out

    def menu(self):
        """The popup menu (a window of the same process) while a row's menu is open."""
        if self.menu_open is None:
            return []

        def queue():
            self.queued.append(self.menu_open)
            self.menu_open = None
        return [Ctrl("MenuControl", "", [Ctrl("MenuItemControl", "Go to song radio"),
                                         Ctrl("MenuItemControl", "Add to queue",
                                              on_invoke=queue)])]


def run_top(world, count=10, **kw):
    clock = FakeClock()
    opened = []
    root = Ctrl("PaneControl", "Desktop", world.menu)
    with mock.patch.object(spotify, "_open_window", return_value=world.window), \
            mock.patch.object(spotify, "_spotify_window", return_value=world.window), \
            mock.patch.object(spotify, "_bring_to_front"), \
            mock.patch.dict(sys.modules, {"uiautomation": SimpleNamespace(
                GetRootControl=lambda: root)}):
        info = spotify.play_top("Fred again", count, sleep=clock.sleep, clock=clock.now,
                                opener=opened.append, **kw)
    return info, opened


class PlayTopTest(unittest.TestCase):
    def test_artist_page_then_the_first_popular_song(self):
        w = World()
        info, opened = run_top(w)
        self.assertEqual(opened, ["spotify:search:Fred%20again"])   # the name, not the phrase
        self.assertEqual(w.artist.invoked, 1)
        self.assertEqual(info["artist"], "Fred again..")
        self.assertEqual(info["first"], f"1 {TITLES[0]}")
        plays = [p.invoked for _, p in w.songs]
        self.assertEqual(plays, [1] + [0] * 9)                       # only row 1 is played
        self.assertEqual(info["songs"][:2], [f"1 {TITLES[0]}", f"2 {TITLES[1]}"])

    def test_see_more_only_when_more_than_five_are_wanted(self):
        w = World()
        info, _ = run_top(w, 10)
        self.assertEqual(w.see_more.invoked, 1)
        self.assertEqual(len(info["songs"]), 10)
        w = World()
        info, _ = run_top(w, 3)
        self.assertEqual(w.see_more.invoked, 0)
        self.assertEqual(len(info["songs"]), 3)

    def test_the_player_bars_link_is_never_the_artist(self):
        w = World(with_artist=False)
        with self.assertRaises(LookupError) as e:
            run_top(w)
        self.assertIn("no artist", str(e.exception))
        self.assertEqual([p.invoked for _, p in w.songs], [0] * 10)

    def test_a_different_spelling_still_finds_the_artist(self):
        w = World(link="Fred Again")
        info, _ = run_top(w)
        self.assertEqual(w.artist.invoked, 1)
        self.assertEqual(info["artist"], "Fred Again")

    def test_not_the_artist_when_the_name_is_something_else(self):
        w = World(link="Freddie Mercury")
        with self.assertRaises(LookupError):
            run_top(w)

    def test_queue_when_asked_adds_rows_two_to_n(self):
        w = World(more_options=True)
        with mock.patch.object(spotify, "_descend", wraps=spotify._descend):
            info, _ = run_top(w, 4, queue=True)
        self.assertEqual(info["queued"], 3)
        self.assertEqual(w.queued, TITLES[1:4])
        self.assertEqual([p.invoked for _, p in w.songs], [1] + [0] * 9)

    def test_no_queue_by_default(self):
        w = World(more_options=True)
        info, _ = run_top(w, 4)
        self.assertEqual(info["queued"], 0)
        self.assertEqual(w.queued, [])

    def test_artist_page_with_no_popular_list_fails_clearly(self):
        w = World(shown=0)
        with self.assertRaises(LookupError) as e:
            run_top(w)
        self.assertIn("popular", str(e.exception))


# ---- the action and its words ----------------------------------------------------------

class FakeSessions:
    def __init__(self, playing):
        self.playing = playing

    def sessions(self):
        return [SimpleNamespace(playing=self.playing, matches=lambda w: w == "spotify")]


def plain_tools():
    return tools.Tools.__new__(tools.Tools)


class TopSongsToolTest(unittest.TestCase):
    def run_top(self, query, kind="artist", count=0, play_top=None, playing=True):
        t = plain_tools()
        pt = play_top or mock.Mock(return_value={"artist": "Fred again..", "first": "1 x",
                                                 "songs": ["a"] * 10, "queued": 0})
        with mock.patch.object(spotify, "play_top", pt), \
                mock.patch.object(spotify, "play") as plain, \
                mock.patch("jarvis.media.shared", return_value=FakeSessions(playing)), \
                mock.patch.object(tools, "_spotify_eyes", return_value="eyes") as eyes, \
                mock.patch.object(tools.time, "sleep"):
            plan = t._spotify_play(query, kind, count)
            out = plan.run()
        return plan, out, pt, plain, eyes

    def test_the_real_case_goes_to_the_artist_page_not_a_search(self):
        plan, out, pt, plain, _ = self.run_top("Fred Again top 10 songs", "artist")
        self.assertIsNone(out)
        pt.assert_called_once_with("Fred Again", 10)
        plain.assert_not_called()
        self.assertIn("top 10", plan.label)

    def test_the_models_own_kind_and_count(self):
        _, _, pt, plain, _ = self.run_top("Fred again", "top_songs", 5)
        pt.assert_called_once_with("Fred again", 5)
        plain.assert_not_called()

    def test_default_ten_and_a_cap_of_fifty(self):
        _, _, pt, _, _ = self.run_top("Arijit Singh", "top_songs")
        pt.assert_called_once_with("Arijit Singh", 10)
        _, _, pt, _, _ = self.run_top("Arijit Singh", "top_songs", 99)
        pt.assert_called_once_with("Arijit Singh", 50)

    def test_a_plain_song_or_artist_is_still_a_search(self):
        for q, kind in (("Kesariya", "track"), ("Arijit Singh", "artist"),
                        ("Top Gun Anthem", "track")):
            _, _, pt, plain, _ = self.run_top(q, kind)
            plain.assert_called_once_with(q, kind)
            pt.assert_not_called()

    def test_buttons_fail_then_the_eyes_with_what_was_tried(self):
        _, out, _, _, eyes = self.run_top("Fred Again", "top_songs",
                                          play_top=mock.Mock(side_effect=LookupError("no artist")))
        self.assertEqual(out, "eyes")
        job, what, tried = eyes.call_args.args
        self.assertIn("Fred Again", job)
        self.assertEqual(what, "Fred Again's top songs")
        self.assertIn("no artist", tried[0])

    def test_pressed_play_but_nothing_plays_means_the_eyes(self):
        _, out, _, _, eyes = self.run_top("Fred Again", "top_songs", playing=False)
        self.assertEqual(out, "eyes")
        self.assertIn("nothing started", eyes.call_args.args[2][0])

    def test_fewer_songs_than_asked_is_said(self):
        pt = mock.Mock(return_value={"artist": "Fred again..", "first": "1", "songs": ["a"] * 5,
                                     "queued": 0})
        _, out, _, _, _ = self.run_top("Fred Again", "top_songs", play_top=pt)
        self.assertIn("5 showed", out)

    def test_phrasings_of_top_songs(self):
        for q, want in (("Fred Again top 10 songs", ("Fred Again", 10)),
                        ("top 5 songs by Arijit Singh", ("Arijit Singh", 5)),
                        ("Arijit's most popular songs", ("Arijit", 0)),
                        ("Coldplay best songs", ("Coldplay", 0)),
                        ("The Weeknd top songs", ("The Weeknd", 0))):
            self.assertEqual(tools.top_songs_of(q), want, q)
        for q in ("Top Gun songs", "best songs", "Fred Again", "top hits of the 90s",
                  "hindi top songs", "Kesariya"):
            self.assertIsNone(tools.top_songs_of(q), q)


class TopSongsRoutingTest(unittest.TestCase):
    def test_top_songs_is_never_row_one_of_the_list(self):
        for said in ("Play Diljit's top songs.", "Play the top 10 songs by Fred again.",
                     "On Fred Again page play the most popular songs."):
            self.assertIsNone(brain.nth_song(said), said)
        self.assertEqual(brain.nth_song("play the top song on the list"), {"n": 1})
        out = brain.sanity_check("Play Diljit's top songs.", "spotify_play",
                                 {"query": "Diljit", "kind": "top_songs", "count": 10}, None)
        self.assertEqual(out, ("spotify_play", {"query": "Diljit", "kind": "top_songs",
                                                "count": 10}))

    def test_the_tool_is_valid_and_the_strict_count_holds(self):
        self.assertEqual(tools.validate("spotify_play", {"query": "Fred again",
                                                        "kind": "top_songs", "count": 10}),
                         {"query": "Fred again", "kind": "top_songs", "count": 10})
        with self.assertRaises(tools.ToolError):
            tools.validate("spotify_play", {"query": "x", "kind": "best"})
        specs = cloud_brain.claude_tools()
        self.assertLessEqual(sum(1 for s in specs if s["strict"]), cloud_brain.STRICT_MAX)
        spot = [s for s in specs if s["name"] == "spotify_play"][0]
        self.assertIn("top_songs", spot["input_schema"]["properties"]["kind"]["enum"])
        self.assertIn("count", spot["input_schema"]["properties"])


# ---- the failure signal ------------------------------------------------------------------

class FailedSignalTest(unittest.TestCase):
    def test_a_failed_is_a_plain_message_to_everything_else(self):
        f = Failed("Spotify didn't find X.", ["searched X"], "not_found")
        self.assertIsInstance(f, str)
        self.assertEqual(f, "Spotify didn't find X.")
        self.assertEqual(f.tried, ["searched X"])
        self.assertTrue(f.startswith("Spotify"))

    def eyes_run(self, said):
        res = SimpleNamespace(said=said, ok=False, stopped="", steps=1, actions=[])
        win = SimpleNamespace(NativeWindowHandle=7)
        with mock.patch.object(spotify, "_spotify_window", return_value=win), \
                mock.patch("jarvis.eyes.get", return_value=object()), \
                mock.patch("jarvis.eyes.fallback", return_value=(False, res)), \
                mock.patch("jarvis.winfocus.bring_to_front"), \
                mock.patch.object(tools.time, "sleep"):
            return tools._spotify_eyes("job", "Fred", ["the search failed"])

    def test_spotify_not_found_and_not_started_are_failed(self):
        out = self.eyes_run("NOT_FOUND")
        self.assertIsInstance(out, Failed)
        self.assertEqual(out, "Spotify didn't find Fred.")
        self.assertEqual(out.tried[0], "the search failed")
        self.assertIn("nothing matched", out.tried[1])
        out = self.eyes_run("DONE")
        self.assertIsInstance(out, Failed)
        self.assertEqual(out.reason, "not_started")

    def test_no_eyes_at_all_is_failed_too(self):
        with mock.patch.object(spotify, "_spotify_window", return_value=None):
            out = tools._spotify_eyes("job", "Fred", ["x"])
        self.assertIsInstance(out, Failed)

    def test_youtube_with_no_video_is_failed_and_still_opens_the_search(self):
        t = plain_tools()
        t._browse = mock.Mock()
        with mock.patch.object(tools, "_first_youtube_video", return_value=None), \
                mock.patch.object(tools, "_note_list"):
            out = t._youtube_search_play("zzz qqq").run()
        self.assertIsInstance(out, Failed)
        t._browse.assert_called_once()
        self.assertIn("zzz qqq", out.tried[0])

    def test_youtube_found_is_not_failed(self):
        t = plain_tools()
        t._browse_how = mock.Mock(return_value="opened")
        with mock.patch.object(tools, "_first_youtube_video", return_value=("abc", "T")):
            self.assertIsNone(t._youtube_search_play("x").run())

    def test_netflix_not_found_and_not_started_are_failed_but_profile_and_stop_are_not(self):
        t = plain_tools()
        t._browse = mock.Mock()

        def run(said="", ok=False, stopped=""):
            res = SimpleNamespace(said=said, ok=ok, stopped=stopped, steps=1, actions=[])
            eyes = SimpleNamespace(run=lambda *a, **k: res, cost_usd=lambda: 0.0)
            with mock.patch("jarvis.eyes.get", return_value=eyes), \
                    mock.patch("jarvis.browser.netflix_window", return_value=5), \
                    mock.patch("jarvis.browser.netflix_playing", return_value=False), \
                    mock.patch.object(tools.time, "sleep"):
                return t._netflix_find_and_play("Dark", "https://x")
        self.assertIsInstance(run("NOT_FOUND"), Failed)
        self.assertIsInstance(run("DONE", ok=True), Failed)          # clicked, never played
        self.assertNotIsInstance(run("PROFILE"), Failed)
        self.assertNotIsInstance(run(stopped="stop word"), Failed)

    def test_pick_video_failures_only(self):
        self.assertIsInstance(tools._failed_pick("I don't see a third video in that list.",
                                                 "think school", "third"), Failed)
        self.assertIsInstance(tools._failed_pick("I couldn't open the third video. Click it "
                                                 "there.", "", "third"), Failed)
        for plain in ("I stopped (stop word).", "Brave isn't open.", None):
            self.assertNotIsInstance(tools._failed_pick(plain, "", "third"), Failed)


# ---- Claude's one different approach --------------------------------------------------

def tool_use(name, args):
    return SimpleNamespace(type="tool_use", name=name, input=args)


class FakeClient:
    def __init__(self, calls=(), errors=(), stop="tool_use"):
        self.stop = stop
        self.calls, self.errors, self.requests = list(calls), list(errors), []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kw):
        self.requests.append(kw)
        if self.errors:
            err = self.errors.pop(0)
            if err is not None:
                raise err
        usage = SimpleNamespace(input_tokens=500, output_tokens=60, cache_read_input_tokens=0,
                                cache_creation_input_tokens=0)
        return SimpleNamespace(usage=usage, stop_reason=self.stop,
                               content=[tool_use(n, a) for n, a in self.calls])


def stub_brain(client, ok=True):
    return SimpleNamespace(client=client, claude_ok=ok, system="rules", tools=[],
                           model="claude-haiku-5-5")


SAID = "On Fred Again, uh, page, you have to find the top 10 songs and play them."
FIRST = {"query": "Fred Again top 10 songs", "kind": "artist"}
FAILED = Failed("Spotify didn't find Fred Again top 10 songs.",
                ["Spotify's search for 'Fred Again top 10 songs' (kind artist): no result",
                 "the eyes looked at Spotify: nothing matched"])


class DecideTest(unittest.TestCase):
    def decide(self, client, said=SAID, tool="spotify_play", args=FIRST, failed=FAILED, **kw):
        with mock.patch.object(second_try.spend, "paused", return_value=False):
            return second_try.decide(stub_brain(client, **kw), said, tool, dict(args), failed)

    def test_a_different_approach_through_the_same_checks(self):
        c = FakeClient([("spotify_play", {"query": "Fred again..", "kind": "top_songs",
                                          "count": 10})])
        out = self.decide(c)
        self.assertEqual(out, ("spotify_play", {"query": "Fred again..", "kind": "top_songs",
                                                "count": 10}))
        req = c.requests[0]
        self.assertEqual(req["model"], "claude-sonnet-5-6")          # Sonnet, said in the module
        self.assertEqual(req["thinking"], {"type": "adaptive"})
        self.assertEqual(req["output_config"], {"effort": "medium"})
        prompt = req["messages"][0]["content"]
        for part in (SAID, "spotify_play", "Fred Again top 10 songs", "nothing matched",
                     "Spotify didn't find", "ONE different approach"):
            self.assertIn(part, prompt)

    def test_the_same_action_again_is_not_a_retry(self):
        self.assertIsNone(self.decide(FakeClient([("spotify_play", dict(FIRST))])))

    def test_no_tool_an_answer_or_a_shutdown_is_nothing_to_try(self):
        self.assertIsNone(self.decide(FakeClient([])))
        self.assertIsNone(self.decide(FakeClient([("jarvis_shutdown", {})])))
        self.assertIsNone(self.decide(FakeClient([("ignore", {})])))

    def test_a_call_from_an_unfinished_answer_never_runs(self):
        for stop in ("max_tokens", "refusal", "schema_enforcement_failed"):
            c = FakeClient([("spotify_play", {"query": "Fred again.."})], stop=stop)
            self.assertIsNone(self.decide(c), stop)

    def test_a_question_is_allowed(self):
        out = self.decide(FakeClient([("ask", {"question": "Which Fred again song?"})]))
        self.assertEqual(out[0], "ask")

    def test_only_the_first_of_several_tool_calls(self):
        c = FakeClient([("spotify_play", {"query": "Fred again..", "kind": "top_songs"}),
                        ("youtube_play", {"query": "Fred again top songs"})])
        out = self.decide(c)
        self.assertEqual(out[0], "spotify_play")

    def test_sonnet_fails_then_the_brains_own_model_once(self):
        c = FakeClient([("spotify_play", {"query": "Fred again..", "kind": "top_songs"})],
                       errors=[RuntimeError("model overloaded")])
        out = self.decide(c)
        self.assertEqual(out[0], "spotify_play")
        self.assertEqual([r["model"] for r in c.requests],
                         ["claude-sonnet-5-6", "claude-haiku-5-5"])

    def test_both_fail_is_none_not_an_error(self):
        c = FakeClient([], errors=[RuntimeError("a"), RuntimeError("b")])
        self.assertIsNone(self.decide(c))
        self.assertEqual(len(c.requests), 2)

    def test_no_claude_or_out_of_credit_means_no_call(self):
        c = FakeClient([("spotify_play", {"query": "x"})])
        self.assertIsNone(self.decide(c, ok=False))
        self.assertIsNone(second_try.decide(SimpleNamespace(), SAID, "spotify_play", FIRST,
                                            FAILED))
        with mock.patch.object(second_try.spend, "paused", return_value=True):
            self.assertIsNone(second_try.decide(stub_brain(c), SAID, "spotify_play", FIRST,
                                                FAILED))
        self.assertEqual(c.requests, [])

    def test_the_call_is_charged_as_sonnet_with_its_purpose(self):
        c = FakeClient([("spotify_play", {"query": "Fred again..", "kind": "top_songs"})])
        with mock.patch.object(credit, "charge") as charge:
            self.decide(c)
        self.assertEqual(charge.call_args.kwargs, {"model": "claude-sonnet-5-6",
                                                   "purpose": "second try"})


# ---- the app: Thinking..., one retry, the checks ------------------------------------------

def make_app(plans, retry=None, brain_client=True):
    """Jarvis with a fake brain, tools and box. `plans`: tool name -> Plan; `retry`: what
    second_try.decide answers (a tuple, None, or a function)."""
    from jarvis import app as app_mod
    a = app_mod.Jarvis.__new__(app_mod.Jarvis)
    a.cfg = {"general": {"stop_word": "terminate"}, "commands": {"mode": "model"},
             "overlay": {"hold_ms": 0}, "stt": {"answer_timeout": 15.0},
             "agent": {"confirm_listen_s": 20}}
    a.brain = mock.Mock()
    a.brain.client = object() if brain_client else None
    a.brain.decide.return_value = ("spotify_play", dict(FIRST))
    a.tools = mock.Mock()
    a.tools.plan.side_effect = lambda name, args: plans[name]
    a.overlay = mock.Mock()
    a.memory = mock.Mock()
    a._ctx = {"done": mock.Mock(wait=lambda t: True), "text": None}
    a._cancel = threading.Event()
    a._pending = None
    a._duck = None
    a._wake_paused_at = 0.0
    a.follow_up = None
    a.dry_run = False
    a.SLOW_S = 5.0
    a._flash = mock.Mock()
    a._log_command = mock.Mock()
    a._ask_back = mock.Mock()
    a._ask_confirm = mock.Mock()
    a._starts_media = mock.Mock(return_value=False)
    a._second = mock.Mock(side_effect=retry if callable(retry) else None,
                          return_value=None if callable(retry) else retry)
    return a, app_mod


def go(a, text=SAID):
    entry = {}
    with mock.patch.object(second_try, "decide", a._second):
        a._decide_and_act(text, 0, None, entry, {"strong": True})
    return entry


def statuses(a):
    return [c.args[0] for c in a.overlay.working.call_args_list]


class SecondTryAppTest(unittest.TestCase):
    def test_failed_then_thinking_then_the_other_way_works(self):
        ran = []
        a, _ = make_app(
            {"spotify_play": Plan("first", lambda: ran.append("first") or FAILED),
             "spotify_play2": None},
            retry=("spotify_play", {"query": "Fred again..", "kind": "top_songs"}))
        plans = iter([Plan("first", lambda: ran.append("first") or FAILED),
                      Plan("second", lambda: ran.append("second"))])
        a.tools.plan.side_effect = lambda name, args: next(plans)
        entry = go(a)
        self.assertEqual(ran, ["first", "second"])
        self.assertIn("Thinking...", statuses(a))
        self.assertIn("Trying another way", statuses(a))
        self.assertEqual(entry["outcome"], "done")
        self.assertEqual(entry["args"], {"query": "Fred again..", "kind": "top_songs"})
        self.assertEqual(entry["second_try"]["first"]["said"],
                         "Spotify didn't find Fred Again top 10 songs.")
        self.assertEqual(entry["second_try"]["model"], "claude-sonnet-5-6")
        a._second.assert_called_once()
        a._flash.assert_not_called()
        self.assertEqual(a._second.call_args.args[2], "spotify_play")
        self.assertEqual(a._second.call_args.args[3], FIRST)

    def test_at_most_one_retry_then_it_says_plainly(self):
        ran = []
        again = Failed("Spotify didn't start, even after I clicked.", ["clicked"])
        plans = iter([Plan("first", lambda: ran.append(1) or FAILED),
                      Plan("second", lambda: ran.append(2) or again),
                      Plan("third", lambda: ran.append(3))])
        a, _ = make_app({}, retry=("youtube_play", {"query": "Fred again top songs"}))
        a.tools.plan.side_effect = lambda name, args: next(plans)
        entry = go(a)
        self.assertEqual(ran, [1, 2])                       # never a third
        a._second.assert_called_once()
        self.assertTrue(entry["outcome"].startswith("failed: I tried twice"))
        text = a._flash.call_args.args[0]
        self.assertIn("tried twice", text)
        self.assertIn("didn't start", text)
        self.assertTrue(a._flash.call_args.kwargs["error"])
        a.memory.note.assert_called_with(SAID, entry["outcome"])

    def test_nothing_different_to_try_keeps_the_first_message(self):
        a, _ = make_app({"spotify_play": Plan("first", lambda: FAILED)}, retry=None)
        entry = go(a)
        a._second.assert_called_once()
        self.assertEqual(a._flash.call_args.args[0], str(FAILED))
        self.assertTrue(entry["outcome"].startswith("failed"))
        self.assertIn("Thinking...", statuses(a))

    def test_only_a_failed_is_retried(self):
        confirm = Confirm("Send hi to Mom? Say 'allowed, allowed'.", lambda: None, "send")
        for result in (None, "Volume 40%.", "I won't do that: it deletes things.",
                       "I stopped (stop word).", Question("Which one?"), confirm):
            a, _ = make_app({"spotify_play": Plan("p", lambda r=result: r)}, retry=("x", {}))
            go(a)
            a._second.assert_not_called()

    def test_a_question_or_confirmation_from_the_retry_goes_the_usual_way(self):
        plans = iter([Plan("first", lambda: FAILED),
                      Plan("second", lambda: Confirm("Close it? Say 'allowed, allowed'.",
                                                     lambda: None, "close"))])
        a, _ = make_app({}, retry=("screen_task", {"goal": "x"}))
        a.tools.plan.side_effect = lambda name, args: next(plans)
        go(a)
        a._ask_confirm.assert_called_once()
        a._flash.assert_not_called()
        plans = iter([Plan("first", lambda: FAILED), Plan("ask", lambda: None)])
        a, _ = make_app({}, retry=("ask", {"question": "Which Fred again song?"}))
        second = Plan("ask", lambda: None, ask="Which Fred again song?")
        plans = iter([Plan("first", lambda: FAILED), second])
        a.tools.plan.side_effect = lambda name, args: next(plans)
        go(a)
        self.assertEqual(a._ask_back.call_args.args[1], "Which Fred again song?")

    def test_no_screen_task_from_the_retry_after_an_unsure_wake(self):
        # Rule 27: a wake that couldn't be confirmed never starts the screen agent.
        ran = []
        plans = {"spotify_play": Plan("first", lambda: FAILED),
                 "screen_task": Plan("screen", lambda: ran.append("screen"))}
        a, _ = make_app(plans, retry=("screen_task", {"goal": "play the top songs"}))
        entry = {}
        with mock.patch.object(second_try, "decide", a._second):
            a._decide_and_act(SAID, 0, None, entry, {"unsure": True})
        self.assertEqual(ran, [])
        self.assertEqual(entry["tool"], "spotify_play")
        self.assertTrue(entry["outcome"].startswith("failed"))

    def test_a_retry_the_tools_refuse_is_dropped(self):
        def plan(name, args):
            if name == "spotify_play":
                return Plan("first", lambda: FAILED)
            raise tools.ToolError("I can't do that (made_up).")
        a, _ = make_app({}, retry=("made_up", {}))
        a.tools.plan.side_effect = plan
        entry = go(a)
        self.assertEqual(a._flash.call_args.args[0], str(FAILED))
        self.assertIn("error", entry["second_try"])

    def test_the_stop_word_while_it_thinks_stops_everything(self):
        release, ran = threading.Event(), []

        def slow(*a, **k):
            release.wait(5)
            return ("youtube_play", {"query": "x"})
        plans = iter([Plan("first", lambda: FAILED),
                      Plan("second", lambda: ran.append(2))])
        a, _ = make_app({}, retry=slow)
        a.tools.plan.side_effect = lambda name, args: next(plans)
        threading.Timer(0.3, a._cancel.set).start()
        try:
            entry = go(a)
        finally:
            release.set()
        self.assertEqual(entry["outcome"], "stopped")
        self.assertEqual(ran, [])

    def test_a_local_brain_or_a_dry_run_makes_no_retry(self):
        a, _ = make_app({"spotify_play": Plan("p", lambda: FAILED)}, retry=("x", {}),
                        brain_client=False)
        entry = go(a)
        a._second.assert_not_called()
        self.assertTrue(entry["outcome"].startswith("failed"))
        a, _ = make_app({"spotify_play": Plan("p", lambda: FAILED)}, retry=("x", {}))
        a.dry_run = True
        go(a)
        a._second.assert_not_called()

    def test_a_failed_retry_is_not_learned_as_a_name(self):
        a, _ = make_app({"spotify_play": Plan("p", lambda: FAILED)}, retry=None)
        a._ran = mock.Mock()
        go(a)
        a._ran.assert_not_called()

    def test_steps_retry_the_failed_step_once_and_carry_on(self):
        ran = []
        plans = {"video": Plan("v", lambda: ran.append("v") or Failed("I couldn't find a "
                                                                      "video for x.")),
                 "retry_tool": Plan("r", lambda: ran.append("r")),
                 "app_control": Plan("c", lambda: ran.append("c"))}
        a, _ = make_app(plans, retry=("retry_tool", {}))
        a._pace = mock.Mock(return_value=(0, 0))
        a._take_agent_report = mock.Mock()
        entry = {}
        steps = [{"tool": "video", "args": {"query": "x"}},
                 {"tool": "app_control", "args": {"action": "pause"}}]
        with mock.patch.object(second_try, "decide", a._second):
            a._run_steps("play x then pause", steps, 0, None, entry)
        self.assertEqual(ran, ["v", "r", "c"])
        self.assertEqual(entry["outcome"], "done")
        a._second.assert_called_once()

    def test_a_step_that_fails_twice_is_a_failed_outcome(self):
        plans = {"video": Plan("v", lambda: Failed("I couldn't find a video for x.")),
                 "retry_tool": Plan("r", lambda: Failed("nope"))}
        a, _ = make_app(plans, retry=("retry_tool", {}))
        a._pace = mock.Mock(return_value=(0, 0))
        a._take_agent_report = mock.Mock()
        entry = {}
        steps = [{"tool": "video", "args": {"query": "x"}}]
        with mock.patch.object(second_try, "decide", a._second), \
                mock.patch.object(type(a), "_ran"):
            a._run_steps("play x", steps, 0, None, entry)
        self.assertTrue(entry["outcome"].startswith("failed: I tried twice"))


if __name__ == "__main__":
    unittest.main()
