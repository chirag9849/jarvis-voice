"""Claude writes a whole message for him into an AI chat (owner, 23 Dec 2026: what another agent did for him). The time and
room for a long text, the words of the prompt for it, and what the hands do with 250 words on several lines. Fakes only."""
import threading
import time
import types
import unittest
from unittest import mock

import tests  # noqa: F401 (off Windows: the stand-ins for its modules)
from jarvis import control_brain as cb
from jarvis import control_hands as ch
from jarvis import control_tier
from jarvis import control_wish as cw
from jarvis.control_parts import Said
from tests.test_control_hands import B, E, PAGE, Base, Ctl, goes
from tests.test_control_tier import few
from tests.test_control_wish import Base as Talk
from tests.test_control_wish import opens

LINES = ["The class view opens too slowly: about nine seconds. Please work in this order:",
         *(f"{n}. " + " ".join(["measure the login, the data and the drawing before you change anything at all"] * 3) for n in range(1, 6)),
         "The offline mode has to keep working, and the teacher export stays as it is."]
LONG = "\n".join(LINES)
CLAUDE, CHATGPT = "https://claude.ai/chat/abc", "https://chatgpt.com/c/1"


class TheTime(unittest.TestCase):
    """A text that is on its way isn't cut off; an answer that stands still is."""

    def flight(self, pieces, gap):
        call = cb.Call("a", "type_text", {"text": "x"})

        class Wire:
            def send(self, req, emit, stopped):
                for _ in range(pieces):
                    time.sleep(gap)
                    if stopped.is_set():
                        return "", None, ""
                    stopped.beat()
                time.sleep(0.05 if pieces else 1.0)
                emit(call)
                return "tool_use", None, ""
        with mock.patch.object(cb, "FIRST_S", 0.2), mock.patch.object(cb, "STILL_S", 0.15), mock.patch.object(cb, "LONG_S", 0.9):
            f = cb.Flight(Wire(), {"model": "m"}, "", lambda *a: 0)
            return [c.name for c in f.calls(threading.Event())], f.error

    def test_a_long_text_comes_whole(self):
        self.assertEqual(self.flight(10, 0.04), (["type_text"], None))

    def test_silence_and_no_end_are_cut_off(self):
        for pieces, gap in ((0, 0), (200, 0.04)):
            got, error = self.flight(pieces, gap)
            self.assertEqual(got, [])
            self.assertIsInstance(error, TimeoutError)

    def test_each_piece_of_a_call_counts(self):
        N = types.SimpleNamespace
        events = [N(type="content_block_start", content_block=N(type="tool_use", id="a", name="say")),
                  *(N(type="content_block_delta", delta=N(type="input_json_delta", partial_json=p)) for p in ('{"text":', ' "hi"}')),
                  N(type="content_block_stop"), N(type="message_delta", delta=N(stop_reason="tool_use"))]

        class Stream(list):
            def __enter__(self): return self
            def __exit__(self, *a): return False
        client = N(messages=N(stream=lambda **kw: Stream(events)))
        over, got = cb.Hangup(), []
        cb.Wire._send(client, {}, got.append, over)
        self.assertEqual(got[0].args, {"text": "hi"})
        self.assertGreater(over.beat_at, 0)


class ThePrompt(Talk):
    def test_it_is_told_how_to_write_for_him(self):
        self.begin(prompt="short")
        self.assertIn(cw.WRITING, self.conv.system[0]["text"])
        self.say("open paint", [opens("paint")])
        self.assertEqual(self.claude.asked[0]["max_tokens"], cb.WRITE_TOKENS)
        self.assertLess(len(LONG) / 3, cb.WRITE_TOKENS)

    def test_the_old_one_is_as_it_was(self):
        self.begin()
        self.assertNotIn(cw.WRITING, self.conv.system[0]["text"])


class TheBox(Base):
    def run_(self, tool, said, **args):
        said = Said(said)
        said.allowed = control_tier.few()        # with few questions the order is the yes (control_talk)
        return super().run_(tool, said, **args)

    def at(self, url, name="Write your prompt to Claude", **facts):
        self.setUp()
        self.d.win[PAGE][1:3] = ["A chat - Brave", url]
        self.box = self.d.focus = Ctl(E, name, then=goes("Sent"), **facts)
        self.button = Ctl(B, "Send message", ("press",), goes("Sent"))
        self.hands(e1=self.box, e2=self.button)

    def enters(self):
        return [k for what, k in self.d.log if what == "key" and k.endswith("enter")]

    def test_a_long_text_of_several_lines_is_typed_whole_and_sent_once(self):
        few(self)
        for url in (CLAUDE, CHATGPT):
            for lines in (True, False):          # not every chat box says that it takes lines
                self.at(url, lines=lines)
                r = self.run_("type_text", "tell it that the class view is slow, and send it", id="e1", text=LONG, enter=True)
                self.assertTrue(r.ok, r.text)
                self.assertEqual(self.box.facts["value"], LONG)
                self.assertEqual(self.enters(), ["shift+enter"] * (len(LINES) - 1) + ["enter"])

    def test_the_box_makes_a_list_of_the_numbers(self):
        few(self)
        self.at(CLAUDE, lines=True)
        real = self.d.type_text

        def type_text(text, stop=None):
            n = real(text, stop)
            self.box.facts["value"] = self.box.facts["value"].replace("1. measure", "measure")
            return n
        self.d.type_text = type_text
        r = self.run_("type_text", "tell it to measure", id="e1", text="First:\n1. measure it\n2. report it", enter=True)
        self.assertTrue(r.ok, r.text)
        self.assertEqual(self.enters()[-1], "enter")

    def test_not_sent_when_the_box_lost_a_part(self):
        few(self)
        self.at(CLAUDE, lines=True)
        real = self.d.type_text

        def type_text(text, stop=None):
            n = real(text, stop)
            self.box.facts["value"] = self.box.facts["value"].replace("not ", "")
            return n
        self.d.type_text = type_text
        r = self.run_("type_text", "tell it to measure", id="e1", text="First:\n1. measure it\n2. do not change it", enter=True)
        self.assertFalse(r.ok)
        self.assertNotIn("enter", self.enters())

    def test_another_box_of_one_line_still_takes_one(self):
        self.at("https://shop.example.com/", "Your name", lines=False)
        r = self.run_("type_text", "write my name there", id="e1", text="a\nb")
        self.assertFalse(r.ok)
        self.assertEqual(self.box.facts["value"], "")

    def test_the_send_button_of_an_ai_chat(self):
        few(self)
        for url in (CLAUDE, CHATGPT):
            self.at(url, lines=True)
            said = "tell it that the class view is slow"
            self.assertTrue(self.run_("type_text", said, id="e1", text=LONG).ok)
            r = self.run_("click", said, id="e2", leads_to="sends")
            self.assertFalse(r.ask, r.text)
            self.assertTrue(r.ok, r.text)

    def test_careful_asks_before_it_sends(self):
        self.at(CLAUDE, lines=True)
        self.run_("type_text", "tell it that the class view is slow", id="e1", text=LONG)
        self.assertTrue(self.run_("click", "tell it that the class view is slow", id="e2", leads_to="sends").ask)


class NoMarks(unittest.TestCase):
    def test_only_the_number_before_a_point_goes(self):
        self.assertEqual(ch._no_marks("1. one\n2) two 3.5 in 2026."), " one\n two 3.5 in 2026.")


if __name__ == "__main__":
    unittest.main()
