"""One tab per site (design note: "when I ask it to play a certain song on YouTube,
it just opens new tabs every time ... sometimes Netflix is open, it opens a new tab for
some new search"). browser.open_page(reuse=True): YouTube's tab Jarvis used last (within
YOUTUBE_REUSE_S), Netflix / Prime Video / JioHotstar's one tab, navigated in place.

Fakes only: Brave's windows and tabs, the keyboard, focus and address bar. Nothing here
touches the owner's real Brave, windows, media or keys."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import browser, tools

HWND = 501


class Tab:
    _next = [100]

    def __init__(self, name):
        self.Name = name
        self.ControlTypeName = "TabItemControl"
        Tab._next[0] += 1
        self.rid = (42, Tab._next[0])
        self.selected = 0

    def GetRuntimeId(self):
        return list(self.rid)

    def GetSelectionItemPattern(self):
        tab = self
        return SimpleNamespace(Select=lambda: setattr(tab, "selected", tab.selected + 1),
                               IsSelected=False)


class Win:
    def __init__(self, names, showing="", hwnd=HWND):
        self.tabs = [Tab(n) for n in names]
        self.Name = (showing + " - Brave") if showing else "Brave"
        self.NativeWindowHandle = hwnd


class Keys:
    """The keyboard, focus and address bar of one fake Brave window."""

    def __init__(self, before="youtube.com/watch?v=old", focus_fails=0, extra="",
                 front=HWND, up=True):
        self.events: list = []
        self.address = before
        self.typing = False
        self.focus_fails = focus_fails
        self.extra = extra                    # inline autocompletion Chromium adds
        self._front = front
        self.up = up
        self.t = 0.0
        self.lag_reads = 0
        self.later = before

    def lagging(self, shown_first: str, reads: int = 3):
        """The address bar still shows the tab that was in front for a few reads."""
        self.later, self.address, self.lag_reads = self.address, shown_first, reads
        return self

    def front(self):
        return self._front

    def bring_up(self, win):
        self.events.append("up")
        return self.up

    def press(self, mods, key):
        self.events.append("+".join(mods + [key]))
        if mods == ["ctrl"] and key == "l":
            if self.focus_fails:
                self.focus_fails -= 1
            else:
                self.typing = True
                self.address = ""
        elif key == "enter":
            self.typing = False

    def vk(self, code):
        self.events.append({0x2E: "delete", 0x1B: "esc"}[code])
        if code == 0x2E and self.typing and self.extra and self.address.endswith(self.extra):
            self.address = self.address[:-len(self.extra)]

    def type_text(self, text):
        self.events.append(f"type {text}")
        if self.typing:
            self.address += text + self.extra

    def focused(self):
        if self.typing:
            return {"name": "Address and search bar", "type": "EditControl", "hwnd": HWND}
        return {"name": "", "type": "DocumentControl", "hwnd": HWND}

    def url(self, win):
        return self.address

    def sleep(self, s):
        self.t += s
        if self.lag_reads and not self.typing:
            self.lag_reads -= 1
            if not self.lag_reads:
                self.address = self.later              # the switched tab's address shows

    def clock(self):
        return self.t


def entries(*wins):
    with mock.patch.object(browser, "_tab_items", side_effect=lambda w: w.tabs):
        return browser.brave_tabs(list(wins))


class Base(unittest.TestCase):
    def setUp(self):
        browser.forget_tabs()
        self.addCleanup(browser.forget_tabs)


# ---- which tab ----------------------------------------------------------------------------

class ReuseTargetTest(Base):
    def test_the_youtube_tab_jarvis_used_within_the_window(self):
        w = Win(["Gmail", "Lofi beats - YouTube", "Other song - YouTube"], "Gmail")
        browser.remember_tab("youtube", w, w.tabs[2], clock=lambda: 1000.0)
        hit, why = browser.reuse_target("youtube", entries(w), clock=lambda: 1000.0 + 600)
        self.assertIs(hit["tab"], w.tabs[2])
        self.assertIn("10 min ago", why)

    def test_too_long_ago_closed_or_another_site_means_a_new_tab(self):
        w = Win(["Lofi beats - YouTube", "Netflix"])
        browser.remember_tab("youtube", w, w.tabs[0], clock=lambda: 0.0)
        hit, why = browser.reuse_target("youtube", entries(w), clock=lambda: 31 * 60.0)
        self.assertIsNone(hit)
        self.assertIn("over 30", why)
        # a shorter window from his config
        hit, _ = browser.reuse_target("youtube", entries(w), clock=lambda: 6 * 60.0,
                                      within_s=5 * 60)
        self.assertIsNone(hit)
        # closed
        other = Win(["Lofi beats - YouTube"])
        hit, why = browser.reuse_target("youtube", entries(other), clock=lambda: 60.0)
        self.assertIsNone(hit)
        self.assertIn("closed", why)
        # the same tab now shows another site: never navigated away
        w.tabs[0].Name = "Inbox (3) - Gmail"
        hit, why = browser.reuse_target("youtube", entries(w), clock=lambda: 60.0)
        self.assertIsNone(hit)
        self.assertIn("shows", why)

    def test_an_idle_youtube_home_tab_is_used_when_jarvis_has_none(self):
        w = Win(["Some video - YouTube", "YouTube", "Netflix"])
        hit, why = browser.reuse_target("youtube", entries(w))
        self.assertIs(hit["tab"], w.tabs[1])
        self.assertIn("home", why)
        # a home tab making sound is someone's: not used; his other videos neither
        w = Win(["Some video - YouTube", "YouTube - Audio playing"])
        self.assertIsNone(browser.reuse_target("youtube", entries(w))[0])

    def test_reuse_off_with_a_zero_window(self):
        w = Win(["Lofi beats - YouTube"])
        browser.remember_tab("youtube", w, w.tabs[0], clock=lambda: 0.0)
        hit, why = browser.reuse_target("youtube", entries(w), clock=lambda: 1.0, within_s=0)
        self.assertIsNone(hit)
        self.assertIn("off", why)

    def test_netflix_has_one_tab_showing_then_sounding_then_newest(self):
        a = Win(["Netflix", "Gmail"], "Gmail", hwnd=1)
        b = Win(["Netflix"], "Netflix", hwnd=2)
        hit, _ = browser.reuse_target("netflix", entries(a, b))
        self.assertIs(hit["tab"], b.tabs[0])
        w = Win(["Netflix", "Stranger Things | Netflix - Audio playing", "Netflix", "Gmail"],
                "Gmail")
        self.assertIs(browser.reuse_target("netflix", entries(w))[0]["tab"], w.tabs[1])
        w = Win(["Netflix", "Gmail", "Netflix"], "Gmail")
        self.assertIs(browser.reuse_target("netflix", entries(w))[0]["tab"], w.tabs[2])
        self.assertIsNone(browser.reuse_target("netflix", entries(Win(["Gmail"])))[0])

    def test_no_time_limit_for_netflix_and_never_a_youtube_video_about_it(self):
        w = Win(["Top 10 Netflix shows - YouTube", "Prime Video: Reacher"], "x")
        self.assertIsNone(browser.reuse_target("netflix", entries(w))[0])
        self.assertIs(browser.reuse_target("prime", entries(w))[0]["tab"], w.tabs[1])

    def test_other_sites_are_never_reused(self):
        self.assertIsNone(browser.reuse_target("whatsapp", [])[0])


# ---- navigating a tab in place ------------------------------------------------------------

class NavigateTest(Base):
    URL = "https://www.youtube.com/watch?v=new123"

    def test_ctrl_l_typed_address_delete_then_enter(self):
        w = Win(["Old - YouTube"])
        k = Keys()
        self.assertTrue(browser.navigate_tab(w, w.tabs[0], self.URL, "youtube", keys=k))
        self.assertEqual(w.tabs[0].selected, 1)
        self.assertEqual(k.events, ["up", "ctrl+l", f"type {self.URL}", "delete", "enter"])

    def test_inline_autocompletion_is_dropped_before_enter(self):
        w = Win(["Old - YouTube"])
        k = Keys(extra="&list=RDxyz")
        self.assertTrue(browser.navigate_tab(w, w.tabs[0], self.URL, "youtube", keys=k))
        self.assertEqual(k.events[-1], "enter")

    def test_full_screen_gets_esc_then_the_address_bar(self):
        w = Win(["Old - YouTube"])
        k = Keys(focus_fails=1)
        self.assertTrue(browser.navigate_tab(w, w.tabs[0], self.URL, "youtube", keys=k))
        self.assertEqual(k.events[:4], ["up", "ctrl+l", "esc", "ctrl+l"])
        self.assertEqual(k.events[-1], "enter")

    def test_no_address_bar_means_nothing_typed(self):
        w = Win(["Old - YouTube"])
        k = Keys(focus_fails=2)
        self.assertFalse(browser.navigate_tab(w, w.tabs[0], self.URL, "youtube", keys=k))
        self.assertFalse(any(str(e).startswith("type") or e == "enter" for e in k.events))

    def test_a_tab_on_another_site_or_an_account_page_is_left_alone(self):
        w = Win(["Old - YouTube"])
        for before, site in (("mail.google.com/mail/u/0", "youtube"),
                             ("youtube.com/account", "youtube"),
                             ("studio.youtube.com/channel/x", "youtube"),
                             ("netflix.com/YourAccount", "netflix"),
                             ("primevideo.com/settings/ref=x", "prime")):
            k = Keys(before=before)
            self.assertFalse(browser.navigate_tab(w, w.tabs[0], self.URL, site, keys=k),
                             before)
            self.assertNotIn("ctrl+l", k.events, before)

    def test_the_address_bar_catching_up_after_the_switch_is_waited_for(self):
        w = Win(["Inbox - Gmail", "Old - YouTube"], "Inbox - Gmail")
        k = Keys().lagging("mail.google.com/mail/u/0")
        self.assertTrue(browser.navigate_tab(w, w.tabs[1], self.URL, "youtube", keys=k))
        self.assertEqual(k.events[-1], "enter")
        # still another site after 0.6 s: left alone
        k = Keys().lagging("mail.google.com/mail/u/0", reads=100)
        self.assertFalse(browser.navigate_tab(w, w.tabs[1], self.URL, "youtube", keys=k))
        self.assertNotIn("ctrl+l", k.events)

    def test_brave_not_in_front_means_no_keys(self):
        w = Win(["Old - YouTube"])
        for k in (Keys(up=False), Keys(front=999)):
            self.assertFalse(browser.navigate_tab(w, w.tabs[0], self.URL, "youtube", keys=k))
            self.assertNotIn("ctrl+l", k.events)

    def test_a_wrong_address_in_the_bar_is_undone_not_sent(self):
        w = Win(["Old - YouTube"])
        k = Keys()
        real = k.type_text
        k.type_text = lambda text: real(text + "x")          # a stray key landed too
        self.assertFalse(browser.navigate_tab(w, w.tabs[0], self.URL, "youtube", keys=k))
        self.assertNotIn("enter", k.events)
        self.assertEqual(k.events[-2:], ["esc", "esc"])


# ---- open_page ----------------------------------------------------------------------------

class OpenPageReuseTest(Base):
    def run_open(self, wins, url, keys=None, title=None, reuse=True, appear=None, hit=None,
                 reuse_s=None):
        """open_page with fake Brave windows. appear: a tab added when Brave is asked to
        open the address (the new tab)."""
        keys = keys or Keys()

        def popen(args):
            if appear is not None:
                wins[0].tabs.append(appear)

        with mock.patch.object(browser, "app_windows", return_value=wins), \
                mock.patch.object(browser, "_tab_items", side_effect=lambda w: w.tabs), \
                mock.patch.object(browser, "find_tab", return_value=hit) as find, \
                mock.patch.object(browser, "_bring_up", return_value=True), \
                mock.patch.object(browser, "_play_if_paused"), \
                mock.patch.object(browser, "_Keys", return_value=keys), \
                mock.patch.object(browser.os, "startfile", side_effect=popen) as start, \
                mock.patch.object(browser.subprocess, "Popen") as po, \
                mock.patch.object(browser, "front_brave", return_value=True), \
                mock.patch.object(browser, "NEW_TAB_WAIT_S", 0.0):
            how = browser.open_page("", url, title, reuse=reuse, reuse_s=reuse_s)
        return how, start, keys, find

    def test_first_youtube_play_opens_a_new_tab_and_remembers_it(self):
        w = Win(["Gmail"], "Gmail")
        new = Tab("youtube.com/watch?v=a")
        how, start, keys, _ = self.run_open([w], "https://www.youtube.com/watch?v=a",
                                            appear=new)
        self.assertEqual(how, "opened")
        start.assert_called_once()
        self.assertEqual(keys.events, [])
        self.assertEqual(browser._last("youtube")["rid"], new.rid)

    def test_the_next_youtube_play_reuses_that_tab(self):
        w = Win(["Gmail", "First song - YouTube - Audio playing"], "First song - YouTube")
        browser.remember_tab("youtube", w, w.tabs[1])
        url = "https://www.youtube.com/watch?v=second"
        how, start, keys, _ = self.run_open([w], url)
        self.assertEqual(how, "reused")
        start.assert_not_called()
        self.assertEqual(w.tabs[1].selected, 1)
        self.assertIn(f"type {url}", keys.events)
        self.assertEqual(browser._last("youtube")["url"], url)        # time refreshed

    def test_youtube_search_and_channel_pages_reuse_it_too(self):
        w = Win(["First song - YouTube"], "First song - YouTube")
        browser.remember_tab("youtube", w, w.tabs[0])
        for url in ("https://www.youtube.com/results?search_query=lofi",
                    "https://www.youtube.com/@ThinkSchool/videos"):
            how, start, *_ = self.run_open([w], url)
            self.assertEqual(how, "reused", url)
            start.assert_not_called()

    def test_reuse_failing_opens_a_new_tab(self):
        w = Win(["First song - YouTube"], "First song - YouTube")
        browser.remember_tab("youtube", w, w.tabs[0])
        new = Tab("youtube.com")
        how, start, keys, _ = self.run_open([w], "https://www.youtube.com/watch?v=b",
                                            keys=Keys(focus_fails=2), appear=new)
        self.assertEqual(how, "opened")
        start.assert_called_once()
        self.assertEqual(browser._last("youtube")["rid"], new.rid)

    def test_a_zero_window_from_his_config_never_reuses_youtube(self):
        w = Win(["First song - YouTube"], "First song - YouTube")
        browser.remember_tab("youtube", w, w.tabs[0])
        how, start, *_ = self.run_open([w], "https://www.youtube.com/watch?v=b", reuse_s=0)
        self.assertEqual(how, "opened")

    def test_netflix_search_and_watch_go_into_the_netflix_tab(self):
        w = Win(["Gmail", "Stranger Things | Netflix"], "Gmail")
        for url in ("https://www.netflix.com/search?q=dark",
                    "https://www.netflix.com/watch/80100172"):
            keys = Keys(before="netflix.com/title/80100172")
            how, start, keys, _ = self.run_open([w], url, keys=keys)
            self.assertEqual(how, "reused", url)
            start.assert_not_called()
            self.assertIn(f"type {url}", keys.events)

    def test_prime_and_hotstar_too_and_none_open_means_a_new_tab(self):
        w = Win(["Prime Video: Reacher", "JioHotstar"], "Prime Video: Reacher")
        how, *_ = self.run_open([w], "https://www.primevideo.com/search?phrase=boys",
                                keys=Keys(before="primevideo.com/detail/0ABC"))
        self.assertEqual(how, "reused")
        how, *_ = self.run_open([w], "https://www.hotstar.com/in/explore?search_query=x",
                                keys=Keys(before="hotstar.com/in/home"))
        self.assertEqual(how, "reused")
        how, start, *_ = self.run_open([Win(["Gmail"], "Gmail")],
                                       "https://www.netflix.com/search?q=dark")
        self.assertEqual(how, "opened")
        start.assert_called_once()

    def test_without_reuse_only_an_empty_tab_is_looked_for(self):
        w = Win(["Stranger Things | Netflix"], "Stranger Things | Netflix")
        with mock.patch.object(browser, "brave_tabs", return_value=[]) as tabs:
            how, start, keys, _ = self.run_open([w], "https://www.netflix.com/search?q=x",
                                                reuse=False)
        self.assertEqual(how, "opened")
        tabs.assert_called_once()                # design note: a free new tab is used first
        self.assertEqual(keys.events, [])

    def test_other_sites_open_a_new_tab_as_before(self):
        w = Win(["Inbox - Gmail"], "Inbox - Gmail")
        with mock.patch.object(browser, "brave_tabs", return_value=[]):
            how, start, *_ = self.run_open([w], "https://www.google.com/search?q=x")
        self.assertEqual(how, "opened")

    def test_a_tab_switched_to_by_its_title_is_remembered(self):
        w = Win(["Lofi beats - YouTube"])
        how, start, keys, _ = self.run_open([w], "https://www.youtube.com/watch?v=l",
                                            title="Lofi beats", hit=(w, w.tabs[0]))
        self.assertEqual(how, "switched")
        self.assertEqual(browser._last("youtube")["rid"], w.tabs[0].rid)

    def test_switch_and_play_remembers_the_video_tab(self):
        w = Win(["Lofi beats - YouTube"])
        hit = {"win": w, "tab": w.tabs[0], "title": "Lofi beats"}
        with mock.patch.object(browser, "bring_to_front"), \
                mock.patch.object(browser, "_play_if_paused"):
            browser.switch_and_play(hit)
        self.assertEqual(browser._last("youtube")["rid"], w.tabs[0].rid)

    def test_a_new_tab_not_found_in_time_is_not_remembered(self):
        w = Win(["Gmail"])
        now = {"t": 0.0}

        def sleep(s):
            now["t"] += s
        with mock.patch.object(browser, "app_windows", return_value=[w]), \
                mock.patch.object(browser, "_tab_items", side_effect=lambda x: x.tabs):
            browser._remember_new("youtube", {t.rid for t in w.tabs}, "u", wait_s=1.0,
                                  sleep=sleep, clock=lambda: now["t"])
        self.assertIsNone(browser._last("youtube"))


# ---- tools ----------------------------------------------------------------------------------

class ToolsWiringTest(Base):
    def tools(self, general=None):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": dict({"browser": ""}, **(general or {}))}
        return t

    def test_browse_asks_for_reuse_and_open_app_new_tab_does_not(self):
        t = self.tools()
        with mock.patch.object(browser, "open_page", return_value="opened") as op:
            t._browse("https://www.netflix.com/search?q=dark")
            op.assert_called_once_with("", "https://www.netflix.com/search?q=dark", None,
                                       site=None, reuse=True, reuse_s=None)
            op.reset_mock()
            t._browse_how("https://www.primevideo.com")
            op.assert_called_once_with("", "https://www.primevideo.com", None, site=None)

    def test_the_window_comes_from_his_config_in_minutes(self):
        t = self.tools({"youtube_tab_reuse_min": 10})
        with mock.patch.object(browser, "open_page", return_value="opened") as op:
            t._browse("https://www.youtube.com/results?search_query=x")
        self.assertEqual(op.call_args.kwargs["reuse_s"], 600.0)

    def test_youtube_play_reuses_and_a_reused_tab_is_a_fresh_start(self):
        t = self.tools()
        with mock.patch.object(tools, "_first_youtube_video", return_value=("vid", "T")), \
                mock.patch.object(browser, "open_page", return_value="reused") as op:
            out = t._youtube_search_play("lofi").run()
        self.assertIsNone(out)                       # not "switched to its tab"
        self.assertTrue(op.call_args.kwargs["reuse"])

    def test_netflix_play_id_opens_through_the_reusing_browse(self):
        from jarvis import netflix_flow
        t = self.tools()
        opened = []
        d = mock.Mock()
        d.sessions.return_value = []
        d.netflix_window.return_value = None
        with mock.patch.object(tools.Tools, "_browse_how",
                               side_effect=lambda *a, **k: opened.append((a, k)) or "reused"):
            netflix_flow.play_id("80100172", t._browse, d=d)
        self.assertEqual(opened, [(("https://www.netflix.com/watch/80100172", None),
                                   {"reuse": True})])


if __name__ == "__main__":
    unittest.main()
