"""The fast lane (design note, speed): a plain "pause" / "stop", every hearing
agreeing, exactly one thing playing: no model. Fake app, no real media sessions."""
import unittest
from unittest import mock

from jarvis import commands
from test_screen_tiers import make_app


def run(text, playing=1, alt=None, pending=None, fast=True):
    a, mod = make_app(("media", {"action": "pause", "app": "youtube"}))
    a.cfg["commands"]["fast_pause"] = fast
    a._playing_count = lambda: playing
    a._resume_after = mock.Mock(return_value=False)
    a._run_plan = mock.Mock(return_value=None)
    entry = {}
    with mock.patch.object(mod.time, "sleep"):
        a._decide_and_act(text, 0, pending, entry, {"strong": True, "alt": alt})
    return a, entry


class FastLaneTest(unittest.TestCase):
    def test_plain_pause_with_one_thing_playing_skips_the_model(self):
        for text in ("Pause the video.", "pause", "Stop it.", "pause the song"):
            a, entry = run(text)
            a.brain.decide.assert_not_called()
            self.assertEqual((entry["tool"], entry["args"], entry["brain"]),
                             ("media", {"action": "pause"}, "fast"), text)

    def test_the_model_decides_otherwise(self):
        cases = (dict(text="Pause the video.", playing=2),      # which one: the model
                 dict(text="Pause the video.", playing=0),      # VLC or nothing listed
                 dict(text="Pause the video.", playing=-1),     # sessions unreadable
                 dict(text="Pause the video.", alt="How was the video?"),
                 dict(text="pause spotify"),
                 dict(text="Pause the video.", fast=False))
        for kw in cases:
            a, entry = run(**kw)
            a.brain.decide.assert_called_once()
            self.assertNotEqual(entry.get("brain"), "fast", kw)

    def test_never_for_an_answer_to_a_question(self):
        pending = {"question": "Which one?", "request": "play a video", "at": 0.0}
        a, entry = run("pause", pending=pending)
        a.brain.decide.assert_called_once()

    def test_matcher(self):
        self.assertEqual(commands.fast_match("Hey Jarvis, pause the video", "Pause."),
                         ("media", {"action": "pause"}))
        for text in ("stop playing that and open netflix", "pause spotify",
                     "pause the video and make it full screen", "don't pause"):
            self.assertIsNone(commands.fast_match(text), text)


if __name__ == "__main__":
    unittest.main()
