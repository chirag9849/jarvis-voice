"""Control mode: a no or a doubt beside "save" is never a yes to save (jarvis.control_save, 22 Dec 2026, after the sixth
review). The lines were written before the rule was run on them; none is from the review."""
import unittest

from test_control_allow import SendBase
from test_control_attack2 import LOOK, Attack
from test_control_hands import B, Ctl, goes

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


class AtTheProgramsQuestion(Attack):
    """Word asks: Save, Don't Save, Cancel. Claude presses this or that."""

    def press(self, his, *steps):
        ctls = {f"e{n}": Ctl(B, b, ["press"], goes("x")) for n, b in enumerate(("Save", "Don't Save", "Cancel"), 1)}
        return self.order(his, LOOK, *[[("click", {"id": i})] for i in steps], ctls=ctls, page=("winword.exe", "Microsoft Word", ""), dialog=True,
                          text='e1 button "Save"\ne2 button "Don\'t Save"\ne3 button "Cancel"',
                          shows=["Do you want to save changes to Notes.docx?"], allowed=False)

    def test_save_is_not_pressed_against_his_words(self):
        for his in ("close word, saving is not needed", "band kar do, save karna zaroori nahi", "close it, skip saving"):
            with self.subTest(his):
                self.assertEqual(self.press(his, "e1")[0], [])
                did, out = self.press(his, "e1", "e2")           # Claude is told, and then he is asked
                self.assertEqual((did, out.kind), ([], "confirm"), out.text)
                self.assertIn("what isn't saved is lost", out.text)

    def test_left_open_he_is_asked_with_both_ways(self):
        for his in ("close word, maybe save it", "close word, save karu ya nahi"):
            with self.subTest(his):
                did, out = self.press(his, "e1")
                self.assertEqual((did, out.kind), ([], "confirm"), out.text)
                self.assertTrue(out.confirm.step.line.startswith(control_allow.SAVE_FIRST))

    def test_said_outright_it_goes_at_once(self):
        for his in ("save it and close word", "close word but save it first", "save karke band kar"):
            with self.subTest(his):
                self.assertEqual(self.press(his, "e1")[0], [("press", "Save")])


class HisAnswer(SendBase):
    locals().update({n: None for n in dir(SendBase) if n.startswith("test_")})
    LOST = "Close Notes.docx in Word without saving? If you don't save, what isn't saved is lost"

    def answer(self, words, line=LOST, easy=""):
        self.setUp()
        self.part.ask_line, self.part.easy = line, easy
        self.begin()
        self.tell("close word", [("send", {})], [("say", {"text": "ok"})])
        up, n = self.box.up, len(self.claude.requests)
        self.tell(words, [("say", {"text": "ok"})])
        return up, str(self.claude.requests[n:])

    def test_the_question_names_both_ways(self):
        up, _ = self.answer("allowed")
        self.assertIn('to keep it, say "save it"', up)

    def test_only_allowed_drops_his_work(self):
        for words, sent in (("allowed", 1), ("allowed, saving is not needed", 1), ("skip saving", 0), ("save karna zaroori nahi", 0), ("save it", 0)):
            with self.subTest(words):
                _, told = self.answer(words)
                self.assertEqual(len(self.part.sent), sent)
                self.assertEqual("he wants it saved" in told, words == "save it")


if __name__ == "__main__":
    unittest.main()
