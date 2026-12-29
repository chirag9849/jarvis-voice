"""jarvis/control_world.py on a made-up PC (tests/fake_world.py), and the pure parts of
control_pc.py. No real window, file outside a temporary folder, or key press."""
import copy
import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import control_see, control_world as cw
from jarvis.control_parts import Said
from tests import fake_world


def said(text, *before, **kw):
    return Said(text, texts=tuple(before), **kw)


def brave(n, showing=1, site=None):
    return {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Tab", "front": True}],
            "tabs": [{"id": f"t{i}", "win": "w1", "pos": i, "site": site or f"site{i}.com",
                      "title": f"Page number {i} with quite a long title about something",
                      "showing": i == showing} for i in range(1, n + 1)]}


YT = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Gmail", "front": True},
                  {"id": "w2", "exe": "winword.exe", "title": "Budget 2027.docx - Word", "saved": False},
                  {"id": "w3", "exe": "notepad.exe", "title": "todo - Notepad"}],
      "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "youtube", "title": "Cricket"},
               {"id": "t2", "win": "w1", "pos": 2, "site": "gmail", "title": "Inbox", "showing": True},
               {"id": "t3", "win": "w1", "pos": 3, "site": "youtube", "title": "Lo-fi"},
               {"id": "t4", "win": "w1", "pos": 4, "site": "youtube", "title": "News"}]}


class Base(unittest.TestCase):
    pass


    def make(self, world):
        self.world, self.pc = fake_world.make(copy.deepcopy(world))
        self.world.snapshot()

    def do(self, name, args, words="", *before, cancel=None):
        return self.world.run(name, args, said(words, *before), cancel)

    def ids(self):
        s = self.world.snapshot()
        return {x.id for x in [*s.windows, *s.tabs]}


class WhatClaudeReads(Base):
    pass


    def test_tabs_in_their_real_order_with_their_count(self):
        self.make(YT)
        text = self.world.snapshot().text()
        for part in ("YouTube 1 of 3", "YouTube 2 of 3", "YouTube 3 of 3"):
            self.assertIn(part, text)
        self.assertLess(text.index("t1"), text.index("t3"))
        s = self.world.snapshot()
        self.assertEqual((s.front, s.showing), ("w1", "t2"))

CODES = {"windows": [
    {"id": "w1", "exe": "brave.exe", "title": "482913 is your code - Gmail - Brave", "front": True},
    {"id": "w2", "exe": "phoneexperiencehost.exe", "title": "Asha Verma: 7734 for the locker - Phone Link"},
    {"id": "w3", "exe": "notepad.exe", "title": "password: hunter2zebra - Notepad", "saved": False},
    {"id": "w4", "exe": "winword.exe", "title": "Letter 2027.docx - Word"},
    {"id": "w5", "exe": "msedge.exe", "title": "Gifts for Nisha - [InPrivate] - Microsoft Edge"},
    {"id": "w6", "exe": "msedge.exe", "title": "Your OTP is 553107 - Outlook - Microsoft Edge"},
    {"id": "w7", "exe": "shellexperiencehost.exe", "title": "New notification from Bank: 661204"}],
    "tabs": [
    {"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "482913 is your code - Gmail", "showing": True},
    {"id": "t2", "win": "w1", "pos": 2, "site": "whatsapp", "title": "(3) Kabir: 90417 for the gate - WhatsApp"},
    {"id": "t3", "win": "w1", "pos": 3, "site": "youtube", "title": "Best songs of 1998"},
    {"id": "t4", "win": "w1", "pos": 4, "site": "", "title": "Messages for web: 30655 from Asha"}]}
SECRETS = ("482913", "7734", "hunter2zebra", "553107", "661204", "90417", "30655", "Nisha")


class TitlesWithSecrets(Base):
    """A title is words from outside: no code in one reaches Claude, a line or the log."""

    def clean(self, *texts):
        for text in texts:
            for x in SECRETS:
                self.assertNotIn(x, str(text))


    def test_a_store_app_is_called_by_its_title(self):
        w = cw.Win(1, 1, "applicationframehost.exe", "WhatsApp: 90417 is the gate", "WhatsApp: 90417 is the gate")
        self.clean(cw.label(w), cw.State(windows=[w])._win_line(w, 60))
        self.assertIn("WhatsApp", cw.label(w))

    def test_no_title_rather_than_a_raw_one(self):
        cw._seen.cache_clear()
        with mock.patch.object(control_see, "Hide", side_effect=RuntimeError("482913")), \
                self.assertLogs("jarvis.control_world", "INFO") as got:
            line = cw.label(cw.Tab(1, "482913 is your code - Gmail", "gmail", "Gmail"))
        cw._seen.cache_clear()
        self.clean(line, *got.output)

    def test_what_plays(self):
        s = cw.State(slow=cw.Slow(playing=["Chrome (482913 is your code)"], paused=["Chrome (Your OTP is 553107)"]))
        self.clean(s.text())


class Ids(Base):
    pass


    def test_without_runtime_ids_the_others_keep_theirs(self):
        self.make(YT)
        self.pc.no_rids = True
        before = {t.title: t.id for t in self.world.snapshot().tabs}
        self.pc.he("close", next(t.id for t in self.pc.tabs if t.title == "Inbox"))
        after = {t.title: t.id for t in self.world.snapshot().tabs}
        self.assertEqual({k: v for k, v in before.items() if k != "Inbox"}, after)

    def test_same_titles_without_runtime_ids_are_two_tabs(self):
        w = brave(3, site="youtube")
        for t in w["tabs"]:
            t["title"] = "New Tab"
        self.make(w)
        self.pc.no_rids = True
        self.assertEqual(len({t.id for t in self.world.snapshot().tabs}), 3)


def many(*more, front="w1", unsaved=()):
    """Four Word windows, three Notepads, two Excels, one Paint."""
    names = [("winword.exe", f"{n}.docx - Word") for n in ("Budget", "Letter", "Report", "Speech")] + \
        [("notepad.exe", f"{n} - Notepad") for n in ("todo", "ideas", "songs")] + \
        [("excel.exe", f"{n}.xlsx - Excel") for n in ("Marks", "Rent")] + [("mspaint.exe", "cat - Paint"), *more]
    return {"windows": [{"id": f"w{i}", "exe": e, "title": t, "front": f"w{i}" == front,
                         "saved": f"w{i}" not in unsaved} for i, (e, t) in enumerate(names, 1)]}


WORD, PADS, EXCEL = ["w1", "w2", "w3", "w4"], ["w5", "w6", "w7"], ["w8", "w9"]


TWO = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Thesis", "front": True},
                   {"id": "w2", "exe": "brave.exe", "title": "Songs"}],
       "tabs": [{"id": "t5", "win": "w1", "pos": 1, "site": "youtube", "title": "Alpha"},
                {"id": "t6", "win": "w1", "pos": 2, "site": "wikipedia", "title": "Thesis", "showing": True},
                {"id": "t7", "win": "w1", "pos": 3, "site": "youtube", "title": "Beta"},
                {"id": "t8", "win": "w2", "pos": 1, "site": "youtube", "title": "Gamma", "showing": True}]}
EXCELS = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Weather", "front": True},
                      {"id": "w2", "exe": "excel.exe", "title": "Budget home.xlsx - Excel"},
                      {"id": "w3", "exe": "excel.exe", "title": "Budget office.xlsx - Excel"},
                      {"id": "w4", "exe": "CalculatorApp.exe", "title": "Calculator"}],
          "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "weather.example", "title": "Weather",
                    "showing": True}]}


class Speed(unittest.TestCase):
    pass


    class SlowPC(fake_world.FakePC):
        sync = False
        wait = 0.6

        def clock(self):
            return time.monotonic()

        def sleep(self, s):
            time.sleep(s)

        def read(self):
            time.sleep(self.wait)
            return super().read()

    def test_a_slow_windows_never_holds_the_request(self):
        pc = self.SlowPC(YT)
        world = cw.World(pc=pc)
        t0 = time.monotonic()
        world.begin()
        self.assertLess(time.monotonic() - t0, 0.1)
        s = world.snapshot(0.05)
        self.assertLess(time.monotonic() - t0, 0.3)
        self.assertEqual(s.windows, [])
        s = world.snapshot(3)
        self.assertEqual(len(s.windows), 3)
        pc.wait = 0
        t0 = time.monotonic()
        for _ in range(20):
            world.snapshot()
        self.assertLess((time.monotonic() - t0) / 20, 0.08)


class NextLook(unittest.TestCase):
    """What Jarvis just changed shows in the very next snapshot, with the caches of the real PC."""

    def setUp(self):
        self.pc = Speed.SlowPC(dict(YT, playing={"where": "Spotify", "title": "Kesariya"}, volume=60))
        self.pc.wait = 0
        self.world = cw.World(pc=self.pc)
        self.world.snapshot(3)
        time.sleep(0.05)                         # the slow reader's first answer is in
        self.world.snapshot(3)

    def do(self, name, args, words="", forget=True):
        d = self.world.run(name, args, said(words), None)
        if forget:
            self.world.forget()                  # as the core does after every step
        return d, self.world.snapshot()

    def test_a_window_read_from_before_counts_for_nothing(self):
        read, gate, inside = self.pc.read, threading.Event(), threading.Event()

        def late():
            got = read()
            if not inside.is_set():
                inside.set()
                gate.wait(5)
            return got
        self.pc.read = late
        self.world.begin()
        self.assertTrue(inside.wait(2))
        self.pc.tabs[:] = [t for t in self.pc.tabs if t.id != "t3"]     # the hands closed it
        self.world.forget()
        threading.Timer(0.15, gate.set).start()
        self.assertEqual(len(self.world.snapshot().tabs), 3)


    def test_a_read_that_fails_doesnt_spin(self):
        tries = []

        def bad():
            tries.append(1)
            raise OSError("gone")
        self.pc.read = bad
        self.world.forget()
        with self.assertLogs("jarvis", "ERROR"):
            self.assertTrue(self.world.snapshot().stale)
        self.assertLessEqual(len(tries), 4)

    def test_a_pc_that_hangs_says_the_list_is_old(self):
        self.pc.wait = 0.5
        self.world.forget()
        with mock.patch.object(cw, "CHANGED_WAIT_S", 0.1):
            t0 = time.monotonic()
            text = self.world.snapshot().text()
        self.assertLess(time.monotonic() - t0, 0.4)
        self.assertIn("before the last step", text)


class RealPcPieces(unittest.TestCase):
    """The pure parts of control_pc.py; the rest needs Windows."""

    def setUp(self):
        from jarvis import control_pc
        self.m = control_pc

    def test_halves_come_back_as_their_side(self):
        for work in ((0, 0, 1920, 1040), (-1920, 0, 0, 1080), (1920, 40, 4480, 1440)):
            for side in ("left", "right"):
                for margin in ((0, 0, 0, 0), (7, 0, 7, 7)):
                    x, y, w, h = self.m.half(work, side, margin)
                    self.assertEqual(self.m.side_of((x, y, x + w, y + h), work), side)
            self.assertEqual(self.m.side_of(work, work), "full")
        self.assertEqual(self.m.side_of((100, 100, 700, 500), (0, 0, 1920, 1040)), "")
        self.assertEqual(self.m.side_of((0, 0, 10, 10), (0, 0, 0, 0)), "")

    def test_newest_and_biggest_in_a_real_folder(self):
        with tempfile.TemporaryDirectory() as d:
            now = time.time()
            for name, size, days in (("a.pdf", 10, 3), ("big.bin", 5000, 5), ("new.txt", 5, 0),
                                     (".hidden", 9999, 0), ("~$lock.docx", 9999, 0)):
                p = os.path.join(d, name)
                with open(p, "wb") as f:
                    f.write(b"x" * size)
                os.utime(p, (now - days * 86400 - 60,) * 2)
            os.mkdir(os.path.join(d, "folder"))
            pc = self.m.PC.__new__(self.m.PC)
            pc._folder = lambda name: d
            leaf = lambda pick, kind="any", name="": os.path.basename(
                pc.find(name, "downloads", kind, pick, now)[0]["path"])
            self.assertEqual(leaf("biggest"), "big.bin")
            self.assertEqual(leaf("newest", "file"), "new.txt")
            self.assertEqual(leaf("best", "folder"), "folder")
            self.assertEqual(pc.find("zebra", "downloads", "any", "best", now), [])
            self.assertEqual(pc.find("", "downloads", "file", "newest", now)[1]["when"], "3 days ago")
            pc._folder = lambda name: os.path.join(d, "gone")
            with self.assertRaises(cw.Problem):
                pc.find("", "downloads", "any", "newest", now)

    def test_ctrl_shift_t_only_goes_to_brave_in_front(self):
        pressed = []
        w = cw.Win(7, 1, "brave.exe", "Brave", "x")
        pc = self.m.PC.__new__(self.m.PC)
        pc.read = lambda: cw.Raw([w], [], True)
        pc.bring = lambda w: ""
        for front, count in ((99, 0), (7, 1)):
            wc = SimpleNamespace(foreground=lambda front=front: front,
                                 press=lambda *a: pressed.append(a))
            type(pc).wc, old = wc, type(pc).__dict__["wc"]
            try:
                if count:
                    pc._undo_close(7)
                else:
                    self.assertRaises(cw.Problem, pc._undo_close, 7)
            finally:
                type(pc).wc = old
            self.assertEqual(len(pressed), count)
        self.assertEqual(pressed, [(7, ["ctrl", "shift"], "t", 1)])

    def test_a_dialog_in_front_is_its_window_in_front(self):
        """Word's save dialog is no window of the list; the window under it can't come up."""
        from jarvis import livestate
        pc = self.m.PC.__new__(self.m.PC)
        up = []
        ls = SimpleNamespace(foreground=lambda: 70, bring_up=lambda h: up.append(h) or True)
        wc = SimpleNamespace(is_window=lambda h: True, pid_of=lambda h: 1)
        snap = lambda *a, **k: livestate.Snapshot(id="s", at=0, windows=[
            livestate.Window(id=f"w{h}", app="Word", exe="winword.exe", title=f"{h} - Word", screen=1,
                             minimized=True, front=False, hwnd=h, pid=1) for h in (6, 7)])
        with mock.patch.object(type(pc), "ls", ls), mock.patch.object(type(pc), "wc", wc), \
                mock.patch.object(livestate, "build", snap), mock.patch.object(pc, "_works", dict, create=True), \
                mock.patch.object(type(pc), "_owner", staticmethod(lambda h: {70: 7}.get(h, h))), \
                mock.patch.object(type(pc), "_dialog", staticmethod(lambda h: 70 if h == 7 else 0)):
            wins = pc.read().windows
            self.assertEqual([(w.hwnd, w.front) for w in wins], [(7, True), (6, False)])
            self.assertEqual([pc.asking(w) for w in wins], [True, False])
            self.assertEqual([pc.bring(w) for w in wins], ["", ""])
        self.assertEqual(up, [70, 6])            # the dialog itself, and a window as ever


if __name__ == "__main__":
    unittest.main()
