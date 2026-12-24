"""Control mode: a right click, and the menu it brings up (owner, 23 Dec 2026: "Why isn't it able to do right-click?").
Made-up desks and screens only: no real window, mouse, key or model."""
import threading
import time
import types
import unittest

import tests  # noqa: F401  (Windows stubs)
from jarvis import agent, control_brain as cb, control_hands as ch, control_see as cs, control_tier
from jarvis.control_parts import Said
from test_control_attack2 import Look
from test_control_hands import B, PAGE, Base, Ctl, FakeSee, goes
from test_control_see import A, FakeScreen, Raw, page, see
from test_control_talk import Script
from test_control_tier import few

ITEM, ROW, POPUP = "MenuItemControl", "ListItemControl", 77
FOLDER = ["explorer.exe", "Downloads", "", (0, 0, 1200, 900)]
RIGHT = ("click", {"id": "e1", "how": "right"})


class MenuSee(FakeSee):
    """menu_before, menu and menu_up as jarvis/control_see.py has them; the entries come up with the click."""
    readable = True

    def menu_before(self, eid):
        return frozenset(), frozenset()

    def menu(self, eid, before, limit=0):
        if not self.desk.up or not self.readable:
            return None
        ids = tuple(i for i, c in self.els.items() if c.role == ITEM and not c.gone)
        return cs.Menu(PAGE, (POPUP,), ids, "\n".join(f'{i} menu item "{self.els[i].name}"' for i in ids))

    def menu_up(self, m):
        return self.desk.up


class Menus(Base):
    """One thing with a menu of its own. The menu is there after a right click only."""

    def build(self, thing="report.docx", entries=("Copy", "Delete", "Properties"), win=FOLDER, files=None, role=ROW,
              opens=True, readable=True):
        d = self.d
        d.up, d.win[PAGE] = False, list(win)
        d.files = [f"C:\\Users\\x\\Downloads\\{thing}"] if files is None else files
        plain, press = d.click, d.press

        def shut(*_):
            d.up = False
            for c in self.items:
                c.gone = True
            d.paint(0)

        def click(x, y, n, stop=None, right=False):
            if not right:
                return plain(x, y, n, stop)
            d.at = (x, y)
            if stop is not None and stop():
                return False
            d.log.append(("right", x, y))
            if opens:
                d.up = True
                for c in self.items:
                    c.gone = False
                d.paint(200)

        def key(mods, k):
            press(mods, k)
            if k == "escape" and d.up:
                shut()
        d.click, d.press, d.shut = click, key, shut
        self.thing = Ctl(role, thing, ("choose",))
        # An entry stands partly outside its window, as a menu at the edge does.
        self.items = [Ctl(ITEM, n, ("press",), shut, rect=(1190, 300 + 30 * i, 1390, 330 + 30 * i))
                      for i, n in enumerate(entries)]
        for c in self.items:
            c.gone = True
        els = {"e1": self.thing, **{f"e{i}": c for i, c in enumerate(self.items, 2)}}
        d.all = []
        h = self.hands(**els)
        self.see = h.see = MenuSee(d, **els)
        self.see.readable = readable
        return h

    def pressed(self):
        return self.did("press", "click", "choose", "tick", "open")


class RightClick(Menus):
    def test_it_shows_the_entries_and_presses_nothing(self):
        self.build()
        r = self.run_("click", "right click the report file", id="e1", how="right")
        self.assertTrue(r.ok, r.text)
        self.assertEqual((r.ask, r.menu, r.untrusted), ("", True, True))
        for w in ('e2 menu item "Copy"', 'e3 menu item "Delete"', "nothing in it is pressed yet"):
            self.assertIn(w, r.text)
        self.assertEqual(self.did("right"), [("right", 200, 120)])
        self.assertEqual(self.pressed(), [])
        self.assertEqual(self.d.at, (200, 120))              # moving the mouse could close it

    def test_what_it_is_on_makes_no_question(self):
        """The same button asks when it is pressed."""
        for name in ("Buy now", "Delete my account", "Download"):
            with self.subTest(name):
                self.setUp()
                self.build(name, role=B, win=["brave.exe", "Shop - Brave", "https://shop.example.com/x", (0, 0, 1200, 900)])
                self.assertTrue(self.run_("click", "do it", id="e1").ask)
                r = self.run_("click", "right click that", id="e1", how="right")
                self.assertEqual((r.ok, r.ask), (True, ""), r.text)

    def test_the_same_checks_as_a_click(self):
        for name, spoil in (("covered", lambda: setattr(self.thing, "covered", True)),
                            ("another window", lambda: setattr(self.d, "front", 22)),
                            ("not on screen", lambda: self.thing.facts.update(rect=(1300, 0, 1400, 40)))):
            with self.subTest(name):
                self.setUp()
                self.build()
                spoil()
                self.assertFalse(self.run_("click", "right click it", id="e1", how="right").ok)
                self.assertEqual(self.did("right"), [])

    def test_his_mouse_stops_it(self):
        self.build()
        self.d.busy_until = time.monotonic() + 60
        self.addCleanup(setattr, ch, "BUSY_S", ch.BUSY_S)
        ch.BUSY_S = 0.1
        r = self.run_("click", "right click it", id="e1", how="right")
        self.assertEqual((r.ok, r.text, self.did("right")), (False, ch.BUSY, []))

    def test_terminate_in_the_middle_clicks_nothing(self):
        self.build()
        cancel, real = threading.Event(), self.d.click
        self.d.click = lambda *a, **k: (cancel.set(), real(*a, **k))[1]      # as the mouse gets there
        r = self.run_("click", "right click it", cancel, id="e1", how="right")
        self.assertFalse(r.ok)
        self.assertEqual((self.did("right"), self.d.up, self.d.at), ([], False, (5, 5)))

    def test_no_menu_came_up(self):
        self.build(opens=False)
        r = self.run_("click", "right click it", id="e1", how="right")
        self.assertFalse(r.ok)
        self.assertIn("no menu came up", r.text)
        self.assertEqual(self.d.at, (5, 5))


class Entries(Menus):
    def open_(self, said, **more):
        self.build(**more)
        r = self.run_("click", said, id="e1", how="right")
        self.assertTrue(r.ok, r.text)

    def test_an_entry_is_pressed_by_its_id(self):
        self.open_("copy the report file")
        r = self.run_("click", "copy the report file", id="e2")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(self.pressed(), [("press", "Copy")])
        self.assertFalse(r.menu)
        self.assertEqual(self.d.at, (5, 5))                  # the menu is gone: his cursor is back
        self.h.order_ends()
        self.assertEqual(self.did("key"), [])                # and nothing is left to close

    def test_the_question_names_what_was_right_clicked(self):
        self.open_("clean this up")
        r = self.run_("click", "clean this up", id="e3")
        self.waits(r, 'Press "Delete"', "report.docx")
        self.assertTrue(self.d.up)                           # it waits with the menu open
        self.assertTrue(r.go().ok)
        self.assertEqual(self.pressed(), [("press", "Delete")])

    def test_on_a_page_too(self):
        self.open_("clean this up", thing="Budget 2026", files=[],
                   win=["brave.exe", "My files - Brave", "https://drive.example.com/x", (0, 0, 1200, 900)])
        # Nobody knows whether this site has a bin, so it counts as for good, as its own Delete button does.
        self.waits(self.run_("click", "clean this up", id="e3"), 'Press "Delete"', "Budget 2026", for_good=True)

    def test_a_program_asks_only_when_careful(self):        # message 378: "few" starts it, Windows has its own question for a new one
        for thing, entry in (("setup.exe", "Open"), ("report.docx", "Open"), ("report.docx", "Properties")):
            with self.subTest(few=entry):
                self.setUp()
                few(self)
                self.open_("right click that and go on", thing=thing, entries=(entry,))
                self.assertEqual(self.run_("click", "right click that and go on", id="e2").ask, "")
        control_tier.set_from({})
        for thing, entry, asks in (("setup.exe", "Run as administrator", True), ("setup.exe", "Open", True),
                                   ("report.docx", "Open", False), ("report.docx", "Properties", False)):
            with self.subTest(thing=thing, entry=entry):
                self.setUp()
                self.open_("right click that and go on", thing=thing, entries=(entry,))
                r = self.run_("click", "right click that and go on", id="e2")
                self.assertEqual(bool(r.ask), asks, r.text)
                if asks:
                    self.assertIn(thing, r.ask)
                    self.assertEqual(self.pressed(), [])

    def test_deleting_for_good_asks(self):
        few(self)
        self.open_("right click the report file and delete it", entries=("Delete permanently",))
        r = self.run_("click", "right click the report file and delete it", id="e2")
        self.assertTrue(r.step.for_good, r.text)

    def test_another_step_closes_the_menu_first(self):
        self.open_("scroll down")
        self.run_("scroll", "scroll down", to="down")
        self.assertEqual([x[0] for x in self.did("key", "wheel")], ["key", "wheel"])
        self.assertFalse(self.d.up)


class Unread(Menus):
    def setUp(self):
        super().setUp()
        self.build(readable=False)
        self.r = self.run_("click", "right click it", id="e1", how="right")

    def test_it_says_so(self):
        self.assertTrue(self.r.ok, self.r.text)
        self.assertIn("can't be read", self.r.text)
        self.assertTrue(self.r.menu)

    def test_moving_in_it_is_free_and_choosing_asks(self):
        few(self)
        self.assertEqual(self.run_("press_keys", "right click it", keys="down").ask, "")
        for keys in ("enter", "d", "shift+f10", "space"):
            with self.subTest(keys):
                r = self.run_("press_keys", "right click it", keys=keys)
                self.assertIn("report.docx", r.ask)
                self.assertTrue(r.step.must)
        self.assertEqual(self.did("key"), [("key", "down")])

    def test_enter_on_an_entry_that_has_a_name(self):
        for entry, asks in ((self.items[0], False), (self.items[1], True)):
            entry.gone, self.d.focus = False, entry
            with self.subTest(entry.name):
                r = self.run_("press_keys", "right click it", keys="enter")
                self.assertEqual(bool(r.ask), asks, r.text)
            self.h._menu = self.h._menu or ch.RightMenu(self.h.see.element("e1"), "report.docx", (), None,
                                                        self.d.look(PAGE), (5, 5), (200, 120))

    def test_it_is_closed_while_all_looks_the_same(self):
        self.h.order_ends()
        self.assertEqual(self.did("key"), [("key", "escape")])

    def test_no_blind_escape(self):
        self.d.paint(7)                                      # it is gone, or something else is there
        self.h.order_ends()
        self.assertEqual(self.did("key"), [])

    def test_without_a_menu_keys_are_as_before(self):
        self.h.order_ends()
        self.d.focus = None
        r = self.run_("press_keys", "press page down", keys="pagedown")
        self.assertEqual(r.ask, "")


class Closing(Menus):
    def setUp(self):
        super().setUp()
        self.build()
        self.run_("click", "right click it", id="e1", how="right")

    def test_escape_once_and_his_cursor_back(self):
        self.h.order_ends()
        self.h.order_ends()
        self.assertEqual(self.did("key"), [("key", "escape")])
        self.assertEqual((self.d.up, self.d.at), (False, (5, 5)))

    def test_not_when_it_is_gone_or_he_is_somewhere_else(self):
        for name, now in (("gone", lambda: self.d.shut()), ("another window", lambda: setattr(self.d, "front", 22)),
                          ("he uses the PC", lambda: setattr(self.d, "busy_until", time.monotonic() + 60))):
            with self.subTest(name):
                self.setUp()
                now()
                self.h.order_ends()
                self.assertEqual(self.did("key"), [])


class Whole(Menus):
    """The whole order, with a made-up Claude."""

    def play(self, his, *steps, allowed=False, **more):
        self.setUp()
        hands, script = self.build(**more), Script()
        front = Look(self.d, "t1", None)
        self.conv = cb.Conversation(script, [front, hands], front)
        script.replies[his.lower()] = [[("look", {"next": ["click"]})], *steps, [("say", {"text": "Done."})]]
        return self.conv.turn(Said(his, allowed=allowed, at=time.monotonic()))

    def test_claude_goes_on_with_the_menu(self):
        out = self.play("right click the report file and copy it", [RIGHT], [("click", {"id": "e2"})])
        self.assertEqual(self.pressed(), [("press", "Copy")], out.text)

    def test_delete_to_the_bin_goes(self):
        few(self)                                # message 378: only what is gone for good asks; the bin gives it back
        for his in ("right click the report file and delete it", "right click that and delete it"):
            with self.subTest(his):
                out = self.play(his, [RIGHT], [("click", {"id": "e3"})], allowed=True)
                self.assertEqual(self.pressed(), [("press", "Delete")], out.text)

    def test_careful_asks_for_it_either_way(self):
        out = self.play("right click the report file and delete it", [RIGHT], [("click", {"id": "e3"})])
        self.assertEqual((out.kind, self.pressed()), ("confirm", []), out.text)

    def test_a_right_click_alone_leaves_it_open_and_the_box_has_no_list(self):
        out = self.play("right click the report file", [RIGHT])
        self.assertEqual((self.did("key"), self.d.up), ([], True))
        self.assertNotIn("menu item", out.text)
        self.conv.wire.replies["copy"] = [[("click", {"id": "e2"})], [("say", {"text": "Done."})]]
        self.conv.turn(Said("copy", at=time.monotonic()))        # his next words choose from it
        self.assertEqual(self.pressed(), [("press", "Copy")])

    def test_stopped_or_failed_closes_it(self):
        self.play("right click the report file", [RIGHT])
        self.conv.tidy_up()
        self.assertEqual((self.did("key"), self.d.up), ([("key", "escape")], False))

    def test_it_stays_open_while_he_is_asked(self):
        out = self.play("right click that and delete it", [RIGHT], [("click", {"id": "e3"})])
        self.assertEqual((out.kind, self.d.up, self.did("key")), ("confirm", True, []), out.text)
        self.assertTrue(out.confirm.step.now())
        self.conv.confirmed(out.confirm, False, "allowed")
        self.assertEqual(self.pressed(), [("press", "Delete")])
        out = self.play("right click that and delete it", [RIGHT], [("click", {"id": "e3"})])
        self.conv.tidy_up()                                  # he said no, or nobody answered (Talk.unasked)
        self.assertEqual((self.d.up, self.pressed()), (False, []))

    def test_an_ordinary_order_is_as_before(self):
        self.setUp()
        hands, script = self.hands(e1=Ctl(B, "Sort by price", ["press"], goes("Sorted"))), Script()
        front = Look(self.d, "t1", None)
        script.replies["sort by price"] = [[("click", {"id": "e1"})]]
        out = cb.Conversation(script, [front, hands], front).turn(Said("sort by price", at=time.monotonic()))
        self.assertEqual((out.kind, self.did("press", "key")), ("done", [("press", "Sort by price")]), out.text)


class PopScreen(FakeScreen):
    """A screen where a menu may stand in a window of its own."""
    menu, closed = None, False

    def popups(self, hwnd):
        return [5] + ([POPUP] if self.menu is not None and not self.closed else [])

    def entries(self, hwnd, buttons=False):
        top = self.menu if hwnd == POPUP else self.top if hwnd == self.hwnd else Raw("window")
        return [r for r in top.walk() if r.d["role"] == "menuitem" or buttons and r.d["role"] == "button"]

    def root(self, hwnd):
        return self.menu if hwnd == POPUP else self.top

    def at(self, hwnd, x, y):
        if hwnd != POPUP:
            return super().at(hwnd, x, y)
        return [r for r in self.menu.walk() if r.d["rect"][0] <= x < r.d["rect"][2] and
                r.d["rect"][1] <= y < r.d["rect"][3]][::-1]


def items(*names):
    return [Raw("menuitem", n, (400, 200 + 30 * i, 600, 230 + 30 * i)) for i, n in enumerate(names)]


class Reading(unittest.TestCase):
    """See: the entries get ids the way every other control does, and are found again by them."""

    def setUp(self):
        self.screen = PopScreen(page(A("Annual report"), Raw("menuitem", "File")))
        self.see = see(self.screen)
        got = self.see.run("elements", {}, Said("right click the report"), threading.Event())
        self.eid = next(i for i, e in self.see._els.items() if e.name == "Annual report")
        self.assertTrue(got.ok, got.text)
        self.before = self.see.menu_before(self.eid)

    def names(self, m):
        return [self.see.element(i).name for i in m.ids]

    def test_a_menu_in_its_own_window(self):
        kids = [Raw("button", "Delete", (400, 160, 430, 190)), *items("Open", "Copy")]
        self.screen.menu = Raw("menu", "Context", (400, 150, 600, 300), kids)
        m = self.see.menu(self.eid, self.before)
        self.assertEqual((self.names(m), m.windows), (["Delete", "Open", "Copy"], (POPUP,)))
        self.assertIn(f'{m.ids[1]} menu item "Open"', m.text)
        self.assertIn("only information", m.text)
        for front in (7, POPUP):                             # whichever of the two has the keyboard
            self.screen.windows[POPUP] = cs.Front(POPUP, "brave.exe", "")
            self.screen.hwnd, hwnd = front, self.screen.hwnd
            f = self.see.refind(m.ids[1])
            self.screen.hwnd = hwnd
            self.assertTrue(f.ok and f.raw is kids[1], f.why)
        self.assertEqual(self.see.element(m.ids[1]).hwnd, 7)     # whose menu it is
        self.assertTrue(self.see.menu_up(m))
        self.screen.closed = True
        self.assertFalse(self.see.menu_up(m))
        self.assertIn("closed", self.see.refind(m.ids[1]).why)

    def test_a_menu_that_the_page_draws(self):
        self.screen.top.k += (new := items("Rename", "Move to bin"))
        m = self.see.menu(self.eid, self.before)
        self.assertEqual((self.names(m), m.windows), (["Rename", "Move to bin"], ()))     # not "File"
        self.assertTrue(self.see.refind(m.ids[0]).ok)
        self.assertTrue(self.see.menu_up(m))
        for r in new:
            self.screen.top.k.remove(r)
        self.assertFalse(self.see.menu_up(m))

    def test_one_that_cannot_be_read_and_none(self):
        self.assertIsNone(self.see.menu(self.eid, self.before))
        self.screen.menu = Raw("window", "", (400, 150, 600, 300))
        m = self.see.menu(self.eid, self.before)
        self.assertEqual((m.ids, m.text, m.windows), ((), "", (POPUP,)))
        self.assertIsNone(self.see.menu(self.eid, (None, None)))     # nobody can tell what is new


class RealClick(unittest.TestCase):
    def test_the_right_button_goes_down_and_up(self):
        sent, desk = [], ch.Desk.__new__(ch.Desk)
        desk.set_cursor = lambda x, y: None
        for a, b in ((agent, types.SimpleNamespace(
                INPUT=lambda type: types.SimpleNamespace(u=types.SimpleNamespace()), INPUT_MOUSE=0,
                _MOUSEINPUT=lambda *a: a[3], _send=lambda es: sent.append([e.u.mi for e in es]))),):
            for k, v in vars(b).items():
                self.addCleanup(setattr, a, k, getattr(a, k))
                setattr(a, k, v)
        desk.click(1, 2, 1, None, right=True)
        desk.click(1, 2, 1)
        desk.click(1, 2, 1, lambda: True, right=True)
        self.assertEqual(sent, [[0x0008, 0x0010], [0x0002, 0x0004]])


if __name__ == "__main__":
    unittest.main()
