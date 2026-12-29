"""jarvis.wincontrol: tab_switch, close_thing, press_key. Fakes only: never the owner's
real windows, Brave, keyboard or games."""
from __future__ import annotations

import time
import threading
import unittest
from unittest import mock

from jarvis import catalog, extras, tools, wincontrol as wc


class FakeWin:
    def __init__(self, hwnd, name=""):
        self.NativeWindowHandle = hwnd
        self.Name = name


class FakeTab:
    def __init__(self, name):
        self.Name = name


def entry(win, name, site=None, showing=False, audible=False):
    from jarvis import sites
    return {"win": win, "tab": FakeTab(name), "name": name, "title": sites.clean(name),
            "site": site, "audible": audible, "showing": showing}


class FakeWorld:
    """Every call wincontrol makes, recorded."""

    def __init__(self, tabs=None, fg=0):
        self._tabs = list(tabs or [])
        self.fg = fg
        self.selected = []
        self.up_ok = True
        self.pressed = []
        self.played = []
        self.full = []
        self.closed = []
        self.wins = []            # (hwnd, pid, title)
        self.pids = {}            # hwnd -> pid
        self.exes = {}            # pid -> exe
        self.classes = {}         # hwnd -> class
        self.game = ""
        self.me = 4242
        self.t = 0.0
        self.close_works = True

    # tabs
    def tabs(self):
        return list(self._tabs)

    def hwnd_of(self, win):
        return win.NativeWindowHandle

    def tab_id(self, tab):
        return (id(tab),)

    def foreground(self):
        return self.fg

    def showing_title(self, win):
        from jarvis import sites
        return sites.clean(win.Name)

    def select(self, tab):
        self.selected.append(tab.Name)
        for t in self._tabs:
            if t["tab"] is tab:
                t["win"].Name = t["name"]
                for o in self._tabs:
                    if o["win"] is t["win"]:
                        o["showing"] = o is t

    def bring_up(self, win):
        if self.up_ok:
            self.fg = win.NativeWindowHandle
        return self.up_ok

    def remember(self, site, win, tab):
        pass

    def play(self, site, win, tab):
        self.played.append((site, tab.Name))
        return None

    def full_screen(self, site):
        self.full.append(site)
        return None

    held = False                 # text stands in a box of the tab

    def drafts(self, hwnd):
        return self.held

    def press(self, hwnd, mods, key, times):
        if hwnd != self.fg:
            raise RuntimeError("The app isn't in front any more, so I stopped.")
        self.pressed.append((hwnd, tuple(mods), key, times))
        if (tuple(mods), key) == (("ctrl",), "w") and self.close_works:
            mine = [t for t in self._tabs if t["win"].NativeWindowHandle == hwnd]
            gone = next(t for t in mine if t["showing"])
            self._tabs.remove(gone)
            if len(mine) > 1:               # its neighbour shows, as in Brave
                self.select(next(t for t in mine if t is not gone)["tab"])
                self.selected.pop()
            else:
                gone["win"].Name = ""

    # windows
    def windows(self):
        return list(self.wins)

    def pid_of(self, hwnd):
        return self.pids.get(hwnd, 0)

    def exe_of(self, pid):
        return self.exes.get(pid, "")

    def class_name(self, hwnd):
        return self.classes.get(hwnd, "Chrome_WidgetWin_1")

    def is_window(self, hwnd):
        return any(h == hwnd for h, _, _ in self.wins)

    def post_close(self, hwnd):
        self.closed.append(hwnd)
        if self.close_works:
            self.wins = [w for w in self.wins if w[0] != hwnd]
        return True

    def gaming(self):
        return bool(self.game)

    def game_name(self):
        return self.game

    def own_pid(self):
        return self.me

    def sleep(self, s):
        self.t += s

    def clock(self):
        self.t += 0.01
        return self.t

    def add_app(self, hwnd, pid, exe, title, cls="Chrome_WidgetWin_1"):
        self.wins.append((hwnd, pid, title))
        self.pids[hwnd] = pid
        self.exes[pid] = exe
        self.classes[hwnd] = cls


def brave_world():
    """Two Brave windows: 100 (in front, 4 tabs) and 200 (2 tabs)."""
    w1, w2 = FakeWin(100), FakeWin(200)
    tabs = [
        entry(w1, "Inbox (3) - Gmail", showing=True),
        entry(w1, "Jiyein Kyun | Dum Laga Ke Haisha | Papon - YouTube", site="youtube"),
        entry(w1, "Top 10 YouTube tips | Medium"),
        entry(w1, "Stranger Things | Netflix", site="netflix"),
        entry(w2, "Think School video - YouTube", site="youtube", showing=True),
        entry(w2, "ChatGPT"),
    ]
    w1.Name = tabs[0]["name"] + " - Brave"
    w2.Name = tabs[4]["name"] + " - Brave"
    world = FakeWorld(tabs, fg=100)
    world.add_app(100, 7, "brave.exe", w1.Name)
    world.add_app(200, 7, "brave.exe", w2.Name)
    return world


class On(unittest.TestCase):
    def setUp(self):
        wc.enable()
        p = mock.patch.object(wc, "_labels_showing", lambda: False)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(wc.disable)
        self.w = FakeWorld()                # never the real window list
        p = mock.patch.object(wc, "WORLD", self.w)
        p.start()
        self.addCleanup(p.stop)


class Phrases(On):
    YES = {
        "Play the jiyein kyu tab": ("tab_switch", {"query": "jiyein kyu", "n": 0,
                                                   "from_end": False, "full_screen": False,
                                                   "play": True}),
        "Open jiyein kyu tab full screen": ("tab_switch", {"query": "jiyein kyu", "n": 0,
                                                           "from_end": False,
                                                           "full_screen": True}),
        "Go to jiyein kyu tab": ("tab_switch", {"query": "jiyein kyu", "n": 0,
                                                "from_end": False, "full_screen": False}),
        "Open 2nd last tab in fullscreen": ("tab_switch", {"query": "", "n": 2,
                                                           "from_end": True,
                                                           "full_screen": True}),
        "switch to the YouTube tab": ("tab_switch", {"query": "youtube", "n": 0,
                                                     "from_end": False,
                                                     "full_screen": False}),
        "show me the Think School tab": ("tab_switch", {"query": "think school", "n": 0,
                                                        "from_end": False,
                                                        "full_screen": False}),
        "bring up the netflix tab": ("tab_switch", {"query": "netflix", "n": 0,
                                                    "from_end": False,
                                                    "full_screen": False}),
        "go to the third tab": ("tab_switch", {"query": "", "n": 3, "from_end": False,
                                               "full_screen": False}),
        "switch to the last tab": ("tab_switch", {"query": "", "n": 1, "from_end": True,
                                                  "full_screen": False}),
        "open the second last tab": ("tab_switch", {"query": "", "n": 2, "from_end": True,
                                                    "full_screen": False}),
        "open the last but one tab": ("tab_switch", {"query": "", "n": 2, "from_end": True,
                                                     "full_screen": False}),
        "go to tab 2": ("tab_switch", {"query": "", "n": 2, "from_end": False,
                                       "full_screen": False}),
        "open the youtube tab and make it full screen": (
            "tab_switch", {"query": "youtube", "n": 0, "from_end": False,
                           "full_screen": True}),
        "can you go to the netflix tab please": ("tab_switch", {"query": "netflix", "n": 0,
                                                                "from_end": False,
                                                                "full_screen": False}),
        "close this tab": ("close_thing", {"what": "tab", "app": ""}),
        "close the tab": ("close_thing", {"what": "tab", "app": ""}),
        "close tab": ("close_thing", {"what": "tab", "app": ""}),
        "Close the current tab.": ("close_thing", {"what": "tab", "app": ""}),
        "close Spotify": ("close_thing", {"what": "app", "app": "spotify"}),
        "quit Spotify": ("close_thing", {"what": "app", "app": "spotify"}),
        "close the YouTube tab": ("close_thing", {"what": "tab", "app": "youtube"}),
        "close the jiyein kyu tab": ("close_thing", {"what": "tab", "app": "jiyein kyu"}),
        "close this window": ("close_thing", {"what": "app", "app": ""}),
        "close the video player": ("close_thing", {"what": "app", "app": "video player"}),
        "close the claude app": ("close_thing", {"what": "app", "app": "claude"}),
        "close netflix": ("close_thing", {"what": "tab", "app": "netflix"}),
        "close it": ("close_thing", {"what": "it", "app": ""}),
        "close that": ("close_thing", {"what": "it", "app": ""}),
        "close the other one": ("close_thing", {"what": "other", "app": ""}),
        "close downloads folder": ("close_thing", {"what": "folder", "app": "downloads"}),
        "Close the Downloads folder.": ("close_thing", {"what": "folder",
                                                        "app": "downloads"}),
        "close downloads": ("close_thing", {"what": "folder", "app": "downloads"}),
        "close the folder": ("close_thing", {"what": "folder", "app": ""}),
        "close file explorer": ("close_thing", {"what": "folder", "app": ""}),
        "close all folders": ("close_thing", {"what": "folders", "app": ""}),
        "close all the open folders": ("close_thing", {"what": "folders", "app": ""}),
        "close everything": ("close_thing", {"what": "all", "app": "windows"}),
        "close all windows": ("close_thing", {"what": "all", "app": "windows"}),
        "close all my tabs": ("close_thing", {"what": "all", "app": "tabs"}),
        "close Notepad and Calculator": ("close_thing", {
            "what": "several", "app": "",
            "things": [["app", "notepad"], ["app", "calculator"]]}),
        "close Notepad and close the Downloads folder": ("close_thing", {
            "what": "several", "app": "",
            "things": [["app", "notepad"], ["folder", "downloads"]]}),
        "press f": ("press_key", {"key": "f", "times": 1}),
        "Press F.": ("press_key", {"key": "f", "times": 1}),
        "press space": ("press_key", {"key": "space", "times": 1}),
        "hit escape": ("press_key", {"key": "esc", "times": 1}),
        "press k": ("press_key", {"key": "k", "times": 1}),
        "press the right arrow twice": ("press_key", {"key": "right", "times": 2}),
        "press left arrow 3 times": ("press_key", {"key": "left", "times": 3}),
        "press f5": ("press_key", {"key": "f5", "times": 1}),
        "press F 5": ("press_key", {"key": "f5", "times": 1}),
        "press the escape key": ("press_key", {"key": "esc", "times": 1}),
        "press tab": ("press_key", {"key": "tab", "times": 1}),
        "press 5": ("press_key", {"key": "5", "times": 1}),
        "press ctrl+t": ("press_key", {"key": "ctrl+t", "times": 1}),
        "press control shift t": ("press_key", {"key": "ctrl+shift+t", "times": 1}),
        "press j 20 times": ("press_key", {"key": "j", "times": 10}),
        "Press F. Press F.": ("press_key", {"key": "f", "times": 1}),
        # said, matched, refused when it runs (so not left to the screen agent)
        "press enter": ("press_key", {"key": "enter", "times": 1}),
        "press delete": ("press_key", {"key": "delete", "times": 1}),
        "press the windows key": ("press_key", {"key": "win", "times": 1}),
        "press alt f4": ("press_key", {"key": "alt+f4", "times": 1}),
    }
    HINGLISH = {
        "jiyein kyu tab kholo": ("tab_switch", {"query": "jiyein kyu", "n": 0,
                                                "from_end": False, "full_screen": False}),
        "jiyein kyu wala tab chalao": ("tab_switch", {"query": "jiyein kyu", "n": 0,
                                                      "from_end": False,
                                                      "full_screen": False,
                                                      "play": True}),
        "jiyein kyu tab full screen mein kholo": ("tab_switch", {"query": "jiyein kyu",
                                                                 "n": 0, "from_end": False,
                                                                 "full_screen": True}),
        "dusra tab kholo": ("tab_switch", {"query": "", "n": 2, "from_end": False,
                                           "full_screen": False}),
        "aakhri tab pe jao": ("tab_switch", {"query": "", "n": 1, "from_end": True,
                                             "full_screen": False}),
        "tab band karo": ("close_thing", {"what": "tab", "app": ""}),
        "yeh tab band kar do": ("close_thing", {"what": "tab", "app": ""}),
        "youtube wala tab band karo": ("close_thing", {"what": "tab", "app": "youtube"}),
        "spotify band karo": ("close_thing", {"what": "app", "app": "spotify"}),
        "f dabao": ("press_key", {"key": "f", "times": 1}),
        "space press karo": ("press_key", {"key": "space", "times": 1}),
        "escape do baar dabao": ("press_key", {"key": "esc", "times": 2}),
    }
    NO = [
        "I closed the tab", "the tab is open", "press release", "switch to the next tab",
        "go to the previous tab", "open a new tab", "open youtube in a new tab",
        "youtube naye tab mein kholo", "show me my tabs", "close the other tabs", "close the last tab", "close the door", "close my eyes",
        "close full screen", "exit full screen", "shut down", "shut up", "close numbers",
        "quit my job", "quit it", "close control mode", "exit control mode",
        "close everything but Spotify", "close Notepad and open Spotify", "close the deal", "awaaz band karo", "numbers band karo",
        "press play", "hit play", "press pause", "press next", "press the button",
        "press the like button", "press the home button", "press number 5", "hit me",
        "the escape key is broken", "I pressed f", "open the tab I was watching",
        "go to youtube tab and exit full screen", "tab", "press", "close",
        "he said close the tab and left", "what tab is this",
    ]

    def test_yes(self):
        for text, want in self.YES.items():
            self.assertEqual(wc.match(text), want, text)

    def test_hinglish(self):
        for text, want in self.HINGLISH.items():
            self.assertEqual(wc.match(text), want, text)

    def test_no(self):
        for text in self.NO:
            self.assertIsNone(wc.match(text), text)

    def test_a_name_he_has_open(self):
        """Not in the list of known apps: local only while its window is open."""
        self.assertIsNone(wc.match("close OneNote"))
        self.w.add_app(1, 11, "onenote.exe", "Notes")
        self.w.add_app(2, 12, "explorer.exe", "Case comp - File Explorer",
                       cls="CabinetWClass")
        self.assertEqual(wc.match("close OneNote"),
                         ("close_thing", {"what": "app", "app": "onenote"}))
        self.assertEqual(wc.match("close case comp"),
                         ("close_thing", {"what": "folder", "app": "case comp"}))
        self.assertIsNone(wc.match("close notes"))          # a title is not its app

    def test_room_talk_closes_no_app_by_half_its_name(self):
        for i, (exe, title) in enumerate((("windowsterminal.exe", "Terminal"),
                                          ("powershell.exe", "PowerShell"),
                                          ("postman.exe", "Postman"),
                                          ("applicationframehost.exe", "Clock and Alarms"),
                                          ("applicationframehost.exe", "Sticky Notes"))):
            self.w.add_app(50 + i, 500 + i, exe, title)
        for said in ("close the windows", "close the power", "close the post",
                     "close the power window", "close the clock", "close the post window"):
            self.assertIsNone(wc.match(said), said)
        for said, app in (("close Windows Terminal", "windows terminal"),
                          ("close PowerShell", "powershell"), ("close Postman", "postman"),
                          ("close the Postman window", "postman"),
                          ("close Sticky Notes", "sticky notes"),
                          ("close calculator", "calculator"), ("close Spotify", "spotify")):
            self.assertEqual(wc.match(said), ("close_thing", {"what": "app", "app": app}), said)
        # Every app name he can say keeps its own windows.
        for name, exes in wc.APP_EXES.items():
            self.w.wins = []
            self.w.add_app(1, 11, sorted(exes)[0], "x", cls="CabinetWClass")
            self.assertTrue(wc.find_app(name, self.w), name)

    def test_contract_keys(self):
        _, a = wc.match("go to the jiyein kyu tab")
        self.assertEqual(set(a), {"query", "n", "from_end", "full_screen"})
        _, a = wc.match("play the jiyein kyu tab")
        self.assertEqual(set(a) - {"play"}, {"query", "n", "from_end", "full_screen"})
        self.assertEqual(set(wc.match("close spotify")[1]), {"what", "app"})
        self.assertEqual(set(wc.match("press f")[1]), {"key", "times"})

    def test_second_hearing_must_agree(self):
        self.assertIsNotNone(wc.match("press f", "Press F."))
        self.assertIsNone(wc.match("press f", "press s"))
        self.assertIsNone(wc.match("close this tab", "close those tabs"))
        self.assertIsNone(wc.match("go to the third tab", "go to the first tab"))
        self.assertIsNotNone(wc.match("close spotify", "quit spotify"))
        self.assertIsNotNone(wc.match("press f", "  "))

    def test_off_until_enabled(self):
        wc.disable()
        self.assertIsNone(wc.match("press f"))
        wc.enable({"enabled": False})
        self.assertIsNone(wc.match("press f"))

    def test_asks_is_match(self):
        self.assertEqual(wc.asks("press f"), ("press_key", {"key": "f", "times": 1}))

    def test_bare_number_left_to_labels_while_tags_show(self):
        with mock.patch.object(wc, "_labels_showing", lambda: True):
            self.assertIsNone(wc.match("press 5"))
            self.assertIsNone(wc.match("hit 3"))
            self.assertEqual(wc.match("press f"), ("press_key", {"key": "f", "times": 1}))
        self.assertEqual(wc.match("press 5"), ("press_key", {"key": "5", "times": 1}))


class LabelsGuardReal(unittest.TestCase):
    """The guard with the real labels._showing patched (not wincontrol's helper)."""

    def test_guard(self):
        from jarvis import labels
        wc.enable()
        self.addCleanup(wc.disable)
        with mock.patch.object(labels, "_showing", lambda: True):
            self.assertIsNone(wc.match("press 5"))
        with mock.patch.object(labels, "_showing", lambda: False):
            self.assertIsNotNone(wc.match("press 5"))


class TabMatching(unittest.TestCase):
    def setUp(self):
        self.w = brave_world()
        self.tabs = self.w.tabs()

    def test_fuzzy_hinglish_name(self):
        for q in ("jiyein kyu", "jiyein kyun", "jiyen kyu", "jiyein", "dum laga ke haisha",
                  "papon"):
            hit = wc.find_named(q, self.tabs, self.w)
            self.assertIsNotNone(hit, q)
            self.assertIn("Jiyein Kyun", hit["name"], q)

    def test_squashed_and_small_typos(self):
        self.assertIn("Think School", wc.find_named("thinkschool", self.tabs, self.w)["name"])
        self.assertIn("Think School", wc.find_named("thnik school", self.tabs, self.w)["name"])
        self.assertIn("Stranger", wc.find_named("stranger thing", self.tabs, self.w)["name"])

    def test_soft_words_may_be_missing(self):
        self.assertIn("Jiyein", wc.find_named("jiyein kyu song", self.tabs, self.w)["name"])

    def test_no_match(self):
        for q in ("random words here", "spotify", "jiyein banana"):
            self.assertIsNone(wc.find_named(q, self.tabs, self.w), q)

    def test_site_name_is_the_sites_own_tab(self):
        # "Top 10 YouTube tips | Medium" only mentions YouTube.
        hit = wc.find_named("youtube", self.tabs, self.w)
        self.assertEqual(hit["site"], "youtube")
        self.assertIs(hit["win"], self.tabs[1]["win"])       # front window first
        self.assertEqual(wc.find_named("netflix", self.tabs, self.w)["site"], "netflix")

    def test_tie_prefers_showing_in_front(self):
        w = FakeWin(1, "")
        tabs = [entry(w, "Lofi beats - YouTube", "youtube"),
                entry(w, "Lofi beats - YouTube", "youtube", showing=True)]
        world = FakeWorld(tabs, fg=1)
        self.assertIs(wc.find_named("lofi beats", tabs, world), tabs[1])

    def test_place_in_front_window(self):
        hit, count = wc.find_place(2, False, self.tabs, self.w)
        self.assertEqual(count, 4)
        self.assertIn("Jiyein", hit["name"])
        hit, _ = wc.find_place(1, True, self.tabs, self.w)
        self.assertIn("Netflix", hit["name"])
        hit, _ = wc.find_place(2, True, self.tabs, self.w)
        self.assertIn("Medium", hit["name"])

    def test_place_counts_the_window_in_front(self):
        self.w.fg = 200
        hit, count = wc.find_place(1, True, self.tabs, self.w)
        self.assertEqual(count, 2)
        self.assertEqual(hit["name"], "ChatGPT")

    def test_place_without_brave_in_front_uses_last_used(self):
        self.w.fg = 999
        hit, count = wc.find_place(1, False, self.tabs, self.w)
        self.assertEqual(count, 4)
        self.assertIn("Gmail", hit["name"])

    def test_place_out_of_range(self):
        hit, count = wc.find_place(9, False, self.tabs, self.w)
        self.assertIsNone(hit)
        self.assertEqual(count, 4)


class Switch(unittest.TestCase):
    def setUp(self):
        self.w = brave_world()

    def test_by_name_selects_and_brings_up(self):
        out = wc.switch("jiyein kyu", world=self.w)
        self.assertEqual(len(self.w.selected), 1)
        self.assertIn("Jiyein Kyun", self.w.selected[0])
        self.assertIn("Switched to the", out)
        self.assertEqual(self.w.played, [])
        self.assertEqual(self.w.full, [])

    def test_play_and_full_screen_on_youtube(self):
        wc.switch("jiyein kyu", full_screen=True, play=True, world=self.w)
        self.assertEqual(self.w.played[0][0], "youtube")
        self.assertEqual(self.w.full, ["youtube"])

    def test_play_on_netflix(self):
        wc.switch("stranger things", play=True, world=self.w)
        self.assertEqual(self.w.played[0][0], "netflix")

    def test_play_on_a_page_that_isnt_a_video(self):
        wc.switch("medium", play=True, full_screen=True, world=self.w)
        self.assertEqual(self.w.played, [])
        self.assertEqual(self.w.full, [None])           # Brave's own full screen

    def test_by_place(self):
        out = wc.switch(n=2, from_end=True, full_screen=True, world=self.w)
        self.assertIn("Medium", self.w.selected[0])
        self.assertEqual(self.w.full, [None])
        self.assertIn("Medium", out)

    def test_no_match_is_one_line_and_nothing_else(self):
        out = wc.switch("banana bread", play=True, full_screen=True, world=self.w)
        self.assertEqual(out, 'I couldn\'t find a tab called "banana bread" in Brave.')
        self.assertEqual((self.w.selected, self.w.played, self.w.full, self.w.pressed),
                         ([], [], [], []))
        self.assertNotIsInstance(out, tools.Failed)    # no second try with something else

    def test_out_of_range(self):
        out = wc.switch(n=7, world=self.w)
        self.assertIn("only 4 tabs", out)
        self.assertEqual(self.w.selected, [])

    def test_no_brave(self):
        out = wc.switch("x y", world=FakeWorld([]))
        self.assertIn("Brave isn't open", out)

    def test_brave_wont_come_up(self):
        self.w.up_ok = False
        out = wc.switch("jiyein", full_screen=True, world=self.w)
        self.assertIn("couldn't bring Brave to the front", out)
        self.assertEqual(self.w.full, [])

    def test_plan(self):
        with mock.patch.object(wc, "WORLD", self.w):
            p = wc.plan("tab_switch", {"query": "jiyein kyu", "n": 0, "from_end": False,
                                       "full_screen": True, "play": True})
            self.assertIn("jiyein kyu", p.label)
            p.run()
        self.assertEqual(self.w.full, ["youtube"])
        p = wc.plan("tab_switch", {"query": "", "n": 0, "from_end": False})
        self.assertIn("Which tab", p.run())
        self.assertIsNone(wc.plan("scroll", {}))


class CloseTab(unittest.TestCase):
    def setUp(self):
        self.w = brave_world()

    def test_this_tab_asks_first_then_ctrl_w(self):
        c = wc.close("tab", "", world=self.w)
        self.assertIsInstance(c, tools.Confirm)
        self.assertEqual(c.kind, "close")
        self.assertEqual(c.question, 'Close the "Inbox (3) - Gmail" tab in Brave?')
        self.assertTrue(c.at_once)                          # one tab: the app doesn't ask
        self.assertFalse(wc.close("several", world=self.w, things=[("tab", ""), ("tab", "youtube")]).at_once)
        self.assertEqual(self.w.pressed, [])                # nothing before his OK
        out = c.resume()
        self.assertEqual(self.w.pressed, [(100, ("ctrl",), "w", 1)])
        self.assertIn("Closed", out)

    def test_several_go_on_when_one_of_them_holds_his_text(self):
        """29 Dec 2026: its own question came back as an object, and the line about the others was lost."""
        from jarvis.tools import Confirm
        asks = [Confirm("Close A?", lambda: "Closed A."), Confirm("Close B?", lambda: Confirm("Text stands in B. Close it anyway?", lambda: "")), ]
        with mock.patch.object(wc, "close", side_effect=asks):
            out = wc._close_several([("app", "a"), ("tab", "b")], self.w).resume()
        self.assertEqual(out, "Closed A. I left this one open. Text stands in B. Close it anyway?")

    def test_named_tab_is_shown_then_closed(self):
        c = wc.close("tab", "youtube", world=self.w)
        self.assertIn("Jiyein Kyun", c.question)
        self.assertEqual(self.w.selected, [])
        c.resume()
        self.assertIn("Jiyein Kyun", self.w.selected[0])
        self.assertEqual(self.w.pressed, [(100, ("ctrl",), "w", 1)])

    def test_tab_in_the_other_window(self):
        c = wc.close("tab", "chatgpt", world=self.w)
        c.resume()
        self.assertEqual(self.w.pressed, [(200, ("ctrl",), "w", 1)])

    def test_no_press_when_brave_wont_come_up(self):
        c = wc.close("tab", "chatgpt", world=self.w)
        self.w.up_ok = False
        out = c.resume()
        self.assertEqual(self.w.pressed, [])
        self.assertIn("didn't close", out)

    def test_no_press_when_the_tab_isnt_showing(self):
        c = wc.close("tab", "chatgpt", world=self.w)
        self.w.select = lambda tab: None                   # the select doesn't take
        out = c.resume()
        self.assertEqual(self.w.pressed, [])
        self.assertIn("isn't showing", out)

    def test_no_such_tab(self):
        out = wc.close("tab", "banana bread", world=self.w)
        self.assertNotIsInstance(out, tools.Confirm)
        self.assertIn("couldn't find a tab", out)

    def test_plan_returns_the_confirm(self):
        with mock.patch.object(wc, "WORLD", self.w):
            p = wc.plan("close_thing", {"what": "tab", "app": ""})
            self.assertEqual(p.label, "Close  ·  this tab")
            c = p.run()
        self.assertIsInstance(c, tools.Confirm)
        self.assertEqual(c.kind, "close")


class CloseApp(unittest.TestCase):
    def setUp(self):
        self.w = brave_world()
        self.w.add_app(300, 30, "spotify.exe", "Spotify Premium")
        self.w.add_app(400, 40, "explorer.exe", "Downloads - File Explorer",
                       cls="CabinetWClass")
        self.w.add_app(500, 50, "game-win64-shipping.exe", "Cities: Skylines II")
        self.w.add_app(600, 4242, "pythonw.exe", "Jarvis")
        self.w.add_app(700, 70, "pythonw.exe", "Some script")
        self.w.add_app(800, 80, "", "Mystery")
        self.w.add_app(900, 90, "applicationframehost.exe", "Settings")

    def test_spotify_asks_then_wm_close(self):
        c = wc.close("app", "spotify", world=self.w)
        self.assertIsInstance(c, tools.Confirm)
        self.assertEqual((c.question, c.kind), ("Close Spotify?", "close"))
        self.assertEqual(self.w.closed, [])
        self.assertEqual(c.resume(), "Closed Spotify.")
        self.assertEqual(self.w.closed, [300])
        self.assertEqual(self.w.pressed, [])                # never Alt+F4

    def test_still_open_after_close(self):
        self.w.close_works = False
        out = wc.close("app", "spotify", world=self.w).resume()
        self.assertIn("still open", out)

    def test_already_gone(self):
        c = wc.close("app", "spotify", world=self.w)
        self.w.wins = [x for x in self.w.wins if x[0] != 300]
        self.assertIn("already closed", c.resume())
        self.assertEqual(self.w.closed, [])

    def test_store_app_by_its_frame_title(self):
        c = wc.close("app", "settings", world=self.w)
        self.assertEqual(c.question, "Close Settings?")
        c.resume()
        self.assertEqual(self.w.closed, [900])

    def test_brave_says_all_its_tabs(self):
        c = wc.close("app", "brave", world=self.w)
        self.assertIn("with all 4 tabs", c.question)

    def test_close_the_window_with_brave_in_front_asks_with_the_tab_count(self):
        c = wc.close("app", "", world=self.w)               # "close the window" / "close this window"
        self.assertEqual(c.question, "Close Brave with all 4 tabs?")
        self.assertEqual(self.w.closed, [])
        c = wc.close("tab", "", world=self.w)               # "close this tab": the showing tab only
        self.assertIn("tab in Brave", c.question)
        c.resume()
        self.assertEqual((self.w.closed, self.w.pressed), ([], [(100, ("ctrl",), "w", 1)]))

    def test_a_tab_with_his_text_in_a_box_is_asked_about(self):
        self.w.held = True
        c = wc.close("tab", "", world=self.w).resume()      # at once on his order, but not past his text
        self.assertFalse(c.at_once)
        self.assertEqual(self.w.pressed, [])
        c.resume()
        self.assertEqual(len(self.w.pressed), 1)

    def test_unreadable_brave_tabs_still_ask_with_all_its_tabs(self):
        def boom():
            raise OSError("tabs unreadable")
        self.w.tabs = boom
        for what, app in (("app", ""), ("app", "brave")):
            c = wc.close(what, app, world=self.w)
            self.assertEqual(c.question, "Close Brave with all its tabs?", (what, app))
        self.assertEqual(self.w.closed, [])

    def test_quit_it_is_talk_not_a_close(self):
        for said in ("quit it", "quit this", "please quit that"):
            self.assertFalse(wc.bare_close(said), said)
        self.assertTrue(wc.bare_close("quit this app"))
        self.assertEqual(wc._parse_close("quit paint")[1]["app"], "paint")

    def test_refusals(self):
        for hwnd, want in ((600, wc.NO_JARVIS), (700, wc.NO_JARVIS),
                           (800, wc.NO_NAME)):
            self.w.fg = hwnd
            self.assertEqual(wc.close("app", "", world=self.w), want, hwnd)
        self.assertEqual(self.w.closed, [])

    def test_desktop_and_taskbar(self):
        self.w.add_app(1000, 10, "explorer.exe", "", cls="Shell_TrayWnd")
        self.w.fg = 1000
        self.assertEqual(wc.close("app", "", world=self.w), wc.NO_EXPLORER)
        self.w.fg = 0
        self.assertIn("no window", wc.close("app", "", world=self.w))

    def test_the_process_explorer_is_never_asked_to_close(self):
        """Its other windows (the desktop's own, a dialog) are not folders."""
        self.w.add_app(1000, 40, "explorer.exe", "Program Manager", cls="Progman")
        self.w.add_app(1001, 40, "explorer.exe", "Run", cls="#32770")
        for hwnd in (1000, 1001):
            self.w.fg = hwnd
            self.assertEqual(wc.close("app", "", world=self.w), wc.NO_EXPLORER)
        wc.close("folders", world=self.w).resume()
        self.assertEqual(self.w.closed, [400])
        self.assertEqual(wc.close("app", "file explorer", world=self.w),
                         "I don't see a folder open.")

    def test_never_a_game(self):
        self.w.game = "Cities: Skylines II"
        self.w.fg = 500
        self.assertEqual(wc.close("app", "", world=self.w), wc.NO_GAME)
        self.assertEqual(wc.close("app", "game-win64-shipping", world=self.w),
                         wc.NO_GAME)
        # A known app still closes while a game runs.
        self.assertIsInstance(wc.close("app", "spotify", world=self.w), tools.Confirm)

    def test_a_folder(self):
        for args in (("folder", "downloads"), ("folder", ""), ("app", "file explorer")):
            c = wc.close(*args, world=self.w)
            self.assertEqual((c.question, c.kind), ("Close the Downloads folder?", "close"))
        self.w.fg = 400
        self.assertEqual(wc.close("app", "", world=self.w).question,
                         "Close the Downloads folder?")
        self.assertEqual(c.resume(), "Closed the Downloads folder.")
        self.assertEqual(self.w.closed, [400])
        self.assertEqual(wc.close("folder", "downloads", world=self.w),
                         "I don't see the Downloads folder open.")

    def test_several_folders(self):
        self.w.add_app(401, 40, "explorer.exe", "Pictures", cls="CabinetWClass")
        q = wc.close("folder", "", world=self.w)
        self.assertIsInstance(q, tools.Question)
        self.assertEqual(q.text, "Which one: Downloads, Pictures?")
        self.assertEqual(q.on_answer("the pictures one").question,
                         "Close the Pictures folder?")
        self.assertIsNone(q.on_answer("play some music"))
        self.w.fg = 401                                    # the one in front
        self.assertEqual(wc.close("folder", "", world=self.w).question,
                         "Close the Pictures folder?")
        c = wc.close("folders", world=self.w)
        self.assertEqual(c.kind, "close")
        self.assertEqual(c.resume(), "Closed 2 windows.")
        self.assertEqual(self.w.closed, [400, 401])

    def test_two_windows_of_an_app(self):
        self.w.add_app(301, 31, "notepad.exe", "todo.txt - Notepad")
        self.w.add_app(302, 31, "notepad.exe", "cv.txt - Notepad")
        q = wc.close("app", "notepad", world=self.w)
        self.assertEqual(q.text, "Which one: todo.txt, cv.txt?")
        self.assertEqual(q.on_answer("cv").resume(), "Closed Notepad.")
        self.assertEqual(self.w.closed, [302])
        self.w.add_app(302, 31, "notepad.exe", "cv.txt - Notepad")
        self.w.fg = 302
        wc.close("app", "notepad", world=self.w).resume()
        self.assertEqual(self.w.closed, [302, 302])

    def test_it(self):
        self.w.fg = 300
        self.assertEqual(wc.close("it", world=self.w).question, "Close Spotify, Spotify Premium?")
        self.w.fg = 100                 # Brave: the tab he looks at, never all of them
        self.assertIn("tab in Brave?", wc.close("it", world=self.w).question)

    def test_the_other_one(self):
        self.w.add_app(301, 31, "notepad.exe", "todo.txt - Notepad")
        self.w.add_app(302, 31, "notepad.exe", "cv.txt - Notepad")
        self.w.fg = 302
        c = wc.close("other", world=self.w)
        c.resume()
        self.assertEqual(self.w.closed, [301])
        # Right after closing one of two folders, the other folder, whatever is in front.
        self.w.add_app(401, 40, "explorer.exe", "Pictures", cls="CabinetWClass")
        wc.close("folder", "downloads", world=self.w).resume()
        self.assertEqual(wc.close("other", world=self.w).question,
                         "Close the Pictures folder?")
        self.w.fg = 100
        self.w.t += 1000
        self.assertIsInstance(wc.close("other", world=self.w), tools.Question)

    def test_everything_asks_with_its_own_kind(self):
        self.w.wins = [x for x in self.w.wins if x[0] != 900]
        c = wc.close("all", "windows", world=self.w)
        self.assertEqual(c.kind, "close_all")
        self.assertEqual(c.question, "Close all 5 windows (Brave, Spotify, the "
                                     "Downloads folder, game-win64-shipping)?")
        c.resume()                              # never Jarvis or a window it can't name
        self.assertEqual(self.w.closed, [100, 200, 300, 400, 500])

    def test_all_tabs(self):
        c = wc.close("all", "tabs", world=self.w)
        self.assertEqual((c.kind, c.question), ("close_all", "Close all 6 tabs in Brave?"))
        c.resume()
        self.assertEqual(self.w.closed, [100, 200])

    def test_a_stop_signal_ends_it_between_two_windows(self):
        """Control mode's "terminate". Without a signal, as normal Jarvis calls it, all go."""
        self.w.wins = [x for x in self.w.wins if x[0] != 900]
        stop, real = threading.Event(), self.w.post_close

        def close(h):
            real(h)
            if len(self.w.closed) == 2:
                stop.set()
        self.w.post_close = close
        said = wc.close("all", "windows", world=self.w).resume(cancel=stop)
        self.assertEqual(self.w.closed, [100, 200])
        self.assertIn("Closed 2 windows.", said)
        self.assertIn("Left alone:", said)
        c = wc.close("several", world=self.w, things=[["folder", "downloads"], ["app", "spotify"]])
        n = len(self.w.closed)
        c.resume(cancel=stop)
        self.assertEqual(len(self.w.closed), n)          # it was set before the first one
        self.w.post_close = real
        c.resume()
        self.assertGreater(len(self.w.closed), n)

    def test_closes_all(self):
        for said in ("close everything", "close all my tabs", "quit all apps",
                     "sab band karo"):
            self.assertTrue(wc.closes_all(said), said)
        for said in ("close Spotify", "close all folders", "play all songs"):
            self.assertFalse(wc.closes_all(said), said)

    def test_a_close_that_names_nothing(self):
        for said in ("close it", "close this", "close that", "close the window",
                     "close window", "quit this app", "shut the window please", "band karo",
                     "yeh window band karo", "yeah, close it down", "close the windows",
                     "close this and open Spotify", "close the other window", "kill it"):
            self.assertTrue(wc.bare_close(said), said)
        for said in ("close calculator", "close the downloads folder", "close Spotify",
                     "close this tab", "close this calculator window", "Notepad close karo",
                     "close Notepad and open it again", "open the window", ""):
            self.assertFalse(wc.bare_close(said), said)

    def go(self, w, tool, args, change=None):
        """The open command starts, the world changes, it ends."""
        wc.note_start(tool, args, w)
        if change:
            change()
        wc.note_done(tool, args, w)

    def fresh(self):
        self.addCleanup(setattr, wc, "_start", None)
        wc._start = None

    def test_no_open_command_lately_the_front_window_goes_without_a_question(self):
        w = self.w
        self.fresh()
        w.add_app(301, 31, "notepad.exe", "todo.txt - Notepad")
        w.fg = 301
        self.assertTrue(wc.is_his_last(w))
        w.fg = 0
        self.assertFalse(wc.is_his_last(w))              # nothing in front

    def test_after_an_open_command_only_what_is_new_goes(self):
        w = self.w
        self.fresh()
        w.add_app(301, 31, "notepad.exe", "todo.txt - Notepad")
        w.add_app(302, 32, "excel.exe", "Marks.xlsx - Excel")
        w.fg = 302
        self.go(w, "open_app", {"name": "Notepad"})      # nothing new yet: ask
        self.assertFalse(wc.is_his_last(w))
        w.fg = 301                                        # an old window in front
        self.assertFalse(wc.is_his_last(w))
        w.add_app(303, 33, "calc.exe", "Calculator")      # a new one comes up in front
        w.fg = 303
        self.assertTrue(wc.is_his_last(w))
        w.t += 31                                         # 30 s on: back to the plain rule
        w.fg = 301
        self.assertTrue(wc.is_his_last(w))

    def test_still_running_counts_as_lately(self):
        w = self.w
        self.fresh()
        w.add_app(301, 31, "notepad.exe", "todo.txt - Notepad")
        w.fg = 301
        wc.note_start("open_app", {"name": "Excel"}, w)
        w.t += 100                                        # long ago, but it never ended
        self.assertFalse(wc.is_his_last(w))
        wc.note_done("open_app", {"name": "Excel"}, w)
        w.t += 31
        self.assertTrue(wc.is_his_last(w))

    def test_a_failed_open_changes_nothing(self):
        w = self.w
        self.fresh()
        w.add_app(301, 31, "notepad.exe", "todo.txt - Notepad")
        w.fg = 301
        wc.note_start("open_app", {"name": "Calculator"}, w)
        wc.note_done("open_app", {"name": "Calculator"}, w, ok=False)
        self.assertTrue(wc.is_his_last(w))

    def test_other_tools_are_not_open_commands(self):
        w = self.w
        self.fresh()
        w.add_app(301, 31, "notepad.exe", "todo.txt - Notepad")
        w.fg = 301
        for tool, args in (("volume", {}), ("media", {}), ("window", {"action": "minimize"})):
            wc.note_start(tool, args, w)
            self.assertIsNone(wc._start, tool)
        wc.note_start("steps", {"steps": [{"tool": "volume", "args": {}},
                                          {"tool": "open_app", "args": {"name": "x"}}]}, w)
        self.assertIsNotNone(wc._start)

    def test_unreadable_list_asks(self):
        w = self.w
        self.fresh()
        w.add_app(301, 31, "notepad.exe", "todo.txt - Notepad")
        w.fg = 301
        w.windows = lambda: (_ for _ in ()).throw(RuntimeError("no"))
        wc.note_start("open_app", {"name": "Calculator"}, w)
        del w.windows
        w.add_app(303, 33, "calc.exe", "Calculator")
        w.fg = 303
        self.assertFalse(wc.is_his_last(w))              # even a new window: unreadable

    def test_a_tab_is_new_by_its_id_not_its_title(self):
        w = self.w
        self.fresh()
        win = FakeWin(303, "Exam form - Brave")
        w._tabs = [entry(win, "Exam form", showing=True), entry(win, "Lofi - YouTube")]
        w.add_app(303, 33, "brave.exe", "Exam form - Brave")
        w.fg = 303
        self.go(w, "youtube_play", {"query": "lofi"}, lambda: w.select(w._tabs[1]["tab"]))
        self.assertFalse(wc.is_his_last(w))              # the Lofi tab was there before
        w._tabs.append(entry(win, "Brand new", showing=False))
        w.select(w._tabs[2]["tab"])
        self.assertTrue(wc.is_his_last(w))               # a tab with a new id
        w._tabs[2]["tab"].Name = "Renamed"
        w._tabs[2]["name"] = w._tabs[2]["title"] = "Renamed"
        self.assertTrue(wc.is_his_last(w))               # still that tab
        w.select(w._tabs[0]["tab"])
        w._tabs[0]["name"] = w._tabs[0]["title"] = "Exam form (2)"
        self.assertFalse(wc.is_his_last(w))              # a changed title is not a new tab

    def test_no_tab_ids_means_ask(self):
        w = self.w
        self.fresh()
        win = FakeWin(303, "x - Brave")
        w._tabs = [entry(win, "Exam form", showing=True)]
        w.add_app(303, 33, "brave.exe", "x - Brave")
        w.fg = 303
        w.tab_id = lambda tab: None
        self.go(w, "youtube_play", {"query": "lofi"})
        w._tabs.append(entry(win, "Lofi - YouTube"))
        w.select(w._tabs[1]["tab"])
        self.assertFalse(wc.is_his_last(w))

    def test_an_empty_tab_list_is_unreadable(self):
        w = self.w
        self.fresh()
        win = FakeWin(303, "x - Brave")
        w._tabs = []                                      # brave_tabs swallows errors: empty
        w.add_app(303, 33, "brave.exe", "x - Brave")
        w.fg = 303
        self.go(w, "youtube_play", {"query": "lofi"})
        w._tabs.append(entry(win, "Lofi - YouTube", showing=True))
        self.assertFalse(wc.is_his_last(w))              # the snapshot could not be trusted
        w.tabs = lambda: (_ for _ in ()).throw(RuntimeError("no"))
        self.assertFalse(wc.is_his_last(w))              # unreadable now too
        rec = wc.front_start(w)
        time.sleep(0.3)
        self.assertFalse(rec["ok"])                       # no record: the close reads it later

    def test_front_start_and_front_moved(self):
        w = self.w
        w.add_app(301, 31, "notepad.exe", "todo.txt - Notepad")
        w.add_app(302, 32, "excel.exe", "Marks.xlsx - Excel")
        w.fg = 301
        rec = wc.front_start(w)
        for _ in range(100):
            if rec["ok"]:
                break
            time.sleep(0.01)
        self.assertEqual((rec["ok"], rec["hwnd"], rec["exe"]), (True, 301, "notepad.exe"))
        self.assertEqual(wc.front_moved(rec, w), "")                 # unchanged
        w.fg = 302
        self.assertEqual(wc.front_moved(rec, w), "Marks.xlsx - Excel")
        self.assertEqual(wc.front_moved({"ok": False}, w), "")       # no record: no opinion
        self.assertEqual(wc.front_moved(None, w), "")
        w.fg = 0
        self.assertEqual(wc.front_moved(rec, w), "another window")   # unreadable now: ask

    def test_front_record_failed(self):
        w = self.w
        w.fg = 0
        rec = wc.front_start(w)
        time.sleep(0.1)
        self.assertFalse(rec["ok"])

    def test_brave_tab_changed_since_the_start_asks(self):
        w = self.w
        win = FakeWin(303, "Exam form - Brave")
        w._tabs = [entry(win, "Exam form", showing=True), entry(win, "Lofi - YouTube")]
        w.add_app(303, 33, "brave.exe", "Exam form - Brave")
        w.fg = 303
        rec = dict(wc._read_front(w), ok=True)
        self.assertIsNotNone(rec["tab"])
        self.assertEqual(wc.front_moved(rec, w), "")
        w.select(w._tabs[1]["tab"])
        self.assertNotEqual(wc.front_moved(rec, w), "")              # same window, other tab
        w.tab_id = lambda tab: None
        with self.assertRaises(ValueError):                          # no tab ids: no record
            wc._read_front(w)

    def test_a_vague_close_asks_for_a_browser_a_terminal_or_a_game(self):
        w = self.w
        self.fresh()
        win = FakeWin(303, "x - Brave")
        w._tabs = [entry(win, "Exam form", showing=True)]
        w.add_app(303, 33, "brave.exe", "x - Brave")
        w.add_app(304, 34, "windowsterminal.exe", "PowerShell")
        w.add_app(305, 35, "notepad.exe", "todo.txt - Notepad")
        for hwnd in (303, 304):
            w.fg = hwnd
            for said in ("close it", "close this", "band karo"):
                self.assertFalse(wc.is_his_last(w, said), (hwnd, said))
            for said in ("close this tab", "close this window", ""):
                self.assertTrue(wc.is_his_last(w, said), (hwnd, said))
        w.fg = 305
        self.assertTrue(wc.is_his_last(w, "close it"))
        w.game = "Elden Ring"
        self.assertFalse(wc.is_his_last(w, "close it"))
        self.assertTrue(wc.is_his_last(w, "close this window"))

    def test_vague_close_words(self):
        for said in ("close it", "close this", "close that", "band karo", "kill it"):
            self.assertTrue(wc.vague_close(said), said)
        for said in ("close this tab", "close the window", "yeh window band karo",
                     "close notepad", "close this app"):
            self.assertFalse(wc.vague_close(said), said)

    def test_never_the_desktop_the_taskbar_or_second_brain(self):
        w = self.w
        w.add_app(501, 51, "explorer.exe", "Program Manager", cls="Progman")
        w.add_app(502, 52, "explorer.exe", "", cls="Shell_TrayWnd")
        w.add_app(503, 53, "pythonw.exe", "Second Brain")
        w.add_app(504, 54, "electron.exe", "Second Brain - notes")
        for hwnd in (501, 502, 503, 504):
            w.fg = hwnd
            out = wc.close("it", "", world=w)
            self.assertIsInstance(out, str, hwnd)         # said, not asked
        self.assertIn("Second Brain", wc.close("it", "", world=w))
        self.assertEqual(w.closed, [])

    def test_the_recheck_is_the_window_and_tab_decided_on(self):
        w = self.w
        win = FakeWin(303, "Exam form - Brave")
        w._tabs = [entry(win, "Exam form", showing=True), entry(win, "Lofi - YouTube")]
        w.add_app(303, 33, "brave.exe", "Exam form - Brave")
        w.add_app(304, 34, "notepad.exe", "todo.txt - Notepad")
        w.fg = 303
        c = wc.close("it", "", world=w)
        self.assertTrue(c.recheck())
        w.select(w._tabs[1]["tab"])
        self.assertFalse(c.recheck())                     # another tab
        w.select(w._tabs[0]["tab"])
        self.assertTrue(c.recheck())
        w.fg = 304
        self.assertFalse(c.recheck())                     # another window

    def test_the_old_names_still_work(self):
        wc.note_failed("open_app", {"name": "x"}, self.w)
        wc.note_done("volume", {}, self.w)

    def test_the_other_one_right_after_a_close(self):
        w = self.w
        w.add_app(401, 40, "explorer.exe", "Pictures", cls="CabinetWClass")
        with mock.patch.object(wc, "WORLD", w):
            wc.close("folder", "downloads").resume()
            self.assertFalse(wc.bare_close("close the other one"))
            w.t += 1000
            self.assertTrue(wc.bare_close("close the other one"))

    def test_what_ends_a_call(self):
        for app, question in (("Zoom", "Close this Zoom window?"),
                              ("ms-teams", "Close Teams?"),
                              ("WhatsApp.Root", "Close Notepad and WhatsApp?"),
                              ("msedgewebview2", "Close WhatsApp?"),
                              ("brave", 'Close the "Meet" tab in Brave?'),
                              ("brave", "Close this tab?"), ("Zoom", "Close this window?")):
            self.assertTrue(wc.ends_call(app, question), (app, question))
        for app, question in (("Zoom", "Close Calculator?"),
                              ("Zoom", 'Close the "News" tab in Brave?'),
                              ("msedgewebview2", "Close the Downloads folder?"),
                              (None, "Close Zoom?")):
            self.assertFalse(wc.ends_call(app, question), (app, question))

    def test_several_things(self):
        self.w.add_app(301, 31, "notepad.exe", "todo.txt - Notepad")
        c = wc.close("several", things=[["app", "notepad"], ["folder", "downloads"],
                                        ["app", "discord"]], world=self.w)
        self.assertEqual((c.kind, c.question),
                         ("close", "Close Notepad and the Downloads folder?"))
        self.assertEqual(c.resume(), "Closed Notepad. Closed the Downloads folder. "
                                     "I don't see Discord open.")

    def test_unsaved_work_is_left_to_the_app(self):
        """Its own "Save changes?" stays up: one WM_CLOSE, no key, nothing else."""
        self.w.add_app(301, 31, "notepad.exe", "todo.txt - Notepad")
        self.w.close_works = False
        self.assertIn("asking you something",
                      wc.close("app", "notepad", world=self.w).resume())
        self.assertEqual((self.w.closed, self.w.pressed), ([301], []))

    def test_this_window(self):
        self.w.fg = 300
        c = wc.close("app", "", world=self.w)
        self.assertEqual(c.question, "Close this Spotify window?")
        c.resume()
        self.assertEqual(self.w.closed, [300])

    def test_not_open(self):
        out = wc.close("app", "discord", world=self.w)
        self.assertEqual(out, "I don't see Discord open.")

    def test_open_only_as_a_tab(self):
        c = wc.close("app", "chatgpt", world=self.w)
        self.assertIsInstance(c, tools.Confirm)
        self.assertIn("ChatGPT", c.question)
        self.assertIn("tab", c.question)

    def test_plan_label(self):
        with mock.patch.object(wc, "WORLD", self.w):
            p = wc.plan("close_thing", {"what": "app", "app": "spotify"})
            self.assertEqual(p.label, "Close  ·  spotify")
            self.assertIsInstance(p.run(), tools.Confirm)


class PressKey(unittest.TestCase):
    def setUp(self):
        self.w = FakeWorld(fg=300)
        self.w.add_app(300, 30, "spotify.exe", "Spotify")

    def test_presses_on_the_window_in_front(self):
        self.assertEqual(wc.press("f", world=self.w), "Pressed F.")
        self.assertEqual(self.w.pressed, [(300, (), "f", 1)])

    def test_named_keys_and_times(self):
        self.assertEqual(wc.press("right", 2, world=self.w), "Pressed the right arrow 2 times.")
        wc.press("esc", world=self.w)
        wc.press("space", world=self.w)
        wc.press("f5", world=self.w)
        wc.press("ctrl+t", world=self.w)
        self.assertEqual(self.w.pressed[1:], [(300, (), "esc", 1), (300, (), "space", 1),
                                              (300, (), "f5", 1), (300, ("ctrl",), "t", 1)])

    def test_times_clamped(self):
        wc.press("j", 50, world=self.w)
        wc.press("j", 0, world=self.w)
        self.assertEqual([p[3] for p in self.w.pressed], [10, 1])

    def test_refused_keys(self):
        for key in ("ctrl+enter", "delete", "backspace", "win", "insert", "ctrl+w",
                    "alt+f4", "ctrl+v", "ctrl+s", "ctrl+x", "ctrl+q", "ctrl+p"):
            out = wc.press(key, world=self.w)
            self.assertTrue(out.startswith("I "), (key, out))
        self.assertEqual(self.w.pressed, [])
        self.assertIn("deletes", wc.press("backspace", world=self.w))

    def test_enter_goes_to_typers_rules(self):
        # Design note: "if I am asking it to press Enter, it's not doing that".
        self.w.press_enter = lambda times: f"enter x{times}"
        self.assertEqual(wc.press("enter", 2, world=self.w), "enter x2")
        self.w.game = "Counter-Strike 2"
        self.assertIn("game", wc.press("enter", world=self.w))

    def test_never_while_a_game_runs(self):
        self.w.game = "Counter-Strike 2"
        self.assertIn("game", wc.press("f", world=self.w))
        self.assertEqual(self.w.pressed, [])

    def test_no_window_desktop_or_own(self):
        self.w.fg = 0
        self.assertIn("no window", wc.press("f", world=self.w))
        self.w.add_app(1, 2, "explorer.exe", "", cls="Progman")
        self.w.fg = 1
        self.assertIn("desktop", wc.press("f", world=self.w))
        self.w.add_app(5, 4242, "pythonw.exe", "Jarvis")
        self.w.fg = 5
        self.assertIn("my own window", wc.press("f", world=self.w))
        self.assertEqual(self.w.pressed, [])

    def test_window_changes_midway(self):
        def press(hwnd, mods, key, times):
            raise RuntimeError("The app isn't in front any more, so I stopped.")
        self.w.press = press
        self.assertIn("isn't in front", wc.press("f", 3, world=self.w))

    def test_plan_runs_with_no_question(self):
        with mock.patch.object(wc, "WORLD", self.w):
            p = wc.plan("press_key", {"key": "right", "times": 2})
            self.assertIsNone(p.ask)
            self.assertIn("right arrow", p.label)
            out = p.run()
        self.assertEqual(out, "Pressed the right arrow 2 times.")
        self.assertEqual(self.w.pressed, [(300, (), "right", 2)])

    def test_labels(self):
        self.assertEqual(wc.key_label("ctrl+shift+t"), "Ctrl+Shift+T")
        self.assertEqual(wc.key_label("esc"), "Escape")
        self.assertEqual(wc.key_label("k"), "K")


class Registration(unittest.TestCase):
    def test_extras_order(self):
        m = extras.MODULES
        i = m.index("wincontrol")
        self.assertEqual(m[i - 1], "scroll")
        for later in ("labels", "typer", "mediaextra", "fastlane"):
            self.assertLess(i, m.index(later), later)

    def test_catalog(self):
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.wincontrol"], wc.ACTIONS)
        cards = {c["action"] for c in wc.COMMANDS}
        self.assertEqual(cards, set(wc.ACTIONS))
        self.assertTrue(set(wc.ACTIONS) <= catalog.all_actions())
        for c in wc.COMMANDS:
            self.assertIsNotNone(catalog.clean(c), c)
            for s in [c["does"], c["title"], *c["say"], *c["notes"]]:
                self.assertNotIn("—", s)
                self.assertNotIn("–", s)

    def test_card_phrases_really_match(self):
        wc.enable()
        self.addCleanup(wc.disable)
        with mock.patch.object(wc, "_labels_showing", lambda: False):
            for c in wc.COMMANDS:
                for p in c["say"]:
                    got = wc.match(p)
                    self.assertEqual(got and got[0], c["action"], p)

    def test_router_sends_them_here(self):
        wc.enable()
        self.addCleanup(wc.disable)
        with mock.patch.object(extras, "_on", True), \
                mock.patch.object(wc, "_labels_showing", lambda: False):
            for text, action in (("press f", "press_key"), ("close this tab", "close_thing"),
                                 ("Play the jiyein kyu tab", "tab_switch"),
                                 ("Open 2nd last tab in fullscreen", "tab_switch"),
                                 ("close Spotify", "close_thing")):
                got = extras.match(text, None)
                self.assertEqual(got and got[0], action, text)
            self.assertIs(extras.owner_of("press_key"), wc)
            self.assertIsNotNone(extras.plan("press_key", {"key": "f", "times": 1}))

    def test_not_blocked_from_telegram(self):
        from jarvis import apphooks
        self.assertFalse(set(wc.ACTIONS) & set(apphooks.PHONE_BLOCKED))


if __name__ == "__main__":
    unittest.main()
