"""Control mode: a step that Claude didn't name when it read the page (scenes y, faults F1, F2, F3, F7, F9). One
that fits his order goes, any other becomes the one question for him, and he never runs into a dead end."""
import unittest

from jarvis import control_meant as meant, control_see as see
from jarvis.control_parts import Said

class WritesOnThePage(unittest.TestCase):
    """F9: an order to write or press something on the private page in front needs its boxes."""
    def closed(self, his, kind="bank"):
        url = {"bank": "https://netbanking.hdfcbank.com/pay", "mail": "https://mail.google.com/mail/u/0"}[kind]
        return see.closed(see.url_kinds(url), Said(his), url)

    def test_it_is_read_at_once(self):
        for his in ("amount mein 9,200 daal de", "press the continue button", "payee mein Meera chun",
                    "choose neft instead", "clear the note box"):
            with self.subTest(his):
                self.assertEqual(self.closed(his), "")

    def test_what_goes_elsewhere_keeps_it_closed(self):
        for his in ("write buy milk in notepad", "excel mein 500 likh", "type hello in the word file", "press pause",
                    "open notepad and type hello", "write the minutes in word", "put some music on"):
            with self.subTest(his):
                self.assertTrue(self.closed(his))

    def test_a_new_text_is_asked_about(self):
        self.assertEqual(meant.reads(Said("write a poem about rain"), kind="bank"), meant.ASK)


if __name__ == "__main__":
    unittest.main()
