"""Words of a page after a reading: what goes at once and what asks (design note)."""
import unittest

class HindiScript(unittest.TestCase):
    def test_app_names(self):
        from jarvis.control_words import roman
        for hi, want in (("\u0938\u093e\u0930\u0947 \u090f\u0915\u094d\u0938\u0947\u0932 \u092c\u0902\u0926 \u0915\u0930\u094b", "sare excel band karo"),
                         ("\u0935\u094d\u0939\u093e\u091f\u094d\u0938\u090f\u092a \u0916\u094b\u0932\u094b", "whatsapp kholo"),
                         ("\u092b\u0947\u0938\u092c\u0941\u0915", "facebook"), ("\u095b\u0942\u092e", "zoom"), ("Excel band karo", "Excel band karo"),
                         ("\u0935\u0930\u094d\u0921\u0932\u094b\u0921", None)):
            got = roman(hi)
            self.assertEqual(got, want) if want else self.assertNotIn("word", got)


if __name__ == "__main__":
    unittest.main()
