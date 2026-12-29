"""Control mode: "open / switch to / go to / full screen / close <app>" acts at once when the whole order is just that and
the name is one app (25 Dec 2026: 5 to 24 s each through Claude). Everything else still goes to Claude, and closing asks
whatever it asked before. Nothing real is touched."""
import unittest
from unittest import mock

from jarvis import quicklane
from test_control_talk import PC_NOW, TalkBase

NAMES = ["Excel", "Notepad", "Word", "Brave", "Photoshop", "Task Manager"]


class AppOrder(TalkBase):
    scene = dict(PC_NOW, windows=PC_NOW["windows"] + [
        {"id": "w3", "exe": "EXCEL.EXE", "title": "Prices.xlsx - Excel"},
        {"id": "w4", "exe": "notepad.exe", "title": "a.txt - Notepad"},
        {"id": "w5", "exe": "notepad.exe", "title": "b.txt - Notepad"}])

    def setUp(self):
        super().setUp()
        quicklane.enable(True, names=lambda: NAMES)
        self.addCleanup(quicklane.enable, False)

    def hit(self, text, alt=None):
        got = self.talk.local(text, alt or text)
        return got and (got[0], got[1].get("id") or got[1].get("ids") or got[1].get("action"))

    def test_the_plain_orders(self):
        self.begin()
        for t in ("switch to Excel", "Go to Excel.", "Hey Jarvis, switch to the Excel", "please go to excel"):
            self.assertEqual(self.hit(t), ("switch", "w3"), t)
        self.assertEqual(self.hit("close Excel"), ("close", ["w3"]))
        self.assertEqual(self.hit("full screen Brave"), ("app_control", "full_screen"))

    def test_anything_else_is_claudes(self):
        self.begin()
        for t in ("open the file I sent Rohan", "open Claude and type hello", "close all tabs", "close this",
                  "close it", "close YouTube", "close Notepad", "switch to Notepad", "close Photoshop",
                  "close Excel and Word", "close the Excel file", "close Excel without saving", "close the tab",
                  "go to the Rohan chat", "switch to the Excel window", "close the Excel window", "full screen Excel", "don't close Excel", "why did you close Excel",
                  "close Task Manager"):
            self.assertNotIn((self.hit(t) or ("",))[0], ("switch", "close", "app_control"), t)

    def test_two_hearings_that_differ_are_claudes(self):
        self.begin()
        self.assertIsNone(self.hit("close Excel", "close Word"))
        self.assertIsNone(self.hit("close Excel", "close Excel and Word"))

    def test_without_the_quick_lane_all_is_claudes(self):
        self.begin()
        quicklane.enable(False)
        self.assertIsNone(self.hit("close Excel"))

    def test_unsaved_work_stays_open_and_he_is_asked(self):
        self.begin()
        self.tell("close Word")
        self.assertIn("w2", self.open_ids()[0])

    def test_they_are_done_and_seen(self):
        self.begin()
        self.tell("close Excel")
        self.assertNotIn("w3", self.open_ids()[0])
        self.assertIn("Closed Excel", self.log_rows()[-1]["outcome"])
        self.tell("go to Word")
        self.assertEqual(self.world.snapshot().front, "w2")

    def test_a_program_that_asks_is_not_called_closed(self):
        self.begin()
        self.fake.saved[next(w.hwnd for w in self.fake.windows if w.id == "w3")] = False
        with mock.patch.object(self.fake, "unsaved", lambda w: False):
            self.tell("close Excel")
        self.assertIn("still open", self.log_rows()[-1]["outcome"])

    def test_second_brain_stays_open(self):
        self.begin()
        with mock.patch.object(self.fake, "refusal", lambda w: "That's Second Brain, so I didn't close it."):
            self.tell("close Excel")
        self.assertIn("w3", self.open_ids()[0])


if __name__ == "__main__":
    unittest.main()
