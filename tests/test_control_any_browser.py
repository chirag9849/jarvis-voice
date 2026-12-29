"""Control mode with the browser that is on this PC, whichever it is (a friend without Brave). The made-up PC of
tests/fake_world.py; no window, no page."""
from __future__ import annotations

import copy

from jarvis import control_world as cw, whichbrowser as wb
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


    def test_brave_beside_it_is_another_browser(self):
        self.drive("Chrome")
        self.assertIn("brave.exe", cw.browsers())
        self.assertNotIn("chrome.exe", cw.browsers())
        wb.use(None)
        self.assertEqual(cw.browser(), "brave.exe")
        self.assertIn("chrome.exe", cw.browsers())
        self.assertNotIn("brave.exe", cw.browsers())
