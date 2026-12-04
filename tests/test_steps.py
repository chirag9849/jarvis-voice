"""Two things in one request, "the second video", and Netflix full screen (design note). Nothing here touches the owner's real Brave, keys or screen."""
import json
import sys
import threading
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import tempfile
from pathlib import Path

from jarvis import brain, browser, cloud_brain, credit, eyes
from jarvis.tools import Plan, Question

# Fake Claude calls must never come off the owner's real credit count.
_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")


def setUpModule():
    _CREDIT.start()


def tearDownModule():
    _CREDIT.stop()

# The "Right now" the model saw at 21:13 (live log), three YouTube tabs open.
CTX = ("Right now: Paused: Spotify (Post Malone - Chemical); YouTube in Brave (Funniest "
       "ohnepixel Clips This Year so Far... (2026)). In front: Brave (YouTube), Funniest "
       "ohnepixel Clips This Year so Far... (2026). YouTube videos open in Brave (* = the "
       "tab on screen): * Funniest ohnepixel Clips This Year so Far... (2026) | SIDEMEN "
       "FIRST TO ESCAPE THE MANSION | AI Just Crossed the Terrifying Line - Now What? "
       "Screens (the user's numbers): 1 = right, 144 Hz; 2 = middle, 240 Hz, main; 3 = "
       "left, projector. The window in front is on screen 2.")
SIDEMEN = "SIDEMEN FIRST TO ESCAPE THE MANSION"
REAL_NETFLIX_FULL_SCREEN = browser.netflix_full_screen     # before any test module fakes it


# The "Right now" at 21:56: a YouTube search page ("Think School video") in front.
CTX_2156 = ("Right now: Paused: YouTube in Brave (SIDEMEN FIRST TO ESCAPE THE MANSION). "
            "Spotify is closed. In front: Brave (YouTube), Think School video. YouTube "
            "videos open in Brave (* = the tab on screen): Funniest ohnepixel Clips This "
            "Year so Far... (2026) | SIDEMEN FIRST TO ESCAPE THE MANSION | AI Just Crossed "
            "the Terrifying Line - Now What? | review video from Think School | * Think "
            "School video Screens (the user's numbers): 1 = right, 144 Hz; 2 = middle, 240 "
            "Hz; 3 = left, projector, main. The window in front is on screen 3.")


class NthVideoTest(unittest.TestCase):
    """A video by its place. 21:56-21:57 live: all three went to the second / third open
    TAB; the owner meant the list on the page (the eyes look and click)."""

    def check(self, said, tool, args, want, ctx=CTX_2156):
        self.assertEqual(brain.sanity_check(said, tool, dict(args), ctx), want,
                         f"{said} / {tool}")

    def test_the_three_live_requests(self):
        self.check("Play the third video on this list.", "app_control",
                   {"app": "youtube", "action": "other", "keys": "third video in the list"},
                   ("pick_video", {"n": 3, "screen": True}))
        self.check("Play the second video from my screen.", "youtube_play",
                   {"query": SIDEMEN, "monitor": 3}, ("pick_video", {"n": 2, "screen": True}))
        for tool, args in (("youtube_play", {"query": SIDEMEN}),
                           ("media", {"action": "play", "app": "youtube"})):
            self.check("On the Think School tab that we have, play the second video.", tool,
                       args, ("pick_video", {"n": 2, "tab": "think school"}))

    def test_other_ways_to_say_it(self):
        self.check("open the ThinkSchool tab and play the second video", "app_control",
                   {"app": "brave", "action": "next_tab"},
                   ("pick_video", {"n": 2, "tab": "thinkschool"}))
        self.check("go to the tab with think school and play the first video",
                   "youtube_play", {"query": "think school"},
                   ("pick_video", {"n": 1, "tab": "think school"}))
        self.check("click the 2nd result", "youtube_search", {"query": "2nd result"},
                   ("pick_video", {"n": 2, "screen": True}))
        self.check("play the second one here", "ask", {"question": "Which one?"},
                   ("pick_video", {"n": 2, "screen": True}))
        self.check("play video number 4 on this page", "video", {"query": "number 4"},
                   ("pick_video", {"n": 4, "screen": True}))
        self.check("play the second of these videos", "youtube_play", {"query": "x"},
                   ("pick_video", {"n": 2, "screen": True}))

    def test_no_list_named_is_decided_when_it_runs(self):
        # 21:13: "on my YouTube" names no list; "full screen" isn't "on the screen".
        said = "Exit full screen and play the second video on my YouTube."
        for tool, args in (("youtube_play", {"query": SIDEMEN}),
                           ("media", {"action": "play", "app": "youtube"}),
                           ("app_control", {"app": "youtube", "action": "next"})):
            self.check(said, tool, args, ("pick_video", {"n": 2}), CTX)
        self.check("play the third youtube tab", "video", {"query": ""},
                   ("pick_video", {"n": 3, "tabs": True}), CTX)

    def test_not_a_pick(self):
        full = ("app_control", {"app": "youtube", "action": "full_screen"})
        self.check("Full screen the first video that I'm playing.", *full, full, CTX)
        self.check("Exit full screen and play the second video on my YouTube.",
                   "app_control", {"app": "youtube", "action": "exit_full_screen"},
                   ("app_control", {"app": "youtube", "action": "exit_full_screen"}), CTX)
        # A real shortcut isn't a pick; "the second one" alone could answer anything.
        self.assertNotEqual(brain.sanity_check(
            "open a new tab and play the third video", "app_control",
            {"app": "brave", "action": "other", "keys": "ctrl+t"}, CTX_2156)[0], "pick_video")
        self.check("play the second one", "ask", {"question": "Which one?"},
                   ("ask", {"question": "Which one?"}))
        self.assertIsNone(brain.nth_pick("play the second episode"))
        self.assertIsNone(brain.nth_pick("the second video was great"))
        self.assertEqual(brain.tab_name("open a new tab and play it"), "")
        self.assertEqual(brain.tab_name("go to the third tab"), "")


class PickVideoToolTest(unittest.TestCase):
    """tools._pick_video decides page or tab; Brave, tabs and eyes are all fake."""

    def tools(self):
        from jarvis import tools
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {}}
        return t

    def plan(self, n, url="", ntabs=3, eyes_on=True, named=None, **kw):
        win = SimpleNamespace(NativeWindowHandle=7)
        hits = [{"title": f"tab {i + 1}", "win": win} for i in range(ntabs)]
        page = {"win": win, "url": url} if url is not None else None
        self.pick = mock.Mock(return_value=None)
        self.switch = mock.Mock()
        with mock.patch.object(browser, "front_page", return_value=page), \
                mock.patch.object(browser, "video_tabs", return_value=hits), \
                mock.patch.object(browser, "tab_named", return_value=named), \
                mock.patch.object(browser, "pick_on_page", self.pick), \
                mock.patch.object(browser, "switch_and_play", self.switch), \
                mock.patch.object(eyes, "get", return_value=object() if eyes_on else None):
            plan = self.tools()._pick_video(n, **kw)
            plan.run()
        return plan

    def test_a_search_page_in_front_is_the_list(self):
        p = self.plan(3, "youtube.com/results?search_query=think+school+video")
        self.assertEqual(p.label, "▶  third video on the page")
        self.pick.assert_called_once_with(3)
        self.switch.assert_not_called()

    def test_words_about_the_screen_use_the_page_even_on_a_video(self):
        self.plan(2, "youtube.com/watch?v=abc", screen=True)
        self.pick.assert_called_once_with(2)

    def test_a_named_tab(self):
        hit = {"title": "Think School video", "win": None, "tab": None}
        p = self.plan(2, "youtube.com/watch?v=abc", named=hit, tab="think school")
        self.assertIn("Think School video", p.label)
        self.pick.assert_called_once_with(2, hit)
        from jarvis.tools import ToolError
        with self.assertRaises(ToolError):
            self.plan(2, named=None, tab="cooking")

    def test_watching_a_video_the_nth_tab(self):
        # 21:13 "exit full screen and play the second video on my YouTube": the tabs.
        p = self.plan(2, "youtube.com/watch?v=abc")
        self.assertEqual(p.label, "▶  tab 2")
        self.switch.assert_called_once()
        self.pick.assert_not_called()
        p = self.plan(3, "youtube.com/results?search_query=x", tabs=True)   # "third tab"
        self.assertEqual(p.label, "▶  tab 3")
        self.switch.assert_called_once()
        self.pick.assert_not_called()

    def test_past_the_last_tab_the_page_on_screen(self):
        self.plan(5, "youtube.com/watch?v=abc")
        self.pick.assert_called_once_with(5)

    def test_without_eyes_or_youtube_it_says_so(self):
        from jarvis.tools import ToolError
        with self.assertRaises(ToolError) as e:
            self.plan(3, "youtube.com/results?search_query=x", eyes_on=False)
        self.assertIn("eyes", str(e.exception))
        with self.assertRaises(ToolError) as e:
            self.plan(3, "google.com/search?q=x", screen=True)
        self.assertIn("YouTube", str(e.exception))


class PickOnPageTest(unittest.TestCase):
    """browser.pick_on_page with the window, address bar and eyes faked."""

    def run_pick(self, said="DONE", worked=True, url="youtube.com/results?search_query=x",
                 front=True, ready=True):
        win = SimpleNamespace(NativeWindowHandle=7)
        res = eyes.Result(ok=worked, said=said) if ready else None
        fb = mock.Mock(return_value=(worked, res))
        played = mock.Mock()
        with mock.patch.object(browser, "front_page", return_value={"win": win, "url": url}), \
                mock.patch.object(browser, "_bring_up", return_value=front), \
                mock.patch.object(browser, "active_url", return_value=url), \
                mock.patch.object(browser, "_play_opened", played), \
                mock.patch.object(eyes, "fallback", fb):
            out = browser.pick_on_page(3)
        return out, fb, played

    def test_the_eyes_get_the_job_and_it_plays(self):
        out, fb, played = self.run_pick()
        self.assertIsNone(out)
        job = fb.call_args.args[0]
        self.assertIn("third video", job)
        self.assertIn("Don't count ads", job)
        self.assertEqual(fb.call_args.kwargs["page_ok"], browser.youtube_any_page_ok)
        played.assert_called_once()

    def test_what_it_says_when_it_cant(self):
        self.assertIn("don't see a third", self.run_pick("NOT_FOUND", False)[0])
        self.assertIn("Click it there", self.run_pick("STUCK", False)[0])
        self.assertIn("eyes", self.run_pick(worked=False, ready=False)[0])
        self.assertIn("bring Brave up", self.run_pick(front=False)[0])
        out, fb, _ = self.run_pick(url="mail.google.com/mail/u/0")
        self.assertIn("isn't YouTube", out)
        fb.assert_not_called()                       # never looks at mail

    def test_list_pages(self):
        self.assertTrue(browser.is_youtube_list("youtube.com/results?search_query=a+b"))
        self.assertTrue(browser.is_youtube_list("www.youtube.com/@ThinkSchool/videos"))
        self.assertTrue(browser.is_youtube_list("youtube.com/"))
        self.assertFalse(browser.is_youtube_list("youtube.com/watch?v=abc"))
        self.assertFalse(browser.is_youtube_list("studio.youtube.com/channel/x"))
        self.assertFalse(browser.is_youtube_list("youtube.com/account"))
        self.assertFalse(browser.is_youtube_list("notyoutube.com/results"))


class OpenOnYouTubeTest(unittest.TestCase):
    """22:11 live: "Open ThinkSchool on YouTube and play the second video" played the
    second TAB (Sidemen); "Open Think School on YouTube" just showed the YouTube tab."""

    def check(self, said, tool, args, want):
        self.assertEqual(brain.sanity_check(said, tool, dict(args), CTX_2156), want,
                         f"{said} / {tool}")

    def test_the_live_requests(self):
        self.check("Open ThinkSchool on YouTube and play the second video.", "youtube_play",
                   {"query": "Think School second video"},
                   ("pick_video", {"n": 2, "query": "thinkschool"}))
        for tool, args in (("open_app", {"name": "YouTube ThinkSchool"}),
                           ("youtube_search", {"query": "Think School"}),
                           ("youtube_play", {"query": "Think School"})):
            self.check("Open Think School on YouTube.", tool, args,
                       ("youtube_open", {"query": "think school"}))

    def test_23_20_live_requests(self):
        """23:20: "Open things school on YouTube" (Whisper's "Think School") searched
        for "school"; "Change the search to Think School on this tab" played a video."""
        for tool, args in (("open_app", {"name": "YouTube"}),
                           ("youtube_play", {"query": "things school", "newest": False})):
            self.check("Open things school on YouTube.", tool, args,
                       ("youtube_open", {"query": "things school"}))
        self.check('Change the search to "Think School" on this tab.', "youtube_play",
                   {"query": "Think School"}, ("youtube_search", {"query": "Think School"}))
        self.check("look up think school instead", "video", {"query": "think school"},
                   ("youtube_search", {"query": "think school"}))
        # Words inside a name stay; filler at the ends goes.
        self.check("open one piece on youtube", "open_app", {"name": "YouTube"},
                   ("youtube_open", {"query": "one piece"}))
        self.check("open the think school channel on youtube", "open_app",
                   {"name": "YouTube"}, ("youtube_open", {"query": "think school"}))
        self.check("open something on youtube", "open_app", {"name": "YouTube"},
                   ("open_app", {"name": "YouTube"}))
        # "X channel" opens the channel (23:50: one was a search, two were thrown away).
        self.check("Open the ThinkSchool YouTube channel.", "youtube_search",
                   {"query": "Think School YouTube channel"},
                   ("youtube_open", {"query": "thinkschool"}))
        self.check("open think school channel", "youtube_search",
                   {"query": "Think School channel"}, ("youtube_open", {"query": "think school"}))
        self.check("go to mrbeast youtube channel", "open_app", {"name": "YouTube"},
                   ("youtube_open", {"query": "mrbeast"}))
        self.check("search think school channel", "youtube_search",
                   {"query": "think school channel"},
                   ("youtube_search", {"query": "think school channel"}))
        # A search with a play word is still a video to play.
        self.check("search for the sidemen escape video and play it", "youtube_play",
                   {"query": "sidemen escape"}, ("youtube_play", {"query": "sidemen escape"}))

    def test_other_ways_to_name_it(self):
        self.check("play the second video from think school", "youtube_play",
                   {"query": "think school"}, ("pick_video", {"n": 2, "query": "think school"}))
        self.check("play the second video on think school's channel", "youtube_play",
                   {"query": "think school"}, ("pick_video", {"n": 2, "query": "think school"}))
        self.check("search for cold coffee recipe and play the second video", "youtube_search",
                   {"query": "cold coffee recipe"},
                   ("pick_video", {"n": 2, "query": "cold coffee recipe"}))
        self.check("open youtube for mrbeast", "open_app", {"name": "YouTube"},
                   ("youtube_open", {"query": "mrbeast"}))

    def test_what_stays_as_it_was(self):
        self.check("search think school on youtube", "youtube_search",
                   {"query": "think school"}, ("youtube_search", {"query": "think school"}))
        self.check("open youtube", "open_app", {"name": "YouTube"},
                   ("open_app", {"name": "YouTube"}))
        self.check("play think school on youtube", "youtube_play", {"query": "think school"},
                   ("youtube_play", {"query": "think school"}))
        self.assertEqual(brain.youtube_target("open the sidemen video on youtube"), "")
        # No name: the list in front / the tabs, as before.
        for said in ("exit full screen and play the second video on my YouTube.",
                     "go to youtube and play the second video",
                     "open a new tab and play the second video"):
            self.assertEqual(brain.nth_pick(said), {"n": 2}, said)
        self.assertEqual(brain.sanity_check("open youtube and play the third video",
                                            "open_app", {"name": "YouTube"}, CTX_2156),
                         ("pick_video", {"n": 3}))


def yt_page(*renderers):
    data = {"contents": [{"itemSectionRenderer": {"contents": list(renderers)}}]}
    return SimpleNamespace(text="<script>var ytInitialData = " + json.dumps(data) +
                           ";</script>")


def channel(name, path):
    return {"channelRenderer": {"title": {"simpleText": name}, "navigationEndpoint": {
        "browseEndpoint": {"canonicalBaseUrl": path}}}}


def video(vid):
    return {"videoRenderer": {"videoId": vid, "title": {"runs": [{"text": vid}]}}}


class YouTubeChannelTest(unittest.TestCase):
    """tools._youtube_channel on a made-up search page (no network)."""

    def find(self, query, page):
        from jarvis import tools
        with mock.patch.object(tools.requests, "get", return_value=page):
            return tools._youtube_channel(query)

    def test_the_channel_at_the_top(self):
        page = yt_page(channel("Think School", "/@ThinkSchool"), video("a"), video("b"))
        for q in ("think school", "thinkschool", "Think School"):
            self.assertEqual(self.find(q, page), "https://www.youtube.com/@ThinkSchool/videos")

    def test_not_a_channel(self):
        self.assertIsNone(self.find("cold coffee recipe",
                                    yt_page(video("a"), channel("Coffee Lab", "/@coffeelab"))))
        # A channel far down the results doesn't count.
        self.assertIsNone(self.find("think school", yt_page(
            video("a"), video("b"), video("c"), channel("Think School", "/@ThinkSchool"))))
        self.assertIsNone(self.find("think school", SimpleNamespace(text="<html></html>")))


class OpenThenPickTest(unittest.TestCase):
    def tools(self):
        from jarvis import tools
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {"browser": ""}}
        t._browse = mock.Mock()
        return t

    def test_open_the_channel_then_the_eyes_pick(self):
        t = self.tools()
        url = "https://www.youtube.com/@ThinkSchool/videos"
        with mock.patch.object(type(t), "_youtube_page", return_value=url), \
                mock.patch.object(browser, "wait_youtube_page") as wait, \
                mock.patch.object(browser, "pick_on_page", return_value=None) as pick, \
                mock.patch.object(eyes, "get", return_value=object()):
            plan = t._pick_video(2, query="thinkschool")
            self.assertEqual(plan.label, "▶  second video  ·  thinkschool")
            plan.prefetch()
            self.assertIsNone(plan.run())
        t._browse.assert_called_once_with(url)
        wait.assert_called_once()
        pick.assert_called_once_with(2)

    def test_without_eyes_it_opens_and_says_so(self):
        t = self.tools()
        with mock.patch.object(type(t), "_youtube_page", return_value="u"), \
                mock.patch.object(browser, "pick_on_page") as pick, \
                mock.patch.object(eyes, "get", return_value=None):
            out = t._pick_video(2, query="thinkschool").run()
        t._browse.assert_called_once_with("u")
        self.assertIn("need my eyes", out)
        pick.assert_not_called()

    def test_youtube_open(self):
        t = self.tools()
        with mock.patch.object(type(t), "_youtube_page", return_value="c") as page:
            plan = t._youtube_open("think school")
            plan.prefetch()
            plan.run()
        page.assert_called_once_with("think school")
        t._browse.assert_called_once_with("c")

    def test_the_page_is_the_channel_or_the_search(self):
        from jarvis import tools
        with mock.patch.object(tools, "_youtube_channel", return_value=None):
            self.assertEqual(tools.Tools._youtube_page("cold coffee"),
                             "https://www.youtube.com/results?search_query=cold+coffee")
        with mock.patch.object(tools, "_youtube_channel", side_effect=OSError("offline")):
            self.assertIn("results?search_query=", tools.Tools._youtube_page("x y"))


class TabNamedTest(unittest.TestCase):
    """browser.tab_named on fake Brave tabs (21:57: two tabs have "Think School")."""

    def tab(self, name, selected=False):
        sel = SimpleNamespace(IsSelected=selected)
        return SimpleNamespace(ControlTypeName="TabItemControl", Name=name,
                               GetSelectionItemPattern=lambda: sel)

    def named(self, said, tabs):
        import uiautomation as auto
        with mock.patch.object(browser, "app_windows", return_value=["win"]), \
                mock.patch.object(auto, "WalkControl",
                                  return_value=[(t, 1) for t in tabs]):
            return browser.tab_named(said)

    def test_mostly_those_words_wins(self):
        tabs = [self.tab("SIDEMEN FIRST TO ESCAPE THE MANSION - YouTube", selected=True),
                self.tab("review video from Think School - YouTube - Memory usage - 90 MB"),
                self.tab("(3) Think School video - YouTube")]
        self.assertEqual(self.named("think school", tabs)["title"], "Think School video")
        self.assertEqual(self.named("thinkschool", tabs)["title"], "Think School video")
        self.assertEqual(self.named("sideman", tabs)["title"],
                         "SIDEMEN FIRST TO ESCAPE THE MANSION")
        self.assertIsNone(self.named("cooking", tabs))


def tool_use(name, args):
    return SimpleNamespace(type="tool_use", name=name, input=args)


class FakeClient:
    def __init__(self, blocks):
        self.blocks, self.calls, self.messages = blocks, [], self

    def create(self, **req):
        self.calls.append(req)
        usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0,
                                cache_creation_input_tokens=0)
        return SimpleNamespace(content=self.blocks, usage=usage, stop_reason="tool_use")


class ClaudeStepsTest(unittest.TestCase):
    def setUp(self):
        saved = sys.modules.get("anthropic")
        mod = types.ModuleType("anthropic")
        mod.BadRequestError = type("BadRequestError", (Exception,), {})
        sys.modules["anthropic"] = mod
        self.addCleanup(lambda: sys.modules.__setitem__("anthropic", saved) if saved
                        else sys.modules.pop("anthropic", None))

    def decide(self, blocks, text, ctx=CTX):
        c = FakeClient(blocks)
        b = cloud_brain.ClaudeBrain({"port": 0}, client=c)
        return b.decide(text, None, context=ctx), c

    def test_two_parts_become_steps_in_order(self):
        out, c = self.decide([tool_use("app_control", {"app": "youtube",
                                                       "action": "exit_full_screen"}),
                              tool_use("youtube_play", {"query": SIDEMEN})],
                             "exit full screen and play the second video on my YouTube")
        self.assertEqual(out, ("steps", {"steps": [
            {"tool": "app_control", "args": {"app": "youtube", "action": "exit_full_screen"}},
            {"tool": "pick_video", "args": {"n": 2}}]}))
        self.assertIn("call one tool for each", c.calls[0]["messages"][0]["content"])

    def test_one_part_stays_one_action(self):
        out, _ = self.decide([tool_use("media", {"action": "pause", "app": "youtube"}),
                              tool_use("media", {"action": "pause", "app": "youtube"})],
                             "pause the video")
        self.assertEqual(out, ("media", {"action": "pause", "app": "youtube"}))

    def test_a_question_comes_last(self):
        # Changed 2026-11-18 (the owner's 21:20 default: "the ones before it run first,
        # then it asks"): the question used to replace the actions; now they run, then it
        # asks.
        out, _ = self.decide([tool_use("ask", {"question": "Which video?"}),
                              tool_use("app_control", {"app": "youtube",
                                                       "action": "exit_full_screen"})],
                             "exit full screen and play a video")
        self.assertEqual(out, ("steps", {"steps": [
            {"tool": "app_control", "args": {"app": "youtube", "action": "exit_full_screen"}},
            {"tool": "ask", "args": {"question": "Which video?"}}]}))


def make_app(plans):
    from jarvis import app as app_mod
    a = app_mod.Jarvis.__new__(app_mod.Jarvis)
    a.overlay = mock.Mock()
    a.memory = mock.Mock()
    a.tools = mock.Mock()
    a.tools.plan.side_effect = lambda name, args: plans[name]
    a.dry_run = False
    a._cancel = threading.Event()
    a._duck = None
    a._pending = None
    a.follow_up = None
    a.SLOW_S = 5.0
    return a


class RunStepsTest(unittest.TestCase):
    STEPS = [{"tool": "app_control", "args": {"action": "exit_full_screen"}},
             {"tool": "video", "args": {"query": SIDEMEN}}]

    def test_both_run_in_order_with_the_box_up_till_the_end(self):
        ran = []
        a = make_app({"app_control": Plan("Exit full screen", lambda: ran.append(1)),
                      "video": Plan("▶  SIDEMEN", lambda: ran.append(2))})
        entry = {}
        a._run_steps("exit full screen and play the second video", self.STEPS, 0, None, entry)
        self.assertEqual(ran, [1, 2])
        self.assertEqual(entry["outcome"], "done")
        names = [c[0] for c in a.overlay.method_calls]
        self.assertEqual(names, ["final", "hide"])               # one box, hidden at the end
        self.assertEqual(a.overlay.method_calls[0][1][1], "Exit full screen  ·  then  ▶  SIDEMEN")

    def test_a_question_in_the_second_step_after_the_first_ran(self):
        ran = []
        a = make_app({"app_control": Plan("Exit full screen", lambda: ran.append(1)),
                      "video": Plan("▶  Video", lambda: Question("Which one: A, or B?"))})
        with mock.patch.object(type(a), "_ask_back") as ask:
            a._run_steps("exit full screen and play a video", self.STEPS, 0, None, {})
        self.assertEqual(ran, [1])
        self.assertEqual(ask.call_args.args[1], "Which one: A, or B?")

    def test_messages_are_shown_at_the_end(self):
        from jarvis import app as app_mod
        a = make_app({"app_control": Plan("Exit full screen", lambda: "It isn't full screen."),
                      "video": Plan("▶  SIDEMEN", lambda: None)})
        entry = {}
        with mock.patch.object(app_mod.time, "sleep"):
            a._run_steps("x", self.STEPS, 0, None, entry)
        self.assertEqual(entry["outcome"], "done: It isn't full screen.")
        self.assertEqual(a.overlay.method_calls[-2][0], "message")


class NetflixFullScreenTest(unittest.TestCase):
    def tools(self):
        from jarvis import tools
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {}}
        return t

    def test_only_after_it_started(self):
        t = self.tools()
        with mock.patch.object(browser, "netflix_full_screen", return_value=None) as full:
            self.assertIsNone(t._then_full_screen(lambda: None)())
            full.assert_called_once()
            self.assertEqual(t._then_full_screen(lambda: "Netflix didn't start.")(),
                             "Netflix didn't start.")
            self.assertIsInstance(t._then_full_screen(lambda: Question("Which show?"))(),
                                  Question)
            full.assert_called_once()                            # not after those
        t.cfg = {"general": {"video_full_screen": False}}
        with mock.patch.object(browser, "netflix_full_screen") as full:
            t._then_full_screen(lambda: None)()
            full.assert_not_called()

    def run_full(self, note=None, goes_full=True, eyes_worked=False, fails=False):
        """The real browser.netflix_full_screen with Brave, keys, clock and eyes faked."""
        import ctypes

        from jarvis import control

        class Clock:
            t = 0.0

            def monotonic(self):
                return self.t

            def sleep(self, s):
                self.t += s
        fb = mock.Mock(return_value=(eyes_worked, eyes.Result(ok=eyes_worked)))
        ac = mock.Mock(side_effect=RuntimeError("no Brave")) if fails else \
            mock.Mock(return_value=note)
        with mock.patch.object(control, "app_control", ac), \
                mock.patch.object(control, "_is_full", return_value=goes_full), \
                mock.patch.object(browser, "time", Clock()), \
                mock.patch.object(eyes, "fallback", fb), \
                mock.patch.object(ctypes.windll.user32, "GetForegroundWindow", return_value=7):
            out = REAL_NETFLIX_FULL_SCREEN()
        return out, ac, fb

    def test_f_key_then_checked(self):
        out, ac, fb = self.run_full()
        self.assertIsNone(out)
        ac.assert_called_once_with("netflix", "full_screen")   # checks first, then "f"
        fb.assert_not_called()

    def test_already_full_screen_is_left_alone(self):
        out, _, fb = self.run_full(note="It's already full screen.")
        self.assertIsNone(out)
        fb.assert_not_called()

    def test_key_didnt_do_it_then_the_eyes(self):
        out, _, fb = self.run_full(goes_full=False, eyes_worked=True)
        self.assertIsNone(out)
        self.assertEqual(fb.call_args.args[:2], (browser.NETFLIX_FULL_JOB, 7))
        self.assertEqual(fb.call_args.kwargs["page_ok"], browser.netflix_page_ok)
        out, _, _ = self.run_full(goes_full=False, eyes_worked=False)
        self.assertIn("couldn't make it full screen", out)

    def test_brave_not_there(self):
        out, _, fb = self.run_full(fails=True)
        self.assertIn("couldn't make it full screen", out)
        fb.assert_not_called()


if __name__ == "__main__":
    unittest.main()
