"""The take and its checks (jarvis.phrase_train), made-up sound only."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis import phrase_train as pt  # noqa: E402

RATE = pt.RATE


def _noise(seconds, amp, seed):
    rng = np.random.default_rng(seed)
    return rng.uniform(-amp, amp, int(seconds * RATE)).astype(np.float32)


def speech_take(seed, seconds=2.0, amp=0.3):
    return np.concatenate([_noise(0.3, 0.0005, seed), _noise(seconds, amp, seed + 1),
                           _noise(1.5, 0.0005, seed + 2)])


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeVad:
    """Speech while blocks are loud, until END_SILENCE_S of quiet."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.on, self.quiet = False, 0

    def accept_waveform(self, x):
        if float(np.sqrt(np.mean(x ** 2))) > 0.004:
            self.on, self.quiet = True, 0
        elif self.on:
            self.quiet += 1
            if self.quiet * 0.08 >= pt.END_SILENCE_S:
                self.on = False

    def is_speech_detected(self):
        return self.on

    def empty(self):
        return True

    def pop(self):
        pass


class FakeRec:
    """One take per flush(); reading past it gives quiet. Each read is 80 ms on the clock."""

    def __init__(self, takes, clock):
        self.takes, self.clock = list(takes), clock
        self.cur, self.pos = np.zeros(0, np.float32), 0
        self.vad = FakeVad()
        self.on_level = lambda v: None

    def flush(self):
        self.cur = self.takes.pop(0) if self.takes else np.zeros(0, np.float32)
        self.pos = 0

    def _read(self):
        self.clock.t += 0.08
        blk = self.cur[self.pos:self.pos + pt.BLOCK]
        self.pos += pt.BLOCK
        if len(blk) < pt.BLOCK:
            blk = np.concatenate([blk, _noise((pt.BLOCK - len(blk)) / RATE, 0.0005, 99)])
        return blk.astype(np.float32)


class Done:
    def wait(self, *_):
        return True


class FakeOverlay:
    def __init__(self):
        self.calls = []

    def message(self, text, status="Jarvis", error=False):
        self.calls.append(("message", text, status))

    def prompt(self, text, status, note=None):
        self.calls.append(("prompt", text, status, note))

    def thinking(self, text=None):
        self.calls.append(("thinking", text))

    def level(self, v):
        pass

    def hide(self):
        return Done()

    def close(self):
        self.calls.append(("close",))

    def texts(self, kind):
        return [c for c in self.calls if c[0] == kind]


class TakeTest(unittest.TestCase):
    def test_take_line_keeps_a_pause_after_hey_jarvis(self):
        clock = Clock()
        take = np.concatenate([_noise(0.4, 0.0005, 1), _noise(0.7, 0.3, 2),
                               _noise(0.6, 0.0005, 3), _noise(1.2, 0.3, 4)])
        rec = FakeRec([take], clock)
        rec.flush()
        clip, info = pt.take_line(rec, clock=clock)
        self.assertEqual(info, {})
        a, b = pt.speech_span(clip)
        self.assertGreater((b - a) / RATE, 2.3)          # both parts, the pause between

    def test_take_line_with_no_speech_waits_then_gives_up(self):
        clock = Clock()
        rec = FakeRec([], clock)
        rec.flush()
        clip, info = pt.take_line(rec, clock=clock)
        self.assertIsNone(clip)
        self.assertTrue(info["waited"])
        self.assertLess(clock.t, pt.WAIT_S + 1)

    def test_check_take(self):
        good = speech_take(1)
        self.assertEqual(pt.check_take(good, "Hey Jarvis, pause the video.", {}), (True, ""))
        self.assertIn("quiet", pt.check_take(good * 0.05, "x y", {})[1])
        loud = good.copy()
        loud[:2000] = 1.0
        self.assertIn("clipped", pt.check_take(loud, "x y", {})[1])
        short = np.concatenate([_noise(0.3, 0.0005, 1), _noise(0.4, 0.3, 2)])
        self.assertIn("cut short",
                      pt.check_take(short, "Hey Jarvis, open Think School on YouTube.", {})[1])
        self.assertFalse(pt.check_take(None, "x", {"waited": True})[0])
        self.assertIn("too long", pt.check_take(good, "x", {"cut_off": True})[1])


if __name__ == "__main__":
    unittest.main()
