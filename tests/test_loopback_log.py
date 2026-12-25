"""jarvis.loopback's own thread with fake devices and a fake clock: a device another app
holds for itself is logged once, not every minute (1,597 tracebacks in 8.5 days, 42% of
the log, 25 Dec 2026), and tried again every minute. No sound device is touched."""
import sys
import types
import unittest
from unittest import mock

import numpy as np

from jarvis import loopback


class ComError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.hresult = code


IN_USE = ComError(-2004287478)         # AUDCLNT_E_DEVICE_IN_USE, as in his log
GONE = ComError(-2004287484)           # AUDCLNT_E_DEVICE_INVALIDATED


class LoopbackLogTest(unittest.TestCase):
    def run_for(self, seconds, open_device, present=lambda t: True):
        """The loop for `seconds` of fake time. Returns (log records, times it tried)."""
        lb, clock, tries = loopback.Loopback(), {"t": 0.0}, []

        def wait(s):
            clock["t"] += 1.0
            if clock["t"] >= seconds:
                lb._stop.is_set = lambda: True

        def device(dev, name):
            tries.append(clock["t"])
            return open_device(clock["t"])

        lb._stop = mock.Mock(is_set=lambda: False, wait=wait)
        lb._devices = lambda: {"id1": (None, "Line")} if present(clock["t"]) else {}
        with mock.patch.object(loopback.time, "monotonic", lambda: clock["t"]), \
                mock.patch.object(loopback, "_Device", device), \
                mock.patch.dict(sys.modules, {"comtypes": types.SimpleNamespace(
                    CoInitialize=lambda: None)}), \
                self.assertLogs("jarvis", "INFO") as logs:
            loopback.log.info("start")
            lb._loop()
        return logs.records[1:], tries

    def test_a_device_held_for_hours_is_one_line_without_a_traceback(self):
        def held(t):
            raise IN_USE
        logs, tries = self.run_for(4 * 3600, held)
        self.assertEqual(len(logs), 1)
        self.assertIsNone(logs[0].exc_info)
        self.assertIn("another app has it to itself", logs[0].getMessage())
        gaps = [b - a for a, b in zip(tries, tries[1:])]
        self.assertLessEqual(max(gaps), 66)      # freed: the echo reference is back soon

    def test_another_reason_is_another_line(self):
        def fails(t):
            raise IN_USE if t < 600 else OSError("driver")
        logs, _ = self.run_for(3600, fails)
        self.assertEqual(len(logs), 2)
        self.assertIn("OSError: driver", logs[1].getMessage())

    def test_heard_once_it_is_free_and_logged_again_when_taken_again(self):
        def device(t):
            if t < 300 or t > 1000:
                raise IN_USE

            def read():
                if loopback.time.monotonic() > 1000:
                    raise GONE
                return np.zeros(0, np.float32)
            return mock.Mock(rate=48000, read=read)
        logs, _ = self.run_for(3600, device)
        lines = [r.getMessage() for r in logs]
        self.assertEqual([x.split(":")[1].split()[0] for x in lines],
                         ["can't", "hearing", "lost", "can't"])
        self.assertFalse(any(r.exc_info for r in logs))

    def test_plugged_in_again_is_tried_at_once(self):
        def held(t):
            raise IN_USE
        _, tries = self.run_for(3000, held, present=lambda t: not 2000 < t < 2020)
        self.assertLess(min(t for t in tries if t > 2020), 2030)


if __name__ == "__main__":
    unittest.main()
