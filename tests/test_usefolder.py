"""jarvis.usefolder: "use the Downloads folder" in a Save or Open window (2026-12-25). A fake
window, a temp folder tree and a made-up file index; no real window, key or drive is touched."""
import os
import re
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

from jarvis import extras, files, tools, usefolder
from jarvis.tools import Failed, Question

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from test_screen_tiers import make_app  # noqa: E402

DIALOG, BOX, BAR = 100, 105, 109
NAME = "report final.docx"


class FakeDialog:
    """A Save window as Windows builds it. Its default button goes to a folder named in the
    box; anything else in the box would SAVE, which must never happen."""

    def __init__(self, kind="save", name=NAME, how="ok", front=DIALOG):
        tree = {DIALOG: ("#32770", 0, 0), 110: ("Button", DIALOG, 1),
                106: ("WorkerW", DIALOG, 0), 107: ("Breadcrumb Parent", 106, 0),
                BAR: ("ToolbarWindow32", 107, 1001)}
        if kind == "save":
            tree.update({101: ("DUIViewWndClassName", DIALOG, 0), 102: ("DirectUIHWND", 101, 0),
                         103: ("FloatNotifySink", 102, 0), 104: ("ComboBox", 103, 0),
                         BOX: ("Edit", 104, 1001)})
        elif kind == "open":
            tree.update({103: ("ComboBoxEx32", DIALOG, 1148), 104: ("ComboBox", 103, 1148),
                         BOX: ("Edit", 104, 1148)})
        elif kind == "picker":
            tree.update({101: ("DUIViewWndClassName", DIALOG, 0), BOX: ("Edit", DIALOG, 1152)})
        elif kind == "message":                       # "Do you want to save changes?"
            tree.update({101: ("DirectUIHWND", DIALOG, 0)})
        elif kind == "other":
            tree[DIALOG] = ("Chrome_WidgetWin_1", 0, 0)
        self.tree, self.how, self.front = tree, how, front
        self.texts = {BOX: name, BAR: "Address: C:\\Apps\\somewhere"}
        self.saved, self.gone, self.went, self.pressed, self.writes = [], False, "", 0, []

    def foreground(self):
        return self.front

    def pid_of(self, hwnd):
        return 7 if hwnd == DIALOG else 8

    def class_name(self, hwnd):
        return self.tree.get(hwnd, ("", 0, 0))[0]

    def children(self, hwnd):
        return [h for h in self.tree if h != DIALOG] if hwnd == DIALOG else []

    def parent(self, hwnd):
        return self.tree[hwnd][1]

    def ctrl_id(self, hwnd):
        return self.tree[hwnd][2]

    def visible(self, hwnd):
        return True

    def usable(self, hwnd):
        return not self.gone

    def exists(self, hwnd):
        return not self.gone

    def text(self, hwnd):
        return self.texts.get(hwnd)

    def set_text(self, hwnd, text):
        if self.how == "refuses":
            return False
        self.texts[hwnd] = text
        self.writes.append(text)
        return True

    def press_default(self, dialog, box):
        if self.how == "no":
            return "no"
        self.pressed += 1
        if self.how == "busy":
            return "busy"
        typed = self.texts[box]
        if not (typed.endswith(os.sep) and os.path.isdir(typed)):
            self.saved.append(typed)
            self.gone = True
        elif self.how == "closes":
            self.gone = True
        elif self.how == "ignores":
            pass
        else:
            self.went = typed[:-1]
            self.texts[BAR] = "Address: " + (self.went if self.how != "elsewhere" else "C:\\Apps\\other")
            if self.how != "keeps":
                self.texts[box] = ""
        return "done"

    def sleep(self, s):
        pass


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="usefolder")
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        entries = []
        for rel in ("barplot", "Green Shelf", "one/Invoices", "two/Invoices", "Car Loan", "Jarvis"):
            p = os.path.join(self.root, *rel.split("/"))
            os.makedirs(p)
            entries.append((p, True, os.path.basename(p).lower(), 0.0))
        entries.append((os.path.join(self.root, "vanished"), True, "vanished", 0.0))
        self.index = files.FileIndex.__new__(files.FileIndex)
        self.index.entries, self.index._lock, self.index.building = entries, threading.Lock(), False
        self.memory = types.SimpleNamespace(place=lambda name: None)
        self.w = FakeDialog()
        for p in (mock.patch.object(usefolder, "WORLD", self.w),
                  # The temp folder sits under \Temp\, which the real search ranks out.
                  mock.patch.object(files, "NOISY", re.compile(r"(?!x)x")),
                  mock.patch.object(files, "drive_letters", lambda: ["C", "E"]),
                  mock.patch.object(tools, "windows_folder",
                                    lambda q: self.path("Jarvis") if q == "downloads" else None)):
            p.start()
            self.addCleanup(p.stop)
        usefolder.enable({}, tools=types.SimpleNamespace(files=self.index, memory=self.memory))
        self.addCleanup(usefolder.stop)

    def path(self, *rel):
        return os.path.join(self.root, *rel)

    def window(self, **kw):
        self.w = FakeDialog(**kw)
        p = mock.patch.object(usefolder, "WORLD", self.w)
        p.start()
        self.addCleanup(p.stop)
        return self.w

    def say(self, text, alt=None):
        got = usefolder.match(text, alt)
        self.assertIsNotNone(got, text)
        self.assertEqual(got[0], "dialog_folder")
        return usefolder.plan(*got).run()

    def assert_untouched(self):
        self.assertEqual((self.w.pressed, self.w.saved, self.w.writes), (0, [], []))
        self.assertEqual(self.w.texts[BOX], NAME)


class Words(Case):
    def test_taken(self):
        for text, name in (("Use the Downloads folder.", "downloads"),
                           ("Go to the barplot folder", "barplot"),
                           ("Hey Jarvis, go into my Green Shelf folder please", "green shelf"),
                           ("Save it in barplot", "barplot"),
                           ("save this file to the barplot folder", "barplot"),
                           ("Can you save in Green Shelf?", "green shelf"),
                           ("use the folder called barplot", "barplot"),
                           ("use the barplot folder in E drive", "barplot in e drive"),
                           ("Go to E drive.", "e drive"),
                           ("barplot folder mein save karo", "barplot"),
                           ("downloads folder use karo", "downloads")):
            got = usefolder.match(text)
            self.assertIsNotNone(got, text)
            self.assertEqual(got[1]["name"], name, text)

    def test_not_taken(self):
        for text in ("open the barplot folder", "open downloads", "switch to the downloads folder",
                     "use local hearing", "go to youtube", "go to new tab", "go to the second tab",
                     "save it", "save this in this folder", "save it in the same folder",
                     "save it in a new folder", "use this folder", "go to the parent folder",
                     "is folder mein save karo", "save it to watch later", "save this to memory",
                     "save that in my second brain", "don't use the barplot folder",
                     "go to the barplot folder and open the pdf", "delete the barplot folder",
                     "I will go to the barplot folder later", "use the barplot folder tomorrow"):
            self.assertIsNone(usefolder.match(text), text)

    def test_other_hearing(self):
        self.assertIsNone(usefolder.match("use the barplot folder", "how was the party"))
        self.assertEqual(usefolder.match("use the barplot folder", "use the bar plot folder")[1]["alt"],
                         "bar plot")


class OnlyAFileWindow(Case):
    def test_save_and_open(self):
        for kind in ("save", "open"):
            self.window(kind=kind)
            self.assertIsNotNone(usefolder.match("use the barplot folder"), kind)

    def test_everything_else_falls_through(self):
        for kw in ({"kind": "picker"}, {"kind": "message"}, {"kind": "other"}, {"front": 0}):
            self.window(**kw)
            self.assertIsNone(usefolder.match("use the barplot folder"), kw)
            self.assertIsNone(usefolder.match("go to the barplot folder"), kw)

    def test_window_not_asked_for_other_words(self):
        self.w.foreground = mock.Mock(side_effect=AssertionError("looked"))
        self.assertIsNone(usefolder.match("play some music"))

    def test_off(self):
        usefolder.stop()
        self.assertIsNone(usefolder.match("use the barplot folder"))


class Moving(Case):
    def test_goes_and_the_name_comes_back(self):
        for kind, how, name in (("save", "ok", NAME), ("save", "keeps", NAME), ("open", "ok", ""),
                                ("save", "ok", "my  file (2).pdf ")):
            w = self.window(kind=kind, how=how, name=name)
            out = self.say("use the barplot folder")
            self.assertNotIsInstance(out, Failed, out)
            self.assertEqual(out, f"In {self.path('barplot')}. Save or Open is yours.")
            self.assertEqual((w.went, w.texts[BOX], w.pressed, w.saved),
                             (self.path("barplot"), name, 1, []), (kind, how))

    def test_two_folders_ask_never_guess(self):
        out = self.say("use the invoices folder")
        self.assertIsInstance(out, Question)
        self.assert_untouched()
        for p in (self.path("one", "Invoices"), self.path("two", "Invoices")):
            self.assertIn(p, out.text)
        self.assertIsNone(out.on_answer("play some music"))
        self.assertIsNone(out.on_answer("seven"))
        self.assertEqual(out.on_answer("never mind"), "Okay, I left the window as it is.")
        self.assert_untouched()
        second = out.text.split("\n2. ")[1].split("\n")[0]
        self.assertEqual(out.on_answer("the second one"),
                         f"In {second}. Save or Open is yours.")
        self.assertEqual((self.w.went, self.w.texts[BOX], self.w.saved), (second, NAME, []))

    def test_answer_after_he_left_the_window(self):
        out = self.say("use the invoices folder")
        self.w.front = 555
        self.assertEqual(out.on_answer("1"), usefolder.GONE)
        self.assert_untouched()

    def test_other_hearing_names_another_folder(self):
        out = self.say("use the barplot folder", "use the green shelf folder")
        self.assertIsInstance(out, Question)
        self.assert_untouched()

    def test_other_hearing_has_the_name_right(self):
        out = self.say("use the bar plat folder", "use the barplot folder")
        self.assertNotIsInstance(out, Failed)
        self.assertEqual(self.w.went, self.path("barplot"))

    def test_no_such_folder(self):
        for said in ("use the nothing folder", "use the vanished folder"):
            out = self.say(said)
            self.assertIsInstance(out, Failed)
            self.assertIn("couldn't find", out)
        self.assertIn("isn't there", usefolder.move(DIALOG, 7, self.path("vanished")))
        self.assert_untouched()

    def test_no_such_drive(self):
        out = self.say("go to F drive")
        self.assertIn("There's no F drive", out)
        self.assert_untouched()

    def test_front_changed_before_it_ran(self):
        got = usefolder.match("use the barplot folder")
        self.w.front = 555
        self.assertEqual(usefolder.plan(*got).run(), usefolder.GONE)
        self.assert_untouched()

    def test_box_will_not_take_it(self):
        w = self.window(how="refuses")
        self.assertIsInstance(self.say("use the barplot folder"), Failed)
        self.assertEqual((w.pressed, w.texts[BOX]), (0, NAME))

    def test_never_told_unless_the_box_is_exactly_the_folder(self):
        real = self.w.set_text
        self.w.set_text = lambda h, t: real(h, t[:-3] if t.endswith(os.sep) else t)
        self.assertIsInstance(self.say("use the barplot folder"), Failed)
        self.assertEqual((self.w.pressed, self.w.texts[BOX]), (0, NAME))

    def test_terminate_before_the_button(self):
        usefolder.enable({}, hooks=types.SimpleNamespace(cancelled=lambda: True),
                         tools=types.SimpleNamespace(files=self.index, memory=self.memory))
        self.assertIsInstance(self.say("use the barplot folder"), Failed)
        self.assertEqual((self.w.pressed, self.w.texts[BOX]), (0, NAME))

    def test_no_button(self):
        w = self.window(how="no")
        self.assertIn("didn't move", self.say("use the barplot folder"))
        self.assertEqual(w.texts[BOX], NAME)

    def test_no_answer_keeps_the_path_in_the_box(self):
        # The press may still be waiting: the old name in the box would then be saved.
        w = self.window(how="busy")
        out = self.say("use the barplot folder")
        self.assertIsInstance(out, Failed)
        self.assertEqual(w.texts[BOX], self.path("barplot") + os.sep)
        self.assertIn(NAME, out)

    def test_honest_when_it_did_not_move(self):
        for how in ("ignores", "elsewhere"):
            w = self.window(how=how)
            out = self.say("use the barplot folder")
            self.assertIsInstance(out, Failed, how)
            self.assertIn("can't see that it went there", out)
            self.assertEqual(w.texts[BOX], NAME, how)

    def test_window_gone(self):
        self.window(how="closes")
        out = self.say("use the barplot folder")
        self.assertIsInstance(out, Failed)
        self.assertIn("window closed", out)


class ThroughTheApp(Case):
    def run_words(self, text):
        a, _ = make_app()
        a.extras_on = True
        a._run_plan = mock.Mock(return_value="ok")
        a._pace = mock.Mock(return_value=(0, 0))
        a._note_start = a._ran = mock.Mock()
        a._resume_after = mock.Mock(return_value=False)
        a.control = None
        a.cfg["control_mode"] = {}
        entry = {}
        with mock.patch.object(extras, "_on", True):
            a._decide_and_act(text, 0, None, entry)
        return entry, a

    def test_with_the_window_no_model(self):
        entry, a = self.run_words("go to the barplot folder")
        self.assertEqual(entry.get("tool"), "dialog_folder", entry)
        a.brain.decide.assert_not_called()

    def test_without_it_the_words_go_on_as_before(self):
        self.window(kind="other")
        entry, a = self.run_words("go to the barplot folder")
        self.assertNotEqual(entry.get("tool"), "dialog_folder", entry)

    def test_never_learnt_and_allowed_in_control_mode(self):
        from jarvis import control_gate, learnlocal
        self.assertIn("dialog_folder", learnlocal.NEVER_LOCAL)
        self.assertIsNone(control_gate.tool("dialog_folder", {}, feature=True))


if __name__ == "__main__":
    unittest.main()
