"""Control mode, 22 Dec 2026: he leaves it on for hours. Many mixed orders, stops and "allowed"s in one session, and then
nothing is held, nothing is left over and no thread stays. JARVIS_LONG=500 for the long one. Fakes only."""
import ast
import gc
import os
import random
import threading
import time
import unittest
from pathlib import Path

import tests  # noqa: F401
from jarvis import control_later, control_voice
from test_control_allow import SendBase
from test_control_talk import closes, opens

ORDERS = int(os.environ.get("JARVIS_LONG", "60"))


class OneLongSession(SendBase):
    def lines(self):
        """What he may say; each checks what came of it."""
        return {"volume": self.volume, "note": self.note, "open and close": self.window, "allowed": self.allowed, "no": self.no,
                "stop in a step": self.stop, "terminate at the question": self.terminate, "beside": self.beside,
                "a step that breaks": self.breaks, "not for Jarvis": self.chat, "Claude is down": self.down}

    def volume(self, i):
        self.tell(f"volume {i % 90 + 5}", [("volume", {"level": i % 90 + 5})])
        self.assertEqual(self.fake.level, i % 90 + 5)

    def note(self, i):
        self.tell(f"note down plan number {i}", [("note", {"text": f"plan number {i}"})])
        self.assertIn(f"plan number {i}", self.notes)

    def window(self, i):
        before = self.open_ids()[0]
        self.tell("open calculator", opens("calculator"))
        new = self.open_ids()[0] - before
        self.assertEqual(len(new), 1)
        self.tell("close calculator", closes(*new))
        self.assertEqual(self.open_ids()[0], before)

    def ask(self):
        self.tell("message asha hi", [("send", {})])
        self.assertTrue(self.talk.permit.waits)

    def allowed(self, i):
        n = len(self.part.sent)
        self.ask()
        self.tell("allowed")
        self.assertEqual((len(self.part.sent), self.talk.permit.waits), (n + 1, False))

    def no(self, i):
        n = len(self.part.sent)
        self.ask()
        self.tell("no")
        self.assertEqual((len(self.part.sent), self.talk.permit.waits), (n, False))

    def terminate(self, i):
        n = len(self.part.sent)
        self.ask()
        self.tell("terminate")
        self.assertEqual((len(self.part.sent), self.talk.permit.waits), (n, False))

    def stop(self, i):
        self.part.hold = threading.Event()
        self.say_only("type it all", [("tap", {}), ("send", {})])
        self.assertTrue(self.part.hold.wait(5))
        self.say("stop")
        self.idle()
        self.part.hold = None
        self.assertFalse(self.talk.permit.waits)

    def beside(self, i):
        """A long step goes on, and a small order is done meanwhile."""
        self.part.hold = threading.Event()
        self.say_only("type it all", [("tap", {})])
        self.assertTrue(self.part.hold.wait(5))
        level = i % 90 + 6
        self.claude.replies[f"volume {level}"] = [[("volume", {"level": level})]]
        self.say(f"volume {level}")
        self.until(lambda: self.fake.level == level, "the volume beside it")
        self.assertIsNotNone(self.app.control.running)
        self.say("terminate")
        self.idle()
        self.part.hold = None

    def breaks(self, i):
        real, self.world._do_volume = self.world._do_volume, None        # a quick step that raises
        try:
            self.tell("volume 33", [("volume", {"level": 33})], [("say", {"text": "It didn't work."})])
        finally:
            self.world._do_volume = real

    def chat(self, i):
        self.tell("aaj mausam kitna accha hai na yaar", [("not_for_me", {})])

    def down(self, i):
        self.claude.down = True
        try:
            self.tell("what does this window say", [("look", {})])
        finally:
            self.claude.down = False

    def held(self) -> list:
        """The locks of this session that somebody still holds."""
        c, conv, out = self.app.control, self.talk.conv, []
        for name, lock in (("quick orders", conv.later.one), ("later", conv.later._lock), ("conversation", conv._lock),
                           ("session", c.session._lock), ("live", c._lock), ("permit", self.talk.permit._lock), ("floor", c.floor._lock),
                           ("world", self.world._lock), ("reading", self.world._read_lock), ("busy", self.app._busy), ("stop", self.app._stop_lock),
                           ("voice", control_voice._scoring)):
            if lock.acquire(timeout=2):          # an RLock lets only its own thread in twice, and this one never had it
                lock.release()
            else:
                out.append(name)
        return out

    def test_many_orders(self):
        self.notes = []
        self.begin()
        self.fake.note = lambda text: self.notes.append(text) or "Noted."
        rng, lines, took = random.Random(22), self.lines(), []
        order = (list(lines) * (ORDERS // len(lines) + 1))[:ORDERS]
        rng.shuffle(order)
        for i, name in enumerate(order):
            # Not his pace: the allowances of a minute and of a session for what is said without "Hey Jarvis" (20 and
            # 400 orders, 20 and 300 early questions to Claude) are not what this is about.
            c = self.app.control
            c._asks.clear()
            c._early_asks.clear()
            c._asks_all = c._early_all = 0
            t0 = time.monotonic()
            try:
                lines[name](i)
            except AssertionError as e:
                self.fail(f"order {i}, {name}: {e}; held: {self.held()}; before it: {order[max(0, i - 4):i]}; "
                          f"box: {self.box.calls[-4:]}; log: {self.log_rows()[-1]}")
            took.append((name, time.monotonic() - t0))
            c = self.app.control
            self.assertIsNotNone(c, f"order {i}, {name}")
        c = self.app.control
        self.until(lambda: c.session.idle(), "nothing to do")
        self.assertEqual(self.held(), [])
        c._sweep()
        self.assertEqual((c._runs, c.session.beside, c.session.waiting, c.session._question, c.floor.open(), c._ahead),
                         ({}, {}, [], None, [], {}))
        self.assertLessEqual(len(self.talk.conv.later._ran), control_later.KEEP)
        self.assertLessEqual(len(self.talk.conv._orders), 41)
        self.beside(7)                           # quick orders still go beside a long one
        self.volume(8)
        if ORDERS >= 300:
            n = ORDERS // 3
            mean = [sum(s for _, s in part) / n for part in (took[:n], took[-n:])]
            print(f"\n{ORDERS} orders: {mean[0]:.2f} s each at first, {mean[1]:.2f} s at the end")
        self.say("exit control mode", settle=False)
        self.until(lambda: self.app.control is None, "the end")
        gc.collect()

        def left():
            return sorted(t.name for t in threading.enumerate() if t not in self.before)
        end = time.monotonic() + 15              # a line in the box hides itself after some seconds
        while left() and time.monotonic() < end:
            time.sleep(0.1)
        self.assertEqual(left(), [])


class TwoStops(SendBase):
    def test_a_stop_right_after_another_one_is_for_the_new_order(self):
        """It was taken for the first one, heard twice, for 2.5 s: the new order went on."""
        self.begin()
        for word in ("stop", "ruko", "terminate"):
            self.part.hold = threading.Event()
            self.say_only("type it all", [("tap", {}), ("send", {})])
            self.assertTrue(self.part.hold.wait(5))
            run = self.app.control.running
            self.say(word)
            self.until(lambda: run.dropped or run.stop.is_set() or run.stop_at, f"the stop by {word}")
            self.idle()
            self.app.control.stop_word()         # and the next one comes right after this
            self.blocks(3)
        self.assertEqual(self.part.sent, [])


class NoTestChangesTheOthers(unittest.TestCase):
    def test_nothing_is_replaced_for_good_by_an_import(self):
        """`time.sleep = ...` at the top of one file took every wait out of all tests run in the same process."""
        for f in sorted(Path(__file__).parent.glob("*.py")):
            for n in ast.parse(f.read_text(encoding="utf-8")).body:
                for t in n.targets if isinstance(n, ast.Assign) else ():
                    self.assertNotIsInstance(t, ast.Attribute, f"{f.name}:{n.lineno} {ast.unparse(n)[:80]}")


if __name__ == "__main__":
    unittest.main()
