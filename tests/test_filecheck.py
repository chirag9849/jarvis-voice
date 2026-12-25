"""jarvis.filecheck: "check this deck" / "check this model". Fake windows, a fake Office and a fake
child process only; the files are made in a temp folder. The last test runs the real child."""
import json
import os
import subprocess
import tempfile
import threading
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import office_python

from jarvis import catalog, commands, control_gate, extras, filecheck, learnlocal, nearcmd, selflearn
from jarvis.chats import BoxOnly

FRONT = 100
PPT, EXCEL = "powerpnt.exe", "excel.exe"


class Com(Exception):
    """Like comtypes.COMError: (hresult, text, details)."""


def make(folder, name, data=None):
    path = os.path.join(folder, name)
    if data is None:
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("a.xml", "<a/>")
    else:
        Path(path).write_bytes(data)
    return path


def doc(path, saved=-1, full=None):
    """A workbook or presentation as Office shows it."""
    return types.SimpleNamespace(Name=os.path.basename(path), Path=os.path.dirname(path),
                                 FullName=full or path, Saved=saved)


class Proc:
    def __init__(self, world):
        self.w, self.killed = world, False

    def communicate(self, timeout=None):
        if self.w.hold is not None and timeout is not None:
            if not self.w.hold.wait(min(timeout, self.w.patience)):
                if not self.killed:
                    raise subprocess.TimeoutExpired("x", timeout)
        return self.w.said, None

    def kill(self):
        self.killed = True
        if self.w.hold is not None:
            self.w.hold.set()


class FakeWorld:
    def __init__(self, exe, front=None, books=(), said=None):
        self.exe, self.front = exe, front
        self.excel = None if books is None else types.SimpleNamespace(Workbooks=list(books), Windows=[])
        if exe == EXCEL and front is not None:
            self.excel.Windows = [types.SimpleNamespace(Hwnd=FRONT, Parent=front)]
        self.ppt = types.SimpleNamespace(
            Windows=[types.SimpleNamespace(Hwnd=FRONT, Presentation=front, Caption="x")])
        self.said = json.dumps(said if said is not None else DECK)
        self.cmds, self.opened, self.com, self.procs = [], [], [], []
        self.mounts, self.py, self.hold, self.patience = [], "py.exe", None, 10
        self.error = None

    def foreground(self):
        return FRONT

    def pid_of(self, hwnd):
        return 7

    def exe_of(self, pid):
        return self.exe

    def com_start(self):
        self.com.append("start")

    def com_end(self):
        self.com.append("end")

    def running(self, progid):
        if self.error:
            raise self.error
        if progid == "PowerPoint.Application":
            return self.ppt
        if self.excel is None:
            raise Com(-2147221021, "Operation unavailable", None)
        return self.excel

    def python(self):
        return self.py

    def sync_mounts(self):
        return self.mounts

    def start(self, cmd):
        self.cmds.append(cmd)
        self.procs.append(Proc(self))
        return self.procs[-1]

    def open(self, browser, url):
        self.opened.append(url)


DECK = {"mismatch": 6, "sum": 2, "change": 0, "conflict": 0, "look": 0, "matched": 20, "quiet": 3,
        "unsaved_formulas": False}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="filecheck")
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.join(tmp.name, "docs")
        os.makedirs(self.dir)
        self.reports = Path(tmp.name) / "data"
        self.hooks = types.SimpleNamespace(cancelled=lambda: False, show=mock.Mock())
        filecheck.enable({}, hooks=self.hooks)
        self.addCleanup(filecheck.stop)
        self.addCleanup(self.finished)
        self.patch("DIR", self.reports)

    def patch(self, name, value):
        p = mock.patch.object(filecheck, name, value)
        p.start()
        self.addCleanup(p.stop)

    def finished(self):
        """The check's thread of this test has ended (the next test needs its place)."""
        self.assertTrue(filecheck._checking.acquire(timeout=10))
        filecheck._checking.release()

    def world(self, *a, **kw):
        self.w = FakeWorld(*a, **kw)
        self.patch("WORLD", self.w)
        return self.w

    def deck(self, books=(), **kw):
        self.front = doc(make(self.dir, "Pitch.pptx"), **kw)
        return self.world(PPT, self.front, books)

    def say(self, text="check this deck"):
        got = filecheck.match(text)
        self.assertIsNotNone(got, text)
        return filecheck.plan(*got).run()

    def box(self, text="check this deck"):
        said = self.say(text)
        return getattr(said, "box", said)

    def inputs(self):
        """(module, the files given to the child)."""
        cmd = self.w.cmds[-1]
        i = next(i for i, x in enumerate(cmd) if x.startswith("jarvis."))
        return cmd[i], [os.path.basename(p) for p in cmd[i + 2:]]


class Words(Case):
    DECKS = ("Check this deck.", "check the numbers in this deck", "check this deck against the model",
             "Check the numbers in this presentation", "check my deck", "Hey Jarvis, can you check this ppt please",
             "verify the figures on these slides", "check this deck against the Excel")
    MODELS = ("check this model", "Audit this spreadsheet.", "check my financial model", "audit this workbook",
              "please check this model for errors", "check this excel file")
    NOT = ("check this", "check this page", "check my email", "check promises for Kesarwood", "check promises",
           "what's in this deck", "summarise this deck", "summarize this spreadsheet", "check this song",
           "don't check this deck", "did you check this deck", "I need to check this deck tomorrow",
           "can you check if this model is available", "check the model number", "check this model of the phone",
           "check this deck and send it to Rohan", "is this model right", "how do I audit a spreadsheet",
           "remind me to check this deck", "check out this deck", "check this out", "open the model",
           "check the deck chairs", "play check this deck", "he said check this model", "check this message",
           "send a message saying check the numbers in this deck", "who made this presentation",
           "what are the numbers in this deck", "check this video", "")

    def test_deck_phrases_with_powerpoint_in_front(self):
        self.world(PPT)
        for text in self.DECKS:
            self.assertEqual(filecheck.match(text), ("check_file", {"kind": "deck", "hwnd": FRONT}), text)

    def test_model_phrases_with_excel_in_front(self):
        self.world(EXCEL)
        for text in self.MODELS:
            self.assertEqual(filecheck.match(text), ("check_file", {"kind": "model", "hwnd": FRONT}), text)

    def test_near_misses(self):
        for exe in (PPT, EXCEL):
            self.world(exe)
            for text in self.NOT:
                self.assertIsNone(filecheck.match(text), text)

    def test_only_with_its_own_program_in_front(self):
        self.world(PPT)
        for text in self.MODELS:
            self.assertIsNone(filecheck.match(text), text)
        self.world(EXCEL)
        for text in self.DECKS:
            self.assertIsNone(filecheck.match(text), text)
        for exe in ("brave.exe", "winword.exe", ""):
            self.world(exe)
            self.assertIsNone(filecheck.match("check this deck"), exe)
            self.assertIsNone(filecheck.match("check this model"), exe)

    def test_the_other_hearing_and_off(self):
        self.world(PPT)
        self.assertIsNone(filecheck.match("check this deck", "check this desk"))
        self.assertIsNotNone(filecheck.match("check this deck", "Check this deck."))
        filecheck.stop()
        self.assertIsNone(filecheck.match("check this deck"))

    def test_nothing_before_it_takes_these(self):
        for text in self.DECKS + self.MODELS:
            self.assertIsNone(commands.match(text, mode="model"), text)
        before = extras.modules(extras.MODULES[:extras.MODULES.index("filecheck")])
        for m in before:
            fn = getattr(m, "match", None)
            if fn is None:
                continue
            with mock.patch.object(m, "_on", True, create=True):
                for text in self.DECKS[:3] + self.MODELS[:2]:
                    self.assertFalse(fn(text, None), f"{m.__name__}: {text}")

    def test_listed_everywhere(self):
        self.assertIn("filecheck", extras.MODULES)
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.filecheck"], filecheck.ACTIONS)
        self.assertEqual(control_gate.TOOLS["check_file"], control_gate.HARMLESS)
        self.assertIn("check_file", nearcmd._NEVER_TOOLS)
        for m in (learnlocal, selflearn):
            self.assertIn('"check_file"', Path(m.__file__).read_text(encoding="utf-8"))
        self.world(PPT)
        for c in filecheck.COMMANDS[:1]:
            for text in c["say"]:
                self.assertIsNotNone(filecheck.match(text), text)
        self.world(EXCEL)
        for text in filecheck.COMMANDS[1]["say"]:
            self.assertIsNotNone(filecheck.match(text), text)


class Decks(Case):
    def test_open_workbooks(self):
        model = make(self.dir, "model.xlsx")
        make(self.dir, "other.xlsx")                       # beside the deck but not open
        w = self.deck([doc(model)])
        said = self.say()
        self.assertIsInstance(said, BoxOnly)
        self.assertEqual(said.box, "6 numbers don't match, 2 totals are wrong. Report opened.\n"
                                   "Used Pitch.pptx with model.xlsx.")
        self.assertNotIn("model", str(said))               # logs and history get no file names
        self.assertEqual(self.inputs(), ("jarvis.deckproof", ["Pitch.pptx", "model.xlsx"]))
        self.assertEqual(w.cmds[0][:4], ["py.exe", "-I", "-X", "utf8"])
        self.assertEqual(w.opened, [(self.reports / "Pitch - deck check.html").as_uri()])
        self.assertEqual(w.com, ["start", "end"])
        self.assertEqual(sorted(os.listdir(self.dir)), ["Pitch.pptx", "model.xlsx", "other.xlsx"])

    def test_none_open_takes_the_newest_five_beside_the_deck(self):
        for i in range(7):
            os.utime(make(self.dir, f"b{i}.xlsx"), (1000 + i, 1000 + i))
        make(self.dir, "~$b6.xlsx")
        os.utime(make(self.dir, "locked.xlsx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest"), (2000, 2000))
        make(self.dir, "old.xls", b"x")
        for books in ((), None):                           # Excel open with nothing, or not running
            self.deck(books)
            self.assertIn("with b6.xlsx, b5.xlsx, b4.xlsx, b3.xlsx, b2.xlsx.", self.box())

    def test_no_excel_at_all(self):
        w = self.deck()
        self.assertIn("No usable Excel file", self.box())
        self.assertEqual(w.cmds, [])

    def test_books_left_out_are_named(self):
        good = make(self.dir, "good.xlsx")
        books = [doc(make(self.dir, "old.xls", b"x")), doc(make(self.dir, "PERSONAL.XLSB", b"x")),
                 types.SimpleNamespace(Name="Book1", Path="", FullName="Book1", Saved=0),
                 doc(good, full="https://contoso.sharepoint.com/x/good.xlsx"), doc(good)]
        self.deck(books)
        box = self.box()
        self.assertIn("Used Pitch.pptx with good.xlsx.", box)
        self.assertIn("Left out: old.xls is in the .xls format: save it as .xlsx first; Book1 was never saved; "
                      "good.xlsx has no copy on this PC.", box)
        self.assertNotIn("PERSONAL", box)

    def test_unsaved_changes(self):
        for deck_saved, book_saved in ((0, -1), (-1, False)):
            self.deck([doc(make(self.dir, "m.xlsx"), saved=book_saved)], saved=deck_saved)
            self.assertIn("Checked the last saved copy.", self.box())
        self.deck([doc(make(self.dir, "m.xlsx"), saved=True)])
        self.assertNotIn("last saved", self.box())

    def test_onedrive_and_sharepoint(self):
        model = [doc(make(self.dir, "m.xlsx"))]
        for space, url in (
                ("https://d.docs.live.net/", "https://d.docs.live.net/ab12/Pitch.pptx"),
                ("https://d.docs.live.net/ab12", "https://d.docs.live.net/ab12/Pitch.pptx"),
                ("https://c.sharepoint.com/sites/x/Shared%20Documents/",
                 "https://c.sharepoint.com/sites/x/Shared Documents/Pitch.pptx")):
            w = self.deck(model, full=url)
            w.mounts = [(space, self.dir)]
            self.assertIn("6 numbers", self.box(), url)
            self.assertEqual(self.inputs()[1][0], "Pitch.pptx")
        # a folder deeper than what is synced: never a file of the same name elsewhere
        w = self.deck(model, full="https://c.sharepoint.com/sites/x/Docs/Old/Pitch.pptx")
        w.mounts = [("https://c.sharepoint.com/sites/x/Docs/", self.dir)]
        self.assertEqual(self.box(), filecheck.NO_LOCAL)
        self.assertEqual(w.cmds, [])

    def test_refused_front_files(self):
        big = make(self.dir, "big.pptx")
        for name, data, why in (("a.ppt", b"x", "save it as .pptx first"),
                                ("p.pptx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "is password protected"),
                                ("j.pptx", b"not a zip", "isn't a readable .pptx file")):
            w = self.world(PPT, doc(make(self.dir, name, data)))
            self.assertIn(why, self.box())
            self.assertEqual(w.cmds, [])
        for attr, value, why in (("MAX_MB", {".pptx": 0}, "too big to check"),
                                 ("UNZIPPED_MB", 0, "too big once unpacked")):
            with mock.patch.object(filecheck, attr, value):
                self.world(PPT, doc(big))
                self.assertIn(why, self.box())

    def test_never_saved_protected_view_busy(self):
        self.world(PPT, types.SimpleNamespace(Name="Presentation1", Path="", FullName="Presentation1", Saved=0))
        self.assertEqual(self.box(), filecheck.SAVE_FIRST)
        w = self.deck()
        w.ppt.Windows = []
        w.title = lambda hwnd: "Pitch [Protected View]"
        with mock.patch.object(filecheck.office, "WORLD", w):
            self.assertIn("Enable Editing", self.box())
        w.error = Com(-2147418111, "Call was rejected by callee.", None)
        self.assertIn("PowerPoint is busy", self.box())


class Lines(unittest.TestCase):
    def test_deck(self):
        base = dict(DECK, mismatch=0, sum=0)
        self.assertEqual(filecheck._deck_line(dict(base, mismatch=1, change=2, conflict=1, look=3)),
                         "1 number doesn't match, 2 changes are wrong, 1 number differs between slides, "
                         "3 worth a look.")
        self.assertEqual(filecheck._deck_line(base), "Nothing found: 20 numbers agree, 3 couldn't be checked. "
                                                     "I can't judge the assumptions.")
        self.assertIn("treat it as unchecked", filecheck._deck_line(dict(base, matched=0)))
        self.assertIn("no saved result", filecheck._deck_line(dict(base, unsaved_formulas=True)))

    def test_model(self):
        self.assertEqual(filecheck._model_line({}), "Nothing found. I can't judge the assumptions.")
        self.assertEqual(filecheck._model_line({"balance": 1, "error": 2, "overwritten": 2, "hardcode": 3,
                                                "external": 1}),
                         "1 balance sheet column is out, 2 Excel errors, 2 typed numbers over formulas, 4 more.")
        self.assertIn("couldn't be worked out", filecheck._model_line({"unchecked": 4}))
        self.assertIn("balance wasn't checked", filecheck._model_line({"nobalance": True}))
        self.assertNotIn("balance", filecheck._model_line({"nobalance": False}))


class Running(Case):
    def model(self, said=None, **kw):
        self.front = doc(make(self.dir, "Plan.xlsx"), **kw)
        return self.world(EXCEL, self.front, [self.front], said=said if said is not None else {"error": 2})

    def test_model(self):
        w = self.model(saved=False)
        self.assertEqual(self.box("check this model"),
                         "2 Excel errors. Report opened.\nUsed Plan.xlsx.\nChecked the last saved copy.")
        self.assertEqual(self.inputs(), ("jarvis.modelaudit", ["Plan.xlsx"]))
        self.assertTrue(w.opened[0].endswith("Plan%20-%20model%20audit.html"))

    def test_failures_are_said(self):
        w = self.model({"failed": "ModuleNotFoundError"})
        w.said = json.dumps({"failed": "ModuleNotFoundError"})
        self.assertEqual(self.say("check this model"), filecheck.NO_PYTHON)
        w.said = json.dumps({"failed": "KeyError"})
        self.assertEqual(self.say("check this model"), filecheck.FAILED)
        w.said = ""
        self.assertEqual(self.say("check this model"), filecheck.FAILED)
        w.py = None
        self.assertEqual(self.say("check this model"), filecheck.NO_PYTHON)
        self.assertEqual(w.opened, [])

    def test_report_that_cannot_open(self):
        w = self.model()
        w.open = mock.Mock(side_effect=OSError)
        self.assertIn("I couldn't open it", self.box("check this model"))

    def test_slow_check_says_working_then_tells(self):
        w = self.model()
        w.hold, told = threading.Event(), threading.Event()
        self.hooks.show.side_effect = lambda *a, **kw: told.set()
        self.patch("WAIT_S", 0.1)
        self.assertEqual(self.say("check this model"), filecheck.WORKING)
        self.assertEqual(self.say("check this model"), filecheck.STILL)
        w.hold.set()
        self.assertTrue(told.wait(10))
        self.assertIn("2 Excel errors", self.hooks.show.call_args.args[0].box)

    def test_over_the_time_cap(self):
        w = self.model()
        w.hold, w.patience = threading.Event(), 0.05
        self.assertEqual(self.say("check this model"), filecheck.TOO_LONG)
        self.assertTrue(w.procs[0].killed)
        self.assertEqual(w.opened, [])

    def test_stopped(self):
        w = self.model()
        w.hold = threading.Event()
        self.hooks.cancelled = lambda: bool(w.procs)
        self.assertEqual(self.say("check this model"), filecheck.STOPPED)
        self.finished()
        self.assertTrue(w.procs[0].killed)
        self.assertEqual(w.opened, [])
        self.hooks.show.assert_not_called()

    def test_not_from_the_phone(self):
        w = self.model()
        filecheck.enable({}, hooks=self.hooks, tools=types.SimpleNamespace(screen_allowed=False))
        self.assertEqual(self.say("check this model"), filecheck.AT_PC)
        self.assertEqual(w.cmds, [])


@unittest.skipUnless(office_python.PYTHON.is_file(), "no MarkItDown Python on this PC")
class RealChild(unittest.TestCase):
    """The child process as it is started on his PC, on files made here; no window is opened."""

    def test_child(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(filecheck, "DIR", Path(t)):
            t = Path(t)
            made = subprocess.run([str(office_python.PYTHON), "-I", "-c",
                                   "import sys, openpyxl; wb = openpyxl.Workbook(); "
                                   "wb.active.append(['Total', '=1+7']); wb.save(sys.argv[1])", str(t / "m.xlsx")])
            self.assertEqual(made.returncode, 0)
            boot = ("import runpy, sys; sys.path.append(sys.argv.pop(1)); "
                    "runpy.run_module(sys.argv.pop(1), run_name='__main__', alter_sys=True)")
            proc = filecheck.World().start([str(office_python.PYTHON), "-I", "-X", "utf8", "-c", boot,
                                            str(filecheck.ROOT), "jarvis.modelaudit", str(t / "r.html"),
                                            str(t / "m.xlsx")])
            said, _ = proc.communicate(timeout=60)
            self.assertEqual(json.loads(said), {"hardcode": 1, "nobalance": True})
            self.assertTrue((t / "r.html").is_file())


if __name__ == "__main__":
    unittest.main()
