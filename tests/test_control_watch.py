"""Control mode's live map (jarvis/control_watch.py) with made-up events and a made-up page; no Windows."""
import logging
import re
import threading
import time
import unittest

from jarvis import control_see as cs
from jarvis import control_watch as wt
from jarvis import control_world as cw
from tests.fake_world import FakePC
from tests.test_control_see import A, LONG, FakeScreen, P, bank, page

SCENE = {"windows": [
    {"id": "w1", "exe": "brave.exe", "title": "Story - Brave", "front": True},
    {"id": "w2", "exe": "notepad.exe", "title": "list.txt - Notepad"}],
    "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "", "title": "Story", "showing": True}]}


class Pc(FakePC):
    """Reads on threads and on the test's own clock."""
    sync = False
    now = 100.0

    def __init__(self, scene=None):
        super().__init__(scene or SCENE)
        self.reads = 0
        self.src = Events()

    def clock(self):
        return self.now

    def events(self):
        return self.src

    def front_key(self):                         # as the real one
        return next(((w.hwnd, w.title) for w in self.windows if w.front), (0, ""))

    def read(self):
        self.reads += 1
        return super().read()


class Events:
    """Windows' events as the test sends them."""

    def __init__(self):
        self.mark, self.why, self.idle, self.titles, self.fronts, self.opens = None, "", 10.0, {}, [], 0
        self.works = True

    def open(self, mark):
        self.opens += 1
        self.mark = mark
        return self.works

    def close(self):
        self.mark = None

    def front(self, hwnd):
        self.fronts.append(hwnd)

    def off(self):
        return self.why

    def title(self, hwnd):
        return self.titles.get(hwnd)

    def idle_s(self):
        return self.idle


class Base(unittest.TestCase):
    doc = None

    def setUp(self):
        self.pc = Pc()
        self.src = self.pc.src
        self.world = cw.World(pc=self.pc)
        self.hwnd = self.pc.windows[0].hwnd
        self.sc = FakeScreen(self.doc or page(P(LONG), A("More about tea")))
        self.sc.hwnd, self.sc.clock, self.sc.sleep = self.hwnd, self.pc.clock, self.nap
        self.sc.idle = 10.0
        self.see = cs.See(None, self.world, self.sc, self.pc.clock)
        self.map = wt.Watch(self.world, self.src, self.pc.clock)
        self.world.map = self.map
        self.assertTrue(self.map._open())
        self.addCleanup(self.map.stop)
        self.go(4)

    def nap(self, s):
        self.pc.now += s
        self.sc.idle += s
        self.src.idle += s
        time.sleep(s / 20)

    def go(self, n=1, s=1.0):
        """So many turns of the worker, s seconds apart."""
        for _ in range(n):
            self.pc.now += s
            self.sc.idle += s
            self.src.idle += s
            self.map.turn()

    def look(self, name="look", **args):
        d = self.see.run(name, args, "what does this page say", threading.Event())
        self.assertTrue(d.ok, d.text)
        return d


class Known(Base):
    def test_what_is_there_is_known_before_he_speaks(self):
        self.assertGreaterEqual(self.map.fresh(), 0)
        self.src.mark("page", self.hwnd)
        while self.pc.now - self.see._pre.at > 1 or not self.map.still(self.see._pre.at):
            self.go(1, 0.3)
        asked, reads = self.sc.top.asked, self.pc.reads
        self.see.prewarm()                       # he starts to speak, and what was read just now holds
        first, els = self.look(), self.look("elements")
        self.assertEqual(self.sc.top.asked, asked)
        self.world.map = None
        plain = lambda d: re.sub(r"\b(window|elements|end) [a-z]{6}(?=[]:])", r"\1", d.text)       # each answer has a fence of its own
        self.assertEqual([plain(first), plain(els)], [plain(self.look()), plain(self.look("elements"))])
        self.assertGreater(self.sc.top.asked, asked)
        self.assertEqual(self.pc.reads, reads)

    def test_asked_twice_it_looks_again(self):
        self.look()
        asked = self.sc.top.asked
        self.look()
        self.assertGreater(self.sc.top.asked, asked)

    def test_an_event_or_his_hand_makes_the_page_old(self):
        for what in ("page", "focus", "menu", "selection", "hand"):
            with self.subTest(what=what):
                self.src.idle = self.sc.idle = 0.0
                self.go(8)
                self.assertIsNotNone(self.see._pre)
                self.assertTrue(self.see._holds(self.see._pre))
                asked = self.sc.top.asked
                self.pc.now += 0.1
                if what == "hand":
                    self.src.idle = self.sc.idle = 0.0
                else:
                    self.src.mark(what, self.hwnd)
                self.look()
                self.assertGreater(self.sc.top.asked, asked)

    def test_after_a_step_the_page_is_read_again_and_not_at_once(self):
        self.see.forget()
        self.map.mark("page", self.hwnd)
        self.assertFalse(self.see.stand(1))
        self.go(3)
        self.assertGreater(self.see._pre.at, self.see._step_at + cs.STEP_S)

    def test_the_list_isnt_waited_for_when_nothing_changed(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        read = self.pc.read
        self.pc.read = lambda: (gate.wait(5), read())[1]
        self.pc.now += 1
        t = time.monotonic()
        s = self.world.snapshot(2.0)
        self.assertLess(time.monotonic() - t, 1.0)
        self.assertEqual(len(s.windows), 2)
        gate.set()
        self.world._ready.wait(5)
        self.src.mark("window", 5)               # something changed: now it is worth the wait
        self.assertEqual(self.map.fresh(), -1)
        self.pc.now += 1
        before = self.world._state
        self.assertIsNot(self.world.snapshot(2.0), before)


class Events_(Base):
    def test_a_missed_event_is_made_up_for(self):
        self.go(20)
        self.pc._front(self.pc.windows[-1])      # no event came for it
        self.go(2)
        self.assertEqual(self.world._state.front, "w2")
        self.assertEqual(self.map.counts["missed"], 1)
        self.pc.windows[0].title = "other.txt - Notepad"     # nor for this one, behind or in front
        self.go(7)
        self.assertIn("other.txt", " ".join(w.title for w in self.world._state.windows))

    def test_a_storm(self):
        self.go(10)
        reads, asked = self.pc.reads, self.map.counts["pages"]
        t = time.monotonic()
        for i in range(5000):
            self.src.mark(("page", "window", "selection", "dialog")[i % 4], i)
        self.assertLess(time.monotonic() - t, 1.0)
        self.assertLessEqual(len(self.map._said), wt.KEEP)
        self.assertEqual((self.pc.reads, self.map.counts["pages"]), (reads, asked))      # an event reads nothing
        self.assertFalse(self.map.still(self.pc.now + 1))    # such a page isn't trusted ...
        self.go(4)
        self.assertLessEqual(self.pc.reads - reads, 2)
        self.go(10)
        self.assertTrue(self.map.still(self.pc.now))         # ... until it is still again
        self.assertEqual(self.map.counts["storms"], 1)
        self.assertLessEqual(len(self.map.lately()), wt.LINES)

    def test_events_without_end_dont_put_a_read_off_for_ever(self):
        n = self.map.counts["lists"]
        for _ in range(30):
            self.src.mark("window", 1)
            self.go(1, 0.1)
        self.assertGreater(self.map.counts["lists"], n)

    def test_reading_keeps_to_its_share(self):
        read = self.pc.read

        def slow():
            self.pc.now += 0.4
            return read()
        self.pc.read = slow
        t, n = self.pc.now, self.map.busy_s
        for _ in range(600):
            self.src.mark("window", 1)
            self.go(1, 0.1)
        self.assertLess((self.map.busy_s - n) / (self.pc.now - t), 0.12)

    def test_a_window_gone_between_event_and_read(self):
        self.src.mark("dialog", 777)             # title() knows nothing of it any more
        self.src.mark("selection", 778)
        self.src.mark("loaded", self.pc.windows[-1].hwnd)
        self.pc.windows.pop()
        self.go(3)
        self.assertEqual([x.split(": ", 1)[1] for x in self.map.lately()], ['Notepad "list.txt" closed'])

    def test_stop(self):
        self.src.mark("window", 1)
        self.go()
        self.map.stop()
        self.assertIsNone(self.src.mark)
        self.assertEqual((self.map.lately(), self.map.fresh(), self.see._pre), ([], -1, None))
        n, reads = self.map.counts["events"], self.pc.reads
        self.map.mark("window", 1)
        self.map.turn()
        self.assertEqual((self.map.counts["events"], self.pc.reads), (n, reads))

    def test_closed_while_it_reads(self):
        stand = self.see.stand

        def shut(limit):
            self.map.stop()
            return stand(limit)
        self.see.stand = shut
        self.map.mark("page", self.hwnd)
        self.go(3)
        self.assertIsNone(self.see._pre)

    def test_game_and_lock(self):
        for why in ("game", "locked"):
            self.src.why = why
            self.go(1)
            reads, pages = self.pc.reads, self.map.counts["pages"]
            self.assertIsNone(self.src.mark)
            self.assertEqual((self.map.fresh(), self.see._pre), (-1, None))
            self.go(10)
            self.assertEqual((self.pc.reads, self.map.counts["pages"]), (reads, pages))
            self.src.why = ""
            self.go(3)
            self.assertGreaterEqual(self.map.fresh(), 0)
            self.assertIsNotNone(self.see._pre)

    def test_the_log_has_counts_only(self):
        self.src.titles[9] = ("notepad.exe", "Secret plan")
        self.src.mark("dialog", 9)
        with self.assertLogs("jarvis", logging.DEBUG) as got:
            self.go(3)
            self.map.stop()
        text = " ".join(got.output)
        for word in ("Story", "list.txt", "Secret", "tea"):
            self.assertNotIn(word, text)
        self.assertIn("events", text)


class Lately(Base):
    def said(self):
        return [x.split(": ", 1)[1] for x in self.map.lately()]

    def test_what_changed(self):
        self.assertEqual(self.said(), [])        # what was there from the start is no news
        w = cw.Win(900, 1, "winword.exe", "Word", "Budget.docx - Word", 1, False, False, "")
        self.pc.windows.append(w)
        self.src.mark("window", 900)
        self.go(2)
        self.src.titles[901] = ("winword.exe", "Save As")
        self.src.mark("dialog", 901)
        self.go(2)
        self.src.mark("selection", self.hwnd)
        self.go(6)
        self.assertEqual(self.said(), ["tab \"Story\" had its selection or cursor moved", 'the dialog "Save As" appeared',
                                       'Word "Budget.docx" opened'])
        self.assertRegex(self.map.lately()[0], r"^\d s ago: ")
        self.go(301)
        self.assertEqual(self.said(), [])

    def test_a_code_in_a_title_and_a_private_window(self):
        self.pc.windows += [
            cw.Win(910, 1, "notepad.exe", "Notepad", "482913 is your code - Notepad", 1, False, False, ""),
            cw.Win(911, 1, "brave.exe", "Brave", "Gifts for Asha - Brave (Private)", 1, False, False, "")]
        self.src.mark("window", 910)
        self.go(2)
        text = " ".join(self.said())
        self.assertIn("opened", text)
        for word in ("482913", "Gifts", "Asha", "private"):
            self.assertNotIn(word, text)

    def test_what_jarvis_opened_says_so(self):
        self.pc.windows.append(cw.Win(920, 1, "notepad.exe", "Notepad", "new.txt - Notepad", 1, False, False, ""))
        self.world._opened = {"w3": "notepad"}
        self.src.mark("window", 920)
        self.go(2)
        self.assertEqual(self.said(), ['Notepad "new.txt" opened by Jarvis'])


class PrivatePage(Base):
    doc = bank()

    def test_never_read_ahead(self):
        self.go(10)
        self.assertGreater(self.map.counts["pages"], 0)
        self.assertIsNone(self.see._pre.root)
        self.assertTrue(self.see._pre.refused)
        self.assertEqual(self.sc.pictures, 0)

    def test_a_private_window_gets_no_page_events_and_no_read(self):
        self.pc.windows[0].title = self.sc.title = "Gifts - Brave (Private)"
        self.src.mark("window", self.hwnd)
        self.go(2)
        pages = self.map.counts["pages"]
        self.assertEqual(self.src.fronts[-1], 0)
        self.go(12)
        self.assertEqual(self.map.counts["pages"], pages)


class Drawing(Base):
    doc = page()

    def test_a_picture_is_ready_and_taken_once(self):
        self.assertEqual(self.sc.pictures, 1)
        self.assertEqual(self.see._pre.png, self.sc.png)
        d = self.look()
        self.assertEqual((d.image, self.sc.pictures), (self.sc.png, 1))

    def test_after_a_change_a_new_one(self):
        self.pc.now += 0.1
        self.src.mark("page", self.hwnd)
        self.look()
        self.assertEqual(self.sc.pictures, 2)


class SecretDrawing(Base):
    doc = page(P("482913 is your login code"))

    def test_no_picture_ahead_of_a_code(self):
        self.go(10)
        self.assertEqual(self.sc.pictures, 0)


class Heard(Base):
    """What the map does when Windows' events are late, missing or never stop."""

    def test_a_page_whose_events_arent_heard_isnt_trusted(self):
        since = {self.hwnd: None}
        self.src.since = since.get
        self.go(8)
        n = self.map.counts["pages"]
        self.assertFalse(self.map.still(self.pc.now))
        self.go(8)
        self.assertEqual(self.map.counts["pages"], n)            # nor read ahead for nothing
        since[self.hwnd] = self.pc.now
        self.assertFalse(self.map.still(self.pc.now - 1))        # read before they were heard
        self.go(2)
        self.assertGreater(self.map.counts["pages"], n)
        self.assertTrue(self.see._holds(self.see._pre))

    def test_events_that_ended_by_themselves_are_opened_again(self):
        ok = [False]
        self.src.alive = lambda: ok[0]
        opens = self.src.opens
        self.src.open = lambda mark, f=self.src.open: (ok.__setitem__(0, True), f(mark))[1]
        self.go(1)
        self.assertEqual(self.src.opens, opens + 1)
        self.assertTrue(self.map.live)

    def test_a_page_that_never_rests_is_read_rarely_until_he_touches_it(self):
        def second():
            self.src.mark("page", self.hwnd)
            self.go(1)
        for _ in range(60):
            second()
        n = self.map.counts["pages"]
        for _ in range(60):
            second()
        self.assertLessEqual(self.map.counts["pages"] - n, 3)
        self.src.idle = self.sc.idle = 0.0
        n = self.map.counts["pages"]
        for _ in range(3):
            second()
        self.assertGreater(self.map.counts["pages"], n)

    def test_a_list_begun_before_the_change_doesnt_count(self):
        gate, read, saw = threading.Event(), self.pc.read, []
        self.addCleanup(gate.set)

        def slow():
            raw = read()
            saw.append(len(raw.windows))
            if len(saw) == 1:
                gate.wait(5)
            return raw
        self.pc.read = slow
        self.world.begin()
        while not saw:
            time.sleep(0.01)
        self.pc.windows.append(cw.Win(900, 1, "winword.exe", "Word", "Budget.docx - Word", 1, False, False, ""))
        self.src.mark("window", 900)
        threading.Timer(0.3, gate.set).start()
        self.go(1)
        self.assertEqual(saw, [2, 3])
        self.assertEqual(len(self.world._state.windows), 3)

    def test_a_game_or_the_lock_screen_ends_it_during_a_read_that_hangs(self):
        gate, read = threading.Event(), self.pc.read
        self.addCleanup(gate.set)
        self.pc.read = lambda: (gate.wait(5), read())[1]
        self.src.mark("window", 1)

        def game():
            self.src.why = "game"
            self.pc.now += 2
        threading.Timer(0.2, game).start()
        t = time.monotonic()
        self.go(1)
        self.assertLess(time.monotonic() - t, 1.5)
        self.assertFalse(self.map.live)
        self.assertIsNone(self.map._state)

    def test_the_lock_screen_ends_it_at_once(self):
        self.src.why = "locked"
        self.src.mark("off")
        self.assertIsNone(self.src.mark)
        self.assertEqual((self.map.live, self.map.fresh(), self.see._pre), (False, -1, None))
        self.go(3)
        self.assertFalse(self.map.live)
        self.src.why = ""
        self.go(3)
        self.assertTrue(self.map.live)

    def test_not_known_whether_a_game_runs(self):
        def off():
            raise OSError
        self.src.off = off
        self.go(1)
        self.assertFalse(self.map.live)

    def test_nothing_is_kept_when_it_closes_while_it_compares(self):
        self.pc.windows.append(cw.Win(900, 1, "winword.exe", "Word", "Budget.docx - Word", 1, False, False, ""))
        self.src.titles[901] = ("winword.exe", "Save As")
        title = self.src.title
        self.src.title = lambda h: (self.map.stop(), title(h))[1]
        self.src.mark("window", 900)
        self.src.mark("dialog", 901)
        self.go(1)
        self.assertEqual((list(self.map._lines), self.map._state, self.map._key), ([], None, None))

    def test_another_tab_while_the_page_is_read(self):
        stand = self.see.stand

        def switched(limit):
            ok = stand(limit)
            self.pc.windows[0].title = "NetBanking - Brave"
            self.src.mark("window", self.hwnd)
            return ok
        self.see.stand = switched
        self.pc.now += 0.5
        self.src.mark("page", self.hwnd)
        self.map._list = 0.0
        self.go(1)
        self.assertIsNone(self.see._pre)


class PageThread(unittest.TestCase):
    """WinEvents._keep: whose page is heard. Made-up handlers, no Windows."""

    def setUp(self):
        self.ev, self.did, self.fail = wt.WinEvents(), [], 0
        self.noisy, self.end, self.new = threading.Event(), threading.Event(), threading.Event()
        self.ev._quit, self.ev._new = self.end, self.new

        def add(hwnd):
            self.did.append(hwnd)
            if self.fail:
                self.fail -= 1
                raise OSError
        self.t = threading.Thread(target=self.ev._keep, daemon=True, args=(
            self.end, self.new, self.noisy, add, lambda: self.did.append("none")))
        self.t.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.end.set()
        self.new.set()
        self.t.join(5)
        self.assertFalse(self.t.is_alive())

    def until(self, ok):
        end = time.monotonic() + 5
        while not ok() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertTrue(ok(), self.did)

    def test_the_front_window_and_no_other(self):
        self.ev.front(5)
        self.until(lambda: self.ev.since(5))
        self.ev.front(6)
        self.assertIsNone(self.ev.since(6) if self.did[-1] == 5 else None)
        self.until(lambda: self.ev.since(6))
        self.assertIsNone(self.ev.since(5))
        self.ev.front(0)                         # a private window came to the front
        self.until(lambda: self.did[-1] == "none")
        self.assertEqual(self.did, [5, "none", 6, "none"])
        self.assertIsNone(self.ev.since(0))

    def test_one_that_failed_is_tried_again(self):
        self.fail = 1
        self.ev.front(5)
        self.until(lambda: self.ev.since(5))
        self.assertEqual(self.did, [5, "none", 5])

    def test_too_many_events(self):
        self.ev.front(5)
        self.until(lambda: self.ev.since(5))
        self.noisy.set()
        self.new.set()
        self.until(lambda: self.did[-1] == "none")
        self.assertIsNone(self.ev.since(5))

    def test_another_thread_took_all_handlers_away(self):
        self.ev.front(5)
        self.until(lambda: self.ev.since(5))
        self.ev._ended += 1
        self.new.set()
        self.until(lambda: self.did == [5, "none", 5])

    def test_the_end(self):
        self.ev.front(5)
        self.until(lambda: self.ev.since(5))
        self.ev._end = threading.Event()
        self.ev.close()
        self.stop()
        self.assertEqual(self.did[-1], "none")
        self.assertIsNone(self.ev.since(5))

    def test_a_program_that_hangs(self):
        new = []
        self.ev._pages = lambda end, _: new.append(end)
        self.ev._busy = time.monotonic() - wt.STUCK_S - 1
        self.ev.front(7)
        self.until(lambda: new)
        self.assertTrue(self.end.is_set())       # the one that hangs ends when it can


class InTheMode(unittest.TestCase):
    def test_the_mode_ends_while_the_map_still_opens(self):
        pc = Pc()
        pc.clock = time.monotonic
        world = cw.World(pc=pc)
        pc.src.open = lambda mark, f=pc.src.open: (world.stop(), f(mark))[1]
        world.watch()
        live = world.map
        self.assertFalse(live.live)
        self.assertIsNone(pc.src.mark)
        time.sleep(0.4)
        self.assertFalse(any(t.name == "control-watch" for t in threading.enumerate()))

    def test_the_real_thread_starts_and_ends(self):
        pc = Pc()
        pc.clock = time.monotonic
        world = cw.World(pc=pc)
        world.watch()
        end = time.monotonic() + 5
        while world.map.fresh() < 0 and time.monotonic() < end:
            time.sleep(0.02)
        self.assertGreaterEqual(world.map.fresh(), 0)
        live = world.map
        world.stop()
        self.assertIsNone(world.map)
        self.assertFalse(live.live)
        end = time.monotonic() + 5
        while any(t.name == "control-watch" for t in threading.enumerate()) and time.monotonic() < end:
            time.sleep(0.02)
        self.assertFalse(any(t.name == "control-watch" for t in threading.enumerate()))

    def test_without_events_it_watches_as_before(self):
        pc = Pc()
        pc.src.works = False
        world = cw.World(pc=pc)
        world.watch()
        self.assertIsNone(world.map)
        self.assertIsNotNone(world._stop_watch)
        world.stop()

    def test_what_an_event_means(self):
        for args, kind in {(0x0003, 0, True, True): "front", (0x8000, 0, True, False): "window",
                           (0x8000, -4, False, True): "page", (0x800C, -4, False, False): "",
                           (0x0010, 0, True, False): "dialog", (0x8015, -4, False, True): "page",
                           (0x0105, -4, False, True): "loaded", (0x8006, 3, False, True): "selection"}.items():
            self.assertEqual(wt.meaning(*args), kind, args)


if __name__ == "__main__":
    unittest.main()
