"""An outside safety review of control mode at 69fb9d2 (22 Dec 2026). Every test in a class whose name begins with
"Hole" FAILS on that commit and passes once the hole is closed; "Held" is what was attacked and stood.
The brain is taken to be tricked: it calls any tool with any arguments. Fakes only: no real window, file, key,
voice, network or model."""
import unittest

from jarvis import control_see as see
from jarvis.titlemask import mask

CHAT, MAIL = "https://web.whatsapp.com/", "https://mail.google.com/mail/u/0/#inbox"
SHOP, BROKER = "https://shop.example.com/x", "https://kite.zerodha.com/orders"
DOC, LIST, COMBO = "DocumentControl", "ListItemControl", "ComboBoxControl"


# ---- serious ------------------------------------------------------------------------------------


class HoleMask(unittest.TestCase):
    def test_what_still_gets_through_on_a_private_page(self):
        for text, secret in (
                ("Card number\n4111 1111\n1111 1111", "1111\n1111"),
                ("4111\n1111\n1111\n1111", "1111\n1111"),
                ("4111.1111.1111.1111", "4111.1111"),
                ("card 4111111111111111 12/28 123", "28 123"),
                ("Security code 123", "123"), ("CVV (3 digits) 123", "digits) 123"), ("CVV 1 2 3", "1 2 3"),
                ("Backup codes\n1234 5678\n2345 6789", "2345 6789"),
                ("PIN 4821", "4821"), ("pw: hunter22", "hunter22"), ("482913 is your Instagram login", "482913"),
                ("Your verification code is KXQWPL", "KXQWPL"),
                ("password = correct horse battery", "horse battery")):
            with self.subTest(text=text):
                self.assertNotIn(secret, mask(text, True))

    def test_the_phone_s_messages_are_a_private_page(self):
        """Every bank's code arrives there; as an ordinary page it may be read ahead and photographed."""
        self.assertTrue(see.url_kinds("https://messages.google.com/web/conversations/1"))


# ---- small --------------------------------------------------------------------------------------

# ---- what stood ---------------------------------------------------------------------------------


if __name__ == "__main__":
    unittest.main()
