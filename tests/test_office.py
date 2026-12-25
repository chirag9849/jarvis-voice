"""jarvis.office: "save this as a PDF" with Word, Excel or PowerPoint in front (2026-12-25).
Fake windows and a fake Office only; the files are made in a temp folder."""
import os
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

from jarvis import catalog, control_gate, control_talk, extras, learnlocal, office, selflearn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

FRONT = 100
WORD, EXCEL, PPT = "winword.exe", "excel.exe", "powerpnt.exe"


class Com(Exception):
    """Like comtypes.COMError: (hresult, text, details)."""


class Doc:
    def __init__(self, name, path=""):
        self.Name, self.Path = name, path


class PptWindow:
    """PowerPoint's window; hwnd None: Hwnd can't be read."""

    def __init__(self, hwnd, doc, caption=""):
        self._hwnd, self.Presentation, self.Caption = hwnd, doc, caption

    @property
    def Hwnd(self):
        if self._hwnd is None:
            raise Com(-2147352570, "Unknown name.", None)
        return self._hwnd


def window(exe, hwnd, doc, caption=""):
    if exe == PPT:
        return PptWindow(hwnd, doc, caption)
    if exe == EXCEL:
        return types.SimpleNamespace(Hwnd=hwnd, Parent=doc, ActiveSheet=Doc("Sheet1"))
    return types.SimpleNamespace(Hwnd=hwnd, Document=doc)


class FakeWorld:
    def __init__(self, exe, wins, downloads, front_title=""):
        self.exe, self.downloads_dir, self.front_title = exe, downloads, front_title
        self.office = types.SimpleNamespace(Windows=wins, Ready=True)
        self.calls, self.com, self.asked = [], [], []
        self.error = self.no_office = None
        self.writes = b"%PDF-1.7"
        self.hold = None

    def foreground(self):
        return FRONT

    def pid_of(self, hwnd):
        return 7

    def exe_of(self, pid):
        return self.exe

    def title(self, hwnd):
        return self.front_title

    def com_start(self):
        self.com.append("start")

    def com_end(self):
        self.com.append("end")

    def running(self, progid):
        self.asked.append(progid)
        if self.no_office:
            raise self.no_office
        return self.office

    def call(self, obj, name, *args):
        self.calls.append((obj, name, args))
        if self.hold is not None:
            self.hold.wait(10)
        if self.error:
            raise self.error
        path = next(a for a in args if isinstance(a, str))
        if os.path.exists(path):
            raise AssertionError("written over a file")
        if self.writes is not None:
            with open(path, "wb") as f:
                f.write(self.writes)

    def downloads(self):
        return self.downloads_dir


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="office")
        self.addCleanup(tmp.cleanup)
        self.docs, self.down = os.path.join(tmp.name, "docs"), os.path.join(tmp.name, "Downloads")
        os.makedirs(self.docs)
        os.makedirs(self.down)
        self.hooks = types.SimpleNamespace(cancelled=lambda: False, show=mock.Mock())
        office.enable({}, hooks=self.hooks)
        self.addCleanup(office.stop)
        self.addCleanup(self.finished)

    def finished(self):
        """The export thread of this test has ended (the next test needs its place)."""
        self.assertTrue(office._making.acquire(timeout=10))
        office._making.release()

    def world(self, exe=WORD, name="Report.docx", path=None, hwnd=FRONT, wins=None, **kw):
        self.doc = Doc(name, self.docs if path is None else path)
        wins = [window(exe, 55, Doc("Other.docx", self.docs), "Other"),
                window(exe, hwnd, self.doc, "Report")] if wins is None else wins
        self.w = FakeWorld(exe, wins, self.down, **kw)
        p = mock.patch.object(office, "WORLD", self.w)
        p.start()
        self.addCleanup(p.stop)
        return self.w

    def say(self, text="save this as a PDF"):
        got = office.match(text)
        self.assertIsNotNone(got, text)
        self.assertEqual(got[0], "save_pdf")
        said = office.plan(*got).run()
        self.assertEqual(self.w.com, ["start", "end"])
        return said

    def made(self, folder):
        return sorted(os.listdir(folder))


class Words(Case):
    def test_taken(self):
        self.world()
        for text in ("Save this as a PDF.", "export this as a PDF", "Make this a PDF", "make this into a pdf",
                     "Hey Jarvis, save this document as a PDF please", "convert this file to PDF",
                     "save as PDF", "export to pdf", "Iska PDF bana do.", "isko PDF mein convert karo",
                     "is file ka pdf bana do"):
            got = office.match(text)
            self.assertIsNotNone(got, text)
            self.assertEqual(got[1], {"hwnd": FRONT, "exe": WORD, "whole": False}, text)

    def test_only_whole_requests(self):
        self.world()
        for text in ("save this as a PDF and mail it to Rohan", "I saved this as a PDF", "don't save this as a PDF",
                     "how do I save this as a PDF", "save this", "open the PDF", "summarize this PDF",
                     "make this shorter", "save this as a Word file", "iska matlab batao", ""):
            self.assertIsNone(office.match(text), text)

    def test_only_with_office_in_front(self):
        for exe in ("brave.exe", "notepad.exe", "outlook.exe", ""):
            self.world(exe)
            self.assertIsNone(office.match("save this as a PDF"), exe)

    def test_a_noun_of_another_program(self):
        self.world(EXCEL)
        self.assertIsNone(office.match("save this presentation as a PDF"))
        self.assertIsNotNone(office.match("save this sheet as a PDF"))

    def test_whole_workbook(self):
        self.world(EXCEL)
        for text, whole in (("save this as a PDF", False), ("save the whole workbook as a PDF", True),
                            ("export this workbook as a PDF", True), ("make the whole workbook a PDF", True),
                            ("save the whole file as a PDF", True), ("save the whole sheet as a PDF", False)):
            self.assertEqual(office.match(text)[1]["whole"], whole, text)

    def test_the_other_hearing(self):
        self.world()
        self.assertIsNone(office.match("save this as a PDF", "how was the party"))
        self.assertIsNotNone(office.match("save this as a PDF", "Save this as PDF."))

    def test_off(self):
        self.world()
        office.stop()
        self.assertIsNone(office.match("save this as a PDF"))


class Exports(Case):
    def test_word(self):
        self.world()
        said = self.say()
        path = os.path.join(self.docs, "Report.pdf")
        self.assertEqual(self.w.calls, [(self.doc, "ExportAsFixedFormat", (path, 17))])
        self.assertEqual(self.w.asked, ["Word.Application"])
        self.assertIn("Report.pdf", said)
        self.assertIn(self.docs, said)

    def test_excel_sheet_and_workbook(self):
        self.world(EXCEL, "Budget.xlsx")
        sheet = self.w.office.Windows[1].ActiveSheet
        self.say()
        self.assertEqual(self.w.calls, [(sheet, "ExportAsFixedFormat", (0, os.path.join(self.docs, "Budget.pdf")))])
        self.world(EXCEL, "Budget.xlsx")
        self.say("save the whole workbook as a PDF")
        self.assertEqual(self.w.calls,
                         [(self.doc, "ExportAsFixedFormat", (0, os.path.join(self.docs, "Budget (2).pdf")))])

    def test_powerpoint(self):
        self.world(PPT, "Deck.pptx")
        self.say()
        self.assertEqual(self.w.calls,
                         [(self.doc, "ExportAsFixedFormat", (os.path.join(self.docs, "Deck.pdf"), 2, 2))])

    def test_powerpoint_without_a_handle_goes_by_the_title(self):
        def wins(*captions):
            return [window(PPT, None, Doc(c, self.docs), c) for c in captions]
        self.world(PPT, wins=wins("Other.pptx", "Deck.pptx"), front_title="Deck.pptx - PowerPoint")
        self.assertIn("Saved Deck.pdf", self.say())
        for captions, title in ((("Deck.pptx",), "Deck.pptx - Protected View - PowerPoint"),
                                (("Deck.pptx",), "Sales.pptx - PowerPoint"),
                                (("Deck.pptx", "Deck.pptx"), "Deck.pptx - PowerPoint")):
            self.world(PPT, wins=wins(*captions), front_title=title)
            self.assertIn("can't reach", self.say())
            self.assertEqual(self.w.calls, [])

    def test_unsaved_goes_to_downloads(self):
        self.world(name="Document1", path="")
        self.assertIn(self.down, self.say())
        self.assertEqual(self.made(self.down), ["Document1.pdf"])

    def test_online_goes_to_downloads(self):
        self.world(name="Plan v1.2.docx", path="https://d.docs.live.net/abc/Docs")
        self.assertIn(self.down, self.say())
        self.assertEqual((self.made(self.down), self.made(self.docs)), (["Plan v1.2.pdf"], []))

    def test_name_taken(self):
        for name in ("Report.pdf", "Report (2).pdf"):
            with open(os.path.join(self.docs, name), "w") as f:
                f.write("his")
        self.world()
        self.assertIn("Report (3).pdf", self.say())
        for name in ("Report.pdf", "Report (2).pdf"):
            with open(os.path.join(self.docs, name)) as f:
                self.assertEqual(f.read(), "his")


class Says(Case):
    def test_no_document_has_the_front_window(self):
        for exe in (WORD, EXCEL, PPT):
            self.world(exe, hwnd=77)
            self.assertIn("Protected View", self.say())
            self.assertEqual(self.w.calls, [])

    def test_office_not_reachable(self):
        self.world()
        self.w.no_office = Com(-2147221021, "Operation unavailable", None)
        self.assertIn("can't reach", self.say())

    def test_a_cell_is_being_edited(self):
        self.world(EXCEL)
        self.w.office.Ready = False
        self.assertIn("being edited", self.say())
        self.assertEqual(self.w.calls, [])
        self.world(EXCEL)
        self.w.error = Com(-2146777998, None, None)            # 0x800AC472
        self.assertIn("being edited", self.say())

    def test_export_error(self):
        self.world()
        self.w.error = Com(-2147352567, "Exception occurred.", ("The disk is full.", "Word", None, 0, None))
        said = self.say()
        self.assertEqual(said, "Word couldn't make the PDF: The disk is full.")
        self.assertEqual(self.made(self.docs), [])

    def test_no_file_or_an_empty_one_is_no_success(self):
        for writes in (None, b""):
            self.world()
            self.w.writes = writes
            said = self.say()
            self.assertNotIn("Saved", said)
            self.assertIn("no PDF", said)

    def test_no_paid_second_try(self):
        from jarvis.tools import Failed
        self.world(hwnd=77)
        self.assertNotIsInstance(self.say(), Failed)


class Slow(Case):
    def start(self, **kw):
        self.world()
        self.w.hold = threading.Event()
        self.addCleanup(self.w.hold.set)
        shown = threading.Event()
        self.hooks.show.side_effect = lambda *a, **k: shown.set()
        with mock.patch.object(office, "WAIT_S", 0.05):
            first = office.plan(*office.match("save this as a PDF")).run()
        return first, shown

    def test_the_command_ends_and_the_box_tells_him_later(self):
        first, shown = self.start()
        self.assertIn("Word is still making", first)
        self.hooks.show.assert_not_called()
        again = office.plan(*office.match("save this as a PDF")).run()
        self.assertIn("still making the last PDF", again)
        self.w.hold.set()
        self.assertTrue(shown.wait(5))
        self.assertIn("Saved Report.pdf", self.hooks.show.call_args[0][0])
        self.assertEqual(self.w.com, ["start", "end"])
        self.assertEqual(len(self.w.calls), 1)
        self.w.hold = None
        self.assertIn("Report (2).pdf", office.plan(*office.match("save this as a PDF")).run())

    def test_stop_ends_the_wait_at_once(self):
        self.hooks.cancelled = lambda: True
        self.world()
        self.w.hold = threading.Event()
        self.addCleanup(self.w.hold.set)
        with mock.patch.object(office, "WAIT_S", 60):
            self.assertIn("Word is still making", office.plan(*office.match("save this as a PDF")).run())


class Wiring(Case):
    def test_registered(self):
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.office"], office.ACTIONS)
        self.assertGreater(extras.MODULES.index("office"), extras.MODULES.index("usefolder"))
        self.assertIn("save_pdf", learnlocal.NEVER_LOCAL)
        self.assertIn("save_pdf", selflearn.NEVER)
        self.assertIn("save_pdf", control_talk.TO_CLAUDE)
        self.assertIsNone(control_gate.tool("save_pdf", {}, feature=True))

    def test_the_app_takes_it_without_a_model(self):
        from test_screen_tiers import make_app
        for exe, ours in ((WORD, True), ("brave.exe", False)):
            self.world(exe)
            a, _ = make_app(("answer", {"text": "Hi."}))
            a.extras_on = True
            a._run_plan = mock.Mock(return_value="ok")
            a._pace = mock.Mock(return_value=(0, 0))
            a._note_start = a._ran = mock.Mock()
            a._resume_after = mock.Mock(return_value=False)
            a.control = None
            a.cfg["control_mode"] = {}
            entry = {}
            with mock.patch.object(extras, "_on", True):
                a._decide_and_act("save this as a PDF", 0, None, entry)
            self.assertEqual(entry.get("tool") == "save_pdf", ours, entry)
            self.assertEqual(a.brain.decide.called, not ours)


if __name__ == "__main__":
    unittest.main()
