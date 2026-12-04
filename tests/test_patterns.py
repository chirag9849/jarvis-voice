"""His habits from his command log (design note: "some sort of context or memory so
it understand from the type of stuff i do, what i would typically want"). Made-up rows,
temp files: never data/."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from jarvis import patterns as p


def row(t, tool, args, outcome="done"):
    return {"t": t, "heard": "x", "tool": tool, "args": args, "outcome": outcome,
            "source": "model"}


ROWS = [
    row("2026-11-20 21:00:00", "phone_scene", {"scene": "popcorn", "state": "On"}),
    row("2026-11-20 21:01:00", "media", {"action": "play", "app": "netflix"}),
    row("2026-11-20 21:01:30", "window", {"action": "move", "app": "Netflix", "monitor": 3}),
    row("2026-11-21 21:10:00", "phone_scene", {"scene": "popcorn", "state": "On"}),
    row("2026-11-21 21:11:00", "media", {"action": "play", "app": "netflix"}),
    row("2026-11-21 21:12:00", "media", {"action": "pause", "app": "netflix"}),
    row("2026-11-22 21:20:00", "phone_scene", {"scene": "popcorn", "state": "On"}),
    row("2026-11-22 21:20:40", "media", {"action": "play", "app": "netflix"}),
    row("2026-11-22 21:30:00", "netflix_open", {"title": "Breaking Bad", "monitor": 3}),
    row("2026-11-23 23:30:00", "spotify_play", {"query": "light songs", "kind": "playlist",
                                                "monitor": 3}),
    row("2026-11-23 23:40:00", "spotify_play", {"query": "Liked Songs", "kind": "playlist"}),
    row("2026-11-24 00:10:00", "spotify_play", {"query": "liked songs", "kind": "playlist"}),
    row("2026-11-24 00:20:00", "spotify_play", {"query": "Kesariya", "kind": "track"}),
    row("2026-11-24 00:30:00", "type_text", {"text": "a private message"}),
    row("2026-11-24 00:31:00", "ignore", {}, outcome="ignored"),
    row("2026-11-24 00:32:00", "spotify_play", {"query": "Kesariya"}, outcome="failed: x"),
]


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.d = p.build(ROWS)

    def test_usual_screens(self):
        sc = p.usual_screens(self.d)
        self.assertEqual(sc["Netflix"][0], 3)
        self.assertNotIn("Spotify", sc)                 # once only: not a habit yet

    def test_what_he_does_next(self):
        self.assertEqual(p.next_after(self.d, "projector + speaker on")[:2],
                         ("play Netflix", 3))
        # "pause after play" is a reaction, never a "usual next".
        self.assertIsNone(p.next_after(self.d, "play Netflix"))

    def test_light_songs_count_as_liked_songs_and_private_text_is_left_out(self):
        night = self.d["by_time"]["night"]
        self.assertEqual(night["play Liked Songs on Spotify"], 3)
        self.assertNotIn("type text", json.dumps(self.d))
        self.assertNotIn("a private message", json.dumps(self.d))
        self.assertEqual(night.get("play Kesariya on Spotify"), 1)   # the failed one: no

    def test_summary_for_claude(self):
        lines = p.summary_lines(self.d, last="projector + speaker on",
                                now=datetime(2026, 11, 25, 21, 5))
        text = "\n".join(lines)
        self.assertIn("his words always win", lines[0])
        self.assertIn("Netflix on screen 3", text)
        self.assertIn("After \"projector + speaker on\" he usually does next: play Netflix",
                      text)
        self.assertIn("(evening)", text)
        self.assertLessEqual(len(lines), p.MAX_LINES + 1)
        self.assertEqual(p.summary_lines({}), [])

    def test_play_my_usual(self):
        night = datetime(2026, 11, 25, 23, 50)
        self.assertEqual(p.usual("play my usual", night, self.d),
                         ("spotify_play", {"query": "liked songs", "kind": "playlist"}))
        self.assertIsNone(p.usual("play my usual", datetime(2026, 11, 25, 9, 0), self.d))
        self.assertIsNone(p.usual("play something", night, self.d))

    def test_saved_on_his_pc_and_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            logf = Path(tmp) / "log.jsonl"
            logf.write_text("\n".join(json.dumps(r) for r in ROWS), encoding="utf-8")
            with mock.patch.object(p, "FILE", Path(tmp) / "patterns.json"), \
                    mock.patch.object(p, "REPORT", Path(tmp) / "patterns.md"):
                p.refresh(force=True, path=logf)
                saved = json.loads((Path(tmp) / "patterns.json").read_text(encoding="utf-8"))
                md = (Path(tmp) / "patterns.md").read_text(encoding="utf-8")
        self.assertIn("screens", saved)
        self.assertIn("Netflix: screen 3", md)

    def test_off_means_nothing_for_claude(self):
        with mock.patch.object(p, "_ON", False):
            self.assertEqual(p.prompt_text(), "")


if __name__ == "__main__":
    unittest.main()
