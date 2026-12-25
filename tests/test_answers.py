"""His answers to Jarvis's own questions (design note: "for a lot of the follow-up
questions ... it almost never works"; jarvis.answers, app wiring, the profile setting
from "remember ...", the eyes' profile pick). The cases are his real ones from the
command log. Fakes only: no windows, no Claude, no eyes."""
import sys
import unittest
from unittest import mock

from jarvis import answers, profiles
from jarvis.tools import Plan

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from test_extras_wiring import app_with_extras, decide  # noqa: E402

NETFLIX_Q = "What should I put on Netflix?"


class SlotTest(unittest.TestCase):
    def test_which_show_questions_have_a_slot(self):
        self.assertEqual(answers.slot_for(NETFLIX_Q, "Open Netflix on third monitor."),
                         {"site": "netflix", "monitor": 3})
        self.assertEqual(answers.slot_for("Which show?", "Play Netflix.")["site"], "netflix")
        self.assertEqual(answers.slot_for("Which song or artist should I play on Spotify?",
                                          "play something")["site"], "spotify")
        self.assertEqual(answers.slot_for("Which show or film on Apple TV?", "")["site"],
                         "appletv")

    def test_other_questions_have_none(self):
        for q, req in (("Which one: A, or B, or C?", "play the video"),
                       ("Netflix's next episode, or the next one from your drives?", "next"),
                       ("Which show?", "play something"),          # no site: Claude
                       ("What volume should I set Spotify to?", "spotify volume"),
                       ("Send hi to Mom? Say 'allowed, allowed'.", "")):
            self.assertIsNone(answers.slot_for(q, req), q)


class FillTest(unittest.TestCase):
    slot = {"site": "netflix", "monitor": 3}

    def test_already_open_plays_it_on_his_screen(self):
        # 2026-11-22 13:03: Claude made up "Hannibal" and the question came back.
        got = answers.fill(self.slot, "Uh, the screen that's already open on my browser.",
                           "the screen that's already open on my browser.")
        self.assertEqual(got, ("steps", {"steps": [
            {"tool": "window", "args": {"action": "move", "app": "Netflix", "monitor": 3}},
            {"tool": "media", "args": {"action": "play", "app": "netflix"}}]}))
        self.assertEqual(answers.fill({"site": "netflix", "monitor": None}, "continue"),
                         ("media", {"action": "play", "app": "netflix"}))
        self.assertEqual(answers.fill({"site": "spotify", "monitor": None}, "whatever's on"),
                         ("spotify_resume", {}))

    def test_a_title_fills_the_request(self):
        self.assertEqual(answers.fill(self.slot, "Breaking Bad.", "Breaking Bad."),
                         ("netflix_open", {"title": "Breaking Bad", "monitor": 3}))
        self.assertEqual(answers.fill(self.slot, "Uh, play Dark on Netflix please."),
                         ("netflix_open", {"title": "Dark", "monitor": 3}))
        self.assertEqual(answers.fill({"site": "spotify", "monitor": None},
                                      "Save Your Tears", "Save your tears."),
                         ("spotify_play", {"query": "Save Your Tears"}))
        self.assertEqual(answers.fill({"site": "prime", "monitor": None}, "The Boys"),
                         ("streaming", {"site": "prime", "op": "play", "title": "The Boys"}))

    def test_never_mind_ends_it(self):
        for t in ("No.", "Never mind.", "cancel", "leave it", "rehne do"):
            self.assertEqual(answers.fill(self.slot, t), "", t)
            self.assertTrue(answers.is_cancel(t), t)
        self.assertFalse(answers.is_cancel("No Country for Old Men"))

    def test_not_a_title_goes_to_claude(self):
        for t, alt in (("He joined us.", None),                 # a TV line (17 Nov 18:16)
                       ("Pause.", "Pause"),                     # a new command
                       ("Dark on YouTube", None),               # somewhere else
                       ("I wanted to play a Prime Video right now and it just did "
                        "everything it could", None),
                       ("See they want.", "See them what?"),    # hearings disagree
                       ("yes", "yes")):
            self.assertIsNone(answers.fill(self.slot, t, alt), t)

    def test_a_profile_answer_saves_it_then_plays(self):
        got = answers.fill({"site": "netflix", "monitor": None}, "Profile three", "Profile 3")
        self.assertEqual(got, ("steps", {"steps": [
            {"tool": "stream_profile", "args": {"site": "netflix", "op": "set", "name": "",
                                                "place": 3}},
            {"tool": "media", "args": {"action": "play", "app": "netflix"}}]}))


class DidItHimselfTest(unittest.TestCase):
    def test_done_or_got_it_is_no_title(self):
        slot = {"site": "netflix", "monitor": None}
        for said in ("Done.", "Got it.", "found it", "Okay, done", "Found it, thanks"):
            self.assertIsNone(answers.fill(slot, said), said)
        self.assertEqual(answers.fill(slot, "Found"), ("netflix_open", {"title": "Found"}))


class AppAnswerTest(unittest.TestCase):
    def pending(self, a, question, request):
        entry = {}
        a._ask_back(request, question, None, entry)
        p, a._pending = a._pending, None
        return p

    def test_ask_back_keeps_the_slot(self):
        a, _ = app_with_extras()
        p = self.pending(a, NETFLIX_Q, "Open Netflix on third monitor.")
        self.assertEqual(p["fill"], {"site": "netflix", "monitor": 3})
        p = self.pending(a, "Which one: A, or B?", "play the video")
        self.assertNotIn("fill", p)

    def test_a_title_answer_runs_with_no_model(self):
        a, mod = app_with_extras()
        p = self.pending(a, "Which show?", "Play Netflix.")
        with mock.patch("jarvis.extras.enabled", return_value=False):
            entry = decide(a, mod, "Brooklyn Nine-Nine.", {"alt": "Brooklyn Nine-Nine."},
                           pending=p)
        a.brain.decide.assert_not_called()
        self.assertEqual(entry["tool"], "netflix_open")
        self.assertEqual(entry["args"], {"title": "Brooklyn Nine-Nine"})
        self.assertEqual(entry["source"], "answer")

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

    def test_unclear_answer_still_goes_to_claude_with_the_question(self):
        a, mod = app_with_extras(("netflix_open", {"title": "Dark"}))
        p = self.pending(a, "Which show?", "Play Netflix.")
        with mock.patch("jarvis.extras.enabled", return_value=False):
            decide(a, mod, "the one with the time travel kids", pending=p)
        a.brain.decide.assert_called_once()
        ctx = a.brain.decide.call_args.kwargs.get("context") or ""
        self.assertIn("never make up a title", ctx)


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
                mock.patch("jarvis.extras.asks", return_value=None), \
                mock.patch("jarvis.fastlane.enabled", return_value=False), \
                mock.patch("jarvis.extras.answer_pending", return_value=None):
            entry = decide(a, mod, "Remember to always pick the third profile in Netflix.")
        self.assertEqual(entry["tool"], "stream_profile")
        self.assertEqual(entry["args"]["place"], 3)
        self.assertEqual(entry["model_said"][0], "remember")


class EyesPickTest(unittest.TestCase):
    def setUp(self):
        self.on = mock.patch.object(profiles, "_ON", True)
        self.on.start()
        self.store = mock.patch.object(profiles, "STORE", profiles.Store())
        self.store.start()
        self.screen = mock.Mock()

    def tearDown(self):
        self.on.stop()
        self.store.stop()

    def test_saved_place_is_clicked_by_the_eyes(self):
        profiles.STORE.put("netflix", "", 3)
        res = mock.Mock(ok=True)
        with mock.patch.object(profiles, "_eyes_run", return_value=res) as run:
            got = profiles.eyes_pick("netflix", 123, screen=self.screen)
        self.assertIsInstance(got, profiles.Picked)
        job = run.call_args.args[0]
        self.assertIn("profile number 3", job)
        self.assertIn("Never a Kids profile", job)

    def test_nothing_saved_asks(self):
        with mock.patch.object(profiles, "_eyes_run") as run:
            got = profiles.eyes_pick("netflix", 123, screen=self.screen)
        self.assertIsInstance(got, profiles.PickerAsk)
        run.assert_not_called()

    def test_eyes_that_fail_say_so(self):
        profiles.STORE.put("netflix", "Arjun", None)
        with mock.patch.object(profiles, "_eyes_run", return_value=mock.Mock(ok=False)):
            got = profiles.eyes_pick("netflix", 123, screen=self.screen)
        self.assertNotIsInstance(got, profiles.Picked)
        self.assertIn("Pick it there", got)


if __name__ == "__main__":
    unittest.main()
