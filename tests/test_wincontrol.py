"""jarvis.wincontrol: tab_switch, close_thing, press_key. Fakes only: never the owner's
real windows, Brave, keyboard or games."""
from __future__ import annotations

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

    def press(self, hwnd, mods, key, times):
        if hwnd != self.fg:
            raise RuntimeError("The app isn't in front any more, so I stopped.")
        self.pressed.append((hwnd, tuple(mods), key, times))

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
        "youtube naye tab mein kholo", "show me my tabs", "close all tabs",
        "close the other tabs", "close the last tab", "close the door", "close my eyes",
        "close full screen", "exit full screen", "shut down", "shut up", "close numbers",
        "close it", "close that", "quit my job", "awaaz band karo", "numbers band karo",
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
        self.assertEqual(self.w.pressed, [])                # nothing before his OK
        out = c.resume()
        self.assertEqual(self.w.pressed, [(100, ("ctrl",), "w", 1)])
        self.assertIn("Closed", out)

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
        self.assertIn("all its tabs", c.question)

    def test_refusals(self):
        self.assertEqual(wc.close("app", "file explorer", world=self.w), wc.NO_EXPLORER)
        for hwnd, want in ((400, wc.NO_EXPLORER), (600, wc.NO_JARVIS), (700, wc.NO_JARVIS),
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

    def test_never_a_game(self):
        self.w.game = "Cities: Skylines II"
        self.w.fg = 500
        self.assertEqual(wc.close("app", "", world=self.w), wc.NO_GAME)
        self.assertEqual(wc.close("app", "game-win64-shipping", world=self.w),
                         wc.NO_GAME)
        # A known app still closes while a game runs.
        self.assertIsInstance(wc.close("app", "spotify", world=self.w), tools.Confirm)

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
