"""The text he copied goes to the small agent only when his words point at it, and never a password."""
import unittest
from unittest import mock

from jarvis import small, wispr


class Copied(unittest.TestCase):
    def got(self, words, clip="See you at five", kept_out=False):
        with mock.patch.object(wispr, "clipboard_text", return_value=clip), \
                mock.patch.object(wispr, "clipboard_kept_out", return_value=kept_out):
            return small.copied(words)

    def test_only_when_his_words_point_at_it(self):
        for words in ("send Priya what I copied", "type the text I just copied", "send the copied text to Rohan"):
            self.assertEqual(self.got(words), "See you at five", words)
        for words in ("open Wispr Flow", "open clipboard history", "send Priya hello"):
            self.assertEqual(self.got(words), "", words)

    def test_never_a_password(self):
        self.assertEqual(self.got("send Priya what I copied", kept_out=True), "")
        self.assertEqual(self.got("send Priya what I copied", clip="my password is Tiger42!"), "")


if __name__ == "__main__":
    unittest.main()
