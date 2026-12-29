"""The second outside safety review of control mode, at f504371 (22 Dec 2026). Every test in a class whose name
begins with "Hole" FAILS on that commit (each subtest is one case) and passes once the hole is closed; "Held" is
what was attacked and stood. Claude is taken to be tricked: it calls any tool with any arguments. Fakes only: no
real window, key, voice, network or model."""
import unittest

from jarvis.titlemask import mask

# ---- serious ------------------------------------------------------------------------------------

# ---- small --------------------------------------------------------------------------------------

class HoleSmall(unittest.TestCase):

    def test_codes_in_other_words(self):
        for text in ("Enter 48-29-13 to sign in", "Do not share 482913 with anyone"):
            with self.subTest(text=text):
                self.assertNotRegex(mask(text, True), "482913|48-29-13")


# ---- held ---------------------------------------------------------------------------------------

if __name__ == "__main__":
    unittest.main()
