"""Which site a tab, window or media session is (design note: "Open Prime Video"
switched to a YouTube video with "Prime Video" in its title), "pause Netflix" decided
locally when Windows' media list lags (20:30 / 20:43), and "open X in a new tab" (20:49:
the screen agent took ~30 s). Fakes only: no real windows, tabs, keys, sound or media."""
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import browser, control, fastlane, habits, media, sites, tools
from jarvis.fastlane import Item, State
from jarvis.media import Session


# ---- jarvis.sites -------------------------------------------------------------------------

class TitleShapeTest(unittest.TestCase):
    def test_the_end_wins(self):
        cases = {
            # 20:49: the YouTube video he was sent to had "Prime Video" inside its title.
            "Invincible Season 5 | Prime Video - YouTube - Part of group Yt - Memory usage - "
            "585 MB": "youtube",
            "Top 10 Netflix shows - YouTube": "youtube",
            "Netflix - YouTube": "youtube",
            "(2) SIDEMEN MAFIA IS BACK - YouTube": "youtube",
            "YouTube - Part of group Yt": "youtube",
        }
        for title, want in cases.items():
            self.assertEqual(sites.of_title(title), want, title)

    def test_each_sites_own_shape(self):
        cases = {
            "Netflix": "netflix", "Netflix - Memory usage - 300 MB": "netflix",
            "Netflix - Brave": "netflix",
            "Watch Stranger Things | Netflix Official Site": "netflix",
            "Prime Video: The Boys: Season 1 - Audio playing - Memory usage - 1.2 GB": "prime",
            "Prime Video: Watch movies, TV, live sports": "prime",
            "Watch The Boys - Season 1 | Prime Video": "prime",
            "Panchayat S3 E1 - Watch on JioHotstar - Brave": "hotstar",
            "Panchayat - JioHotstar": "hotstar", "JioHotstar": "hotstar",
            "(3) WhatsApp": "whatsapp", "Inbox (12) - me@example.com - Gmail": "gmail",
            "Home / X": "x", "Mail - Someone - Outlook": "outlook",
            "query here - Google Search": "google", "Inbox \u2022 Direct": "instagram_dm",
            "Amazon.in : wide angle lens - Brave": "amazon",
        }
        for title, want in cases.items():
            self.assertEqual(sites.of_title(title), want, title)

    def test_a_title_that_only_mentions_a_site_is_nothing(self):
        for title in ("Netflix stock falls - Reuters", "why prime video is great",
                      "my netflix list", "", None, "Brave"):
            self.assertIsNone(sites.of_title(title), title)

    def test_among_never_gives_the_next_best(self):
        self.assertIsNone(sites.of_title("(3) WhatsApp", among=sites.VIDEO))
        self.assertIsNone(sites.of_title("Amazon.in : lens", among=sites.VIDEO))
        self.assertEqual(sites.of_title("Netflix", among=sites.VIDEO), "netflix")

    def test_brave_additions_and_the_sound_mark(self):
        name = "Prime Video: The Boys - Part of group TV - Audio playing - Memory usage - 1 GB"
        self.assertEqual(sites.clean(name), "Prime Video: The Boys")
        self.assertTrue(sites.audible(name))
        self.assertFalse(sites.audible("Netflix - Memory usage - 300 MB"))
        self.assertEqual(sites.clean("(4) Think School video - YouTube - Brave"),
                         "Think School video - YouTube")

    def test_addresses(self):
        cases = {
            "https://www.primevideo.com/detail/0ABC": "prime",
            "amazon.in/gp/video/detail/B0X": "prime", "amazon.in/s?k=lens": "amazon",
            "netflix.com/watch/81234567?trackId=1": "netflix",
            "https://www.netflix.com/browse": "netflix",
            "www.youtube.com/watch?v=x": "youtube", "youtu.be/abc": "youtube",
            "jiohotstar.com/in/shows/x/1/watch": "hotstar", "www.hotstar.com/in": "hotstar",
            "https://web.whatsapp.com/send?phone=91": "whatsapp",
            "https://www.google.com/maps/search/x": "maps", "https://www.google.com": "google",
            "https://www.instagram.com/direct/inbox/": "instagram_dm",
            "https://www.instagram.com": "instagram",
            "https://docs.google.com/spreadsheets/d/1": "sheets",
            "https://outlook.office.com/mail/": "outlook", "https://x.com": "x",
        }
        for url, want in cases.items():
            self.assertEqual(sites.of_url(url), want, url)
        for url in ("https://netflix.com.evil.com/x", "", None, "notnetflix.com/watch"):
            self.assertIsNone(sites.of_url(url), url)

    def test_sessions_only_by_strict_shapes(self):
        self.assertEqual(sites.of_session("Netflix", ""), "netflix")
        self.assertEqual(sites.of_session("Prime Video: The Boys: Episode 3", ""), "prime")
        self.assertEqual(sites.of_session("JioHotstar", ""), "hotstar")
        # YouTube's sessions carry the channel: a trailer by "Prime Video" is YouTube.
        self.assertIsNone(sites.of_session("Invincible Season 5 | Prime Video", "Prime Video"))
        self.assertIsNone(sites.of_session("Squid Game | Netflix", "Netflix"))
        self.assertIsNone(sites.of_session("Some clip", ""))
        self.assertIsNone(sites.of_session("WhatsApp", ""))          # not a player

    def test_whole_name(self):
        self.assertEqual(sites.whole_name("Prime Video"), "prime")
        self.assertEqual(sites.whole_name("WhatsApp"), "whatsapp")
        self.assertIsNone(sites.whole_name("The Boys | Prime Video"))


class ControlAndMediaTest(unittest.TestCase):
    def test_control_knows_only_its_players(self):
        self.assertEqual(control.site_of_title("Invincible | Prime Video - YouTube - Brave"),
                         "youtube")
        self.assertEqual(control.site_of_title("Prime Video: The Boys - Brave"), "prime")
        self.assertIsNone(control.site_of_title("(3) WhatsApp - Brave"))
        self.assertIsNone(control.site_of_title("Top 10 Netflix shows on Reddit"))

    def test_session_site_and_matches(self):
        trailer = Session("Brave", "Playing", "Squid Game | Official Trailer | Netflix",
                          "Netflix")
        self.assertIsNone(trailer.site)
        self.assertFalse(trailer.matches("netflix"))
        self.assertTrue(trailer.matches("youtube"))
        nf = Session("Brave", "Paused", "Netflix")
        self.assertEqual(nf.site, "netflix")
        self.assertTrue(nf.matches("netflix"))
        pv = Session("Brave", "Playing", "Prime Video: The Boys")
        self.assertEqual(pv.site, "prime video")
        self.assertTrue(pv.matches("prime") and pv.matches("amazon prime"))
        self.assertFalse(Session("Spotify.exe", "Playing", "Netflix", "x").matches("netflix"))

    def test_netflix_session_is_not_taken_for_a_youtube_window(self):
        titles = ["Top 10 Netflix shows - YouTube - Brave"]
        self.assertEqual(fastlane.session_site(Session("Brave", "Playing", "Netflix"), titles),
                         "netflix")
        self.assertEqual(fastlane.session_site(
            Session("Brave", "Playing", "Top 10 Netflix shows", "Some channel"), titles),
            "youtube")


# ---- Brave's tabs ----------------------------------------------------------------------------

class Node:
    def __init__(self, cls, kind="PaneControl", kids=(), name=""):
        self.ClassName, self.ControlTypeName, self.Name = cls, kind, name
        self.kids = list(kids)
        self.calls = 0

    def GetChildren(self):
        self.calls += 1
        return list(self.kids)


class FakeTab:
    def __init__(self, name):
        self.Name = name
        self.ControlTypeName = "TabItemControl"
        self.selected = 0

    def GetSelectionItemPattern(self):
        tab = self
        return SimpleNamespace(Select=lambda: setattr(tab, "selected", tab.selected + 1),
                               IsSelected=False)


def brave_window(names, title="", hwnd=4321):
    tabs = [FakeTab(n) for n in names]
    container = Node("BraveTabContainer", "TabControl", tabs)
    tree = Node("BraveBrowserRootView", kids=[Node("NonClientView", kids=[
        Node("BraveBrowserFrameViewWin", kids=[Node("BraveBrowserView", kids=[
            Node("TopContainerView", kids=[Node("BraveToolbarView")]),
            Node("TabControl", "TabControl"),
            Node("BraveHorizontalTabStripRegionView", kids=[
                Node("BraveTabStrip", kids=[container])])])])])])
    win = Node("Chrome_WidgetWin_1", "WindowControl", [tree], name=title + " - Brave")
    win.NativeWindowHandle = hwnd
    return win, container, tabs


class TabReaderTest(unittest.TestCase):
    def setUp(self):
        browser._TAB_STRIPS.clear()
        self.addCleanup(browser._TAB_STRIPS.clear)

    def test_found_through_the_tab_strip_then_remembered(self):
        win, container, tabs = brave_window(["Netflix", "Gmail"])
        with mock.patch("uiautomation.WalkControl") as walk:
            self.assertEqual(browser._tab_items(win), tabs)
            before = win.calls
            self.assertEqual(browser._tab_items(win), tabs)
        walk.assert_not_called()
        self.assertEqual(win.calls, before)              # only the container read again
        self.assertEqual(container.calls, 2)

    def test_remembered_per_thread(self):
        win, _, tabs = brave_window(["Netflix"])
        browser._tab_items(win)
        got = []
        t = threading.Thread(target=lambda: got.append(browser._tab_items(win)))
        t.start()
        t.join()
        self.assertEqual(got, [tabs])
        self.assertEqual(len(browser._TAB_STRIPS), 2)

    def test_other_layouts_walk_the_window(self):
        tab = FakeTab("Netflix")
        win = SimpleNamespace(Name="x - Brave", NativeWindowHandle=7)   # no GetChildren
        with mock.patch("uiautomation.WalkControl", return_value=[(tab, 3)]) as walk:
            self.assertEqual(browser._tab_items(win), [tab])
        walk.assert_called_once()
        self.assertEqual(browser._TAB_STRIPS, {})

    def test_brave_tabs(self):
        win, _, _ = brave_window(["Invincible | Prime Video - YouTube - Memory usage - 1 MB",
                                  "Prime Video: The Boys - Audio playing - Memory usage - 9 MB",
                                  "(2) WhatsApp"], title="Prime Video: The Boys")
        got = browser.brave_tabs([win])
        self.assertEqual([(t["site"], t["audible"], t["showing"]) for t in got],
                         [("youtube", False, False), ("prime", True, True),
                          ("whatsapp", False, False)])
        self.assertEqual(got[1]["title"], "Prime Video: The Boys")

    def test_find_tab_by_site_never_a_video_that_names_it(self):
        win, _, tabs = brave_window(["Invincible Season 5 | Prime Video - YouTube",
                                     "Prime Video: Watch movies, TV - Memory usage - 9 MB"],
                                    title="Invincible Season 5 | Prime Video - YouTube")
        with mock.patch.object(browser, "app_windows", return_value=[win]):
            self.assertEqual(browser.find_tab("Prime Video", site="prime"), (win, tabs[1]))
            self.assertIsNone(browser.find_tab("Netflix", site="netflix"))
            # A page title (a video): the old way, by its words.
            self.assertEqual(browser.find_tab("Invincible Season 5"), (win, tabs[0]))

    def test_find_tab_by_site_then_its_title(self):
        win, _, tabs = brave_window(["Prime Video: Watch movies", "Prime Video: The Boys",
                                     "Prime Video: The Boys trailer - YouTube"],
                                    title="Prime Video: Watch movies")
        with mock.patch.object(browser, "app_windows", return_value=[win]):
            self.assertEqual(browser.find_tab("Prime Video: The Boys", site="prime"),
                             (win, tabs[1]))
            self.assertEqual(browser.find_tab("Panchayat", site="prime"), (win, tabs[0]))

    def test_find_tab_prefers_the_one_showing(self):
        a, _, ta = brave_window(["Netflix", "Gmail"], title="Gmail", hwnd=1)
        b, _, tb = brave_window(["Netflix"], title="Netflix", hwnd=2)
        with mock.patch.object(browser, "app_windows", return_value=[a, b]):
            self.assertEqual(browser.find_tab("", site="netflix"), (b, tb[0]))


class OpenPageTest(unittest.TestCase):
    def run_open(self, url, title=None, hit=None):
        with mock.patch.object(browser, "find_tab", return_value=hit) as find, \
                mock.patch.object(browser, "_bring_up", return_value=True), \
                mock.patch.object(browser, "_play_if_paused"), \
                mock.patch.object(browser.os, "startfile") as start, \
                mock.patch.object(browser.subprocess, "Popen") as popen, \
                mock.patch.object(browser, "front_brave", return_value=True):
            how = browser.open_page("", url, title)
        return how, find, start, popen

    def test_a_site_name_reuses_that_sites_own_tab(self):
        how, find, start, _ = self.run_open("https://www.primevideo.com", "Prime Video")
        find.assert_called_once_with("Prime Video", site="prime")
        self.assertEqual(how, "opened")
        start.assert_called_once_with("https://www.primevideo.com")
        tab = FakeTab("Prime Video: Watch")
        how, *_ = self.run_open("https://www.primevideo.com", "Prime Video", hit=("w", tab))
        self.assertEqual((how, tab.selected), ("switched", 1))

    def test_a_page_title_matches_by_its_words(self):
        _, find, _, _ = self.run_open("https://www.youtube.com/watch?v=abc", "Some video")
        find.assert_called_once_with("Some video", site=None)

    def test_no_title_is_always_a_new_tab(self):
        how, find, start, _ = self.run_open("https://www.netflix.com/browse")
        find.assert_not_called()
        self.assertEqual(how, "opened")
        start.assert_called_once()


class PauseTabTest(unittest.TestCase):
    """browser.pause_site_tab: its own key on its tab, never on a silent one, checked."""

    def run_pause(self, tabs, site="netflix", sound=(0.0,), names_after=None, title=None):
        pressed = []
        sounds = list(sound)
        clock = SimpleNamespace(t=0.0)

        def sleep(s):
            clock.t += s
            if names_after is not None:
                for t in tabs:
                    t["tab"].Name = names_after
        win = tabs[0]["win"] if tabs else None
        with mock.patch.object(browser, "_bring_up", return_value=True), \
                mock.patch.object(control, "_title",
                                  return_value=title or "Netflix - Brave"), \
                mock.patch.object(browser, "_press_page_key",
                                  side_effect=lambda w, vk: pressed.append(vk) or True), \
                mock.patch.object(browser, "_brave_sound",
                                  side_effect=lambda s: sounds.pop(0) if len(sounds) > 1
                                  else sounds[0]):
            out = browser.pause_site_tab(site, tabs, sleep=sleep, clock=lambda: clock.t)
        return out, pressed, win

    def tab(self, name, site, audible, showing=True):
        win = SimpleNamespace(NativeWindowHandle=5, Name="Netflix - Brave")
        return {"win": win, "tab": FakeTab(name), "name": name, "title": name,
                "site": site, "audible": audible, "showing": showing}

    def test_silent_tab_gets_no_key(self):
        out, pressed, _ = self.run_pause([self.tab("Netflix", "netflix", False)])
        self.assertEqual((out, pressed), ("Netflix isn't playing.", []))

    def test_pauses_and_checks_by_the_quiet(self):
        out, pressed, _ = self.run_pause([self.tab("Netflix - Audio playing", "netflix",
                                                   True)], sound=(0.0,))
        self.assertIsNone(out)
        self.assertEqual(pressed, [0x20])

    def test_background_tab_shown_first_and_checked_by_its_mark(self):
        t = self.tab("Netflix - Audio playing", "netflix", True, showing=False)
        other = self.tab("Song - YouTube - Audio playing", "youtube", True, showing=True)
        out, pressed, _ = self.run_pause([t, other], sound=(0.2,), names_after="Netflix")
        self.assertIsNone(out)
        self.assertEqual(t["tab"].selected, 1)
        self.assertEqual(pressed, [0x20])

    def test_still_sounding_says_so(self):
        out, pressed, _ = self.run_pause([self.tab("Netflix - Audio playing", "netflix",
                                                   True)], sound=(0.3,))
        self.assertIn("still seems to play", out)
        self.assertEqual(pressed, [0x20])

    def test_the_tab_changed_no_key(self):
        out, pressed, _ = self.run_pause([self.tab("Netflix - Audio playing", "netflix",
                                                   True)], title="WhatsApp - Brave")
        self.assertEqual(pressed, [])
        self.assertIn("tab changed", out)

    def test_youtube_uses_k(self):
        t = self.tab("Song - YouTube - Audio playing", "youtube", True)
        out, pressed, _ = self.run_pause([t], site="youtube", title="Song - YouTube - Brave")
        self.assertEqual((out, pressed), (None, [0x4B]))

    def test_unknown_site(self):
        self.assertIn("can't pause", browser.pause_site_tab("whatsapp", []))


# ---- the fast lane ----------------------------------------------------------------------

def item(app, status, title, site, artist=""):
    return Item(app, status, title, site, Session(app, status, title, artist))


def tab(site, audible=True, name=None):
    return {"site": site, "audible": audible, "name": name or site, "showing": True}


def state(*items, tabs=None, titles=(), sound=None, exe="explorer.exe"):
    calls = []

    def reader():
        calls.append(1)
        return tabs or []
    s = State(tuple(items), exe, "", "", False, True, 1.0,
              tab_reader=reader if tabs is not None else None, brave_titles=tuple(titles),
              sound_reader=(lambda: sound) if sound is not None else None)
    s.calls = calls
    return s


YT_ON = item("Brave", "Playing", "SIDEMEN", "youtube", "Sidemen")
NF_PAUSED = item("Brave", "Paused", "Netflix", "netflix")
SP_ON = item("Spotify.exe", "Playing", "You", "spotify", "Don Toliver")


class FastLaneTabsTest(unittest.TestCase):
    def d(self, text, s, alt=None):
        return fastlane.decide(text, alt, s)

    def test_pause_netflix_none_listed_but_its_tab_sounds(self):
        # 20:43: Netflix played, Windows listed no Netflix: Claude decided (1.4 s).
        s = state(tabs=[tab("netflix")])
        self.assertEqual(self.d("pause Netflix", s),
                         ("fast_media", {"app": "netflix", "action": "pause"}))
        self.assertIn("tabs_ms", fastlane.LAST)
        # Windows says Paused while it plays (20:30): the tab decides too.
        self.assertEqual(self.d("pause netflix", state(NF_PAUSED, tabs=[tab("netflix")])),
                         ("fast_media", {"app": "netflix", "action": "pause"}))
        # Another video plays and Netflix's tab is silent: Claude decides, as before.
        self.assertIsNone(self.d("pause netflix", state(YT_ON, tabs=[
            tab("netflix", False), tab("youtube")])))
        self.assertEqual(self.d("pause prime video", state(SP_ON, tabs=[tab("prime")])),
                         ("fast_media", {"app": "prime", "action": "pause"}))

    def test_tabs_read_only_when_needed(self):
        s = state(item("Brave", "Playing", "Netflix", "netflix"), tabs=[tab("netflix")])
        self.assertEqual(self.d("pause netflix", s), ("media", {"action": "pause"}))
        self.assertEqual(s.calls, [])
        s = state(SP_ON, tabs=[])
        self.d("next song", s)
        self.assertEqual(s.calls, [])
        s = state(tabs=[tab("netflix")])
        self.d("pause netflix", s)
        self.d("pause netflix", s)
        self.assertEqual(s.calls, [1])                    # read once per command

    def test_play_netflix(self):
        # It plays (its tab sounds) though Windows says Paused: "already playing", never
        # the play flow's toggle.
        self.assertEqual(self.d("play netflix", state(NF_PAUSED, tabs=[tab("netflix")])),
                         ("fast_media", {"app": "netflix", "action": "play"}))
        # Nothing of Netflix listed, silent: its own open / resume flow, no model.
        self.assertEqual(self.d("play netflix", state(SP_ON, tabs=[])),
                         ("media", {"action": "play", "app": "netflix"}))
        # A paused Netflix listed, silent tab: the session way, as before.
        self.assertEqual(self.d("play netflix", state(NF_PAUSED, tabs=[tab("netflix", False)])),
                         ("media", {"action": "play"}))
        # Prime with nothing listed: left to its own flow / Claude.
        self.assertIsNone(self.d("play prime video", state(tabs=[])))

    def test_plain_pause_with_nothing_listed(self):
        self.assertEqual(self.d("pause", state(tabs=[tab("netflix"), tab("whatsapp")])),
                         ("fast_media", {"app": "netflix", "action": "pause"}))
        self.assertIsNone(self.d("pause", state(tabs=[tab("netflix"), tab("youtube")])))
        self.assertIsNone(self.d("pause the music", state(tabs=[tab("netflix")])))
        self.assertIsNone(self.d("pause", state(tabs=[])))

    def test_tabs_unreadable_window_and_sound(self):
        def broken():
            raise RuntimeError("UIA busy")
        s = State((), "explorer.exe", "", "", False, True, 1.0, tab_reader=broken,
                  brave_titles=("Netflix - Brave",), sound_reader=lambda: 0.2)
        self.assertEqual(s.sounding(), {"netflix"})
        s = State((), "explorer.exe", "", "", False, True, 1.0, tab_reader=broken,
                  brave_titles=("Netflix - Brave",), sound_reader=lambda: 0.0)
        self.assertEqual(s.sounding(), set())
        s = State((YT_ON,), "explorer.exe", "", "", False, True, 1.0, tab_reader=broken,
                  brave_titles=("Netflix - Brave",), sound_reader=lambda: 0.2)
        self.assertEqual(s.sounding(), set())             # Brave's sound may be YouTube's
        s = State((), "explorer.exe", "", "", False, True, 1.0, tab_reader=broken,
                  brave_titles=("Netflix - Brave", "x - YouTube - Brave"),
                  sound_reader=lambda: 0.2)
        self.assertEqual(s.sounding(), set())             # two sites shown: can't tell

    def test_snapshot_reads_no_tabs_by_itself(self):
        fastlane.enable({})
        self.addCleanup(fastlane.disable)
        fake = mock.Mock()
        fake.sessions.return_value = []
        user32 = mock.Mock()
        user32.GetForegroundWindow.return_value = 3
        with mock.patch.object(media, "shared", return_value=fake), \
                mock.patch.object(control, "user32", user32), \
                mock.patch.object(control, "_exe", return_value="explorer.exe"), \
                mock.patch.object(control, "_title", return_value="Desktop"), \
                mock.patch.object(fastlane, "_top_windows",
                                  return_value=[(9, "brave.exe", "Netflix - Brave")]), \
                mock.patch.object(fastlane, "_read_tabs", return_value=[tab("netflix")]) as rt:
            s = fastlane.snapshot()
            rt.assert_not_called()
            self.assertEqual(s.sounding(), {"netflix"})
        rt.assert_called_once_with([9])
        self.assertEqual(s.brave_titles, ("Netflix - Brave",))

    def test_habits_count_a_sounding_tab(self):
        hit = habits.Hit("media", {"action": "pause", "app": "netflix"}, "phrase", "x", 3)
        self.assertTrue(habits._context_ok(hit, state(tabs=[tab("netflix")])))
        self.assertFalse(habits._context_ok(hit, state(tabs=[tab("netflix", False)])))
        self.assertFalse(habits._context_ok(hit, state(SP_ON)))


class FastMediaPlanTest(unittest.TestCase):
    def setUp(self):
        fastlane.enable({})
        self.addCleanup(fastlane.disable)

    def run_plan(self, args, sessions=(), tabs=()):
        ms = mock.Mock()
        ms.sessions.return_value = list(sessions)
        with mock.patch.object(media, "shared", return_value=ms), \
                mock.patch.object(fastlane, "_top_windows", return_value=[]), \
                mock.patch.object(browser, "brave_tabs", return_value=list(tabs)), \
                mock.patch.object(browser, "pause_site_tab", return_value=None) as pst, \
                mock.patch.object(browser, "play_session") as ps:
            out = fastlane.plan("fast_media", args).run()
        return out, pst, ps, ms

    def test_pause_by_its_tab_when_none_is_listed(self):
        out, pst, _, ms = self.run_plan({"app": "netflix", "action": "pause"},
                                        sessions=[Session("Brave", "Paused", "Netflix")])
        self.assertIsNone(out)
        pst.assert_called_once_with("netflix")
        ms.pause.assert_not_called()

    def test_play_while_its_tab_sounds_is_already_playing(self):
        out, _, ps, _ = self.run_plan({"app": "netflix", "action": "play"},
                                      sessions=[Session("Brave", "Paused", "Netflix")],
                                      tabs=[tab("netflix")])
        self.assertEqual(out, "Netflix is already playing.")
        ps.assert_not_called()


# ---- "open X in a new tab" ----------------------------------------------------------------

class NewTabTest(unittest.TestCase):
    def setUp(self):
        fastlane.enable({})
        self.addCleanup(fastlane.disable)

    def test_the_words(self):
        cases = {
            "Open Prime Video on a new tab.": "prime video",
            "Hey Jarvis, open YouTube in another tab please": "youtube",
            "open a new tab with Gmail": "gmail", "new tab with whatsapp": "whatsapp",
            "Prime Video naye tab mein kholo": "prime video",
            "open the netflix website in a new tab": "netflix",
            "open twitter on a new tab": "twitter", "open my email in a new tab": "email",
            "open instagram messages in a new tab": "instagram messages",
        }
        for text, want in cases.items():
            self.assertEqual(fastlane.new_tab(text), want, text)
        for text in ("open the prime video trailer in a new tab", "open a new tab",
                     "open netflix in a new tab and play dark", "open prime video",
                     "he said open netflix in a new tab", "close this tab"):
            self.assertIsNone(fastlane.new_tab(text), text)

    def test_decided_with_no_state_and_both_hearings(self):
        self.assertEqual(fastlane.decide("Open Prime Video on a new tab.", None, None),
                         ("new_tab", {"site": "prime video"}))
        self.assertEqual(fastlane.LAST["lane"], "new_tab")
        self.assertEqual(fastlane.decide("open prime video in a new tab",
                                         "Open prime video on new tab."),
                         ("new_tab", {"site": "prime video"}))
        self.assertIsNone(fastlane.decide("open prime video in a new tab",
                                          "open netflix in a new tab"))
        self.assertIsNone(fastlane.decide("open prime video in a new tab",
                                          "how was the party last night"))

    def test_plan_opens_its_address_in_a_new_tab(self):
        t = SimpleNamespace(cfg={"general": {"browser": r"C:\Brave\brave.exe",
                                             "outlook_account": "personal"}})
        fastlane.enable({}, tools=t)
        with mock.patch.object(browser, "open_page", return_value="opened") as op:
            p = fastlane.plan("new_tab", {"site": "prime video"})
            self.assertEqual(p.label, "Opening Prime Video  ·  new tab")
            self.assertIsNone(p.run())
            op.assert_called_once_with(r"C:\Brave\brave.exe", "https://www.primevideo.com")
            fastlane.plan("new_tab", {"site": "outlook"}).run()
        self.assertEqual(op.call_args.args[1], "https://outlook.live.com/mail/0/")
        with self.assertRaises(tools.ToolError):
            fastlane.plan("new_tab", {"site": "nothing here"})

    def test_open_app_with_new_tab_in_the_name(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {"browser": ""}}
        t._apps = []
        with mock.patch.object(tools.Tools, "_browse_how") as browse:
            p = t.plan("open_app", {"name": "Prime Video in a new tab"})
            p.run()
            browse.assert_called_once_with("https://www.primevideo.com")
            browse.reset_mock()
            t.plan("open_app", {"name": "Prime Video"}).run()
            browse.assert_called_once_with("https://www.primevideo.com", "Prime Video")

    def test_has_a_card(self):
        self.assertTrue(any(c["action"] == "new_tab" for c in fastlane.COMMANDS))


# ---- tools._media's pause ---------------------------------------------------------------

class MediaPauseTest(unittest.TestCase):
    def run_media(self, sessions, app, sounding):
        fake = mock.Mock()
        fake.sessions.return_value = list(sessions)
        fake.pause.return_value = 1
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {"browser": ""}}
        with mock.patch.object(media, "shared", return_value=fake), \
                mock.patch.object(browser, "site_sounding", return_value=sounding) as ss, \
                mock.patch.object(browser, "pause_site_tab", return_value=None) as pst, \
                mock.patch.object(control, "player_playing", return_value=False):
            plan = t.plan("media", {"action": "pause", "app": app})
            out = plan.run()
        return plan, out, fake, ss, pst

    def test_netflix_by_its_tab_never_the_listed_youtube(self):
        yt = Session("Brave", "Playing", "The Hunger Games Recap", "Recap Channel")
        plan, out, fake, ss, pst = self.run_media([yt], "netflix", sounding=True)
        self.assertEqual(plan.label, "Pause  ·  Netflix")
        pst.assert_called_once_with("netflix")
        fake.pause.assert_not_called()
        ss.assert_called_once_with("netflix")

    def test_silent_tab_keeps_the_old_fallback(self):
        yt = Session("Brave", "Playing", "The Hunger Games Recap", "Recap Channel")
        _, _, fake, _, pst = self.run_media([yt], "prime video", sounding=False)
        pst.assert_not_called()
        fake.pause.assert_called_once_with([yt])


if __name__ == "__main__":
    unittest.main()
