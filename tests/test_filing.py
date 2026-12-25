"""jarvis.filing: "move my last download to the Valuation folder" (2026-12-25). Everything is in
a temporary folder and the folder window is made up: his real Downloads is never read."""
import ctypes
import os
import re
import tempfile
import threading
import types
import unittest
from unittest import mock

from jarvis import control_gate, control_talk, extras, filing, files, learnlocal, selflearn, stage, \
    tools, usefolder
from jarvis.tools import Failed, Question

BACK = ("move_windows", {"which": "back"})
WINDOWS_FOLDER = tools.windows_folder       # before any test replaces it


class FakeWindows:
    def __init__(self, root):
        self.root, self.front, self.chosen, self.copies = root, 0, [], 0
        self.short, self.during = False, lambda src: None

    def downloads(self):
        return self.root

    def front_folder(self):
        return self.front

    def selected_files(self, hwnd):
        return self.chosen

    hold = filing.World.hold                 # the real one, on files in the temporary folder

    def copy(self, src, dst):
        self.copies += 1
        self.during(src)
        with open(src, "rb") as f, open(dst, "xb") as g:
            g.write(f.read()[1:] if self.short else f.read())
        st = os.stat(src)
        os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
        return dst


class writer:
    """A program that writes the file and shares it for everything, deleting too."""

    def __init__(self, path):
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = ctypes.c_void_p
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        self.h = k.CreateFileW(path, 0x40000000, 7, None, 3, 0x80, None)
        if self.h == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.k.CloseHandle(self.h)


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="filing")
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        entries = []
        for rel in ("Downloads", "Valuation", "one/Invoices", "two/Invoices", "Evaluation",
                    "Bankruptcy case"):
            p = self.path(*rel.split("/"))
            os.makedirs(p)
            entries.append((p, True, os.path.basename(p).lower(), 0.0))
        index = files.FileIndex.__new__(files.FileIndex)
        index.entries, index._lock, index.building = entries, threading.Lock(), False
        self.w = FakeWindows(self.path("Downloads"))
        self.app = types.SimpleNamespace(_last_cmd=None, control=None, _ran=self.ran)
        for p in (mock.patch.object(filing, "WORLD", self.w),
                  # The temp folder sits under \Temp\, which the real search ranks out.
                  mock.patch.object(files, "NOISY", re.compile(r"(?!x)x")),
                  mock.patch.object(files, "drive_letters", lambda: ["C", "E"]),
                  mock.patch.object(tools, "windows_folder", lambda q: None)):
            p.start()
            self.addCleanup(p.stop)
        hooks = types.SimpleNamespace(app=self.app, cancelled=lambda: False)
        usefolder.enable({}, tools=types.SimpleNamespace(
            files=index, memory=types.SimpleNamespace(place=lambda name: None)))
        stage.enable({}, hooks)
        filing.enable({}, hooks)
        for m in (usefolder, stage, filing):
            self.addCleanup(m.stop)
        self.age = 0

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def file(self, name, folder="Downloads", text="hello", modified=None):
        """A file; each one is newer than the one before it."""
        p = self.path(folder, name)
        with open(p, "w") as f:
            f.write(text)
        self.age += 10
        at = os.stat(p).st_ctime + self.age if modified is None else modified
        os.utime(p, (at, at))
        return p

    def ran(self, text, name, args, meta=None, did=None):
        self.app._last_cmd = {"tool": name, "args": args, "at": stage.WORLD.clock()}

    def say(self, text, alt=None):
        got = filing.match(text, alt)
        self.assertTrue(got, text)
        out = filing.plan(*got).run()
        self.assertNotIsInstance(out, Failed)          # that would send Claude to try another way
        if not isinstance(out, Question):
            self.ran(text, *got)
        return out

    def undo(self):
        self.assertEqual(stage.match("undo that"), BACK)
        return stage.plan(*BACK).run()

    def here(self, *parts):
        self.assertTrue(os.path.isfile(self.path(*parts)), parts)

    def gone(self, *parts):
        self.assertFalse(os.path.lexists(self.path(*parts)), parts)


class Words(Case):
    def test_whole_requests(self):
        for text, what, kind, folder in (
                ("Move my last download to the Valuation folder.", "latest", "", "valuation"),
                ("move my last PDF to the Valuation folder", "latest", "pdf", "valuation"),
                ("Hey Jarvis, can you move the latest downloaded file into my Valuation folder please",
                 "latest", "", "valuation"),
                ("move the pdf I just downloaded to the Green Shelf folder", "latest", "pdf", "green shelf"),
                ("put my last excel file in the Valuation folder", "latest", "excel", "valuation"),
                ("shift my last download to the folder called Valuation", "latest", "", "valuation"),
                ("last download Valuation folder mein daal do", "latest", "", "valuation"),
                ("meri last pdf ko Valuation folder me move kar do", "latest", "pdf", "valuation"),
                ("move this file to the Valuation folder", "selected", "", "valuation"),
                ("is file ko Valuation folder mein daalo", "selected", "", "valuation"),
                ("ye file Valuation folder mein rakh do", "selected", "", "valuation")):
            self.w.front = 5
            self.assertEqual(filing.match(text), ("move_file", {"what": what, "kind": kind,
                                                                "folder": folder}), text)

    def test_other_words_are_left_alone(self):
        self.w.front = 5
        for text in ("move this to the third monitor", "move my last download", "move this file",
                     "don't move my last download to the Valuation folder",
                     "I moved my last download to the Valuation folder",
                     "move my last download to the Valuation folder and open it",
                     "move all my downloads to the Valuation folder", "move this folder to the Valuation folder",
                     "move the last file to the Valuation folder", "move this file to this folder",
                     "move this file to the trash", "move this email to the Valuation folder",
                     "copy my last download to the Valuation folder", "use the Valuation folder",
                     "delete my last download"):
            self.assertIsNone(filing.match(text), text)

    def test_two_hearings(self):
        a = "move my last download to the Valuation folder"
        self.assertEqual(filing.match(a, "move my last download to the Evaluation folder")[1]["alt"],
                         "evaluation")
        self.assertIs(filing.match(a, "move my last PDF to the Valuation folder"), False)
        self.assertIsNone(filing.match(a, "how was the party"))

    def test_this_file_needs_a_folder_window(self):
        self.assertIsNone(filing.match("move this file to the Valuation folder"))
        self.assertIsNotNone(filing.match("move my last download to the Valuation folder"))

    def test_off(self):
        filing.stop()
        self.assertIsNone(filing.match("move my last download to the Valuation folder"))


class OwnFolders(Case):
    """2026-12-25: Windows' own folders by their bare names, where Windows says they are."""

    def windows(self, **places):
        for p in (mock.patch.object(tools, "windows_folder", WINDOWS_FOLDER),
                  mock.patch.object(tools, "known_folder", lambda name: places.get(name, ""))):
            p.start()
            self.addCleanup(p.stop)

    def test_the_word_folder_may_be_left_out(self):
        self.w.front = 5
        for text, folder in (("move my last download to documents", "documents"),
                             ("move my last download to the documents folder", "documents"),
                             ("put my last download in documents", "documents"),
                             ("move this file to my desktop", "desktop"),
                             ("move my last picture to pictures", "pictures"),
                             ("put my last download in music", "music"),
                             ("send my last video to videos", "videos"),
                             ("is file ko desktop par rakh do", "desktop")):
            got = filing.match(text)
            self.assertTrue(got, text)
            self.assertEqual(got[1]["folder"], folder, text)
        self.assertIsNone(filing.match("move my last download to valuation"))

    def test_it_goes_where_windows_says(self):
        there = self.path("OneDrive", "Documents")
        os.makedirs(there)
        self.windows(Documents=there)
        self.file("a.pdf")
        out = self.say("put my last download in documents")
        self.assertEqual(out, f"Moved a.pdf to {there}. Say undo to put it back.")
        self.here("OneDrive", "Documents", "a.pdf")

    def test_never_guessed(self):
        self.windows()
        os.makedirs(self.path("Documents"))
        with mock.patch.object(tools.os.path, "expanduser", return_value=self.root):
            self.assertIsNone(tools.windows_folder("documents"))
        self.file("a.pdf")
        self.assertIn("couldn't find", self.say("move my last download to documents"))
        self.here("Downloads", "a.pdf")


class Latest(Case):
    def test_the_newest_goes(self):
        self.file("old.pdf")
        self.file("new.docx")
        os.makedirs(self.path("Downloads", "a newer folder"))
        out = self.say("move my last download to the Valuation folder")
        self.assertEqual(out, f"Moved new.docx to {self.path('Valuation')}. Say undo to put it back.")
        self.here("Valuation", "new.docx")
        self.gone("Downloads", "new.docx")
        self.here("Downloads", "old.pdf")

    def test_created_counts_when_the_file_says_it_is_old(self):
        self.file("first.pdf", modified=1_000_000_000)
        self.file("second.pdf", modified=900_000_000)     # downloaded now, written long ago
        real = os.stat

        def stat(p, *a, **k):
            st = real(p, *a, **k)
            born = {"first.pdf": 1_100_000_000, "second.pdf": 1_200_000_000}.get(os.path.basename(str(p)))
            return st if born is None else types.SimpleNamespace(
                st_mode=st.st_mode, st_mtime=st.st_mtime, st_ctime=born, st_birthtime=born, st_file_attributes=0)
        with mock.patch.object(filing.os, "stat", stat):
            self.assertEqual(filing._latest(""), (self.path("Downloads", "second.pdf"), ""))

    def test_kind(self):
        self.file("a.pdf")
        self.file("b.PDF")
        self.file("c.docx")
        self.say("move my last PDF to the Valuation folder")
        self.here("Valuation", "b.PDF")
        self.here("Downloads", "c.docx")
        self.assertIn("no video file", self.say("move my last video to the Valuation folder"))

    def test_unfinished(self):
        self.file("a.pdf")
        for name in ("film.mkv.crdownload", "x.pdf.part", "y.TMP", "Unconfirmed 12.crdownload",
                     "film.mkv.!qB", "y.pdf.opdownload", "z.pdf.aria2"):
            p = self.file(name)
            self.assertIn("isn't finished yet", self.say("move my last download to the Valuation folder"))
            pdf = filing._latest("pdf")
            self.assertEqual(bool(pdf[0]), name.startswith("film"), name)      # a film is no PDF
            os.remove(p)
        self.assertEqual(os.listdir(self.path("Valuation")), [])

    def test_unfinished_by_the_file_beside_it(self):
        p = self.file("disc.iso")
        helper = self.file("disc.iso.aria2", modified=1_000_000_000)
        self.assertIn("isn't finished yet", self.say("move my last download to the Valuation folder"))
        self.w.front, self.w.chosen = 5, [p]
        self.assertIn("isn't finished", self.say("move this file to the Valuation folder"))
        os.remove(helper)
        self.assertIn("Moved disc.iso", self.say("move my last download to the Valuation folder"))

    def test_empty(self):
        self.assertIn("There is no file", self.say("move my last download to the Valuation folder"))


class Selected(Case):
    SAY = "move this file to the Valuation folder"

    def setUp(self):
        super().setUp()
        self.w.front = 5

    def test_one(self):
        self.w.chosen = [self.file("a.pdf", "Evaluation")]
        self.assertIn("Moved a.pdf", self.say(self.SAY))
        self.here("Valuation", "a.pdf")

    def test_none_two_unreadable_and_a_folder(self):
        a, b = self.file("a.pdf"), self.file("b.pdf")
        for chosen, said in (([], "Nothing is selected"), ([a, b], "2 items"), (None, "couldn't read"),
                             ([self.path("Evaluation")], "is a folder"), (["::{0000}"], "isn't a file")):
            self.w.chosen = chosen
            self.assertIn(said, self.say(self.SAY))
        self.w.chosen = [self.file("c.docx")]
        self.assertIn("not a pdf", self.say("move this pdf to the Valuation folder"))
        self.assertEqual(os.listdir(self.path("Valuation")), [])

    def test_the_window_went_away(self):
        self.w.chosen = [self.file("a.pdf")]
        got = filing.match(self.SAY)
        self.w.front = 0
        self.assertIn("no folder window", filing.plan(*got).run())
        self.here("Downloads", "a.pdf")


class Refused(Case):
    SAY = "move my last download to the Valuation folder"

    def test_programs(self):
        for name in ("setup.exe", "run.bat", "link.lnk", "photo\u202egpj.exe"):
            p = self.file(name)
            self.assertIn("is a program or a shortcut", self.say(self.SAY), name)
            os.remove(p)

    def test_locked(self):
        with open(self.file("a.pdf")):
            self.assertIn("open in another program", self.say(self.SAY))
        self.here("Downloads", "a.pdf")
        self.gone("Valuation", "a.pdf")

    def test_a_program_still_writes_it_and_shares_everything(self):
        # The reviewer's case: the rename check alone passes this.
        p = self.file("a.pdf")
        with writer(p):
            os.rename(p, p)
            self.assertIn("open in another program", self.say(self.SAY))
        self.here("Downloads", "a.pdf")
        self.gone("Valuation", "a.pdf")
        self.assertIn("Moved a.pdf", self.say(self.SAY))

    def test_name_taken(self):
        self.file("a.pdf", "Valuation", text="his own")
        self.file("a.pdf")
        self.assertIn("already has a a.pdf", self.say(self.SAY))
        with open(self.path("Valuation", "a.pdf")) as f:
            self.assertEqual(f.read(), "his own")
        self.here("Downloads", "a.pdf")

    def test_name_taken_at_the_last_moment(self):
        src, dst = self.file("a.pdf"), self.file("a.pdf", "Valuation", text="his own")
        self.assertIn("still in its old place", filing._shift(src, dst))
        with open(dst) as f:
            self.assertEqual(f.read(), "his own")
        self.here("Downloads", "a.pdf")

    def test_already_there_and_no_such_folder(self):
        self.file("a.pdf")
        self.assertIn("already in", self.say("move my last download to the Downloads folder"))
        self.assertIn("couldn't find a folder", self.say("move my last download to the Zebra folder"))
        self.here("Downloads", "a.pdf")

    def test_stopped(self):
        self.file("a.pdf")
        filing.enable({}, types.SimpleNamespace(cancelled=lambda: True))
        self.assertIn("Stopped", self.say(self.SAY))
        self.here("Downloads", "a.pdf")


class OtherDrive(Case):
    """The rename that Windows refuses between drives, so shutil.move copies."""

    def setUp(self):
        super().setUp()
        real = os.rename

        def rename(a, b, **k):
            if a != b:
                raise OSError(18, "another drive")
            return real(a, b, **k)
        p = mock.patch.object(os, "rename", rename)
        p.start()
        self.addCleanup(p.stop)

    def test_moves_and_comes_back(self):
        self.file("a.pdf")
        self.assertIn("Moved a.pdf", self.say(Refused.SAY))
        self.here("Valuation", "a.pdf")
        self.gone("Downloads", "a.pdf")
        self.assertIn("Put a.pdf back", self.undo())
        self.here("Downloads", "a.pdf")
        self.gone("Valuation", "a.pdf")
        self.assertEqual(self.w.copies, 2)

    def test_still_written_between_drives(self):
        p = self.file("a.pdf")
        with writer(p):
            self.assertIn("open in another program", self.say(Refused.SAY))
        self.here("Downloads", "a.pdf")
        self.assertEqual((os.listdir(self.path("Valuation")), self.w.copies), ([], 0))

    def test_no_writer_can_start_during_the_copy(self):
        p, tried = self.file("a.pdf"), []

        def during(src):
            try:
                with writer(src):
                    tried.append("wrote")
            except OSError:
                tried.append("refused")
        self.w.during = during
        self.say(Refused.SAY)
        self.assertEqual(tried, ["refused"])
        self.here("Valuation", "a.pdf")

    def test_an_original_that_changed_is_kept(self):
        self.file("a.pdf")
        self.w.during = lambda src: os.utime(src, (1, 1))
        self.assertIn("still in its old place", self.say(Refused.SAY))
        self.here("Downloads", "a.pdf")
        self.gone("Valuation", "a.pdf")

    def test_a_short_copy_keeps_the_original(self):
        self.file("a.pdf")
        self.w.short = True
        self.assertIn("still in its old place", self.say(Refused.SAY))
        self.here("Downloads", "a.pdf")
        self.gone("Valuation", "a.pdf")

    def test_windows_own_copy_never_overwrites(self):
        a, b = self.file("a.pdf"), self.file("b.pdf", text="his own")
        world = filing.World()
        with self.assertRaises(OSError):
            world.copy(a, b)
        with open(b) as f:
            self.assertEqual(f.read(), "his own")
        world.copy(a, self.path("Valuation", "a.pdf"))
        self.assertEqual(os.stat(a).st_mtime_ns, os.stat(self.path("Valuation", "a.pdf")).st_mtime_ns)


class TwoFolders(Case):
    SAY = "move my last download to the Invoices folder"

    def test_listed_then_picked_then_undone(self):
        self.file("a.pdf")
        out = self.say(self.SAY)
        self.assertIsInstance(out, Question)
        self.assertIn(self.path("one", "Invoices"), out.text)
        self.assertIn(self.path("two", "Invoices"), out.text)
        self.here("Downloads", "a.pdf")
        self.assertIsNone(out.on_answer("what is the weather"))
        picked = re.search(r"^2\. (.+)$", out.text, re.M)[1]
        self.assertIn(f"Moved a.pdf to {picked}", out.on_answer("the second one"))
        self.assertTrue(os.path.isfile(os.path.join(picked, "a.pdf")))
        self.undo()
        self.here("Downloads", "a.pdf")

    def test_cancel(self):
        self.file("a.pdf")
        self.assertIn("moved nothing", self.say(self.SAY).on_answer("cancel"))
        self.here("Downloads", "a.pdf")

    def test_two_hearings_two_folders(self):
        self.file("a.pdf")
        out = self.say("move my last download to the Valuation folder",
                       "move my last download to the Evaluation folder")
        self.assertIsInstance(out, Question)


class NotExact(Case):
    SAY = "move my last download to the Bank folder"

    def test_asks_then_yes(self):
        self.file("a.pdf")
        out = self.say(self.SAY)
        self.assertIsInstance(out, Question)
        self.assertIn(self.path("Bankruptcy case"), out.text)
        self.here("Downloads", "a.pdf")
        self.assertIsNone(out.on_answer("what is the weather"))
        self.assertIn("Moved a.pdf", out.on_answer("Yes, do it."))
        self.here("Bankruptcy case", "a.pdf")

    def test_no(self):
        self.file("a.pdf")
        for text in ("No.", "no, not that one", "don't move it"):
            self.assertIn("moved nothing", self.say(self.SAY).on_answer(text), text)
        self.assertIsNone(self.say(self.SAY).on_answer("no, open YouTube"))     # a new command
        self.here("Downloads", "a.pdf")

    def test_a_saved_place(self):
        self.file("a.pdf")
        there = self.path("Bankruptcy case")
        for key, kind in (("bankruptcy", Question), ("bank", str)):       # memory.place is fuzzy too
            with mock.patch.object(usefolder, "_memory", types.SimpleNamespace(
                    place=lambda name: there, data={"places": {key: there}})):
                self.assertIsInstance(self.say(self.SAY), kind, key)


class Undo(Case):
    SAY = "move my last download to the Valuation folder"

    def test_undo(self):
        self.file("a.pdf")
        self.say(self.SAY)
        self.assertEqual(self.undo(), f"Put a.pdf back in {self.path('Downloads')}.")
        self.here("Downloads", "a.pdf")
        self.gone("Valuation", "a.pdf")

    def test_undo_after_an_edit(self):
        self.file("a.pdf")
        self.say(self.SAY)
        self.file("a.pdf", "Valuation", text="edited since")
        self.assertIn("changed since", self.undo())
        self.here("Valuation", "a.pdf")
        self.gone("Downloads", "a.pdf")

    def test_undo_with_the_old_place_taken(self):
        self.file("a.pdf")
        self.say(self.SAY)
        self.file("a.pdf", text="a new one")
        self.assertIn("left it alone", self.undo())
        with open(self.path("Downloads", "a.pdf")) as f:
            self.assertEqual(f.read(), "a new one")

    def test_a_refused_move_is_not_undone_as_the_one_before(self):
        self.file("a.pdf")
        self.say(self.SAY)
        self.file("setup.exe")
        self.say(self.SAY)
        self.assertIsNone(stage.match("undo that"))
        self.here("Valuation", "a.pdf")


class Tabs(unittest.TestCase):
    """The tabs of one folder window share its number: only the one its title names counts."""

    def chosen(self, title, *tabs):
        def tab(name, *paths):
            items = types.SimpleNamespace(Count=len(paths), Item=lambda i: types.SimpleNamespace(Path=paths[i]))
            return types.SimpleNamespace(HWND=5, LocationName=name, Document=types.SimpleNamespace(
                SelectedItems=lambda: items))
        shell = types.SimpleNamespace(Windows=lambda: [tab(*t) for t in tabs])
        world = filing.World()
        with mock.patch.object(world, "title", lambda hwnd: title):
            return world._selected(types.SimpleNamespace(CreateObject=lambda *a, **k: shell), 5)

    def test_tabs(self):
        a, b = ("Downloads", "C:\\d\\a.pdf"), ("Work", "C:\\w\\b.pdf")
        self.assertEqual(self.chosen("anything", a), ["C:\\d\\a.pdf"])
        self.assertEqual(self.chosen("Work and 1 more tab - File Explorer", a, b), ["C:\\w\\b.pdf"])
        self.assertIsNone(self.chosen("C:\\w", a, b))
        self.assertIsNone(self.chosen("Work - File Explorer", b, b))
        self.assertIsNone(self.chosen("Work - File Explorer"))


class Lists(unittest.TestCase):
    def test_registered(self):
        self.assertLess(extras.MODULES.index("usefolder"), extras.MODULES.index("filing"))
        self.assertIn("move_file", learnlocal.NEVER_LOCAL)
        self.assertIn("move_file", selflearn.NEVER)
        self.assertIn("move_file", control_talk.TO_CLAUDE)
        self.assertEqual(control_gate.TOOLS["move_file"], control_gate.UNDOABLE)

    def test_no_tool_of_claudes(self):
        self.assertNotIn("move_file", {s["name"] for s in tools.SPECS})


if __name__ == "__main__":
    unittest.main()
