"""With 300 tabs a read can take longer than any look waits. The open ends at once all the same, and the tab is
marked ours later, or never. A made-up PC, a made-up clock and a made-up tab reader."""
import copy
import types
import unittest

from jarvis import livestate, tab_cached
from jarvis.control_parts import Said
from tests import fake_world
from tests.test_control_open_wait import PC, Base, tab


class Reader(PC):
    """One reader for the tabs, as livestate's: a read sees what is there when it begins and ends read_s later; a
    look waits 0.4 s for it, then makes do with the last one that ended."""
    took = None
    job = done = None
    asked = most = 0

    def _whole(self):
        r = fake_world.FakePC.read(self)
        return r.tabs

    def _end(self):
        if self.job and self.t >= self.job[0] + self.read_s - 1e-9:
            self.done, self.job, self.took = self.job, None, self.read_s

    def sleep(self, s):
        super().sleep(s)
        self._end()

    def ask_whole(self):
        self._end()
        if self.job is None:
            self.asked += 1
            self.job = (self.t, self._whole(), {w.hwnd: w.title for w in self.windows if w.exe == "brave.exe"})

    def last_whole(self):
        self._end()
        return self.done

    def read(self):
        self._end()
        if self.job is None:
            self.ask_whole()
            if self.read_s <= 0.4:
                self.sleep(self.read_s)
                r = fake_world.FakePC.read(self)
                return r
            self.sleep(0.4)
        r = fake_world.FakePC.read(self)
        old = self.done
        return fake_world.cw.Raw(r.windows, copy.deepcopy(old[1]) if old else [], False,
                                 self.t - old[0] if old else None)

    def read_info(self):
        return self.took, bool(self.took and self.took > 0.4)

    def tab_state(self, t):
        x = self._tab(t)
        return ("gone", "") if x is None else ("showing" if x.showing else "there", x.title)


class Later(Base):
    def make(self, read_s, tabs=300):
        world = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Page 1", "front": True}],
                 "tabs": [{"id": f"t{i}", "win": "w1", "pos": i, "title": f"Page {i}", "showing": i == 1}
                          for i in range(1, tabs + 1)]}
        self.world, _, _, _ = fake_world.make(copy.deepcopy(world))
        self.pc = Reader(copy.deepcopy(world))
        self.pc.ids, self.pc.read_s = self.world._ids, read_s
        self.world.pc = self.pc
        for x in self.pc.tabs:
            self.world._ids.seed(("t", x.hwnd, tuple(x.rid)), x.id)
        for x in self.pc.windows:
            self.world._ids.seed(("w", x.hwnd, x.pid), x.id)
        self.pc.ask_whole()
        self.pc.sleep(read_s + 0.1)
        self.world.snapshot()

    def settle(self, s=25):
        end = self.pc.t + s
        while self.world.owner.claims and self.pc.t < end:
            self.world.owner.settle()
            self.pc.sleep(0.2)

    def mine(self):
        return [t.title for t in self.pc.tabs for i in self.world._opened if self.world._ids._by_key[
            ("t", t.hwnd, tuple(t.rid))] == i]

    def drive(self):
        self.pc.starts = lambda pc: pc.at(0.3, tab("My Drive - Google Drive", "drive"))
        return self.open("site", "drive")

    def test_owned_at_each_read_time_without_the_order_waiting(self):
        for read_s in (0.2, 0.8, 2.5):
            with self.subTest(read_s=read_s):
                self.make(read_s)
                got, s = self.drive()
                self.assertLess(s, 6.5)
                self.settle()
                self.assertEqual(self.mine(), ["My Drive - Google Drive"], got.text)

    def test_tidying_then_sees_the_mark_through_an_old_list(self):
        self.make(2.5)
        self.drive()
        self.settle()
        self.pc.sleep(1)
        self.world.snapshot()
        self.assertEqual(len(self.world._opened), 1)

    def test_he_used_the_mouse_meanwhile(self):
        self.make(2.5)
        self.drive()
        self.pc.used = (self.pc.t + 0.1, False)
        self.settle()
        self.assertEqual(self.world._opened, {})

    def test_he_opened_a_tab_too(self):
        self.make(2.5)
        self.pc.starts = lambda pc: (pc.at(0.3, tab("My Drive - Google Drive", "drive")),
                                     pc.at(0.5, tab("His own page")))
        self.open("site", "drive")
        self.settle()
        self.assertEqual(self.world._opened, {})

    def test_nothing_fitting_came(self):
        self.make(2.5)
        self.pc.starts = lambda pc: pc.at(0.3, tab("Cats - YouTube", "youtube"))
        self.open("site", "drive")
        self.settle()
        self.assertEqual(self.world._opened, {})

    def test_terminate_and_the_end_of_the_mode(self):
        for stop in ("drop", "stop"):
            self.make(2.5)
            self.drive()
            (self.world.owner.drop if stop == "drop" else self.world.stop)()
            self.settle()
            self.assertEqual((self.world._opened, self.world.owner.claims), ({}, []))

    def test_terminate_while_it_is_being_decided(self):
        self.make(2.5)
        self.drive()
        c, owner = self.world.owner.claims[0], self.world.owner
        fits, c.fits = c.fits, lambda t: (owner.drop(), fits(t))[1]
        self.settle()
        self.assertEqual(self.world._opened, {})

    def test_never_two_reads_at_once_and_it_gives_up(self):
        self.make(2.5)
        self.drive()
        before, start = self.pc.asked, self.pc.t
        self.settle()
        self.assertLessEqual(self.pc.asked - before, int((self.pc.t - start) / 2.5) + 1)

    def test_the_log_line_is_numbers_once_in_ten_minutes(self):
        with self.assertLogs("jarvis.control_world", "INFO") as logs:
            self.make(0.8)
            self.world.snapshot()
            self.world.snapshot()
        lines = [r.getMessage() for r in logs.records if "tab read" in r.getMessage()]
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r"^control world: tab read windows=1 tabs=300 ms=800 late=1$")


class CachedRead(unittest.TestCase):
    ROWS = [{"hwnd": 7, "name": f"Tab {i}", "title": f"Tab {i}", "site": None, "audible": False, "showing": i == 1,
             "place": i, "rid": (42, i)} for i in range(1, 301)]

    def trial(self, fast, times):
        world = types.SimpleNamespace(read_tabs=lambda h: list(self.ROWS), fast=None)
        clock = iter(times)
        with self.assertLogs("jarvis.tab_cached", "INFO") as logs:
            self.assertEqual(len(tab_cached.trial(world, [7], fast, lambda: next(clock))), 300)
        self.assertNotIn("Tab 1", logs.output[0])
        return world.fast

    def test_used_only_when_equal_and_faster(self):
        same = lambda h: list(self.ROWS)
        self.assertIs(self.trial(same, [0, 0.8, 0.9]), same)
        self.assertIsNone(self.trial(same, [0, 0.2, 2.7]))                                # slower
        self.assertIsNone(self.trial(lambda h: self.ROWS[:-1], [0, 2.5, 2.6]))            # one tab short
        self.assertIsNone(self.trial(lambda h: [dict(r, rid=None) for r in self.ROWS], [0, 2.5, 2.6]))
        self.assertIsNone(self.trial(lambda h: 1 / 0, [0, 2.5, 2.6]))

    def test_a_failure_later_falls_back(self):
        world = livestate._World()
        world.fast = lambda h: 1 / 0
        world.fresh_tabs = lambda h: []
        self.assertEqual(world.read_tabs([7]), [])
        self.assertIsNone(world.fast)


if __name__ == "__main__":
    unittest.main()
