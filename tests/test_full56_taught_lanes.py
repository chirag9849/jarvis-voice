"""A rule he teaches wins over what a local lane learnt before it (full run 2026-12-22):
the lanes answer before Claude, and only Claude reads his rules, so "when I say play
Netflix, put it on the second screen" was saved, said to be saved, and never followed once
"Play Netflix" was a habit. Made-up rules and history only."""
import unittest
from unittest import mock

from jarvis import fastlane, memory
from tests.test_habits import Lane, history, item, run, st, wired_app


def rules(*r):
    return mock.patch.object(memory, "TAUGHT", list(r))


class TaughtRuleFirst(unittest.TestCase):
    def asked(self, said, *r):
        a, mod = wired_app()
        with Lane(history()), rules(*r):
            run(a, mod, said)
        return a.brain.decide.called

    def test_a_defined_phrase_goes_to_claude(self):
        self.assertFalse(self.asked("Play Netflix."))
        self.assertTrue(self.asked("Play Netflix.",
                                   "When the user says play Netflix, open it on monitor 2"))

    def test_a_standing_rule_about_the_same_words(self):
        self.assertTrue(self.asked("Play Netflix.", "Always play Netflix on monitor 2"))

    def test_other_rules_leave_the_habit_alone(self):
        self.assertFalse(self.asked(
            "Play Netflix.", "Always open Outlook on monitor 2",
            "When the user says movie night, play Netflix on the projector",
            "PC volume and Netflix volume are different"))

    def test_the_fast_lane_too(self):
        now = st(item("spotify"))
        self.assertIsNotNone(fastlane.decide("Next", None, now))
        with rules("When the user says next, play the next episode on Netflix"):
            self.assertIsNone(fastlane.decide("Next", None, now))
            self.assertIsNotNone(fastlane.decide("Pause", None, now))


if __name__ == "__main__":
    unittest.main()
