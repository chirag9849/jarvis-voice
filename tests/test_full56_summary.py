"""A summary that never came is said, not shown as done (full run 2026-12-22): a declined
answer, or one whose room all went on thinking (thinking counts in max_tokens), was an
empty box, and one cut in the middle of a sentence looked whole. Fake Claude only."""
import unittest
from types import SimpleNamespace as N
from unittest import mock

from jarvis import credit, spend, summarize

SRC = [{"label": "Page", "title": "T", "url": "", "text": "words"}]


class NoSummary(unittest.TestCase):
    def ask(self, stop, *content):
        resp = N(stop_reason=stop, content=list(content), usage=None)
        client = N(messages=N(create=lambda **kw: resp))
        with mock.patch.object(summarize, "_get_client", return_value=client), \
                mock.patch.object(credit, "charge"), \
                mock.patch.object(spend, "paused", return_value=False):
            return summarize.ask_claude("summary", SRC)

    def test_empty_is_said(self):
        for stop, content in (("refusal", ()), ("max_tokens", (N(type="thinking", thinking="x"),))):
            with self.assertRaises(summarize.ClaudeDown) as e:
                self.ask(stop, *content)
            self.assertEqual(str(e.exception), summarize.NO_SUMMARY)

    def test_cut_off_is_said(self):
        text = N(type="text", text="A page.\n- The second point is")
        self.assertTrue(self.ask("max_tokens", text).endswith("cut off here."))
        self.assertEqual(self.ask("end_turn", text), "A page.\n- The second point is")


if __name__ == "__main__":
    unittest.main()
