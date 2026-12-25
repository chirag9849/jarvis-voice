"""'open the first link' opens the first one he sees: the page's own links, in its main content,
top to bottom then left to right; numbers when that can't be told (2026-12-25). Invented pages."""
import unittest

from jarvis import labels as L
from test_labels import BRAVE_UIA, FakeDesk, el, make

NAV = ("navigation", (0, 130, 1600, 180))
HEAD = ("banner", (0, 90, 1600, 180))
MAIN = ("main", (200, 200, 1200, 900))
SIDE = ("complementary", (1250, 200, 1600, 900))
FOOT = ("contentinfo", (0, 910, 1600, 1000))


def link(name, x, y, **kw):
    return el("HyperlinkControl", name, (x, y, x + 200, y + 24), **kw)


# The tree order is not the screen order, on purpose.
PAGE_LINKS = [
    link("Footer terms", 20, 940),
    link("Third result", 220, 520),
    link("Sidebar offer", 1260, 210),
    link("Home", 20, 140),
    link("Skip to content", 0, 100),            # above the header's links
    link("Second result", 620, 302),            # same row as the first, right of it
    link("First result", 220, 300),
    link("Crumb", 220, 210),                    # a menu inside the main content
    link("Last result", 220, 700),
    link("Below the screen", 220, 1400, offscreen=True),
    link("Hidden", 220, 250, offscreen=True),
]
CRUMB = ("navigation", (200, 200, 1200, 240))


class Desk(FakeDesk):
    def __init__(self, zones=(), links=PAGE_LINKS, **kw):
        super().__init__(elems=BRAVE_UIA + list(links), ocr_lines=[], **kw)
        self.marks = list(zones)

    def zones(self, hwnd):
        return self.marks


def opened(n, desk, kind="link"):
    inst, desk, win, _ = make(desk)
    return inst.click_ordinal(n, kind), desk, win


class FirstLinkTest(unittest.TestCase):
    def test_main_content_in_screen_order(self):
        for n, name in ((1, "First result"), (2, "Second result"), (3, "Third result"), (-1, "Last result")):
            got, desk, _ = opened(n, Desk([HEAD, NAV, CRUMB, MAIN, SIDE, FOOT]))
            self.assertIn(f"'{name}'", got)
            self.assertEqual(len(desk.clicks), 1)

    def test_menus_left_out_where_no_main_is_marked(self):
        got, _, _ = opened(1, Desk([HEAD, NAV, CRUMB, SIDE, FOOT]))
        self.assertIn("'First result'", got)
        got, _, _ = opened(-1, Desk([HEAD, NAV, CRUMB, SIDE, FOOT]))
        self.assertIn("'Last result'", got)

    def test_no_landmarks_asks_with_numbers(self):
        for n in (1, -1):
            got, desk, win = opened(n, Desk())
            self.assertIn("can't tell which is", got)
            self.assertIn("numbers", got)
            self.assertEqual(desk.clicks, [])
            self.assertTrue(win.shows)

    def test_main_without_links_asks(self):
        got, desk, _ = opened(1, Desk([("main", (200, 920, 1200, 990))]))
        self.assertIn("can't tell", got)
        self.assertEqual(desk.clicks, [])

    def test_one_link_needs_no_asking(self):
        got, _, _ = opened(1, Desk(links=[link("Only one", 220, 300)]))
        self.assertIn("'Only one'", got)

    def test_past_the_end_counts_only_the_main_links(self):
        got, desk, _ = opened(9, Desk([HEAD, NAV, CRUMB, MAIN, SIDE, FOOT]))
        self.assertIn("I see 4", got)
        self.assertEqual(desk.clicks, [])

    def test_the_browsers_own_buttons_are_not_counted(self):
        desk = Desk([MAIN], links=[el("ButtonControl", "Show times", (220, 400, 380, 440))])
        got, _, _ = opened(1, desk, "button")
        self.assertIn("'Show times'", got)         # not Brave's Close / Back above the page

    def test_last_counts_past_the_most_tags(self):
        many = [link(f"Row {i}", 220, 200 + 30 * i) for i in range(20)]
        inst, desk, _, _ = make(Desk([("main", (200, 190, 1200, 900))], links=many), max_labels=8)
        self.assertIn("'Row 19'", inst.click_ordinal(-1, "link"))

    def test_a_program_is_counted_as_before(self):
        desk = Desk(exe="explorer.exe", url="", title="Help")
        got, _, _ = opened(1, desk)
        self.assertIn("'Skip to content'", got)

    def test_counted(self):
        ts = L.from_elements(PAGE_LINKS, (0, 0, 1600, 1040))
        self.assertIsNone(L.counted(ts, []))
        names = {t.name for t in L.counted(ts, [MAIN, CRUMB])}
        self.assertEqual(names, {"First result", "Second result", "Third result", "Last result"})


if __name__ == "__main__":
    unittest.main()
