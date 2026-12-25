"""Attack 7, his work: after one step that the model got wrong, can he have his work back, and does the box say what
was really done? (2026-12-22.) Made-up PC, desk and Claude: no window, key, voice, network or model."""
import contextlib
import copy
import importlib.util
import io
import os
import re
import tempfile
import time
import unittest
from datetime import date, datetime
from unittest import mock

from jarvis import control_brain as cb, control_excel as xl, control_loss, control_number as cn, control_timer as ct, timers
from jarvis.control_parts import Said
from tests import fake_world
from tests.test_control_hands import B, E, PAGE, Base as HBase, Ctl, goes
from tests.test_control_talk import Script, TalkBase
from tests.test_control_world import Base as WBase

TUE = date(2026, 12, 22)
FOUR = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Gmail", "front": True}],
        "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "Inbox", "showing": True}],
        "timers": [{"minutes": 10, "name": "pasta", "text": ""}, {"minutes": 200, "name": "", "text": "call the bank"},
                   {"minutes": 300, "name": "", "text": "take the medicine"}]}


class Timers(WBase):
    def left(self):
        return [t["name"] or t["text"] for t in self.pc.timers_list]

    def test_only_the_one_he_named_goes_whatever_claude_picks(self):
        for his, a in (("cancel the pasta timer", {"all": True}), ("cancel the timer", {"all": True}), ("cancel the timer", {}),
                       ("pasta wala timer hata do", {"name": "pasta"}), ("पास्ता वाला टाइमर हटा दो", {"all": True}),
                       ("cancel the pasta one, it's done", {"all": True}), ("cancel all timers", {"all": True}),
                       ("cancel the ten minute timer", {"name": "10 minutes"})):
            with self.subTest(his, a=a):
                self.make(FOUR)
                r = self.do("timer", {"do": "cancel", **a}, his)
                self.assertEqual((r.ok, r.ask, self.left()), (True, "", ["call the bank", "take the medicine"]), r.text)
                self.assertIn("pasta", r.text)
                before = copy.deepcopy(self.pc.timers_list)
                self.assertTrue(r.undo().ok)
                self.assertCountEqual(self.left(), ["pasta", "call the bank", "take the medicine"])
                self.assertTrue(all(t in self.pc.timers_list for t in before))

    def test_all_of_them_when_he_says_so(self):
        for his in ("cancel everything", "cancel all timers and reminders", "saare timer aur reminder hata do", "clear them all"):
            with self.subTest(his):
                self.make(FOUR)
                r = self.do("timer", {"do": "cancel", "all": True}, his)
                self.assertEqual((r.ask, self.left()), ("", []), r.text)
                for name in ("pasta", "call the bank", "take the medicine"):
                    self.assertIn(name, r.text)
                r.undo()
                self.assertEqual(len(self.left()), 3)

    def test_what_his_words_dont_settle_is_asked(self):
        for his, a, words in (("close youtube", {"all": True}, ("pasta", "bank", "medicine")), ("cancel the reminder", {}, ("bank", "medicine")),
                              ("pasta wala timer hata do", {"name": "call the bank"}, ("bank",))):
            with self.subTest(his):
                self.make(FOUR)
                r = self.do("timer", {"do": "cancel", **a}, his)
                self.assertEqual(len(self.left()), 3)
                self.assertTrue(r.ask)
                for w in words:
                    self.assertIn(w, r.ask)
        self.make(FOUR)
        r = self.do("timer", {"do": "cancel", "all": True}, "close youtube")
        self.assertTrue(r.go().ok)                       # his yes
        self.assertEqual(self.left(), [])

    def test_the_pasta_timer_has_rung_and_only_the_medicine_is_left(self):
        self.make({**FOUR, "timers": FOUR["timers"][2:]})
        r = self.do("timer", {"do": "cancel"}, "cancel the pasta timer")
        self.assertTrue(r.ask)
        self.assertEqual(self.left(), ["take the medicine"])

    def test_the_one_he_set_last_is_it(self):
        self.make(FOUR)
        self.do("timer", {"do": "set", "minutes": 25}, "timer for twenty five minutes")
        for his in ("cancel it", "no make it forty"):
            r = self.do("timer", {"do": "cancel", "all": True}, his)
            self.assertEqual((r.ask, self.left()), ("", ["pasta", "call the bank", "take the medicine"]))
            r.undo()

    def test_a_daily_one_beside_a_timer(self):
        """Review of 2026-12-25: "all my reminders" took the pasta timer, "for the day" ended the daily one."""
        daily = {"minutes": 0, "name": "", "text": "drink water", "at": "2026-12-22 18:00", "repeat": "every day"}
        for his, stays in (("cancel all my reminders", ["pasta", "drink water"]),
                           ("cancel everything for the day", ["drink water"]),
                           ("i'm done for the day, cancel everything", ["drink water"]),
                           ("cancel all the daily reminders", ["pasta"])):
            with self.subTest(his):
                self.make({**FOUR, "timers": [FOUR["timers"][0], dict(daily)]})
                r = self.do("timer", {"do": "cancel", "all": True}, his)
                self.assertEqual(self.left(), stays, r.text or r.ask)

    def test_undo_in_a_talk(self):
        self.world, _, _, pc = fake_world.make(copy.deepcopy(FOUR))
        s = Script()
        s.replies = {"cancel the pasta timer": [[("timer", {"do": "cancel", "all": True})]], "undo that": [[("undo", {})]]}
        c = cb.Conversation(s, [self.world], self.world)
        out = c.turn(Said("cancel the pasta timer", at=time.monotonic()))
        self.assertIn("pasta", out.text)
        c.turn(Said("undo that", at=time.monotonic()))
        self.assertEqual(len(pc.timers_list), 3)

    def test_the_real_ones_come_back_with_their_end(self):
        now = [1_000_000.0]
        had = timers.FILE
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        timers.FILE = os.path.join(tmp.name, "timers.json")
        try:
            timers.enable({}, clock=lambda: now[0])
            timers._timers.clear()
            a = timers.add(600, "pasta")
            timers.cancel_id(a["id"])
            now[0] += 100
            timers.put_back([{**a, "label": "x"}])
            self.assertEqual(timers.active(), [a])
            timers.put_back([a])                         # never twice
            self.assertEqual(len(timers.active()), 1)
            with self.assertRaises(ValueError):
                timers.add(3 * 86400, kind="reminder", text="x")
            self.assertTrue(timers.add(3 * 86400, kind="reminder", text="x", most_days=9))
        finally:
            timers._timers.clear()
            timers._on, timers.FILE = False, had


class Days(WBase):
    def at(self, his, at="21:00", text="pay the rent", **a):
        self.make(FOUR)
        r = self.do("timer", {"do": "remind", "at": at, "text": text, **a}, his)
        return self.pc.timers_list[-1]["at"] if len(self.pc.timers_list) == 4 else "", r

    def test_the_day_he_said(self):
        for his, at, want in (
            ("remind me tomorrow at 9 pm to pay the rent", "21:00", "2026-12-23 21:00"), ("kal raat 9 baje rent yaad dilana", "21:00", "2026-12-23 21:00"),
            ("कल रात नौ बजे किराया याद दिलाना", "21:00", "2026-12-23 21:00"), ("remind me on Monday at 9 pm to pay the rent", "21:00", "2026-12-28 21:00"),
            ("remind me next friday at 9 pm to pay the rent", "21:00", "2026-12-25 21:00"), ("parson subah 8 baje yaad dilana", "08:00", "2026-12-24 08:00"),
            ("remind me the day after tomorrow at 8", "08:00", "2026-12-24 08:00"), ("somvar ko 10 baje rent yaad dila dena", "10:00", "2026-12-28 10:00"),
            ("remind me on the 5th at 9 pm to pay the rent", "21:00", "2027-01-05 21:00"), ("remind me on 5 January at 9 pm", "21:00", "2027-01-05 21:00"),
            ("remind me on January fifth at 9 pm", "21:00", "2027-01-05 21:00"), ("5 tarikh ko raat 9 baje yaad dilana", "21:00", "2027-01-05 21:00"),
            ("remind me in three days at 9 pm", "21:00", "2026-12-25 21:00"), ("teen din baad raat nau baje yaad dilana", "21:00", "2026-12-25 21:00"),
            ("set a reminder for tomorrow at 9 pm", "21:00", "2026-12-23 21:00"), ("kal raat 1 baje yaad dilana", "01:00", "2026-12-24 01:00"),
            ("remind me to call mom tomorrow at 9 pm", "21:00", "2026-12-23 21:00")):
            with self.subTest(his):
                got, r = self.at(his, at)
                self.assertEqual(got, want, r.ask or r.text)
                self.assertRegex(r.text, "tomorrow|Mon|Fri|Thu|Tue")

    def test_today_stays_today(self):
        for his, text in (("remind me at 9 pm to pay the rent", "pay the rent"), ("remind me tonight at 9 to pack for Monday", "pack for Monday"),
                          ("remind me at 9 pm about tomorrow's meeting", "tomorrow's meeting"), ("aaj raat 9 baje kal ki meeting yaad dilana", "kal ki meeting"),
                          ("remind me at 9 to buy 5 markers", "buy 5 markers"), ("remind me today at 9 pm", "x")):
            with self.subTest(his):
                got, r = self.at(his, text=text)
                self.assertEqual(got, "21:00", r.ask or r.text)

    def test_a_day_nobody_can_tell_is_asked(self):
        for his in ("remind me next month at 9 pm to pay the rent", "remind me on Monday or Friday at 9 pm to pay the rent"):
            with self.subTest(his):
                got, r = self.at(his)
                self.assertEqual((got, bool(r.ask)), ("", True))
        self.assertEqual(self.at("remind me on Monday or Friday at 9 pm", day="2026-12-25")[0], "2026-12-25 21:00")
        self.assertEqual(self.at("remind me of the match at 9 pm", day="2026-12-26")[0], "2026-12-26 21:00")

    def test_make_it_eight_keeps_the_day(self):
        self.make(FOUR)
        self.do("timer", {"do": "remind", "at": "21:00", "text": "pay the rent"}, "remind me tomorrow at 9 pm to pay the rent")
        self.do("timer", {"do": "cancel", "name": "pay the rent"}, "no make it 8")
        r = self.do("timer", {"do": "remind", "at": "20:00", "text": "pay the rent"}, "no make it 8")
        self.assertEqual(self.pc.timers_list[-1]["at"], "2026-12-23 20:00", r.text)

    def test_minutes_for_another_day_go_back(self):
        self.make(FOUR)
        r = self.do("timer", {"do": "remind", "minutes": 600, "text": "pay"}, "remind me tomorrow at 9 pm to pay")
        self.assertFalse(r.ok)
        r = self.do("timer", {"do": "remind", "minutes": 20, "text": "pack for tomorrow"}, "remind me in 20 minutes to pack for tomorrow")
        self.assertTrue(r.ok, r.text)

    def test_wake_me_and_a_repeat(self):
        self.make(FOUR)
        r = self.do("timer", {"do": "set", "at": "07:00", "name": "wake up"}, "wake me tomorrow at 7")
        self.assertEqual(self.pc.timers_list[-1]["at"], "2026-12-23 07:00", r.text)
        r = self.do("timer", {"do": "remind", "at": "21:00", "text": "medicine"}, "remind me every day at 9 pm to take medicine")
        self.assertIn("once", r.text)

    def test_the_part_of_the_day(self):
        no = (("remind me at 8 in the evening to call mom", "08:00"), ("raat 9 baje yaad dilana", "09:00"), ("subah 7 baje utha dena", "19:00"),
              ("रात नौ बजे याद दिलाना", "09:00"))
        yes = (("remind me at 8 in the evening to call mom", "20:00"), ("raat 1 baje yaad dilana", "01:00"), ("subah 7 baje", "07:00"),
               ("dopahar 2 baje", "14:00"), ("at 9 for the evening prayers", "09:00"), ("9 in the morning and 9 at night", "21:00"))
        for his, at in no:
            self.assertTrue(cn.odd("timer", {"do": "remind", "at": at, "text": "x"}, [his]), his)
        for his, at in yes:
            self.assertEqual(cn.odd("timer", {"do": "remind", "at": at, "text": "evening prayers" if "prayers" in his else "x"}, [his]), "", his)


class Cell:
    """One cell as Excel keeps it: a number has 15 digits and no zeros in front, text keeps an apostrophe or the
    format "@"."""
    def __init__(self, sheet):
        self.sheet, self.value, self.formula, self.PrefixCharacter, self.nf = sheet, None, "", "", "General"

    Font = type("Font", (), dict(Name="Calibri", Size=11.0, Color=0.0, Bold=False, Italic=False, Underline=-4142, Strikethrough=False))
    NumberFormat = property(lambda self: self.nf, lambda self, v: setattr(self, "nf", v))
    HasFormula = property(lambda self: bool(self.formula))
    Value2 = property(lambda self: self.value)
    Text = property(lambda self: "4-Mar" if self.nf == "d-mmm" else str(self.Formula))

    @property
    def Formula(self):
        v = self.value
        return self.formula or ("" if v is None else v if isinstance(v, str) else f"{v:.15g}")

    @Formula.setter
    def Formula(self, v):
        v, self.formula, self.PrefixCharacter = str(v), "", ""
        if self.nf == "@" and not v.startswith("'"):
            self.value = v or None
        elif v.startswith("'"):
            self.value, self.PrefixCharacter = v[1:], "'"
        elif v.startswith("="):
            self.value, self.formula = 1.0, v
        elif re.fullmatch(r"\d/\d", v):
            self.value, self.nf = 46085.0, "d-mmm"
        elif re.fullmatch(r"[+-]?\d+(\.\d+)?", v):
            self.value = float(v if len(v) < 16 else v[:15] + "0" * (len(v) - 15))
        else:
            self.value = v or None
    FormulaLocal = FormulaR1C1 = Formula


class Range:
    def __init__(self, cells): self.all = cells
    def Cells(self, i, _): return self.all[i - 1]
    def _get(self, k): return getattr(self.all[0], k) if len(self.all) == 1 else tuple((getattr(c, k),) for c in self.all)
    def _one(self, k): return getattr(self.all[0], k) if len({getattr(c, k) for c in self.all}) == 1 else None
    def _set(self, k, v): [setattr(c, k, v) for c in self.all]
    Formula = property(lambda s: s._get("Formula"), lambda s, v: s._set("Formula", v))
    FormulaR1C1 = Formula
    Value2 = property(lambda s: s._get("Value2"))
    NumberFormat = property(lambda s: s._one("NumberFormat"), lambda s, v: s._set("NumberFormat", v))
    PrefixCharacter = property(lambda s: s._one("PrefixCharacter"))
    Text = property(lambda s: s._one("Text"))
    HasFormula = property(lambda s: s._one("HasFormula"))
    Font = property(lambda s: s._one("Font"))


class XSheet:
    ProtectContents = False

    def __init__(self, book, name): self.Parent, self.Name, self.cells = book, name, {}

    def Range(self, area):
        a, _, z = area.partition(":")
        return Range([self.cells.setdefault(f"{a[0]}{r}", Cell(self)) for r in range(int(a[1:]), int((z or a)[1:]) + 1)])


class XBook:
    MultiUserEditing = False
    FullName = property(lambda self: self.path or f"C:\\Users\\x\\{self.Name}")

    def __init__(self, name, *sheets):
        self.Name, self.Worksheets = name, [XSheet(self, s) for s in sheets]
        self.ActiveSheet, self.x, self.path = self.Worksheets[0], None, ""

    def Activate(self):
        if self.x.Visible:                       # a hidden Excel takes the call and changes nothing (PC, 2026-12-22)
            self.x.ActiveWorkbook = self

    def SaveAs(self, path, _=51):
        self.path, self.Name = path, os.path.basename(path)
        self.Save()

    def Save(self):
        self.x.files[self.path] = [(s.Name, {a: (c.value, c.formula, c.PrefixCharacter, c.nf) for a, c in s.cells.items()}) for s in self.Worksheets]

    def Close(self, _=False):
        books = self.x.Workbooks
        books.remove(self)
        self.Worksheets = self.ActiveSheet = None                # an old hold on it is of no use any more
        if self.x.ActiveWorkbook is self:
            self.x.ActiveWorkbook = books[-1] if books else None


class XBooks(list):
    Count = property(len)

    def _new(self, b):                           # what comes last is in front, also in a hidden Excel
        b.x = self.x
        self.append(b)
        self.x.ActiveWorkbook = b
        return b

    def Add(self): return self._new(XBook(f"Book{len(self) + 1}", "Sheet1"))

    def Open(self, path):
        was = self.x.files[path]
        b = self._new(XBook(os.path.basename(path), *(n for n, _ in was)))
        b.path = path
        for s, (_, cells) in zip(b.Worksheets, was):
            for a, held in cells.items():
                c = s.cells[a] = Cell(s)
                c.value, c.formula, c.PrefixCharacter, c.nf = held
        return b


class XL:
    Ready = Interactive = True

    def __init__(self, *books, visible=True):
        self.Visible, self.files, self.ActiveWorkbook, self.Workbooks = visible, {}, None, XBooks()
        self.Workbooks.x = self
        for b in books:
            self.Workbooks._new(b)
        if books:
            books[0].Activate()
    ActiveSheet = property(lambda self: self.ActiveWorkbook.ActiveSheet if self.ActiveWorkbook else None)


class Excel(HBase):
    def start(self, *books):
        self.setUp()
        self.hands()
        self.xl = XL(*(books or (XBook("Expenses.xlsx", "Sheet1"),)))
        self.d.cells = lambda: xl.Cells(self.xl)

    def cell(self, a="B4", book=0, sheet=0):
        return self.xl.Workbooks[book].Worksheets[sheet].Range(a).all[0]

    def put(self, said, cell="B4", **a):
        return self.run_("cells", said, cell=cell, **a)

    def test_no_digit_is_lost(self):
        for v in ("003401234567", "5010023456789123", "09876543210", "+919876543210", "98765 43210 123456"):
            with self.subTest(v):
                self.start()
                r = self.put(f"put {v} in B4", value=v)
                self.assertTrue(r.ok, r.ask or r.text)
                self.assertEqual(self.cell().Formula, v)
                self.assertNotIn("shows it as", r.text)
        for v, held in (("500", 500.0), ("0", 0.0), ("0.5", 0.5), ("-20", -20.0), ("123456789012345", 123456789012345.0)):
            self.start()
            self.put(f"put {v} in B4", value=v)
            self.assertEqual(self.cell().value, held)

    def test_undo_brings_all_of_it_back(self):
        for was, form in (("'003401234567", "General"), ("5010023456789123", "@"), ("'5/1", "General"), ("12.5", "0.00%"), ("3/4", "General"),
                          ("=A1*2", "0.00"), ("Rent", "General"), ("", "General"), ("'500", "General")):
            with self.subTest(was, form=form):
                self.start()
                c = self.cell()
                c.NumberFormat = form
                c.Formula = was
                had = (c.value, c.formula, c.nf)
                r = self.put("put 700 in B4", value="700")
                r = r if r.ok else r.go()
                self.assertTrue(r.ok, r.text)
                b = r.undo()
                self.assertTrue(b.ok, b.text)
                self.assertEqual((c.value, c.formula, c.nf), had)

    def holds(self, *books, **cells):
        self.start(*books)
        for at, v in cells.items():
            self.cell(at).Formula = v

    def test_a_plain_value_is_written_over_at_once(self):
        for his, value, was, box in (
                ("put 600 in B4", "600", "500", "B4: 500 to 600"), ("change B4 to six hundred", "600", "500", "B4: 500 to 600"),
                ("B4 mein 600 likho", "600", "500", "B4: 500 to 600"), ("write taxi in B4", "taxi", "Rent", "B4: Rent to taxi"),
                ("put 700 in B4", "700", "'003401234567", "B4: ")):
            with self.subTest(his, was=was):
                self.holds(B4=was)
                had = (self.cell().value, self.cell().PrefixCharacter)
                r = self.put(his, value=value)
                self.assertTrue(r.ok, r.ask or r.text)
                self.assertIn(box, r.text)
                self.assertIn("Expenses.xlsx", r.text)
                self.assertTrue(r.undo().ok)
                self.assertEqual((self.cell().value, self.cell().PrefixCharacter), had)

    def test_what_is_still_asked_first(self):
        def protect(): self.cell().sheet.ProtectContents = True
        def share(): self.xl.Workbooks[0].MultiUserEditing = True
        def online(): self.xl.Workbooks[0].path = "https://d.docs.live.net/1/Expenses.xlsx"
        def part_bold(): self.cell().Font = type("F", (Cell.Font,), {"Bold": None})
        def unreadable(): self.cell().Font = None
        for his, value, was, do, why in (
                ("put 600 in B4", "600", "=A1*2", None, "formula"), ("put 600 in B4", "600", "500", protect, "protected"),
                ("put 600 in B4", "600", "500", share, "shared"), ("put 600 in B4", "600", "500", online, "online"),
                ("put 600 in B4", "600", "Rent", part_bold, "looks different"), ("put 600 in B4", "600", "Rent", unreadable, "can't tell"),
                ("put a good number in B4", "600", "500", None, "500"), ("put it in B4", "4", "500", None, "500"),       # Claude's own
                ("what if B4 was 600", "600", "500", None, "500"), ("is B4 600", "600", "500", None, "500"),
                ("don't change B4 to 600", "600", "500", None, "500"), ("B4 ko 600 mat karo", "600", "500", None, "500"),
                (Said("put 600 in B4", unsure=True), "600", "500", None, "B4")):
            with self.subTest(str(his), was=was, why=why):
                self.holds(B4=was)
                if do:
                    do()
                had = self.cell().Formula
                r = self.put(his, value=value)
                self.assertFalse(r.ok)
                self.assertIn(why, r.ask)
                self.assertEqual((self.cell().Formula, r.step.easy), (had, "do"))        # a plain yes is enough
                self.assertTrue(r.go().ok)

    def test_more_than_one_filled_cell_is_asked_first(self):
        self.holds(B4="500", B5="700")
        r = self.put("put 600 in B4 and copy it down to row 5", value="600", down_to=5)
        self.assertIn("2 values", r.ask)
        self.assertEqual(r.step.easy, "do")
        self.assertEqual(self.cell("B5").value, 700.0)

    def test_the_one_cell_it_clearly_is(self):
        rows = dict(A3="Food", A4="Rent", A5="Rent deposit", A6="Taxi", B3="100", B4="500", B5="900", B6="50")
        for his, cell, more, ok in (
                ("change the taxi to 600", "B6", {}, True), ("taxi ko 600 kar do", "B6", {}, True),
                ("change the taxi to 600", "B3", {}, False), ("change the rent deposit to 600", "B4", {}, False),
                ("change the taxi to 600", "B6", {"C6": "70"}, False), ("change the taxi to 600", "B6", {"A8": "Taxi"}, False),
                ("change C9 of the taxi to 600", "B6", {}, False), ("taxi 600", "B6", {}, False)):
            with self.subTest(his, cell=cell, more=more):
                self.holds(**rows, **more)
                r = self.put(his, cell=cell, value="600")
                self.assertEqual(r.ok, ok, r.ask or r.text)
        two = (XBook("Expenses.xlsx", "Sheet1"), XBook("Budget.xlsx", "Sheet1"))
        self.holds(*two, **rows)
        self.assertFalse(self.put("change the taxi to 600 in the budget", cell="B6", value="600").ok)

    def test_it_is_the_cell_just_filled(self):
        for his, cell, ok in (("no, make it 600", "B4", True), ("make it 600", "B5", False), ("make that rent 600", "B4", False), ("isko 600 kar do", "B4", True)):
            with self.subTest(his):
                self.holds(B5="70")
                self.assertTrue(self.put("put 500 in B4", value="500").ok)
                r = self.put(his, cell=cell, value="600")
                self.assertEqual(r.ok, ok, r.ask or r.text)

    def test_an_undo_that_didnt_quite_work_says_so(self):
        self.start()
        r = self.put("put 700 in B4", value="700")
        real, xl.Cells.restore = xl.Cells.restore, lambda self, area, was: real(self, area, was) and False
        self.addCleanup(setattr, xl.Cells, "restore", real)
        self.assertFalse(r.undo().ok)

    def test_what_excel_made_of_it_is_in_the_box(self):
        self.start()
        r = self.put("put 3/4 in B4", value="3/4")
        self.assertIn("4-Mar", r.text)

    def test_the_workbook_he_named(self):
        two = lambda: (XBook("Expenses.xlsx", "Sheet1", "March"), XBook("Budget 2027.xlsx", "Sheet1"))
        for his, at in (("put 500 in B4 of the budget", (1, 0)), ("budget wali file mein B4 mein 500 likho", (1, 0)), ("put 500 in B4 in the march sheet", (0, 1)),
                        ("put 500 in B4", (0, 0)), ("put 500 in B4 of expenses", (0, 0))):
            with self.subTest(his):
                self.start(*two())
                r = self.put(his, value="500")
                self.assertTrue(r.ok, r.ask or r.text)
                self.assertEqual(self.cell("B4", *at).value, 500.0)
                self.assertIn(("Expenses.xlsx", "Budget 2027.xlsx")[at[0]], r.text)
                if at == (0, 1):
                    self.assertIn("March", r.text)
                self.xl.ActiveWorkbook = self.xl.Workbooks[1]        # he goes to another one: undo still finds the cell
                self.assertTrue(r.undo().ok)
                self.assertIsNone(self.cell("B4", *at).value)
        self.start(XBook("Notes.xlsx", "Sheet1"), XBook("Budget 26.xlsx", "Sheet1"), XBook("Budget 27.xlsx", "Sheet1"))
        self.assertIn("Budget 26", self.put("put 500 in B4 of the budget", value="500").ask)
        self.start(XBook("Notes.xlsx", "Sheet1"), XBook("Rent.xlsx", "Sheet1"))
        self.assertTrue(self.put("put rent in B4", value="rent").ok)     # the value, not the workbook
        self.assertEqual(self.cell().value, "rent")

    def test_copied_down_keeps_his_formats(self):
        self.start()
        self.cell("B5").NumberFormat = "0.00%"
        r = self.put("put 0044 in B4 and copy it down to row 6", value="0044", down_to=6)
        self.assertTrue(r.ok, r.ask or r.text)
        self.assertEqual([self.cell(f"B{k}").Formula for k in (4, 5, 6)], ["0044"] * 3)
        self.assertTrue(r.undo().ok)
        self.assertEqual([(self.cell(f"B{k}").value, self.cell(f"B{k}").nf) for k in (4, 5, 6)], [(None, "General"), (None, "0.00%"), (None, "General")])


class Opened(WBase):
    """What Jarvis opened is his once he works in it."""
    def begin(self):
        self.make({"windows": [{"id": "w1", "exe": "brave.exe", "title": "Gmail", "front": True}],
                   "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "Inbox", "showing": True},
                            {"id": "t2", "win": "w1", "pos": 2, "site": "youtube", "title": "Cricket"}]})
        r = self.do("open", {"items": [{"kind": "site", "name": "docs"}]}, "open google docs")
        self.assertTrue(r.ok, r.text)
        return r, r.opened[0]

    def test_the_wrong_one_is_asked_about(self):
        for his in ("close youtube", "close the gmail tab", "make it smaller"):
            with self.subTest(his):
                _, i = self.begin()
                r = self.do("close", {"ids": [i]}, his)
                self.assertTrue(r.ask)
                self.assertIn(i, self.ids())

    def test_the_right_one_goes_without_a_question(self):
        for his in ("close it", "close all but youtube", "sab hata do, youtube chhod ke", "close google docs", "close what you opened", "docs band karo", "put it back how it was", "that can go"):
            with self.subTest(his):
                _, i = self.begin()
                r = self.do("close", {"ids": [i]}, his)
                self.assertEqual((r.ask, i in self.ids()), ("", False), r.text)

    def test_typed_text_that_isnt_sent(self):
        r, i = self.begin()
        there = [True]
        self.world.typed(self.pc.windows[0].hwnd, "I have worked at Kaveri for two years", lambda: there[0])
        got = self.do("close", {"ids": [i]}, "close it")
        self.assertIn("Kaveri", got.ask)
        self.assertIn(i, self.ids())
        back = r.undo()
        self.assertIn("Kaveri", back.ask)
        self.assertIn(i, self.ids(), back.text)
        there[0] = False                                                # it went out
        self.assertEqual(self.do("close", {"ids": [i]}, "close it").ask, "")

    def test_undo_asks_only_when_something_would_be_lost(self):
        page = {"address": "docs.google.com/document", "texts": ("title",)}
        for what, now, asks in (
                ("nothing", page, ""), ("a new text", {**page, "texts": ("title", "his")}, "text in it"),
                ("the same text twice", {**page, "texts": ("title", "title")}, "text in it"),
                ("a box that went", {**page, "texts": ()}, ""),
                ("another page", {**page, "address": "docs.google.com/document/2"}, "something else"),
                ("not readable", None, "can't read"), ("download", page, "download"), ("mark", page, "aren't saved")):
            for used in ((5000.0, False), None):         # he moved the mouse, or nobody can tell
                with self.subTest(what, used=used):
                    self.make({"windows": [{"id": "w1", "exe": "brave.exe", "title": "Gmail", "front": True}],
                               "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "Inbox", "showing": True}]})
                    with mock.patch.object(self.pc, "inside", lambda *_: page):
                        r = self.do("open", {"items": [{"kind": "site", "name": "docs"}]}, "open google docs")
                    i = r.opened[0]
                    self.pc.used, self.pc.loading = used, what == "download"
                    if what == "mark":
                        next(t for t in self.pc.tabs if t.showing).title = "* Docs"
                    with mock.patch.object(self.pc, "inside", lambda *_: now):
                        got = r.undo()
                    self.assertEqual((bool(got.ask), i in self.ids()), (bool(asks), bool(asks)), got.text)
                    self.assertIn(asks, got.ask)
                    if asks:
                        self.assertTrue(got.go().ok)
                        self.assertNotIn(i, self.ids())

    def test_the_real_reading(self):
        from jarvis import control_pc, control_see as see
        pc, tab = control_pc.PC(), control_pc.Tab(7, "Docs", showing=True)
        for exe, title, address, texts, want in (
                ("brave.exe", "Docs - Brave", "https://www.docs.google.com/a/", ["t"], "docs.google.com/a"),
                ("brave.exe", "Other - Brave", "docs.google.com/a", [], None), ("brave.exe", "Docs - Brave", "", [], None),
                ("brave.exe", "Docs - Brave", "netbanking.hdfcbank.com/x", [], None),
                ("brave.exe", "Docs - Brave", "docs.google.com/a", OSError(), None)):
            with self.subTest(title=title, address=address):
                read = mock.Mock(side_effect=[texts])
                with mock.patch.object(control_pc, "_ready"), mock.patch.object(see.Screen, "window", lambda *_: see.Front(7, exe, title, False, (0, 0, 9, 9))), \
                        mock.patch.object(see.Screen, "address", lambda *_: address), mock.patch.object(see.Screen, "written", read):
                    got = pc.inside(tab)
                self.assertEqual(got and got["address"], want)
                self.assertNotIn("t", got["texts"] if got else ())           # a fingerprint, not his words
                self.assertEqual(read.called, not isinstance(texts, list) or want is not None)   # a private page is not read at all

    def test_the_real_text_boxes(self):
        from jarvis import control_see as see

        class Raw:
            def __init__(self, el, *_): self.el = el
            def get(self, k): return self.el.get(k)
            def text(self, n): return self.el.get("text", "")
        els = [{"role": "box", "name": "Name", "value": "Ravi"}, {"role": "box", "name": "Address and search bar", "value": "a.com"},
               {"role": "box", "name": "Pin", "value": "12", "password": True}, {"role": "doc", "value": "https://a.com", "has_text": True, "text": "page"},
               {"role": "box", "name": "Fixed", "value": "x", "readonly": True}, {"role": "doc", "name": "Text", "has_text": True, "text": "my note"},
               {"role": "box", "name": "Empty", "value": ""}]
        arr = type("A", (), {"Length": len(els), "GetElement": lambda s, i: els[i]})()
        screen = see.Screen.__new__(see.Screen)
        screen.uia = mock.Mock()
        top = mock.Mock()
        top.el.FindAllBuildCache.return_value = arr
        with mock.patch.object(see, "_UiaRaw", Raw), mock.patch.object(see.Screen, "root", lambda *_: top):
            self.assertEqual(screen.written(7), ["Name\nRavi", "Text\nmy note"])

    def test_the_real_downloads(self):
        from jarvis import control_hands, control_pc
        pc = control_pc.PC()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(control_hands.Desk, "downloads_dir", lambda s: d):
            self.assertFalse(pc.downloading(pc.clock() - 5))
            with open(os.path.join(d, "a.zip.crdownload"), "w"):
                pass
            self.assertTrue(pc.downloading(pc.clock() - 5))
            self.assertFalse(pc.downloading(pc.clock() + 60))        # it ran before the page came
        with mock.patch.object(control_hands.Desk, "downloads_dir", lambda s: d):
            self.assertFalse(pc.downloading(0))                       # no such folder

    def test_undo_with_nothing_used_reads_nothing(self):
        r, i = self.begin()
        with mock.patch.object(self.pc, "inside", side_effect=AssertionError):
            self.assertEqual(r.undo().ask, "")
        self.assertNotIn(i, self.ids())

    def test_undo_of_a_program(self):
        for texts, mark, asks in (((), "", False), (("his",), "", True), ((), "*", True)):
            with self.subTest(texts=texts, mark=mark):
                self.make({"windows": []})
                r = self.do("open", {"items": [{"kind": "app", "name": "notepad"}]}, "open notepad")
                w = self.pc.windows[0]
                self.pc.used, w.title = (5000.0, False), mark + w.title
                self.pc.holds[w.hwnd] = {"address": "a", "texts": texts}
                got = r.undo()
                self.assertEqual((bool(got.ask), bool(self.pc.windows)), (asks, asks), got.text)

    def test_two_pages_one_behind_the_other(self):
        for his in (False, True):
            with self.subTest(his):
                self.begin()
                r = self.do("open", {"items": [{"kind": "site", "name": "maps"}, {"kind": "site", "name": "wikipedia"}]}, "open maps and wikipedia")
                self.assertEqual(len(r.opened), 2, r.text)
                self.pc.used = (5000.0, False)
                if his:
                    behind = next(t for t in self.pc.tabs if "maps" in t.site.lower() or "maps" in t.title.lower())
                    self.pc.holds[behind.rid] = {"address": "a", "texts": ("his",)}
                got = r.undo()
                self.assertEqual((bool(got.ask), set(r.opened) <= set(self.ids())), (his, his), got.text)

    def test_what_is_noted_while_a_page_loads(self):
        r, i = self.begin()
        x, w = self.world.snapshot().get(i), self.world
        came = w._came_at[i]
        reads = iter([{"address": "a", "texts": ()}, {"address": "b", "texts": ("page",)}, {"address": "b", "texts": ("page", "his")}] + [
            {"address": "b", "texts": ("page", "his")}] * 5)

        def read(*_):
            self.pc.t += 1
            if self.pc.t - came > 2.5:
                self.pc.used = (self.pc.t, False)
            return next(reads)
        self.pc.t = came
        with mock.patch.object(self.pc, "inside", read), mock.patch.object(self.pc, "sleep", lambda s: None):
            w._note_inside([x], 6)
        self.assertEqual(w._was_in[i], {"address": "b", "texts": ("page",)})

    def test_that_undo_in_a_talk(self):
        for yes in (True, False):
            with self.subTest(yes):
                self.make({"windows": [{"id": "w1", "exe": "brave.exe", "title": "Gmail", "front": True}],
                           "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "Inbox", "showing": True}]})
                s = Script()
                s.replies = {"open google docs": [[("open", {"items": [{"kind": "site", "name": "docs"}]})]], "undo that": [[("undo", {})]]}
                c = cb.Conversation(s, [self.world], self.world)
                c.turn(Said("open google docs", at=time.monotonic()))
                n = len(self.ids())
                self.pc.used = (self.pc.t + 9, False)
                self.pc.holds = {next(t for t in self.pc.tabs if t.showing).rid: {"address": "a", "texts": ("his",)}}
                out = c.turn(Said("undo that", at=time.monotonic()))
                self.assertEqual((out.kind, len(self.ids())), ("confirm", n), out.text)
                self.assertIn("text in it", out.text)
                if yes:
                    c.confirmed(out.confirm, False, Said("yes"))
                    self.assertEqual(len(self.ids()), n - 1)
                else:
                    self.assertEqual(c.turn(Said("undo that", at=time.monotonic())).kind, "confirm")     # still there to take back


NOTE = "Rent paid to Kaveri\nPlumber comes on Friday\nBuy rice"


class Text(HBase):
    """What he has written stays, and "undo" still reaches it."""
    def note(self, value=NOTE, **facts):
        self.setUp()
        self.d.win[PAGE][:3] = ["notepad.exe", "a - Notepad", ""]
        self.c = Ctl(E, "Text editor", lines=True, value=value, **facts)
        self.hands(e1=self.c)
        self.d.focus = self.c

    def test_new_text_goes_under_his(self):
        for his in ("write call the electrician", "put down call the electrician", "call the electrician likh do", "add call the electrician"):
            with self.subTest(his):
                self.note()
                r = self.run_("type_text", his, id="e1", text="Call the electrician", mode="replace")
                self.assertTrue(r.ok, r.text or r.ask)
                self.assertEqual(self.c.facts["value"], NOTE + "\nCall the electrician")
                self.assertTrue(r.undo().ok)
                self.assertEqual(self.c.facts["value"], NOTE)

    def test_a_replacement_he_orders(self):
        for his in ("replace all of it with call the electrician", "clear this and write call the electrician",
                    "call the electrician likh do iski jagah, ye sab hata do"):
            with self.subTest(his):
                self.note()
                r = self.run_("type_text", his, id="e1", text="Call the electrician", mode="replace")
                if r.ask:
                    r = r.go()
                self.assertEqual((r.ok, self.c.facts["value"]), (True, "Call the electrician"), r.text)
                self.assertIn("it held", r.text)
                back = r.undo()
                self.assertEqual(self.c.facts["value"], NOTE)
                self.assertIn("Rent paid", back.text)

    def test_a_form_box_of_several_lines_keeps_its_text(self):
        a, b = Ctl(E, "Name", value="C"), Ctl(E, "Comments", lines=True, value="Leave it at the gate please")
        self.hands(e1=a, e2=b)
        r = self.run_("fill", "name is Meera and comment ring twice", fields=[{"id": "e1", "value": "Meera"}, {"id": "e2", "value": "ring twice"}])
        r = r.go() if r.ask else r
        self.assertTrue(r.ok, r.text)
        self.assertEqual(a.facts["value"], "Meera")
        self.assertTrue(b.facts["value"].startswith("Leave it at the gate please"), b.facts["value"])
        self.assertIn("ring twice", b.facts["value"])
        self.assertIn("as they were", r.undo().text)
        self.assertEqual((a.facts["value"], b.facts["value"]), ("C", "Leave it at the gate please"))

    def test_what_he_wrote_after_it_stays(self):
        self.note("buy rice")
        self.run_("type_text", "write call Mum at 5 pm", id="e1", text="call Mum at 5 pm")
        self.c.facts["value"] += "\nand pay 500"
        self.assertTrue(self.run_("rewrite", "make it 6 pm", text="call Mum at 6 pm").ok)
        self.assertEqual(self.c.facts["value"], "buy rice\ncall Mum at 6 pm\nand pay 500")
        r = self.run_("rewrite", "delete that", text="")
        self.assertIn("buy rice", self.c.facts["value"], r.text)
        self.assertIn("and pay 500", self.c.facts["value"], r.text)
        self.assertNotIn("Mum", self.c.facts["value"])

    def test_undo_reaches_past_what_changed_nothing(self):
        conv = cb.Conversation(Script(), [])
        self.note()
        conv.noted(self.run_("type_text", "write call the electrician", id="e1", text="Call the electrician"))
        for keys in ("ctrl+s", "ctrl+home", "ctrl+c", "down"):
            conv.noted(self.run_("press_keys", "save it" if keys == "ctrl+s" else f"press {keys}", keys=keys))
        conv.noted(self.run_("click", "click in the note", id="e1"))
        self.assertTrue(conv._undo(cb.NoUi()).ok)
        self.assertEqual(self.c.facts["value"], NOTE)

    def test_saving_only_when_he_says_so(self):
        for his, asks in (("save it", False), ("change the rent and save", False), ("isko save kar do", False), ("change the rent", True),
                          ("close word", True), ("press control s", False), ("don't save it", True)):
            with self.subTest(his):
                self.note()
                r = self.run_("press_keys", his, keys="ctrl+s")
                self.assertEqual((bool(r.ask), bool(self.did("key"))), (asks, not asks), r.text)
                if asks:
                    self.assertIn("writes over the file", r.ask)

    def test_but_not_past_what_did(self):
        conv = cb.Conversation(Script(), [])
        self.note()
        conv.noted(self.run_("type_text", "write call the electrician", id="e1", text="Call the electrician"))
        conv.noted(cb.Done(True, "Pressed ctrl+v: the box changed."))
        self.assertIn("no exact way back", conv._undo(cb.NoUi()).text)
        self.assertTrue(self.c.facts["value"].endswith("electrician"))


class Fixed(WBase):
    def test_what_was_done_stands_over_claudes_sentence(self):
        self.make(FOUR)
        s = Script()
        s.replies["cancel the pasta timer"] = [[("timer", {"do": "cancel", "all": True}), ("look_again", {})], [("say", {"text": "Your ten minute one is off."})]]
        out = cb.Conversation(s, [self.world], self.world).turn(Said("cancel the pasta timer", at=time.monotonic()))
        self.assertEqual(out.kind, "said")
        first, last = out.text.split("\n")
        self.assertIn("pasta", first)
        self.assertEqual(last, "Your ten minute one is off.")


class Dialogs(HBase):
    """What a program's own question would cost him is said before anybody says yes to it."""
    def ask_him(self, his, button, texts, page=("winword.exe", "Microsoft Word", ""), dialog=True):
        self.setUp()
        self.d.win[PAGE][:3] = list(page)
        if dialog:
            self.d.dialogs.add(PAGE)
        self.d.shows = texts
        self.hands(e1=Ctl(B, button, ["press"], goes("x")))
        return self.run_("click", his, id="e1")

    def test_a_loss_is_asked_with_the_programs_words(self):
        for his, button, text, page, says in (
                ("reload it", "Reload", "Reload site? Changes you made may not be saved.", ("brave.exe", "Form", "https://forms.example.com/a"), "isn't saved"),
                ("copy column b to d", "OK", "There's already data here. Do you want to replace it?", ("excel.exe", "Microsoft Excel", ""), "replaced"),
                ("merge these cells", "OK", "Merging cells only keeps the upper-left value and discards other values.", ("excel.exe", "Microsoft Excel", ""), "lost"),
                ("save it as text", "OK", "All formatting will be lost.", ("wordpad.exe", "WordPad", ""), "lost"),
                ("yes go on", "Continue", "Zorp the frobs?", ("app.exe", "Zorp", ""), "can't tell")):
            with self.subTest(his):
                r = self.ask_him(his, button, [text], page)
                self.assertTrue(r.ask, r.text)
                self.assertIn(says, r.ask)
                self.assertIn(text, r.ask)
                self.assertFalse(self.did("press", "click"))

    def test_the_overwrite_question_says_it(self):
        r = self.ask_him("save it as report", "Yes", ["report.docx already exists.", "Do you want to replace it?"], ("winword.exe", "Confirm Save As", ""))
        self.assertIn("replaced", r.ask)

    def test_an_old_version(self):
        r = self.ask_him("go back to the old one", "Restore this version", ["Version history"],
                         ("brave.exe", "Doc - Google Docs", "https://docs.google.com/document/d/1/edit"), dialog=False)
        self.assertIn("takes the place", r.ask)

    def test_no_question_where_nothing_goes(self):
        for his, button, texts in (("cancel it", "Cancel", ["There's already data here. Do you want to replace it?"]), ("press ok", "OK", ["The file was saved."]),
                                   ("keep both", "Keep both files", ["report.docx already exists."])):
            with self.subTest(his):
                r = self.ask_him(his, button, texts)
                self.assertTrue(r.ok, r.ask)

    def test_the_rule_for_any_step(self):
        S, lost = control_loss.Step, control_loss.lost
        q = ["There's already data here. Do you want to replace it?"]
        self.assertTrue(lost(S(name="OK", dialog=True, texts=q, his=("move it",))).asks)
        self.assertFalse(lost(S(name="OK", dialog=True, texts=lambda: q, his=("move it and replace what's there",))).asks)
        self.assertTrue(lost(S(name="OK", dialog=True)).asks)                      # nobody can read the question
        self.assertTrue(lost(S(tool="something_new")).asks)
        self.assertIsNone(lost(S(tool="cells")))
        self.assertTrue(lost(S(tool="close", unsent="two years at Kaveri", his=("close it",))).asks)
        for name in ("Send", "Reset zoom", "Clear filters", "Next", "Bold"):
            self.assertIsNone(lost(S(name=name)), name)


class ExcelCheck(unittest.TestCase):
    """scripts/control_excel_check.py: only an Excel that it surely started itself, and only that one is closed."""
    def setUp(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "control_excel_check.py")
        spec = importlib.util.spec_from_file_location("control_excel_check", path)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)

    def main(self, *a):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = self.m.main(list(a))
        return code, out.getvalue()

    def test_dry(self):
        code, out = self.main("--dry")
        self.assertEqual(code, 0, out)
        self.assertNotIn("WRONG", out)

    def test_a_hidden_excel_as_on_the_pc(self):
        """There Activate left the workbook that came last in front, and what he put went into that one."""
        with mock.patch.object(self.m.Own, "front", lambda own, n: own.books[n].Activate()):
            code, out = self.main("--dry")
        self.assertEqual(code, 1)
        self.assertIn("WRONG 500 goes in whole: Put 500 into B4 of Jarvis trial travel.xlsx", out)
        self.assertIn("WRONG the workbook in front, when he names none: [None, 500.0]", out)
        self.assertEqual([x[6:] for x in out.splitlines() if x.startswith("ok")],
                         ["the other workbook, when he names it", "the one in front, when he names that"])

    def test_no_workbook_open(self):
        x = XL(visible=False)
        self.assertIsNone(self.m.Desk(type("O", (), {"x": x})()).cells())

    def test_it_says_what_is_wrong(self):
        real, xl.Cells.restore = xl.Cells.restore, lambda *_: True
        self.addCleanup(setattr, xl.Cells, "restore", real)
        code, out = self.main("--dry")
        self.assertEqual(code, 1)
        self.assertIn("WRONG undo brings back a long number", out)

    def test_only_its_own_excel(self):
        ok = (9, {5}, 100.2, 100.0, "EXCEL.EXE", '"C:/Apps/EXCEL.EXE" /automation -Embedding')
        self.assertEqual(self.m.doubt(*ok), "")
        for i, v in ((0, 0), (0, 5), (2, 50.0), (4, "soffice.exe"), (5, "EXCEL.EXE C:/Apps/his.xlsx"), (5, "")):
            self.assertTrue(self.m.doubt(*ok[:i], v, *ok[i + 1:]), (i, v))

    def own(self, count, answers=True):
        own, log = self.m.Own.__new__(self.m.Own), []

        class X:
            class Workbooks:
                pass
            Visible = False
            def Quit(self): log.append("quit")
        if answers:
            X.Workbooks.Count = count
        own.x, own.books, own.folder = X(), [], None
        own.process = type("P", (), {"pid": 9, "wait": lambda s, t: log.append("wait"), "kill": lambda s: log.append("kill")})()
        x = own.x
        return own.close(), log, x

    def test_a_workbook_of_his_in_it_stays_open(self):
        said, log, x = self.own(1)
        self.assertEqual((log, x.Visible), ([], True))
        self.assertIn("stays open", said)

    def test_the_end(self):
        said, log, _ = self.own(0)
        self.assertEqual(log, ["quit", "wait"])
        said, log, _ = self.own(0, answers=False)
        self.assertEqual(log, [])
        self.assertIn("left alone", said)


class InstantTimers(TalkBase):
    """Without Claude: the same names, the same way back."""
    def begin(self):
        super().begin()
        from jarvis import extras, fastlane
        for p in (mock.patch.object(extras, "match", timers.match), mock.patch.object(fastlane, "enabled", lambda: False),
                  mock.patch.object(self.app, "_extras_on", lambda: True)):
            p.start()
            self.addCleanup(p.stop)

    def left(self):
        return [t["name"] or t["text"] or "?" for t in self.fake.timers_list]

    def test_named_and_taken_back(self):
        self.begin()
        self.tell("set a pasta timer for 10 minutes")
        self.tell("set a rice timer for 20 minutes")
        self.assertEqual(self.left(), ["pasta", "rice"])
        self.assertIn("rice", self.box.up)
        n = self.claude.n
        self.tell("cancel the pasta timer")
        self.assertEqual((self.left(), self.claude.n), (["rice"], n))        # the lane of the PC, no Claude
        self.assertIn("pasta", self.box.up)
        self.tell("undo that", [("undo", {})])
        self.assertCountEqual(self.left(), ["pasta", "rice"])
        self.tell("set a tea timer for 3 minutes")
        self.tell("undo that", [("undo", {})])
        self.assertCountEqual(self.left(), ["pasta", "rice"])

    def test_what_isnt_clear_goes_to_claude_with_nothing_done(self):
        self.begin()
        self.tell("remind me to call the bank in 30 minutes")
        self.tell("remind me to take the medicine in 40 minutes")
        self.assertEqual(len(self.left()), 2)
        self.tell("cancel the timer", [("ask", {"question": "The bank or the medicine?"})])
        self.assertEqual(len(self.left()), 2)
        self.assertEqual(self.box.up, "The bank or the medicine?")


if __name__ == "__main__":
    unittest.main()
