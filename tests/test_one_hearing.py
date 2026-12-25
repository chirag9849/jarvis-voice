"""One hearing is a whole command, the other garbage, and the brain gave nothing: each
hearing alone goes through the local lanes (App._one_hearing, 2026-12-25). Fakes only:
no model, window, media or volume."""
import time
import unittest
from unittest import mock

from tests.test_followup import Done, _jarvis

PAUSE = ("media", {"action": "pause"})
MAIN = ("primary_monitor", {"screen": "3"})
LANES = {
    "Pause": PAUSE,
    "Pause Netflix.": ("media", {"action": "pause", "app": "netflix"}),
    "Make third monitor my primary monitor.": MAIN,
    "Shift Spotify to second monitor": ("window", {"action": "move", "app": "spotify",
                                                   "monitor": 2}),
    "Close Spotify": ("window_ctl", {"op": "close", "app": "spotify"}),
    "Search for shoes": ("web_search", {"query": "shoes"}),
    "Open Paint": ("open_app", {"name": "Paint"}),
    "Open Notepad": ("open_app", {"name": "Notepad"}),
}


def run(text, alt, answer, pending=None, brain="claude", **meta):
    """(what ran or None, the log row). answer: the brain's choice, or an error."""
    j = _jarvis(False)

    def ask(t, m, p, context, entry, t0):
        if isinstance(answer, Exception):
            raise answer
        entry["brain"] = brain
        return answer

    def feed(t, name, args, m):
        if name not in ("ignore", "answer"):
            raise Done((name, args))

    entry = {"heard": text}
    lanes = mock.Mock(side_effect=lambda app, h, a, snap, typed:
                      (LANES[h], "fast") if h in LANES else None)
    with mock.patch("jarvis.split._local", lanes), \
            mock.patch.object(j, "_ask_brain", ask), \
            mock.patch.object(j, "_feed_second_brain", feed), \
            mock.patch.object(j, "_context_now", lambda *a, **k: ""), \
            mock.patch.object(j, "_flash", lambda *a, **k: None), \
            mock.patch("jarvis.app.log"), mock.patch("time.sleep", lambda s: None):
        try:
            j._decide_and_act(text, 0.0, pending, entry,
                              {"alt": alt, "strong": True, **meta})
        except Done as d:
            return d.args[0], entry
    return None, entry


DOWN = TimeoutError("Claude took too long")
IGNORE = ("ignore", {})


class OneHearing(unittest.TestCase):
    def test_the_brain_failed(self):
        for text, alt in (("Pause", "Boss!"), ("Boss!", "Pause")):
            got, entry = run(text, alt, DOWN)
            self.assertEqual(got, PAUSE)
            self.assertEqual(entry["one_hearing"], {"words": "Pause", "after": "failed"})
            self.assertEqual((entry["brain"], entry["source"]), ("one hearing",) * 2)
            self.assertIn("TimeoutError", entry["brain_error"])

    def test_a_game_kept_the_backup_away(self):
        got, _ = run("Boss!", "Pause", ("answer", {"text": "a game"}), brain="none")
        self.assertEqual(got, PAUSE)

    def test_claude_ignored_a_whole_command(self):
        got, entry = run("I am a third monitor, my primary monitor. Five hundred.",
                         "Make third monitor my primary monitor.", IGNORE)
        self.assertEqual(got, MAIN)
        self.assertEqual(entry["model_said"], ["ignore", {}])

    def test_one_word_that_claude_ignored_stays_ignored(self):
        self.assertIsNone(run("Pause", "Later.", IGNORE)[0])

    def test_an_answer_by_claude_stands(self):
        got, entry = run("Pause Netflix.", "What is Netflix?", ("answer", {"text": "A site."}))
        self.assertIsNone(got)
        self.assertNotIn("one_hearing", entry)

    def test_never(self):
        for why, text, alt, meta in (
                ("an unsure wake", "Pause", "Boss!", {"unsure": True}),
                ("not him", "Pause", "Boss!", {"strong": False}),
                ("one hearing only", "Pause", None, {}),
                ("safety words in the other one", "Pause", "Delete my photos", {}),
                ("closing", "Close Spotify", "Clothes", {}),
                ("a search", "Search for shoes", "Surge", {}),
                ("two different commands", "Open Paint", "Open Notepad", {}),
                ("another screen number", "Shift Spotify to second monitor",
                 "Shift sporty to third monitor", {})):
            with self.subTest(why=why):
                got, entry = run(text, alt, DOWN, **meta)
                self.assertIsNone(got)
                self.assertEqual(entry["outcome"], "error: the brain failed")

    def test_never_when_one_hearing_holds_it_back(self):
        for held in ("Don't open Paint", "Should I open Paint", "Open Paint later",
                     "Open Paint when this ends"):
            for pair in (("Open Paint", held), (held, "Open Paint")):
                for answer in (DOWN, IGNORE):
                    self.assertIsNone(run(*pair, answer)[0], (pair, answer))

    def test_control_mode_needs_both(self):
        j = _jarvis(False)
        j.cfg["control_mode"]["enabled"] = True
        with mock.patch.object(j, "_open_control", return_value=True) as opens, \
                mock.patch.object(j, "_context_now", lambda *a, **k: ""), \
                mock.patch.object(j, "_brain_failed") as asked, \
                mock.patch.object(j, "_ask_brain", side_effect=DOWN):
            j._decide_and_act("Open control mode.", 0, None, {}, {"alt": "open control mode"})
            opens.assert_called_once()
            j._decide_and_act("Open control mode.", 0, None, {},
                              {"alt": "don't open control mode"})
            opens.assert_called_once()
            asked.assert_called_once()

    def test_the_player_lane_needs_both(self):
        mute = ("media", {"action": "mute"})
        with mock.patch("jarvis.fastlane.enabled", return_value=True), \
                mock.patch("jarvis.fastlane.snapshot", return_value=None), \
                mock.patch("jarvis.fastlane.decide", return_value=mute), \
                mock.patch("jarvis.app.Jarvis._extras_on", return_value=True):
            self.assertEqual(run("Mute", "mute", IGNORE)[0], mute)
            for held in ("Should I mute", "Please don't mute", "Mute in ten minutes"):
                self.assertIsNone(run("Mute", held, IGNORE)[0], held)

    def test_shut_down_and_a_feature_need_both(self):
        for pair in (("Shut down.", "Don't shut down."), ("Don't shut down.", "Shut down.")):
            self.assertIsNone(run(*pair, IGNORE)[0], pair)
        self.assertEqual(run("Shut down.", "Shut town.", IGNORE)[0], ("jarvis_shutdown", {}))
        j = _jarvis(False)
        with mock.patch("jarvis.quicklane.decide", return_value=PAUSE), \
                mock.patch("jarvis.quicklane.enabled", return_value=True), \
                mock.patch("jarvis.playlists.decide", return_value=None), \
                mock.patch("jarvis.habits.enabled", return_value=False), \
                mock.patch("jarvis.selflearn.enabled", return_value=False):
            self.assertEqual(j._habit_lane("Pause", "Pause", None), PAUSE)
            self.assertIsNone(j._habit_lane("Pause", "Don't pause", None))

    def test_never_for_an_answer_or_in_control_mode(self):
        j = _jarvis(False)
        with mock.patch("jarvis.split._local", return_value=(PAUSE, "fast")):
            def one(meta=None, pending=None):
                return j._one_hearing("Pause", {"alt": "Boss!", **(meta or {})}, pending, {},
                                      time.monotonic(), DOWN)
            self.assertEqual(one(), ("Pause", PAUSE))
            self.assertIsNone(one(pending={"question": "Which show?"}))
            self.assertIsNone(one({"control": True}))
            j._cancel.set()
            self.assertIsNone(one())


if __name__ == "__main__":
    unittest.main()
