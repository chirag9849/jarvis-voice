"""The "close it" scenes through the fake world of test_wincontrol: does a bare close go
without a question, or ask? The simple rule: the window or tab in front is closed with no
question, unless an open command started in the last 30 s (or is still running) and that
window or tab already existed when it started. Fakes only."""
from __future__ import annotations

import time
import unittest
from unittest import mock

from jarvis import wincontrol as wc
from tests.test_wincontrol import FakeWin, FakeWorld, entry

GO, ASK = "close", "ask"


def world(front_title="Inbox - Gmail", extra=()):
    """Brave (hwnd 100) with a Gmail tab and an exam-form tab; `extra` more tabs; the
    tab named front_title showing."""
    win = FakeWin(100)
    tabs = [entry(win, "Inbox - Gmail"), entry(win, "My exam form")]
    tabs += [entry(win, n, site=s) for n, s in extra]
    for t in tabs:
        t["showing"] = False
    w = FakeWorld(tabs, fg=100)
    w.add_app(100, 7, "brave.exe", "x - Brave")
    show(w, front_title)
    return w


def show(w, name):
    t = [t for t in w._tabs if t["name"] == name][0]
    w.select(t["tab"])
    w.wins = [(h, p, (f"{name} - Brave" if h == 100 else tt)) for h, p, tt in w.wins]


def new_tab(w, name, site=None, front=True):
    """A tab that did not exist before (a new runtime id), shown unless front=False."""
    t = entry(w._tabs[0]["win"], name, site=site)
    t["showing"] = False
    w._tabs.append(t)
    if front:
        w.select(t["tab"])
        w.wins = [(h, p, (f"{name} - Brave" if h == 100 else tt)) for h, p, tt in w.wins]


class Base(unittest.TestCase):
    def setUp(self):
        wc.enable()
        self.addCleanup(wc.disable)
        self.addCleanup(setattr, wc, "_start", None)
        self.addCleanup(setattr, wc, "_shut", None)
        wc._start = wc._shut = None
        p = mock.patch.object(wc, "_labels_showing", lambda: False)
        p.start()
        self.addCleanup(p.stop)

    def outcome(self, w, said="close it", no_wake=True):
        """What control mode does with the words: app._may_close's rule, then the Confirm
        that wincontrol.close builds. Returns (GO or ASK, Confirm)."""
        if wc.bare_close(said):
            c = wc.close("it", "", world=w)
        else:
            what, app = wc.match(said)[1]["what"], wc.match(said)[1]["app"]
            c = wc.close(what, app, world=w)
        self.assertTrue(hasattr(c, "resume"), c)
        sure = (not no_wake) or wc.is_his_last(w, said) or (
            not wc.unnamed_close(said) and wc.names_it(said, c.question))
        return (GO if sure else ASK), c

    def start(self, w, tool="open_app", name="Excel", **a):
        args = a or {"name": name}
        wc.note_start(tool, args, w)
        return args

    def end(self, w, tool, args, ok=True):
        wc.note_done(tool, args, w, ok=ok)


class Scenes(Base):
    # No open command lately (rule 1a)
    def test_1a_notepad_he_opened_2_min_ago(self):
        w = world()
        w.add_app(303, 33, "notepad.exe", "todo.txt - Notepad")
        w.fg = 303
        got, c = self.outcome(w)
        self.assertEqual(got, GO)
        c.resume()
        self.assertEqual(w.closed, [303])                 # a normal close: it may ask to save
        self.assertEqual(w.pressed, [])
        self.assertIn("Notepad", c.question)              # the box names what is closed

    def test_1a_open_command_30s_ago_is_over(self):
        w = world()
        w.add_app(303, 33, "notepad.exe", "todo.txt - Notepad")
        a = self.start(w)
        self.end(w, "open_app", a)
        w.fg = 303
        self.assertEqual(self.outcome(w)[0], ASK)
        w.sleep(31)
        self.assertEqual(self.outcome(w)[0], GO)

    def test_1a_an_active_tab_of_brave_is_a_vague_close_asks(self):
        w = world()
        self.assertEqual(self.outcome(w)[0], ASK)         # "close it" on a browser tab
        self.assertEqual(self.outcome(w, "close this tab")[0], GO)
        self.assertEqual(self.outcome(w, no_wake=False)[0], GO)   # "Hey Jarvis, close it"

    def test_1a_terminal_and_game_ask_on_a_vague_close(self):
        w = world()
        w.add_app(304, 34, "windowsterminal.exe", "PowerShell")
        w.fg = 304
        self.assertEqual(self.outcome(w)[0], ASK)
        self.assertEqual(self.outcome(w, "close this window")[0], GO)
        w.add_app(305, 35, "notepad.exe", "todo.txt - Notepad")
        w.fg = 305
        self.assertEqual(self.outcome(w)[0], GO)
        w.game = "Elden Ring"
        self.assertEqual(self.outcome(w)[0], ASK)

    # Rule 1b: an open command lately
    def test_1b_youtube_he_goes_to_his_form_tab(self):
        w = world()
        a = self.start(w, name="YouTube")
        new_tab(w, "Lofi - YouTube", "youtube")
        self.end(w, "open_app", a)
        got, c = self.outcome(w, "close this tab")        # the new tab: goes
        self.assertEqual(got, GO)
        show(w, "My exam form")
        self.assertEqual(self.outcome(w)[0], ASK)         # the form existed before
        self.assertEqual(self.outcome(w, "close this tab")[0], ASK)

    def test_1b_new_tab_closes_the_tab_only(self):
        w = world()
        a = self.start(w, name="YouTube")
        new_tab(w, "Lofi - YouTube", "youtube")
        self.end(w, "open_app", a)
        got, c = self.outcome(w, "close this tab")
        self.assertEqual(got, GO)
        c.resume()
        self.assertEqual([p[1:] for p in w.pressed], [(("ctrl",), "w", 1)])
        self.assertEqual(w.closed, [])

    def test_1b_netflix_new_tab(self):
        w = world()
        a = self.start(w, "netflix_open", title="Dark")
        new_tab(w, "Dark | Netflix", "netflix")
        self.end(w, "netflix_open", a)
        self.assertEqual(self.outcome(w, "close this tab")[0], GO)

    def test_1b_a_page_not_up_yet(self):
        w = world("My exam form", extra=[("Lofi - YouTube", "youtube")])
        a = self.start(w, "youtube_play", query="lofi")
        self.end(w, "youtube_play", a)
        self.assertEqual(self.outcome(w)[0], ASK)

    def test_1b_calculator_appears_new_in_front(self):
        w = world()
        a = self.start(w, name="Calculator")
        w.add_app(301, 31, "calc.exe", "Calculator")
        w.fg = 301
        self.end(w, "open_app", a)
        got, c = self.outcome(w)
        self.assertEqual(got, GO)
        c.resume()
        self.assertEqual(w.closed, [301])

    def test_1b_still_starting_asks(self):
        w = world("Inbox - Gmail")
        a = self.start(w, name="Excel")
        w.add_app(301, 31, "excel.exe", "Book1 - Excel")     # not in front yet
        self.end(w, "open_app", a)
        self.assertEqual(self.outcome(w, "close this tab")[0], ASK)

    def test_1b_list_unreadable_asks(self):
        w = world()
        w.add_app(303, 33, "notepad.exe", "todo.txt - Notepad")
        w.fg = 303
        real = w.windows
        w.windows = lambda: (_ for _ in ()).throw(RuntimeError("no"))
        a = self.start(w, name="Calculator")
        w.windows = real
        w.add_app(301, 31, "calc.exe", "Calculator")
        w.fg = 301
        self.end(w, "open_app", a)
        self.assertEqual(self.outcome(w)[0], ASK)

    def test_1b_hanging_read_asks(self):
        w = world()
        w.windows = lambda: (time.sleep(1.0), [])[1]
        t0 = time.monotonic()
        self.start(w, name="Excel")
        self.assertLess(time.monotonic() - t0, 0.8)
        w.windows = lambda: [(301, 31, "Book1 - Excel")]
        w.add_app(301, 31, "excel.exe", "Book1 - Excel")
        w.fg = 301
        self.assertEqual(self.outcome(w)[0], ASK)

    def test_1b_programs_files_folders_new_in_front(self):
        for tool, a, hwnd, exe, title, cls in (
                ("open_app", {"name": "Excel"}, 301, "excel.exe", "Book1 - Excel", None),
                ("open_app", {"name": "Chrome"}, 302, "chrome.exe", "New Tab - Google Chrome", None),
                ("open_place", {"query": "report", "kind": "file"}, 303, "excel.exe",
                 "report.xlsx - Excel", None),
                ("open_place", {"query": "Downloads", "kind": "folder"}, 401, "explorer.exe",
                 "Downloads - File Explorer", "CabinetWClass")):
            wc._start = None
            w = world()
            wc.note_start(tool, a, w)
            w.add_app(hwnd, hwnd - 270, exe, title, **({"cls": cls} if cls else {}))
            w.fg = hwnd
            wc.note_done(tool, a, w)
            got, c = self.outcome(w, "close this window")     # Chrome: a vague close asks
            self.assertEqual(got, GO, tool)
            c.resume()
            self.assertEqual(w.closed, [hwnd])

    def test_1b_his_own_notepad_in_front_while_excel_opens(self):
        w = world()
        w.add_app(303, 33, "notepad.exe", "todo.txt - Notepad")
        a = self.start(w, name="Excel")
        w.add_app(301, 31, "excel.exe", "Book1 - Excel")
        w.fg = 301
        self.end(w, "open_app", a)
        self.assertEqual(self.outcome(w)[0], GO)
        w.fg = 303
        self.assertEqual(self.outcome(w)[0], ASK)

    def test_hey_jarvis_close_it_never_asks(self):
        w = world()
        w.add_app(303, 33, "notepad.exe", "todo.txt - Notepad")
        w.fg = 303
        a = self.start(w, name="Excel")
        got, c = self.outcome(w, no_wake=False)
        self.assertEqual(got, GO)
        c.resume()
        self.assertEqual(w.closed, [303])

    def test_close_by_name_still_names_it(self):
        w = world(extra=[("Lofi - YouTube", "youtube")])
        a = self.start(w, name="YouTube")
        self.end(w, "open_app", a)
        show(w, "My exam form")
        got, c = self.outcome(w, "close YouTube")
        self.assertEqual(got, GO)
        self.assertIn("Lofi", c.question)
        c.resume()
        self.assertEqual(w.selected[-1], "Lofi - YouTube")


class Scenes2(Base):
    """Which windows count as new."""

    def test_essay_in_word_budget_opening(self):
        w = world()
        w.add_app(311, 51, "winword.exe", "essay.docx - Word")
        w.fg = 311
        a = {"query": "the budget", "kind": "file"}
        wc.note_start("open_place", a, w)
        wc.note_done("open_place", a, w)
        self.assertEqual(self.outcome(w)[0], ASK)
        w.add_app(312, 52, "excel.exe", "budget.xlsx - Excel")      # it comes up: it is "it"
        w.fg = 312
        self.assertEqual(self.outcome(w)[0], GO)

    def test_photos_in_front_downloads_opening_then_in_front(self):
        w = world()
        w.add_app(402, 42, "explorer.exe", "Photos - File Explorer", cls="CabinetWClass")
        w.fg = 402
        a = {"query": "Downloads", "kind": "folder"}
        wc.note_start("open_place", a, w)
        wc.note_done("open_place", a, w)
        self.assertEqual(self.outcome(w)[0], ASK)
        w.add_app(401, 41, "explorer.exe", "Downloads - File Explorer", cls="CabinetWClass")
        w.fg = 401
        got, c = self.outcome(w)
        self.assertEqual(got, GO)
        c.resume()
        self.assertEqual(w.closed, [401])                  # Photos stays

    def test_second_workbook(self):
        w = world()
        w.add_app(302, 31, "excel.exe", "Mine.xlsx - Excel")
        a = self.start(w, name="Excel")
        w.add_app(301, 31, "excel.exe", "Book1 - Excel")
        w.fg = 301
        self.end(w, "open_app", a)
        self.assertEqual(self.outcome(w)[0], GO)
        w.fg = 302                                         # he clicks his own workbook
        self.assertEqual(self.outcome(w)[0], ASK)

    def test_close_this_window(self):
        w = world()
        a = self.start(w, name="Excel")
        w.add_app(301, 31, "excel.exe", "Book1 - Excel")
        w.fg = 301
        self.end(w, "open_app", a)
        got, c = self.outcome(w, "close this window")
        self.assertEqual(got, GO)
        c.resume()
        self.assertEqual(w.closed, [301])

    def test_second_tab_with_the_same_title(self):
        w = world(extra=[("Lofi - YouTube", "youtube")])
        a = self.start(w, name="YouTube")
        new_tab(w, "Lofi - YouTube", "youtube")             # the same title, a new tab
        self.end(w, "open_app", a)
        self.assertEqual(self.outcome(w, "close this tab")[0], GO)
        old = [t for t in w._tabs if t["name"] == "Lofi - YouTube"][0]
        w.select(old["tab"])
        self.assertEqual(self.outcome(w, "close this tab")[0], ASK)

    def test_a_changed_title_is_not_a_new_tab(self):
        w = world()
        a = self.start(w, name="YouTube")
        self.end(w, "open_app", a)
        show(w, "My exam form")
        t = [t for t in w._tabs if t["name"] == "My exam form"][0]
        t["name"] = t["title"] = "My exam form (saving...)"
        t["win"].Name = t["name"]
        self.assertEqual(self.outcome(w, "close this tab")[0], ASK)

    def test_no_tab_ids_ask(self):
        w = world()
        w.tab_id = lambda tab: None
        a = self.start(w, name="YouTube")
        new_tab(w, "Lofi - YouTube", "youtube")
        self.end(w, "open_app", a)
        self.assertEqual(self.outcome(w, "close this tab")[0], ASK)

    def test_clicked_notepad_just_before_the_key(self):
        w = world()
        w.add_app(303, 33, "notepad.exe", "todo.txt - Notepad")
        a = self.start(w, name="Excel")
        w.add_app(301, 31, "excel.exe", "Book1 - Excel")
        w.fg = 301
        self.end(w, "open_app", a)
        got, c = self.outcome(w)
        self.assertEqual(got, GO)
        w.fg = 303
        self.assertFalse(c.recheck())                     # control mode then closes nothing
        self.assertEqual(w.closed, [])

    def test_never_the_desktop(self):
        w = world()
        w.add_app(501, 51, "explorer.exe", "Program Manager", cls="Progman")
        w.fg = 501
        self.assertIsInstance(wc.close("it", "", world=w), str)


class Scenes3(Base):
    """The window opened by hand while an open command runs is "new": the simple rule
    closes it (a known limit, design note)."""

    def essay(self, w):
        w.add_app(311, 51, "winword.exe", "essay.docx - Word")

    def test_excel_slow_he_clicks_his_essay_after_30s(self):
        w = world()
        self.essay(w)
        a = self.start(w, name="Excel")
        self.end(w, "open_app", a)
        w.sleep(31)
        w.fg = 311
        self.assertEqual(self.outcome(w)[0], GO)           # long over: the plain rule

    def test_calculator_fails_he_clicks_his_essay(self):
        w = world()
        self.essay(w)
        a = self.start(w, name="Calculator")
        self.end(w, "open_app", a, ok=False)
        w.fg = 311
        self.assertEqual(self.outcome(w)[0], GO)

    def test_the_question_names_program_and_window(self):
        w = world()
        self.essay(w)
        w.fg = 311
        c = wc.close("it", "", world=w)
        self.assertEqual(c.question, "Close Word, essay.docx?")

    def test_the_old_names_are_harmless(self):
        w = world()
        wc.note_front(w)
        wc.note_failed("open_app", {"name": "x"}, w)
        wc.note_done("volume", {}, w)


class RealThread(unittest.TestCase):
    def test_the_snapshot_runs_on_its_own_thread(self):
        w = world()
        names = []
        real = w.windows
        w.windows = lambda: (names.append(__import__("threading").current_thread().name),
                             real())[1]
        wc.note_start("open_app", {"name": "Excel"}, w)
        self.addCleanup(setattr, wc, "_start", None)
        self.assertEqual(len(names), 1)
        self.assertNotEqual(names[0], __import__("threading").main_thread().name)
        self.assertTrue(wc._start["ok"])


if __name__ == "__main__":
    unittest.main()
