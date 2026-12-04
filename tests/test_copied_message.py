"""2026-11-18 19:21 ("Open Asha's chat and send her the latest text that was copied on
Wispr Flow"): the words "the latest text that was copied on Wispr Flow" became the
message. Now the copied text itself is the message, in the question he confirms. Fakes
only: no real clipboard, WhatsApp or screen."""
import time
import unittest
from unittest import mock

from jarvis import tools, wispr


def make():
    t = tools.Tools.__new__(tools.Tools)
    t.cfg = {"general": {}, "agent": {"max_message_chars": 300}}
    t.memory = mock.Mock()
    t.memory.contact.return_value = None
    t.cancel = None
    return t


class CopiedMessageTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(wispr.LAST.update, dict(wispr.LAST))

    def plan(self, message, clip="", last=""):
        wispr.LAST.update(text=last, at=time.monotonic() if last else -1e9)
        with mock.patch.object(wispr, "clipboard_text", return_value=clip):
            return make().plan("screen_task", {
                "goal": "Open Asha's WhatsApp chat and send her the latest text copied",
                "app": "whatsapp", "message": message, "to": "Asha Rao"})

    def test_wispr_text_becomes_the_message(self):
        c = self.plan("the latest text that was copied on Wispr Flow",
                      last="Hi Asha, how are you doing?").run()
        self.assertEqual(c.question,
                         'Send "Hi Asha, how are you doing?" to Asha Rao on WhatsApp?')

    def test_the_clipboard_when_he_says_copied(self):
        for ref in ("what I copied", "the text I just copied", "the copied text"):
            c = self.plan(ref, clip="See you at 7").run()
            self.assertIn('"See you at 7"', c.question, ref)

    def test_nothing_copied_asks(self):
        p = self.plan("the text on my clipboard", clip="")
        self.assertEqual(p.ask, "Nothing is copied right now. What should I send?")

    def test_too_long_says_so(self):
        out = self.plan("my clipboard", clip="word " * 100).run()
        self.assertIn("too long", out)

    def test_real_words_stay_the_message(self):
        for msg in ("Hi", "I copied your notes, check them", "see you at 7"):
            c = self.plan(msg, clip="SOMETHING ELSE").run()
            self.assertIn(f'"{msg}"', c.question, msg)

    def test_copied_text_reference_rule(self):
        self.assertIsNone(tools.copied_text(None))
        self.assertIsNone(tools.copied_text("Hi"))
        self.assertIsNone(tools.copied_text(
            "I copied the whole thing and I think we should go through it together "
            "tomorrow after the class ends"))


if __name__ == "__main__":
    unittest.main()
