"""jarvis.livestate and the three general tools (browser, window_ctl, keys), cloud_brain's
state block, and the veto policy after a sure wake (rebuild 2026-11-27, parts A and B).
Fakes only: never the owner's real Brave, windows, keyboard or Claude."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import brain, cloud_brain, credit, livestate, sites, tools, wincontrol

try:
    from tests.test_wincontrol import FakeWin, FakeWorld
except ImportError:                                  # run from inside tests/
    from test_wincontrol import FakeWin, FakeWorld


class Tab:
    def __init__(self, name, rid=None):
        self.Name = name
        self.rid = rid


def entry(win, name, rid, site=None, showing=False, audible=False):
    return {"win": win, "tab": Tab(name, rid), "name": name, "title": sites.clean(name),
            "site": site, "audible": audible, "showing": showing}


class FakeLS(livestate._World):
    """livestate's world: windows and tabs from lists, the window actions recorded."""

    def __init__(self, wc: FakeWorld):
        super().__init__()
        self.wc = wc
        self.ex = {}
        self.owners = {}
        self.mini = set()
        self.names, self.asked = {}, []          # what the accessibility name says; else the title
        self.scr = {}
        self.delay = 0.0
        self.did = []

    def windows(self):
        return list(self.wc.wins)

    def foreground(self):
        return self.wc.fg

    def own_pid(self):
        return self.wc.me

    def exe_of(self, pid):
        return self.wc.exes.get(pid, "")

    def name_of(self, hwnd):
        self.asked.append(hwnd)
        return self.names.get(hwnd, next((t for h, _, t in self.wc.wins if h == hwnd), ""))

    def class_name(self, hwnd):
        return self.wc.classes.get(hwnd, "Chrome_WidgetWin_1")

    def ex_style(self, hwnd):
        return self.ex.get(hwnd, 0)

    def owner(self, hwnd):
        return self.owners.get(hwnd, 0)

    def minimized(self, hwnd):
        return hwnd in self.mini

    def screens(self, hwnds):
        return {h: self.scr.get(h) for h in hwnds}

    def fresh_tabs(self, hwnd):
        if self.delay:
            time.sleep(self.delay)
        return [t for t in self.wc.tabs() if t["win"].NativeWindowHandle == hwnd]

    def rid(self, tab):
        return getattr(tab, "rid", None)

    def is_window(self, hwnd):
        return self.wc.is_window(hwnd)

    def pid_of(self, hwnd):
        return self.wc.pid_of(hwnd)

    def show(self, hwnd, cmd):
        self.did.append(("show", hwnd, cmd))

    def bring_up(self, hwnd):
        self.did.append(("up", hwnd))
        self.wc.fg = hwnd
        return True

    def move_to_screen(self, hwnd, number):
        self.did.append(("move", hwnd, number))
        return None


def world():
    """Brave 100 in front (3 tabs), Brave 200 (2 tabs), Spotify, Notepad (minimized),
    Explorer, plus windows that are never listed."""
    w1, w2 = FakeWin(100), FakeWin(200)
    tabs = [
        entry(w1, "Inbox (3) - Gmail", (1, 1), showing=True),
        entry(w1, "Jiyein Kyun | Dum Laga Ke Haisha | Papon - YouTube - Audio playing",
              (1, 2), site="youtube", audible=True),
        entry(w1, "Stranger Things | Netflix", (1, 3), site="netflix"),
        entry(w2, "Think School video - YouTube", (2, 1), site="youtube", showing=True),
        entry(w2, "ChatGPT", (2, 2)),
    ]
    w1.Name = tabs[0]["name"] + " - Brave"
    w2.Name = tabs[3]["name"] + " - Brave"
    wc = FakeWorld(tabs, fg=100)
    wc.add_app(100, 7, "brave.exe", w1.Name)
    wc.add_app(300, 8, "spotify.exe", "Spotify Premium")
    wc.add_app(200, 7, "brave.exe", w2.Name)
    wc.add_app(400, 9, "notepad.exe", "notes.txt - Notepad")
    wc.add_app(500, 10, "explorer.exe", "Downloads", cls="CabinetWClass")
    wc.add_app(600, 7, "brave.exe", "New Private Tab - Brave")          # private: never
    wc.add_app(700, 11, "msedge.exe", "Bank - [InPrivate] - Microsoft Edge")
    wc.add_app(800, wc.me, "python.exe", "Jarvis island")               # Jarvis itself
    wc.add_app(900, 12, "explorer.exe", "Program Manager", cls="Progman")
    wc.add_app(950, 13, "toolwin.exe", "a floating palette")
    ls = FakeLS(wc)
    ls.ex[950] = livestate.WS_EX_TOOLWINDOW
    ls.mini.add(400)
    ls.scr.update({100: 2, 200: 1, 300: 1, 400: 3, 500: 2})
    return wc, ls


class Base(unittest.TestCase):
    def setUp(self):
        livestate.forget()
        self.addCleanup(livestate.forget)
        self.wc, self.ls = world()
        p = mock.patch.object(wincontrol, "WORLD", self.wc)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(livestate, "WORLD", self.ls)
        p.start()
        self.addCleanup(p.stop)

    def snap(self):
        s = livestate.snapshot(self.ls, budget_s=1.0)
        self.assertIsNotNone(s)
        return s.keep()


class SnapshotTest(Base):
    def test_ids_order_and_fields(self):
        s = self.snap()
        self.assertFalse(s.partial)
        self.assertEqual([w.app for w in s.windows],
                         ["Brave", "Spotify", "Brave", "Notepad", "File Explorer"])
        self.assertEqual([w.id for w in s.windows], ["w1", "w2", "w3", "w4", "w5"])
        self.assertTrue(s.windows[0].front)
        self.assertTrue(s.window("w4").minimized)
        self.assertEqual(s.window("w2").screen, 1)
        # Tabs: the front Brave window first, each window's tabs in order.
        self.assertEqual([t.id for t in s.tabs], ["t1", "t2", "t3", "t4", "t5"])
        t2 = s.tab("t2")
        self.assertEqual((t2.site, t2.playing, t2.showing, t2.window, t2.place),
                         ("youtube", True, False, "w1", 2))
        self.assertEqual(s.tab("t4").window, "w3")
        self.assertTrue(s.tab("t1").showing)
        self.assertEqual(s.tab("2"), t2)                   # "2" reads as t2

    def test_private_jarvis_shell_and_tool_windows_left_out(self):
        s = self.snap()
        hwnds = {w.hwnd for w in s.windows}
        for h in (600, 700, 800, 900, 950):
            self.assertNotIn(h, hwnds, h)
        self.assertNotIn("Private", s.text())
        self.assertNotIn("Bank", s.text())

    def test_a_window_whose_accessibility_name_says_private(self):
        wc, ls = self.wc, self.ls
        for hwnd, name in ((801, "Clinic - Brave (Private)"), (802, "Clinic - Google Chrome (Incognito)"),
                           (803, "Clinic - Google Chrome (Inkognito)"), (804, ""), (805, "Private lessons - Google Chrome")):
            wc.add_app(hwnd, 40, "chrome.exe", "Clinic - Google Chrome")
            ls.names[hwnd] = name
        s = livestate.build(ls)
        got = {w.hwnd: w.title for w in s.windows}
        self.assertFalse({801, 802, 803} & set(got))
        self.assertEqual((got[804], got[805]), ("(title hidden)", "Clinic - Google Chrome"))    # can't be read: no title
        ls.asked.clear()
        livestate.build(ls)
        self.assertEqual(ls.asked, [804])                # each window is asked once

    def test_the_tabs_of_a_window_named_private_are_never_read(self):
        self.ls.names[self.wc.wins[0][0]] = "x - Brave (Private)"
        brave = [h for h, _ in livestate.brave_windows(self.ls)]
        self.assertNotIn(self.wc.wins[0][0], brave)

    def test_a_brave_window_whose_tabs_say_private_is_dropped_whole(self):
        w9 = FakeWin(990, "Some page - Brave")
        self.wc._tabs += [entry(w9, "Some page", (9, 1), showing=True),
                          entry(w9, "New Private Tab", (9, 2))]
        self.wc.add_app(990, 7, "brave.exe", "Some page - Brave")
        s = self.snap()
        self.assertFalse(any(t.hwnd == 990 for t in s.tabs))
        self.assertFalse(any(w.hwnd == 990 for w in s.windows))

    def test_text_block(self):
        text = self.snap().text()
        self.assertTrue(text.startswith(livestate.HEADER))
        self.assertIn('t2 "Jiyein Kyun | Dum Laga Ke Haisha | Papon - YouTube" '
                      '(youtube, playing)', text)
        self.assertIn('w4 Notepad "notes.txt - Notepad" (screen 3, minimized)', text)
        self.assertIn("in front", text)
        self.assertNotIn("Audio playing", text)

    def test_text_size_cap_keeps_the_front_and_playing_tabs(self):
        w1 = self.wc._tabs[0]["win"]
        long = "A very long title about nothing in particular that goes on and on " * 2
        for i in range(60):
            self.wc._tabs.insert(1, entry(w1, f"{i} {long}", (5, i)))
        self.wc._tabs.append(entry(FakeWin(200), "Lofi beats - YouTube - Audio playing",
                                   (2, 9), site="youtube", audible=True))
        self.wc._tabs[-1]["win"] = self.wc._tabs[3 + 60]["win"]
        s = self.snap()
        text = s.text()
        self.assertLessEqual(len(text), livestate.TEXT_MAX)
        self.assertIn("Inbox (3) - Gmail", text)           # showing in front
        self.assertIn("Jiyein Kyun", text)                 # playing
        self.assertIn("Lofi beats", text)                  # playing, other window
        self.assertIn("more", text)
        self.assertIn("Windows (front first)", text)
        self.assertEqual(len(s.tabs), 66)

    def test_no_brave(self):
        self.wc.wins = [w for w in self.wc.wins if self.wc.exes[w[1]] != "brave.exe"]
        s = self.snap()
        self.assertEqual(s.tabs, [])
        self.assertIn("Brave isn't open.", s.text())

    def test_time_box_returns_partial(self):
        self.ls.delay = 0.6
        with mock.patch.object(livestate, "_READER", livestate._Reader()):
            t = time.monotonic()
            s = livestate.snapshot(self.ls)                # the real budget, 0.15 s
            took = time.monotonic() - t
            self.assertLess(took, 0.4)
            self.assertIsNotNone(s)
            self.assertTrue(s.partial)
            self.assertEqual(s.tabs, [])
            self.assertEqual(len(s.windows), 5)
            self.assertIn("Brave tabs: not read in time.", s.text())
            # The reader is still stuck on that read: the next look doesn't wait for it.
            t = time.monotonic()
            s2 = livestate.snapshot(self.ls)
            self.assertLess(time.monotonic() - t, 0.3)
            self.assertTrue(s2.partial)
            time.sleep(0.7)                                # let the slow read finish


class ResolveTest(Base):
    def test_resolve_by_runtime_id_after_tabs_moved(self):
        s = self.snap()
        jiyein = self.wc._tabs[1]
        self.wc._tabs.insert(0, self.wc._tabs.pop(1))      # dragged to the front
        hit, why = livestate.resolve_tab("t2", s.id)
        self.assertIs(hit, jiyein)
        self.assertEqual(why, "")

    def test_gone_unknown_stale_and_other_snapshots(self):
        s = self.snap()
        self.wc._tabs.pop(2)                                # Netflix closed
        hit, why = livestate.resolve_tab("t3", s.id)
        self.assertIsNone(hit)
        self.assertIn("isn't open any more", why)
        self.assertIsNone(livestate.resolve_tab("t42", s.id)[0])
        self.assertIsNone(livestate.resolve_tab("t1", "s-nope")[0])
        with mock.patch.object(livestate, "now", lambda: s.at + livestate.MAX_AGE_S + 1):
            hit, why = livestate.resolve_tab("t1", s.id)
            self.assertIsNone(hit)
            self.assertEqual(why, livestate.STALE)

    def test_resolve_window(self):
        s = self.snap()
        w, why = livestate.resolve_window("w2", s.id)
        self.assertEqual((w.app, w.hwnd), ("Spotify", 300))
        self.wc.wins = [x for x in self.wc.wins if x[0] != 300]
        w, why = livestate.resolve_window("w2", s.id)
        self.assertIsNone(w)
        self.assertIn("Spotify isn't open", why)
        self.wc.pids[400] = 99                              # the handle now another app's
        self.assertIsNone(livestate.resolve_window("w4", s.id)[0])


class BrowserOpTest(Base):
    def test_switch_by_id(self):
        s = self.snap()
        out = livestate.browser_op("switch", "t4", snap=s.id)   # showing in window 200
        self.assertEqual(out, 'Switched to the "Think School video - YouTube" tab.')
        self.assertEqual(self.wc.selected, [])                  # only Brave brought up
        self.assertEqual(self.wc.fg, 200)
        out = livestate.browser_op("switch", "t3", snap=s.id)
        self.assertEqual(self.wc.selected, ["Stranger Things | Netflix"])
        self.assertEqual(self.wc.fg, 100)

    def test_switch_by_name_without_an_id(self):
        out = livestate.browser_op("switch", query="jiyein kyu")
        self.assertIn("Jiyein Kyun", out)

    def test_close_asks_and_presses_ctrl_w_after_the_ok(self):
        s = self.snap()
        got = livestate.browser_op("close", "t5", snap=s.id)
        self.assertIsInstance(got, tools.Confirm)
        self.assertEqual(got.kind, "close")
        self.assertEqual(self.wc.pressed, [])               # nothing before his OK
        self.assertIn("ChatGPT", got.question)
        self.assertEqual(got.resume(), 'Closed the "ChatGPT" tab.')
        self.assertEqual(self.wc.pressed, [(200, ("ctrl",), "w", 1)])

    def test_reload_back_forward(self):
        s = self.snap()
        self.assertIn("Reloaded", livestate.browser_op("reload", "t3", snap=s.id))
        self.assertEqual(self.wc.pressed[-1], (100, (), "f5", 1))
        livestate.browser_op("back", "t3", snap=s.id)
        self.assertEqual(self.wc.pressed[-1], (100, ("alt",), "left", 1))
        livestate.browser_op("forward", snap=s.id)          # the tab showing
        self.assertEqual(self.wc.pressed[-1], (100, ("alt",), "right", 1))

    def test_full_screen_uses_the_sites_own(self):
        s = self.snap()
        livestate.browser_op("full_screen", "t3", snap=s.id)
        self.assertEqual(self.wc.full, ["netflix"])
        livestate.browser_op("full_screen", "t5", snap=s.id)
        self.assertEqual(self.wc.full[-1], None)            # Brave's own (F11)

    def test_navigate_new_tab_and_refusals(self):
        s = self.snap()
        opened, sent = [], []

        def nav(win, tab, url, site):
            sent.append((tab.Name, url, site))
            return True
        search = lambda q: "https://www.google.com/search?q=" + q.replace(" ", "+")
        # ChatGPT's title names no site: the site its address shows now goes to
        # navigate_tab (which only sends a tab that is on the site it is told).
        out = livestate.browser_op("navigate", "t5", "reddit.com", snap=s.id,
                                   opener=opened.append, navigator=nav, search_url=search,
                                   url_of=lambda win: "https://chatgpt.com/")
        self.assertEqual(sent, [("ChatGPT", "https://reddit.com",
                                 sites.of_url("https://chatgpt.com/"))])
        self.assertIn("reddit.com", out)
        # A tab of a known site: its own site, no address read.
        livestate.browser_op("navigate", "t2", "https://www.youtube.com/watch?v=x",
                             snap=s.id, navigator=nav, url_of=lambda win: 1 / 0)
        self.assertEqual(sent[-1][2], "youtube")
        # The tab can't be used safely: a new tab instead.
        out = livestate.browser_op("navigate", "t5", "https://example.com/x", snap=s.id,
                                   opener=opened.append, navigator=lambda *a: False,
                                   url_of=lambda win: "")
        self.assertEqual(opened, ["https://example.com/x"])
        livestate.browser_op("new_tab", query="cricket score", opener=opened.append,
                             search_url=search)
        self.assertEqual(opened[-1], "https://www.google.com/search?q=cricket+score")
        livestate.browser_op("new_tab", url="cricket score", opener=opened.append,
                             search_url=search)            # words, not an address
        self.assertEqual(opened[-1], "https://www.google.com/search?q=cricket+score")
        for bad in ("javascript:alert(1)", "file:///C:/x", "brave://settings"):
            self.assertEqual(livestate.browser_op("new_tab", url=bad, query="x",
                                                  opener=opened.append),
                             "I won't open that kind of address.", bad)

    def test_stale_id_does_nothing(self):
        s = self.snap()
        with mock.patch.object(livestate, "now", lambda: s.at + 120):
            self.assertEqual(livestate.browser_op("switch", "t2", snap=s.id),
                             livestate.STALE)
        self.assertEqual(self.wc.selected, [])


class WindowOpTest(Base):
    def test_focus_minimize_maximize_move(self):
        s = self.snap()
        self.assertEqual(livestate.window_op("focus", "w2", snap=s.id), "Brought up Spotify.")
        self.assertEqual(livestate.window_op("minimize", "w2", snap=s.id),
                         "Minimized Spotify.")
        self.assertIn(("show", 300, 6), self.ls.did)
        livestate.window_op("maximize", "w4", snap=s.id)
        self.assertIn(("show", 400, 3), self.ls.did)
        self.assertEqual(livestate.window_op("move", "w4", 3, snap=s.id),
                         "Moved Notepad to screen 3.")
        self.assertIn(("move", 400, 3), self.ls.did)
        self.assertIn("Which screen", livestate.window_op("move", "w4", None, snap=s.id))

    def test_close_confirms_and_refuses_games(self):
        s = self.snap()
        got = livestate.window_op("close", "w2", snap=s.id)
        self.assertIsInstance(got, tools.Confirm)
        self.assertEqual((got.kind, got.question), ("close", "Close Spotify?"))
        self.assertEqual(self.wc.closed, [])
        self.assertEqual(got.resume(), "Closed Spotify.")
        self.assertEqual(self.wc.closed, [300])
        folder = livestate.window_op("close", "w5", snap=s.id)     # 2026-12-22
        self.assertIsInstance(folder, tools.Confirm)
        self.assertIn("all its tabs", livestate.window_op("close", "w1", snap=s.id).question)
        self.wc.game = "Cities: Skylines II"
        self.wc.add_app(1200, 30, "cities2.exe", "Cities: Skylines II")
        s = self.snap()
        game = next(w.id for w in s.windows if w.hwnd == 1200)
        self.assertEqual(livestate.window_op("close", game, snap=s.id), wincontrol.NO_GAME)

    def test_no_id_is_the_window_in_front(self):
        self.wc.fg = 300
        self.assertEqual(livestate.window_op("minimize"), "Minimized Spotify.")


class ToolsPlanTest(Base):
    def tools(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {"browser": ""}}
        return t

    def test_specs_validate_and_snap_is_hidden_from_claude(self):
        args = tools.validate("browser", {"op": "switch", "tab_id": "t2", "snap": "s9"})
        self.assertEqual(args, {"op": "switch", "tab_id": "t2", "snap": "s9"})
        with self.assertRaises(tools.ToolError):
            tools.validate("browser", {"op": "explode"})
        self.assertEqual(tools.validate("keys", {"keys": "f", "times": 50})["times"], 10)
        claude = {t["name"]: t for t in cloud_brain.claude_tools()}
        for name in ("browser", "window_ctl", "keys"):
            self.assertIn(name, claude)
            self.assertNotIn("snap", claude[name]["input_schema"]["properties"])
        # The local backup brain is never offered them (it never sees the ids).
        names = {b["properties"]["tool"]["const"] for b in brain._schema()["anyOf"]}
        self.assertFalse(names & {"browser", "window_ctl", "keys"})
        self.assertNotIn("- browser(", brain._tool_list())

    def test_browser_plan_runs_the_op(self):
        s = self.snap()
        plan = self.tools().plan("browser", {"op": "switch", "tab_id": "t4", "snap": s.id})
        self.assertIn("Tab", plan.label)
        self.assertIn("Think School", plan.run())

    def test_window_ctl_keeps_its_monitor(self):
        s = self.snap()
        plan = self.tools().plan("window_ctl", {"op": "move", "window_id": "w2",
                                                "monitor": 3, "snap": s.id})
        self.assertIn("screen 3", plan.label)
        self.assertEqual(plan.run(), "Moved Spotify to screen 3.")
        self.assertEqual(self.ls.did[-1], ("move", 300, 3))

    def test_keys(self):
        self.wc.fg = 300
        t = self.tools()
        self.assertEqual(t.plan("keys", {"keys": "Ctrl + Shift + T"}).run(),
                         "Pressed Ctrl+Shift+T.")
        self.assertEqual(self.wc.pressed[-1], (300, ("ctrl", "shift"), "t", 1))
        self.assertEqual(t.plan("keys", {"keys": "Page Down", "times": 3}).run(),
                         "Pressed Page Down 3 times.")
        self.assertEqual(self.wc.pressed[-1], (300, (), "pagedown", 3))
        self.assertEqual(t.plan("keys", {"keys": "Escape"}).run(), "Pressed Escape.")
        n = len(self.wc.pressed)
        for bad in ("Delete", "Win+D", "Alt+F4", "ctrl w"):
            t.plan("keys", {"keys": bad}).run()
        self.assertEqual(len(self.wc.pressed), n)            # none of them pressed
        # Enter goes to typer's Enter rules (design note).
        self.wc.press_enter = lambda times: f"enter x{times}"
        self.assertEqual(t.plan("keys", {"keys": "Enter"}).run(), "enter x1")
        self.wc.game = "CS2"
        self.assertIn("game", t.plan("keys", {"keys": "f"}).run())
        self.assertEqual(len(self.wc.pressed), n)

    def test_key_spec(self):
        for said, want in (("F", "f"), ("ctrl shift t", "ctrl+shift+t"),
                           ("Right Arrow", "right"), ("space bar", "space"),
                           ("Return", "enter"), ("Control+L", "ctrl+l")):
            self.assertEqual(livestate.key_spec(said), want, said)


# ---- cloud_brain: the state block in the request --------------------------------------

_TMP = tempfile.TemporaryDirectory()


class FakeClient:
    def __init__(self, blocks):
        self.blocks = blocks
        self.calls = []
        self.messages = self

    def create(self, **req):
        self.calls.append(req)
        usage = SimpleNamespace(input_tokens=300, output_tokens=30,
                                cache_read_input_tokens=3000, cache_creation_input_tokens=0)
        return SimpleNamespace(content=self.blocks, usage=usage, stop_reason="tool_use")


def tool_use(name, args):
    return SimpleNamespace(type="tool_use", name=name, input=args)


class CloudStateTest(Base):
    def setUp(self):
        super().setUp()
        saved = sys.modules.get("anthropic")
        mod = types.ModuleType("anthropic")
        mod.BadRequestError = type("BadRequest", (Exception,), {})
        sys.modules["anthropic"] = mod
        self.addCleanup(lambda: sys.modules.__setitem__("anthropic", saved) if saved
                        else sys.modules.pop("anthropic", None))
        for p in (mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json"),
                  mock.patch.object(cloud_brain, "_user_env_key", lambda: ""),
                  mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}),
                  mock.patch.object(livestate, "begin",
                                    lambda: livestate.Pending(self.ls, 1.0))):
            p.start()
            self.addCleanup(p.stop)

    def brain(self, blocks):
        c = FakeClient(blocks)
        b = cloud_brain.ClaudeBrain({"port": 0, "claude_model": "claude-haiku-5-5"},
                                    client=c)
        return b, c

    def test_fake_client_brains_never_read_state_by_default(self):
        b, c = self.brain([tool_use("media", {"action": "pause"})])
        self.assertFalse(b.live_state)
        b.decide("pause the video", None)
        self.assertNotIn("Open now", c.calls[0]["messages"][0]["content"])

    def test_state_in_the_request_and_ids_tied_to_it(self):
        b, c = self.brain([tool_use("browser", {"op": "switch", "tab_id": "t2"})])
        b.live_state = True
        tool, args = b.decide("go to the jiyein kyun tab", None)
        content = c.calls[0]["messages"][0]["content"]
        self.assertIn(livestate.HEADER, content)
        self.assertIn('t2 "Jiyein Kyun', content)
        self.assertTrue(content.endswith(cloud_brain.STEPS_NOTE))
        # The cached part never carries the state.
        self.assertNotIn("Open now", c.calls[0]["system"][0]["text"])
        self.assertEqual(tool, "browser")
        snap = livestate.find(args["snap"])
        self.assertIsNotNone(snap)
        self.assertEqual(args, {"op": "switch", "tab_id": "t2", "snap": snap.id})
        out = livestate.browser_op(args["op"], args["tab_id"], snap=args["snap"])
        self.assertIn("Jiyein Kyun", out)

    def test_what_was_read_ahead_is_used_once_and_only_while_fresh(self):
        reads = []

        def begin(world=None, budget_s=0.15):
            reads.append(budget_s)
            return livestate.Pending(self.ls, 1.0)
        b, c = self.brain([tool_use("media", {"action": "pause"})])
        self.assertIsNone(b.look())                     # off: nothing is read
        b.live_state = True
        with mock.patch.object(livestate, "begin", begin):
            b.looked = b.look()
            b.decide("pause the video", None)
            self.assertEqual(reads, [b.LOOK_BUDGET_S])
            self.assertIn(livestate.HEADER, c.calls[0]["messages"][0]["content"])
            b.decide("pause the video", None)           # the next one reads again
            self.assertEqual(len(reads), 2)
            at, pending = b.look()
            b.looked = (at - b.LOOK_MAX_AGE_S - 0.1, pending)
            b.decide("pause the video", None)           # too old: read again
            self.assertEqual(len(reads), 4)

    def test_window_close_from_claude(self):
        b, c = self.brain([tool_use("window_ctl", {"op": "close", "window_id": "w2"})])
        b.live_state = True
        tool, args = b.decide("close spotify", None)
        self.assertEqual((tool, args["op"], args["window_id"]), ("window_ctl", "close", "w2"))
        got = livestate.window_op(args["op"], args["window_id"], snap=args["snap"])
        self.assertIsInstance(got, tools.Confirm)


# ---- part B: fewer vetoes after a sure wake --------------------------------------------

class VetoPolicyTest(unittest.TestCase):
    def check(self, said, tool, args, sure=None, **kw):
        return brain.sanity_check(said, tool, dict(args), None, sure=sure, **kw)

    def test_a_sure_plain_request_is_trusted(self):
        # 26 Nov: Claude minimized Spotify for "Close spotify" and the word list dropped it.
        args = {"action": "minimize", "app": "spotify"}
        self.assertEqual(self.check("Close spotify.", "window", args), ("ignore", {}))
        self.assertEqual(self.check("Close spotify.", "window", args, sure=False),
                         ("ignore", {}))
        self.assertEqual(self.check("Close spotify.", "window", args, sure=True)[0], "window")
        self.assertEqual(self.check("Close spotify.", "window", args, sure=True,
                                    alt="close spotify", second="close spotify")[0],
                         "window")

    def test_a_verbless_short_request(self):
        args = {"app": "brave", "action": "pagedown"}
        self.assertEqual(self.check("PC thing down a notch", "app_control", args),
                         ("ignore", {}))
        self.assertEqual(self.check("PC thing down a notch", "app_control", args,
                                    sure=True)[0], "app_control")

    def test_still_vetoed(self):
        args = {"action": "minimize", "app": "spotify"}
        # Hearings that disagree badly.
        self.assertEqual(self.check("Close spotify.", "window", args, sure=True,
                                    alt="those are pretty good", second="those are pretty "
                                    "good"), ("ignore", {}))
        # Talk to someone else, a TV line, a question, an opinion.
        for said in ("He said close spotify.", "Guys, close spotify.",
                     "Don't forget to subscribe", "why is spotify so loud",
                     "I think spotify is better"):
            self.assertEqual(self.check(said, "window", args, sure=True), ("ignore", {}),
                             said)
        # Playback from words with no request verb (rule 27: "DNF please." on the TV).
        self.assertEqual(self.check("DNF please.", "app_control",
                                    {"app": "youtube", "action": "previous"}, sure=True),
                         ("ignore", {}))
        # The hard tier.
        self.assertEqual(self.check("delete spotify's cache now", "window", args,
                                    sure=True), ("ignore", {}))

    def test_brain_decide_passes_sure_on(self):
        b = brain.Brain.__new__(brain.Brain)
        b.cfg = {}
        seen = {}

        def ask(prompt, text, **kw):
            seen.clear()
            seen.update(kw)
            return "ignore", {}
        b._ask_model = ask
        b.decide("Close spotify.", None, sure=True)
        self.assertIs(seen["sure"], True)
        b.decide("Close spotify.", None)
        self.assertNotIn("sure", seen)                     # old callers: unchanged

    def test_new_tools_need_their_words_without_a_sure_wake(self):
        self.assertEqual(self.check("go to the jiyein kyun tab", "browser",
                                    {"op": "switch", "tab_id": "t2"})[0], "browser")
        self.assertEqual(self.check("press f", "keys", {"keys": "f"})[0], "keys")
        self.assertEqual(self.check("bring up notepad", "window_ctl",
                                    {"op": "focus", "window_id": "w4"})[0], "window_ctl")
        self.assertEqual(self.check("the weather was nice today", "keys", {"keys": "f"}),
                         ("ignore", {}))
        self.assertEqual(self.check("he said go to the tab", "browser",
                                    {"op": "switch", "tab_id": "t2"}, sure=True),
                         ("ignore", {}))

    def test_learned_fix_words_pass(self):
        fake = types.SimpleNamespace(enabled=lambda: True,
                                     taught=lambda t, alt=None: t.strip(" .").lower()
                                     == "openclod")
        args = {"name": "Claude"}
        self.assertEqual(self.check("Wibble wobble.", "open_app", args), ("ignore", {}))
        with mock.patch.dict(sys.modules, {"jarvis.selflearn": fake}), \
                mock.patch("jarvis.selflearn", fake, create=True):
            self.assertTrue(brain.learned_says("OpenClod."))
            self.assertTrue(brain.has_evidence("open_app", "Zzz. OpenClod."))
            self.assertFalse(brain.learned_says("Wibble wobble."))
        broken = types.SimpleNamespace(enabled=lambda: True,
                                       taught=mock.Mock(side_effect=RuntimeError))
        with mock.patch.dict(sys.modules, {"jarvis.selflearn": broken}), \
                mock.patch("jarvis.selflearn", broken, create=True):
            self.assertFalse(brain.learned_says("OpenClod."))   # never raises
        off = types.SimpleNamespace(enabled=lambda: False, taught=lambda *a: True)
        with mock.patch.dict(sys.modules, {"jarvis.selflearn": off}), \
                mock.patch("jarvis.selflearn", off, create=True):
            self.assertFalse(brain.learned_says("OpenClod."))


if __name__ == "__main__":
    unittest.main()
