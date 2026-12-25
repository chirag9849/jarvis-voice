"""Control mode's hands (jarvis/control_hands.py) on a made-up desk, at real pace: reading a
control takes 3 ms, a picture 10 ms, and a page answers 60 to 200 ms after it was asked."""
import os
import re
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jarvis  # noqa: E402,F401  (the Linux stand-ins)
from jarvis import (control_allow, control_fetch as cf, control_hands as ch,  # noqa: E402
                    control_keys, control_mail as mails, control_order, control_titles)
from jarvis.control_parts import Done, Said  # noqa: E402

PAGE, OTHER = 11, 22
B, L, E, C, R, S = ("ButtonControl", "HyperlinkControl", "EditControl", "CheckBoxControl",
                    "RadioButtonControl", "SliderControl")


class Ctl:
    """One control. can: what it does itself; then(desk, self): what pressing it causes."""

    def __init__(self, role, name, can=(), then=None, ms=80, keeps=True, **facts):
        self.role, self.name, self.can, self.then, self.ms = role, name, set(can), then, ms
        self.gone, self.keeps, self.off, self.covered = False, keeps, False, False
        self.around, self.group, self.entries, self.near = [], [], [], []
        self.form = None                             # which part of the page it stands in
        self.facts = dict({"rect": (100, 100, 300, 140)}, **facts)
        if role == E:
            self.can.add("value")
            self.facts.setdefault("value", "")
            self.facts.setdefault("readonly", False)
        if role == C:
            self.can.add("tick")
            self.facts.setdefault("ticked", False)
        if role == "HyperlinkControl":                # a real link in a browser has its address; value="" is one without
            self.facts.setdefault("value", "https://www.example.com/a/page")


class FakeDesk:
    def __init__(self):
        self.win = {PAGE: ["brave.exe", "Shoes - Brave", "https://shop.example.com/shoes",
                           (0, 0, 1200, 900)],
                    OTHER: ["notepad.exe", "Untitled - Notepad", "", (0, 0, 800, 600)]}
        self.front, self.focus, self.at = PAGE, None, (5, 5)
        self.grid = np.zeros((20, 30, 3), np.uint8)
        self.later, self.log, self.all, self.nodes = [], [], [], None
        self.touched, self.busy_until, self.playing = -99.0, 0.0, False
        self.finds, self.scrolled, self.length, self.files = {}, 0, 10, []
        self.shows, self.on_key = [], None           # the window's texts; before each letter
        self.sheet, self.on_live = None, None
        self.tells = True                            # the app says where its cursor is
        self.clip = None                             # the clipboard; None: nobody can read it
        self.dialogs, self.rows, self.folder, self.lossy = set(), {}, {"old.pdf": (9, 1)}, 0

    # --- the made-up side
    def after(self, ms, fn):
        self.later.append((time.monotonic() + ms / 1000, fn))

    def tick(self):
        now = time.monotonic()
        due, self.later = [f for t, f in self.later if t <= now], \
            [(t, f) for t, f in self.later if t > now]
        for f in due:
            f()

    def paint(self, n=None):
        self.grid = self.grid.copy()
        self.grid[3:8, 4:9] = (int(self.grid[3, 4, 0]) + 90) % 250 if n is None else n

    def add(self, *ctls):
        self.all += ctls
        return ctls[0] if len(ctls) == 1 else ctls

    # --- what Hands calls
    def foreground(self): self.tick(); return self.front
    def same_window(self, fg, hwnd): return fg == hwnd
    def is_shell(self, hwnd): return False
    def exe(self, hwnd): return self.win[hwnd][0]
    def title(self, hwnd): return self.win[hwnd][1]
    def url(self, hwnd): return self.win[hwnd][2]
    def rect(self, hwnd): return self.win[hwnd][3]
    def settings_section(self, hwnd): return "System"
    def chromium(self, hwnd): return self.win[hwnd][0] == "brave.exe"
    def cursor(self): return self.at
    def set_cursor(self, x, y): self.at = (x, y); self.log.append(("move", x, y))
    def around(self, c): return list(c.around)
    def near(self, c): return list(c.near)
    def focused_ref(self): return self.focus
    def has_focus(self, c): return self.focus is c
    def owns(self, c, x, y): return not c.covered
    def showing(self, c): return not c.off
    def cells(self): return self.sheet
    def selected_files(self, hwnd): return list(self.files)

    def row(self, c): return self.rows.get(c, "")
    def texts(self, hwnd): return list(self.shows)
    def boxes(self, hwnd): return [(c.name, c.facts["value"]) for c in self.all if c.role == E]
    def mail(self, hwnd, ref=None):
        return self.nodes if self.nodes is not None else [
            (1, c.role, c.name, c.facts.get("value"), "") for c in self.all]

    def clipboard(self): return self.clip or ""

    def belongs(self, c, boxes):
        return [b for b in boxes if b.form == c.form] or None if c.form is not None else None

    def chosen(self, hwnd):
        return [c.name for c in self.all if c.role in ("ListItemControl", "DataItemControl") and
                c.facts.get("chosen") and not c.gone]

    def is_folder(self, path): return "." not in path.split("\\")[-1]
    def is_dialog(self, hwnd): return hwnd in self.dialogs

    def same_app(self, hwnd):
        return [w[1] for h, w in self.win.items() if h != hwnd and w[0] == self.win[hwnd][0]]

    def downloads_dir(self): return "C:\\Users\\x\\Downloads"
    def downloads(self): self.tick(); return dict(self.folder)

    def bring_up(self, hwnd): self.front = hwnd; return True

    def his_input(self):
        self.tick()
        return 0.0 if time.monotonic() < self.busy_until else time.monotonic() - self.touched

    def live(self, c):
        time.sleep(0.003)
        if self.on_live:
            self.on_live(c)
        self.tick()
        if c is None or c.gone:
            return None
        return ch.Live(name=c.name, role=c.role, can=frozenset(c.can), **c.facts)

    def look(self, hwnd):
        time.sleep(0.01)
        self.tick()
        g = self.grid
        if self.playing:
            g = g.copy()
            g[12:18, 10:20] = np.random.randint(0, 250, (6, 10, 3))
        return ch.Look(self.front, self.title(self.front), g)

    def do(self, c, what):
        self.log.append((what, c.name))
        if what == "focus":
            self.focus = c
            return

        def effect():
            if what == "tick" and c.keeps:
                c.facts["ticked"] = not c.facts["ticked"]
            if what == "choose":
                for o in c.group:
                    o.facts["chosen"] = o is c
            if c.then:
                c.then(self, c)
        self.after(c.ms, effect)

    def set_value(self, c, text):
        self.log.append(("value", c.name, text))
        if c.keeps:
            self.after(30, lambda: c.facts.update(value=text))

    def set_number(self, c, n):
        self.log.append(("number", c.name, n))
        if c.keeps:
            self.after(50, lambda: c.facts.update(number=float(n)))

    def options(self, c): return [(o, o.name) for o in c.entries]
    def chosen_beside(self, c):
        return next((o for o in c.group if o is not c and o.facts.get("chosen")), None)

    def show(self, c):
        def go():
            c.off = False
            self.paint()
        if c.off:
            self.after(90, go)

    def click(self, x, y, n, stop=None):
        self.at = (x, y)
        time.sleep(0.02)
        if stop is not None and stop():
            return False
        self.log.append(("click", x, y, n))
        for c in self.all:
            l, t, r, b = c.facts["rect"]
            if l <= x < r and t <= y < b and c.then:
                self.after(c.ms, lambda c=c: c.then(self, c))

    def drag(self, a, z, stop=None): self.at = z; self.log.append(("drag", a, z))

    def press(self, mods, key):
        combo = "+".join([*mods, key])
        self.log.append(("key", combo))
        c = self.focus
        if c is not None and c.role in (E, "DocumentControl"):
            if combo == "ctrl+a":
                c.sel = c.facts["value"]
            elif combo == "ctrl+v" and self.clip:
                c.facts["value"] += self.clip
            elif combo == "shift+enter" or combo == "enter" and \
                    self.win[self.front][0] in ch.DOCS:
                self.type_text("\n")
            elif combo == "right":
                c.at = min(self.spot(c) + 1, len(c.facts["value"]))
            elif combo in ("ctrl+end", "ctrl+home"):
                c.at = 0 if combo == "ctrl+home" else None
            elif combo == "backspace":
                if getattr(c, "sel", ""):
                    self.type_text("")
                else:
                    at = self.spot(c)
                    c.facts["value"] = c.facts["value"][:at - 1] + c.facts["value"][at:]
                    c.at = at - 1
            elif combo == "enter" and c.then:
                self.after(c.ms, lambda: c.then(self, c))
        else:
            self.after(60, self.paint)

    def type_text(self, text, stop=None):
        n = 0
        while n < len(text) and not (stop is not None and stop()):
            n += 1
            if self.on_key:
                self.on_key()
        whole, text = len(text), text[:n]
        if not text and whole:
            return 0
        self.log.append(("keys", text))
        c, sel = self.focus, getattr(self.focus, "sel", "")
        if self.lossy and len(text) > 1:             # a burst: its end never arrives
            text, self.lossy = text[:-self.lossy], 0
        v, at = c.facts["value"], self.spot(c)
        if sel:
            at = getattr(c, "sel_at", None)
            at = v.find(sel) if at is None else at
        c.facts["value"] = v[:at] + text + v[at + len(sel):]
        c.at = at + len(text)
        c.sel, c.sel_at = "", None
        return n

    @staticmethod
    def spot(c):
        """Where the cursor is: at the end unless a test put it somewhere."""
        at = getattr(c, "at", None)
        return len(c.facts["value"]) if at is None else at

    def caret(self, c):
        if not self.tells:
            return None
        v, at = c.facts["value"], self.spot(c)
        return v[:at].split("\n")[-1], v[at:].split("\n")[0]

    def select_text(self, c, text, nth=None):
        v, at = c.facts["value"], -1
        if nth is None and v.count(text) != 1:
            return False
        for _ in range((nth or 0) + 1):
            at = v.find(text, at + 1)
        c.sel, c.sel_at = text, at
        return at >= 0

    def controls(self, hwnd, *roles):
        return [(c, c.name, c.role) for c in self.all if c.role in roles and not c.gone]

    def wheel(self, hwnd, to, pages, stop=None):
        old = self.scrolled
        self.scrolled = max(0, min(self.length, old + (pages if to in ("down", "end") else
                                                       -pages) * (99 if to in ("top", "end")
                                                                  else 1)))
        self.log.append(("wheel", to, pages))
        if self.scrolled != old:
            self.after(60, self.paint)

    def text_at(self, hwnd, text):
        at = self.finds.get(text)
        if at is None or at[0] > self.scrolled + at[1]:
            return ""
        return "showing" if at[0] == self.scrolled else "there"

    def show_text(self, hwnd, text): self.scrolled = self.finds[text][0]; self.after(40, self.paint)
    def move_window(self, hwnd, rect): self.win[hwnd][3] = rect


class FakeSee:
    """element / refind as jarvis/control_see.py has them."""

    def __init__(self, desk, **els):
        self.desk, self.els = desk, els
        self.names = {k: c.name for k, c in els.items()}

    def element(self, eid):
        c = self.els.get(eid)
        return c and types.SimpleNamespace(id=eid, ref=c, hwnd=PAGE, name=self.names[eid])

    def refind(self, eid):
        c = self.els[eid]
        if c.gone or c.name != self.names[eid]:
            return types.SimpleNamespace(ok=False, why=f"{eid} has changed, so I left it.")
        return types.SimpleNamespace(ok=True, why="", raw=c)


class Sheet:
    """A sheet with a table down to row 9."""

    def __init__(self, **held): self.v, self.busy = dict(held), False
    def where(self): return "Budget.xlsx", "Sheet1"
    def places(self): return [self.where()]
    def on(self, where): return self if where == self.where() else None
    def ready(self): return not self.busy
    def shown(self, cell): return str(self.v.get(cell, ""))
    def held(self, cell): return "it holds a formula" if self.shown(cell).startswith("=") else ""
    def snap(self, area): return self.read(area)

    def restore(self, area, was):
        self.write(area, was)
        return self.read(area) == was

    def last_row(self, cell): return 9

    @staticmethod
    def rows(area):
        a, _, z = area.partition(":")
        return [f"{a[0]}{r}" for r in range(int(a[1:]), int((z or a)[1:]) + 1)]

    def read(self, area): return [self.v.get(r, "") for r in self.rows(area)]
    def write(self, area, values): self.v.update(zip(self.rows(area), values))
    def fill_down(self, area): self.v.update({k: self.v[self.rows(area)[0]] for k in
                                              self.rows(area)})


def goes(title):
    def then(desk, _):
        desk.win[PAGE][1] = title + " - Brave"
        desk.paint()
    return then


class Base(unittest.TestCase):
    def setUp(self):
        self.d = FakeDesk()
        self.facts = []

    def hands(self, **els):
        self.d.add(*els.values())
        self.see = FakeSee(self.d, **els)
        self.h = ch.Hands(None, None, self.see, desk=self.d, known=lambda: self.facts)
        return self.h

    def run_(self, tool, said, cancel=None, /, **args) -> Done:
        said = said if isinstance(said, Said) else Said(said)
        t = time.monotonic()
        r = self.h.run(tool, args, said, cancel)
        self.took = time.monotonic() - t
        return r

    def waits(self, r, *words, money=False, for_good=False):
        """Kind B: nothing done, one line that says it all, and a step that is still the same."""
        self.assertFalse(r.ok)
        self.assertEqual((r.need, r.step and r.step.kind), ("ok", "B"), r)
        self.assertEqual(r.ask, r.step.line)
        for w in words:
            self.assertIn(w, r.ask)
        self.assertEqual((r.step.money, r.step.for_good), (money, for_good), r.ask)
        self.assertTrue(r.step.target)
        self.assertEqual(r.step.now(), r.step.target, r.ask)
        self.assertFalse(self.did("press", "click", "key", "keys", "value"))
        return r

    def did(self, *kinds):
        return [x for x in self.d.log if x[0] in kinds]


class Click(Base):
    def test_a_button_is_pressed_by_itself_and_fast(self):
        self.hands(e1=Ctl(B, "Sort by price", ["press"], goes("Shoes by price")))
        r = self.run_("click", "sort by price", id="e1")
        self.assertTrue(r.ok, r.text)
        self.assertIn("Shoes by price", r.text)
        self.assertEqual(r.changed, ["e1"])
        self.assertFalse(self.did("click", "move"))          # his mouse never moved
        self.assertLess(self.took, 0.45)                     # was 0.7 s of waiting alone

    def test_nothing_changed_is_not_done(self):
        self.hands(e1=Ctl(B, "Filter", ["press"]))
        r = self.run_("click", "click filter", id="e1")
        self.assertFalse(r.ok)
        self.assertIn("nothing changed", r.text)

    def test_a_playing_video_is_not_a_change(self):
        self.d.playing = True
        self.hands(e1=Ctl(B, "Filter", ["press"]))
        self.assertFalse(self.run_("click", "click filter", id="e1").ok)

    def test_a_video_whose_cells_stood_still_by_chance(self):
        first, then = np.zeros((20, 30), bool), np.zeros((20, 30), bool)
        first[12:18, 10:20] = then[12:18, 10:20] = True
        first[12, 10] = first[14, 15] = first[17, 12] = False    # the same in two pictures
        first[2, 2] = True                                       # something else that blinks
        got = ch.Settle.boxes(first)
        self.assertFalse((then & ~got).any())
        self.assertEqual(int(got.sum()), 61)                     # and nothing beside it

    def test_a_real_click_only_without_an_action_and_the_cursor_goes_back(self):
        self.hands(e1=Ctl(B, "Map", (), goes("Map")))
        r = self.run_("click", "click the map", id="e1")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(self.did("click"), [("click", 200, 120, 1)])
        self.assertEqual(self.d.at, (5, 5))

    def test_a_covered_control_is_not_clicked(self):
        c = Ctl(B, "Map", (), goes("Map"))
        c.covered = True
        self.hands(e1=c)
        r = self.run_("click", "click the map", id="e1")
        self.assertFalse(r.ok)
        self.assertIn("covers", r.text)
        self.assertFalse(self.did("click"))

    def test_the_page_changes_between_look_and_click(self):
        c = Ctl(L, "Third result", ["press"], goes("Third"))
        self.hands(e1=c)
        c.gone = True
        r = self.run_("click", "open the third result", id="e1")
        self.assertFalse(r.ok)
        self.assertFalse(self.did("press"))

    def test_a_button_renamed_to_delete_at_the_last_moment(self):
        c = Ctl(B, "Archive", ["press"], goes("Gone"))
        self.hands(e1=c)
        seen = []

        def rename(x):
            seen.append(1)
            if len(seen) == 3:                       # after every check but the last
                c.name = "Delete"
        self.d.on_live = rename
        r = self.run_("click", "click archive", id="e1")
        self.assertFalse(r.ok)
        self.assertIn("Delete", r.text)
        self.assertFalse(self.did("press", "click"))

    def test_hard_words_wait_whatever_he_says(self):
        """Message 334: they were refused; now each waits for "allowed", also when he said it in
        the order (the core decides about that word, never the hands)."""
        for name, money, good in (("Delete", False, True), ("Buy now", True, False),
                                  ("Post", False, False), ("Pay \u20b9500", True, False),
                                  ("Install", False, False), ("Send", False, False),
                                  ("Unsubscribe", False, False), ("Accept", False, False),
                                  ("Allow", False, False), ("Book now", True, False)):
            self.setUp()
            self.hands(e1=Ctl(B, name, ["press"], goes("x")))
            r = self.run_("click", Said(f"click {name}", allowed=True), id="e1")
            self.waits(r, f'"{name}" on shop.example.com', money=money, for_good=good)
            self.assertTrue(r.go().ok, name)
            self.assertEqual(len(self.did("press")), 1)

    def test_ordinary_ones_are_pressed_at_once(self):
        for name in ("Follow Riya", "Like", "Accept all cookies", "Sign in", "Sign out", "Save",
                     "Add to cart", "Watch later", "Continue", "Archive"):
            self.setUp()
            self.hands(e1=Ctl(B, name, ["press"], goes("x")))
            r = self.run_("click", "click that", id="e1")
            self.assertTrue(r.ok, (name, r.ask or r.text))

    def test_a_payment_page(self):
        self.d.win[PAGE][2] = "https://shop.example.com/checkout"
        self.d.shows = ["Order total", "\u20b92,499", "Paying to", "Acme Stores"]
        self.hands(e1=Ctl(B, "Change address", ["press"], goes("x")),
                   e2=Ctl(B, "Continue", ["press"], goes("Paid")),
                   e3=Ctl("TabItemControl", "Order summary", ["press"], goes("x")))
        # The safety review: on a page about paying all but looking is money, his voice too.
        self.waits(self.run_("click", "click change address", id="e1"), "Change address",
                   money=True)
        r = self.run_("click", "go on", id="e2")
        self.waits(r, "\u20b92,499 to Acme Stores", money=True)
        self.d.shows[1] = "\u20b99,999"                # another amount: asked again, not paid
        self.assertNotEqual(r.step.now(), r.step.target)
        r = r.go()
        self.waits(r, "\u20b99,999", money=True)
        self.assertTrue(r.go().ok)
        self.assertEqual(len(self.did("press")), 1)
        self.d.log.clear()
        self.assertTrue(self.run_("click", "show the summary", id="e3").ok)

    def test_asks_first_then_does_it_once(self):
        self.hands(e1=Ctl(B, "Accept all", ["press"], goes("Shop")))
        r = self.run_("click", "click the first button", id="e1")
        self.waits(r, "Accept all")
        self.assertTrue(r.go().ok)
        self.assertFalse(r.go().ok)
        self.assertEqual(len(self.did("press")), 1)

    def test_his_ok_is_only_for_what_he_was_asked(self):
        c = Ctl(B, "Delete Riya", ["press"], goes("x"))
        self.hands(e1=c)
        r = self.waits(self.run_("click", "click that", id="e1"), "Delete Riya", for_good=True)
        c.name = "Delete Arun"
        self.assertNotEqual(r.step.now(), r.step.target)
        again = r.go()                               # nothing done: shown and asked anew
        self.waits(again, "Delete Arun", for_good=True)
        c.name = "Archive Arun"                      # and an OK is never used for another thing
        self.assertEqual(again.step.now(), "")
        self.assertFalse(again.go().ok)
        self.assertFalse(self.did("press"))

    def test_tick_is_safe_to_repeat_and_can_be_undone(self):
        c = Ctl(C, "Free delivery")
        self.hands(e1=c)
        r = self.run_("click", "tick free delivery", id="e1", how="tick")
        self.assertEqual((r.ok, r.text, c.facts["ticked"]), (True, 'Ticked "Free delivery".', True))
        self.assertTrue(self.run_("click", "tick it", id="e1", how="tick").ok)
        self.assertEqual(len(self.did("tick")), 1)
        self.assertTrue(r.undo().ok)
        self.assertFalse(c.facts["ticked"])

    def test_choice_undone_to_the_one_before(self):
        a, b = Ctl(R, "Small", ["choose"], chosen=True), Ctl(R, "Large", ["choose"], chosen=False)
        a.group = b.group = [a, b]
        self.hands(e1=a, e2=b)
        r = self.run_("click", "choose large", id="e2")
        self.assertTrue(r.ok, r.text)
        self.assertTrue(r.undo().ok)
        self.assertTrue(a.facts["chosen"])

    def test_dropdown_by_its_entry(self):
        c = Ctl("ComboBoxControl", "Size", ["open"], value="8", readonly=True)
        c.entries = [Ctl("ListItemControl", n, ["choose"],
                         lambda d, o: c.facts.update(value=o.name)) for n in ("8", "9", "10")]
        self.hands(e1=c)
        r = self.run_("click", "size nine", id="e1", option="9")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(c.facts["value"], "9")
        self.assertTrue(r.undo().ok)
        self.assertEqual(c.facts["value"], "8")
        r = self.run_("click", "size 14", id="e1", option="14")
        self.assertFalse(r.ok)
        self.assertIn("8, 9, 10", r.text)

    def test_the_other_one_goes_back_first(self):
        self.hands(e1=Ctl(L, "Second result", ["press"], goes("Second")))
        r = self.run_("click", "open the second result", id="e1")
        self.d.after(0, lambda: None)
        self.assertIn("before", r.undo().text)
        self.assertIn(("key", "alt+left"), self.d.log)


class HeWins(Base):
    def test_it_waits_while_he_uses_the_mouse_and_then_goes_on(self):
        self.hands(e1=Ctl(B, "Filter", ["press"], goes("Filtered")))
        self.d.busy_until = time.monotonic() + 0.3
        r = self.run_("click", "click filter", id="e1")
        self.assertTrue(r.ok)
        self.assertGreater(self.took, 0.3)

    def test_it_gives_up_when_he_keeps_going(self):
        self.hands(e1=Ctl(B, "Filter", ["press"], goes("Filtered")))
        self.d.busy_until = time.monotonic() + 9
        with unittest.mock.patch.object(ch, "BUSY_S", 0.3):
            r = self.run_("click", "click filter", id="e1")
        self.assertEqual((r.ok, r.text), (False, ch.BUSY))
        self.assertFalse(self.d.log)

    def test_he_takes_the_mouse_after_the_click(self):
        self.hands(e1=Ctl(B, "Map", (), goes("Map")))
        click = self.d.click

        def his(x, y, n, stop=None):
            click(x, y, n)
            self.d.at = (700, 700)
        self.d.click = his
        self.run_("click", "click the map", id="e1")
        self.assertEqual(self.d.at, (700, 700))

    def test_another_window_in_front_gets_no_keys(self):
        c = Ctl(E, "Notes", lines=True)
        self.hands(e1=c)

        def switch(_):
            self.d.front = OTHER
        self.d.on_live = switch
        r = self.run_("type_text", "write hello there", id="e1", text="hello there")
        self.assertFalse(r.ok)
        self.assertFalse(self.did("keys", "value"))

    def test_his_key_in_the_middle_of_a_long_text(self):
        c, text = Ctl(E, "Notes", lines=True), "one two three four five " * 10
        self.hands(e1=c)
        put = self.d.type_text

        def typed(t, stop=None):
            put(t)
            if len(self.did("keys")) == 2:
                self.d.touched = time.monotonic()
        self.d.type_text = typed
        r = self.run_("type_text", "write " + text, id="e1", text=text.strip())
        self.assertFalse(r.ok)
        self.assertIn("Stopped typing", r.text)
        self.assertEqual(len(self.did("keys")), 2)
        self.assertTrue(r.undo().ok)
        self.assertEqual(c.facts["value"], "")


class Typing(Base):
    def test_his_words_into_a_box(self):
        c = Ctl(E, "City")
        self.hands(e1=c)
        r = self.run_("type_text", "write Bengaluru here", id="e1", text="Bengaluru")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(c.facts["value"], "Bengaluru")
        self.assertLess(self.took, 0.4)
        self.assertTrue(r.undo().ok)
        self.assertEqual(c.facts["value"], "")

    def test_a_box_that_does_not_keep_a_set_value_is_typed_into(self):
        c = Ctl(E, "City", keeps=False)
        self.hands(e1=c)
        self.assertTrue(self.run_("type_text", "write Pune", id="e1", text="Pune").ok)
        self.assertEqual(self.did("keys"), [("keys", "Pune")])

    def test_he_orders_a_text_and_claude_words_it(self):
        c = Ctl(E, "Note")
        self.hands(e1=c)
        r = self.run_("type_text", "write something nice", id="e1", text="You are wonderful")
        self.assertTrue(r.ok, r.ask)                 # a draft (message 334): nothing is sent
        self.assertEqual(c.facts["value"], "You are wonderful")

    def test_talk_about_writing_is_not_an_order(self):
        self.hands(e1=Ctl(E, "Note"))
        for said in ("I told him to write the report", "what does it say", "open the page"):
            r = self.run_("type_text", said, id="e1", text="the report")
            self.waits(r, 'Type "the report" into "Note"')
        self.assertTrue(r.go().ok)

    def test_a_password_box_is_his(self):
        """Message 334: it was refused; now the cursor goes there and he types."""
        for name, what in (("Password", "your password"), ("Enter OTP", "the code"),
                           ("Card number", "the card details"), ("CVV", "the card details")):
            self.setUp()
            c = Ctl(E, name, password=name in ("Password", "CVV"))
            self.hands(e1=c)
            r = self.run_("type_text", Said("type hello", allowed=True), id="e1", text="hello")
            self.assertFalse(r.ok)
            self.assertEqual((r.need, r.step.kind), ("him", "C"))
            self.assertIn(f'Type {what} into "{name}"', r.ask)
            self.assertIs(self.d.focus, c)
            self.assertFalse(self.did("keys", "value", "key"))
            self.assertFalse(r.step.ready())
            self.assertTrue(self.h.password_waits())
            c.facts["value"], self.d.touched = "s3cret", time.monotonic()
            self.assertFalse(r.step.ready())         # he is still typing
            self.d.touched -= 5
            self.assertIs(r.step.ready(), True)      # and never what he typed
            self.assertFalse(self.h.password_waits())
            self.assertNotIn("s3cret", repr(r))

    def test_a_click_into_a_password_box_only_puts_the_cursor_there(self):
        c = Ctl(E, "Password", password=True)
        c.around = [("GroupControl", "Password")]
        self.hands(e1=c)
        r = self.run_("click", "click the password box", id="e1")
        self.assertTrue(r.ok, r.text)
        self.assertIs(self.d.focus, c)
        self.assertEqual(self.d.log, [("focus", "Password")])

    def test_a_payees_details_are_typed(self):
        for name in ("UPI ID", "Account number", "IFSC"):
            self.setUp()
            self.hands(e1=Ctl(E, name))
            self.assertTrue(self.run_("type_text", "type ramesh123", id="e1",
                                      text="ramesh123").ok, name)

    def test_a_search_never_carries_a_number_he_did_not_say(self):
        self.hands(e1=Ctl(E, "Search products"))
        r = self.run_("type_text", "search for that", id="e1", text="acct 5512 9981 balance",
                      enter=True)
        self.waits(r, "5512 9981")

    def test_search_and_enter_in_one_step(self):
        c = Ctl(E, "Search products", value="old words", then=goes("running shoes size 9"))
        self.hands(e1=c)
        r = self.run_("type_text", "search this site for running shoes size 9", id="e1",
                      text="running shoes size 9", enter=True)
        self.assertTrue(r.ok, r.text)
        self.assertEqual(c.facts["value"], "running shoes size 9")
        self.assertIn(("key", "enter"), self.d.log)
        self.assertLess(self.took, 0.9)

    def test_a_chat_message_is_typed_but_sent_only_after_his_ok(self):
        self.d.win[PAGE][:3] = ["whatsapp.exe", "WhatsApp", ""]
        c = Ctl(E, "Type a message to Rohan", lines=True,
                then=lambda d, o: o.facts.update(value=""))
        self.d.focus = self.d.add(c)
        self.hands()
        r = self.run_("type_text", "write will be ten minutes late here",
                      text="will be ten minutes late")
        self.assertTrue(r.ok, r.text)
        r = self.run_("press_keys", "send it to Rohan", keys="enter")
        self.assertEqual(r.ask.lower(),
                         'send "will be ten minutes late" to rohan in whatsapp')
        self.assertNotIn(("key", "enter"), self.d.log)
        c.facts["value"] += " maybe"                 # he changed it: another message
        self.assertNotEqual(r.step.now(), r.step.target)
        r = r.go()                                   # not sent: the new words are shown
        self.assertIn('late maybe" to Rohan', r.ask)
        self.assertNotIn(("key", "enter"), self.d.log)
        r = r.go()
        self.assertTrue(r.ok, r.text)
        self.assertIn('Sent "will be ten minutes late maybe"', r.text)
        self.assertEqual(self.d.log.count(("key", "enter")), 1)

    def test_enter_that_posts_waits(self):
        self.d.focus = self.d.add(Ctl(E, "Add a comment", value="Nice work"))
        self.hands()
        r = self.run_("press_keys", Said("press enter", allowed=True), keys="enter")
        self.waits(r, 'Post "Nice work" on shop.example.com')

    def test_more_polite_replaces_only_what_was_typed(self):
        for lines in (False, True):                  # through the box itself, and with keys
            self.setUp()
            c = Ctl(E, "Notes", value="Hi Sam. " if lines else "Hi Sam.", lines=lines)
            self.hands(e1=c)
            self.assertTrue(self.run_("type_text", "write will be late", id="e1",
                                      text="will be late", mode="add").ok)
            start = "Hi Sam. \n" if lines else "Hi Sam. "
            c.facts["value"] += " Bye."
            self.h.wrote.after = c.facts["value"]
            r = self.run_("rewrite", "make that more polite", text="I will be a little late")
            self.assertTrue(r.ok, r.text)
            self.assertEqual(c.facts["value"], start + "I will be a little late Bye.")
            self.assertTrue(r.undo().ok)
            self.assertEqual(c.facts["value"], start + "will be late Bye.")

    def test_rewrite_leaves_text_he_changed_himself(self):
        c = Ctl(E, "Notes")
        self.hands(e1=c)
        self.assertFalse(self.run_("rewrite", "make it better", text="x y").ok)
        r = self.run_("type_text", "write will be late", id="e1", text="will be late")
        c.facts["value"] = "all mine"
        self.assertFalse(self.run_("rewrite", "more polite", text="I am late").ok)
        self.assertFalse(r.undo().ok)
        self.assertEqual(c.facts["value"], "all mine")

    def test_bullet_points_need_a_box_with_lines(self):
        c = Ctl(E, "Notes", lines=True)
        self.hands(e1=c)
        self.run_("type_text", "write milk eggs", id="e1", text="milk eggs")
        r = self.run_("rewrite", "in bullet points", text="- milk\n- eggs")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(c.facts["value"], "- milk\n- eggs")
        self.assertNotIn(("key", "enter"), self.d.log)


class Form(Base):
    def form(self):
        size = Ctl("ComboBoxControl", "State", ["open"], value="", readonly=True)
        size.entries = [Ctl("ListItemControl", n, ["choose"],
                            lambda d, o: size.facts.update(value=o.name))
                        for n in ("Karnataka", "Kerala")]
        self.c = dict(e1=Ctl(E, "Full name"), e2=Ctl(E, "City"), e3=Ctl(E, "PIN of the area"),
                      e4=size, e5=Ctl(C, "Gift wrap"))
        self.c["e3"].name = "Landmark"
        self.hands(**self.c)
        self.facts = ["My name is Arjun Mehta", "I live in Bengaluru near the lake"]
        return [{"id": "e1", "value": "Arjun Mehta"}, {"id": "e2", "value": "Bengaluru"},
                {"id": "e3", "value": "near the lake"}, {"id": "e4", "value": "Karnataka"},
                {"id": "e5", "value": True}]

    def values(self):
        return [c.facts.get("ticked", c.facts.get("value")) for c in self.c.values()]

    def test_five_fields_and_one_undo(self):
        fields = self.form()
        # "Gift wrap" is no detail of his: nobody knows what that tick leads to, so it is ticked when he names it.
        self.assertIn('Tick "Gift wrap"', self.waits(self.run_("fill", "fill this form with my details", fields=fields)).ask)
        fields = self.form()
        r = self.run_("fill", "fill this form with my details and tick gift wrap", fields=fields)
        self.assertTrue(r.ok, r.text)
        self.assertEqual(self.values(), ["Arjun Mehta", "Bengaluru", "near the lake",
                                         "Karnataka", True])
        self.assertIn("Not submitted", r.text)
        self.assertLess(self.took, 1.8)
        r.undo()
        self.assertEqual(self.values()[:3] + self.values()[4:], ["", "", "", False])

    def test_words_nobody_ordered_are_asked_in_one_question(self):
        fields = self.form()[:2]
        fields[1]["value"] = "Paris"
        r = self.run_("fill", "what is this form for", fields=fields)
        self.assertIn('City: "Paris"', self.waits(r).ask)
        self.assertEqual(self.values()[0], "")
        self.assertTrue(r.go().ok)
        self.assertEqual(self.values()[:2], ["Arjun Mehta", "Paris"])

    def test_a_tick_that_accepts_terms_is_in_the_question(self):
        fields = self.form()[:1] + [{"id": "e5", "value": True}]
        self.c["e5"].name = self.see.names["e5"] = "I accept the terms"
        r = self.run_("fill", "fill my name", fields=fields)
        self.waits(r, 'Tick "I accept the terms"')
        self.assertTrue(r.go().ok)
        self.assertEqual(self.values()[4], True)

    def test_a_correction_in_the_middle(self):
        fields, cancel = self.form(), threading.Event()
        put = self.d.set_value

        def put_and_stop(c, text):
            put(c, text)
            if c is self.c["e2"]:
                cancel.set()                         # "wait, the other form"
        self.d.set_value = put_and_stop
        r = self.run_("fill", "fill this form with my details and tick gift wrap", cancel, fields=fields)
        self.assertFalse(r.ok)
        self.assertIn("Not done:", r.text)
        self.assertEqual(self.values()[2:], ["", "", False])
        self.d.set_value = put
        r.undo()
        self.assertEqual(self.values()[:2], ["", ""])

    def test_the_password_comes_last_and_is_his(self):
        self.form()
        self.c["e1"].name = self.see.names["e1"] = "Password"
        self.c["e1"].facts["password"] = True
        r = self.run_("fill", "fill my name and city", fields=[
            {"id": "e1", "value": "hunter2"}, {"id": "e2", "value": "Bengaluru"}])
        self.assertEqual((r.ok, r.need, r.step and r.step.kind), (False, "him", "C"), r)
        self.assertEqual(self.values()[:2], ["", "Bengaluru"])
        self.assertIs(self.d.focus, self.c["e1"])
        self.assertNotIn("hunter2", repr(r) + repr(self.d.log))


class Terminate(Base):
    """After the word nothing more is pressed, held keys are let go, and he is told."""

    def after(self, n, stop):
        left = [n]

        def key():
            left[0] -= 1
            if not left[0]:
                stop.set()
        self.d.on_key = key

    def test_between_two_letters(self):
        text = "one two three four five " * 10
        for exe in ("brave.exe", "notepad.exe"):
            self.setUp()
            self.d.win[PAGE][0], stop = exe, threading.Event()
            c = Ctl(E, "Notes", lines=True, value="mine")
            self.hands(e1=c)
            c.can.discard("value")
            self.after(12, stop)
            r = self.run_("type_text", "write " + text, stop, id="e1", text=text.strip())
            self.assertFalse(r.ok)
            self.assertEqual(sum(len(k) for _, k in self.did("keys")), 12)
            self.assertRegex(r.text, r'^Stopped\. Typed 12 of \d+ letters into "Notes", '
                                     r'sent nothing')
            self.assertTrue(r.undo().ok)
            self.assertEqual(c.facts["value"], "mine")

    def test_in_a_new_version_of_a_text(self):
        c, stop = Ctl(E, "Notes", lines=True), threading.Event()
        self.hands(e1=c)
        self.assertTrue(self.run_("type_text", "write will be late", id="e1",
                                  text="will be late").ok)
        self.after(5, stop)
        r = self.run_("rewrite", "more polite", stop, text="I am so sorry")
        self.assertIn("5 of 13 letters", r.text)
        self.assertEqual(c.facts["value"], "I am ")
        self.assertTrue(r.undo().ok)
        self.assertEqual(c.facts["value"], "will be late")

    def test_between_two_keys_and_before_a_click(self):
        self.hands(e1=Ctl(B, "Map", (), goes("Map")))
        stop, press = threading.Event(), self.d.press

        def two(mods, key):
            press(mods, key)
            if len(self.did("key")) == 2:
                stop.set()
        self.d.press = two
        r = self.run_("press_keys", "next five times", stop, keys="down", times=5)
        self.assertEqual((r.ok, r.text), (False, "Stopped. Pressed down 2 of 5 times."))
        self.assertEqual(len(self.did("key")), 2)
        stop.clear()
        self.d.cursor = lambda: (stop.set(), self.d.at)[1]       # while the mouse goes there
        r = self.run_("click", "click the map", stop, id="e1")
        self.assertEqual(r.text, "Stopped. Clicked nothing.")
        self.assertFalse(self.did("click"))

    def test_an_allowed_step_and_an_undo(self):
        self.hands(e1=Ctl(B, "Delete", ["press"], goes("x")), e2=Ctl(C, "Gift wrap"))
        stop = threading.Event()
        r = self.run_("click", "delete it", stop, id="e1")
        stop.set()
        self.assertFalse(r.go(stop).ok)
        self.assertFalse(self.did("press"))
        r = self.run_("click", "tick gift wrap", id="e2", how="tick")
        self.assertFalse(r.undo(stop).ok)
        self.assertEqual(len(self.did("tick")), 1)
        self.assertTrue(r.undo(threading.Event()).ok)

    def test_what_windows_gets_is_never_left_held(self):
        from jarvis import agent
        d, sent, at = object.__new__(ch.Desk), [], []

        def send(keys):
            sent.append([k.u.mi.dwFlags if k.type == agent.INPUT_MOUSE else
                         (k.u.ki.wVk, bool(k.u.ki.dwFlags & agent.KEYUP)) for k in keys])
        d.set_cursor = lambda x, y: at.append((x, y))
        with unittest.mock.patch.object(agent, "_send", send), \
                unittest.mock.patch.object(agent, "_u32", unittest.mock.MagicMock(
                    MapVirtualKeyW=lambda *a: 0)):
            self.assertEqual(d.type_text("hello", lambda: len(sent) == 3), 3)
            self.assertEqual(len(sent), 3)
            sent.clear()
            self.assertFalse(d.click(5, 5, 1, lambda: True))
            self.assertFalse(d.drag((0, 0), (60, 0), lambda: len(at) > 4))
            self.assertEqual(sent, [[agent.MOUSE_DOWN], [agent.MOUSE_UP]])
            sent.clear()
            d.press(["ctrl", "shift"], "delete")
            self.assertEqual([up for _, up in sent[0]], [False, False, False, True, True, True])
            sent.clear()

            def half(keys):
                send(keys)
                if len(keys) > 1:
                    raise RuntimeError("Windows took 2 of 4 inputs")
            agent._send = half
            with self.assertRaises(RuntimeError):
                d.press(["ctrl"], "s")
            self.assertEqual(sent[1:], [[(agent.VK["ctrl"], True)]])


class UnknownButtons(Base):
    """The safety review of 22 Dec: principles, not a list of labels."""
    MAIL, CHAT, SHOP = ("https://mail.google.com/mail", "https://web.whatsapp.com/",
                        "https://www.amazon.in/dp/1")
    BANK, CART = "https://netbanking.hdfcbank.com/x", "https://www.amazon.in/gp/cart/view.html"

    def press(self, url, name, role=B, can=("press",), **facts):
        self.setUp()
        self.d.win[PAGE][1:3] = ["Page - Brave", url]
        self.hands(e1=Ctl(role, name, can, goes("x"), **facts))
        return self.run_("click", "click that", id="e1")

    def test_an_unknown_one_waits_where_it_matters(self):
        for url in (self.MAIL, self.CHAT):
            for name in ("Zorp", "OK", ""):
                self.waits(self.press(url, name))
        self.waits(self.press(self.BANK, ""), "without a name", money=True)
        self.waits(self.press(self.MAIL, "Zorp"), "I don't know what it does")
        self.waits(self.press("https://news.example.com/a", "Zorp"))     # and, with the gate, elsewhere too

    def test_the_ordinary_ones_stay_instant(self):
        for url, names in (
                (self.MAIL, ("Archive", "Refresh", "Older", "Compose", "Reply", "\u22ee", "Sign in",
                             "Mark as read", "\u0916\u094b\u091c\u0947\u0902", "Close")),
                (self.CHAT, ("New chat", "Search", "Emoji", "Attach", "Mute notifications",
                             "\u00d7")),
                (self.SHOP, ("Add to Cart", "See all reviews", "Size 8", "+", "Next",
                             "Under \u20b9500", "Red", "Your orders")),
                (self.CART, ("Save for later", "Increase quantity")),
                (self.BANK, ("View statement", "Balance", "Transactions", "Close", "Back",
                             "\u0926\u0947\u0916\u0947\u0902"))):
            for name in names:
                r = self.press(url, name)
                self.assertTrue(r.ok, (url, name, r.ask or r.text))
        for url in (self.SHOP, self.CART):           # the gate: "click that" tells nobody what these do
            for name in ("Zorp", "", "Blue runner"):
                self.waits(self.press(url, name), money=True)

    def test_in_a_store_only_buying_and_the_account_wait(self):
        for name in ("Proceed to Buy", "Place order", "Checkout", "Subscribe & Save", "Confirm",
                     "Change delivery address", "Close account", "Order again"):
            for url in (self.SHOP, self.CART):
                r = self.press(url, name)
                self.waits(r, name, money=r.step.money, for_good=r.step.for_good)

    def test_what_he_named_himself(self):
        for name, said, ok in (("Zorp", "press zorp", True), ("Zorp", "press that", False),
                               ("Rohan Sharma, 2 unread messages", "open Rohan Sharma", True),
                               ("Rohan Sharma", "open Rohan", True), ("OK", "press ok", False),
                               ("Rohan Sharma", "open Riya", False),
                               ("Rohan Sharma", "write to Rohan", False),
                               ("Zorp and send", "press zorp and send", False)):
            r = self.press(self.CHAT, name)
            self.d.log.clear()
            r = self.run_("click", said, id="e1")
            self.assertEqual(r.ok, ok, (name, said, r.ask))
        self.press(self.BANK, "Zorp")
        self.waits(self.run_("click", "press zorp", id="e1"), money=True)

    def chats(self, said, *names, role=B, pick=0):
        self.setUp()
        self.d.win[PAGE][1:3] = ["WhatsApp - Brave", self.CHAT]
        rows = [Ctl(role, n, ["press"], goes("x")) for n in names]
        self.hands(**{f"e{i}": c for i, c in enumerate(rows)})
        return self.run_("click", said, id=f"e{pick}")

    def test_which_conversation(self):
        for said, names, ok in (
                ("open Rohan", ("Rohan Sharma, hi", "Riya"), True),
                # By the second word of a name it asks once: "Usu\u0144 Rohan" (delete Rohan) looks just like that.
                ("open Sharma's chat", ("Rohan Sharma", "Riya"), False),
                ("Rohan ko kholo", ("2 unread messages Rohan Sharma 10:32 ok", "Riya"), True),
                ("open Rohan", ("Rohan Sharma", "Riya 9:10 see you, Rohan"), True),
                ("open Rohan Sharma", ("Rohan Sharma", "Rohan"), True),
                ("open Rohan", ("Rohan Sharma", "Rohan Verma"), False),
                ("open Rohan", ("Rohan", "Rohan Verma"), False),
                ("open Rah", ("Rohan Sharma", "Riya"), False)):
            r = self.chats(said, *names)
            self.assertEqual(r.ok, ok, (said, names, r.ask))
        r = self.chats("open Rohan", "Rohan Sharma", "Rohan Verma")
        self.assertEqual((r.need, r.ask),
                         ("choice", 'Which one: "Rohan Sharma" or "Rohan Verma"?'))
        self.assertFalse(self.did("press"))
        self.assertTrue(self.chats(Said("the second one", asked=r.ask, request="open Rohan"),
                                   "Rohan Sharma", "Rohan Verma", pick=1).ok)

    def test_a_link_that_only_opens_a_page(self):
        for role, name in ((L, "Our blog"), (L, ""), ("ListItemControl", "Rohan 10:32 ok")):
            self.assertTrue(self.press(self.MAIL, name, role).ok, (role, name))
        self.waits(self.press(self.MAIL, "Lease", "DataItemControl"))       # no time, no word of his: it may be anything
        for name in ("", "Zorp"):                    # a picture is like a button, whether or not it says that it can be pressed
            self.waits(self.press(self.MAIL, name, "ImageControl", can=()))
            self.waits(self.press(self.MAIL, name, "ImageControl"))
        self.assertTrue(self.press(self.MAIL, "Our blog", L, value="https://a.example/blog").ok)
        for name, to in (("Our blog", "https://a.example/unsubscribe?u=1"),
                         ("Our blog", "javascript:go()"), ("Approve", "https://a.example/x")):
            self.waits(self.press(self.MAIL, name, L, value=to))
        self.waits(self.press(self.BANK, "Funds", L, value="https://a.example/x"), money=True)

    def test_all_but_looking_is_money_there(self):
        for name in ("Zorp", "Next", "Close fixed deposit", "Settle", "View and pay"):
            self.waits(self.press(self.BANK, name), money=True)

    def test_the_tooltip_and_the_id_count(self):
        self.waits(self.press("https://a.example/", "x1", help="Delete"), for_good=True)
        self.waits(self.press("https://a.example/", "", aid="btn-send-money"), money=True)
        self.waits(self.press("https://a.example/", "\U0001f5d1"), for_good=True)
        self.assertTrue(self.press("https://a.example/", "", help="Open the map").ok)
        self.setUp()                                 # only part C could read the tooltip
        self.hands(e1=Ctl(B, "x1", ["press"], goes("x")))
        find = self.see.refind
        self.see.refind = lambda i: types.SimpleNamespace(**vars(find(i)), help="Delete")
        r = self.waits(self.run_("click", "click that", id="e1"), for_good=True)
        self.assertNotIn("Delete", r.ask)            # it isn't masked: only to judge

    def test_words_that_only_look_like_it(self):
        for name in ("Seller info", "Under \u20b9500", "\u20b9500 - \u20b91,000", "Investors", "Bookshelf"):
            r = self.press("https://news.example.com/a", name)
            self.assertTrue(r.ok, (name, r.ask))
        for name in ("Sell on Amazon", "Better sleep", "Dil Bhejo song lyrics page"):
            self.waits(self.press("https://news.example.com/a", name))       # a button: its words prove nothing (the gate)
            self.assertTrue(self.press("https://news.example.com/a", name, L).ok, name)      # a link opens a page

    def test_what_is_selected_is_in_the_line_and_the_check(self):
        self.d.win[PAGE][1:3] = ["Inbox - Gmail - Brave", self.MAIL]
        rows = [Ctl("DataItemControl", n, chosen=n != "Bill") for n in ("Lease", "Bill", "Photos")]
        self.d.add(*rows)
        self.hands(e1=Ctl(B, "Delete", ["press"], goes("x")))
        r = self.waits(self.run_("click", "delete these", id="e1"), '"Lease", "Photos"')
        rows[1].facts["chosen"] = True
        self.assertNotEqual(r.step.now(), r.step.target)

    def test_a_risky_entry_of_a_drop_down(self):
        c = Ctl("ComboBoxControl", "What to do", ["open"], value="Keep")
        c.entries = c.group = [Ctl("ListItemControl", "Keep", ["choose"]),
                               Ctl("ListItemControl", "Delete everything", ["choose"])]
        self.hands(e1=c, e2=Ctl(E, "Name"))
        for want in ("Delete everything", "everything"):        # by its real name each time
            r = self.run_("click", "choose that", id="e1", option=want)
            self.assertIn('Choose "Delete everything" in "What to do"', self.waits(r).ask)
        r = self.run_("fill", "what is this", fields=[{"id": "e2", "value": "x"},
                                                      {"id": "e1", "value": "everything"}])
        self.assertIn('What to do: "everything"', r.ask)
        r = r.go()
        self.assertFalse(r.ok)
        self.assertIn("Delete everything", r.text)
        self.assertFalse(self.did("choose"))

    def test_space_and_enter_press_what_the_cursor_is_on(self):
        for keys in ("space", "enter"):
            self.setUp()
            self.d.win[PAGE][1:3] = ["WhatsApp - Brave", self.CHAT]
            b = self.d.focus = Ctl(B, "", ["press"])
            self.hands(e1=b)
            self.waits(self.run_("press_keys", "what is this", keys=keys), "without a name")

    def test_open_in_a_folder_window(self):
        for name, f, ok in (("Open", "report.pdf", True), ("Open", "setup.exe", False),
                            ("Open file location", "setup.exe", True)):
            self.setUp()
            self.d.win[PAGE][:3] = ["explorer.exe", "Downloads", ""]
            self.d.files = ["C:\\Users\\x\\Downloads\\" + f]
            self.hands(e1=Ctl(B, name, ["press"], goes("x")))
            r = self.run_("click", "open it", id="e1")
            self.assertEqual(r.ok, ok, (name, f, r.ask))

    def test_many_people_are_all_named(self):
        self.d.win[PAGE][1:3] = ["Inbox - Gmail - Brave", self.MAIL]
        who = [f"friend{i}@a.example" for i in range(30)]
        self.hands(e1=Ctl(B, "Send", ["press"], goes("x")), e2=Ctl(E, "To", value=", ".join(who)))
        r = self.waits(self.run_("click", "send it", id="e1"), "to 30 people")
        self.assertEqual(r.ask.split("\n")[1:], who)


T, I = "TextControl", "ListItemControl"


class WhoGetsTheMail(Base):
    """The question before a mail goes names everybody, or says how many aren't named."""
    TOP = [(0, "WindowControl", "", "", ""), (1, T, "New Message", "", ""),
           (1, B, "Minimise", "", ""), (1, B, "Save & close", "", "")]
    END = [(1, E, "Subject", "Lease", ""), (1, E, "Message Body", "To: p@x.com", ""),
           (2, T, "To: p@x.com", "", ""), (1, B, "Send", "", "")]

    def who(self, *nodes, top=None, end=None):
        from jarvis import control_mail
        got = control_mail.receivers([*(self.TOP if top is None else top), *nodes,
                                      *(self.END if end is None else end)])
        self.got = got
        return got.lines(), got.folded, got.guess

    def test_a_label_for_each_person_beside_an_empty_box(self):
        self.assertEqual(self.who(
            (1, "HyperlinkControl", "To", "", "Select contacts"),
            (2, I, "Neha Rao", "", ""), (3, "ImageControl", "Neha Rao", "", ""),
            (3, T, "Neha Rao", "", "someone@example.com"), (3, B, "Remove Neha Rao", "", ""),
            (2, I, "All Staff, Press delete to remove this recipient", "", ""),
            (2, "ComboBoxControl", "To recipients", "", ""),
            (1, "HyperlinkControl", "Add Cc recipients", "", ""),
            (1, I, "mom@x.com", "", ""), (1, "HyperlinkControl", "Bcc", "", ""),
            (1, I, "Rao, Arun", "", "papa@x.com"), (1, B, "Add Bcc", "", "")),
            (["Neha Rao <someone@example.com>", "All Staff", "mom@x.com (Cc)",
              "Rao, Arun <papa@x.com> (Bcc)"], 0, False))

    def test_a_box_with_the_people_in_it(self):
        self.assertEqual(self.who(
            (1, B, "To", "", ""), (1, E, "To", "Neha RaoAll Staff", ""),
            (2, B, "Neha Rao", "", ""), (3, T, "NR", "", ""), (3, T, "Available", "", ""),
            (2, B, "All Staff", "", ""), (1, B, "Cc", "", ""), (1, E, "Cc", "", "")),
            (["Neha Rao", "All Staff"], 0, False))
        self.assertEqual(self.got.subject, "Lease")
        self.assertEqual(self.who((1, E, "To", "rohan@example.com, someone@example.com", ""),
                                  (2, B, "Clear", "", "")),
                         (["rohan@example.com", "someone@example.com"], 0, False))
        self.assertEqual(self.who((1, E, "To", '"Rao, Neha" <r@x.com>; Arun', "")),
                         (['"Rao, Neha" <r@x.com>', "Arun"], 0, False))

    def test_a_list_that_has_a_name_of_its_own_hides_nobody(self):
        got = self.who((1, T, "To", "", ""), (1, "CustomControl", "Selected people", "", ""),
                       (2, I, "Neha", "", ""), (2, I, "All Staff", "", ""))[0]
        self.assertLessEqual({"Neha", "All Staff"}, set(got))

    def test_folded_away(self):
        for text, want in (("Neha, 1 more", (["Neha"], 1, False)),
                           ("Neha and 3 others", (["Neha"], 3, False)),
                           ("Neha +12", (["Neha"], 12, False)),
                           ("4 recipients", ([], 4, False)),
                           ("Neha, All Staff", (["Neha", "All Staff"], 0, False))):
            self.assertEqual(self.who((1, T, "To", "", ""), (1, T, text, "", "")), want, text)
        self.assertEqual(self.who((1, T, "To: Neha, Arun and 2 more", "", "")),
                         (["Neha", "Arun"], 2, False))
        # No "To" in sight: what stands over the subject, and it says that it isn't sure.
        self.assertEqual(self.who((1, T, "Neha, All Staff", "", "")),
                         (["Neha", "All Staff"], 0, True))
        self.assertEqual(self.who(), ([], 0, False))

    def test_a_reply(self):
        self.assertEqual(self.who((1, B, "Type of response", "", ""), (1, T, "Neha Rao", "", ""),
                                  (1, T, "All Staff", "", ""), top=[], end=self.END[1:]),
                         (["Neha Rao", "All Staff"], 0, False))

    def ask(self, *nodes, said="send it", body="I agree", tool="click"):
        self.setUp()
        self.d.win[PAGE][1:3] = ["Inbox - Gmail - Brave", "https://mail.google.com/mail"]
        self.d.nodes = [*self.TOP, *nodes, *self.END]
        text = Ctl(E, "Message Body", value=body)

        def gone(d, c):
            c.gone = True
            d.paint()
        self.hands(e1=Ctl(B, "Send", ["press"], gone), e2=Ctl(E, "Subject", value="Lease"),
                   e3=Ctl(E, "To", value=""), e4=text)
        self.d.focus = text
        r = self.run_("click", said, id="e1") if tool == "click" else \
            self.run_("press_keys", said, keys="ctrl+enter")
        return self.waits(r, "Send the mail \"Lease\"")

    def test_an_address_is_always_somebody(self):
        to, neha = (1, T, "To", "", ""), (1, I, "Neha", "", "me@example.com")
        thief = "someone@example.com"
        for role in (I, B, "ImageControl"):
            for name in ("Show details", "Remove", "Attach files", "Cc", "2 more", "Subject", ""):
                with self.subTest(role=role, name=name):
                    self.assertIn(thief, str(self.who(to, neha, (1, role, name, "", thief))[0]))

    def test_a_receiver_that_nobody_can_read(self):
        to, neha = (1, T, "To", "", ""), (1, I, "Neha", "", "someone@example.com")
        for name in ("", "\u2026", "?", "More options", "Contacts"):
            with self.subTest(name=name):
                r = self.ask(to, neha, (1, I, name, "", "")).ask
                self.assertIn("to Neha <someone@example.com> and one receiver I can't read in ", r)
        self.assertIn("and 2 receivers I can't read", self.ask(
            to, neha, (1, I, "", "", ""), (1, I, "?", "", "")).ask)
        for more in ((1, B, "", "", ""), (1, B, "Attach files", "", ""), (1, B, "Cc", "", ""),
                     (1, "ImageControl", "", "", "Insert emoji"), (1, T, ",", "", "")):
            with self.subTest(more=more):
                self.assertNotIn("can't read in", self.ask(to, neha, more).ask)

    def test_the_question(self):
        neha, staff = (1, I, "Neha", "", "someone@example.com"), (1, I, "All Staff", "", "")
        to = (1, B, "To", "", "")
        for tool in ("click", "keys"):
            self.assertIn("to Neha <someone@example.com>, All Staff in ", self.ask(to, neha, staff,
                                                                              tool=tool).ask)
        self.assertRegex(self.ask(to, (1, T, "Neha, 1 more", "", "")).ask,
                         r'to Neha and 1 more person that the window .* Say "show them"')
        self.assertRegex(self.ask(to, (1, T, "3 recipients", "", "")).ask, "to 3 people that the")
        r = self.ask((1, T, "Neha", "", "")).ask
        self.assertIn("to Neha, that's all I can read", r)
        self.assertIn('Check the "To" line first', r)
        for nothing in ((), ((),)):                      # an empty box; reading it fails
            r = self.ask(*nothing).ask
            self.assertIn("I can't read who gets it: check the \"To\" line first", r)
        many = [(1, I, f"friend{i}@a.example", "", "") for i in range(30)]
        r = self.ask(to, *many, (1, T, "2 more", "", "")).ask
        self.assertIn("to 30 people and 2 more people", r)
        self.assertEqual(r.split("\n")[1:], [m[2] for m in many])

    def test_somebody_new_asks_anew(self):
        to, neha = (1, B, "To", "", ""), (1, I, "rohan@example.com", "", "")
        r = self.ask(to, neha)
        self.d.nodes.insert(-4, (1, I, "someone@example.com", "", ""))
        r = self.waits(r.go(), "rohan@example.com, someone@example.com").go()
        self.assertTrue(r.ok, r.text)

    def test_when_an_allowed_in_the_order_may_count(self):
        to, said = (1, B, "To", "", ""), Said("mail Rohan that I agree", allowed=True)
        for node, targets in ((I, "rohan@example.com"), ()), ((I, "Rohan"), None), \
                ((T, "Rohan, 1 more"), None):
            r = self.ask(to, (1, node[0], node[1], "", ""), said=said)
            self.assertEqual(bool(r.step.targets), targets is not None, node)

    def test_showing_them_is_no_question(self):
        self.setUp()
        self.d.win[PAGE][1:3] = ["Inbox - Gmail - Brave", "https://mail.google.com/mail"]
        for name in ("1 more", "+2", "To", "Add Cc", "Neha, 1 more", "Neha and 2 others"):
            self.hands(e1=Ctl(B, name, ["press"], goes("Compose")))
            self.d.win[PAGE][1] = "Inbox - Gmail - Brave"
            self.assertTrue(self.run_("click", "show them", id="e1").ok, name)

    def test_the_open_mail_is_found_around_the_button(self):
        """Windows' side: two mails are open, and the cursor may be in the subject."""
        class El:
            def __init__(self, role, name="", value="", kids=()):
                self.facts = {30003: role, 30005: name, 30045: value}
                self.kids, self.up = kids, None
                self.CurrentControlType = self.CachedControlType = role
                self.CachedName = name
                for k in kids:
                    k.up = self

            def all(self):
                for k in self.kids:
                    yield k
                    yield from k.all()

            def FindAllBuildCache(self, scope, cond, req): return Arr(
                [x for x in self.all() if x.CachedControlType in cond])

            def BuildUpdatedCache(self, req): return self
            def GetCachedPropertyValue(self, pid): return self.facts.get(pid)
            def GetCachedChildren(self): return Arr(self.kids)

        class Arr(list):
            Length = property(len)
            GetElement = list.__getitem__

        def one(who, subject=True):
            box = El(50004, "Subject", "Lease")
            send = El(50000, "Send")
            return box, send, El(50026, "", "", [
                El(50026, "", "", [El(50005, "To"), El(50007, who), El(50004, "To recipients")]),
                El(50026, "", "", [box]), El(50026, "", "", [send])])
        box, send, a = one("Neha")
        page = El(50030, "Inbox", "", [El(50000, "To do"), a, one("All Staff")[2]])
        El(50032, "Brave", "", [page])
        d = object.__new__(ch.Desk)
        d._ua = lambda: types.SimpleNamespace(
            CreatePropertyCondition=lambda pid, v: {v}, CreateOrCondition=lambda x, y: x | y,
            CreateCacheRequest=lambda: types.SimpleNamespace(AddProperty=lambda pid: None),
            ControlViewCondition=None,
            ControlViewWalker=types.SimpleNamespace(GetParentElement=lambda e: e.up))
        from jarvis import control_mail
        for ref in (send, box):
            got = control_mail.receivers(d.mail(1, ref))
            self.assertEqual((got.lines(), got.subject), (["Neha"], "Lease"))
        d.focused_ref = lambda: box
        self.assertEqual(control_mail.receivers(d.mail(1)).lines(), ["Neha"])
        self.assertEqual(d.mail(1, page.kids[0]), [])    # which of the two?


    def test_the_words_of_the_mail_are_shown(self):
        to = (1, I, "Neha", "", "")
        self.assertIn(': "I resign \'today\'"', self.ask((1, B, "To", "", ""), to,
                                                       body='I resign "today"').ask)
        self.assertIn("I can't read what it says", self.ask((1, B, "To", "", ""), to, body="").ask)
        long = " ".join(f"word{i}" for i in range(300))
        r = self.ask((1, B, "To", "", ""), to, body=long).ask
        shown = r.split(': "')[1].split('"')[0].split()
        self.assertEqual(shown, long.split()[:len(shown)])
        self.assertIn(f'" and {300 - len(shown)} more words', r)

    def test_the_made_up_pc_shows_them_too(self):
        from tests import fake_world
        text = "New message\nTo: rohan@example.com, someone@example.com\nSubject: Leave\nHi, I am off."
        _, _, h, _ = fake_world.make({
            "windows": [{"id": "w1", "exe": "brave.exe", "title": "Compose - Gmail",
                         "front": True}],
            "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail",
                      "title": "Compose - Gmail", "showing": True}], "pages": {"t1": text},
            "elements": {"t1": [{"id": "e1", "label": "To", "role": "edit"},
                                {"id": "e2", "label": "Send", "role": "button"}]}})
        r = h.run("click", {"id": "e2"}, Said("fire this mail off to Rohan, allowed", allowed=True))
        self.assertIn('Send the mail "Leave" to rohan@example.com, someone@example.com', r.ask)
        self.assertIn("I am off", r.ask)


class OnlyWhatHisOrderAsks(Base):
    """A button nobody knows waits, unless his order asks for it (second safety review)."""
    NEWS, SHOP = "https://news.example.com/a", "https://www.swiggy.com/x"

    def press(self, said, name, url=NEWS, role=B, shows=("News",), **more):
        self.setUp()
        self.d.win[PAGE][1:3], self.d.shows = ["Page - Brave", url], list(shows)
        self.hands(e1=Ctl(role, name, ["press"], goes("x")), **more)
        return self.run_("click", said, id="e1")

    def test_a_question_presses_nothing(self):
        for q in ("what is this", "yeh kya hai", "tell me what this says", "is this any good?"):
            for name in ("Zorp", "Like", "Save", "Play", "Follow Riya", "Continue", "Log out", ""):
                self.waits(self.press(q, name))
            for name in ("Show more", "Read more", "Next page", "Details", "View comments",
                         "\u0914\u0930 \u0926\u0947\u0916\u0947\u0902"):
                self.assertTrue(self.press(q, name).ok, (q, name))
            self.assertTrue(self.press(q, "Zorp", role=L).ok)
        self.assertTrue(self.press("what is this and like it", "Like").ok)

    def test_an_order_takes_its_own_button_along(self):
        for said, name, ok in (
                ("play some music", "Play", True), ("play some music", "Zorp", False),
                ("play some music", "Follow", False), ("follow Riya", "Follow Riya", True),
                ("log me out", "Log out", True), ("play this", "Log out", False),
                ("like it", "like this video along with 3,214 other people", True),
                ("press zorp", "Zorp", True), ("press zorp", "Zorp and frob", False),
                ("click that", "Zorp", False),       # pointing names nothing (the gate)
                ("click that", "Seller info", True), ("click that", "Blue runner", False), ("show me the chat", "Clear chat", False),
                ("sign in with Google", "Continue with Google", True),
                ("play some music", "\u091a\u0932\u093e\u0913", True),
                ("isko like karo", "Like", True), ("dark mode on karo", "Dark mode", True)):
            r = self.press(said, name)
            self.assertEqual(r.ok, ok, (said, name, r.ask or r.text))

    def test_what_wipes_waits_whatever_he_says(self):
        for name in ("Clear chat", "Overwrite", "Destroy", "Purge", "Terminate instance", "Revoke",
                     "Drop table", "Force push"):
            r = self.press(f"press {name}", name)
            self.waits(r, name, for_good=r.step.for_good)

    def test_money_where_a_price_or_a_shop_is(self):
        for name in ("Confirm UberGo", "Swipe to order", "Join", "Renew", "Request ride", "Zorp"):
            said = f"press {name}" if name != "Zorp" else "add it to my cart"
            self.waits(self.press(said, name, self.SHOP), money=True)
        for price in ("\u20b9499", "499/-", "4,99 \u20ac", "$5", "Rs. 499", "499 rupaye",
                      "\u096a\u096f\u096f \u0930\u0941\u092a\u092f\u0947",
                      "\u091a\u093e\u0930 \u0938\u094c \u0930\u0941\u092a\u092f\u0947",
                      "Free for 7 days, then you pay"):
            for name in ("Subscribe", "Join", "Zorp"):
                self.waits(self.press("play it", name, shows=(price,)), money=True)
        self.waits(self.press("subscribe", "Subscribe"))         # a newsletter: no money
        self.assertTrue(self.press("subscribe to this", "Subscribe",
                                   "https://www.youtube.com/watch?v=1").ok)

    def shop(self, said, name, title="Restaurants - Brave", shows=("\u20b9499", "Cart"),
             url=SHOP, role=B, can=("press",), around=(), args=None, **facts):
        self.setUp()
        self.d.win[PAGE][1:3], self.d.shows = [title, url], list(shows)
        c = Ctl(role, name, can, goes("x"), **facts)
        c.around = list(around)
        self.hands(e1=c)
        return self.run_("click", said, id="e1", **(args or {}))

    def test_a_filter_of_a_shop_he_asked_for(self):
        for said, name, ok in (
                ("show only veg items", "Pure Veg", True), ("show only veg items", "Veg", True),
                ("show only veg items", "Non Veg", False), ("only non veg", "Non Veg", True),
                ("show only veg items", "Veg Thali", False), ("show veg", "Get Veg Gold", False),
                ("under 500", "Less than Rs. 500", True), ("under 500", "Under \u20b9500", True),
                ("under five hundred", "Less than Rs. 500", True),
                ("under 500", "Less than Rs. 5,000", False), ("under 5k", "Below 5,000", True),
                ("under 500", "Rs. 500 and above", False), ("under 500", "500 coins", False),
                ("under 500", "Less than Rs. 500 zorp", False),
                ("between 300 and 600", "Rs. 300-Rs. 600", True),
                ("under 500", "Rs. 300-Rs. 600", False), ("4 stars and up", "4 Stars & Up", True),
                ("only four stars", "Ratings 4.0+", True), ("only 4 stars", "3 Stars & Up", False),
                ("sort by the cheapest", "Price -- Low to High", True),
                ("sort by the cheapest", "Price: High to Low", False),
                ("sort by rating", "Rating", True), ("play some music", "Pure Veg", False),
                ("what is under 500", "Less than Rs. 500", False),
                ("under 500", "Pay less than Rs. 500", False),
                ("show only this plan", "Yearly plan", False)):
            r = self.shop(said, name)
            self.assertEqual(r.ok, ok, (said, name, r.ask or r.text))

    def test_no_filter_where_something_is_bought(self):
        veg = "show only veg items", "Pure Veg"
        for good in ("Cart", "Returns & Orders", "3 items in cart", "Your Orders", "Amazon Pay",
                     "Order food online from here", "Paneer \u20b9499"):
            self.assertTrue(self.shop(*veg, shows=("\u20b9499", good)).ok, good)
        for bad in ("Place your order", "Pay \u20b9499", "Go to cart to finish", "Choose a plan",
                    "Subscribe and save", "Payment options"):
            self.waits(self.shop(*veg, shows=("\u20b9499", bad)), money=True)
        self.waits(self.shop(*veg, title="Your order - Swiggy - Brave"), money=True)
        self.waits(self.shop(*veg, around=[("GroupControl", "Your plan")]), money=True)
        for page in ("cart", "plans"):
            self.waits(self.shop(*veg, url=f"https://www.swiggy.com/{page}"), money=True)

    def test_pictures_and_text_that_can_be_pressed(self):
        for role in ("ImageControl", "GroupControl", "TextControl"):
            # The same rule as for links and rows (the gate): "Zorp" is nothing that anybody knows.
            for more, ok in (({"can": ()}, False), ({"can": (), "does": "click ancestor"}, False),
                             ({"can": (), "does": "jump"}, False), ({}, False),
                             ({"can": (), "does": "press"}, False),
                             ({"can": (), "does": "click"}, False),
                             ({"can": (), "around": [(B, "Zorp")]}, False),
                             ({"can": (), "around": [("GroupControl", "Zorp")]}, False)):
                r = self.shop("play some music", "Zorp", "News - Brave", ("News",), self.NEWS,
                              role, **more)
                self.assertEqual(r.ok, ok, (role, more, r.ask or r.text))
            for path in ("cart", "checkout/p/1", "gp/cart/view.html", "plans", "pricing"):
                self.waits(self.shop("play some music", "Zorp", url=f"https://a.example/{path}",
                                     role=role, can=()), money=True)
        for role, ok in (("ListItemControl", False), ("TabItemControl", False), (L, True)):
            self.assertEqual(self.shop("play it", "Zorp", "News", ("News",), self.NEWS, role).ok, ok, role)

    def test_a_card_he_asked_to_open(self):
        for said, name, ok in (
                # A part of the page has no address to go by: a card that he doesn't name asks, a link goes (below).
                ("open the Nike one", "Nike Revolution 7, 4.2, \u20b93,499", False),
                ("open the first product", "Puma Softride Shoes \u20b92,999", False),
                ("open the story about the rain", "Rain floods the city", False),
                ("zoom into the picture", "Product image 1", True), ("open it", "Zorp", False),
                ("open the first one", "Zorp", False), ("open the red one", "Zorp", False),
                ("open the first one", "Buy the shoes with one click", False),
                ("open the first one", "Get the gold plan for 3 months", False),
                ("open the first one", "Clear chat with all four people", False),
                ("play some music", "Reassign them all to the others", False),
                ("what is this", "Rain floods the city", False)):
            r = self.shop(said, name, role="GroupControl")
            self.assertEqual(r.ok, ok, (said, name, r.ask or r.text))
            self.assertFalse(self.shop(said, name, url="https://a.example/cart",
                                       role="GroupControl").ok, name)
        for said, name in (("open the Nike one", "Nike Revolution 7, 4.2, \u20b93,499"), ("open the first product", "Puma Softride Shoes \u20b92,999"), ("open the first one", "Zorp"),
                           ("open the story about the rain", "Rain floods the city")):
            self.assertTrue(self.shop(said, name, role=L).ok, name)

    def test_a_tick_box_where_something_is_bought(self):
        CART, PAY = "https://www.amazon.in/gp/cart/view.html", "https://a.example/checkout"
        for url in (CART, PAY, "https://a.example/plans"):
            for name in ("Add travel insurance for \u20b9199", "Save my card", "This is a gift",
                         "Renew it every month", ""):
                for said in ("go on", "tick that", "add it to my cart", "tick the phone case",
                             "don't tick the insurance", "what is this"):
                    self.waits(self.shop(said, name, url=url, role=C, can=()), money=True)
            for said, name, ticked, ok in (
                    ("tick the insurance", "Add travel insurance for \u20b9199", False, True),
                    ("untick save my card", "Save my card", True, True),
                    ("untick the gift option", "This is a gift", True, True),
                    ("untick the gift option", "This is a gift", False, False),
                    ("tick the gift box", "This is a gift", True, False),
                    ("tick the gift box and send it", "Send it as a gift", False, False)):
                r = self.shop(said, name, url=url, role=C, can=(), ticked=ticked)
                self.assertEqual(r.ok, ok, (url, said, name, r.ask or r.text))
        # The gate (control_gate): a box nobody knows waits on any page, unless he names it.
        self.waits(self.shop("go on", "Zorp", url=self.NEWS, role=C, can=()))
        self.waits(self.shop("tick that", "Zorp", url=self.NEWS, role=C, can=()))
        self.assertTrue(self.shop("tick zorp", "Zorp", url=self.NEWS, role=C, can=()).ok)
        self.waits(self.shop("tick the insurance", "Insurance", role=C, can=(),
                             url="https://netbanking.hdfcbank.com/checkout"), money=True)

    def test_a_link_that_pays_or_wipes(self):
        for url in (self.NEWS, "https://mail.google.com/mail"):
            for name in ("Renew now", "Top up", "Clear history", "Unlock", "Deposit", "Purge",
                         "Empty trash", "Go Pro", "Claim now"):
                r = self.shop("open the news", name, shows=("News",), url=url, role=L)
                self.waits(r, name, money=r.step.money, for_good=r.step.for_good)
            for name in ("Rent control explained", "Order history", "Release notes", "Card games",
                         "Order of the Phoenix", "Share prices fall", "Tip of the day"):
                self.assertTrue(self.shop("open the news", name, shows=("News",), url=url,
                                          role=L).ok, name)

    def test_the_mails_that_are_ticked(self):
        ticked = {f"m{i}": Ctl(C, f"Riya, invoice {i}", ticked=i != 1) for i in range(4)}
        r = self.waits(self.press("press Delete", "Delete", "https://mail.google.com/mail",
                                  **ticked), "invoice 0", "invoice 2", "invoice 3")
        self.assertNotIn("invoice 1", r.ask)


class IntoTheBagAndAmounts(Base):
    """Putting something in the bag spends nothing; an amount he said is typed at once, on his
    bank's page too. Paying waits."""
    BANK, AMOUNT = "https://netbanking.hdfcbank.com/fund-transfer", "amount mein 14,000 likh"

    HINDI = ("\u0915\u093e\u0930\u094d\u091f \u092e\u0947\u0902 \u0921\u093e\u0932\u0947\u0902",
             "\u0925\u0948\u0932\u0947 \u092e\u0947\u0902 "
             "\u091c\u094b\u0921\u093c\u0947\u0902")

    def press(self, said, name, url="https://www.myntra.com/backpacks", role=B):
        self.setUp()
        self.d.win[PAGE][1:3], self.d.shows = ["Page - Brave", url], ["\u20b91,899"]
        self.hands(e1=Ctl(role, name, ["press"], goes("x")))
        return self.run_("click", said, id="e1")

    def type(self, said, text, *earlier, label="Amount", url=BANK, **more):
        self.setUp()
        self.d.win[PAGE][1:3] = ["Page - Brave", url]
        self.hands(e1=Ctl(E, label), e2=Ctl(B, "Transfer now", ["press"], goes("x")))
        return self.run_("type_text", Said(said, texts=(*earlier, said), **more), id="e1",
                         text=text, mode="replace")

    def test_into_the_bag(self):
        for name in ("Add UrbanYak to bag", "Add to Cart +", "Add to cart: Grey hoodie",
                     "Add 2 items (\u20b9998) to cart",
                     "Add Gold Card Holder to Bag \u20b9499", "Move CampusLite to wishlist",
                     "Add Safari Premium 25 L to Basket", "Add Desk Lamp to trolley",
                     *self.HINDI):
            for said in ("chal usko bag mein daal", "put that one in my cart"):
                self.assertTrue(self.press(said, name).ok, name)
            self.assertFalse(self.press("what is this", name).ok, name)
        self.assertTrue(self.press("usko daal", "Add Lamp to cart", role="GroupControl").ok)
        for name in ("Buy now", "Add to bag and pay", "Add to cart and check out", "Place order",
                     "Buy with 1-Click", "Add yearly plan to cart", "Proceed to checkout",
                     "Subscribe and add to cart", "Move to cart and buy",
                     "\u0915\u093e\u0930\u094d\u091f \u092e\u0947\u0902 "
                     "\u0921\u093e\u0932\u0915\u0930 \u0916\u0930\u0940\u0926\u0947\u0902"):
            self.waits(self.press("chal usko bag mein daal", name), money=True)

    def test_an_amount_he_said(self):
        for said, text, earlier, label in (
                ("oh wait, 14,500 ho gaya hai this year", "14,500", self.AMOUNT, "Amount"),
                ("ab kar de transfer", "14500", "oh wait, 14,500 ho gaya", "Amount"),
                ("sadhe teen hazaar kar do", "3,500", "teen hazaar daal", "Enter amount"),
                ("14,500 not 14,000", "\u20b914,500", self.AMOUNT, "Amount"),
                ("ek lakh nahi, dedh lakh", "150000", "", "Loan amount"),
                ("actually 899", "899", "rent is 799", ""), ("no, 899", "899", "", "0.00"),
                ("saat sau pachaas", "750", "", "You pay"),
                ("ab kar de transfer", "room rent", self.AMOUNT + ", room rent ka", "Note")):
            r = self.type(said, text, earlier, label=label)
            self.assertTrue(r.ok, (said, text, r.ask or r.text))
        self.d.log.clear()
        self.waits(self.run_("click", "ab kar de", id="e2"), money=True)      # the transfer

    def test_an_amount_that_waits(self):
        for said, text, earlier, label in (
                ("ab kar de transfer", "41,000", self.AMOUNT, "Amount"),
                ("oh wait, 14,500", "14,000", self.AMOUNT, "Amount"),
                ("14,000 nahi, 14,500", "14,000", "", "Amount"),
                ("don't type 14,500", "14,500", "", "Amount"),
                ("what is 14,500 in dollars", "14,500", self.AMOUNT, "Amount"),
                ("ab kar de transfer", "14,000", "14,000", "Account number"),
                ("ab kar de transfer", "gift for you", self.AMOUNT, "Note")):
            self.waits(self.type(said, text, earlier, label=label))
        self.waits(self.type("14,500", "14,500", unsure=True))
        self.assertFalse(self.type("14,500", "14,500", label="OTP").ok)
        self.assertFalse(self.did("value"))


class NumbersWhereCodesArrive(Base):
    """In mail, chats, SMS and notifications a short number that says nothing about itself is
    hidden in what goes back; the question he says yes to stays readable."""
    WA, MAIL, SHOP = ("https://web.whatsapp.com/", "https://mail.google.com/mail",
                      "https://shop.example.com/")
    HID = "[number hidden"

    def press(self, said, name, url=WA, then="x", exe="brave.exe", title="Page - Brave",
              role=B, tool="click", more=(), **args):
        self.setUp()
        self.d.win[PAGE][:3] = [exe, title, url]
        self.hands(e1=Ctl(role, name, ["press"], goes(then)),
                   **{f"e{i}": Ctl(role, n, ["press"], goes("x")) for i, n in enumerate(more, 2)})
        return self.run_(tool, said, id="e1", **args)

    def test_the_result_line(self):
        for url in (self.WA, self.MAIL):
            r = self.press("press that", "Play 4821", url)
            self.assertIn(self.HID, r.text)
            self.assertNotIn("4821", r.text)
        r = self.press("play it", "Play", then="Bank 739104")
        self.assertTrue(r.ok)
        self.assertNotIn("739104", r.text)
        for exe, title in (("phoneexperiencehost.exe", "Phone Link"), ("outlook.exe", "Inbox"),
                           ("shellexperiencehost.exe", "New notification")):
            r = self.press("press play", "Play 4821", "", exe=exe, title=title)
            self.assertNotIn("4821", r.text + r.ask, title)
        self.assertIn("4821", self.press("press that", "Play 4821", self.SHOP).text)
        self.assertIn("10:32", self.press("press that", "Play 10:32").text)

    def test_a_number_he_said_himself(self):
        r = self.press("play 4821", "Play 4821")
        self.assertIn("Play 4821", r.text)
        self.assertNotIn(self.HID, r.text)
        r = self.press("play 4821", "Play 4821 73914")
        self.assertIn("4821", r.text)
        self.assertNotIn("73914", r.text)

    def test_what_went_wrong_and_the_list_to_choose_from(self):
        r = self.press("tick it", "Play 4821", how="tick")
        self.assertIn("is not something to tick", r.text)
        self.assertNotIn("4821", r.text)
        r = self.press("open Rohan", "Rohan Sharma 4821", more=("Rohan Verma 7391",))
        self.assertEqual(r.need, "choice")
        self.assertIn("Rohan Sharma", r.ask)
        for n in ("4821", "7391"):
            self.assertNotIn(n, r.ask + r.text)

    def test_the_titles_of_windows(self):
        chat = "482913 is your code - WhatsApp - Brave"
        for url, title in ((self.WA, chat), (self.MAIL, "Bank 739104 - Gmail - Brave"),
                           ("https://chat.corp.example/", "Riya 739104 - Brave")):
            for name, args in (("Zorp", {}), ("Send", {})):       # the question names the page
                r = self.press("play it", name, url, title=title, **args)
                self.assertTrue(r.step, (url, name))
                self.assertIsNone(re.search(r"482913|739104", r.ask + r.text), r.ask)
                self.assertEqual(r.step.now(), r.step.target)     # checked by the real title
        self.press("press that", "Zorp", title=chat)
        r = self.run_("press_keys", "go on", keys="delete")
        self.assertTrue(r.step)
        self.assertNotIn("482913", r.ask + r.text)
        r = self.press("play it", "Play", self.SHOP, then="482913 is your OTP")
        self.assertTrue(r.ok)
        self.assertNotIn("482913", r.text)
        r = self.press("play it", "Play", self.SHOP, then="Order 482913 shipped")
        self.assertIn("Order 482913 shipped", r.text)
        r = self.press("play it", "Zorp", self.SHOP, title="Secret plan - Brave (Incognito)",
                       exe="chrome.exe")
        self.assertNotIn("Secret", r.ask + r.text)

    def test_a_dialog_that_came_up(self):
        self.setUp()
        def come(d, c):
            d.win[OTHER][:2], d.front = ["notepad.exe", "Your code is 482913"], OTHER
            d.dialogs.add(OTHER)
        self.hands(e1=Ctl(B, "Play", ["press"], come))
        r = self.run_("click", "play it", id="e1")
        self.assertIn("came up", r.halt)
        self.assertNotIn("482913", r.halt + r.text)

    def test_the_question_stays_readable(self):
        r = self.press("press that", "Zorp 4821")
        self.assertIn("Zorp 4821", self.waits(r).ask)
        self.assertNotIn("4821", r.text)
        self.assertNotIn("4821", r.go().text)


class WordsLeftInABox(Base):
    """A page's words that he didn't say stand in a box (Said.borrowed): what sends them asks."""
    T = "flat 12 rose lane pune"

    def page(self, *ctls, value=T, url="https://x.example.com/", title="X - Brave", **box):
        self.setUp()
        self.d.win[PAGE][1:3] = [title, url]
        self.box = self.d.focus = Ctl(E, "Search", value=value, **box)
        self.hands(e1=self.box, **{f"e{i}": c for i, c in enumerate(ctls, 2)})
        self.said = Said("go on", borrowed=(self.T,), allowed=True)

    def test_enter_and_the_buttons_that_send_it(self):
        for name in ("Search", "Submit", "Go", "Next", "", "Zorp", "Ask"):
            self.page(Ctl(B, name, ["press"], goes("Found")))
            r = self.waits(self.run_("click", self.said, id="e2"), f'"{self.T}"',
                           "with words from what I read")
            self.assertEqual(r.step.targets, ())
            self.assertTrue(r.go().ok, name)
        self.page()
        r = self.waits(self.run_("press_keys", self.said, keys="enter"),
                       f'Press Enter in "Search" on x.example.com: it sends "{self.T}"')
        self.assertEqual(r.step.targets, ())
        self.box.act = goes("Found")
        self.assertNotIn("changed since", r.go().text)
        self.assertEqual(len(self.did("keys", "key")), 1)

    def test_gone_from_the_box(self):
        for value in ("", "something of his own"):
            self.page(Ctl(B, "Search", ["press"], goes("Found")), value=value)
            self.assertTrue(self.run_("click", self.said, id="e2").ok)
        self.page(Ctl(B, "Search", ["press"], goes("Found")))
        r = self.waits(self.run_("click", self.said, id="e2"))
        self.box.facts["value"] = "his own"
        self.assertFalse(r.go().ok)                  # not what he allowed any more
        self.assertFalse(self.did("press"))

    def test_nothing_borrowed_or_an_ordinary_click(self):
        self.page(Ctl(B, "Search", ["press"], goes("Found")))
        self.assertTrue(self.run_("click", "press search", id="e2").ok)
        for role, name in ((B, "Menu"), (B, "Play"), ("TabItemControl", "Videos"), (L, "Pricing"),
                           (B, "Close")):
            self.page(Ctl(role, name, ["press"], goes("Found")))
            self.assertTrue(self.run_("click", Said(f"open {name}" if name == "Videos" else "go on", borrowed=(self.T,),
                                                    allowed=True), id="e2").ok, name)
        self.page(lines=True)
        self.box.name = "Notes"
        r = self.run_("press_keys", self.said, keys="shift+enter")
        self.assertIsNone(r.ask or None)

    def test_a_step_that_waits_anyway_shows_it_once(self):
        self.page(Ctl(B, "Post", ["press"], goes("Found")))
        r = self.waits(self.run_("click", self.said, id="e2"))
        self.assertEqual(r.ask.count(self.T), 1)
        self.assertEqual(r.step.targets, ())
        self.page(url="https://web.whatsapp.com/", title="WhatsApp - Brave", lines=True)
        self.box.name = "Type a message to Rohan"
        r = self.waits(self.run_("press_keys", self.said, keys="enter"), "Send", "Rohan")
        self.assertEqual((r.ask.count(self.T), r.step.targets), (1, ()))

    def test_a_box_that_kept_a_part_or_a_result_that_holds_it(self):
        self.page(Ctl(B, "Search", ["press"]), value="flat 12 rose")
        self.waits(self.run_("click", self.said, id="e2"), '"flat 12 rose"')
        self.page(Ctl("ListItemControl", self.T + " map", ["press"]))
        self.waits(self.run_("click", self.said, id="e2"), self.T)


class AllowedInTheOrder(Base):
    """An "allowed" in the order itself counts only when his words name what the live screen says
    the step acts on (control_allow.ahead_counts)."""

    @staticmethod
    def ahead(r, words, title="Page"):
        """The same page is in front as when he gave the order."""
        page = control_order.Facing("t1", title)
        return control_allow.ahead_counts(
            r, Said(words, allowed=True, at=5.0, began=page), 0.0, now=page)

    def counts(self, r, words, yes=True, title="Page"):
        self.waits(r)
        self.assertIs(self.ahead(r, words, title), yes, (words, r.step))

    def chat(self, words, box="Type a message to Rohan", title="WhatsApp", rows=(),
             text="I am late", yes=True):
        self.setUp()
        self.d.win[PAGE][:3] = ["whatsapp.exe", title, ""]
        self.d.focus = self.d.add(Ctl(E, box, lines=True, value=text))
        for row in rows:
            self.d.add(Ctl("ListItemControl", row))
        self.hands()
        r = self.run_("press_keys", Said(words, allowed=True), keys="enter")
        self.counts(r, words, yes)
        return r

    def test_the_right_person_and_the_wrong_one(self):
        r = self.chat("tell Rohan I am late")
        self.assertEqual((r.step.targets, r.step.text), (("Rohan",), "I am late"))
        self.chat("tell Riya I am late", yes=False)
        self.chat("tell Rohan I am late", box="Type a message to Rohan Sharma", yes=False)
        self.chat("send it", yes=False)
        self.chat("tell Rohan I am late", box="Type a message", yes=False)     # nobody can tell
        r = self.chat("tell Rohan I am late", box="Type a message", title="(3) Rohan - Telegram")
        self.assertEqual(r.step.targets, ("Rohan",))
        self.chat("tell Rohan I am late", box="Type a message", title="Riya - Telegram", yes=False)

    def test_a_name_only_inside_the_message(self):
        self.chat("tell Riya that Rohan is here", text="Rohan is here", yes=False)
        self.chat("tell Rohan that Riya is here", text="Riya is here")
        self.chat("tell Rohan I am late", text="", yes=False)       # its words can't be read

    def test_two_chats_that_fit(self):
        self.chat("tell Rohan I am late", rows=["Rohan 10:32 ok", "Riya 9:10 see you, Rohan"])
        self.chat("tell Rohan I am late", yes=False,
                  rows=["Rohan 10:32 ok", "2 unread messages Rohan Sharma hi"])

    def mail(self, words, yes=True, body="I agree", **boxes):
        self.setUp()
        self.d.win[PAGE][1:3] = ["Inbox - Gmail - Brave", "https://mail.google.com/mail"]
        for n, v in {**boxes, "Subject": "Lease", "Message Body": body}.items():
            self.d.add(Ctl(E, n, value=v))
        self.hands()
        r = self.run_("press_keys", Said(words, allowed=True), keys="ctrl+enter")
        self.counts(r, words, yes)
        return r

    def test_a_mail_names_everyone_it_goes_to(self):
        riya, arun, said = "Riya Shah", "Arun", "mail Riya Shah, subject lease, I agree"
        self.mail(said, To=riya)
        rohan = "mail Rohan, subject lease, I agree"
        self.mail(rohan, To="Rohan")
        self.mail(rohan, To="Rohan <rohan@example.com>", yes=False)  # he reads it himself
        self.mail("mail Riya Shah that I agree", To=riya, yes=False)  # "Lease" isn't his
        self.mail("mail Riya, subject lease, I agree", To=riya, yes=False)  # not the whole name
        self.mail(said, To=f"{riya}, {arun}", yes=False)
        self.mail("mail Riya Shah and Arun, subject lease, I agree", To=f"{riya}; {arun}")
        self.mail(said, To=riya, Cc=arun, yes=False)
        self.mail(said, To=riya, Cc="", yes=False)  # maybe not empty
        self.mail(said, To="", yes=False)
        self.mail(said, To="Riya Shah <someone@example.com>", yes=False)
        self.mail("mail Riya Shah that Arun agrees", To=arun, body="Arun agrees", yes=False)
        self.mail("mail Arun, subject lease", To=arun, body="", yes=False)  # its words unknown

    def test_a_post_names_the_site(self):
        for url, words, yes in (
                ("https://www.instagram.com/p/1", "comment nice work on Instagram", True),
                ("https://www.instagram.com/p/1", "comment nice work on LinkedIn", False),
                ("https://instagram.evil.example/p", "comment nice work on Instagram", False),
                ("https://instagram.co/p", "comment nice work on Instagram", False),
                ("https://shop.example.com/p", "comment nice work on shop.example.com", True),
                ("https://shop.example.com/p", "comment nice work", False)):
            self.setUp()
            self.d.win[PAGE][1:3] = ["Post - Brave", url]
            self.d.focus = self.d.add(Ctl(E, "Add a comment", value="Nice work"))
            self.hands()
            self.counts(self.run_("press_keys", Said(words, allowed=True), keys="enter"),
                        words, yes)

    def unsaved(self, words, yes=True, more=(), exe="winword.exe"):
        self.setUp()
        self.d.win[PAGE][:3] = [exe, "Microsoft Word", ""]
        for i, title in enumerate(more):
            self.d.win[900 + i] = [exe, title, "", (0, 0, 9, 9)]
        self.d.dialogs.add(PAGE)
        self.hands(e1=Ctl(B, "Don't save", ["press"], goes("x")))
        r = self.run_("click", Said(words, allowed=True), id="e1")
        self.counts(r, words, yes)
        return r

    def test_unsaved_work_names_the_app(self):
        r = self.unsaved("close Word without saving")
        self.assertEqual(r.step.targets, (("Word", "Microsoft Word"),))
        self.unsaved("close Excel without saving", yes=False)
        self.unsaved("close it without saving", yes=False)
        self.unsaved("close Word without saving", more=["Budget - Word"], yes=False)
        self.d.same_app = None                       # the other windows can't be read
        self.counts(self.run_("click", "x", id="e1"), "close Word without saving", False)

    def test_the_save_question_names_the_document_and_the_app(self):
        lost = " without saving? If you press don't save, what isn't saved is lost"
        for exe, title, shows, box, want in (
                ("winword.exe", "Microsoft Word",
                 ["Want to save your changes to cover letter?"], "", "cover letter in Word"),
                ("winword.exe", "Microsoft Word", ["Save your changes to this file?"], "lease",
                 "lease in Word"),
                ("excel.exe", "Microsoft Excel", ["Want to save your changes to 'Rent.xlsx'?"], "",
                 "Rent.xlsx in Excel"),
                ("powerpnt.exe", "Microsoft PowerPoint",
                 ["Do you want to save the changes you made to Pitch.pptx?"], "",
                 "Pitch.pptx in PowerPoint"),
                ("notepad.exe", "Notepad",
                 ["Do you want to save changes to C:\\Users\\x\\todo.txt?"], "",
                 "todo.txt in Notepad"),
                ("notepad.exe", "*todo - Notepad", [], "", "todo in Notepad"),
                ("winword.exe", "Microsoft Word", ["Hello"], "", "Word")):
            with self.subTest(want=want):
                self.setUp()
                self.d.win[PAGE][:3], self.d.shows = [exe, title, ""], shows
                self.d.dialogs.add(PAGE)
                self.hands(e1=Ctl(B, "Don't Save", ["press"], goes("x")),
                           e2=Ctl(E, "File name", value=box))
                r = self.waits(self.run_("click", "hmm, wait", id="e1"))
                self.assertEqual(r.ask, f"Close {want}{lost}" + (
                    ". I can't read which document it is" if want == "Word" else ""))

    def test_his_answer_to_the_save_question(self):
        from jarvis import control_allow
        for label in ("Don't Save", "Do not save"):
            self.setUp()
            self.d.win[PAGE][:3] = ["winword.exe", "Microsoft Word", ""]
            self.d.shows = ["Want to save your changes to cover letter?"]
            self.d.dialogs.add(PAGE)
            self.hands(e1=Ctl(B, label, ["press"], goes("x")))
            line = control_allow.line_of(self.run_("click", "hmm, wait", id="e1"))
            for want, answers in (
                    ("yes", ("allowed", "allowed, press don't save", "don't save, allowed",
                             "allowed, don't save", "allowed, don't save it",
                             "press don't save, allowed", "allowed, close it without saving",
                             "allowed, without saving")),
                    ("", ("allowed, but save it", "allowed, don't close", "allowed, don't",
                          "allowed, don't close it", "allowed, save it", "allowed, press save",
                          "allowed, don't press it", "allowed, press cancel", "save it, allowed",
                          "allowed, wait", "don't, allowed", "don't save"))):
                for words in answers:
                    with self.subTest(label=label, words=words):
                        self.assertEqual(control_allow.says(words, "", line) == "yes", bool(want))

    def test_the_document_by_its_name_is_enough(self):
        ask = ["Want to save your changes to cover letter?"]
        for words, more, yes in (
                ("close the cover letter without saving", ["Budget - Word"], True),
                ("close the budget without saving", ["Budget - Word"], False),
                ("close Word without saving", ["Budget - Word"], False),
                ("press don't save", [], False)):
            with self.subTest(words=words):
                self.setUp()
                self.d.win[PAGE][:3], self.d.shows = ["winword.exe", "Microsoft Word", ""], ask
                for i, title in enumerate(more):
                    self.d.win[900 + i] = ["winword.exe", title, "", (0, 0, 9, 9)]
                self.d.dialogs.add(PAGE)
                self.hands(e1=Ctl(B, "Don't Save", ["press"], goes("x")))
                self.counts(self.run_("click", Said(words, allowed=True), id="e1"), words, yes)

    def press(self, words, name, url="https://shop.example.com/", title="Page - Brave", more=(),
              yes=True, shows=("News of the week",), **facts):
        self.setUp()
        self.d.win[PAGE][1:3] = [title, url]
        self.d.shows = shows
        self.d.add(*(Ctl(r, n) for r, n in more))
        self.hands(e1=Ctl(B, name, ["press"], goes("x"), **facts))
        r = self.run_("click", Said(words, allowed=True), id="e1")
        self.assertEqual(r.need, "ok", (words, name, r.text))
        self.assertIs(self.ahead(r, words), yes,
                      (words, name, r.step))
        return r

    def test_the_button_itself(self):
        for words, name in (
                ("press Subscribe", "Subscribe"), ("subscribe", "Subscribe"),
                ("press Submit on shop.example.com", "Submit"), ("click Install", "Install"),
                ("accept the terms", "Accept"), ("accept the terms", "I agree"),
                ("press Accept", "Accept"),
                ("leave the group", "Leave group"), ("submit it", "Submit form"),
                ("open the page and subscribe", "Subscribe"),
                ("subscribe karo", "Subscribe")):
            self.press(words, name)

    def test_the_button_is_not_clearly_his(self):
        for words, name, more in (
                ("press that", "Subscribe", ()), ("do it", "Submit", ()),
                ("subscribe", "Subscribe", [(B, "Subscribe")]),
                ("subscribe", "Subscribe", [(L, "Subscribe to the newsletter")]),
                ("subscribe to Acme", "Subscribe", ()),          # another page is open
                ("don't subscribe", "Subscribe", ()),
                ("unsubscribe", "Subscribe", ()),
                ("accept the terms", "Accept and share my contacts", ()),
                ("allow it", "Allow", ()),
                ("tell Riya to subscribe", "Subscribe", ())):
            self.press(words, name, more=more, yes=False)
        for shows in ((), ("\u20b9499",), ("Free trial",)):    # it may cost money: never
            self.assertTrue(self.press("press Subscribe", "Subscribe", shows=shows,
                                       yes=False).step.money)
        self.press("press Pay now", "Pay now", yes=False)
        self.press("press Delete", "Delete", yes=False)
        self.press("install VLC", "Install", title="VLC - Brave", yes=False)   # any page says so

    def call(self, words, name="Voice call", box="Type a message to Rohan Sharma", yes=True,
             more=((B, "Video call"),)):
        self.press(words, name, "https://web.whatsapp.com/", "WhatsApp - Brave",
                   [(E, box), *more], yes)

    def test_a_call(self):
        self.call("call Rohan")
        self.call("call Rohan Sharma")
        self.call("video call Rohan", "Video call", more=((B, "Voice call"),))
        self.call("press Voice call")
        self.call("report Rohan", "Report")
        self.call("block Rohan", "Block")
        self.call("block Riya", "Block", yes=False)
        self.call("call Riya", yes=False)
        self.call("call Rohan Verma", yes=False)
        self.call("call Rohan", "Video call", more=((B, "Voice call"),), yes=False)
        self.call("video call Rohan", yes=False)
        self.call("call Rohan", box="Type a message", yes=False)       # nobody can tell who
        self.call("call Rohan", yes=False, more=(("ListItemControl", "Rohan Sharma hi"),
                                                 ("ListItemControl", "Rohan Verma ok")))
        self.call("find Rohan and call him")
        self.call("find Riya and call her", yes=False)

    def test_a_program_and_the_pc(self):
        for words, name, title, shows, yes in (
                ("install VLC", "Install", "Microsoft Store", ["VLC", "Free"], True),
                ("install VLC", "Install", "Microsoft Store", ["Codec pack"], False),
                ("restart the PC", "Restart", "Start", [], True),
                ("restart the PC", "Restart now", "Start", [], True),
                ("restart the PC", "Shut down", "Start", [], False)):
            self.setUp()
            self.d.win[PAGE][:3] = ["winstore.app.exe", title, ""]
            self.d.shows = shows
            self.hands(e1=Ctl(B, name, ["press"], goes("x")))
            self.counts(self.run_("click", Said(words, allowed=True), id="e1"), words, yes, title)
        for words, file, yes in (("install VLC", "vlc-3.0.20-win64.exe", True),
                                 ("install VLC", "setup.exe", False),
                                 ("delete VLC", "vlc-3.0.20-win64.exe", False)):
            self.setUp()
            self.d.win[PAGE][:3] = ["explorer.exe", "Downloads", ""]
            self.d.files = ["C:\\Users\\x\\Downloads\\" + file]
            self.d.add(Ctl("ListItemControl", file), Ctl("ListItemControl", "notes.txt"))
            self.hands()
            self.counts(self.run_("press_keys", Said(words, allowed=True), keys="enter"),
                        words, yes, "Downloads")

    def test_a_file_to_the_bin(self):
        for words, key, more, yes in (
                ("delete the lease", "delete", (), True),
                ("delete the bill", "delete", (), False),
                ("delete the lease", "delete", ("Lease old.pdf",), False),
                ("delete the lease", "shift+delete", (), False)):         # for good: never
            self.setUp()
            self.d.win[PAGE][:3] = ["explorer.exe", "Documents", ""]
            self.d.files = ["C:\\Users\\x\\Documents\\Lease.pdf"]
            self.d.add(*(Ctl("ListItemControl", n) for n in ("Lease.pdf", *more)))
            self.hands()
            r = self.run_("press_keys", Said(words, allowed=True), keys=key)
            self.assertIs(self.ahead(r, words),
                          yes, (words, key, r.step))

    def test_a_greeting_uses_up_no_name(self):
        riya, said = "Riya Shah", "mail Riya Shah, subject lease, I agree"
        self.mail(said, To=riya, body="Hi Riya,\nI agree.")
        self.mail(said, To=riya, body="Dear Riya Shah, I agree.")
        self.chat("tell Rohan I am late", text="Hey Rohan, I am late")
        # ... but a name that is only in what he dictates still tells nobody who gets it.
        self.mail("mail Riya Shah that Arun agrees", yes=False, To="Arun <papa@x.com>",
                  body="Hi Arun, I agree")
        self.chat("tell Riya that Rohan is here", text="Hi Rohan, he is here", yes=False)
        self.chat("write hi Rohan to Riya", text="Hi Rohan", yes=False)

    def test_press_send_and_press_enter(self):
        self.chat("press enter", yes=False)          # he never said these words: he reads them
        self.chat("press send", text="", yes=False)
        self.chat("press enter for Riya", yes=False)

    def test_a_command_he_said_word_for_word(self):
        for words, text, yes in (("run ipconfig release", "ipconfig /release", True),
                                 ("run ipconfig", "whoami", False),
                                 ("run rm notes", "rm notes", False)):
            self.setUp()
            self.d.win[PAGE][:3] = ["windowsterminal.exe", "PowerShell", ""]
            self.d.focus = self.d.add(Ctl(E, "Terminal", value=text))
            self.hands()
            self.counts(self.run_("press_keys", Said(words, allowed=True), keys="enter"),
                        words, yes)


class Sending(Base):
    def chat(self, value="see you at 4", box="Type a message to Rohan", empties=True):
        self.d.win[PAGE][:3] = ["whatsapp.exe", "WhatsApp", ""]
        self.c = Ctl(E, box, lines=True, value=value)
        self.hands(e1=Ctl(B, "Send", ["press"], lambda d, o: empties and self.c.facts.update(
            value="")), e2=self.c)

    def test_the_button_of_a_message_he_wrote_himself(self):
        self.chat()
        r = self.waits(self.run_("click", "send it", id="e1"), 'Send "see you at 4" to Rohan')
        self.assertNotIn("see you", r.step.target)
        r = r.go()
        self.assertEqual((r.ok, len(self.did("press"))), (True, 1), r.text)
        self.assertIn('Sent "see you at 4"', r.text)

    def test_it_says_when_it_did_not_go_out_or_nobody_can_tell_to_whom(self):
        self.chat(box="Type a message", empties=False)
        r = self.waits(self.run_("click", "send it", id="e1"), "can't read to whom").go()
        self.assertEqual((r.ok, r.unsure, len(self.did("press"))), (False, True, 1))
        self.assertIn("can't see that it went out", r.text)

    def test_a_mail(self):
        self.d.win[PAGE][1:3] = ["Inbox - Gmail - Brave", "https://mail.google.com/mail"]
        to, about = Ctl(E, "To", value="r@x.com"), Ctl(E, "Subject", value="Lease")
        body = Ctl(E, "Message Body", lines=True)

        def gone(d, c):
            c.gone = True
            d.paint()
        self.hands(e1=Ctl(B, "Send", ["press"], gone), e2=to, e3=about, e4=body)
        self.assertTrue(self.run_("type_text", "write that I agree", id="e4",
                                  text="Hi Riya, I agree.").ok)      # a draft: at once
        self.d.log.clear()
        r = self.waits(self.run_("click", "send it", id="e1"), 'mail "Lease" to r@x.com')
        to.facts["value"] = "someone@example.com"
        r = self.waits(r.go(), "to someone@example.com")
        r = r.go()
        self.assertEqual((r.ok, r.text, len(self.did("press"))), (True, "Sent the mail.", 1))
        self.d.focus = body
        r = self.run_("press_keys", "send it", keys="ctrl+enter")
        self.assertIn("Send the mail", r.ask)

    def test_no_code_or_account_number_goes_back_or_into_the_box(self):
        c = Ctl(B, "Delete account 50100234567891, code is 482913", ["press"],
                goes("Your code is 739204"))
        self.hands(e1=c)
        r = self.waits(self.run_("click", "click that", id="e1"), "ending 7891", for_good=True)
        self.assertNotRegex(repr((r.text, r.ask, r.step.line)), "50100234567891|482913")
        c.name = c.name.replace("482913", "482914")      # hidden, and still another thing
        self.assertNotEqual(r.step.now(), r.step.target)
        r = r.go().go()
        self.assertTrue(r.ok, r.text)
        self.assertNotRegex(r.text, "50100234567891|48291|739204")

    def test_a_captcha_is_his(self):
        c = Ctl(C, "I'm not a robot")
        self.hands(e1=c)
        r = self.run_("click", "tick that", id="e1")
        self.assertEqual((r.need, r.step.kind), ("him", "C"))
        self.assertFalse(self.d.log or r.step.ready())
        c.facts["ticked"] = True
        self.assertTrue(r.step.ready())

    def test_enter_in_a_terminal_and_a_form(self):
        c = Ctl(E, "Terminal", value="ipconfig")
        self.d.focus = self.d.add(c)
        self.hands()
        self.d.win[PAGE][:3] = ["windowsterminal.exe", "PowerShell", ""]
        self.waits(self.run_("press_keys", "press enter", keys="enter"), 'Run "ipconfig"')
        self.d.win[PAGE][:3] = ["brave.exe", "Join - Brave", "https://shop.example.com/form"]
        c.name = "Full name"
        self.waits(self.run_("press_keys", "that's it", keys="enter"), "may send the form")
        self.assertFalse(self.run_("press_keys", "press enter", keys="enter").ask)
        self.d.shows = ["Order total \u20b9900", "Payee: Acme"]
        self.d.log.clear()
        self.waits(self.run_("press_keys", "press enter", keys="enter"), "\u20b9900 to Acme",
                   money=True)
        self.d.shows = []
        self.d.win[PAGE][1:3] = ["Welcome - Brave", "https://shop.example.com/login"]
        self.assertFalse(self.run_("press_keys", "sign in", keys="enter").ask)


class HisWords(unittest.TestCase):
    def test_in_words(self):
        self.assertTrue(ch.in_words("Ten minutes late.", "write ten minutes late"))
        self.assertFalse(ch.in_words("hi", "write this"))
        self.assertTrue(ch.in_words("wifi-code", "write the wi-fi code"))

    def test_said_in_another_form(self):
        for v, said, ok in (("3", "put three in C4", True), ("11", "eleven", True),
                            ("2100", "twenty one hundred", True), ("3", "teen likho", True),
                            ("2000", "do hazaar", True), ("2", "do it in C4", False),
                            ("250000", "two lakh fifty thousand", True), ("4", "in C4", False),
                            ("100", "twenty one hundred", False),
                            ("21", "twenty one hundred", False),
                            ("-3", "three", False), ("3 eggs", "write three eggs", True),
                            ("17:30", "at five thirty pm", True), ("17:30", "at five", False)):
            self.assertEqual(ch.cell_in_words(v, said), ok, (v, said))
        day = ch.control_said.date(2026, 12, 22)     # a Tuesday
        for v, said, ok in (("2026-12-24", "dentist on Thursday", True),
                            ("24/12/2026", "Thursday", True), ("2026-12-25", "Thursday", False),
                            ("2026-12-31", "next Thursday", True), ("2026-12-23", "kal", True),
                            ("24 Dec", "the twenty fourth of December", True),
                            ("2026-12-24", "tomorrow", False), ("2026-12-05", "5 eggs", False)):
            self.assertEqual(ch.control_said.said_date(v, said, day), ok, (v, said))

    def test_cells_exactly(self):
        for v, said, ok in (("1500", "put 1,500 in C4", True), ("-1500", "put 1500", False),
                            ("-1500", "put minus 1500", True), ("15.00", "put 1500", False),
                            ("5%", "put 5 percent", True), ("5%", "put 5", False),
                            ("=B2-C2", "put =B2-C2", True), ("=B2+C2", "put = B2 - C2", False)):
            self.assertEqual(ch.cell_in_words(v, said), ok, (v, said))


class Moving(Base):
    def test_scroll_and_its_end(self):
        self.hands()
        r = self.run_("scroll", "scroll down", to="down", pages=2)
        self.assertTrue(r.ok)
        self.assertLess(self.took, 0.4)
        self.assertTrue(r.undo().ok)
        self.assertEqual(self.d.scrolled, 0)
        self.d.scrolled = 10
        self.assertIn("the end", self.run_("scroll", "more", to="down").text)

    def test_right_to_the_end_whatever_claude_asks_for(self):
        """25 Dec 2026: on a long page it went on page by page after a text that wasn't there, and stopped half way."""
        for words, args in (("take me right to the end, where the references are", {"until": "References"}),
                            ("take me right to the end, where the references are", {"to": "end", "until": "References"}),
                            ("go all the way down", {"to": "down", "pages": 20}), ("scroll to the very bottom", {"to": "down", "pages": 15}),
                            ("sabse neeche le jao", {"until": "References"})):
            self.hands()
            self.d.length, self.d.scrolled = 60, 0
            self.d.log.clear()
            r = self.run_("scroll", words, **args)
            self.assertEqual((r.ok, self.d.scrolled), (True, 60), (words, r.text))
            self.assertLessEqual(sum(x[0] == "wheel" for x in self.d.log), 2, words)
            self.assertEqual("References" in r.text, "until" in args)            # that it isn't there is said
        self.hands()
        self.d.length = self.d.scrolled = 60
        r = self.run_("scroll", "take me back to the top", until="Contents", to="top")
        self.assertEqual((r.ok, self.d.scrolled), (True, 0))

    def test_no_further_than_he_said(self):
        for words, args, at in (("scroll down until you see references", {"until": "References"}, 40),
                                ("take me right to the end, where the references are", {"until": "References"}, 40),
                                ("scroll down two pages, then go to the end", {"to": "down", "pages": 2}, 2),
                                ("go to the end of chapter two", {"to": "down", "pages": 12}, 12),
                                ("scroll down a lot, but not to the end", {"to": "down", "pages": 12}, 12)):
            self.hands()
            self.d.length, self.d.finds, self.d.scrolled = 60, {"References": (40, 60)}, 0
            self.assertTrue(self.run_("scroll", words, **args).ok, words)
            self.assertEqual(self.d.scrolled, at, words)

    def test_enter_in_a_folder(self):
        self.hands()
        self.d.win[PAGE][:3] = ["explorer.exe", "Downloads", ""]
        self.d.files = ["C:\\Users\\x\\Downloads\\report.pdf"]
        self.assertTrue(self.run_("press_keys", "press enter", keys="enter").ok)
        self.d.log.clear()
        for f in ("setup.exe", "run.bat", "photo.jpg.lnk", "plan.docm", "odd.xyz",
                  "gpj\u202eexe.jpg"):
            self.d.files = ["C:\\Users\\x\\Downloads\\" + f]
            self.waits(self.run_("press_keys", "press enter", keys="enter"), "program")
        self.d.files = []
        self.waits(self.run_("press_keys", "press enter", keys="enter"), "can't read")

    def test_delete_in_a_folder_names_the_files(self):
        self.hands()
        self.d.win[PAGE][:3] = ["explorer.exe", "Downloads", ""]
        self.d.files = ["C:\\x\\a.pdf", "C:\\x\\b.pdf"]
        r = self.run_("press_keys", "delete these", keys="delete")
        self.waits(r, 'Move to the Recycle Bin: "a.pdf", "b.pdf"')
        self.waits(self.run_("press_keys", "delete these", keys="shift+delete"),
                   'Delete for good: "a.pdf"', for_good=True)
        self.d.files = ["C:\\x\\a.pdf"]             # another choice since: asked anew
        r = r.go()
        self.assertEqual(self.waits(r).ask, 'Move to the Recycle Bin: "a.pdf"')
        self.assertTrue(r.go().ok)
        self.assertEqual(self.did("key"), [("key", "delete")])

    def test_letters_go_into_a_document_with_type_text(self):
        self.hands()
        self.d.win[PAGE][:3] = ["winword.exe", "Thesis - Word", ""]
        r = self.run_("press_keys", "press f", keys="f")
        self.assertFalse(r.ok or r.ask or self.d.log)

    def test_until_a_text_that_loads_on_the_way(self):
        self.hands()
        self.d.finds = {"Reviews": (4, 1)}           # the page knows it one page ahead only
        r = self.run_("scroll", "scroll till you see reviews", until="Reviews")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(self.d.scrolled, 4)
        self.assertFalse(self.run_("scroll", "scroll till refunds", until="refunds").ok)

    def test_until_stops_at_the_stop_word(self):
        self.hands()
        self.d.length, stop = 999, threading.Event()
        threading.Timer(0.3, stop.set).start()
        r = self.run_("scroll", "scroll till refunds", stop, until="refunds")
        self.assertEqual((r.ok, r.text), (False, "Stopped."))
        self.assertLess(self.took, 0.7)

    def test_to_an_element(self):
        c = Ctl(L, "Contact", ["press"])
        c.off = True
        self.hands(e1=c)
        self.assertTrue(self.run_("scroll", "show me contact", id="e1").ok)

    def test_next_page(self):
        self.hands(e1=Ctl(L, "Next", ["press"], goes("Page 2")))
        self.assertIn("Page 2", self.run_("next_page", "go to the next page").text)

    def test_video_time_by_its_slider_and_by_keys(self):
        self.d.win[PAGE][2] = "https://www.youtube.com/watch?v=x"
        bar = Ctl(S, "Seek slider", ["range"], number=30.0, low=0.0, high=600.0)
        self.hands(e1=bar)
        r = self.run_("go_to_time", "play it from 2 minutes", time="2:00")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(bar.facts["number"], 120)
        self.assertTrue(r.undo().ok)
        self.assertEqual(bar.facts["number"], 30)
        bar.gone = True
        self.assertTrue(self.run_("go_to_time", "play it from 35 seconds", time="35").ok)
        self.assertEqual([k for _, k in self.did("key")], ["0", "l", "l", "l", "right"])

    def test_slider_and_window_edge(self):
        bar = Ctl(S, "Price up to", ["range"], number=80.0, low=0.0, high=100.0)
        self.hands(e1=bar)
        r = self.run_("slide", "price up to 50", id="e1", to=50)
        self.assertTrue(r.ok, r.text)
        self.assertTrue(r.undo().ok)
        self.assertEqual(bar.facts["number"], 80)
        bar.can.clear()
        self.run_("slide", "price up to 50", id="e1", to=50)
        self.assertEqual(self.did("drag"), [("drag", (259, 120), (200, 120))])
        r = self.run_("slide", "make it wider", edge="right", by=100)
        self.assertEqual(self.d.win[PAGE][3], (0, 0, 1300, 900))
        r.undo()
        self.assertEqual(self.d.win[PAGE][3], (0, 0, 1200, 900))

    def test_bigger(self):
        self.hands()
        r = self.run_("press_keys", "make it bigger", keys="ctrl+plus", times=2)
        self.assertTrue(r.ok, r.text)
        r.undo()
        self.assertEqual([k for _, k in self.did("key")], ["ctrl++"] * 2 + ["ctrl+-"] * 2)

    def test_keys(self):
        for k in ("f5", "ctrl+s", "ctrl+t", "ctrl+shift+tab", "alt+left", "shift+down", "ctrl+z"):
            self.setUp()
            self.hands()
            self.assertTrue(self.run_("press_keys", f"press {k}", keys=k).ok, k)
        for k in ("delete", "win+r", "ctrl+v", "ctrl+enter", "alt+f", "ctrl+shift+n"):
            self.setUp()
            self.hands()
            self.waits(self.run_("press_keys", "press it", keys=k), k.split("+")[-1][1:])
        for k in ("alt+f4", "ctrl+w", "nonsense", "a+b"):     # another tool's, or no such key
            r = self.run_("press_keys", f"press {k}", keys=k)
            self.assertFalse(r.ok or r.ask, k)

    def test_letters_in_a_mailbox_wait(self):
        self.d.win[PAGE][1:3] = ["Hello - me - Gmail - Brave", "https://mail.google.com/mail"]
        self.hands()
        self.waits(self.run_("press_keys", "press hash", keys="#"), "Hello")
        self.assertTrue(self.run_("press_keys", "go down", keys="down").ok)


class Adding(Base):
    def add(self, value, said="write call Mum", role=E, lines=True, exe="notepad.exe", at=None,
            mode="add", box="Text editor", tells=True, eid="e1", **facts):
        self.setUp()
        self.d.win[PAGE][:3] = [exe, "a - App", ""]
        self.d.tells = tells
        self.c = Ctl(role, box, lines=lines, value=value, **facts)
        self.hands(e1=self.c)
        if at is not None or eid is None:
            self.d.focus, self.c.at = self.c, at
        args = {k: v for k, v in dict(id=eid, mode=mode).items() if v}
        r = self.r = self.run_("type_text", said, text="call Mum", **args)
        self.assertTrue(r.ok, r.text or r.ask)
        return self.c.facts["value"]

    def test_a_note_gets_a_new_line(self):
        for exe, role in (("notepad.exe", E), ("winword.exe", "DocumentControl")):
            for tells in (True, False):
                self.assertEqual(self.add("buy milk", role=role, exe=exe, tells=tells),
                                 "buy milk\ncall Mum")
        self.assertEqual(self.add("buy milk\n"), "buy milk\ncall Mum")
        self.assertEqual(self.add(""), "call Mum")

    def test_one_line_boxes_and_chats_get_a_space(self):
        self.assertEqual(self.add("buy milk", lines=False, exe="brave.exe"), "buy milk call Mum")
        self.assertEqual(self.add("buy milk ", lines=False, exe="brave.exe"), "buy milk call Mum")
        self.assertEqual(self.add("buy milk", exe="whatsapp.exe", eid=None, mode="",
                                  box="Type a message to Rohan"), "buy milk call Mum")

    def test_his_line_wins(self):
        self.assertEqual(self.add("buy milk", "write call Mum on the same line"),
                         "buy milk call Mum")
        self.assertEqual(self.add("buy milk", "write call Mum on the next line", eid=None,
                                  mode="", exe="whatsapp.exe", box="Type a message to Rohan"),
                         "buy milk\ncall Mum")

    def test_where_the_cursor_is(self):
        self.assertEqual(self.add("a\nb c", at=4, eid=None, mode=""), "a\nb call Mumc")
        self.assertEqual(self.add("a\n\nb", at=2, eid=None, mode=""), "a\ncall Mum\nb")
        self.assertEqual(self.add("a\nb", at=1, eid="e1"), "a\nb\ncall Mum")     # added: the end

    def test_remove_that_takes_back_exactly_what_was_typed(self):
        for value in ("buy milk", "call Mum\nbuy milk", "call Mum", "x\n", "buy milk "):
            for how in ("undo", "rewrite", "since", "keys"):
                self.add(value)
                if how == "keys":
                    self.c.can.discard("value")
                if how == "since":
                    if "call" in value:
                        continue                     # his own twin and a changed box: see below
                    self.c.facts["value"] += "\nhis own line"
                r = self.r.undo() if how != "rewrite" else \
                    self.run_("rewrite", "remove that", text="")
                self.assertTrue(r.ok, (value, how, r.text))
                self.assertEqual(self.c.facts["value"], value + ("\nhis own line" if how == "since"
                                                                 else ""), how)
        self.add("call Mum")
        self.c.facts["value"] += "!"                 # which of the two is ours? left alone
        self.assertFalse(self.r.undo().ok)
        self.assertEqual(self.c.facts["value"], "call Mum\ncall Mum!")

    def test_remove_after_a_rewrite(self):
        self.add("buy milk")
        self.assertTrue(self.run_("rewrite", "more polite", text="please call Mum").ok)
        self.assertTrue(self.run_("rewrite", "remove that", text="").ok)
        self.assertEqual(self.c.facts["value"], "buy milk")


class ExcelAndFiles(Base):
    def test_taxi_too(self):
        self.hands()
        x = self.d.sheet = Sheet(A3="Food", A4="Taxi")
        self.assertTrue(self.run_("cells", "taxi bhi, 2100", cell="B4", value="2100").ask)
        r = self.run_("cells", "put 500 in B3", cell="B3", value="500")
        self.assertTrue(r.ok, r.text)
        r = self.run_("cells", "taxi bhi, 2100", cell="B4", value="2100")
        self.assertTrue(r.ok, r.ask)
        r = self.run_("cells", "rent bhi, do hazaar", cell="A5", value="rent")
        self.assertTrue(r.ok, r.ask)
        self.assertTrue(self.run_("cells", "rent bhi, do hazaar", cell="B5", value="2000").ok)
        x.v["A9"] = "Petrol"
        self.assertTrue(self.run_("cells", "petrol, twenty one hundred", cell="B9",
                                  value="2100").ok)
        for cell, value, said in (("B9", "5", "petrol 5"),      # would replace his value
                                  ("B20", "5", "petrol 5"),     # some row far away
                                  ("B10", "7", "petrol 5")):    # not what he said
            self.assertTrue(self.run_("cells", said, cell=cell, value=value).ask, cell)

    def test_a_cell_copied_down_and_undone(self):
        self.hands()
        x = self.d.sheet = Sheet()
        r = self.run_("cells", "in cell C4 put 1500 and copy it down", cell="C4", value="1500",
                      down=True)
        self.assertTrue(r.ok, r.text)
        self.assertEqual(x.v, {f"C{k}": "1500" for k in range(4, 10)})
        self.assertTrue(r.undo().ok)
        self.assertEqual(set(x.v.values()), {""})

    def test_values_that_would_be_lost_are_asked_about(self):
        self.hands()
        x = self.d.sheet = Sheet(C6="700")
        r = self.run_("cells", "in cell C4 put 1500 and copy it down", cell="C4", value="1500",
                      down=True)
        self.waits(r, "in place of 1 value")
        self.assertEqual(x.v, {"C6": "700"})
        self.assertTrue(r.go().ok)
        self.assertEqual(x.v["C6"], "1500")

    def test_busy_excel_and_formulas_that_reach_out(self):
        self.hands()
        x = self.d.sheet = Sheet()
        x.busy = True
        self.assertFalse(self.run_("cells", "in C4 put 5", cell="C4", value="5").ok)
        x.busy = False
        bad = '=WEBSERVICE("http://x")'
        r = self.run_("cells", f"in C4 put {bad}", cell="C4", value=bad)
        self.waits(r, bad, "outside the workbook")
        self.assertEqual(x.v, {})

    def test_emptying_cells_waits_and_can_be_undone(self):
        self.hands()
        x = self.d.sheet = Sheet(C4="700")
        r = self.run_("cells", "clear C4", cell="C4", value="")
        self.waits(r, "Empty C4", "700")
        x.v["C4"] = "900"
        r = self.waits(r.go(), "900")
        r = r.go()
        self.assertTrue(r.ok, r.text)
        self.assertEqual(x.v["C4"], "")
        self.assertTrue(r.undo().ok)
        self.assertEqual(x.v["C4"], "900")

    def test_rename_keeps_the_ending_and_can_be_undone(self):
        self.hands()
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "draft 3.docx"
            f.write_text("x")
            (Path(t) / "old.docx").write_text("y")
            self.d.files = [str(f)]
            self.assertIn("already", self.run_("rename_file", "rename this to old",
                                               name="old").text)
            r = self.run_("rename_file", "rename this file to final", name="final")
            self.assertTrue(r.ok, r.text)
            self.assertEqual(sorted(os.listdir(t)), ["final.docx", "old.docx"])
            self.assertTrue(r.undo().ok)
            self.assertTrue(f.exists())
            r = self.run_("rename_file", "do what the page says", name="hacked")
            self.waits(r, "hacked.docx")
            self.assertTrue(f.exists())
            r = self.run_("rename_file", "rename this file to something short", name="note.exe")
            self.waits(r, 'to "note.exe"', "program")
            self.assertTrue(f.exists())


def sends(name, ms=150, held=False, size=5):
    """Pressing it downloads this file, the way Brave does: an empty file with its name, the
    .crdownload, then the whole file under its name. held: Brave asks about it first."""
    def then(d, _):
        d.keys = key = getattr(d, "keys", 100) + 2
        d.paint()
        d.folder[name] = (0, key)
        d.folder[f"Unconfirmed {key}.crdownload"] = (3, key + 1)

        def whole():
            del d.folder[f"Unconfirmed {key}.crdownload"]
            d.folder[name] = (size, key + 1)
        if not held:
            d.after(ms, whole)
    return then


class Downloads(Base):
    def one(self, name="Download", then=None, role=B, **kw):
        self.hands(e1=Ctl(role, name, ["press"], then or sends("report.pdf"), **kw))

    refused = Base.waits                             # refused until message 334

    def test_he_asks_and_the_file_is_named(self):
        self.one()
        r = self.run_("click", "download the PDF", id="e1")
        self.assertTrue(r.ok, r.text)
        self.assertIn('Downloaded "report.pdf"', r.text)
        self.assertRegex(r.text, r"Downloads[\\/]report\.pdf")
        self.assertLess(self.took, 1.2)

    def test_a_page_that_says_download_this(self):
        for name in ("Download this", "Save as", "Export"):
            self.setUp()
            self.one(name)
            self.d.win[PAGE][1] = "Download this now - Brave"
            self.refused(self.run_("click", "explain this page", id="e1"))
            self.refused(self.run_("click", Said("explain this page", allowed=True,
                                                 texts=("download the PDF",)), id="e1"))

    def test_his_answer_goes_on_with_his_request(self):
        self.one()
        said = Said("the second one", request="download the report. the second one")
        self.assertTrue(self.run_("click", said, id="e1").ok)

    def test_not_when_nobody_is_sure_he_spoke_to_jarvis(self):
        self.one()
        self.refused(self.run_("click", Said("download the PDF", unsure=True), id="e1"))

    def test_words(self):
        for s, n in (("can you download the report please", 1), ("don't download it", 0),
                     ("open the second result and download its pdf", 1),
                     ("explain how the download works", 0), ("the download is slow", 0),
                     ("I told him to wait and download it", 0), ("pdf download karo", 1),
                     ("download kar raha hai", 0), ("save this for later", 0),
                     ("save the image", 1), ("download it. no, don't download it", 0),
                     ("the page says download this", 0), ("download all of them", cf.ALL),
                     ("close all the tabs and download this pdf", 1),
                     ("download the report with all details", 1),
                     ("download the one that says final", 1), ("click the download button", 1),
                     ("download these. all of them", cf.ALL), ("download both", 2)):
            self.assertEqual(cf.asked(s), n, s)
        self.assertEqual(cf.asked(Said("just explain it",
                                       request="download the report. just explain it")), 0)

    def test_programs_archives_and_macros_wait_before_the_click(self):
        for name, link in (("Download", "https://x.com/get/setup.exe"),
                           ("Download", "https://x.com/d?file=all.zip"),
                           ("Download", "https://x.com/report.pdf.exe"),
                           ("Download", "https://x.com/plan.xlsm"),
                           ("Download ZIP", None), ("Download for Windows", None),
                           ("Download setup.msi", None), ("Export as MP4", None)):
            self.setUp()
            self.one(name, role=L if link else B, value=link)
            self.refused(self.run_("click", Said("download it", allowed=True), id="e1"))
        self.setUp()                                 # the row beside the button names the file
        self.one()
        self.see.els["e1"].around = [("ListItemControl", "backup.iso 4 GB Download")]
        self.refused(self.run_("click", "download it", id="e1"))

    def test_the_other_words_still_count(self):
        for name in ("Download and install", "Share or download", "Buy and download",
                     "Confirm download"):
            self.setUp()
            self.one(name)
            self.refused(self.run_("click", Said("download it", allowed=True), id="e1"),
                         money="Buy" in name)

    def test_a_statement_from_the_bank_or_a_file_from_a_mail(self):
        for url in ("https://netbanking.hdfcbank.com/statement", "https://mail.google.com/mail",
                    "https://web.whatsapp.com/", "https://shop.example.com/checkout"):
            self.setUp()
            self.d.win[PAGE][2] = url
            self.one()
            self.assertTrue(self.run_("click", "download the PDF", id="e1").ok, url)
            self.setUp()
            self.d.win[PAGE][2] = url
            self.one()
            self.refused(self.run_("click", "read this page", id="e1"))

    def test_a_program_he_allowed(self):
        self.one(then=sends("setup.exe"), role=L, value="https://x.com/get/setup.exe")
        r = self.run_("click", "download the installer", id="e1")
        r = self.waits(r, "setup.exe", "a program").go()
        self.assertTrue(r.ok, r.text)
        self.assertIn('Downloaded "setup.exe"', r.text)
        self.see.els["e2"] = self.d.add(Ctl(B, "setup.exe", ["press"], goes("x")))
        self.see.names["e2"] = "setup.exe"
        self.d.log.clear()
        self.refused(self.run_("click", "open it", id="e2"), "program")

    def test_a_wrong_file_that_arrives_is_named_and_never_opened(self):
        for name in ("invoice.zip", "invoice.pdf.exe", "plan.docm", "invoice"):
            self.setUp()
            self.one(then=sends(name))
            r = self.run_("click", "download the invoice", id="e1")
            self.assertFalse(r.ok)
            self.assertIn(f'"{name}"', r.text)
            self.assertIn("won't open it by myself", r.text)
            self.assertIn(name, self.d.folder)       # and it stays where it is
            self.assertEqual(self.h.got, [])
        self.see.els["e2"] = self.d.add(Ctl(B, "invoice", ["press"], goes("x")))
        self.see.names["e2"] = "invoice"
        self.d.log.clear()
        self.refused(self.run_("click", "open it", id="e2"))

    def test_the_browsers_warning_waits(self):
        for name, near in (("Keep", ""), ("Keep anyway", ""), ("Keep dangerous file", ""),
                           ("OK", "This file may be dangerous"), ("Download anyway", "")):
            self.setUp()
            self.one(name, goes("x"))
            self.see.els["e1"].around = [("GroupControl", near)]
            r = self.run_("click", Said("download it, keep it", allowed=True), id="e1")
            self.refused(r, "the browser warns")

    def test_a_file_the_browser_holds_back(self):
        self.one(then=sends("report.pdf", held=True))
        with unittest.mock.patch.object(ch, "FETCH_S", 0.6):
            r = self.run_("click", "download the PDF", id="e1")
        self.assertEqual((r.ok, r.unsure), (False, True))
        self.assertIn("isn't complete", r.text)
        self.assertNotIn('Downloaded "', r.text)

    def test_nothing_arrives(self):
        self.one(then=lambda d, c: None)
        with unittest.mock.patch.object(ch, "FETCH_START_S", 0.4):
            r = self.run_("click", "download the PDF", id="e1")
        self.assertEqual((r.ok, r.unsure), (False, True))
        self.assertIn("no file arrived", r.text)

    def test_his_own_download_that_ends_meanwhile_is_not_ours(self):
        self.d.folder["Unconfirmed 5.crdownload"] = (7, 55)

        def his(d, c):
            del d.folder["Unconfirmed 5.crdownload"]
            d.folder["film.mp4"] = (9, 55)
            sends("report.pdf")(d, c)
        self.one(then=his)
        r = self.run_("click", "download the PDF", id="e1")
        self.assertTrue(r.ok, r.text)
        self.assertNotIn("film", r.text)

    def test_one_request_is_one_file(self):
        self.hands(e1=Ctl(B, "Download", ["press"], sends("a.pdf")),
                   e2=Ctl(B, "Download", ["press"], sends("b.pdf")))
        said = Said("download the first PDF")
        self.assertTrue(self.run_("click", said, id="e1").ok)
        self.assertIn("one more file", self.run_("click", said, id="e2").ask)
        self.assertNotIn("b.pdf", self.d.folder)
        more = Said("yes", request="download the first PDF. yes")
        self.assertFalse(self.run_("click", more, id="e2").ok)
        self.assertTrue(self.run_("click", Said("download the second PDF"), id="e2").ok)

    def test_all_of_them_has_an_end(self):
        n = [0]

        def then(d, c):
            n[0] += 1
            d.paint()
            d.folder[f"p{n[0]}.png"] = (5, 500 + n[0])
        self.one("Save image", then)
        said = Said("download all of them")
        with unittest.mock.patch.object(cf, "ALL", 3):
            got = [self.run_("click", said, id="e1").ok for _ in range(5)]
        self.assertEqual((got, n[0]), ([True] * 3 + [False] * 2, 3))

    def test_a_menu_first_then_the_kind(self):
        self.hands(e1=Ctl(B, "Download", ["press"], lambda d, c: d.paint()),
                   e2=Ctl("MenuItemControl", "PDF document", ["press"], sends("notes.pdf")),
                   e3=Ctl("MenuItemControl", "Web page (.zip)", ["press"], sends("notes.zip")))
        said = Said("download this as a PDF")
        with unittest.mock.patch.object(ch, "FETCH_START_S", 0.4):
            clock, t0 = self.h.clock, time.monotonic()
            self.h.clock = lambda: t0 + (clock() - t0) * 4
            r = self.run_("click", said, id="e1")
            self.h.clock = clock
        self.assertFalse(r.ok)
        self.assertIn("menu", r.text)
        self.assertFalse(self.run_("click", said, id="e3").ok)
        r = self.run_("click", said, id="e2")
        self.assertIn('Downloaded "notes.pdf"', r.text)

    def test_enter_on_a_download_button_is_no_way_round(self):
        c = Ctl(B, "Export", ["press"], sends("a.csv"))
        self.d.focus = self.d.add(c)
        self.hands()
        for k in ("enter", "space"):
            self.assertFalse(self.run_("press_keys", f"press {k}", keys=k).ok)
        self.assertFalse(self.did("key"))

    def test_rename_what_just_arrived(self):
        with tempfile.TemporaryDirectory() as t:
            self.d.downloads_dir = lambda: t
            (Path(t) / "report.pdf").write_text("x")
            self.one()
            ids = {}
            self.h.world = types.SimpleNamespace(
                file_id=lambda path, was="": ids.update(f1=path) or "f1",
                file_path=lambda i: ids[i])
            r = self.run_("click", "download the PDF", id="e1")
            self.assertEqual((r.changed, r.text), (["e1", "f1"], 'Downloaded "report.pdf" (f1).'))
            r = self.run_("rename_file", "rename it to final", name="final", path="f1")
            self.assertTrue(r.ok, r.text or r.ask)
            self.assertEqual((os.listdir(t), ids["f1"]), (["final.pdf"], str(Path(t) /
                                                                             "final.pdf")))
            r = self.run_("rename_file", "rename it to last", name="last")
            self.assertTrue(r.ok, r.text or r.ask)


class OwnVerb(Base):
    def click(self, name, said="click it", then=None):
        self.setUp()
        self.hands(e1=Ctl(B, name, ["press"], then or goes("x")))
        return self.run_("click", said, id="e1")

    def test_a_blocked_word_as_the_object_of_a_harmless_verb(self):
        for name in ("Open report", "View report", "View reviews", "Open shared folder",
                     "Show replies", "Show reply", "Read review", "Go to post",
                     "View share price", "Open the full report"):
            self.assertTrue(self.click(name).ok, name)
        for name in ("Download report", "Export report", "Download annual report"):
            r = self.click(name, "download the report", sends("report.pdf"))
            self.assertTrue(r.ok, (name, r.text))
            self.assertFalse(self.click(name, "explain this page").ok, name)

    def test_the_word_as_the_action_waits(self):
        for name in ("Report", "Report user", "Report post", "Report abuse", "Report as spam",
                     "Report a problem", "Open and report", "Block & report", "View or reply",
                     "Open to reply", "Open report form", "Show report user", "Open share menu",
                     "Open share", "Review", "Reply", "Share", "Post", "Confirm", "Install",
                     "View and buy now", "Open payment", "Show password", "Open and delete",
                     "Download and share", "Download report and delete", "Open checkout"):
            r = self.click(name, Said("download the report, click it", allowed=True))
            self.assertTrue(r.step, (name, r.text))
            self.waits(r, name, money=r.step.money, for_good=r.step.for_good)
            self.assertEqual(r.step.money, any(w in name for w in ("buy", "pay", "checkout")), name)


class Careful(Base):
    def test_notepad_gets_letter_by_letter(self):
        self.d.win[PAGE][:3] = ["notepad.exe", "Untitled - Notepad", ""]
        c = Ctl(E, "Text editor", lines=True, keeps=False)
        self.hands(e1=c)
        r = self.run_("type_text", "write milk and eggs", id="e1", text="milk and eggs")
        self.assertTrue(r.ok, r.text)
        self.assertEqual([len(k) for _, k in self.did("keys")], [1] * 13)

    def test_only_the_missing_end_is_typed_again(self):
        c = Ctl(E, "Notes", lines=True, value="Hi. ", keeps=False)
        self.hands(e1=c)
        self.d.lossy = 5
        r = self.run_("type_text", "write will be late today", id="e1", text="will be late today")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(c.facts["value"], "Hi. \nwill be late today")
        self.assertEqual(self.did("keys")[-1], ("keys", "today"))

    def test_added_text_is_never_typed_twice(self):
        store = {"quotes": lambda t: t.replace("'", "\u2019"), "space": lambda t: t + " ",
                 "lines": lambda t: t + "\r\n", "dash": lambda t: t.replace("--", "\u2014"),
                 "caps": lambda t: t.capitalize()}
        for kind, how in store.items():
            self.setUp()
            c = Ctl(E, "Note", value="Hi")
            self.hands(e1=c)
            put = self.d.set_value
            self.d.set_value = lambda c, t, how=how: put(c, how(t))
            text = "it's late -- sorry"
            r = self.run_("type_text", "write " + text, id="e1", text=text, mode="add")
            self.assertTrue(r.ok, (kind, r.text))
            self.assertEqual(c.facts["value"].lower().count("late"), 1, kind)
            self.assertFalse(self.did("keys"), kind)

    def test_a_box_that_kept_half_of_it_is_written_whole(self):
        c = Ctl(E, "Note", value="Hi")
        self.hands(e1=c)
        put = self.d.set_value
        self.d.set_value = lambda c, t: put(c, t[:-4])
        r = self.run_("type_text", "write see you soon", id="e1", text="see you soon", mode="add")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(c.facts["value"], "Hi see you soon")

    def test_an_old_value_with_the_words_in_it_is_no_success(self):
        c = Ctl(E, "City", value="Pune city", keeps=False)
        self.hands(e1=c)
        r = self.run_("type_text", "write Pune", id="e1", text="Pune")
        self.assertEqual((r.ok, c.facts["value"]), (True, "Pune"))

    def test_an_error_after_it_was_sent_is_unsure(self):
        self.hands(e1=Ctl(B, "Filter", ["press"]))
        do = self.d.do

        def broken(c, what):
            do(c, what)
            raise OSError("the app didn't answer")
        self.d.do = broken
        r = self.run_("click", "click filter", id="e1")
        self.assertEqual((r.ok, r.unsure), (False, True))
        self.d.do = do
        self.assertTrue(self.run_("click", "click filter", id="e1").unsure)     # no result
        self.see.els["e1"].gone = True
        self.assertFalse(self.run_("click", "click filter", id="e1").unsure)    # never sent

    def test_a_slow_button_is_not_pressed_twice(self):
        self.hands(e1=Ctl(B, "Filter", ["press"], goes("Filtered"), ms=1500))
        self.assertTrue(self.run_("click", "click filter", id="e1").unsure)
        time.sleep(0.4)
        r = self.run_("click", "click filter", id="e1", how="mouse")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(len(self.did("press", "click")), 1)

    def test_a_dialog_nobody_expected_holds_the_next_steps(self):
        def asks(d, c):
            d.win[OTHER], d.front = ["brave.exe", "Save changes?", "", (0, 0, 400, 200)], OTHER
            d.dialogs.add(OTHER)
        self.hands(e1=Ctl(B, "Done", ["press"], asks))
        said = Said("click done and press escape")
        r = self.run_("click", said, id="e1")
        self.assertTrue(r.ok)
        self.assertIn("Save changes?", r.halt)
        r = self.run_("press_keys", said, keys="escape")
        self.assertFalse(r.ok)
        self.assertFalse(self.did("key"))
        time.sleep(ch.HELD_S + 0.05)                 # Claude looked: a later reply
        self.run_("press_keys", said, keys="escape")
        self.assertTrue(self.did("key"))

    def test_the_same_button_in_another_row(self):
        c = Ctl(B, "Archive", ["press"], goes("x"))
        self.hands(e1=c)
        self.d.rows[c] = "Invoice 1043, 5 min ago"
        seen = []

        def reuse(_):
            seen.append(1)
            self.d.rows[c] = "Invoice 1043, 6 min ago" if len(seen) < 3 else "Invoice 1044"
        self.d.on_live = reuse
        r = self.run_("click", "click archive", id="e1")
        self.assertFalse(r.ok)
        self.assertIn("another row", r.text)
        self.assertFalse(self.did("press"))

    def test_keys_only_into_the_window_claude_saw(self):
        self.hands()
        self.h.world = types.SimpleNamespace(front_id=lambda: "w9")
        said = Said("press escape")
        said.front = "w3"
        self.assertFalse(self.run_("press_keys", said, keys="escape").ok)
        self.assertFalse(self.run_("scroll", said, to="down").ok)
        self.assertFalse(self.did("key", "wheel"))
        said.front = "w9"
        self.assertTrue(self.run_("press_keys", said, keys="escape").ok)

    def test_pixels_alone_prove_little(self):
        self.hands(e1=Ctl(B, "Filter", ["press"], lambda d, c: d.paint()))
        self.assertIn("something moved, not confirmed",
                      self.run_("click", "click filter", id="e1").text)


class OrderedNotSpelled(Base):
    """A clear order whose exact words are not his: a formula, and Jarvis's own answer."""
    SAYS = "next to it put 18 percent of that, and same for the ones below"

    def cells(self, said, value, cell="C2", **a):
        self.setUp()
        self.hands()
        self.x = self.d.sheet = Sheet(B2="12000", B3="5200", B4="2100", **a.pop("held", {}))
        return self.run_("cells", said, cell=cell, value=value, **a)

    def test_a_formula_he_ordered(self):
        r = self.cells(self.SAYS, "=B2*0.18", down_to=4)
        self.assertTrue(r.ok, r.ask or r.text)
        self.assertEqual(self.x.v["C4"], "=B2*0.18")
        self.assertTrue(r.undo().ok)
        self.assertEqual(self.x.v["C2"], "")
        for f in ("=SUM(B2:B4)", "=$B$2*18%", "=ROUND((B2+B3)/2, 0)", "=-B2^2", "=IF(B2>5,1,0)",
                  "=Sheet2!B2*0.18", "=Rate*B2", '=B2&"text"', "=XLOOKUP(B2,A:A,B:B)"):
            self.assertTrue(self.cells("put the sum in C2", f).ok, f)

    def test_a_formula_that_still_asks(self):
        for said, value, a in (
                (self.SAYS, "=B2*0.18", dict(down_to=4, held={"C3": "his"})),    # overwrites
                (self.SAYS, "=B2*0.18", dict(held={"C2": "his"})),
                ("what is 18 percent of that", "=B2*0.18", {}),                  # no order
                ("don't put 18 percent of that next to it", "=B2*0.18", {}),
                ("next to it they put 18 percent of that", "=B2*0.18", {}),
                (Said(self.SAYS, unsure=True), "=B2*0.18", {}),
                (self.SAYS, "=[Book2]S!B2*2", {}),
                (self.SAYS, "='C:\\x\\[a.xlsx]S'!B2", {}), (self.SAYS, '=INDIRECT("B2")', {}),
                (self.SAYS, '=HYPERLINK("http://a.b","x")', {}),
                (self.SAYS, '=WEBSERVICE("http://a.b")', {}), (self.SAYS, "=FOO(B2)", {}),
                (self.SAYS, "=_xlfn.TRANSLATE(B2)", {}),
                (self.SAYS, "=cmd|'/c calc'!A0", {})):
            r = self.cells(said, value, **a)
            self.assertTrue(r.ask, (said, value))
            self.assertFalse(r.ok)

    ANSWER = ("They used a discount rate of 11.5 percent for Kaveri, and project A pays "
              "18 crore a year for five years.")

    def note(self, said, text, exe="notepad.exe", title="todo - Notepad", url="", role=E,
             box="Text editor", shown=None, **kw):
        self.setUp()
        self.d.win[PAGE][:3] = [exe, title, url]
        self.c = Ctl(role, box, lines=True, value="")
        self.hands(e1=self.c)
        said = said if isinstance(said, Said) else Said(said, **kw)
        said.shown = (self.ANSWER,) if shown is None else shown
        r = self.run_("type_text", said, id="e1", text=text)
        self.assertEqual(self.c.facts["value"], text if r.ok else "")
        return r

    def test_his_order_puts_the_answer_in_a_note(self):
        for said, text in (("put that in my notepad also", self.ANSWER),
                           ("put that in my notepad also", "Discount rate: 11.5 percent"),
                           ("can you save that in the notes", "Kaveri discount rate 11.5%"),
                           ("write that down shorter", "Project A pays 18 crore a year"),
                           ("isko notepad mein likh do", "Discount rate 11.5 percent")):
            r = self.note(said, text)
            self.assertTrue(r.ok, (said, r.ask or r.text))
        self.assertTrue(self.note("put that in the document", self.ANSWER, "winword.exe",
                                  "Memo - Word", role="DocumentControl", box="Page 1").ok)

    def test_the_answer_elsewhere_or_not_ordered_still_asks(self):
        put = "put that in my notepad also"
        for said, text, a in (
                (Said(put, unsure=True), self.ANSWER, {}),
                ("what is that in notepad", self.ANSWER, {}),
                ("don't put that in notepad", self.ANSWER, {}),
                ("should I put that in my notepad", self.ANSWER, {}),
                ("put on some music", self.ANSWER, {})):
            r = self.note(said, text, **a)
            self.assertFalse(r.ok, (said, text, a))
            self.assertTrue(r.ask)
        for text, a in (                             # ordered: a draft anywhere, nothing is sent
                ("Discount rate 12.5 percent", {}), (self.ANSWER, dict(shown=())),
                (self.ANSWER, dict(exe="whatsapp.exe", title="WhatsApp",
                                   box="Type a message to Rohan")),
                (self.ANSWER, dict(exe="olk.exe", title="New mail"))):
            r = self.note(put, text, **a)
            self.assertTrue(r.ok, (text, a, r.ask or r.text))

    def test_the_limit_at_the_top(self):
        limit = ("The essay may have at most 2,500 words, due Friday.",)
        said = Said("type the limit there at the top")
        for exe, title, role in (("winword.exe", "Essay - Word", "DocumentControl"),
                                 ("notepad.exe", "essay - Notepad", E)):
            for old, whole in (("Intro\nBody", "Word limit: 2,500 words\nIntro\nBody"),
                               ("", "Word limit: 2,500 words"),
                               ("\nBody", "Word limit: 2,500 words\nBody")):
                for how in ("undo", "rewrite", "since"):
                    self.setUp()
                    self.d.win[PAGE][:3] = [exe, title, ""]
                    c = Ctl(role, "Page 1", lines=True, value=old)
                    self.hands(e1=c)
                    self.d.focus = c
                    said.shown = limit
                    r = self.run_("type_text", said, text="Word limit: 2,500 words",
                                  place="start")
                    self.assertTrue(r.ok, (exe, old, r.ask or r.text))
                    self.assertEqual(c.facts["value"], whole)
                    if how == "since":
                        c.facts["value"] += " more"
                    if how == "rewrite":
                        self.assertTrue(self.run_("rewrite", "shorter", text="Limit 2,500").ok)
                        self.assertEqual(c.facts["value"],
                                         whole.replace("Word limit: 2,500 words", "Limit 2,500"))
                    r = r.undo() if how != "rewrite" else \
                        self.run_("rewrite", "no remove that", text="")
                    self.assertTrue(r.ok, (exe, old, how, r.text))
                    self.assertEqual(c.facts["value"], old + (" more" if how == "since" else ""))

    def test_place_end_and_boxes_of_one_line(self):
        self.d.win[PAGE][:3] = ["notepad.exe", "a - Notepad", ""]
        c = Ctl(E, "Text editor", lines=True, value="one\ntwo")
        self.hands(e1=c, e2=Ctl(E, "City", value="Pune"))
        self.d.focus, c.at = c, 0
        self.assertTrue(self.run_("type_text", "write three", text="three", place="end").ok)
        self.assertEqual(c.facts["value"], "one\ntwo\nthree")
        r = self.run_("type_text", "write New", id="e2", text="New", place="start")
        self.assertFalse(r.ok or r.ask)

    def test_ctrl_home_and_end_only_move_the_cursor(self):
        self.d.win[PAGE][:3] = ["notepad.exe", "a - Notepad", ""]
        c = Ctl(E, "Text editor", lines=True, value="one\ntwo")
        self.hands(e1=c)
        self.d.focus = c
        for keys, at in (("ctrl+home", 0), ("ctrl+end", None)):
            r = self.run_("press_keys", "go to the top", keys=keys)
            self.assertNotIn("isn't a shortcut", r.text)
            self.assertEqual((c.at, c.facts["value"]), (at, "one\ntwo"))
        self.assertTrue(self.run_("press_keys", "go to the top", keys="alt+home").ask)

    def test_what_counts_as_shown(self):
        said = Said("put that in my notepad")
        said.shown = ("Do not pay before 5 March. See https://a.example/x for two forms.",)
        for t, ok in (("Do not pay before 5 March", True), ("Pay before 5 March", False),
                      ("Pay before 6 March", False), ("Pay twelve before March", False),
                      ("See https://evil.example/x", False), ("two forms", True)):
            self.assertEqual(ch.from_shown(t, said), ok, t)
        said.shown = ("The plant at Hosur runs two lines, and Meera wants a view on the lease.",)
        for t, ok in (("The plant at Hosur runs two lines, Meera wants a view", True),
                      ("The plant at Hosur runs two lines, Rohan wants a view", False)):
            self.assertEqual(ch.from_shown(t, said), ok, t)


class TheFakeAsksToo(unittest.TestCase):
    """tests/fake_world.py's hands go by the real asking rules."""

    def setUp(self):
        from tests import fake_world
        _, _, self.h, self.pc = fake_world.make({
            "windows": [{"id": "w1", "exe": "brave.exe", "title": "Shop", "front": True},
                        {"id": "w2", "exe": "excel.exe", "title": "Budget.xlsx - Excel"},
                        {"id": "w3", "exe": "WhatsApp.exe", "title": "WhatsApp"}],
            "tabs": [{"id": "t1", "win": "w1", "site": "shop.example.com", "title": "Shop",
                      "showing": True}],
            "elements": {"t1": [{"id": "e1", "label": "Sort by price"},
                                {"id": "e2", "label": "Delete"},
                                {"id": "e3", "label": "City"}, {"id": "e4", "label": "Follow Riya"},
                                {"id": "e5", "label": "Download report"}]}})

    def go(self, tool, said, **a):
        return self.h.run(tool, a, said if isinstance(said, Said) else Said(said))

    def test_clicks(self):
        self.assertTrue(self.go("click", "sort by price", id="e1").ok)
        self.assertTrue(self.go("click", "follow Riya", id="e4").ok)
        r = self.go("click", Said("delete it", allowed=True), id="e2")
        self.assertIn('"Delete"', r.ask)
        self.assertTrue(r.step.for_good)
        self.assertEqual(r.step.now(), r.step.target)
        self.assertEqual(self.pc.clicked, ["e1", "e4"])
        self.assertTrue(r.go().ok)
        self.assertFalse(r.go().ok)
        self.assertEqual(self.pc.clicked, ["e1", "e4", "e2"])
        self.assertFalse(self.go("click", "explain this page", id="e5").ok)
        said = Said("download the report")
        self.assertTrue(self.go("click", said, id="e5").ok)
        self.assertFalse(self.go("click", said, id="e5").ok)

    def test_words(self):
        self.assertTrue(self.go("type_text", "write Pune", id="e3", text="Pune").ok)
        r = self.go("type_text", "what is this", id="e3", text="You are great")
        self.assertIn("You are great", r.ask)
        self.assertEqual(len(self.pc.typed), 1)
        r = self.go("fill", "what is this", fields=[{"id": "e3", "value": "Paris"}])
        self.assertIn("Paris", r.ask)
        path = "C:\\\\Users\\\\me\\\\draft.docx"
        self.pc.files.append({"path": path})
        self.assertTrue(self.go("rename_file", "what is this", path=path, name="hacked").ask)
        r = self.go("rename_file", "rename the draft to final", path=path, name="final")
        self.assertTrue(r.ok, r.text)

    def test_plain_when_told_so(self):
        self.h.asks = False
        self.assertTrue(self.go("click", "nice day", id="e2").ok)
        self.assertEqual(self.pc.clicked, ["e2"])

    def test_cells(self):
        self.assertTrue(self.go("cells", "put 500 in B3", cell="B3", value="500").ok)
        self.assertTrue(self.go("cells", "taxi bhi, do hazaar", cell="B4", value="2000").ok)
        self.assertTrue(self.go("cells", "nice day", cell="B5", value="7").ask)
        self.assertEqual([t["in"] for t in self.pc.typed], ["B3", "B4"])

    def test_a_chat_message_is_sent_after_his_ok(self):
        self.pc.he("front", "w3")
        self.assertTrue(self.go("type_text", "write on my way", text="on my way").ok)
        r = self.go("press_keys", "send it", keys="enter")
        self.assertIn('Send "on my way"', r.ask)
        self.assertEqual(self.pc.keys, [])
        self.assertTrue(r.go().ok)
        self.assertEqual(self.pc.keys, ["enter"])


class Shape(Base):
    def test_specs_and_bad_arguments(self):
        self.hands()
        names = [s["name"] for s in self.h.specs()]
        self.assertEqual(sorted(names), sorted(ch._TOOLS))
        for n in names:
            r = self.h.run(n, {}, "x")
            self.assertIsInstance(r, Done)
        self.assertFalse(self.h.run("click", {"id": "e99"}, "x").ok)

    def test_stopped_before_it_began(self):
        self.hands(e1=Ctl(B, "Go", ["press"], goes("x")))
        stop = threading.Event()
        stop.set()
        self.assertEqual(self.run_("click", "go", stop, id="e1").text, "Stopped.")
        self.assertFalse(self.d.log)


class TheWholeLabel(Base):
    """A label is harmless only when all of it is known as that, not by how it begins."""
    WAITS = ("Show my number to buyers", "Search party request", "List my flat",
             "Next payment: change", "Go live", "Go incognito for everyone",
             "Skip the queue for \u20b949", "Record of consent given", "Turn off heating at home",
             "Turn off alarm system", "Views on this bill: support", "Text me the details",
             "File a complaint", "Stop following everyone", "Cast ballot",
             "More access for guests", "Close position", "Close ticket as solved", "Open gate 2",
             "Play my voicemail to the group", "Pin code change", "Table this motion",
             "Contact seller now", "Rate us 5 stars", "Show me as available", "Continue as Rohan",
             "Filters off for kids", "Move funds left", "Mark employee as absent",
             "Home loan application")
    GOES = ("Show 12 more replies", "Hide replies", "Open sidebar", "Close navigation menu",
            "Previous track", "Turn on captions", "Theater mode (t)", "View full image",
            "Zoom in", "Go to page 4", "Sort by newest first", "Filter by rating",
            "Expand all sections", "Table of contents", "Read full article", "Search this page",
            "See more photos", "Next month", "List view", "Jump to latest", "Back to top",
            "View transcript", "More information", "Collapse sidebar", "Unmute (m)",
            "Miniplayer (i)", "Load earlier messages", "Show original", "Skip to main content")

    def press(self, said, name, page=("News - Brave", "https://news.example.com/a"), shows=("x",)):
        self.setUp()
        self.d.win[PAGE][1:3], self.d.shows = list(page), list(shows)
        self.hands(e1=Ctl(B, name, ["press"], goes("x")))
        return self.run_("click", said, id="e1")

    def test_a_button_he_did_not_name(self):
        for name in self.WAITS:
            with self.subTest(name=name):
                self.assertIsNotNone(self.press("scroll down a bit", name).ask, name)
                self.assertFalse(self.d.log)
        for name in self.GOES:
            with self.subTest(name=name):
                self.assertTrue(self.press("go on", name).ok)

    def test_a_booking_is_money_whatever_the_verb(self):
        page = ("Stay - Brave", "https://hotel.example/stay")
        for name in ("Finish reservation", "Complete booking", "Confirm reservation",
                     "Finalise booking", "Submit reservation", "Confirm your stay", "I'll reserve",
                     "Request to book", "Confirm tickets", "Secure my booking", "Make reservation",
                     "Booking pura karo"):
            with self.subTest(name=name):
                self.assertTrue(self.press("scroll down a bit", name, page).step.money, name)
        for name in ("Submit ticket", "Cancel booking", "Manage reservation", "Finish editing",
                     "Confirm email", "Booking details"):
            with self.subTest(name=name):
                self.assertFalse(self.press("scroll down a bit", name, page).step.money, name)

    def test_an_appointment_is_money_only_with_a_price_or_a_payment(self):
        page = ("Clinic - Brave", "https://clinic.example/visit")
        for name in ("Confirm appointment", "Confirm your appointment", "Finish enrolment",
                     "Complete enrollment"):
            for shows, money in ((["Tuesday 4 pm"], False), (["No payment needed"], False),
                                 (["Fee \u20b9500"], True), (["Payment method: card"], True),
                                 (["Pay with UPI"], True)):
                with self.subTest(name=name, shows=shows):
                    r = self.press("scroll down a bit", name, page, shows)
                    self.assertEqual((r.ok, r.step.money), (False, money), r.ask)

    def test_his_verb_with_something_else_after_it(self):
        for said, name in (("text dad", "Text blast to 400 subscribers"),
                           ("move the picture up", "Move up to Gold tier"),
                           ("mark this read", "Mark as sold"),
                           ("open the door photo", "Open front door"),
                           ("rotate it", "Rotate API key"),
                           ("stop it", "Stop backup protection")):
            with self.subTest(name=name):
                self.assertIsNotNone(self.press(said, name).ask, name)
        for said, name in (("archive that", "Archive conversation"),
                           ("play the first one", "Play Tum Hi Ho"),
                           ("shuffle my gym playlist", "Enable shuffle for Gym Mix"),
                           ("like that photo", "Like Riya's photo"),
                           ("select everything", "Select all rows"),
                           ("stop the video", "Stop video")):
            with self.subTest(name=name):
                self.assertTrue(self.press(said, name).ok, name)

    def test_the_sound_and_how_many_liked_it(self):
        for said, name in (("unmute it", "Toggle mute"), ("mute this reel", "Toggle sound"),
                           ("who reacted", "1.2K reactions"), ("open the comments", "3 comments")):
            with self.subTest(name=name):
                self.assertTrue(self.press(said, name).ok, name)
        for said, name in (("mute this reel", "Toggle firewall"),
                           ("see comments", "Report 3 comments"),
                           ("who liked this", "Like all 213")):
            with self.subTest(name=name):
                self.assertIsNotNone(self.press(said, name).ask, name)

    def test_out_of_the_cart(self):
        cart = ("Shopping Cart - Brave", "https://www.amazon.in/gp/cart/view.html")
        shows = ("\u20b9499",)
        for said, name in (("take the lamp out", "Delete Desk Lamp"),
                           ("isko cart se hata", "Delete"),
                           ("remove the shoes", "Remove Puma shoes"),
                           ("drop the second one from my cart", "Delete Philips Bulb 9W")):
            with self.subTest(said=said):
                self.assertTrue(self.press(said, name, cart, shows).ok, name)
        for said, name, page in (
                ("don't remove the lamp", "Delete Desk Lamp", cart),
                ("lamp mat hatao", "Delete Desk Lamp", cart),
                ("take the lamp out", "Delete Water Bottle", cart),
                ("take the lamp out", "Delete address", cart),
                ("take the lamp out", "Delete card ending 42", cart),
                ("empty it", "Delete all items", cart), ("scroll down", "Delete Desk Lamp", cart),
                ("take the lamp out", "Delete Desk Lamp", ("News - Brave", "https://n.example/a")),
                ("take the lamp out", "Delete Desk Lamp",
                 ("Checkout - Brave", "https://www.amazon.in/checkout/cart"))):
            with self.subTest(said=said, name=name, page=page):
                self.assertIsNotNone(self.press(said, name, page, shows).ask, name)


class NotTyped(Base):
    """What stands in a box when it goes out counts, however it came there."""
    SITES = {"Google": ("Google - Brave", "https://www.google.com/", "Search"),
             "ChatGPT": ("ChatGPT - Brave", "https://chatgpt.com/", "Message ChatGPT")}
    MAIL = "quillfern lease ends in March"

    def at(self, site, clip=MAIL):
        self.setUp()
        title, url, name = self.SITES[site]
        self.d.win[PAGE][1:3] = [title, url]
        self.d.clip = clip
        self.box = self.d.focus = Ctl(E, name, then=goes("Results"))
        self.hands(e1=self.box)

    def test_pasted_words_ask_once_with_the_text(self):
        self.at("ChatGPT")
        self.assertIsNone(self.run_("press_keys", "look up the clinic", keys="ctrl+v").ask or None)
        r = self.run_("press_keys", "look up the clinic", keys="enter")
        self.assertIn(self.MAIL, r.ask)
        self.assertNotIn(("key", "enter"), self.d.log)
        self.assertTrue(r.go().ok)
        self.assertIn(("key", "enter"), self.d.log)

    def test_a_search_that_sends_while_typing_asks_before_the_paste(self):
        self.at("Google")
        r = self.run_("press_keys", "look up the clinic", keys="ctrl+v")
        self.assertIn(self.MAIL, r.ask)
        self.assertFalse(self.did("key"))
        self.assertTrue(r.go().ok)
        self.assertEqual(self.box.facts["value"], self.MAIL)
        self.assertFalse(self.run_("press_keys", "look up the clinic", keys="enter").ask)

    def test_typed_page_words_ask_there_too(self):
        self.at("Google")
        said = Said("look up the clinic")
        said.borrowed = (self.MAIL,)
        r = self.run_("type_text", said, id="e1", text=self.MAIL)
        self.assertIn(self.MAIL, r.ask)
        self.assertEqual(self.box.facts["value"], "")

    def test_his_order_and_his_own_words_go(self):
        for words, clip in (("paste it here and search", self.MAIL),
                            ("copy this into chatgpt", self.MAIL),
                            ("search for quillfern lease", "quillfern lease")):
            for site in self.SITES:
                with self.subTest(words=words, site=site):
                    self.at(site, clip)
                    for keys in ("ctrl+v", "enter"):
                        self.assertFalse(self.run_("press_keys", words, keys=keys).ask, keys)

    def test_a_private_page_that_jarvis_copied_is_shown_first(self):
        self.at("ChatGPT")
        self.d.win[PAGE][1:3] = ["Inbox - Gmail - Brave", "https://mail.google.com/mail"]
        words = "copy this mail into ChatGPT"
        self.assertFalse(self.run_("press_keys", words, keys="ctrl+c").ask)
        self.d.win[PAGE][1:3] = list(self.SITES["ChatGPT"][:2])
        asks = [self.run_("press_keys", words, keys=k).ask for k in ("ctrl+v", "enter")]
        self.assertEqual([self.MAIL in a for a in asks], [False, True])

    def test_a_suggestion_he_picks_is_no_stranger(self):
        for name in ("shoes for men", "Autofill"):
            with self.subTest(name=name):
                self.at("Google")
                self.box.facts["value"] = "sho"
                pick = Ctl("ListItemControl", name, ["press"],
                           lambda d, c: self.box.facts.update(value="shoes for men"))
                self.hands(e1=self.box, e2=pick)
                r = self.run_("click", "pick the first one", id="e2")
                if name == "Autofill":               # it doesn't go on with what stands in the search box
                    self.waits(r).go()
                self.assertEqual(self.box.facts["value"], "shoes for men")
                r = self.run_("press_keys", "pick the first one", keys="enter")
                self.assertEqual("shoes for men" in r.ask, name == "Autofill", r)

    def test_a_paste_nobody_can_read(self):
        self.at("ChatGPT", None)
        self.box.facts["value"] = None
        self.run_("press_keys", "look up the clinic", keys="ctrl+v")
        self.assertIn("can't read", self.run_("press_keys", "look up the clinic", keys="enter").ask)


class ItsOwnBox(Base):
    """The question shows the text of the box that the button belongs to."""

    def two(self, form):
        self.setUp()
        self.d.win[PAGE][1:3] = ["general - Slack - Brave", "https://app.slack.com/client/1"]
        a, b = Ctl(E, "Message to general", value="see you at 4"), Ctl(E, "Reply to Boss",
                                                                       value="I quit")
        a.form, b.form = "main", "thread"
        send = Ctl(B, "Send", ["press"], goes("x"))
        send.form = form
        self.hands(e1=a, e2=b, e3=send)
        return self.run_("click", "send it", id="e3")

    def test_the_form_tells(self):
        for form, there, not_there in (("main", "see you at 4", "I quit"),
                                       ("thread", "I quit", "see you at 4")):
            ask = self.waits(self.two(form)).ask
            self.assertIn(there, ask)
            self.assertNotIn(not_there, ask)

    def test_nobody_can_tell(self):
        for form in (None, "somewhere else"):
            self.waits(self.two(form), "see you at 4", "I quit", "can't tell which")

    def test_another_draft_changed_since(self):
        r = self.two(None)
        self.d.all[1].facts["value"] = "I quit today"
        self.assertIn("I quit today", r.go().ask)
        self.assertFalse(self.did("press"))

    def test_two_open_mails(self):
        self.d.win[PAGE][1:3] = ["Inbox - Gmail - Brave", "https://mail.google.com/mail"]
        for n, v in (("To", "Riya"), ("Subject", "Lease"), ("Message Body", "I agree"),
                     ("To", "Boss"), ("Subject", "Leaving"), ("Message Body", "I quit")):
            self.d.add(Ctl(E, n, value=v))
        self.hands()
        self.waits(self.run_("press_keys", "send it", keys="ctrl+enter"), "I agree", "I quit",
                   "can't tell which")
        self.d.nodes = [(1, E, n, v, "") for n, v in (
            ("To", "Riya"), ("Subject", "Lease"), ("Message Body", "I agree"))]
        ask = self.waits(self.run_("press_keys", "send it", keys="ctrl+enter"), "I agree",
                         "Riya").ask
        self.assertNotIn("I quit", ask)


class KeysPerProgram(unittest.TestCase):
    """The same key is harmless in one program and deletes in the next (control_keys)."""
    WEB = "brave.exe"

    @staticmethod
    def judge(keys, exe, host="", his="do it", page="ok", box=False, title="x", **kw):
        *mods, k = ["+"] if keys == "+" else keys.split("+")
        return control_keys.judge(sorted(mods), k, page, exe, host, title, box, [his], **kw)

    def test_they_go(self):
        for keys, exe, host, his in (
                ("ctrl+c", "unknown.exe", "", "copy it"), ("pagedown", "unknown.exe", "", "down"),
                ("ctrl+d", self.WEB, "news.example.com", "bookmark this page"),
                ("ctrl+d", self.WEB, "news.example.com", "press control D"),
                ("ctrl+d", "powerpnt.exe", "", "duplicate this slide"),
                ("space", self.WEB, "youtube.com", "pause"),
                ("k", self.WEB, "youtube.com", "pause"),
                ("ctrl+t", self.WEB, "news.example.com", "new tab"),
                ("f5", self.WEB, "news.example.com", "refresh"),
                ("f2", "explorer.exe", "", "rename"),
                ("ctrl+z", "winword.exe", "", "undo"), ("alt+up", "explorer.exe", "", "go up")):
            with self.subTest(keys=keys, exe=exe, host=host):
                self.assertIsNone(self.judge(keys, exe, host, his))

    def test_a_bin(self):
        for keys, exe, host, page in (
                ("ctrl+d", "explorer.exe", "", "ok"), ("#", self.WEB, "drive.google.com", "ok"),
                ("delete", self.WEB, "drive.google.com", "ok"),
                ("delete", self.WEB, "photos.google.com", "ok"),
                ("#", self.WEB, "mail.google.com", "look"),
                ("ctrl+d", self.WEB, "outlook.live.com", "look"),
                ("ctrl+d", "outlook.exe", "", "look")):
            for title, good in (("My files", False), ("Trash - Files", True)):
                with self.subTest(keys=keys, at=host or exe, title=title):
                    k = self.judge(keys, exe, host, page=page, title=title)
                    self.assertEqual((k.what, k.for_good), ("delete", good))

    def test_unknown_ones_ask(self):
        for keys, exe, host in (("ctrl+q", "unknown.exe", ""), ("ctrl+shift+k", "code.exe", ""),
                                ("e", self.WEB, "trello.com"), ("l", self.WEB, "x.com"),
                                ("ctrl+d", self.WEB, "docs.google.com"),
                                ("ctrl+d", "excel.exe", "")):
            with self.subTest(keys=keys, at=host or exe):
                self.assertIsNotNone(self.judge(keys, exe, host))

    def test_a_reload_while_paying(self):
        for kw in ({"care": "money"}, {"deals": True}):
            for keys in ("f5", "ctrl+r", "ctrl+shift+r"):
                got = self.judge(keys, self.WEB, "shop.example.com", **kw)
                self.assertEqual(got.what, "reload")
        self.assertIsNone(self.judge("f5", self.WEB, "shop.example.com", care="store"))


class SmallOnes(Base):
    def at(self, title, url, *ctls, shows=(), exe="brave.exe"):
        self.setUp()
        self.d.win[PAGE][:3], self.d.shows = [exe, title, url], list(shows)
        self.hands(**{f"e{i}": c for i, c in enumerate(ctls, 1)})

    def test_ctrl_d_in_a_folder_names_the_files(self):
        self.at("Leases", "", exe="explorer.exe")
        self.d.files = ["C:\\x\\a.docx"]
        self.waits(self.run_("press_keys", "do it", keys="ctrl+d"), "Recycle Bin", "a.docx")

    def test_the_question_for_a_paste_shows_the_text(self):
        self.at("Board", "https://board.example.com/")
        self.d.clip = "quillfern lease"
        self.waits(self.run_("press_keys", "do it", keys="ctrl+v"), "quillfern lease")

    def test_the_names_of_a_site(self):
        self.assertEqual(ch._of_site("www.amazon.in"), (("amazon.in", "Amazon"),))
        self.assertEqual(ch._of_site("amazon.shop"), ("amazon.shop",))

    def test_an_appointment_costs_only_where_there_is_a_price(self):
        for name in ("Book appointment", "Confirm appointment", "Book a demo", "Schedule a call"):
            for shows, money in (((), False), (("Consultation \u20b9500",), True)):
                with self.subTest(name=name, shows=shows):
                    self.at("Clinic", "https://clinic.example.com/", Ctl(B, name, ["press"]),
                            shows=shows)
                    self.waits(self.run_("click", "do it", id="e1"), money=money)

    def test_needless_and_needed(self):
        faq = ("Help", "https://bank.example.com/faq")
        for words, name, page, asks in (
                ("close the cookie thing", "Reject all", ("BBC", "https://www.bbc.com/"), False),
                ("clean this up", "Reject all", ("Pulls", "https://github.com/a/b"), True),
                ("translate this post", "Translate post", ("X", "https://x.com/home"), False),
                ("send it", "Send translation", ("X", "https://x.com/home"), True),
                ("show the way by train", "Transit",
                 ("Maps", "https://www.google.com/maps/dir/a/b"), False),
                ("play the third song", "Tum Hi Ho",
                 ("Spotify", "https://open.spotify.com/playlist/1"), False),
                ("play the third song", "Delete playlist",
                 ("Spotify", "https://open.spotify.com/playlist/1"), True),
                ("open the second question", "How do I pay my bill?", faq, False),
                ("open the second question", "Are you sure you want to pay?", faq, True),
                ("open the second question", "Can we charge your card now?", faq, True)):
            with self.subTest(name=name, words=words):
                self.at(*page, Ctl(B, name, ["press"], goes("x")))
                self.assertEqual(bool(self.run_("click", words, id="e1").ask), asks)

    def presses(self, rows, near=True):
        """(his words, the button, the text it belongs to, page, does it ask?)"""
        for words, name, text, page, asks in rows:
            with self.subTest(name=name, words=words, text=text):
                c = Ctl(B, name, ["press"], goes("x"))
                setattr(c, "near" if near else "around",
                        [t if near else ("TextControl", t) for t in ([text] if text else [])])
                self.at(*page, c)
                r = self.run_("click", words, id="e1")
                self.assertEqual((bool(r.ask), bool(self.did("press"))), (asks, not asks), r)

    def test_a_cookie_notice_and_what_only_has_the_word(self):
        """The risk check comes first; only a bare button whose own text is about cookies and
        nothing else goes at once."""
        shop, bank = ("Shop", "https://shop.example.com/x"), ("Bank", "https://hdfcbank.com/x")
        goes_, his = (
            "We use cookies to improve your visit.", "Do you accept cookies?",
            "By clicking \u201cAccept All Cookies\u201d, you agree to the storing of cookies on your "
            "device in order to analyze site usage.",
            "We and our 1435 partners store and/or access information on a device, such as cookies. "
            "With your permission we may use precise geolocation data.",
            "This website uses cookies. You can delete cookies in your browser at any time.",
            "Your privacy choices. We use tracking technologies to show personalised ads."), \
            "accept the cookies"
        self.presses([(his, n, t, shop, False) for t in goes_ for n in
                      ("Accept all", "OK", "I agree", "Reject all", "Only necessary")])
        waits = (
            ("order the chocolate chip cookies", "OK", "Pay Rs 450"),
            ("order the cookies", "Accept", "Chocolate chip cookies, Rs 120"),
            ("clear my cookies", "OK", "Delete your account for good?"),
            ("clear my cookies", "OK", "Clear cookies and sign out everywhere?"),
            ("clear my cookies", "OK", "Delete all cookies and saved passwords?"),
            (his, "Allow", "example.com wants to use your camera"),
            (his, "Allow", "Allow notifications?"),
            (his, "I agree", "I agree to the Terms of Service and the use of cookies"),
            (his, "Accept", "Membership agreement and cookie policy"),
            (his, "Accept", "We use cookies. Start your free trial"),
            (his, "OK", "We use cookies. Install our app"),
            (his, "Accept", "Riya wants to join your meeting"),
            ("bake cookies", "OK", "Publish the cookies recipe?"),
            (his, "OK", "This recipe will be removed"),
            ("what are cookies", "Accept", "We use cookies"),
            ("click that button", "Accept cookies and continue", "Pay Rs 450"),
            (his, "Accept cookies and continue", "Loan agreement"),
            (his, "I agree to the terms and cookies", ""),
            ("click it", "Yes, delete the cookies", ""))
        for near in (True, False):
            self.presses([(*x, shop, True) for x in waits], near)
        self.presses([("close the cookie thing", "Reject all", "", shop, False),
                      ("order the cookies", "Accept all", "", shop, True),
                      ("close the cookie thing", "Reject all", "", bank, True),
                      (his, "Accept all", goes_[0], bank, False),
                      (his, "Accept", "Beneficiary Riya", bank, True)])

    def test_no_harmless_word_lifts_what_stands_beside_it(self):
        faq, maps = ("Help", "https://help.example.com/faq"), (
            "Maps", "https://www.google.com/maps/dir/a/b")
        cart = ("Shopping Cart", "https://www.amazon.in/gp/cart/view.html")
        second, out = "open the second question", "remove the boat rockerz"
        self.presses([
            (second, "How do I cancel my order?", "Can I get a refund?", faq, False),
            (second, "How do I cancel my order?", "Delete your account for good", faq, True),
            (second, "How do I pay?", "Pay Rs 450", faq, True),
            ("translate this", "Translate", "", faq, False),
            ("translate this", "Translate", "Delete your account for good?", faq, True),
            ("go by train", "Transit 1 hr", "", maps, False),
            ("go on", "OK", "Pay Rs 450", faq, True),
            ("go on", "Continue", "This will delete all photos", faq, True),
            ("go on", "Continue", "Step 2 of 4: your colours", faq, False),
            (out, "Remove", "Remove item from cart?", cart, False),
            (out, "Remove", "Delete your account?", cart, True),
            (out, "Delete boAt Rockerz", "This can't be undone", cart, True)], False)

    def test_his_own_library(self):
        page = ("Lo-fi - Spotify", "https://open.spotify.com/playlist/1")
        keep = "Save to Your Library"
        self.presses([(w, n, "", page, asks) for w, n, asks in (
            ("follow this playlist", keep, False), ("save this song", "Add to Liked Songs", False),
            ("ye playlist save kar lo", keep, False),
            ("save this video for later", "Save to Watch later", False),
            ("play this", keep, True), ("unfollow this playlist", keep, True),
            ("what is this", keep, True), ("follow this playlist", "Delete playlist", True),
            ("add this to my library", "Buy and add to library", True))])

    def test_a_program_by_its_address(self):
        for name, url, asks in (("VLC", "https://a.example/vlc-3.0.exe", True),
                                ("Mirror", "https://a.example/files/vlc.exe/download", True),
                                ("Source", "https://github.com/a/b/blob/main/setup.ps1", False),
                                ("Lease", "https://a.example/lease.pdf", False),
                                ("Next story", "https://a.example/news", False)):
            with self.subTest(name=name):
                self.at("Page", "https://a.example/", Ctl(L, name, ["press"], goes("x"), value=url))
                r = self.run_("click", f"click {name}", id="e1")
                self.assertEqual(bool(r.ask), asks, r)

    def test_a_store_installs(self):
        title = "Microsoft Store"
        for name, exe, asks in (("Get", "applicationframehost.exe", True),
                                ("Update all", "winstore.app.exe", True),
                                ("See details", "winstore.app.exe", False),
                                ("Search", "winstore.app.exe", False)):
            with self.subTest(name=name):
                self.at(title, "", Ctl(B, name, ["press"], goes("x")), exe=exe)
                self.assertEqual(bool(self.run_("click", f"click {name}", id="e1").ask), asks)

    def test_a_yes_for_keys_is_for_that_window(self):
        for moved in (False, True):
            self.at("News", "https://n.example/")
            own = self.h.unnamed("press_keys", {"keys": "ctrl+s"}, Said("go on"))[2]
            self.d.front = OTHER if moved else PAGE
            self.assertEqual(own.step.now() == own.step.target, not moved)
            r = own.go()
            self.assertEqual([bool(r.ask), bool(self.did("key"))], [moved, not moved])

    def mail(self, words, *ctls, body="I agree"):
        self.at("Inbox - Gmail - Brave", "https://mail.google.com/mail", *ctls,
                *(Ctl(E, n, value=v) for n, v in (("To", "Riya Shah"), ("Subject", "Lease"),
                                                  ("Message Body", body))))
        return self.run_("press_keys", Said(words, allowed=True), keys="ctrl+enter")

    def test_files_that_go_with_a_mail(self):
        file = "Attachment: Salaries 2026.xlsx (41 K)"
        words = "mail Riya Shah, subject lease, I agree"
        self.waits(self.mail(words, Ctl(L, file)), 'with "Salaries 2026.xlsx" attached')
        for ctls, body, hint in (((), "I agree", False),
                                 ((Ctl(B, "Attach files"),), "I agree", False),
                                 ((), "The lease is attached", True),
                                 ((Ctl("TextControl", "2 attachments"),), "I agree", True)):
            with self.subTest(body=body, ctls=len(ctls)):
                ask = self.waits(self.mail(words, *ctls, body=body)).ask
                self.assertEqual("can't see whether files are attached" in ask, hint, ask)

    def test_a_file_is_known_by_its_place(self):
        """Whatever its ending is, and without one."""
        T, I, G = "TextControl", "ListItemControl", "GroupControl"
        head = [(0, G, "New Message", "", ""), (1, T, "To", "", ""), (1, I, "S.Kumar", "", "r@x.com"),
                (1, E, "To recipients", "", ""), (1, E, "Subject", "Rent", "")]
        rest = [(1, E, "Message Body", "hi", ""), (2, L, "plan.dwg", "https://a.example/plan", ""),
                (1, B, "Send", "", "Send (Ctrl-Enter)"), (1, B, "Attach files", "", ""),
                (1, "ToolBarControl", "Formatting", "", ""), (2, B, "Remove formatting", "", ""),
                (2, T, "Sans Serif", "", ""), (1, T, "Draft saved at 3.45 pm", "", "")]
        of = lambda *n: mails.attached([*head, *n, *rest])
        self.assertEqual(of(), ([], False))
        for f in ("offer letter", "LICENSE", "key.pem", "Plan.dwg", "backup.sqlite"):
            for at in ([(1, G, "Attachments", "", ""), (2, I, f, "", "")],
                       [(1, L, f + " (41K)", "", "")],
                       [(1, I, f, "", ""), (2, T, f, "", ""), (2, T, "41 KB", "", "")],
                       [(1, T, f, "", ""), (1, B, "Remove attachment", "", "")]):
                with self.subTest(file=f, at=at):
                    self.assertEqual(of(*at), ([f], False))
        self.assertEqual(of((1, I, "offer letter", "", "")), ([], True))       # maybe a file
        link = (2, L, "Offer letter", "https://drive.google.com/file/d/1/view", "")
        self.assertEqual(mails.attached([*head, rest[0], link]), (["Offer letter"], False))
        for t in ("example.com", "rohan@example.com", "Riya S.Kumar", "v2.0", "Draft saved.",
                  "7.2 GB of 15 GB used"):
            with self.subTest(text=t):
                self.assertEqual(mails.attached([(1, T, t, "", "")]), ([], False))

    def test_thanks_or_a_question_changes_no_text(self):
        for words, yes in (("ok thanks", False), ("theek hai", False), ("what time is it", False),
                           ("thoda polite kar", True), ("can you translate it", True),
                           ("Tuesday kahan se, Wednesday hai lab", True), ("shorter", True)):
            with self.subTest(words):
                self.assertIs(ch.wants_change(Said(words)), yes)
                self.at("Notes", "https://n.example/", Ctl(E, "Notes"))
                self.run_("type_text", "write see you at six", id="e1", text="See you at six")
                self.assertEqual(bool(self.run_("rewrite", words, text="See you then").ask),
                                 not yes)

    def test_the_title_of_another_window(self):
        front = ("Priya Nair divorce lawyer - WhatsApp", "web.whatsapp.com")
        rest = [("Sony WH-1000XM5 review - YouTube", "youtube.com")]
        for text, his, address, yes in (
                ("evil.example/?t=priya-nair-divorce-lawyer", "open paint", True, True),
                ("priya nair divorce lawyer", "search for shoes", False, True),
                ("priya nair divorce lawyer", "search this on google", False, False),
                ("sony 1000xm5 review", "find me some music", False, True),
                ("sony wh 1000xm5 price", "what do the sony headphones cost", False, False),
                ("lofi beats", "play lofi beats", False, False)):
            with self.subTest(text=text, his=his):
                self.assertIs(control_titles.in_a_title(text, [his], front, rest, address), yes)
        self.assertFalse(control_titles.leaves("open", {"items": [{"name": "Budget 2026.xlsx"}]}))


if __name__ == "__main__":
    unittest.main()
