"""jarvis/control_doubt.py: whatever the brain says, a closing he may not have ordered, or not of that
many things, is asked about once."""
import unittest

from jarvis import control_doubt
from jarvis.control_parts import Said
from scripts import control_talk_check as talks
from tests.test_control_local import Asking, Claude

LISTS = ["notepad grocery list", "notepad luggage list"]


class Doubt(unittest.TestCase):
    def doubt(self, words, names=("word essay",), **kw):
        said = Said(words)
        for k, v in kw.items():
            setattr(said, k, v)
        return control_doubt.closing(said, list(names))

    def test_words_that_say_nothing_of_closing(self):
        for w in ("make it smaller", "isko chhota karo", "what is the time", "open the essay", "louder",
                  "I want it bigger", "go to the next tab"):
            self.assertTrue(self.doubt(w), w)

    def test_many_ways_to_say_that_it_goes(self):
        for w in ("close it", "shut that", "get rid of it", "I'm done with it", "isko hata do", "band karo",
                  "uda de", "I don't need this any more", "iski zaroorat nahi", "you can let it go", "that can go",
                  "khatam karo isko", "ab ye nahi chahiye", "take that one out", "clothes the essay",
                  "clause the essay"):
            self.assertFalse(self.doubt(w), w)

    def test_one_thing_said_and_several_to_go(self):
        for w in ("close it", "close this window", "woh list band kar de yaar", "close that list"):
            self.assertTrue(self.doubt(w, LISTS), w)
        for w in ("close both", "close the lists", "dono band kar", "close the grocery one and the luggage one",
                  "close grocery luggage", "sab band karo", "close these", "close all notepads"):
            self.assertFalse(self.doubt(w, LISTS), w)

    def test_an_answer_to_a_question_and_a_step_of_the_same_order_are_not_judged_again(self):
        self.assertFalse(self.doubt("the second one", asked="Which one, the essay or the list?"))
        self.assertFalse(self.doubt("go on", goes_on=True))

    def test_either_hearing_may_say_it(self):
        self.assertFalse(self.doubt("clown the essay", alt="close the essay"))

    def test_he_is_asked_and_a_yes_closes_it(self):
        world = {"windows": [{"id": "w1", "exe": "winword.exe", "title": "Essay.docx - Word", "front": True}]}
        t = talks.Talk(world, Asking(Claude(("close", {"ids": ["w1"]}))), 0.1, 0.05)
        out = t.conv.turn("make it smaller")
        self.assertEqual((out.kind, out.text), ("confirm", 'Close Word "Essay.docx"?'))
        self.assertEqual([w.id for w in t.conv.world.snapshot().windows], ["w1"])

    def test_what_jarvis_opened_itself_goes_without_a_question(self):
        world = {"windows": [{"id": "w1", "exe": "winword.exe", "title": "Essay.docx - Word", "front": True}]}
        wire = Claude(("open", {"items": [{"kind": "app", "name": "clock"}, {"kind": "app", "name": "notepad"}]}))
        t = talks.Talk(world, Asking(wire), 0.1, 0.05)
        new = [i for _, d in t.conv.turn("clock and notepad").did for i in d.opened]
        wire.answer = (("close", {"ids": new}),)
        self.assertEqual(t.conv.turn("close it").kind, "done")


class TheVerbOfTheOrderBefore(unittest.TestCase):
    """"Close calculator", then "paint bhi": a short line without a verb goes on from the order just before it."""
    DESK = {"windows": [{"id": "w1", "exe": "winword.exe", "title": "Essay.docx - Word", "front": True},
                        {"id": "w2", "exe": "excel.exe", "title": "Budget.xlsx - Excel"},
                        {"id": "w3", "exe": "notepad.exe", "title": "todo - Notepad"}]}

    def play(self, *turns, opened=("calculator", "paint")):
        """The last outcome, and the apps that are open after it. Each turn: his words, the thing the brain closes."""
        wire = Claude(("open", {"items": [{"kind": "app", "name": n} for n in opened]}))
        self.t = t = talks.Talk(self.DESK, Asking(wire), 0.1, 0.05)
        if opened:
            t.conv.turn("open " + " and ".join(opened))
        for words, app in turns:
            ids = [w.id for w in t.conv.world.snapshot().windows if app and app in w.app.lower()]
            wire.answer = (("close", {"ids": ids}),) if app else (("say", {"text": "Three."}),)
            out = t.conv.turn(words)
        return out, [w.app.lower() for w in t.conv.world.snapshot().windows]

    def test_it_takes_the_verb(self):
        for words in ("paint too", "paint bhi", "ab paint bhi", "the other one also", "dusra wala bhi", "and this", "and paint"):
            with self.subTest(words):
                out, left = self.play(("close calculator", "calc"), (words, "paint"))
                self.assertEqual((out.kind, "paint" in left), ("done", False), out.text)
        out, left = self.play(("close calculator", "calc"), ("paint bhi", "paint"), ("and excel", "excel"))
        self.assertEqual((out.kind, "excel" in left), ("done", False))       # one after the other, his own window too
        out, left = self.play(("close paint", "paint"), ("no not paint, I meant calculator", "calc"))
        self.assertEqual((out.kind, "calculator" in left), ("done", False), out.text)

    def test_only_from_the_order_just_before_and_only_such_a_line(self):
        for turns in ([("paint bhi", "paint")], [("close calculator", "calc"), ("what time is it", ""), ("paint bhi", "paint")],
                      *([("close calculator", "calc"), (w, "paint")] for w in (
                          "make paint smaller", "paint nahi", "not paint", "show me paint", "word bhi", "is paint open", "no",
                          "paint and tell him I am late"))):
            with self.subTest(turns):
                out, left = self.play(*turns)
                self.assertEqual((out.kind, "paint" in left), ("confirm", True), out.text)

    def test_said_wrong_he_keeps_what_he_names(self):
        out, left = self.play(("close everything, not word, I meant excel", "excel"), opened=())
        self.assertEqual((out.kind, "excel" in left), ("confirm", True))

    def test_a_plain_yes_is_enough_for_the_doubt(self):
        from jarvis import control_allow
        for words, got in (("yes", "yes"), ("haan", "yes"), ("haan band karo", "yes"), ("band kar do", "yes"), ("yes close it", "yes"),
                           ("haan isko band karo", "yes"), ("allowed", "yes"), ("no", "no"), ("band mat karo", "no"),
                           ("close word", "other"), ("yes he is coming", "other"), ("close the door please", "other")):
            with self.subTest(words):
                out, _ = self.play(("make paint smaller", "paint"))
                p = control_allow.Permit()
                p.put(out, "make paint smaller")
                p.showing()
                self.assertEqual(p.answer(Said(words))[0] in ("yes",), got == "yes", words)

    def test_the_other_questions_still_want_allowed(self):
        out, _ = self.play(("keep word open", "word"), opened=())
        self.assertEqual((out.kind, out.confirm.step.easy), ("confirm", ""))
        page = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Inbox", "front": True}],
                "tabs": [{"id": f"t{i}", "win": "w1", "pos": i, "site": "a.com", "title": f"Page {i}", "showing": i == 1} for i in (1, 2)]}
        t = talks.Talk(page, Asking(Claude(("close", {"ids": ["w1"]}))), 0.1, 0.05)
        out = t.conv.turn("make it smaller")                 # a whole browser with its tabs
        self.assertEqual((out.kind, out.confirm.step.easy), ("confirm", ""))


class ThingsHePointsAt(unittest.TestCase):
    """"These two", "both", "inko": what the brain picked and he never spoke of is asked about."""
    DESK = {"windows": [{"id": "w1", "exe": "notepad.exe", "title": "todo - Notepad", "front": True},
                        {"id": "w2", "exe": "brave.exe", "title": "Inbox"},
                        {"id": "w3", "exe": "winword.exe", "title": "Essay.docx - Word"},
                        {"id": "w4", "exe": "excel.exe", "title": "Budget.xlsx - Excel"}],
            "tabs": [{"id": "t1", "win": "w2", "pos": 1, "site": "mail.google.com", "title": "Inbox (4)", "showing": True}]}

    def last(self, *turns):
        """(kind, text, ids still open) after the last of (his words, one call)."""
        wire = Claude()
        t = talks.Talk(self.DESK, Asking(wire), 0.1, 0.05)
        for words, call in turns:
            wire.answer = (call,)
            out = t.conv.turn(words)
        return out.kind, out.text, sorted(w.id for w in t.conv.world.snapshot().windows)

    def test_a_window_the_brain_took_wrongly(self):
        # He said invoice and essay; the brain had taken his browser with the mail for the invoice.
        moved = ("put the invoice on the left side, essay on the other",
                 ("arrange", {"items": [{"id": "w2", "to": "left"}, {"id": "w3", "to": "right"}]}))
        for words in ("fine, close these two", "close both", "inko band karo", "dono band kar", "close them"):
            with self.subTest(words):
                kind, text, left = self.last(moved, (words, ("close", {"ids": ["w2", "w3"]})))
                self.assertEqual((kind, len(left)), ("confirm", 4))
                self.assertIn("Brave", text)
                self.assertIn("Essay", text)
        kind, text, _ = self.last(moved, ("minimise both", ("arrange", {"items": [
            {"id": "w2", "to": "minimise"}, {"id": "w3", "to": "minimise"}]})))
        self.assertEqual((kind, text), ("confirm", "Minimise Brave window?"))

    def test_what_he_was_shown_when_he_pointed_is_his_choice(self):
        wrong = ("switch", {"id": "w2"})                       # the mail
        self.assertIn("Brave", self.last(("and the latest invoice", wrong), ("open the essay", ("switch", {"id": "w3"})),
                                         ("minimise both", ("arrange", {"items": [
                                             {"id": "w2", "to": "minimise"}, {"id": "w3", "to": "minimise"}]})))[1])
        self.assertEqual(self.last(("show me the other one", wrong), ("open the essay", ("switch", {"id": "w3"})),
                                   ("minimise both", ("arrange", {"items": [
                                       {"id": "w2", "to": "minimise"}, {"id": "w3", "to": "minimise"}]})))[0], "done")

    def test_everyday_orders_get_no_new_question(self):
        show = ("bring up word and excel", ("switch", {"id": "w3"}))
        both = {"ids": ["w3", "w4"]}
        for turns in ([("close word and excel", ("close", both))],
                      [("essay aur budget dono band kar do", ("close", both))],
                      [("close this", ("close", {"ids": ["w1"]}))],
                      [("go to excel", ("switch", {"id": "w4"})), ("close it", ("close", {"ids": ["w4"]}))],
                      [("shut the essay", ("close", {"ids": ["w3"]}))],
                      [("minimise this", ("arrange", {"items": [{"id": "w1", "to": "minimise"}]}))],
                      [show, ("minimise them", ("arrange", {"items": [{"id": "w3", "to": "minimise"}, {"id": "w4", "to": "minimise"}]}))],
                      [("minimise the mail", ("arrange", {"items": [{"id": "w2", "to": "minimise"}]}))],
                      [("minimise everything", ("arrange", {"items": [{"id": i, "to": "minimise"} for i in ("w1", "w2", "w3", "w4")]}))]):
            with self.subTest(turns[-1][0]):
                self.assertEqual(self.last(*turns)[0], "done")


if __name__ == "__main__":
    unittest.main()
