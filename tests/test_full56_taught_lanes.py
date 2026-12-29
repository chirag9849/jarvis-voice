"""A rule he teaches wins over a lane that answers before Claude (full run 2026-12-22): only
Claude reads his rules, so "when I say open Spotify, put it on the second screen" was saved, said
to be saved, and never followed once a lane took "Open Spotify". Made-up rules only."""
import unittest
from unittest import mock

from jarvis import fastlane, memory, quicklane
from tests.wired import item, run, st, wired_app


def rules(*r):
    return mock.patch.object(memory, "TAUGHT", list(r))


class TaughtRuleFirst(unittest.TestCase):
    def setUp(self):
        quicklane.enable({"enabled": True}, names=lambda: {"spotify": "Spotify"})
        self.addCleanup(quicklane.enable, False)

    def asked(self, said, *r):
        a, mod = wired_app()
        with rules(*r):
            run(a, mod, said, {"alt": said})
        return a.brain.decide.called

    def test_a_defined_phrase_goes_to_claude(self):
        self.assertFalse(self.asked("Open Spotify."))
        self.assertTrue(self.asked("Open Spotify.",
                                   "When the user says open Spotify, open it on monitor 2"))

    def test_a_standing_rule_about_the_same_words(self):
        self.assertTrue(self.asked("Open Spotify.", "Always open Spotify on monitor 2"))

    def test_other_rules_leave_the_lane_alone(self):
        self.assertFalse(self.asked(
            "Open Spotify.", "Always open Outlook on monitor 2",
            "When the user says movie night, open Spotify on the projector",
            "PC volume and Netflix volume are different"))

    def test_the_fast_lane_too(self):
        now = st(item("spotify"))
        self.assertIsNotNone(fastlane.decide("Next", None, now))
        with rules("When the user says next, play the next episode on Netflix"):
            self.assertIsNone(fastlane.decide("Next", None, now))
            self.assertIsNotNone(fastlane.decide("Pause", None, now))


if __name__ == "__main__":
    unittest.main()
