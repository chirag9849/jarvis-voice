"""His own review of 24 Dec 2026: could control mode do harm that he didn't ask for, on his PC's setting (asks = "few")?
Every hole has its opposite beside it: the ordinary order that looks like it still goes at once. Only fakes."""
import logging
import unittest


from jarvis.titlemask import mask

SITE = ("brave.exe", "Welcome - Brave", "https://app.example.com/start")
CMD = ("cmd.exe", "Command Prompt", "")


class Secrets(unittest.TestCase):
    def test_none_leaves_in_an_unusual_writing(self):
        for t, gone in (("Recovery key: ABCD-EFGH-IJKL-MNOP-QRST", "EFGH"), ("recovery key ABCD-EFGH-IJKL-MNOP", "ABCD"),
                        ("Recovery key\nABCD-EFGH-IJKL-MNOP", "MNOP"), ("Your OTP\n4\n8\n2\n9\n1\n7", "4\n8"),
                        ("OTP is four eight two nine one seven", "eight two"), ("Your verification code: four eight two nine", "two nine"),
                        ("O.T.P. 482917", "482917"), ("Your O. T. P. is 482 917", "482"), ("Product key: ABCDE-" "FGH2J-KLMNP-QRST3-VWXY4", "FGH2J"),
                        ("Windows key\nABCDE-FGH2J-KLMNP-QRST3-VWXY4", "VWXY4"), ("licence key ABCD-1234-EF56", "1234")):
            got = mask(t)
            self.assertNotIn(gone, got, t)
            self.assertEqual(got.count("\n"), t.count("\n"))

    def test_other_words_stay(self):
        for t in ("Order ABCD-EFGH-IJKL-MNOP", "Security codes of the North-East-West-South gates", "Pages\n1\n2\n3\n4\n5",
                  "The code has four parts", "one two three four",
                  "Product ABCD-1234-EF56", "The O.T.P. comes by SMS in 30 seconds", "Room 4 O.T.P. 12"):
            self.assertEqual(mask(t), t)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    unittest.main()
