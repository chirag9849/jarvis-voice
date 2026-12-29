"""Control mode: "open a new tab" acts at once when his browser is in front (25 Dec 2026). A whole order only, both
hearings, and with every check of the key itself; everything beside it still goes to Claude. Nothing real is pressed."""
import unittest
from unittest import mock

from test_control_talk import TalkBase

class NewTab(TalkBase):
    def front(self, exe):
        """The first window in front is another program."""
        self.fake.windows[0].front, self.fake.windows[1].front = exe == "brave", exe != "brave"

    def hit(self, text, alt=None):
        return self.talk.local(text, alt)

    def test_the_ways_he_says_it(self):
        self.begin()
        for t in ("Open new tab.", "Go to new tab", "Open a new tab on Brave.", "please open a new tab in the browser",
                  "नए tab में जाओ।", "nae tab men jao।", "naya tab kholo", "Hey Jarvis, open a new tab"):
            self.assertEqual(self.hit(t, t), ("press_keys", {"keys": "ctrl+t"}), t)
        self.assertIsNotNone(self.hit("nae tab men jao।", "नए tab में जाओ।"))

    def test_anything_beside_it_is_claudes(self):
        self.begin()
        for t in ("open three more new tabs", "open a new tab of YouTube", "open the third result and close the tab",
                  "open a new tab and search for shoes", "go to the new tab", "open another tab", "don't open a new tab",
                  "why did you open a new tab", "I opened a new tab", "new tab", "close the new tab", "open a new tab in Word",
                  "write open a new tab", "open a new tab on the third monitor", "close this tab", "tab band karo"):
            self.assertNotEqual((self.hit(t, t) or [""])[0], "press_keys", t)

    def test_two_hearings_that_differ_are_claudes(self):
        self.begin()
        self.assertIsNone(self.hit("Go to new tab.", "Hold the new tab."))
        self.assertIsNone(self.hit("Open a new", "Open a new tab"))

    def test_another_program_in_front_is_claudes(self):
        self.begin()
        self.front("word")
        self.assertIsNone(self.hit("open a new tab", "open a new tab"))
        self.front("brave")
        self.assertIsNotNone(self.hit("open a new tab", "open a new tab"))

    def test_going_to_one_may_mean_the_empty_one_that_is_open(self):
        self.begin()
        self.fake.tabs[1].title = "New Tab"
        for t in ("go to new tab", "nae tab men jao"):
            self.assertIsNone(self.hit(t, t), t)
        self.assertIsNotNone(self.hit("open a new tab", "open a new tab"))

    def test_a_number_is_clicked_at_once_only_while_the_numbers_show(self):
        from jarvis import labels
        from jarvis.control_talk import Talk
        for hit, shown, mine in ((("labels", {"op": "show"}), False, True), (("labels", {"op": "click", "n": 5}), True, True),
                                 (("labels", {"op": "click", "n": 5}), False, False), (("labels", {"op": "click", "name": "Rohan"}), True, False)):
            with mock.patch.object(labels, "_showing", return_value=shown):
                self.assertEqual(Talk._numbers(hit), mine, hit)

    def test_while_a_step_waits_for_his_yes_nothing_is_local(self):
        self.begin()
        with mock.patch.object(type(self.talk.permit), "waits", True):
            self.assertIsNone(self.hit("open a new tab", "open a new tab"))

if __name__ == "__main__":
    unittest.main()
