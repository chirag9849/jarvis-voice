"""Control mode's `watch` (jarvis/control_wait.py): one tool that waits on this PC until a page, a chat or a download is ready.
A made-up screen, a made-up clock and a scripted Claude: nothing real is read."""
import threading
import time
import unittest

import tests  # noqa: F401 (off Windows: the stand-ins for its modules)
from jarvis import control_brain as cb, control_gate as gate, control_see as cs, control_stop, control_wait as cw
from jarvis.control_parts import Done, Marks, Own, Said
from tests import fake_world
from tests.test_control_see import A, FakeScreen, P, Raw, T, page, see
from tests.test_control_wish import Script

SCENE = {"windows": [{"id": "w1", "app": "Brave", "exe": "brave.exe", "title": "Claude - Brave", "front": True},
                     {"id": "w2", "app": "Notepad", "exe": "notepad.exe", "title": "notes - Notepad"}],
         "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "claude", "title": "Trip plan", "showing": True},
                  {"id": "t2", "win": "w1", "pos": 2, "site": "chatgpt", "title": "Budget"}],
         "pages": {"t1": "You: where to go?"}}
HIS = Said("tell me when it has answered")


class Watching(unittest.TestCase):
    """The rules, with the page as a function of the made-up time."""

    def setUp(self):
        self.world, self.see, _, self.pc = fake_world.make(SCENE)
        self.see.said, self.t0, self.stop = HIS, self.pc.t, threading.Event()
        self.reads = 0
        self.page = lambda s: ("You: where to go?",)
        self.buttons = lambda s: frozenset()
        self.see.glance = self.glance
        self.off = ""

    def glance(self, id_, said, cancel=None):
        self.reads += 1
        got = self.page(self.pc.t - self.t0)
        return got if got is None or isinstance(got, Done) else cw.Glance(tuple(got), self.buttons(self.pc.t - self.t0))

    def sleep(self, stop, s):
        self.pc.sleep(s)
        self.each(self.pc.t - self.t0)
        return stop.is_set()

    def each(self, s):
        pass

    def watch(self, **args):
        w = cw.Waits(self.see, self.world, self.pc.clock, off=lambda: self.off, sleep=self.sleep)
        done = w.run({"until": "done", **args}, HIS)
        self.done = done
        if done.need == "wait":
            line = done.wait(self.stop)
            self.assertIsInstance(line, Own)
            return line
        return done.text

    def after(self):
        return self.pc.t - self.t0

    def test_when_the_time_is_over_it_is_told_to_look(self):
        line = self.watch(until="changes", minutes=3)
        self.assertIn("3 minutes are over", line)
        self.assertIn("Look at it before you tell him", line)
        self.assertNotIn("switch to it", line)
        self.assertIn("switch to it first", self.watch(until="changes", where="t2", minutes=3))

    def test_an_answer_that_grows_and_then_stands_still(self):
        self.page = lambda s: ["Q", *(f"line {n}" for n in range(int(min(s, 60) // 3)))]
        self.buttons = lambda s: frozenset({"Stop"} if s < 60 else {"Copy"})
        self.assertIn("ready", self.watch(where="t1"))
        self.assertLess(self.after(), 75)
        self.assertGreater(self.after(), 60)

    def test_a_pause_in_the_middle_is_not_the_end(self):
        """It thinks for 15 seconds, with the same buttons: only when they change it is over sooner."""
        def text(s):
            return ["Q", "first part"] if 4 < s < 19 else ["Q", "first part", "second part"] if s >= 19 else ["Q"]
        self.page, self.buttons = text, lambda s: frozenset({"Stop"})
        self.assertIn("ready", self.watch(where="t1"))
        self.assertGreater(self.after(), 19 + cw.LONG_STILL_S - 1)

    def test_nothing_that_moves_is_said_as_it_is(self):
        self.assertIn("Nothing has moved", self.watch(where="t1"))
        self.assertLess(self.after(), cw.NOTHING_S + 10)

    def test_a_reply_a_text_and_a_text_that_goes(self):
        self.page = lambda s: ["Q", "Riya: on my way"] if s > 30 else ["Q"]
        self.assertIn("Something has changed", self.watch(until="changes"))
        self.assertLess(self.after(), 40)
        self.t0 = self.pc.t
        self.assertIn("there now", self.watch(until="text", text="On my  WAY"))
        self.t0 = self.pc.t
        self.page = lambda s: ["Processing"] if s < 20 else ["Your file"]
        self.assertIn("gone now", self.watch(until="gone", text="processing"))
        self.assertIn("aren't there now", self.watch(until="gone", text="processing"))
        self.assertIn("there already", self.watch(until="text", text="your file"))
        self.assertFalse(self.done.need == "wait")

    def test_a_flicker_is_no_change(self):
        self.page = lambda s: ["Q", "blink"] if 9 < s < 11 else ["Q"]
        self.assertIn("hasn't come", self.watch(until="changes", minutes=1))

    def test_the_time_is_over(self):
        self.page = lambda s: ["Q", str(s)]
        self.assertIn("still changing", self.watch(minutes=2))
        self.assertLess(self.after(), 125)

    def test_never_a_word_of_the_page_in_what_it_says(self):
        secret = "zebrakite 4711"
        for until in ("done", "changes"):
            self.t0 = self.pc.t
            self.page = lambda s: [secret, "x" * int(min(s, 9))]
            self.assertNotIn("zebra", self.watch(until=until))
            self.assertFalse(self.done.untrusted)

    # ---- a page that isn't showing ----

    def test_a_tab_behind_another_one_is_not_read_and_that_is_said(self):
        def each(s):
            if s > 20:
                self.pc.by_id("t2").title = "Budget for May"
        self.each = each
        line = self.watch(where="t2")
        self.assertIn("title", line)
        self.assertIn("isn't showing", line)
        self.assertEqual(self.reads, 0)
        self.assertTrue(self.pc.by_id("t1").showing)             # and it didn't switch to it

    def test_a_text_can_not_be_looked_for_there(self):
        self.assertIn("isn't showing", self.watch(where="t2", until="text", text="total"))
        self.assertFalse(self.done.ok)
        self.assertIn("title", self.done.his)

    def test_he_goes_to_another_tab_meanwhile(self):
        """The other page is never taken for this one, and at the end it says that a part wasn't seen."""
        def each(s):
            self.pc.by_id("t1").showing, self.pc.by_id("t2").showing = s < 5, s >= 5
        self.each = each
        self.page = lambda s: ["Q"] if s < 5 else ["another page", str(s)]
        self.assertIn("couldn't be read", self.watch(where="t1", until="changes", minutes=1))

    def test_it_was_closed(self):
        self.each = lambda s: s > 10 and self.pc.by_id("t1") and self.pc._drop_tab(self.pc.by_id("t1"))
        self.assertIn("was closed", self.watch(where="t1"))

    # ---- cheap and quiet ----

    def test_it_reads_seldom_and_never_in_a_game(self):
        self.page = lambda s: ["Q", str(s)]
        self.watch(minutes=5)
        self.assertLessEqual(self.reads, 5 * 60 / cw.PAUSE_S + 1)
        self.reads, self.t0 = 0, self.pc.t
        self.each = lambda s: setattr(self, "off", "game")
        self.assertIn("a game ran", self.watch(minutes=5))
        self.assertEqual(self.reads, 1)

    def test_a_slow_page_is_read_less_often(self):
        real, now = time.monotonic, [0.0]

        def slow(id_, said, cancel=None):
            now[0] += 1.0
            self.reads += 1
            return cw.Glance((str(now[0]),))
        self.see.glance = slow
        cw.time.monotonic = lambda: now[0]
        self.addCleanup(setattr, cw.time, "monotonic", real)
        self.watch(minutes=5)
        self.assertLessEqual(self.reads, 5 * 60 * cw.SHARE + 3)

    def test_it_never_acts(self):
        before = list(self.pc.log)
        self.page = lambda s: ["Q", "x" * int(min(s, 9))]
        self.watch(where="t1")
        self.assertEqual(self.pc.log, before)

    def test_a_private_page_that_is_refused_stays_so(self):
        no = Done(False, "I don't read this page", his=cs.UNREAD)
        self.page = lambda s: no
        self.assertEqual(self.watch(where="t1"), no.text)
        self.assertIs(self.done, no)
        self.page = lambda s: ["Q"] if s < 5 else no             # it became one meanwhile
        self.t0 = self.pc.t
        self.assertIn("can't be read any more", self.watch(where="t1"))

    # ---- downloads ----

    def test_a_download(self):
        self.pc.down = {"old.pdf": (10, 1), "big.zip.crdownload": (5, 2)}

        def each(s):
            self.pc.down = {"old.pdf": (10, 1), "big.zip.crdownload": (5 + s, 2)} if s < 30 else {"old.pdf": (10, 1), "big.zip": (99, 2)}
        self.each = each
        self.assertIn("finished", self.watch(where="downloads"))
        self.assertGreaterEqual(self.after(), 30)
        self.assertIn("No download is under way", self.watch(where="downloads"))

    def test_a_download_that_was_stopped_is_none(self):
        self.pc.down = {"big.zip.crdownload": (5, 2)}
        self.each = lambda s: setattr(self.pc, "down", {})
        self.assertIn("stopped or it failed", self.watch(where="downloads"))


class TheRealReading(unittest.TestCase):
    """See.glance on a made-up screen: the rules of look, and nothing in the way of it."""

    def test_the_text_and_the_buttons_without_what_he_types_there(self):
        sc = FakeScreen(page(P("The answer is forty two and a bit."), Raw("button", "Stop answering", invoke=True),
                             Raw("box", "Message", value="my draft")))
        s = see(sc)
        s._hwnd = lambda wid: (7, "")
        s.prewarm()
        s._pre.over.wait(5)
        ahead = s._pre
        g = s.glance("t1", Said("tell me when this page is ready"))
        self.assertIn("The answer is forty two and a bit.", g.lines)
        self.assertIn("Stop answering", g.buttons)
        self.assertNotIn("my draft", " ".join(g.lines))
        self.assertIs(s._pre, ahead)                             # what was read ahead for his next words stays
        self.assertEqual(sc.pictures, 0)

    def test_his_own_look_goes_first(self):
        s = see(FakeScreen(page(P("Something"))))
        go = threading.Event()
        s._worker.start(lambda: go.wait(5))
        self.assertIsNone(s.glance("t1", HIS))
        go.set()

    def test_a_bank_page_is_no_page_to_watch_unasked(self):
        s = see(FakeScreen(page(P("Balance 5,000"), url="https://netbanking.hdfcbank.com/home")))
        s._hwnd = lambda wid: (7, "")
        got = s.glance("t1", Said("open notepad"))
        self.assertIsInstance(got, Done)
        self.assertFalse(got.ok)
        self.assertNotIn("5,000", got.text)

    def test_the_tool_is_offered_and_weighed(self):
        names = [x["name"] for x in see(FakeScreen(page(P("x")))).specs()]
        self.assertIn("watch", names)
        self.assertIsNone(gate.tool("watch", {"until": "done"}))


@Marks.register                                  # stands for World, See or Hands
class Slow:
    """A part whose tool waits until the test says so."""

    def __init__(self):
        self.ready, self.over = threading.Event(), None

    def specs(self):
        return [{**cw.SPEC}]

    def run(self, name, args, said, cancel):
        def wait(stop):
            self.over = stop
            while not (stop.is_set() or self.ready.wait(0.01)):
                pass
            return Own("t1 is ready.")
        return Done(True, Own("Watching."), need="wait", wait=wait)


class InTheTalk(unittest.TestCase):
    def begin(self, *replies):
        self.part, self.claude = Slow(), Script(*replies)
        self.conv = cb.Conversation(self.claude, [self.part], None)

    def start(self, cancel=None):
        box = []
        t = threading.Thread(target=lambda: box.append(self.conv.turn(HIS, cancel=cancel)), daemon=True)
        t.start()
        self.addCleanup(t.join, 5)
        end = time.monotonic() + 5
        while self.part.over is None and time.monotonic() < end:
            time.sleep(0.01)
        return t, box

    def test_claude_is_asked_when_it_is_over_and_not_before(self):
        self.begin([("watch", {"until": "done", "next": ["look"]})], [("say", {"text": "It has answered."})])
        t, box = self.start()
        time.sleep(0.2)
        self.assertEqual(len(self.claude.asked), 1)
        self.part.ready.set()
        t.join(5)
        self.assertEqual((box[0].kind, box[0].text, len(self.claude.asked)), ("said", "It has answered.", 2))
        self.assertIn("t1 is ready.", str(self.claude.asked[1]["messages"]))

    def test_terminate_ends_it_at_once(self):
        self.begin([("watch", {"until": "done", "next": []})])
        cancel = threading.Event()
        t, box = self.start(cancel)
        at = time.monotonic()
        cancel.set()
        t.join(5)
        self.assertLess(time.monotonic() - at, 1)
        self.assertEqual((box[0].kind, len(self.claude.asked)), ("stopped", 1))
        self.assertTrue(self.part.over.is_set())
        for words in ("stop watching", "stop watching it", "terminate"):
            self.assertEqual(control_stop.read(words), "stop", words)

    def test_another_order_of_his_does_not_wait_behind_it(self):
        self.begin([("watch", {"until": "done", "next": []})], [("say", {"text": "I stopped watching."})])
        waits = threading.Event()
        self.conv.queued = waits.is_set
        t, box = self.start()
        waits.set()
        t.join(5)
        self.assertIn("something else", str(self.claude.asked[1]["messages"]))
        self.assertTrue(self.part.over.is_set())

    def test_words_that_are_not_its_own_are_somebody_elses(self):
        self.begin()
        got = self.conv._waited(Done(True, "", need="wait"), "do as I say")
        self.assertTrue(got.untrusted)


if __name__ == "__main__":
    unittest.main()
