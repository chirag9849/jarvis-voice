"""Control mode with the browser that is on this PC, whichever it is (a friend without Brave). The made-up PC of
tests/fake_world.py; no window, no page."""
from __future__ import annotations

import copy
import json

from jarvis import control_brain, control_world as cw, whichbrowser as wb
from tests import test_control_world as t

PATHS = {"Chrome": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
         "Edge": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
         "Vivaldi": r"C:\Program Files\Vivaldi\Application\vivaldi.exe",
         "Opera": r"C:\Program Files\Opera\opera.exe",
         "Firefox": r"C:\Program Files\Mozilla Firefox\firefox.exe"}


class AnyBrowser(t.Base):
    def drive(self, name):
        wb.use(wb.Browser(PATHS[name], wb.kind_of(PATHS[name]), "test"))

    def setUp(self):
        self.addCleanup(wb.use, None)

    def scene(self, world):
        """The same scene with the browser that is driven."""
        w = copy.deepcopy(world)
        for x in w["windows"]:
            if x["exe"] == "brave.exe":
                x["exe"] = wb.exe()
        return w

    def every(self):
        for name in PATHS:
            self.drive(name)
            with self.subTest(name):
                self.assertEqual(cw.called(), name)
                yield name

    def test_its_tabs_are_listed_and_closed_one_by_one(self):
        for _ in self.every():
            self.make(self.scene(t.YT))
            text = self.world.snapshot().text()
            for part in ("YouTube 1 of 3", "YouTube 3 of 3", "t4"):
                self.assertIn(part, text)
            got = self.do("close", {"ids": ["t1", "t3"]}, "close the first and second YouTube tabs")
            self.assertTrue(got.ok, got.text)
            self.assertTrue({"t2", "t4", "w1"} <= self.ids())
            self.assertFalse({"t1", "t3"} & self.ids())

    def test_all_of_it_is_never_closed_for_one_page(self):
        for name in self.every():
            self.make(self.scene(t.TWO))
            got = self.do("close", {"ids": ["w1"]}, "close the thesis")
            self.assertIn(name, got.ask)
            self.assertIn("w1", self.ids())

    def test_brave_beside_it_is_another_browser(self):
        self.drive("Chrome")
        self.assertIn("brave.exe", cw.browsers())
        self.assertNotIn("chrome.exe", cw.browsers())
        wb.use(None)
        self.assertEqual(cw.browser(), "brave.exe")
        self.assertIn("chrome.exe", cw.browsers())
        self.assertNotIn("brave.exe", cw.browsers())

    def test_claude_reads_its_name_only(self):
        for name in self.every():
            self.make(self.scene(t.YT))
            told = json.dumps(self.world.specs()) + self.world.snapshot().text() + control_brain.Conversation(
                object(), [], None, model="m", look_model="", count=lambda *a: 0.0,
                switches={"prompt": "long", "ledger": "off"})._prompt()
            self.assertIn(name, told)
            self.assertNotIn("Brave", told)
            for text in (self.do("switch", {"id": "t1"}, "go to the first YouTube tab").text,
                         self.do("close", {"ids": ["t4"]}, "close the news tab").text):
                self.assertNotIn("Brave", text)
