"""His answers to Jarvis's own questions (design note: "for a lot of the follow-up
questions ... it almost never works"; jarvis.answers, app wiring, the profile setting
from "remember ...", the eyes' profile pick). The cases are his real ones from the
command log. Fakes only: no windows, no Claude, no eyes."""
import sys
import unittest
from unittest import mock

from jarvis import profiles

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from test_extras_wiring import app_with_extras, decide  # noqa: E402


class AppAnswerTest(unittest.TestCase):
    def pending(self, a, question, request):
        entry = {}
        a._ask_back(request, question, None, entry)
        p, a._pending = a._pending, None
        return p

    def test_never_mind_closes_the_question(self):
        a, mod = app_with_extras()
        p = self.pending(a, "Which show?", "Play Netflix.")
        entry = decide(a, mod, "Never mind.", pending=p)
        a.brain.decide.assert_not_called()
        self.assertEqual(entry["outcome"], "cancelled by his answer")
        self.assertIsNone(a._pending)
        a._flash.assert_called_with("Okay, I'll leave it.")

    def test_never_mind_to_any_question(self):
        a, mod = app_with_extras()
        p = self.pending(a, "Which one: A, or B?", "play the video")
        entry = decide(a, mod, "nothing", pending=p)
        self.assertEqual(entry["outcome"], "cancelled by his answer")
        a.brain.decide.assert_not_called()


class RememberedProfileTest(unittest.TestCase):
    def test_remember_words_set_the_profile(self):
        # 2026-11-23 22:32: saved as a note only Claude reads; Netflix kept asking.
        for t in ("Remember to always pick the third profile in Netflix.",
                  "always pick the third profile on netflix",
                  "remember my netflix profile is the third one"):
            self.assertEqual(profiles.parse(t), ("stream_profile", {
                "site": "netflix", "op": "set", "name": "", "place": 3}), t)

    def test_claude_remember_becomes_the_setting(self):
        a, mod = app_with_extras(("remember", {"text": "Always pick the third profile in "
                                                       "Netflix.", "kind": "rule"}))
        with mock.patch("jarvis.extras.match", return_value=None), \
                mock.patch("jarvis.extras.enabled", return_value=True), \
                mock.patch("jarvis.extras.asks", lambda t, names: profiles.asks(t) if names == ("profiles",) else None), \
                mock.patch("jarvis.fastlane.enabled", return_value=False), \
                mock.patch("jarvis.extras.answer_pending", return_value=None):
            entry = decide(a, mod, "Remember to always pick the third profile in Netflix.")
        self.assertEqual(entry["tool"], "stream_profile")
        self.assertEqual(entry["args"]["place"], 3)
        self.assertEqual(entry["model_said"][0], "remember")


if __name__ == "__main__":
    unittest.main()
