"""The next command after "Hey Jarvis, open control mode" must not be lost (22 Dec 2026).

While the opening phrase is still being understood the listener is busy and used to keep no
sound, so a command said 0.6 s or more after it (the hearing is slow) was gone. Now the sound
is kept (bounded) and replayed into control mode once it is on, a command in the same breath
is taken, and a short 0.3 s gap still opens the mode. Same fakes as test_control_live."""
import threading
import time
import unittest

import numpy as np

from jarvis import listener
from test_control_live import Base, WAIT
from test_rewake import block


class OpenGapTest(Base):
    def setUp(self):
        super().setUp()
        vad = self.lis.vad                    # speech by the block itself, so a replay is true
        vad.accept_waveform = lambda x: setattr(vad, "speech", bool(np.max(np.abs(x)) > 0.1))

    def feed(self, n, speech):
        for _ in range(n):
            self.lis._step(block() if speech else np.zeros(listener.BLOCK, np.float32), self.app)

    def run_case(self, gap_blocks, slow=0.3):
        """Wake, "open control mode", then `gap_blocks` of silence and "open calculator",
        all said while the hearing of the first phrase takes `slow` seconds."""
        hold, heard = threading.Event(), threading.Event()
        real = self.app.handle

        def slow_handle(text, meta=None, *a, **k):
            heard.set()
            if self.app.control is None:
                hold.wait(WAIT)
            return real(text, meta, *a, **k)
        self.app.handle = slow_handle
        self.app._flash = lambda *a, **k: None
        self.final.now = "Open control mode."
        self.wake()
        self.lis.online.text = "open control mode"
        self.feed(12, True)
        self.feed(3, False)
        self.until(heard.is_set, "the opening phrase")       # its words are read: the next ones may come
        self.assertIsNone(self.app.control)
        # He goes on while it is still being heard
        self.final.now = "open calculator"
        self.lis.online.text = "open calculator"
        self.feed(gap_blocks, False)
        self.feed(12, True)
        self.feed(3, False)
        time.sleep(slow)
        hold.set()
        self.until(lambda: self.app.control is not None and self.lis.state == "idle", "mode on")
        end = time.monotonic() + 3
        while time.monotonic() < end and self.tools.did != ["open calculator"]:
            self.feed(1, False)
            time.sleep(0.02)
        self.assertEqual(self.tools.did, ["open calculator"])

    def test_gap_06(self):
        self.run_case(8)

    def test_gap_2s_slow(self):
        self.run_case(25, slow=1.0)

    def test_gap_03(self):
        self.run_case(4)

    def test_bounded_and_dropped_when_it_does_not_open(self):
        lis = self.lis
        lis.state = "busy"
        for _ in range(500):
            lis._keep_busy_sound(block(), None)
        self.assertLessEqual(len(lis._busy_sound), int(listener.BUSY_KEEP_S * listener.RATE
                                                       / listener.BLOCK) + 1)
        lis.state = "idle"
        lis.control = None
        lis._step(block(), self.app)
        self.assertEqual(len(lis._busy_sound), 0)


class SameBreathTest(Base):
    def test_open_and_then_a_request(self):
        self.app._flash = lambda *a, **k: None
        for said in ("Open control mode and open calculator.",
                     "Open control mode, open calculator."):
            self.app.handle(said, {"strong": True, "gen": 0})
            self.assertIsNotNone(self.app.control, said)
            self.until(lambda: self.tools.did == ["open calculator."], said)
            self.app.control.end(quiet=True)
            self.tools.did.clear()
            self.app.control = None
            self.lis.control = None

    def test_unsure_wake_needs_the_whole_phrase(self):
        self.app._flash = lambda *a, **k: None
        self.app.handle("Open control mode and open calculator.",
                        {"strong": True, "gen": 0, "unsure": True})
        self.assertIsNone(self.app.control)


if __name__ == "__main__":
    unittest.main()
