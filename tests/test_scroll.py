"""jarvis.scroll: "scroll" scrolls the window in front by about a page.

Fakes only: FakeWin stands in for every Windows call, the game check is patched. Never
the real mouse, cursor or windows."""
from __future__ import annotations

import os
import unittest
from unittest import mock

import numpy as np

from jarvis import catalog, extras, scroll, tools

D1 = {"direction": "down", "pages": 1, "amount": "page"}


def args(direction="down", pages=1, amount="page"):
    return ("scroll", {"direction": direction, "pages": pages, "amount": amount})


class Words(unittest.TestCase):
    def setUp(self):
        scroll.enable()

    def tearDown(self):
        scroll.disable()

    def check(self, said, want, alt=None):
        self.assertEqual(scroll.match(said, alt), want, said)

    def test_plain(self):
        for s in ["Scroll", "Scroll.", "scroll", "scroll down", "Scroll down.", "scroll it",
                  "scroll this", "scroll the page", "scroll the tab", "Scroll tab",
                  "scroll the window", "scroll the screen", "scroll the list",
                  "scroll this down", "scroll the page down", "scroll down the page",
                  "Hey Jarvis, scroll down please.", "can you scroll down",
                  "scroll down now", "scroll down, jarvis", "Scroll. Scroll.",
                  "scroll down more", "scroll again", "keep scrolling",
                  "continue scrolling down", "scroll down one full page notch",
                  "scroll down by one page", "scroll down a page"]:
            self.check(s, args())

    def test_up(self):
        for s in ["scroll up", "Scroll up.", "scroll the page up", "scroll up the page",
                  "scroll it up", "keep scrolling up", "page up", "go up a page",
                  "upar scroll karo", "scroll upar karo"]:
            self.check(s, args("up"))

    def test_sideways(self):
        for s in ["scroll right", "Scroll to the right.", "scroll right a page", "daayen scroll karo", "scroll right right now"]:
            self.check(s, args("right"))
        for s in ["scroll left", "scroll this to the left", "scroll baayen karo"]:
            self.check(s, args("left"))
        self.check("scroll right a bit", args("right", amount="bit"))
        self.check("scroll left twice", args("left", pages=2))

    def test_right_is_not_always_a_direction(self):
        for s in ["scroll right now", "Scroll right now, please.", "scroll down right now"]:
            self.check(s, args())
        for s in ["scroll left right", "scroll down right", "scroll right away", "that scroll is right", "scroll to the right song",
                  "is that right", "what's left"]:
            self.assertIsNone(scroll.match(s), s)
        self.assertIsNone(scroll.match("scroll right", "scroll left"))

    def test_page_keys(self):
        for s in ["page down", "Page down.", "press page down", "go down a page",
                  "go down one page", "move down a page"]:
            self.check(s, args())
        self.check("go down 2 pages", args(pages=2))
        self.check("page down 3 times", args(pages=3))

    def test_bit(self):
        for s in ["scroll down a bit", "scroll down a little", "scroll a little bit",
                  "scroll down slightly", "scroll a bit", "thoda scroll karo",
                  "thoda neeche scroll karo"]:
            self.check(s, args(amount="bit"))
        self.check("scroll up a little bit", args("up", amount="bit"))
        self.check("scroll up a bit", args("up", amount="bit"))

    def test_pages_and_times(self):
        self.check("scroll down 3 times", args(pages=3))
        self.check("scroll down 3 pages", args(pages=3))
        self.check("scroll down three pages", args(pages=3))
        self.check("scroll down twice", args(pages=2))
        self.check("scroll up 2 pages", args("up", pages=2))
        self.check("scroll do baar", args(pages=2))
        self.check("scroll down 20 times", args(pages=20))          # plan() does 10 and says so

    def test_hinglish(self):
        for s in ["scroll karo", "scroll kar do", "neeche scroll karo", "scroll neeche karo",
                  "niche scroll karo", "aur scroll karo"]:
            self.check(s, args())

    def test_typos(self):
        for s in ["scrol", "Scrol down", "scrolll", "scroll tav", "scrool down"]:
            self.check(s, args())

    def test_not_requests(self):
        for s in ["I was scrolling Instagram", "stop scrolling", "scroll is broken",
                  "the scroll bar", "scroll through my photos later", "doom scrolling",
                  "next page", "neeche karo", "scroll down instagram", "scroll up down",
                  "scrolling", "open scroll", "why won't it scroll", "can you scroll through",
                  "scroll a bit of a page", "the page is down", "scroll scroll down",
                  "I scroll a lot", ""]:
            self.assertIsNone(scroll.match(s), s)

    def test_second_hearing_must_agree(self):
        self.check("scroll down", args(), alt="Scroll down.")
        self.check("Scroll.", args(), alt="scroll")
        self.check("scroll", args(), alt="  ")
        self.assertIsNone(scroll.match("scroll down", "scroll up"))
        self.assertIsNone(scroll.match("scroll", "the scroll bar is gone"))
        self.assertIsNone(scroll.match("scroll down a bit", "scroll down"))

    def test_off_until_enabled(self):
        scroll.disable()
        self.assertIsNone(scroll.match("scroll"))
        scroll.enable({"enabled": False})
        self.assertIsNone(scroll.match("scroll"))
        scroll.enable()
        self.assertEqual(scroll.match("scroll"), args())

    def test_asks_is_match(self):
        self.assertEqual(scroll.asks("scroll up"), args("up"))
        self.assertIsNone(scroll.asks("stop scrolling"))


class FakeWin:
    """Every Windows call scroll.run makes, recorded."""

    def __init__(self, hwnd=100, pid=4242, cls="Chrome_WidgetWin_1", exe="brave.exe",
                 rect=(0, 0, 1920, 1000), dpi=96, minimized=False, cursor=(50, 60),
                 roots=None, sent=None):
        self.hwnd, self.pid, self.cls, self.exe = hwnd, pid, cls, exe
        self.rect, self._dpi, self.minimized = rect, dpi, minimized
        self.cursor = cursor
        self.roots = roots or {}
        self.sent = sent
        self.calls = []
        self.wheels = []

    def foreground(self):
        return self.hwnd

    def pid_of(self, hwnd):
        return self.pid if hwnd == self.hwnd else 9999

    def exe_of(self, pid):
        return self.exe

    def class_name(self, hwnd):
        return self.cls

    def is_minimized(self, hwnd):
        return self.minimized

    def client_rect(self, hwnd):
        return self.rect

    def dpi(self, hwnd):
        return self._dpi

    def root_at(self, x, y):
        return self.roots.get((x, y), self.hwnd)

    def get_cursor(self):
        return self.cursor

    def set_cursor(self, x, y):
        self.calls.append(("cursor", x, y))
        self.cursor = (x, y)

    def wheel(self, notches):
        self.calls.append(("wheel", notches, self.cursor))
        self.wheels.append(notches)
        return abs(notches) if self.sent is None else self.sent

    def sleep(self, s):
        self.calls.append(("sleep", s))


class Row(FakeWin):
    """A row of 5 pages that goes sideways where it is drawn."""
    at = 0

    def wheel(self, notches, sideways=False):
        super().wheel(notches)
        self.sideways = sideways
        self.at = max(0, min(4, self.at + (1 if notches > 0 else -1)))
        return abs(notches)

    def picture(self, box):
        self.box = box
        return np.full((4, 4, 3), self.at, np.uint8)


class Run(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(scroll, "_gaming", lambda: False)
        p.start()
        self.addCleanup(p.stop)

    def test_page_down_over_the_middle_and_cursor_back(self):
        w = FakeWin(rect=(100, 50, 1920, 1200), cursor=(5, 7))
        got = scroll.run("down", 1, "page", win=w)
        self.assertEqual(got, "Scrolled down.")
        # 85% of 1200 px at 100 px a notch = 10.2 -> 10 notches, down = negative
        self.assertEqual(w.wheels, [-10])
        self.assertEqual(w.calls[0], ("cursor", 100 + 960, 50 + 600))
        wheel = [c for c in w.calls if c[0] == "wheel"][0]
        self.assertEqual(wheel[2], (1060, 650))           # the wheel turned over the middle
        self.assertEqual(w.calls[-1], ("cursor", 5, 7))   # and the cursor went back
        self.assertEqual(w.cursor, (5, 7))

    def test_up_is_positive(self):
        w = FakeWin(rect=(0, 0, 800, 1300))
        self.assertEqual(scroll.run("up", 1, "page", win=w), "Scrolled up.")
        self.assertEqual(w.wheels, [11])                   # 0.85 * 1300 / 100 = 11.05

    def test_sideways_where_the_pointer_is(self):
        w = Row(cursor=(700, 800))
        self.assertEqual(scroll.run("right", 2, "page", win=w), "Scrolled right 2 pages.")
        self.assertEqual((w.wheels, w.sideways, w.cursor), ([16, 16], True, (700, 800)))      # 0.85 * 1920 / 100
        self.assertEqual({c[2] for c in w.calls if c[0] == "wheel"}, {(700, 800)})
        self.assertEqual(w.box, (0, 650, 1920, 950))
        self.assertEqual(scroll.run("left", 1, "bit", win=w), "Scrolled left a bit.")
        self.assertEqual(w.wheels[-1], -3)

    def test_sideways_from_the_middle_when_the_pointer_is_elsewhere(self):
        for w in (Row(cursor=(3000, 60)), Row(cursor=(50, 60), roots={(50, 60): 777})):
            old = w.cursor
            scroll.run("right", win=w)
            self.assertEqual([c[2] for c in w.calls if c[0] == "wheel"], [(960, 500)])
            self.assertEqual(w.cursor, old)

    def test_sideways_says_when_nothing_moved(self):
        self.assertIn("Nothing moved left", scroll.run("left", win=Row()))

    def test_dpi_scales_the_page(self):
        w = FakeWin(rect=(0, 0, 2560, 1800), dpi=144)      # 150%: 1200 logical px
        scroll.run("down", 1, "page", win=w)
        self.assertEqual(w.wheels, [-10])

    def test_small_window_at_least_three(self):
        w = FakeWin(rect=(0, 0, 400, 200))
        scroll.run("down", 1, "page", win=w)
        self.assertEqual(w.wheels, [-3])

    def test_tall_window_capped(self):
        self.assertEqual(scroll.notches_for(10000), scroll.MAX_NOTCHES)

    def test_bit_and_pages(self):
        w = FakeWin()
        self.assertEqual(scroll.run("down", 1, "bit", win=w), "Scrolled down a bit.")
        self.assertEqual(w.wheels, [-3])
        w = FakeWin(rect=(0, 0, 1000, 1200))
        self.assertEqual(scroll.run("down", 3, "page", win=w), "Scrolled down 3 pages.")
        self.assertEqual(w.wheels, [-10, -10, -10])
        self.assertEqual([c[1] for c in w.calls if c[0] == "sleep"].count(scroll.PAGE_GAP_S), 2)
        self.assertEqual(w.cursor, (50, 60))
        w = FakeWin()
        scroll.run("up", 99, "page", win=w)
        self.assertEqual(len(w.wheels), scroll.MAX_PAGES)

    def test_refuses_while_gaming(self):
        w = FakeWin()
        with mock.patch.object(scroll, "_gaming", lambda: True):
            got = scroll.run("down", 1, "page", win=w)
        self.assertIn("game", got)
        self.assertEqual(w.calls, [])

    def test_refuses_without_a_window(self):
        w = FakeWin(hwnd=0)
        self.assertIn("no window", scroll.run(win=w))
        self.assertEqual(w.calls, [])

    def test_refuses_own_window(self):
        w = FakeWin(pid=os.getpid())
        self.assertIn("my own window", scroll.run(win=w))
        self.assertEqual(w.calls, [])

    def test_refuses_desktop_minimized_and_players(self):
        for w, word in [(FakeWin(cls="Progman"), "desktop"),
                        (FakeWin(cls="Shell_TrayWnd"), "desktop"),
                        (FakeWin(minimized=True), "minimized"),
                        (FakeWin(exe="vlc.exe"), "video player"),
                        (FakeWin(rect=(0, 0, 0, 0)), "couldn't find")]:
            self.assertIn(word, scroll.run(win=w))
            self.assertEqual(w.calls, [], word)

    def test_covered_middle_uses_another_point(self):
        rect = (0, 0, 1000, 900)
        w = FakeWin(rect=rect, roots={(500, 450): 777})    # another app's window on top
        scroll.run(win=w)
        self.assertEqual(w.calls[0], ("cursor", 500, 300))  # upper third
        self.assertEqual(w.cursor, (50, 60))

    def test_fully_covered_refuses(self):
        w = FakeWin(rect=(0, 0, 1000, 900),
                    roots={(500, 450): 777, (500, 300): 777, (500, 600): 777})
        self.assertIn("over the window", scroll.run(win=w))
        self.assertEqual(w.calls, [])

    def test_cursor_back_even_when_the_wheel_fails(self):
        class Boom(FakeWin):
            def wheel(self, notches):
                raise OSError("no")
        w = Boom(cursor=(1, 2))
        with self.assertRaises(OSError):
            scroll.run(win=w)
        self.assertEqual(w.cursor, (1, 2))

    def test_nothing_sent(self):
        w = FakeWin(sent=0)
        self.assertIn("didn't take", scroll.run(win=w))
        self.assertEqual(w.cursor, (50, 60))


class PlanShape(unittest.TestCase):
    def test_plan(self):
        p = scroll.plan("scroll", {"direction": "up", "pages": 2, "amount": "page"})
        self.assertIsInstance(p, tools.Plan)
        self.assertIn("up 2 pages", p.label)
        self.assertNotIn("\u2014", p.label)
        w = FakeWin()
        with mock.patch.object(scroll, "WIN", w), \
                mock.patch.object(scroll, "_gaming", lambda: False):
            self.assertEqual(p.run(), "Scrolled up 2 pages.")
        self.assertEqual(len(w.wheels), 2)
        self.assertTrue(all(n > 0 for n in w.wheels))

    def test_plan_defaults_and_bad_args(self):
        p = scroll.plan("scroll", {})
        self.assertIn("down 1 page", p.label)
        p = scroll.plan("scroll", {"direction": "sideways", "pages": "x", "amount": "huge"})
        self.assertIn("down 1 page", p.label)
        self.assertIn("right 1 page", scroll.plan("scroll", {"direction": "right"}).label)
        self.assertIn("a bit", scroll.plan("scroll", {"amount": "bit"}).label)
        self.assertIsNone(scroll.plan("timer", {}))


class Wiring(unittest.TestCase):
    def test_registered(self):
        self.assertIn("scroll", extras.MODULES)
        self.assertLess(extras.MODULES.index("scroll"), extras.MODULES.index("typer"))
        self.assertLess(extras.MODULES.index("scroll"), extras.MODULES.index("labels"))
        self.assertLess(extras.MODULES.index("scroll"), extras.MODULES.index("fastlane"))
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.scroll"], scroll.ACTIONS)
        self.assertIn("scroll", catalog.all_actions())

    def test_card(self):
        cards = [e for e in catalog.entries("apps") if e["action"] == "scroll"]
        self.assertEqual(len(cards), 1)
        scroll.enable()
        try:
            for s in scroll.COMMANDS[0]["say"]:
                self.assertIsNotNone(scroll.match(s), s)
        finally:
            scroll.disable()

    def test_extras_routes_it(self):
        scroll.enable()
        try:
            with mock.patch.object(extras, "MODULES", ("profiles", "scroll", "fastlane")), \
                    mock.patch.object(extras, "_on", True):
                self.assertEqual(extras.match("Scroll."), args())
                self.assertEqual(extras.match("scroll up a bit"), args("up", amount="bit"))
                self.assertIsNone(extras.match("I was scrolling Instagram"))
                self.assertIsInstance(extras.plan("scroll", D1), tools.Plan)
        finally:
            scroll.disable()

    def test_not_phone_blocked(self):
        from jarvis import apphooks
        self.assertNotIn("scroll", apphooks.PHONE_BLOCKED)


if __name__ == "__main__":
    unittest.main()
