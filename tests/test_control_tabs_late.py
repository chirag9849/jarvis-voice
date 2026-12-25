"""Brave with hundreds of tabs takes longer to read than one look waits: the read that comes late is still told of,
with its age, and what can't be taken back looks at the one tab again. A made-up PC and made-up tabs only."""
import contextlib
import io
import threading
import time
import unittest
from unittest import mock

from jarvis import control_world as cw, livestate
from jarvis.control_parts import Said
from scripts import tab_read_time
from tests import fake_world
from tests.test_control_open_wait import PC, Base


class Slow300:
    """What livestate reads: two windows in front, 300 tabs, and a tab read that ends only when the test says."""

    def __init__(self):
        self.go, self.done = threading.Event(), threading.Event()

    def windows(self):
        return [(7, 70, "Inbox - Brave")]

    def foreground(self):
        return 7

    def own_pid(self):
        return 1

    def exe_of(self, pid):
        return "brave.exe"

    def name_of(self, hwnd):
        return "Inbox - Brave"

    def class_name(self, hwnd):
        return ""

    def ex_style(self, hwnd):
        return 0

    def owner(self, hwnd):
        return 0

    def minimized(self, hwnd):
        return False

    def screens(self, hwnds):
        return {}

    def read_tabs(self, hwnds):
        self.go.wait(5)
        self.done.set()
        return [{"hwnd": 7, "name": f"Tab {i}", "title": f"Tab {i}", "site": None, "audible": False,
                 "showing": i == 1, "place": i, "rid": (42, i)} for i in range(1, 301)]


class TheReader(unittest.TestCase):
    def test_a_read_that_ends_late_is_kept_with_its_age(self):
        world = Slow300()
        with mock.patch.object(livestate, "_READER", livestate._Reader()):
            first = livestate.build(world, deadline=time.monotonic() + 0.3)
            self.assertTrue(first.partial)
            self.assertEqual((first.tabs, first.old_rows), ([], []))
            world.go.set()
            self.assertTrue(world.done.wait(5))
            for _ in range(200):
                if not livestate._READER._busy.is_set():
                    break
                time.sleep(0.01)
            world.go.clear()
            second = livestate.build(world, deadline=time.monotonic() + 0.3)
            world.go.set()
        self.assertTrue(second.partial)                  # never taken for a read of now
        self.assertEqual((second.tabs, len(second.old_rows)), ([], 300))
        self.assertGreater(second.old_s, 0)


class Late(Base):
    """World over a PC whose whole read never comes in time any more."""

    def make(self, tabs=300):
        world = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Page 1", "front": True}],
                 "tabs": [{"id": f"t{i}", "win": "w1", "pos": i, "title": f"Page {i}", "showing": i == 1}
                          for i in range(1, tabs + 1)]}
        super().make(world)
        self.listed, self.listed_at = self.pc.read(), self.pc.t
        self.states = {}
        real = self.pc.read

        def late():
            r = real()
            old = fake_world.cw.Raw(r.windows, [cw.replace(t) for t in self.listed.tabs], False,
                                    self.pc.t - self.listed_at)
            return old
        self.pc.read = late
        self.pc.tab_state = self.one

    def one(self, t):
        x = self.pc._tab(t)
        if x is None:
            return "gone", ""
        return "showing" if x.showing else "there", x.title

    def test_the_list_is_told_with_its_age_and_a_tab_is_found(self):
        self.make()
        self.pc.t += 4
        s = self.world.snapshot()
        self.assertEqual(len(s.tabs), 300)
        self.assertFalse(s.tabs_ok)
        self.assertAlmostEqual(s.tabs_age, 4, delta=0.5)
        self.assertIn("about 4 s ago", s.text(100_000))

    def test_the_window_title_says_which_tab_shows_now(self):
        self.make()
        x = self.pc.tabs[199]
        self.pc._show(x)
        self.pc.windows[0].title = x.title
        self.assertEqual(self.world.snapshot().showing, "t200")

    def test_a_close_that_worked_is_not_reported_as_still_open(self):
        self.make()
        start = self.pc.t
        got = self.world.run("close", {"ids": ["t5"]}, Said("close page 5"), None)
        if got.go:
            got = got.go()
        self.assertTrue(got.ok, got.text)
        self.assertEqual(got.closed, ["t5"])
        self.assertNotIn("t5", [t.id for t in self.world.snapshot().tabs])
        self.assertLess(self.pc.t - start, 1.5)

    def test_a_close_nobody_can_check_says_so(self):
        self.make()
        self.pc.tab_state = lambda t: ("there", t.title) if self.pc._tab(t) else None
        got = self.world.run("close", {"ids": ["t5"]}, Said("close page 5"), None)
        if got.go:
            got = got.go()
        self.assertFalse(got.ok)
        self.assertTrue(got.unsure)
        self.assertIn("don't know whether", got.text)

    def test_a_tab_that_shows_something_else_now_stays(self):
        self.make()
        self.pc.tabs[4].title = self.pc.tabs[4].name = "His tax form"
        got = self.world.run("close", {"ids": ["t5"]}, Said("close page 5"), None)
        if got.go:
            got = got.go()
        self.assertEqual(got.closed, [], got.text)
        self.assertEqual([x for x in self.pc.log if x[0] == "close"], [])
        self.assertIn("something else", got.text)

    def test_a_switch_that_worked_is_not_reported_as_failed(self):
        self.make()
        got = self.world.run("switch", {"id": "t9"}, Said("switch to page 9"), None)
        self.assertTrue(got.ok, got.text)


class TheTimingScript(unittest.TestCase):
    def test_numbers_only(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(tab_read_time.main(["--dry", "--rounds", "3"]), 0)
        self.assertIn("tabs=300", out.getvalue())
        self.assertEqual(tab_read_time.line("today", (300, [500.0, 100.0, 200.0])),
                         "today: tabs=300 first_ms=500 median_ms=200 worst_ms=500 over_budget=1/3")


if __name__ == "__main__":
    unittest.main()
