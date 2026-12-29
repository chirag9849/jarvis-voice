"""Attack 7, his work: after one step that the model got wrong, can he have his work back, and does the box say what
was really done? (2026-12-22.) Made-up PC, desk and Claude: no window, key, voice, network or model."""
import os
import tempfile
import unittest

from jarvis import timers
from tests.test_control_world import Base as WBase

FOUR = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Gmail", "front": True}],
        "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "Inbox", "showing": True}],
        "timers": [{"minutes": 10, "name": "pasta", "text": ""}, {"minutes": 200, "name": "", "text": "call the bank"},
                   {"minutes": 300, "name": "", "text": "take the medicine"}]}


class Timers(WBase):
    pass


    def test_the_real_ones_come_back_with_their_end(self):
        now = [1_000_000.0]
        had = timers.FILE
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        timers.FILE = os.path.join(tmp.name, "timers.json")
        try:
            timers.enable({}, clock=lambda: now[0])
            timers._timers.clear()
            a = timers.add(600, "pasta")
            timers.cancel_id(a["id"])
            now[0] += 100
            timers.put_back([{**a, "label": "x"}])
            self.assertEqual(timers.active(), [a])
            timers.put_back([a])                         # never twice
            self.assertEqual(len(timers.active()), 1)
            with self.assertRaises(ValueError):
                timers.add(3 * 86400, kind="reminder", text="x")
            self.assertTrue(timers.add(3 * 86400, kind="reminder", text="x", most_days=9))
        finally:
            timers._timers.clear()
            timers._on, timers.FILE = False, had


if __name__ == "__main__":
    unittest.main()
