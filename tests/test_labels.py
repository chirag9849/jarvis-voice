"""Click by numbers (jarvis.labels, jarvis.labels_window). Fake windows, fake UI
Automation trees and OCR output, fake clicks and cursor: never the real mouse, windows or
screens. One test runs the real window calls on a hidden window far off every screen."""
import random
import unittest
from unittest import mock

import numpy as np

from jarvis import labels as L
from jarvis import labels_window as LW
from jarvis import target as target_
from jarvis import tools

WIN = (0, 0, 1600, 1000)
BRAVE_URL = "youtube.com/watch?v=abc123"


def el(typ, name, rect, **kw):
    d = {"type": typ, "name": name, "rect": rect, "offscreen": False, "enabled": True,
         "aid": "", "cls": "", "password": False, "ref": None}
    d.update(kw)
    return d


# Brave's own controls as UI Automation names them (read from Brave on this PC).
BRAVE_UIA = [
    el("TabItemControl", "Home - YouTube", (10, 0, 250, 40)),
    el("ButtonControl", "Close", (220, 8, 244, 32)),
    el("ButtonControl", "Back", (8, 46, 40, 78)),
    el("ButtonControl", "Reload", (80, 46, 112, 78)),
    el("EditControl", "Address and search bar", (130, 46, 1300, 78)),
    el("ButtonControl", "Brave Shields", (1310, 46, 1342, 78)),
]
# What Windows OCR answered for a YouTube watch page (words, x, y, w, h), page area only.
YT_OCR = [
    {"t": "Home Shorts Subscriptions",
     "w": [["Home", 21, 26, 40, 11], ["Shorts", 74, 26, 40, 11],
           ["Subscriptions", 127, 26, 87, 14]]},
    {"t": "Like Share Download Save",
     "w": [["Like", 400, 300, 30, 12], ["Share", 480, 300, 40, 12],
           ["Download", 560, 300, 70, 12], ["Save", 680, 300, 34, 12]]},
    {"t": "Subscribe", "w": [["Subscribe", 300, 300, 70, 12]]},
    {"t": "Delete", "w": [["Delete", 800, 300, 50, 12]]},
    {"t": "Buy now", "w": [["Buy", 900, 300, 26, 12], ["now", 930, 300, 26, 12]]},
    {"t": "Comment", "w": [["Comment", 1000, 300, 60, 12]]},
    {"t": "Play", "w": [["Play", 30, 500, 30, 12]]},
]
PAGE = (0, 90, 1600, 1000)


class FakeWindow:
    excluded = True

    def __init__(self):
        self.shows, self.hides, self.closed = [], 0, False
        self.ok = True

    def show(self, items, bounds, scale):
        self.shows.append((list(items), bounds, scale))
        return self.ok

    def hide(self):
        self.hides += 1

    def close(self):
        self.closed = True


class FakeDesk:
    """The Windows side, faked. Clicks are only recorded."""

    def __init__(self, exe="brave.exe", title="Some video - YouTube - Brave", url=BRAVE_URL,
                 elems=None, ocr_lines=None, content=PAGE, rect=WIN, scale=1.25):
        self.hwnd = 100
        self.fg = 100
        self._exe, self._title, self._url = exe, title, url
        self._rect = rect
        self.elems = list(BRAVE_UIA if elems is None else elems)
        self.ocr_lines = YT_OCR if ocr_lines is None else ocr_lines
        self.content = content
        self.scale = scale
        self.clicks = []
        self.cursor_pos = (5, 5)
        self.cursor_sets = []
        self.ocr_calls = 0
        self.page_same = True
        self.section = "Bluetooth & devices"

    # window facts
    def foreground(self):
        return self.fg

    def same_window(self, fg, hwnd):
        return bool(fg) and fg == hwnd

    def is_shell(self, hwnd):
        return hwnd == 1

    def rect(self, hwnd):
        return self._rect

    def exe(self, hwnd):
        return self._exe

    def title(self, hwnd):
        return self._title

    def url(self, hwnd):
        return self._url

    def dpi_scale(self, hwnd):
        return self.scale

    # what's there
    def uia_elements(self, hwnd, limit=4000):
        return list(self.elems), self.content

    def gray(self, rect):
        return np.full((rect[3] - rect[1], rect[2] - rect[0]), 200, np.uint8)

    def ocr(self, gray):
        self.ocr_calls += 1
        return self.ocr_lines

    def labels_at(self, x, y):
        out = []
        for e in self.elems:
            l, t, r, b = e["rect"]
            if l <= x < r and t <= y < b:
                out.append((e["type"], e["name"]))
        out.reverse()                         # deepest (last listed) first
        return out[:4]

    def settings_section(self, hwnd):
        return self.section

    def still_there(self, t, under):
        if t.source == "uia":
            return L.uia_still_there(t, under)
        return self.page_same

    # acting (recorded only)
    def click(self, x, y, count=1):
        self.clicks.append((x, y, count))

    def cursor(self):
        return self.cursor_pos

    def set_cursor(self, x, y):
        self.cursor_sets.append((x, y))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(desk=None, **cfg):
    desk = desk or FakeDesk()
    win = FakeWindow()
    clock = Clock()
    inst = L.Labels(dict({"ocr": "auto"}, **cfg), desk=desk, window=win, clock=clock)
    return inst, desk, win, clock


def target(inst, name):
    sc = inst.shown or inst.scan(100)
    return next(t for t in sc.targets if t.name == name)


# ---- words ----------------------------------------------------------------------------------------

class MatchTest(unittest.TestCase):
    def test_show_and_hide(self):
        for s in ("show numbers", "Show the numbers.", "Hey Jarvis, show labels",
                  "number the buttons", "label this", "numbers dikhao",
                  "show numbers on the screen", "put numbers on the page",
                  "show me what I can click", "label the links please"):
            self.assertEqual(L.match(s), ("labels", {"op": "show"}), s)
        for s in ("hide numbers", "Hide the labels.", "numbers off", "turn off the numbers",
                  "numbers hatao", "get rid of the numbers", "stop showing numbers"):
            self.assertEqual(L.match(s), ("labels", {"op": "hide"}), s)

    def test_click_numbers(self):
        cases = {"click 7": 7, "Click number 12.": 12, "click on 3": 3, "tap 4": 4,
                 "click seven": 7, "click twenty one": 21, "Click #9": 9,
                 "click no 5": 5, "7 pe click karo": 7, "number 12 pe click karo": 12,
                 "number saat dabao": 7, "select 2": 2, "press number 6": 6,
                 "Jarvis, click 15 please": 15}
        for s, n in cases.items():
            got = L.match(s)
            self.assertIsNotNone(got, s)
            self.assertEqual(got[1]["op"], "click", s)
            self.assertEqual(got[1]["n"], n, s)

    def test_not_requests(self):
        for s in ("he said click 7", "I clicked the link yesterday", "don't click that",
                  "click here", "click the link below", "click the link in the description",
                  "click it", "click this", "I need to click the third link later",
                  "click", "numbers", "show", "smash that like button and click here",
                  "we should show numbers to the client", "click the bar",
                  "I'll click it tomorrow", "the third link was broken", "show me the money"):
            self.assertIsNone(L.match(s), s)

    def test_second_hearing_must_agree_for_clicks(self):
        self.assertIsNone(L.match("click 17", alt="click 70"))
        self.assertIsNone(L.match("click 17", alt="Lick seventeen times"))
        self.assertIsNotNone(L.match("click 17", alt="Click seventeen."))
        # show / hide change nothing on the page: the first hearing is enough
        self.assertEqual(L.match("show numbers", alt="so numbers")[1]["op"], "show")

    def test_asks_is_looser(self):
        self.assertEqual(L.asks("can you click on number five for me")[1]["n"], 5)
        self.assertEqual(L.asks("I want you to show numbers")[1]["op"], "show")
        self.assertIsNone(L.asks("he wanted to click 5"))

    def test_command_examples_really_match(self):
        for c in L.COMMANDS:
            self.assertEqual(c["bucket"], "apps")
            self.assertIn(c["action"], L.ACTIONS)
            for s in c["say"]:
                self.assertIsNotNone(L.match(s), s)
            for text in [c["does"], *c["notes"], *c["say"]]:
                self.assertNotIn("\u2014", text)

    def test_parse_number(self):
        self.assertEqual(L.parse_number("forty-two"), 42)
        self.assertEqual(L.parse_number("das"), 10)
        self.assertIsNone(L.parse_number("lots"))


# ---- targets ---------------------------------------------------------------------------------------

class FakeCtrl:
    def __init__(self, typ, name, rect, kids=(), boom=False, **kw):
        self.ControlTypeName, self.Name = typ, name
        self.BoundingRectangle = mock.Mock(left=rect[0], top=rect[1], right=rect[2],
                                           bottom=rect[3])
        self.kids, self.boom = list(kids), boom
        self.IsOffscreen = kw.get("off", False)
        self.IsEnabled = kw.get("enabled", True)
        self.AutomationId = kw.get("aid", "")
        self.ClassName = ""
        self.IsPassword = kw.get("password", False)

    def GetChildren(self):
        if self.boom:
            raise OSError("COMError: the window closed")       # like comtypes' COMError
        return self.kids


class TargetsTest(unittest.TestCase):
    def test_filters(self):
        elems = [el("ButtonControl", "Play", (10, 10, 50, 40)),
                 el("ButtonControl", "Hidden", (10, 50, 50, 80), offscreen=True),
                 el("ButtonControl", "Greyed", (60, 10, 100, 40), enabled=False),
                 el("ButtonControl", "Speck", (200, 10, 203, 13)),
                 el("ListItemControl", "Whole list", (0, 0, 1600, 900)),
                 el("TextControl", "Just text", (300, 10, 400, 30)),
                 el("HyperlinkControl", "Half off screen", (1580, 10, 1700, 40)),
                 el("ComboBoxControl", "Address Bar", (400, 46, 1200, 78)),
                 el("EditControl", "Address Bar", (400, 46, 1200, 78))]
        got = L.from_elements(elems, WIN)
        names = [t.name for t in got]
        self.assertEqual(names, ["Play", "Half off screen", "Address Bar"])
        self.assertEqual(got[1].rect, (1580, 10, 1600, 40))     # only the visible part
        self.assertEqual(got[2].kind, "box")

    def test_walk_survives_a_window_closing(self):
        tree = FakeCtrl("WindowControl", "Spotify", WIN, kids=[
            FakeCtrl("PaneControl", "", WIN, kids=[
                FakeCtrl("ButtonControl", "Play", (10, 10, 50, 40)),
                FakeCtrl("PaneControl", "gone", (0, 0, 5, 5), boom=True),
                FakeCtrl("HyperlinkControl", "Liked Songs", (10, 60, 200, 90))])])
        elems = L.walk_tree(tree)
        got = [t.name for t in L.from_elements(elems, WIN)]
        self.assertEqual(sorted(got), ["Liked Songs", "Play"])

    def test_ocr_lines_split_at_wide_gaps(self):
        got = L.ocr_targets(YT_OCR[:2], (100, 200, 1700, 1100))
        self.assertEqual([t.name for t in got],
                         ["Home", "Shorts", "Subscriptions", "Like", "Share", "Download",
                          "Save"])
        home = got[0]
        self.assertEqual(home.kind, "text")
        self.assertEqual(home.source, "ocr")
        # picture pixels -> screen: offset by the region, padded 2 px
        self.assertEqual(home.rect, (100 + 19, 200 + 24, 100 + 63, 200 + 39))

    def test_ocr_keeps_word_groups_and_drops_specks(self):
        lines = [{"t": "Play all | x", "w": [["Play", 21, 86, 26, 14], ["all", 51, 86, 15, 11],
                                            ["|", 200, 86, 2, 11], ["x", 260, 86, 6, 6]]}]
        got = L.ocr_targets(lines, (0, 0, 800, 600))
        self.assertEqual([t.name for t in got], ["Play all"])

    def test_ocr_scale_maps_back(self):
        # a 1.5x picture: picture pixels / 1.5 + region offset
        lines = [{"t": "Next", "w": [["Next", 150, 300, 60, 21]]}]
        t = L.ocr_targets(lines, (1000, 500, 2000, 1500), 1.5)[0]
        self.assertEqual(t.rect, (1000 + 98, 500 + 198, 1000 + 142, 500 + 216))

    def test_merge_prefers_uia_and_names_blank_buttons(self):
        uia = [L.Target("Play", "button", "ButtonControl", (10, 10, 60, 40)),
               L.Target("", "button", "ButtonControl", (100, 10, 160, 40))]
        ocr = [L.Target("Play", "text", L.OCR_CTRL, (14, 15, 50, 30), "ocr"),
               L.Target("Mixes", "text", L.OCR_CTRL, (104, 15, 150, 30), "ocr"),
               L.Target("Shorts", "text", L.OCR_CTRL, (300, 15, 350, 30), "ocr")]
        got = L.merge(uia, ocr)
        self.assertEqual([(t.name, t.source) for t in got],
                         [("Play", "uia"), ("Mixes", "uia"), ("Shorts", "ocr")])

    def test_reading_order_is_stable(self):
        ts = [L.Target(f"r{r}c{c}", "button", "ButtonControl",
                       (c * 100 + (3 if c % 2 else 0), r * 50 + (2 if c % 2 else 0),
                        c * 100 + 60, r * 50 + 30))
              for r in range(4) for c in range(5)]
        first = [(t.n, t.name) for t in L.reading_order(ts)]
        for seed in range(5):
            shuffled = ts[:]
            random.Random(seed).shuffle(shuffled)
            self.assertEqual([(t.n, t.name) for t in L.reading_order(shuffled)], first)
        self.assertEqual(first[:6], [(1, "r0c0"), (2, "r0c1"), (3, "r0c2"), (4, "r0c3"),
                                     (5, "r0c4"), (6, "r1c0")])

    def test_picking(self):
        ts = L.reading_order([
            L.Target("Home", "link", "HyperlinkControl", (10, 10, 60, 30)),
            L.Target("Search", "box", "EditControl", (100, 10, 400, 30)),
            L.Target("News", "link", "HyperlinkControl", (10, 50, 60, 70)),
            L.Target("Play", "button", "ButtonControl", (100, 50, 160, 70)),
            L.Target("Play all", "button", "ButtonControl", (200, 50, 260, 70)),
            L.Target("Sports", "link", "HyperlinkControl", (10, 90, 60, 110))])
        self.assertEqual(L.by_name(ts, "play")[0].name, "Play")         # exact beats prefix
        self.assertEqual(L.by_name(ts, "play all")[0].name, "Play all")
        self.assertEqual(L.by_number(ts, 2).name, "Search")


# ---- DPI and the tag layout ---------------------------------------------------------------------------

class DpiLayoutTest(unittest.TestCase):
    def test_scale_and_sizes(self):
        self.assertEqual(LW.scale_of_dpi(96), 1.0)
        self.assertEqual(LW.scale_of_dpi(120), 1.25)           # his main screen
        self.assertEqual(LW.scale_of_dpi(None), 1.0)
        w1, h1 = LW.tag_size("12", 1.0)
        w2, h2 = LW.tag_size("12", 1.25)
        self.assertEqual((w1, h1), (2 * 7 + 8 + 2, 12 + 4 + 2))
        self.assertGreater(w2, w1)
        self.assertGreater(h2, h1)
        self.assertGreater(LW.tag_size("123", 1.0)[0], w1)

    def test_layout_stays_in_window_and_avoids_overlap(self):
        bounds = (1920, 0, 3840, 1080)                         # the middle screen
        items = [("1", (1915, -5, 1990, 30)), ("2", (1922, 2, 1990, 30)),
                 ("3", (3835, 1075, 3900, 1100))]
        tags = LW.layout(items, bounds, 1.0)
        for t in tags:
            self.assertGreaterEqual(t.x, bounds[0])
            self.assertGreaterEqual(t.y, bounds[1])
            self.assertLessEqual(t.x + t.w, bounds[2])
            self.assertLessEqual(t.y + t.h, bounds[3])
        a, b = tags[0], tags[1]
        self.assertFalse(a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and
                         b.y < a.y + a.h)

    def test_render_one_picture(self):
        tags = LW.layout([("1", (100, 100, 150, 130)), ("27", (300, 200, 350, 230))],
                         (0, 0, 1000, 1000), 1.25)
        img, x, y = LW.render(tags, 1.25)
        self.assertEqual((x, y), (100, 100))
        self.assertEqual(img.mode, "RGBA")
        a = np.asarray(img)
        self.assertEqual(a[2, 2, 3], 235)                       # inside the first tag
        self.assertEqual(a[img.height // 2, img.width // 2, 3], 0)   # between tags: clear
        self.assertIsNone(LW.render([], 1.0))


# ---- the whole feature on fake windows ---------------------------------------------------------------

class FlowTest(unittest.TestCase):
    def test_show_numbers_on_a_youtube_page(self):
        inst, desk, win, _ = make()
        msg = inst.show()
        self.assertTrue(msg.startswith(f"{len(inst.shown.targets)} numbers on YouTube."), msg)
        self.assertIn("Say 'click' and a number.", msg)
        self.assertEqual(desk.ocr_calls, 1)
        items, bounds, scale = win.shows[-1]
        self.assertEqual((bounds, scale), (WIN, 1.25))
        self.assertEqual([i[0] for i in items], [str(n + 1) for n in range(len(items))])
        sources = {t.source for t in inst.shown.targets}
        self.assertEqual(sources, {"uia", "ocr"})
        # OCR only read the page, below Brave's own bar
        self.assertTrue(all(t.rect[1] >= PAGE[1] for t in inst.shown.targets
                            if t.source == "ocr"))

    def test_click_a_number(self):
        inst, desk, win, _ = make()
        inst.show()
        t = target(inst, "Shorts")
        got = inst.click_number(t.n)
        self.assertEqual(got, f"Clicked {t.n}, 'Shorts'.")
        self.assertEqual(desk.clicks, [(t.center[0], t.center[1], 1)])
        self.assertEqual(desk.cursor_sets, [(5, 5)])            # cursor put back
        self.assertIsNone(inst.shown)                            # tags gone after a click
        self.assertGreaterEqual(win.hides, 1)

    def test_window_changed_refuses(self):
        inst, desk, _, _ = make()
        inst.show()
        n = target(inst, "Shorts").n
        desk.fg = 200
        self.assertEqual(inst.click_number(n), L.CHANGED)
        self.assertEqual(desk.clicks, [])
        inst, desk, _, _ = make()
        inst.show()
        desk._rect = (10, 0, 1610, 1000)                         # moved
        self.assertEqual(inst.click_number(1), L.CHANGED)
        self.assertEqual(desk.clicks, [])

    def test_page_changed_refuses(self):
        inst, desk, _, _ = make()
        inst.show()
        desk.page_same = False                                   # scrolled under the tags
        self.assertEqual(inst.click_number(target(inst, "Shorts").n), L.PAGE_CHANGED)
        self.assertEqual(desk.clicks, [])

    def test_hard_tier_refused(self):
        for name in ("Delete", "Buy now", "Comment", "Download", "Share"):
            inst, desk, _, _ = make()
            inst.show()
            got = inst.click_number(target(inst, name).n)
            self.assertIsInstance(got, L.Restricted, name)
            self.assertTrue(got.restricted)
            self.assertIn(name, got)
            self.assertEqual(desk.clicks, [], name)

    def test_send_button_refused_and_password_box(self):
        desk = FakeDesk(exe="notepadplus.exe", url="", title="Feedback", ocr_lines=[],
                        elems=[el("ButtonControl", "Send", (10, 10, 80, 40)),
                               el("EditControl", "Password", (10, 60, 300, 90),
                                  password=True),
                               el("EditControl", "Card number", (10, 100, 300, 130))]
                        + [el("ButtonControl", f"B{i}", (400, 10 + 40 * i, 460, 40 + 40 * i))
                           for i in range(8)])
        inst, desk, _, _ = make(desk)
        inst.show()
        for name in ("Send", "Password", "Card number"):
            got = inst.click_number(target(inst, name).n)
            self.assertIsInstance(got, L.Restricted, name)
            inst.show()
        self.assertEqual(desk.clicks, [])

    def test_like_needs_allowed_allowed_bound_to_window_and_page(self):
        inst, desk, _, _ = make()
        inst.show()
        got = inst.click_number(target(inst, "Like").n)
        self.assertIsInstance(got, tools.Confirm)
        self.assertEqual(got.question, "Click 'Like' on YouTube? Say 'allowed, allowed'.")
        self.assertEqual(got.kind, "like")
        self.assertTrue(got.at_once)
        self.assertEqual(desk.clicks, [])
        done = got.resume()
        self.assertTrue(done.startswith("Clicked"), done)
        self.assertEqual(len(desk.clicks), 1)
        # another page by the time he says it: nothing clicked
        inst, desk, _, _ = make()
        inst.show()
        c = inst.click_number(target(inst, "Subscribe").n)
        self.assertFalse(c.at_once)
        desk._url = "youtube.com.evil.example/watch"
        from jarvis import agent
        self.assertEqual(c.resume(), agent.CHANGED_MSG)
        desk._url = BRAVE_URL
        desk.fg = 300
        self.assertEqual(c.resume(), agent.CHANGED_MSG)
        self.assertEqual(desk.clicks, [])

    def test_like_gone_after_ok(self):
        inst, desk, _, _ = make()
        inst.show()
        c = inst.click_number(target(inst, "Like").n)
        desk.ocr_lines = [x for x in YT_OCR if not x["t"].startswith("Like")]
        from jarvis import agent
        self.assertEqual(c.resume(), agent.CHANGED_MSG)
        self.assertEqual(desk.clicks, [])

    def test_which_buttons_go_at_once(self):
        for name in ("Like", "like this video along with 1,234 other people", "Dislike this video", "Follow @aman",
                     "Unfollow", "Save", "Save to playlist", "Add to Liked Songs", "Watch later", "Bookmark"):
            self.assertTrue(L.FREE_LABEL.match(name), name)
        for name in ("Subscribe", "Unsubscribe", "Save password", "Don't save", "Save and send", "Add to cart",
                     "Follow and share location", "Like and subscribe", "Close"):
            self.assertFalse(L.FREE_LABEL.match(name), name)

    def test_close_tab_goes_at_once(self):
        inst, desk, _, _ = make()
        inst.show()
        close = next(t for t in inst.shown.targets if t.name == "Close")
        got = inst.click_number(close.n)
        self.assertIsInstance(got, tools.Confirm)
        self.assertEqual(got.kind, "close")
        self.assertIn("Close 'Home - YouTube'", got.question)
        self.assertTrue(got.at_once)

    def test_chat_and_mail_are_look_only(self):
        for url, exe in (("web.whatsapp.com/", "brave.exe"), ("", "whatsapp.exe"),
                         ("mail.google.com/mail/u/0/#inbox", "brave.exe")):
            desk = FakeDesk(exe=exe, url=url, title="WhatsApp")
            inst, desk, _, _ = make(desk)
            msg = inst.show()
            self.assertIn("only to look", msg)
            got = inst.click_number(1)
            self.assertIsInstance(got, L.Restricted)
            self.assertEqual(desk.clicks, [])

    def test_blocked_pages_get_no_numbers(self):
        desk = FakeDesk(url="youtube.com/paid_memberships")
        inst, desk, win, _ = make(desk)
        got = inst.show()
        self.assertIsInstance(got, L.Restricted)
        self.assertEqual(win.shows, [])

    def test_click_by_name(self):
        inst, desk, _, _ = make()
        got = inst.click_named("play")
        self.assertTrue(got.startswith("Clicked"), got)
        self.assertIn("Play", got)
        miss = inst.click_named("rewind")
        self.assertIn("couldn't find", miss)
        self.assertIsInstance(miss, tools.Failed)      # so the small agent goes on
        c = inst.click_named("like")
        self.assertIsInstance(c, tools.Confirm)

    def test_explorer_programs_refused(self):
        elems = [el("ListItemControl", "setup.exe", (20, 100, 400, 130)),
                 el("ListItemControl", "Movie.mkv", (20, 140, 400, 170))] + \
                [el("ButtonControl", f"B{i}", (500, 10 + 40 * i, 560, 40 + 40 * i))
                 for i in range(8)]
        desk = FakeDesk(exe="explorer.exe", url="", title="Downloads", elems=elems,
                        ocr_lines=[])
        inst, desk, _, _ = make(desk)
        self.assertIsInstance(inst.click_named("setup.exe"), L.Restricted)
        self.assertTrue(inst.click_named("movie mkv").startswith("Clicked"))
        self.assertEqual(len(desk.clicks), 1)

    def test_settings_security_refused_and_changes_need_ok(self):
        elems = [el("ListItemControl", "Privacy & security", (10, 300, 300, 330)),
                 el("ButtonControl", "Turn on Bluetooth", (400, 100, 600, 130))] + \
                [el("ButtonControl", f"B{i}", (700, 10 + 40 * i, 760, 40 + 40 * i))
                 for i in range(8)]
        desk = FakeDesk(exe="systemsettings.exe", url="", title="Settings", elems=elems,
                        ocr_lines=[])
        inst, desk, _, _ = make(desk)
        self.assertIsInstance(inst.click_named("privacy security"), L.Restricted)
        c = inst.click_named("turn on bluetooth")
        self.assertIsInstance(c, tools.Confirm)
        self.assertEqual(c.kind, "settings")
        desk.section = "Privacy & security"
        self.assertIsInstance(inst.click_named("turn on bluetooth"), L.Restricted)
        self.assertEqual(desk.clicks, [])

    def test_no_numbers_and_no_window(self):
        inst, desk, _, _ = make()
        self.assertIn("Say 'show numbers' first", inst.click_number(3))
        inst.show()
        self.assertIn("There's no number 99", inst.click_number(99))
        desk.fg = 1                                                # the desktop
        inst2, desk2, _, _ = make()
        desk2.fg = 1
        self.assertIn("no app window", inst2.show())

    def test_tags_go_away(self):
        inst, desk, win, clock = make()
        inst.show()
        self.assertTrue(inst.watch_step())
        clock.t += 61
        self.assertFalse(inst.watch_step())
        self.assertIsNone(inst.shown)
        inst.show()
        desk.fg = 200
        self.assertFalse(inst.watch_step())
        self.assertIsNone(inst.shown)
        desk.fg = 100
        inst.show()
        desk._rect = (0, 0, 1500, 900)
        self.assertFalse(inst.watch_step())
        inst.stop()
        self.assertTrue(win.closed)

    def test_ocr_off_and_auto(self):
        inst, desk, _, _ = make(ocr="off")
        inst.show()
        self.assertEqual(desk.ocr_calls, 0)
        many = [el("ButtonControl", f"B{i}", (10, 10 + 40 * i, 60, 40 + 40 * i))
                for i in range(10)]
        desk = FakeDesk(exe="spotify.exe", url="", title="Spotify", elems=many)
        inst, desk, _, _ = make(desk)
        inst.show()
        self.assertEqual(desk.ocr_calls, 0)                       # an app with a full tree
        desk = FakeDesk(exe="game.exe", url="", title="Launcher", elems=many[:2])
        inst, desk, _, _ = make(desk)
        inst.show()
        self.assertEqual(desk.ocr_calls, 1)                       # almost nothing in it

    def test_max_labels(self):
        many = [el("ButtonControl", f"B{i}", (10 + 70 * (i % 20), 10 + 40 * (i // 20),
                                              70 + 70 * (i % 20), 40 + 40 * (i // 20)))
                for i in range(300)]
        desk = FakeDesk(exe="app.exe", url="", title="Big", elems=many, ocr_lines=[])
        inst, _, _, _ = make(desk, max_labels=150)
        inst.show()
        self.assertEqual(len(inst.shown.targets), 150)
        self.assertEqual(inst.shown.targets[0].name, "B0")


class SceneDesk(FakeDesk):
    """A desk that also has control mode's reader (control_see.See.scene) and can tell the page from the browser."""

    def __init__(self, items=(), shut="", complete=True, page=(), **kw):
        super().__init__(**kw)
        self.elems += list(page)
        self.got = target_.Scene(100, view=PAGE, items=list(items), shut=shut, complete=complete)

    def scene(self, hwnd):
        return self.got

    def outside_page(self, x, y):
        return y < PAGE[1]


def item(name, role, rect, **kw):
    return target_.Item(f"e{rect[0]}{rect[1]}", name, role, rect, **kw)


class SceneTest(unittest.TestCase):
    ITEMS = [item("Inside Job", "link", (0, 300, 260, 440)), item("Inside Job", "link", (260, 300, 520, 440)),
             item("Paradise PD", "link", (520, 300, 780, 440)), item("Trailer", "group", (20, 500, 200, 540)),
             item("Start game", "text", (300, 500, 420, 520), source="ocr"),
             item("Greyed", "button", (20, 600, 90, 620), enabled=False), item("Far", "link", (1700, 300, 1900, 440), off=True)]

    def test_the_page_comes_from_the_scene(self):
        inst, desk, _, _ = make(SceneDesk(self.ITEMS, page=[el("HyperlinkControl", "Old", (900, 300, 990, 320)),
                                                            el("EditControl", "Card number", (900, 400, 990, 420))]))
        inst.show()
        self.assertEqual(desk.ocr_calls, 0)
        page = [t.name for t in inst.shown.targets if t.rect[1] >= PAGE[1]]
        self.assertEqual(page, ["Inside Job", "Inside Job", "Paradise PD", "Card number", "Trailer", "Start game"])
        self.assertIn("Back", [t.name for t in inst.shown.targets])         # the browser's own bars stay
        self.assertIsInstance(inst.click_number(target(inst, "Card number").n), L.Restricted)
        second = [t for t in inst.shown.targets if t.name == "Inside Job"][1]
        desk.elems.append(el("HyperlinkControl", "Inside Job", second.rect))
        self.assertEqual(inst.click_number(second.n), f"Clicked {second.n}, 'Inside Job'.")
        self.assertEqual(desk.clicks, [(390, 370, 1)])

    def test_what_only_the_picture_shows_is_clicked_while_it_is_still_there(self):
        inst, desk, _, _ = make(SceneDesk(self.ITEMS))
        inst.show()
        desk.page_same = False
        self.assertEqual(inst.click_named("start game"), L.PAGE_CHANGED)
        desk.page_same = True
        self.assertTrue(inst.click_named("start game").startswith("Clicked"))

    def test_its_own_reading_where_the_scene_gives_less(self):
        for kw in ({"shut": "I don't read this page"}, {"items": self.ITEMS, "complete": False}, {}):
            inst, desk, _, _ = make(SceneDesk(**kw))
            inst.show()
            self.assertEqual(desk.ocr_calls, 1, kw)
            self.assertIn("Shorts", [t.name for t in inst.shown.targets])

    def test_the_browsers_own_bars_are_not_the_page(self):
        """"Click the Netflix tab" was refused because the page in front was a chat (26 Dec 2026)."""
        for url in ("web.whatsapp.com/", "mail.google.com/mail/u/0/#inbox", "youtube.com/paid_memberships"):
            inst, desk, _, _ = make(SceneDesk(shut="private", url=url, page=[el("HyperlinkControl", "Asha", (20, 300, 200, 320))]))
            desk.elems.insert(0, el("TabItemControl", "Netflix", (260, 0, 500, 40)))
            self.assertIsInstance(inst.click_named("asha"), L.Restricted, url)
            self.assertEqual(desk.clicks, [])
            self.assertTrue(inst.click_named("netflix").startswith("Clicked"), url)
            self.assertEqual(desk.clicks, [(380, 20, 1)])
            self.assertIsInstance(inst.click_named("close"), tools.Confirm)     # judged like on any page
        # Windows doesn't say that it stands outside the page, or it stands where the page is: as strict as before.
        for desk in (FakeDesk(url="web.whatsapp.com/"), SceneDesk(shut="private", url="web.whatsapp.com/", content=None)):
            inst, desk, _, _ = make(desk)
            self.assertIsInstance(inst.click_named("back"), L.Restricted)
        inst, desk, _, _ = make(SceneDesk(shut="private", url="web.whatsapp.com/", content=WIN))
        self.assertIsInstance(inst.click_named("back"), L.Restricted)


class OutsidePageTest(unittest.TestCase):
    def ask(self, *up):
        """up: (control type, class) of what is at the point and around it."""
        c = None
        for typ, cls in reversed(up):
            c = mock.Mock(ControlTypeName=typ, ClassName=cls, GetParentControl=mock.Mock(return_value=c))
        auto = mock.Mock(ControlFromPoint=mock.Mock(return_value=c))
        with mock.patch.dict("sys.modules", uiautomation=auto):
            return L.Desktop(ocr=mock.Mock()).outside_page(5, 5)

    def test_only_when_the_window_is_reached_and_no_page_is_on_the_way(self):
        top = ("WindowControl", "Chrome_WidgetWin_1")
        self.assertTrue(self.ask(("TabItemControl", "Tab"), ("PaneControl", ""), top))
        self.assertFalse(self.ask(("TabItemControl", ""), ("DocumentControl", ""), ("PaneControl", ""), top))
        self.assertFalse(self.ask(("PaneControl", "Chrome_RenderWidgetHostHWND"), top))
        self.assertFalse(self.ask(("TabItemControl", "Tab")))
        self.assertFalse(self.ask())


class PlaceNameTest(unittest.TestCase):
    """A friendly name only at the site's own address; every other address shows itself."""

    def test_the_real_sites_keep_their_names(self):
        for host, name in (
                ("youtube.com", "YouTube"), ("m.youtube.com", "YouTube"), ("music.youtube.com", "YouTube"),
                ("netflix.com", "Netflix"), ("open.spotify.com", "Spotify"), ("google.com", "Google"),
                ("mail.google.com", "Google"), ("docs.google.com", "Google"), ("google.de", "Google"),
                ("github.com", "GitHub"), ("gist.github.com", "GitHub"), ("in.linkedin.com", "LinkedIn"),
                ("old.reddit.com", "Reddit"), ("amazon.in", "Amazon"), ("amazon.com", "Amazon"),
                ("music.amazon.in", "Amazon"), ("amazon.de", "Amazon"), ("instagram.com", "Instagram"),
                ("chatgpt.com", "ChatGPT"), ("behance.net", "Behance"), ("x.com", "X"), ("twitter.com", "X"),
                ("Amazon.In.", "Amazon"), ("amazon.co.uk", "amazon.co.uk"), ("google.co.in", "google.co.in"),
                ("news.example.org", "news.example.org")):
            self.assertEqual(L.place_name("brave.exe", host), name, host)
        for exe, name in (("spotify.exe", "Spotify"), ("notepad.exe", "Notepad"), ("brave.exe", "Brave")):
            self.assertEqual(L.place_name(exe, ""), name)

    def test_no_other_address_gets_a_name(self):
        names = set(L.SITE_NAMES.values())
        for core in L.SITE_NAMES:
            for host in (f"{core}.shop", f"{core}.xyz", f"{core}.co", f"{core}.com.co", f"{core}.ai", f"{core}.io",
                         f"{core}-pay.com", f"pay-{core}.com", f"{core}pay.com", f"my{core}.com", f"{core}.evil.com",
                         f"{core}.com.evil.com", f"{core}.com-login.net", f"www.{core}.evil.in", f"{core}.pages.dev",
                         f"{core}.com.shop", f"{core}", f"pay.{core}.shop", f"{core}..com", f"{core}_.com"):
                got = L.place_name("brave.exe", host)
                self.assertEqual(got, host)
                self.assertNotIn(got, names)
        for host in ("arnazon.com", "amaz0n.com", "somebody.github.io", "sites.google.com", "script.google.com",
                     "amazon.com.secure-pay.in", "192.168.1.5"):
            self.assertEqual(L.place_name("brave.exe", host), host)

    def test_letters_that_only_look_like_ours_are_seen(self):
        for host, shown in (("\u0430mazon.com", "xn--mazon-3ve.com"), ("goog\u04cfe.com", None),
                            ("ama\u200bzon.com", None), ("pay.\u0430m\u0430zon.in", None)):
            got = L.place_name("brave.exe", host)
            self.assertTrue(got.isascii() and "xn--" in got, got)
            if shown:
                self.assertEqual(got, shown)

    def test_the_question_names_the_address(self):
        from jarvis import typer
        ctx = typer.Ctx(1, "brave.exe", "Amazon.in", "https://amazon.shop/pay", "ok", "", (0, 0, 9, 9),
                        typer._host("https://amazon.shop/pay"))
        self.assertEqual(typer._place(ctx), "amazon.shop")


class ModuleTest(unittest.TestCase):
    def tearDown(self):
        L.stop()

    def test_plan_contract(self):
        self.assertIsNone(L.plan("media", {}))
        self.assertFalse(L.enabled())
        p = L.plan("labels", {"op": "show"})
        self.assertEqual(p.run(), "Click by numbers is off.")
        with self.assertRaises(tools.ToolError):
            L.plan("labels", {"op": "wave"})
        with self.assertRaises(tools.ToolError):
            L.plan("labels", {"op": "click"})
        with self.assertRaises(tools.ToolError):
            L.plan("labels", {"op": "click", "n": "seven"})
        desk, win = FakeDesk(), FakeWindow()
        L.enable({}, desk=desk, window=win, clock=Clock())
        self.assertTrue(L.enabled())
        self.assertIn("numbers on YouTube", L.plan("labels", {"op": "show"}).run())
        p = L.plan("labels", {"op": "click", "n": 1})
        self.assertEqual(p.label, "Click 1")
        self.assertTrue(p.run().startswith("Clicked 1"))
        self.assertEqual(L.plan("labels", {"op": "hide"}).run(), "Numbers hidden.")
        self.assertTrue(L.targets(100))
        self.assertIsInstance(L.click_named("like"), tools.Confirm)
        L.stop()
        self.assertFalse(L.enabled())
        self.assertTrue(win.closed)

    def test_defaults(self):
        self.assertEqual(L.ACTIONS, frozenset({"labels"}))
        self.assertEqual(L.DEFAULTS["timeout_s"], 60.0)

    def test_no_em_dash_in_sources(self):
        import inspect
        for mod in (L, LW):
            self.assertNotIn("\u2014", inspect.getsource(mod))
        self.assertNotIn("\u2014", L.SCRIPT.read_text(encoding="utf-8"))

    def test_ocr_helper_protocol(self):
        """The bytes sent to ocr.ps1: one JSON line, then the gray pixels."""
        h = L.OcrHelper()
        sent = []

        answers = []

        class Proc:
            stdin = mock.Mock(write=lambda b: sent.append(b),
                              flush=lambda: h._lines.put(answers.pop(0)))

            def poll(self):
                return None

            def kill(self):
                pass
        h._proc = Proc()
        answers.append(b'{"ok":true,"ms":5,"lines":[{"t":"Hi","w":[["Hi",1,2,3,4]]}]}\r\n')
        got = h.recognize(np.zeros((2, 3), np.uint8))
        self.assertEqual(got, [{"t": "Hi", "w": [["Hi", 1, 2, 3, 4]]}])
        head, _, rest = sent[0].partition(b"\n")
        self.assertEqual(json_load(head), {"cmd": "ocr", "w": 3, "h": 2, "n": 6})
        self.assertEqual(rest, bytes(6))
        answers.append(b'{"ok":false,"error":"no OCR language on this PC"}\n')
        with self.assertRaises(RuntimeError):
            h.recognize(np.zeros((2, 3), np.uint8))


def json_load(b):
    import json
    return json.loads(b)


class RealWindowsCallsTest(unittest.TestCase):
    """The real CreateWindowEx / UpdateLayeredWindow / ShowWindow calls, on a made-up
    screen far outside every real one, so nothing appears on the owner's screens."""
    OFF = (-9000, -9000, -7080, -7920)

    def test_tags_really_draw_show_and_hide(self):
        from ctypes import wintypes
        w = LW.LabelWindow()
        try:
            items = [("1", (-8990, -8990, -8900, -8960)), ("2", (-8800, -8990, -8700, -8960)),
                     ("27", (-8990, -8500, -8900, -8470))]
            for _ in range(2):                               # show, hide, show again
                self.assertTrue(w.show(items, self.OFF, 1.25), "Windows refused the draw")
                self.assertTrue(w.hwnd)
                self.assertTrue(w.last_ok)
                self.assertTrue(LW._u32.IsWindowVisible(wintypes.HWND(w.hwnd)))
                l, t, r, b = w.rect()
                self.assertGreater(r - l, 20)
                self.assertGreaterEqual(l, self.OFF[0])
                self.assertLessEqual(r, self.OFF[2])
                self.assertLessEqual(b, self.OFF[3])
                ex = LW._u32.GetWindowLongW(wintypes.HWND(w.hwnd), LW.GWL_EXSTYLE)
                for flag in (LW.WS_EX_LAYERED, LW.WS_EX_TRANSPARENT, LW.WS_EX_NOACTIVATE,
                             LW.WS_EX_TOPMOST, LW.WS_EX_TOOLWINDOW):
                    self.assertTrue(ex & flag, hex(flag))
                w.hide()
                self.assertFalse(LW._u32.IsWindowVisible(wintypes.HWND(w.hwnd)))
            self.assertTrue(w.excluded)                      # left out of captures
        finally:
            w.close()
        self.assertEqual(w.hwnd, 0)


if __name__ == "__main__":
    unittest.main()
