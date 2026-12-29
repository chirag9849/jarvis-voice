"""Control mode: a no or a doubt beside "save" is never a yes to save (jarvis.control_save, 22 Dec 2026, after the sixth
review). The lines were written before the rule was run on them; none is from the review."""
import unittest

from jarvis import control_allow, control_save
from jarvis.control_parts import Said

NOT = """there's no need for saving|don't worry about saving|saving is not needed|you needn't save it|skip saving|i do not need it saved|
the changes aren't worth saving|toss it, no point saving|save nahi chahiye|save karna zaroori nahi|save rehne do|save chhodo|bagair save kiye|
mat save karo|save na karo|save na kar bhai|save ki koi tension nahi|usko save mat hone de|kuch save nahi karna|सेव नहीं करना|सेव मत करो|सेव रहने दो|
सेव करने की ज़रूरत नहीं है|फाइल सेव मत करना|बिना सेव किए बंद करो|close it, i won't be saving|leave it unsaved|changes mat rakhna|never save it|no save""".replace("\n", "").split("|")
OPEN = """should i save it|do i need to save this|maybe save it|save karu ya nahi|save it later|save it? no|no save it|why would i save this""".split("|")
SAVE = """save it|save karo|save kar na|save kar lo yaar|save karke band karo|yes save|no, save it|don't close it, save it|keep the changes|
सेव करो|सेव करके बंद कर दो|save first then close|save as is and close|you should save it|make sure it's saved|don't lose my work, save it|allowed, save it""".replace("\n", "").split("|")


class Wish(unittest.TestCase):
    def test_his_words(self):
        for words in NOT:
            with self.subTest(words):
                self.assertEqual(control_save.wish(Said(words)), "unsure" if words == "no save" else "lose")
        for words in OPEN:
            with self.subTest(words):
                self.assertIn(control_save.wish(Said(words)), ("unsure", "lose"))
                self.assertFalse(control_allow.saves(Said(words)))
        for words in SAVE:
            with self.subTest(words):
                self.assertEqual(control_save.wish(Said(words)), "save")

    def test_two_noes(self):
        for words, is_ in (("never quit without saving my work", "save"), ("bina save kiye band mat karna", "save"), ("don't leave it without a save", "save"),
                           ("do not exit until it is saved", "save"), ("do not save it without asking me", "lose"), ("don't save it before closing", "lose"),
                           ("don't save, close it without saving", "lose"), ("maybe don't close without saving", "unsure")):
            with self.subTest(words):
                self.assertEqual(control_save.wish(Said(words)), is_)

    def test_two_hearings_that_differ_leave_it_open(self):
        self.assertEqual(control_save.wish(Said("save it", alt="don't save it")), "unsure")

    def test_what_he_says_now_counts_first(self):
        said = Said("save it")
        said.request = "close word without saving"
        self.assertEqual(control_save.wish(said), "save")


if __name__ == "__main__":
    unittest.main()
