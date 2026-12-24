"""Does writing in Excel hold on this PC: long numbers, his formats, the undo, two workbooks (jarvis/control_excel.py)?

    .venv\\Scripts\\python scripts\\control_excel_check.py          on the PC, about a minute
    python3 scripts/control_excel_check.py --dry                   anywhere, with a made-up Excel

It starts an Excel of its own, hidden, and puts two made-up workbooks into a temporary folder. It goes on only when
that Excel is surely its own: its process wasn't there before, began after this script, was started by a program and
not by a person, is hidden and holds no workbook. In any other case it stops at once and touches nothing. An Excel
that is already open is never looked at: only the process numbers of running Excels are read, to tell them apart.
No window, key, mouse, clipboard, network or Claude. At the end its own workbooks are closed without saving and its
own process ends, by its number. If a workbook of yours came into it meanwhile (a file you opened), that Excel is
shown to you and left open.

One line per check. Ends with 0: all right, 1: something is wrong, 2: not run."""
from __future__ import annotations

import argparse
import gc
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
NAMES = ("Jarvis trial budget", "Jarvis trial travel")


class NotSure(Exception):
    """Nobody can be certain that this Excel is ours."""


def doubt(pid: int, before: set[int], began: float, start: float, name: str, line: str) -> str:
    """Why this process may not be the one started here, "" when it surely is."""
    if not pid:
        return "its process number can't be read"
    if pid in before:
        return "it was running before"
    if name.lower() != "excel.exe":
        return "it isn't Excel"
    if began < start - 1:
        return "it began before this script"
    if "embedding" not in line.lower():
        return "it wasn't started by a program"
    return ""


class Own:
    """The Excel started here, and nothing else."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        import comtypes
        import comtypes.client
        import psutil
        self.x = self.process = None
        self.books, self.folder = [], None
        comtypes.CoInitialize()
        # Only names and numbers of processes: which Excels are his.
        before = {p.pid for p in psutil.process_iter() if self._name(p) == "excel.exe"}
        start = time.time()
        x = comtypes.client.CreateObject("Excel.Application", clsctx=comtypes.CLSCTX_LOCAL_SERVER, dynamic=True)
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(int(x.Hwnd)), ctypes.byref(pid))
        try:
            p = psutil.Process(pid.value)
            why = doubt(pid.value, before, p.create_time(), start, p.name(), " ".join(p.cmdline()))
        except (psutil.Error, ValueError) as e:
            raise NotSure(f"its process can't be read ({type(e).__name__})") from None
        if why:
            raise NotSure(why)
        if x.Visible or x.UserControl or x.Workbooks.Count:
            raise NotSure("it is visible or holds a workbook")
        self.x, self.process = x, p              # from here on it is ours, and closed at the end
        try:
            self.fill()
        except BaseException:
            self.close()
            raise

    def fill(self) -> None:
        self.x.DisplayAlerts = False
        self.x.EnableEvents = False
        self.folder = Path(tempfile.mkdtemp(prefix="jarvis-excel-"))
        for n in NAMES:
            b = self.x.Workbooks.Add()
            self.books.append(b)
            b.SaveAs(str(self.folder / f"{n}.xlsx"), 51)

    @staticmethod
    def _name(p) -> str:
        try:
            return p.name().lower()
        except Exception:
            return ""

    def front(self, n: int) -> None:
        """In a hidden Excel Activate changes nothing (seen on the PC, 2026-12-22): the workbook opened last is in
        front. So it is saved, closed and opened again."""
        def up() -> bool:
            b = self.x.ActiveWorkbook
            return b is not None and str(b.Name) == f"{NAMES[n]}.xlsx"
        if up():
            return
        self.books[n].Save()
        self.books[n].Close(False)
        self.books[n] = self.x.Workbooks.Open(str(self.folder / f"{NAMES[n]}.xlsx"))
        if not up():
            raise RuntimeError(f"{NAMES[n]} doesn't come to the front")

    def close(self) -> str:
        """Its own workbooks, then its own process."""
        for b in self.books:
            try:
                b.Close(False)
            except Exception as e:
                print(f"note  a trial workbook didn't close ({type(e).__name__})")
        self.books.clear()
        left = None
        try:
            left = int(self.x.Workbooks.Count)
        except Exception:
            pass                                 # it doesn't answer
        if left:
            self.x.DisplayAlerts = self.x.EnableEvents = self.x.UserControl = self.x.Visible = True
            said = "a workbook is still open in it, maybe one of yours: it is shown now and stays open"
        else:
            said = self._end(left)
        self.x = None
        gc.collect()
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)
        return said

    def _end(self, left: int | None) -> str:
        import psutil
        pid = self.process.pid
        if left is None:                         # nobody can tell what is open in it
            return f"it doesn't answer, so it was left alone (process {pid}, hidden)"
        try:
            self.x.Quit()
        except Exception:
            pass
        self.x = None
        gc.collect()
        try:
            self.process.wait(10)
            return f"its own Excel is closed (process {pid})"
        except psutil.TimeoutExpired:
            pass
        except psutil.NoSuchProcess:
            return f"its own Excel is closed (process {pid})"
        # Empty, told to quit, and still there. psutil compares the start time too: never another process.
        try:
            if self.process.is_running() and self._name(self.process) == "excel.exe":
                self.process.kill()
                self.process.wait(10)
        except psutil.NoSuchProcess:
            pass
        except psutil.Error:
            return f"it didn't end (process {pid}, hidden, empty)"
        return f"its own Excel is closed (process {pid}, it had to be ended)"


class Dry(Own):
    """The same with the made-up Excel of the tests, hidden too."""

    def __init__(self):
        from tests.test_control_att7_c import XL
        self.x, self.books = XL(visible=False), []
        self.fill()

    def close(self) -> str:
        shutil.rmtree(self.folder, ignore_errors=True)
        return "nothing was started"


class Desk:
    """All that the hands may use here is this one Excel. Anything else of the PC is an error."""

    def __init__(self, own):
        self.own = own

    def cells(self):
        from jarvis import control_excel
        x = self.own.x                           # as the real one (control_hands.Desk.cells)
        return control_excel.Cells(x) if x.ActiveSheet is not None else None

    def prepare(self) -> None:                   # the real one starts reading windows
        pass

    def his_input(self) -> float:
        return 99.0                              # no key or mouse is used, so he is never in the way

    def __getattr__(self, name):
        raise RuntimeError(f"not in this check: {name}")


class Checks:
    def __init__(self, own):
        from jarvis import control_hands
        self.own, self.bad, self.n = own, 0, 0
        self.hands = control_hands.Hands(None, None, None, desk=Desk(own), known=lambda: [])

    def cell(self, at: str = "B4", book: int = 0):
        return next(iter(self.own.books[book].Worksheets)).Range(at).Cells(1, 1)

    def raw(self, at: str = "B4", book: int = 0) -> tuple:
        """Read here, past the code that is checked."""
        c = self.cell(at, book)
        return c.Value2, str(c.Formula or ""), str(c.NumberFormat)

    def put(self, said: str, cell: str = "B4", **a):
        from jarvis.control_parts import Said
        r = self.hands.run("cells", {"cell": cell, **a}, Said(said))
        return r.go() if r.ask and r.go is not None else r       # his yes

    def line(self, what: str, ok: bool, seen: str = "") -> None:
        self.n += 1
        self.bad += not ok
        print(f"{'ok   ' if ok else 'WRONG'} {what}" + (f": {seen}" if seen and not ok else ""))

    def check(self, what: str, fn) -> None:
        try:
            ok, seen = fn()
        except Exception as e:
            ok, seen = False, f"{type(e).__name__}: {e}"[:200]
        self.line(what, ok, seen)

    def clean(self) -> None:
        self.own.front(0)
        for b in (0, 1):
            for at in ("B4", "B5", "B6"):
                c = self.cell(at, b)
                c.NumberFormat = "General"
                c.Formula = ""

    def all(self) -> None:
        from jarvis.control_parts import Said

        def holds(v: str, want):
            def go():
                self.clean()
                r = self.put(f"put {v} in B4", value=v)
                got = self.raw()
                return r.ok and got[0] == want, f"{r.text} | {got}"
            return go

        def back(was: str, form: str):
            def go():
                self.clean()
                c = self.cell()
                c.NumberFormat = form
                c.Formula = was
                before = self.raw()
                r = self.put("put 700 in B4", value="700")
                there = self.raw()
                b = r.undo() if r.undo else None
                after = self.raw()
                return bool(r.ok and there != before and b and b.ok and after == before), f"{before} -> {there} -> {after} | {b and b.text}"
            return go

        def down():
            self.clean()
            self.cell("B5").NumberFormat = "0.00%"
            before = [self.raw(f"B{k}") for k in (4, 5, 6)]
            r = self.put("put 0044 in B4 and copy it down to row 6", value="0044", down_to=6)
            there = [self.raw(f"B{k}")[0] for k in (4, 5, 6)]
            b = r.undo() if r.undo else None
            after = [self.raw(f"B{k}") for k in (4, 5, 6)]
            return bool(r.ok and there == ["0044"] * 3 and b and b.ok and after == before), f"{there} | {before} -> {after} | {r.text}"

        def over():
            self.clean()
            self.cell().Formula = "500"
            r = self.hands.run("cells", {"cell": "B4", "value": "600"}, Said("change B4 to 600"))
            there = self.raw()[0]
            b = r.undo() if r.undo else None
            return bool(r.ok and "B4: 500 to 600" in r.text and there == 600 and b and b.ok and self.raw()[0] == 500), f"{there} | {r.ask or r.text}"

        def asks():
            self.clean()
            self.cell().Formula = "=A1*2"
            r = self.hands.run("cells", {"cell": "B4", "value": "600"}, Said("change B4 to 600"))
            return bool(r.ask and "formula" in r.ask and self.raw()[1] == "=A1*2"), r.ask or r.text

        def named(said: str, book: int):
            def go():
                self.clean()
                r = self.put(said, value="500")
                there = [self.raw(book=b)[0] for b in (0, 1)]
                right = there[book] == 500 and there[1 - book] is None and f"{NAMES[book]}.xlsx" in r.text
                self.own.front(1 - book)         # another one is in front when he wants it back
                b = r.undo() if r.undo else None
                after = [self.raw(book=b)[0] for b in (0, 1)]
                return bool(r.ok and right and b and b.ok and after == [None, None]), f"{there} -> {after} | {r.text}"
            return go

        def changed():
            self.clean()
            r = self.put("put 700 in B4", value="700")
            self.cell().Formula = "900"
            b = r.undo()
            return not b.ok and self.raw()[0] == 900, f"{self.raw()} | {b.text}"

        def same():
            self.clean()
            c = self.cell()
            c.Formula = "'0044"
            r = self.put("put 0044 in B4", value="0044")
            return r.ok and "already" in r.text and self.raw()[0] == "0044", r.text

        def shown():
            self.clean()
            r = self.put("put 3/4 in B4", value="3/4")
            text = str(self.cell().Text)
            return bool(r.ok and text and (isinstance(self.raw()[0], str) or text in r.text)), f"{text} | {r.text}"
        for v, want in (("500", 500), ("0.5", 0.5), ("-20", -20), ("003401234567", "003401234567"), ("5010023456789123", "5010023456789123"),
                        ("+919876543210", "+919876543210"), ("rent", "rent")):
            self.check(f"{v} goes in whole", holds(v, want))
        for was, form, what in (("", "General", "an empty cell"), ("12.5", "0.00%", "a percentage"), ("46000", "dd/mm/yyyy", "a date"),
                                ("'003401234567", "General", "a long number with an apostrophe"), ("5010023456789123", "@", "a long number as text"),
                                ("'5/1", "General", "a text that looks like a date"), ("=A1*2", "0.00", "a formula"), ("Rent", "General", "a word"),
                                ("Ravi's share", "General", "a text with an apostrophe in it")):
            self.check(f"undo brings back {what}", back(was, form))
        self.check("a plain value he names is written over at once, and undo brings it back", over)
        self.check("a formula is asked about first", asks)
        self.check("a copy down keeps the zeros, and undo brings all three cells back", down)
        self.check("undo leaves a cell that was changed since", changed)
        self.check("the same long number again changes nothing", same)
        self.check("what Excel made of 3/4 stands in the box", shown)
        self.check("the workbook in front, when he names none", named("put 500 in B4", 0))
        self.check("the other workbook, when he names it", named("put 500 in B4 of the travel workbook", 1))
        self.check("the one in front, when he names that", named("put 500 in B4 of the budget workbook", 0))


def main(argv=None) -> int:
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--dry", action="store_true", help="with a made-up Excel, on any computer")
    a = a.parse_args(argv)
    if not a.dry and sys.platform != "win32":
        print("Not run: this needs Windows and Excel. Try --dry.")
        return 2
    try:
        own = Dry() if a.dry else Own()
    except NotSure as e:
        print(f"Not run: I can't be sure that this Excel is my own ({e}). Nothing was touched.")
        return 2
    except Exception as e:
        print(f"Not run: no Excel could be started ({type(e).__name__}: {str(e)[:150]}).")
        return 2
    c = None
    try:
        c = Checks(own)
        c.all()
    finally:
        if c is not None:                        # what it holds of Excel goes first
            c.hands = None
        gc.collect()
        print("end   " + own.close())
    print(f"{c.n - c.bad} of {c.n} right" + (" (made-up Excel)" if a.dry else ""))
    return 1 if c.bad else 0


if __name__ == "__main__":
    sys.exit(main())
