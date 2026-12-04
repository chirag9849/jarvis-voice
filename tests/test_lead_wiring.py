"""Small wiring pieces added by the lead on 2026-11-18: a cut-off local answer is asked
again with more room, and phrase training's result line is shown only on real starts."""
import json
import unittest
from unittest import mock

from jarvis import app as app_mod
from jarvis import brain


class FakeResponse:
    def __init__(self, content: str, finish: str = "stop"):
        self.status_code = 200
        self.text = content
        self._body = {"choices": [{"message": {"content": content},
                                   "finish_reason": finish}]}

    def raise_for_status(self):
        return None

    def json(self):
        return self._body


def bare_brain() -> brain.Brain:
    b = brain.Brain.__new__(brain.Brain)
    b.url, b.system, b.schema = "http://127.0.0.1:1", "system", {}
    return b


class CutOffAnswerTest(unittest.TestCase):
    def test_a_cut_off_answer_is_asked_again_with_more_room(self):
        good = json.dumps({"tool": "ignore", "args": {}})
        replies = [FakeResponse('{"tool": "answer", "args": {"text": "a very lo', "length"),
                   FakeResponse(good)]
        with mock.patch.object(brain.requests, "post", side_effect=replies) as post, \
                mock.patch.object(brain, "sanity_check", side_effect=lambda t, n, a, *x, **k: (n, a)):
            self.assertEqual(bare_brain()._ask_model("p", "hello"), ("ignore", {}))
        budgets = [c.kwargs["json"]["max_tokens"] for c in post.call_args_list]
        self.assertEqual(budgets, list(brain.ANSWER_TOKENS))

    def test_broken_json_that_wasnt_cut_off_is_a_clear_error(self):
        with mock.patch.object(brain.requests, "post",
                               return_value=FakeResponse("not json", "stop")) as post:
            with self.assertRaises(RuntimeError) as err:
                bare_brain()._ask_model("p", "hello")
        self.assertIn("complete JSON", str(err.exception))
        self.assertEqual(post.call_count, 1)

    def test_cut_off_twice_gives_up(self):
        with mock.patch.object(brain.requests, "post",
                               return_value=FakeResponse('{"tool": "an', "length")) as post:
            with self.assertRaises(RuntimeError):
                bare_brain()._ask_model("p", "hello")
        self.assertEqual(post.call_count, len(brain.ANSWER_TOKENS))


class PhraseNoteTest(unittest.TestCase):
    def make(self):
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a._pending = None
        a._flash = mock.Mock()
        return a

    def test_off_unless_a_real_start_turned_it_on(self):
        a = self.make()
        with mock.patch("jarvis.phrase_learn.take_summary", return_value="Batch 1: x") as take:
            a._phrase_note({"outcome": "done"})
        take.assert_not_called()                     # never marks the real one as shown
        a._flash.assert_not_called()

    def test_shown_once_after_a_command_that_did_something(self):
        a = self.make()
        a._phrase_notes = True
        with mock.patch("jarvis.phrase_learn.take_summary", side_effect=["Batch 1: x", None]):
            a._phrase_note({"outcome": "ignored"})   # a false wake: not even asked
            a._phrase_note({"outcome": "done"})
            a._phrase_note({"outcome": "done"})
        a._flash.assert_called_once()
        self.assertEqual(a._flash.call_args.kwargs["status"], "Phrase training")


if __name__ == "__main__":
    unittest.main()
