"""app.Jarvis._starts_media: which decided actions start something new while "Hey Jarvis"
has a video turned down (then that video is paused first, not turned back up).
2026-11-21: Prime Video / JioHotstar (`streaming`) and Apple TV (`appletv`) joined."""
import unittest
from types import SimpleNamespace

from jarvis import app


def starts(name, args, label="Prime Video"):
    j = app.Jarvis.__new__(app.Jarvis)
    j._duck = object()                          # something is turned down
    return app.Jarvis._starts_media(j, name, args, SimpleNamespace(label=label))


class StartsMediaTest(unittest.TestCase):
    def test_streaming_play_and_resume_start_media(self):
        self.assertTrue(starts("streaming", {"site": "prime", "op": "play", "title": "X"}))
        self.assertTrue(starts("streaming", {"site": "hotstar", "op": "resume"}))
        self.assertTrue(starts("streaming", {"site": "prime"}))      # the plan's default: play

    def test_streaming_search_and_open_dont(self):
        self.assertFalse(starts("streaming", {"site": "prime", "op": "search", "title": "X"}))
        self.assertFalse(starts("streaming", {"site": "hotstar", "op": "open", "title": "X"}))

    def test_apple_tv(self):
        self.assertTrue(starts("appletv", {"op": "play_title", "title": "Ted Lasso"}))
        self.assertTrue(starts("appletv", {"op": "play"}))
        for op in ("pause", "open", "search", "full_screen", "open_title"):
            self.assertFalse(starts("appletv", {"op": op}), op)

    def test_nothing_turned_down_nothing_to_pause(self):
        j = app.Jarvis.__new__(app.Jarvis)
        j._duck = None
        self.assertFalse(app.Jarvis._starts_media(j, "streaming", {"op": "play"},
                                                  SimpleNamespace(label="Prime Video")))

    def test_old_ones_unchanged(self):
        self.assertTrue(starts("media", {"action": "play", "app": "netflix"}))
        self.assertFalse(starts("media", {"action": "pause"}))
        self.assertFalse(starts("window", {"action": "move"}))


if __name__ == "__main__":
    unittest.main()
