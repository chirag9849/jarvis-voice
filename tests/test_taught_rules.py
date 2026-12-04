"""Rules he teaches must work (design note: "if I ask it to learn a rule, it doesn't
properly learn it ... Fix it once and for all properly"). On 2026-11-26 19:30-20:01 he
taught "scroll means scroll the current tab" four times; Claude followed it for plain
"Scroll" every time and the after-check (has_evidence) threw it away, because "scroll"
wasn't a word that asks for an app control. Now the phrases a rule defines are a
request. Temp memory files only: never data/."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import brain, memory

HIS = [
    "When the user says scroll, scroll the current thing on screen (the page or window "
    "in front)",
    "When the user says \"scroll\" or \"scroll tab\", scroll the current tab or window in "
    "front, whatever app it is (both mean the same command)",
]


class PhrasesTest(unittest.TestCase):
    def test_phrases_from_his_rules(self):
        self.assertEqual(brain.taught_phrases(HIS), {"scroll", "scroll tab"})

    def test_other_shapes(self):
        got = brain.taught_phrases([
            "lights off means turn off the speaker and the projector",
            "If I say movie night, open Netflix on the projector",
            "Whenever I say chill, play my liked songs"])
        self.assertEqual(got, {"lights off", "movie night", "chill"})

    def test_whole_sentence_only(self):
        self.assertTrue(brain.taught_says("Scroll.", HIS))
        self.assertTrue(brain.taught_says("scroll tab please", HIS))
        self.assertTrue(brain.taught_says("Okay. Scroll.", HIS))
        for t in ("I was scrolling Instagram", "scroll is broken", "stop scrolling",
                  "the scroll bar"):
            self.assertFalse(brain.taught_says(t, HIS), t)
        self.assertFalse(brain.taught_says("Scroll", []))


class AfterCheckTest(unittest.TestCase):
    def test_claude_following_his_rule_is_kept(self):
        with mock.patch.object(memory, "TAUGHT", HIS):
            self.assertEqual(
                brain.sanity_check("Scroll", "app_control",
                                   {"app": "brave", "action": "scroll_down"}),
                ("app_control", {"app": "brave", "action": "scroll_down"}))
        with mock.patch.object(memory, "TAUGHT", ["lights off means turn off the speaker"]):
            self.assertTrue(brain.has_evidence("app_control", "Lights off"))
            self.assertFalse(brain.has_evidence("app_control", "the lights are off"))


class PublishTest(unittest.TestCase):
    def test_a_test_memory_never_changes_his_rules(self):
        with mock.patch.object(memory, "TAUGHT", ["his own"]):
            with tempfile.TemporaryDirectory() as tmp:
                m = memory.Memory(Path(tmp) / "memory.json")
                m.learn_rule("When the user says zap, pause everything")
            self.assertEqual(memory.TAUGHT, ["his own"])

    def test_his_memory_publishes_on_learn_and_forget(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(memory, "DATA_DIR", Path(tmp)), \
                mock.patch.object(memory, "TAUGHT", []):
            m = memory.Memory()
            m.learn_rule("When the user says zap, pause everything")
            self.assertEqual(brain.taught_phrases(), {"zap"})
            m.forget_rule("zap")
            self.assertEqual(brain.taught_phrases(), set())


if __name__ == "__main__":
    unittest.main()
