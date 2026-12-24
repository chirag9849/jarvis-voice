"""A Brave with hundreds of tabs: a list that is missing, half or old (24 Dec 2026). What it can't prove is his:
never closed without asking. A made-up PC only."""
import unittest

from jarvis.control_parts import Said
from tests import fake_world
from tests.test_control_open_wait import BRAVE, Base, tab


class NotOurs(Base):
    def test_no_list_before_means_nothing_is_ours(self):
        self.make()
        self.pc.tabs, kept = [], self.pc.tabs
        self.pc.tabs_fail = True
        self.world._state.tabs = []
        self.world.snapshot()

        def go(pc):
            pc.tabs, pc.tabs_fail = kept, False
        self.pc.starts = go
        got, _ = self.open("site", "gmail")
        self.assertEqual(got.opened, [], got.text)
        self.assertEqual(self.world._opened, {})

    def test_a_window_missing_from_the_list_before(self):
        self.make()
        self.pc.tabs, kept = [], self.pc.tabs            # the read said fine, but that window's strip was left out
        self.world._state.tabs = []
        self.pc.read, real = (lambda: fake_world.cw.Raw(real().windows, [], True)), self.pc.read
        self.world.snapshot()

        def go(pc):
            pc.tabs, pc.read = kept, real
        self.pc.starts = go
        got, _ = self.open("site", "gmail")
        self.assertEqual(got.opened, [], got.text)

    def test_a_half_list_before(self):
        self.make()
        self.pc._add_tab(self.pc.windows[0], "", "Old report", False)
        self.pc._add_tab(self.pc.windows[0], "youtube", "Cats - YouTube", False)
        full = self.pc.read
        self.pc.read = lambda: (lambda r: fake_world.cw.Raw(r.windows, r.tabs[:1], True))(full())
        self.world.snapshot()

        def go(pc):
            pc.read = full
        self.pc.starts = go
        got, _ = self.open("site", "youtube")
        self.assertEqual(got.opened, [], got.text)

    def test_brave_that_restores_a_session(self):
        self.make({"windows": [{"id": "w1", "exe": "winword.exe", "title": "Draft - Word", "front": True}]})

        def go(pc):
            w = pc._add_win("brave.exe", "Brave")
            pc._add_tab(w, "", "His form, half filled", False)
            pc._add_tab(w, "gmail", "Inbox - Gmail", False)
            pc._add_tab(w, "drive", "My Drive - Google Drive")
        self.pc.starts = go
        got, _ = self.open("site", "drive")
        self.assertEqual(len(got.opened), 1, got.text)               # the page that shows, not the window of his tabs
        self.assertNotIn("w2", self.world._opened)

    def test_an_instant_lane_action_over_a_missing_list(self):
        self.make()
        kept, self.pc.tabs, self.pc.tabs_fail = self.pc.tabs, [], True
        self.world._state.tabs = []

        def run():
            self.pc.tabs, self.pc.tabs_fail = kept, False
        got = self.world.outside(run)
        self.assertEqual(got.opened, [])

    def test_the_ordinary_new_tab_is_still_ours_and_closes_at_once(self):
        self.make()
        self.pc.starts = tab("My Drive - Google Drive", "drive")
        got, _ = self.open("site", "drive")
        self.assertEqual(len(got.opened), 1, got.text)
        closed = self.world.run("close", {"ids": got.opened}, Said("close it"), None)
        self.assertEqual(closed.closed, got.opened, closed.text)


if __name__ == "__main__":
    unittest.main()
