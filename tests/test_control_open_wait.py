"""How long "open" waits, and what it may claim (24 Dec 2026: one step waited 6 s and saw nothing).
A made-up PC and a made-up clock: nothing real is read, started or slept."""
import copy
import unittest

from jarvis.control_parts import Said
from tests import fake_world

BRAVE = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Inbox - Gmail - Brave", "front": True},
                     {"id": "w2", "exe": "notepad.exe", "title": "zebra plan - Notepad"}],
         "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "Inbox - Gmail", "showing": True}]}
WORD = {"windows": [{"id": "w1", "exe": "winword.exe", "title": "Draft - Word", "front": True}]}


class PC(fake_world.FakePC):
    """What the start does, and when, is the test's: `starts(pc)` on launch, `at(seconds, do)` later."""

    def __init__(self, world):
        super().__init__(world)
        self.due, self.starts, self.read_s, self.reads = [], None, 0.0, 0

    def at(self, seconds, do):
        self.due.append((self.t + seconds, do))

    def sleep(self, s):
        self.t += s
        self._come()

    def _come(self):
        for d in [d for d in self.due if d[0] <= self.t + 1e-9]:
            self.due.remove(d)
            d[1](self)

    def read(self):
        self.reads += 1
        self.t += self.read_s
        self._come()
        return super().read()

    def front_key(self):
        return next(((w.hwnd, w.title) for w in self.windows if w.front), (0, ""))

    def launch(self, kind, name, new):
        self.log.append(("open", kind, name))
        if self.starts:
            self.starts(self)
        return "page" if kind in ("site", "address") else ""


def tab(title, site=""):
    def go(pc):
        pc._add_tab(pc.windows[0], site, title)
        pc._front(pc.windows[0])
        pc.windows[0].title = f"{title} - Brave"
    return go


def window(exe, title):
    return lambda pc: pc._add_win(exe, title)


class Base(unittest.TestCase):
    def make(self, world=BRAVE):
        world = copy.deepcopy(world)
        self.world, _, _, _ = fake_world.make(world)
        self.pc = PC(world)
        self.pc.ids = self.world._ids
        self.world.pc = self.pc
        for x in [*self.pc.windows, *self.pc.tabs]:
            self.world._ids.seed(("w", x.hwnd, x.pid) if hasattr(x, "pid") else ("t", x.hwnd, tuple(x.rid)), x.id)
        self.world.snapshot()

    def open(self, kind, name, words="", **more):
        start = self.pc.t
        got = self.world.run("open", {"items": [{"kind": kind, "name": name, **more}]},
                             Said(words or f"open {name}"), None)
        return got, self.pc.t - start

    def launches(self):
        return sum(x[0] == "open" for x in self.pc.log)


class ItDidOpen(Base):
    def test_a_new_tab_with_a_title_of_its_own(self):
        self.make()
        self.pc.starts = lambda pc: pc.at(0.4, tab("Sign in - Accounts"))
        got, s = self.open("site", "drive")
        self.assertTrue(got.ok, got.text)
        self.assertEqual(len(got.opened), 1)
        self.assertLess(s, 2.2)

    def test_a_new_tab_that_still_says_new_tab(self):
        self.make()
        self.pc.starts = lambda pc: pc.at(0.2, tab("New Tab"))
        got, s = self.open("site", "drive")
        self.assertTrue(got.ok, got.text)
        self.assertLess(s, 3.0)

    def test_the_title_that_fits_still_counts_at_once(self):
        self.make()
        self.pc.starts = tab("My Drive - Google Drive", "drive")
        got, s = self.open("site", "drive")
        self.assertTrue(got.ok, got.text)
        self.assertLess(s, 0.5)


class NothingProvesIt(Base):
    def unproven(self, got):
        self.assertFalse(got.ok, got.text)
        self.assertTrue(got.unsure)
        self.assertEqual(got.opened, [])
        self.assertIn("nothing of it is on the screen yet", got.text)

    def test_tabs_that_cannot_be_read(self):
        self.make()

        def go(pc):
            pc.tabs_fail = True
            pc.windows[0].title = "Sign in - Accounts - Brave"
        self.pc.starts = go
        got, s = self.open("site", "drive")
        self.unproven(got)
        self.assertIn("couldn't be read", got.text)
        self.assertLess(s, 3.0)

    def test_the_page_went_into_the_tab_that_shows(self):
        self.make()

        def go(pc):
            pc.tabs[0].title = pc.tabs[0].name = "Something else entirely"
            pc.tabs[0].site = pc.tabs[0].site_name = ""
        self.pc.starts = go
        got, s = self.open("site", "drive")
        self.unproven(got)
        self.assertLess(s, 3.0)

    def test_an_old_window_came_forward_and_is_not_claimed(self):
        self.make()
        self.pc.starts = lambda pc: pc._front(pc.windows[1])
        got, s = self.open("app", "steam")
        self.unproven(got)
        self.assertIn("(w2)", got.text)
        self.assertLess(s, 3.0)

    def test_a_folder(self):
        self.make()
        got, s = self.open("folder", "downloads")
        self.unproven(got)
        self.assertLess(s, 3.0)

    def test_another_sites_tab_popping_up_is_not_taken_early(self):
        self.make()
        self.pc.starts = lambda pc: pc.at(0.3, tab("Cats - YouTube", "youtube"))
        got, s = self.open("site", "drive")
        self.assertGreater(s, 5.5)                   # as before: it may still be the one behind it

    def test_a_program_gets_its_whole_time(self):
        self.make(WORD)
        got, s = self.open("app", "excel")
        self.unproven(got)
        self.assertGreater(s, 5.9)

    def test_a_slow_program_is_still_seen(self):
        self.make(WORD)
        self.pc.starts = lambda pc: pc.at(4.5, window("excel.exe", "Book1 - Excel"))
        got, s = self.open("app", "excel")
        self.assertTrue(got.ok, got.text)
        self.assertLess(s, 5.2)

    def test_brave_that_has_to_start_gets_its_whole_time(self):
        self.make(WORD)
        got, s = self.open("site", "drive")
        self.assertGreater(s, 5.9)


class AskedAgain(Base):
    def test_it_waits_the_rest_and_starts_nothing_twice(self):
        self.make()
        self.pc.starts = lambda pc: pc.at(4.0, tab("My Drive - Google Drive", "drive"))
        got, first = self.open("site", "drive")
        self.assertFalse(got.ok, got.text)
        got, second = self.open("site", "drive")
        self.assertTrue(got.ok, got.text)
        self.assertEqual(self.launches(), 1)
        self.assertEqual(len(got.opened), 1)
        self.assertLess(first + second, 6.2)

    def test_a_truly_dead_one_ends_at_the_same_total(self):
        self.make()
        _, first = self.open("site", "drive")
        _, second = self.open("site", "drive")
        self.assertAlmostEqual(first + second, 6.0, delta=0.3)
        self.open("site", "drive")
        self.assertEqual(self.launches(), 2)         # waited out: the next one starts it again

    def test_another_order_or_new_starts_it(self):
        self.make()
        self.open("site", "drive")
        self.open("site", "drive", words="open drive please")
        self.assertEqual(self.launches(), 2)
        self.open("site", "drive", words="open drive please", new=True)
        self.assertEqual(self.launches(), 3)


class Cheap(Base):
    def test_a_slow_tab_strip_is_not_read_on_every_look(self):
        self.make(WORD)
        self.pc.read_s, self.pc.reads = 0.4, 0
        got, s = self.open("app", "excel")
        self.assertLess(self.pc.reads, 11)           # was one for every 0.52 s and more
        self.assertLess(s, 7.0)

    def test_a_search_with_unreadable_tabs(self):
        self.make()
        start = self.pc.t
        self.pc.search = lambda q, site: (setattr(self.pc, "tabs_fail", True), "Google")[1]
        got = self.world.run("search", {"query": "zebra"}, Said("search zebra"), None)
        self.assertFalse(got.ok)
        self.assertIn("couldn't be read", got.text)
        self.assertLess(self.pc.t - start, 3.0)


class TheLog(Base):
    def test_one_line_of_kinds_and_numbers(self):
        self.make()
        with self.assertLogs("jarvis", "INFO") as logs:
            self.open("folder", "zebra secrets", words="open my zebra secrets")
        lines = [r for r in logs.records if "control world: open" in r.getMessage()]
        self.assertEqual(len(lines), 1)
        text = lines[0].getMessage()
        self.assertFalse(lines[0].args)              # control mode blanks text arguments
        for part in ("kinds=folder", "ended=unproven", "tabs_read=1/1", "new_tabs=0", "new_windows=0",
                     "front_changed=0"):
            self.assertIn(part, text)
        for word in ("zebra", "Inbox", "Gmail", "Notepad", "secrets"):
            self.assertNotIn(word, text)

    def test_a_quick_open_says_nothing(self):
        self.make()
        self.pc.starts = tab("My Drive - Google Drive", "drive")
        with self.assertNoLogs("jarvis", "INFO"):
            self.open("site", "drive")


if __name__ == "__main__":
    unittest.main()
