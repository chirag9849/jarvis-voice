"""lab/tidy.py: only what it did itself is tidied, and only when the wanted thing was opened. No window, no network."""
import unittest
from types import SimpleNamespace as N

from lab.agent import Stopped
from lab.tidy import Tidy


class Box(unittest.TestCase):
    def setUp(self):
        self.value, self.open, self.shut = "", False, []
        desk = N(live=lambda ref: N(value=self.value, opened=self.open if ref == "menu" else None), foreground=lambda: 1,
                 focused_ref=lambda: None, has_focus=lambda ref: True, press=self.press, do=lambda ref, how: self.shut.append(ref) if how == "shut" else None)
        world = N(snapshot=lambda s: N(tabs=[]), _his_hand=set(), _orders=[], tidy_soon=lambda: None)
        self.a = N(desk=desk, world=world, eyes=N(tab=None, url="https://x.test/", over="", lines=['e1 button "Filters"', 'e2 link "Priya"']), heard="", stat={}, _halt=lambda: None)
        self.tidy = Tidy(self.a)
        self.tidy.start()

    def press(self, mods, key):
        if key == "delete":
            self.value = ""

    def type(self, text, was=""):
        self.value = text
        self.tidy.typed("box", text, was, True)

    def run_order(self, text="Priya", was="", press="Priya Sharma", url=None, head="# Priya", over=""):
        self.a.eyes.url, self.a.eyes.over, self.a.eyes.lines = "https://x.test/", "", []
        self.tidy.start()
        self.type(text, was)
        if url:
            self.a.eyes.url = url
        if press:
            self.tidy.pressed(N(id="e2", name=press), "row")
        self.a.eyes.lines, self.a.eyes.over = [head], over          # the screen after it
        self.tidy.end()
        return self.value

    def test_emptied_when_the_result_is_seen_open(self):
        self.assertEqual(self.run_order(), "")
        self.assertEqual(self.run_order(head="", over="Priya"), "")

    def test_kept_when_the_press_was_lost(self):
        self.assertEqual(self.run_order(head=""), "Priya")
        self.assertEqual(self.run_order(head="# Results for Priya"), "Priya")

    def test_enter_that_brought_the_chat_up(self):
        self.assertEqual(self.run_order(press="", head="", over="Priya"), "")

    def test_kept_when_nothing_of_the_results_was_opened(self):
        self.assertEqual(self.run_order(press=""), "Priya")
        self.assertEqual(self.run_order(press="Accept all"), "Priya")

    def test_kept_on_a_results_page_with_its_own_address(self):
        self.assertEqual(self.run_order(url="https://x.test/search?q=Priya"), "Priya")

    def test_a_box_that_held_his_words_is_left(self):
        self.assertEqual(self.run_order(was="gym"), "Priya")

    def test_words_changed_since_are_left(self):
        self.type("Priya")
        self.tidy.pressed(N(id="e2", name="Priya"), "row")
        self.a.eyes.over = "Priya"
        self.value = "Priya and more"
        self.tidy.end()
        self.assertEqual(self.value, "Priya and more")

    def test_a_menu_it_opened_is_closed_only_if_the_thing_was_elsewhere(self):
        self.tidy.pressed(N(id="e1", name="Filters"), "menu")
        self.open = True
        self.tidy.end()
        self.assertEqual(self.shut, [])
        self.tidy.pressed(N(id="e2", name="Priya"), "row")
        self.tidy.end()
        self.assertEqual(self.shut, ["menu"])

    def test_an_open_tab_is_the_same_page_only_with_the_same_part_after_the_hash(self):
        t = N(id="t", site="gmail", private=False, showing=True)
        self.a.world.snapshot = lambda s: N(tabs=[t])
        self.tidy.seen["t"] = "mail.google.com/mail/u/0/#inbox"
        for url, same in (("https://mail.google.com/mail/u/0/#inbox", True), ("https://mail.google.com/mail/u/0/", True), ("https://mail.google.com/mail/u/0/#drafts", False)):
            self.assertEqual(bool(self.tidy.go_to(url)), same, url)

    def test_only_the_way_through_tab_it_opened_is_closed(self):
        tab = lambda i, title, showing=False: N(id=i, title=title, site="", site_name="", showing=showing, playing=False, private=False)
        tabs, closed = [tab("his", "New Tab")], []
        world = self.a.world
        world.snapshot, world._holds = lambda s: N(tabs=tabs), lambda t: ""
        world._opened, world._for, world._found, world._closing, world._orders = {}, {}, {}, {}, []
        self.a.pc = N(close_quiet=lambda t: closed.append(t.id) or True)
        self.tidy.start()
        tabs += [tab("way", "results"), tab("asked", "results")]
        self.tidy.seen.update(way="x.test/search?q=a", asked="x.test/search?q=b")
        self.a.eyes.tab = tabs[1]
        self.a.eyes.url = self.tidy.seen["way"]
        self.tidy.pressed(N(id="e2", name="A film"), "row")
        tabs += [tab("end", "A film", showing=True)]
        self.a.eyes.tab, self.a.eyes.url = tabs[-1], "x.test/film"
        self.tidy.end()
        self.assertEqual(closed, ["way"])


    def test_the_stop_word_ends_tidying_before_the_next_step_and_tab(self):
        tab = lambda i, title, showing=False: N(id=i, title=title, site="", site_name="", showing=showing, playing=False, private=False)
        tabs, closed, said = [], [], []

        def halt():
            if said:
                raise Stopped
        world = self.a.world
        world.snapshot, world._holds = lambda s: N(tabs=tabs), lambda t: ""
        world._opened, world._for, world._found, world._closing = {}, {}, {}, {}
        self.a.pc, self.a._halt = N(close_quiet=lambda t: closed.append(t.id) or said.append("stop") or True), halt
        self.tidy.start()
        tabs += [tab("one", "New Tab"), tab("two", "New Tab"), tab("end", "A film", showing=True)]
        self.a.eyes.tab, self.a.eyes.url = tabs[-1], "x.test/film"
        self.assertRaises(Stopped, self.tidy.end)
        self.assertEqual(closed, ["one"])
        self.value = "Priya"                                  # and before the first step: nothing is touched
        self.assertRaises(Stopped, self.tidy.end)
        self.assertEqual((closed, self.value), (["one"], "Priya"))


if __name__ == "__main__":
    unittest.main()
