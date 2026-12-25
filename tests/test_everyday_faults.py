"""Everyday commands that did something other than asked (hunt of 25 Dec 2026). Fakes only: no
real window, tab, file search or screen."""
from __future__ import annotations

import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from jarvis import control, files, pccontrol, split, tools, winfocus
from jarvis import wincontrol as wc
from test_wincontrol import FakeWin, FakeWorld, entry


class FullIsNotBrightness(unittest.TestCase):
    def setUp(self):
        pccontrol.enable({})
        self.addCleanup(pccontrol.disable)

    def test_a_bare_full_is_not_a_brightness(self):
        for said in ("Full.", "Maximum.", "Lowest.", "Set maximum.", "Put full on the third monitor.",
                     "Turn the full on for screen 2."):
            self.assertIsNone(pccontrol.match(said), said)

    def test_with_the_word_it_still_is(self):
        for said, want in (("Full brightness.", ("front", 100)), ("Brightness max.", ("front", 100)),
                           ("Set the brightness full on screen 2.", ("2", 100)),
                           ("Minimum brightness on screen 1.", ("1", 0)),
                           ("Lowest backlight.", ("front", 0))):
            self.assertEqual(pccontrol.match(said),
                             ("brightness", {"screen": want[0], "level": want[1]}), said)


class HisFileBehindAppFiles(unittest.TestCase):
    def test_newer_app_files_do_not_hide_his_own(self):
        newest_first = [rf"C:\Users\x\AppData\Local\App\report {i}.txt" for i in range(60)]
        newest_first += [os.path.join("E:" + os.sep, "Docs", "Report 2026.pdf")]

        def es(args, timeout=8.0):               # like es.exe: at most -n lines
            return 0, "\r\n".join(newest_first[:int(args[args.index("-n") + 1])]).encode()
        pccontrol.enable({}, es_path=lambda: "es.exe", run=es)
        self.addCleanup(pccontrol.disable)
        self.assertIn("1. Report 2026.pdf", str(pccontrol.find_file("report")))


class NumbersInNames(unittest.TestCase):
    """A number word in a name was compared with a digit, so it never fitted."""

    def setUp(self):
        self.fi = fi = files.FileIndex.__new__(files.FileIndex)
        fi._lock, fi.building, fi.there = threading.Lock(), False, lambda path: True
        rows = [(r"F:\TV\Brooklyn Nine-Nine", True), (r"F:\TV\Piece", True), (r"F:\TV\One Piece", True),
                (r"F:\TV\Brooklyn Nine-Nine\Brooklyn.Nine-Nine.S01E03.mkv", False),
                (r"F:\TV\Avenue 5\Avenue.5.S01E02.mkv", False), (r"F:\TV\Seven", True)]
        fi.entries = [(p, d, p.rsplit("\\", 1)[-1].lower(), time.time()) for p, d in rows]

    def top(self, said, kind="any"):
        hits = self.fi.search(said, kind)
        return hits[0].path if hits else None

    def test_words_and_digits_are_the_same_number(self):
        for said, want in (("Brooklyn Nine-Nine season 1 episode 3", "Brooklyn.Nine-Nine.S01E03.mkv"),
                           ("Brooklyn 9 9 season one episode three", "Brooklyn.Nine-Nine.S01E03.mkv"),
                           ("Avenue Five season 1 episode 2", "Avenue.5.S01E02.mkv"),
                           ("One Piece", "One Piece"), ("Seven", "Seven")):
            self.assertTrue(str(self.top(said)).endswith("\\" + want), (said, self.top(said)))
        self.assertIsNone(self.top("Brooklyn Nine-Nine season 1 episode 4"))

    def test_a_place_to_save(self):
        self.assertEqual(self.fi.folder_for("one piece"), r"F:\TV\One Piece")
        self.assertEqual(self.fi.folder_for("seven"), r"F:\TV\Seven")


class FirstYouTubeTab(unittest.TestCase):
    def setUp(self):
        wc.enable({})
        self.addCleanup(wc.disable)
        back, front = FakeWin(1), FakeWin(2)
        self.world = FakeWorld([entry(back, "Other - YouTube", "youtube"), entry(front, "News"),
                                entry(front, "One - YouTube", "youtube"),
                                entry(front, "Two - YouTube", "youtube")], fg=2)

    def go(self, said):
        action, args = wc.match(said, said)
        self.assertEqual(action, "tab_switch")
        self.world.selected.clear()
        line = wc.switch(world=self.world, **args)
        return (self.world.selected or [line])[0]

    def test_the_nth_tab_of_a_site(self):
        for said, want in (("Go to the first YouTube tab.", "One - YouTube"),
                           ("Switch to the second YouTube tab.", "Two - YouTube"),
                           ("Open the last YouTube tab.", "Two - YouTube"),
                           ("Open the fourth YouTube tab.", "There are only 3 YouTube tabs open."),
                           ("Go to the first Netflix tab.", "There's no Netflix tab open.")):
            self.assertEqual(self.go(said).lower(), want.lower(), said)

    def test_a_name_that_starts_like_a_place_stays_a_name(self):
        self.assertEqual(wc.match("Go to the second brain tab.")[1]["query"], "second brain")
        self.assertEqual(wc.match("Go to the YouTube tab.")[1]["n"], 0)

    def test_close_never_looks_for_a_tab_called_first_youtube(self):
        self.assertIsNone(wc.match("Close the first YouTube tab."))


class WindowByTheNameHeSays(unittest.TestCase):
    """ "Open record box" worked, "shift record box to third monitor" found nothing."""

    def find(self, name):
        wins = {1: ("rekordbox.exe", "rekordbox"), 2: ("cloudflare warp.exe", "Cloudflare WARP"),
                3: ("applicationframehost.exe", "Settings"), 4: ("brave.exe", "Everyday life - Brave"),
                5: ("excel.exe", "Budget")}
        user32 = mock.Mock(GetForegroundWindow=lambda: 9)
        with mock.patch.object(winfocus, "top_windows", lambda: [(h, h, t) for h, (_, t) in wins.items()]), \
                mock.patch.object(control, "_exe", lambda h: wins[h][0]), \
                mock.patch.object(control, "user32", user32), \
                mock.patch.object(control, "_tab_window", lambda app: None):
            return control.find_window(name)

    def test_found(self):
        for name, want in (("record box", 1), ("the Cloudflare app", 2), ("Cloudflare app", 2),
                           ("settings window", 3), ("the settings", 3), ("Settings", 3), ("this app", 9),
                           ("the window", 9), ("Brave browser", 4), ("Everyday", 4)):
            self.assertEqual(self.find(name), want, name)

    def test_never_something_else(self):
        for name in ("Chrome", "Discord", "X app", "Notion", "recorder"):
            self.assertIsNone(self.find(name), name)


class WorkingAtACompany(unittest.TestCase):
    def test_jobs_there_are_a_web_search(self):
        for said in ("internships at Amazon", "product manager jobs at Google", "interview questions at Netflix",
                     "Search for salary at Amazon"):
            self.assertIsNone(tools.site_in_query(said), said)

    def test_the_site_is_still_the_site(self):
        for said, want in (("earbuds from Amazon", ("amazon", "earbuds")), ("wireless earbuds on Amazon",
                           ("amazon", "wireless earbuds")), ("Elon Musk interview on YouTube",
                           ("youtube", "elon musk interview")), ("laptops at Amazon", ("amazon", "laptops")),
                           ("best show in Netflix", ("netflix", "best show"))):
            self.assertEqual(tools.site_in_query(said), want, said)


class InMyFiles(unittest.TestCase):
    def test_in_my_files_is_no_part_of_the_name(self):
        pccontrol.enable({})
        self.addCleanup(pccontrol.disable)
        for said in ("Find Hannibal in my files.", "Find Hannibal from my files."):
            action, args = pccontrol.match(said)
            self.assertEqual((action, pccontrol._es_terms(args["query"])), ("find_file", ["hannibal"]), said)


class SearchInTwoSteps(unittest.TestCase):
    def words(self, said):
        return [p.words for p in split.find(said) or []]

    def test_the_screen_and_the_browser_are_not_searched_for(self):
        for said, want in (("Open Brave on third monitor and search for cats",
                            ["Open Brave on third monitor", "search for cats"]),
                           ("Open Chrome and search for flights to Delhi", ["search for flights to Delhi"]),
                           ("Open YouTube and search for cats", ["search for cats on YouTube"])):
            self.assertEqual(self.words(said), want, said)

    def test_how_to_open_and_close_is_one_search(self):
        self.assertEqual(self.words("Search for how to open and close a file in Python"), [])
        self.assertEqual(self.words("Search for how to tie a tie and open Netflix"),
                         ["Search for how to tie a tie", "open Netflix"])


class OpenOnAScreen(unittest.TestCase):
    """The program is slow to start: what was in front all along is never moved instead."""

    def run_it(self, opens_at, new=(7, "Rekordbox"), front_after=None, apps=()):
        t = tools.Tools.__new__(tools.Tools)
        t._apps = list(apps)
        t.cfg, t.cancel, clock, moved = {}, None, [0.0], []

        def up():
            return opens_at is not None and clock[0] >= opens_at

        def front():
            return front_after if front_after and moved_on else new[0] if up() else 1
        moved_on = []

        def find(app, tabs=True):
            if not app:
                return front()
            return new[0] if up() and app.lower() == new[1].lower() else None

        def window(action, app, n, tabs=True):
            if find(app) is None:
                raise RuntimeError(f"I couldn't find {app}.")
            moved.append((find(app), n))
        plan = tools.Plan("x", lambda: moved_on.append(1))
        with mock.patch.object(tools.Tools, "_open_app", lambda s, name: plan), \
                mock.patch.object(tools, "time", mock.Mock(monotonic=lambda: clock[0], sleep=lambda s: clock.__setitem__(
                    0, clock[0] + s))), \
                mock.patch.object(winfocus, "top_windows", lambda: [(1, 1, "Brave"), (2, 2, "Reader")]), \
                mock.patch.object(control, "user32", mock.Mock(GetForegroundWindow=front)), \
                mock.patch.object(control, "find_window", find), mock.patch.object(control, "window", window), \
                mock.patch.object(control, "move_front_to", lambda n: moved.append((front(), n))):
            said = t.plan("open_app", {"name": "Rekordbox", "monitor": 3}).run()
        return moved, said

    def test_waits_for_its_window(self):
        self.assertEqual(self.run_it(4.0), ([(7, 3)], None))
        self.assertEqual(self.run_it(4.0, (7, "Some other title")), ([(7, 3)], None))   # new, in front

    def test_open_already_under_another_name(self):
        self.assertEqual(self.run_it(None, front_after=2), ([(2, 3)], None))

    def test_a_known_program_only_by_its_name(self):
        moved, said = self.run_it(4.0, (7, "Untitled - Notepad"), apps=[{"Name": "Rekordbox", "AppID": r"C:\Apps\rb7.exe"}])
        self.assertEqual(moved, [])                      # he opened Notepad while it started

    def test_never_the_window_that_was_there(self):
        moved, said = self.run_it(None)
        self.assertEqual(moved, [])
        self.assertIn("hasn't opened", said)


class ReviewOfTheAppFixes(unittest.TestCase):
    """The strict review of 2026-12-25: a browser that only names the program, a name one letter off."""

    def found(self, app, wins, tabs=True):
        """wins: [(hwnd, exe, title)], the front one first."""
        exes = {h: e for h, e, _ in wins}
        with mock.patch.object(winfocus, "top_windows", lambda: [(h, 1, t) for h, _, t in wins]), \
                mock.patch.object(control, "_exe", exes.get), mock.patch.object(control, "_tab_window", lambda a: None), \
                mock.patch.object(control, "user32", mock.Mock()):
            return control.find_window(app, tabs=tabs)

    def test_a_browser_title_is_not_the_program(self):
        wins = [(1, "brave.exe", "rekordbox 7 tutorial - YouTube - Brave"), (2, "code.exe", "notes")]
        self.assertIsNone(self.found("rekordbox", wins, tabs=False))
        self.assertEqual(self.found("rekordbox", wins + [(3, "rekordbox.exe", "rekordbox")], tabs=False), 3)
        self.assertEqual(self.found("rekordbox", wins), 1)       # "move the rekordbox video": as before

    def test_teams_is_not_steam(self):
        self.assertIsNone(self.found("Teams", [(1, "steam.exe", "Library")]))
        self.assertEqual(self.found("record box", [(1, "rekordbox.exe", "x")]), 1)

    def test_the_other_window_names_none(self):
        self.assertIsNone(self.found("the other window", [(1, "code.exe", "Another file")]))

    def test_whose_window_it_waits_for(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg, t._apps = {}, [{"Name": "Brave", "AppID": "Brave"}, {"Name": "rekordbox 7", "AppID": "x"},
                           {"Name": "Some Manual", "AppID": "https://example.com/m"}]
        for app, own in (("rekordbox", True), ("github.com", False), ("Some Manual", False), ("Brave", False), ("Gmail", False), ("", False)):
            self.assertEqual(bool(t._own_window(app)), own, app)

    def test_his_own_things_stay_on_their_site(self):
        for q, site in (("internship emails in Gmail", "gmail"), ("job offer letter in Google Drive", "google drive"),
                        ("interviews from YouTube", "youtube")):
            self.assertEqual((tools.site_in_query(q) or ("",))[0], site, q)
        for q in ("internships at Amazon", "internships in Amazon", "jobs at Google"):
            self.assertIsNone(tools.site_in_query(q), q)


class OpenThenMoveIt(unittest.TestCase):
    OPEN = {"tool": "open_app", "args": {"name": "Notepad"}}
    MOVE = {"tool": "window", "args": {"action": "move", "monitor": 2}}

    def test_the_move_is_about_what_was_opened(self):
        self.assertEqual(tools.moves_what_opened([self.OPEN, self.MOVE]),
                         [{"tool": "open_app", "args": {"name": "Notepad", "monitor": 2}}])

    def test_other_steps_stay_as_they_are(self):
        named = {"tool": "window", "args": {"action": "move", "app": "Brave", "monitor": 3}}
        small = {"tool": "window", "args": {"action": "minimize"}}
        for steps in ([self.OPEN, named], [self.MOVE, self.OPEN], [self.OPEN, small], [self.MOVE],
                      [self.OPEN, small, self.MOVE]):
            self.assertEqual(tools.moves_what_opened(steps), steps)

    def test_the_app_runs_them_as_one(self):
        from test_split import World
        a, planned = World().a, []
        a._plan_for = lambda name, args: planned.append((name, args)) or tools.Plan("x", lambda: None)
        a._run_steps("open notepad and move it to screen 2", [self.OPEN, self.MOVE], 0, None, {})
        self.assertEqual(planned, [("open_app", {"name": "Notepad", "monitor": 2})])


class StartMenuNameIsNotTheWindow(unittest.TestCase):
    def test_the_program_behind_the_name(self):
        t, seen = tools.Tools.__new__(tools.Tools), []
        t._apps = [{"Name": "Cloud One Client", "AppID": r"{6D80}\Cloud\Cloud WARP.exe"},
                   {"Name": "Store App", "AppID": "Some.Store_app!App"}]

        def window(action, app, monitor):
            seen.append(app)
            if app != "Cloud WARP":
                raise RuntimeError(f"I couldn't find {app}.")
        with mock.patch.object(control, "window", window):
            self.assertIsNone(t.plan("window", {"action": "move", "app": "Cloud One Client", "monitor": 3}).run())
            self.assertEqual(seen, ["Cloud One Client", "Cloud WARP"])
            for name in ("Store App", "Everyday"):
                self.assertEqual(t.plan("window", {"action": "move", "app": name, "monitor": 3}).run(),
                                 f"I couldn't find {name}.")


if __name__ == "__main__":
    unittest.main()
