"""jarvis.livestate and the three general tools (browser, window_ctl, keys), cloud_brain's
state block, and the veto policy after a sure wake (rebuild 2026-11-27, parts A and B).
Fakes only: never the owner's real Brave, windows, keyboard or Claude."""
from __future__ import annotations

import tempfile
import time
import unittest
from unittest import mock

from jarvis import livestate, sites, tools, wincontrol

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


class SnapshotTest(Base):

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


class ToolsPlanTest(Base):
    def tools(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {"browser": ""}}
        return t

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


# ---- part B: fewer vetoes after a sure wake --------------------------------------------

if __name__ == "__main__":
    unittest.main()
