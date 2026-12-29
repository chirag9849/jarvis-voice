"""Fixes from the 2026-11-24 audit (owner: "go through my list of commands and see what
each of them is supposed to respond to and what each of them is actually responding
to"): every example on the commands page went through the real decision; these are the
ones that went wrong. Pure functions only, no Claude, no real windows."""
import unittest

from jarvis import commands_page, history, labels, routines


class FeatureLanesTest(unittest.TestCase):
    def test_reopen_closed_tab_is_not_history(self):
        self.assertIsNone(history.match("reopen the tab I closed", None))
        self.assertIsNotNone(history.match("reopen the PDF from this morning", None))

    def test_i_mean_is_not_a_routine(self):
        self.assertIsNone(routines.match("when I say the projector, I mean screen 3", None))
        self.assertEqual(routines.match("when I say movie time, pause Spotify, open Netflix",
                                        None)[1]["op"], "create")

    def test_commands_here_is_the_app_in_front(self):
        self.assertIsNone(commands_page.match("what commands work here", None))
        self.assertEqual(commands_page.match("tell me all commands", None),
                         ("commands_page", {"bucket": ""}))


class LogSweep27NovTest(unittest.TestCase):
    """Misses found in his 24-27 Nov log (Telegram and voice)."""

    def test_numbers_off_in_his_words(self):
        for t in ("Remove numbers from screen", "Don't show numbers on screen"):
            self.assertEqual(labels.match(t, None), ("labels", {"op": "hide"}), t)

    def test_press_n_while_numbers_show(self):
        from unittest import mock
        self.assertIsNone(labels.match("Press five.", None))      # no numbers: not a click
        inst = mock.Mock(shown=object(), shown_at=0.0, cfg={"timeout_s": 60})
        inst.clock = lambda: 5.0
        with mock.patch.object(labels, "_inst", inst):
            self.assertEqual(labels.match("Press five.", None)[1]["n"], 5)
            self.assertIsNone(labels.match("press f", None))
        inst.clock = lambda: 500.0                                 # timed out
        with mock.patch.object(labels, "_inst", inst):
            self.assertIsNone(labels.match("Press five.", None))


class MostUsedTest(unittest.TestCase):
    def test_only_his_plain_commands_never_private_ones(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock
        rows = [{"heard": "Play Netflix.", "tool": "media", "outcome": "done"}] * 3 + \
            [{"heard": "type my password hunter2", "tool": "type_text", "outcome": "done"}] * 5 + \
            [{"heard": "send hi to Mom", "tool": "screen_task", "outcome": "done"}] * 5 + \
            [{"heard": "Open Popcorn", "tool": "phone_scene", "outcome": "failed: x"}] * 4
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "log.jsonl"
            f.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            self.assertEqual(commands_page._mine(f), [])          # off: never reads
            with mock.patch.object(commands_page, "_enabled", True):
                self.assertEqual(commands_page._mine(f), [("Play Netflix", 3)])


if __name__ == "__main__":
    unittest.main()
