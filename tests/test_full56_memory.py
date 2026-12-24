"""Full look with Opus 5.6, 2026-12-22: who a message goes to, and which rule goes.

A saved WhatsApp number counted as proof of the person, but the name was matched by
letters inside other letters ("Riya" is inside "Priya"), so a confirmed message could go to
someone else. Taught rules were dropped the same way: by likeness of spelling."""
import tempfile
import unittest
from pathlib import Path

from jarvis.memory import Memory


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.m = Memory(Path(self.tmp.name) / "memory.json")

    def save(self, *names):
        for i, n in enumerate(names):
            self.m.remember("contacts", f"1415555010{i}", n)


class ContactTests(Base):
    def test_a_name_inside_another_name_is_someone_else(self):
        self.save("Riya", "Ann")
        for said in ("Priya", "Joanna", "Riyansh"):
            self.assertIsNone(self.m.contact(said), said)

    def test_a_name_that_only_looks_alike_is_someone_else(self):
        self.save("Rohan")
        self.assertIsNone(self.m.contact("Rohana"))
        self.assertIsNone(self.m.contact("Roshan"))

    def test_a_fuller_name_than_the_saved_one_is_not_a_match(self):
        self.save("Riya")
        self.assertIsNone(self.m.contact("Riya Kapoor"))

    def test_part_of_a_saved_name_counts_only_when_one_person_has_it(self):
        self.save("Riya Kapoor", "Arjun Mehta")
        self.assertEqual(self.m.contact("riya"), "14155550100")
        self.save("Riya Kapoor", "Arjun Mehta", "Riya Sen")
        self.assertIsNone(self.m.contact("riya"))
        self.assertEqual(self.m.contact("Riya Sen"), "14155550102")

    def test_the_ways_he_says_a_saved_name_still_work(self):
        self.save("Mom", "Rohan Office")
        for said in ("mom", "Mom's", "my mom", "MOM.", "to Mom"):
            self.assertEqual(self.m.contact(said), "14155550100", said)
        self.assertEqual(self.m.contact("office Rohan"), "14155550101")
        self.assertIsNone(self.m.contact(""))
        self.assertIsNone(self.m.contact("my"))


class SendQuestionTests(Base):
    def test_the_question_names_the_saved_person_it_will_go_to(self):
        from jarvis import tools
        self.save("Riya Kapoor")
        t = tools.Tools.__new__(tools.Tools)
        t.memory, t.cfg = self.m, {"agent": {}}
        t._bind = lambda app: {}
        ask = t._screen_task("tell Riya I am late", "whatsapp", "I am late", "Riya").run()
        self.assertEqual(ask.question, 'Send "I am late" to Riya Kapoor on WhatsApp?')
        ask = t._screen_task("tell Priya I am late", "whatsapp", "I am late", "Priya").run()
        self.assertEqual(ask.question, 'Send "I am late" to Priya on WhatsApp?')


class RuleTests(Base):
    def test_a_rule_about_something_else_is_kept(self):
        pairs = (("open YouTube on the second screen", "open Netflix on the second screen"),
                 ("when I say lights out turn the lamp off",
                  "when I say lights out turn the fan off"),
                 ("play music at volume 30 at night", "play music at volume 50 at noon"))
        for old, new in pairs:
            self.m.learn_rule(old)
            self.m.learn_rule(new)
            self.assertIn(old, self.m.data["rules"])
            self.assertEqual(self.m.data["rules"][-1], new)

    def test_the_same_rule_again_replaces_it(self):
        self.m.learn_rule("open YouTube on the second screen")
        self.m.learn_rule("Always open YouTube on the second screen, please.")
        self.assertEqual(self.m.data["rules"],
                         ["Always open YouTube on the second screen, please"])

    def test_forgetting_a_rule_he_never_taught_forgets_nothing(self):
        self.m.learn_rule("when I say chill, play the lofi playlist")
        self.m.learn_rule("open YouTube on the second screen")
        for about in ("when I say cricket open Hotstar", "the rule for when it is on Netflix"):
            self.assertIsNone(self.m.forget_rule(about), about)
        self.assertEqual(len(self.m.data["rules"]), 2)
        self.assertEqual(self.m.forget_rule("the rule about YouTube"),
                         "open YouTube on the second screen")


if __name__ == "__main__":
    unittest.main()
