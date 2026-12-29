"""jarvis.soundalike: names that sound alike, from his real mishearings (2026-11-17 log).
Pure functions: no files, no network."""
import unittest

from jarvis import soundalike as s


class CodeTest(unittest.TestCase):
    def test_spacing_and_spelling_dont_matter(self):
        self.assertEqual(s.code("things school"), s.code("Think School"))
        self.assertEqual(s.code("ThinkSchool"), s.code("think school"))
        self.assertEqual(s.code("thinks cool"), s.code("Think School"))

    def test_consonants_his_recognisers_swap(self):
        self.assertEqual(s.code("sidonani"), s.code("Sidemen"))      # m / n, d / t
        self.assertEqual(s.code("ASDS"), s.code("ASTS"))
        self.assertEqual(s.code("Seedhe"), s.code("seethe"))          # dh / th

    def test_empty(self):
        self.assertEqual(s.code(""), "")
        self.assertEqual(s.score("", "Sidemen"), 0.0)


class ScoreTest(unittest.TestCase):
    def test_his_mishearings_score_high(self):
        for heard, meant, least in [("things school", "Think School", 0.9),
                                    ("sideman", "Sidemen", 0.85),
                                    ("andre ginge", "Angry Ginge", 0.75),
                                    ("dalton oliver", "Don Toliver", 0.7),
                                    ("see them", "Seedhe Maut", 0.65),
                                    ("Playfoodscreen", "play full screen", 0.75)]:
            with self.subTest(heard=heard):
                self.assertGreaterEqual(s.score(heard, meant), least)

    def test_unrelated_words_score_low(self):
        self.assertLess(s.score("pause the video", "play netflix"), 0.45)
        self.assertLess(s.score("hello", "Think School"), 0.4)
        self.assertLess(s.score("text poll", "Think School"), 0.6)

    def test_short_codes_lean_on_spelling(self):
        # "station" shares Sidemen's short code; "sidonani" (a real mishearing) beats it.
        self.assertGreater(s.score("sidonani", "Sidemen"), s.score("station", "Sidemen"))
        self.assertLess(s.score("station", "Sidemen"), 0.7)

    def test_symmetric_enough(self):
        self.assertAlmostEqual(s.score("see them", "Seedhe Maut"),
                               s.score("Seedhe Maut", "see them"), places=6)


class WindowTest(unittest.TestCase):
    def test_finds_the_misheard_words_in_a_sentence(self):
        w, sc = s.best_window("Open things school on YouTube.", "Think School")
        self.assertEqual(w, "things school")
        self.assertGreater(sc, 0.9)

    def test_a_joined_or_split_name(self):
        w, _ = s.best_window("Seedhe Maut Artist", "see them")
        self.assertEqual(w, "Seedhe Maut")

    def test_nothing_alike(self):
        _, sc = s.best_window("pause the video", "Think School")
        self.assertLess(sc, 0.6)

    def test_same_spelling(self):
        self.assertTrue(s.same_spelling("ThinkSchool", "Think School"))
        self.assertFalse(s.same_spelling("things school", "Think School"))


class PartOfAName(unittest.TestCase):
    """28 Dec 2026: "my headphones which are WXM4" named one device by a part of its model number."""
    OUT = ["Headset (QX-2000AB3 Stereo)", "Loud Stick IV", "Speakers (Realtek(R) Audio)", "Realtek Digital Output",
           "Caf\u00e9 Bar"]

    def test_the_only_name_it_is_in(self):
        for said, want in (("the headphones which are QXAB3", 0), ("loud stick 4", 1), ("digital", 3), ("cafe bar", 4)):
            self.assertEqual(s.pick_device(said, self.OUT), self.OUT[want], said)

    def test_two_that_fit_or_none(self):
        for said in ("realtek", "banana 4", "qx nine", "headphones", "my speakers"):
            self.assertIsNone(s.pick_device(said, self.OUT), said)


if __name__ == "__main__":
    unittest.main()
