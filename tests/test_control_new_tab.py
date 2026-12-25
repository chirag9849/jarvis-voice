"""Control mode: "open a new tab" acts at once when his browser is in front (25 Dec 2026). A whole order only, both
hearings, and with every check of the key itself; everything beside it still goes to Claude. Nothing real is pressed."""
import json
import unittest
from unittest import mock

import fake_tools  # noqa: F401
from jarvis.control_parts import Done
from test_control_talk import PC_NOW, TalkBase, opens

SAY = [("say", {"text": "ok"})]


class NewTab(TalkBase):
    def front(self, exe):
        """The first window in front is another program."""
        self.fake.windows[0].front, self.fake.windows[1].front = exe == "brave", exe != "brave"

    def hit(self, text, alt=None):
        return self.talk.local(text, alt)

    def test_it_goes_at_once_and_claude_is_not_asked(self):
        self.begin()
        self.tell("open a new tab")
        self.assertEqual((self.fake.keys, self.claude.requests), (["ctrl+t"], []))
        row = self.log_rows()[-1]
        self.assertEqual((row["tool"], row["source"], row["outcome"]), ("press_keys", "fast", "done"))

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

    def test_while_a_step_waits_for_his_yes_nothing_is_local(self):
        self.begin()
        with mock.patch.object(type(self.talk.permit), "waits", True):
            self.assertIsNone(self.hit("open a new tab", "open a new tab"))

    def test_a_key_that_did_not_go_is_told_to_claude(self):
        self.begin()
        self.claude.replies["open a new tab"] = [SAY]
        self.hands.run = lambda *a: Done(False, "He is typing.")
        self.say("open a new tab")
        self.idle()
        self.assertEqual(self.fake.keys, [])
        self.assertIn("couldn't", json.dumps(self.claude.requests[-1]["messages"][-1]))

    def test_a_key_that_wants_a_yes_is_not_pressed(self):
        self.begin()
        self.claude.replies["open a new tab"] = [SAY]
        self.hands.run = lambda *a: Done(False, "Not done yet.", ask="Press ctrl+t in Brave?")
        self.say("open a new tab")
        self.idle()
        self.assertEqual((self.fake.keys, len(self.claude.requests)), ([], 1))

    def test_a_key_that_showed_nothing_is_not_pressed_again(self):
        self.begin()
        self.hands.run = lambda *a: Done(False, "Pressed ctrl+t, but nothing changed.", unsure=True)
        self.tell("open a new tab")
        self.assertEqual((self.claude.requests, self.box.up), ([], "Pressed ctrl+t, but nothing changed."))

    def test_another_window_that_came_up_gets_no_key(self):
        self.begin()
        real = self.talk._press
        self.talk._press = lambda *a: (self.front("word"), real(*a))[1]
        self.claude.replies["open a new tab"] = [SAY]
        self.say("open a new tab")
        self.idle()
        self.assertEqual((self.fake.keys, len(self.claude.requests)), ([], 1))

    def test_normal_jarvis_never_learns_the_key(self):
        from jarvis import nearcmd, selflearn
        self.assertTrue(selflearn.allowed_action("press_keys", {"keys": "ctrl+t"}))      # why not
        self.assertIn("press_keys", nearcmd._NEVER_TOOLS)

    def test_what_comes_next_knows_of_it(self):
        self.begin()
        self.tell("open a new tab")
        self.tell("and now calculator please", opens("calculator"))
        self.assertIn("open a new tab", json.dumps(self.claude.requests[-1]["messages"]).lower())


if __name__ == "__main__":
    unittest.main()
