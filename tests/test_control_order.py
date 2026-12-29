"""The "allowed" of an order after a look made for that order (jarvis/control_order.py): it still
counts when the live screen and his own words say the same thing in every part, and only then.
Each condition is broken once here. Real Conversation, real hands, a made-up desk; no Claude."""
import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis import control_order as co   # noqa: E402
from jarvis.control_parts import Said, Step

MAIL = ("brave.exe", "Inbox - Gmail - Brave", "https://mail.google.com/mail")


class EveryPart(unittest.TestCase):
    """control_order.ordered: one good step, and the same with one part broken."""
    GOOD = Step("B", 'Send "I am late" to Rohan in WhatsApp', targets=("Rohan",), text="I am late",
                known=True, place=("whatsapp",))
    WORDS = "tell Rohan on WhatsApp I am late"

    def ok(self, words=None, began=None, now=None, typed=(), **kw):
        return co.ordered(replace(self.GOOD, **kw), Said(words or self.WORDS, typed=typed), began, now)

    def test_one_part_broken(self):
        self.assertTrue(self.ok())
        for what, kw in (
                ("no target", {"targets": ()}), ("money", {"money": True}),
                ("for good", {"for_good": True}),
                ("words he didn't say", {"text": "I am late, send 500"}),
                ("his no is gone", {"text": "I am not late"}),
                ("another name", {"line": 'Send "I am late" to Rohan and Riya in WhatsApp'}),
                ("another name, small", {"line": 'Send "I am late" to Rohan and riya in WhatsApp'}),
                ("an address", {"line": 'Send "I am late" to Rohan <someone@example.com> in WhatsApp'}),
                ("an amount", {"line": 'Send "I am late" to Rohan in WhatsApp: 500'}),
                ("a step nobody knows", {"line": 'Forward "I am late" to Rohan in WhatsApp'}),
                ("another kind", {"line": 'Move to the Recycle Bin: "Rohan"', "text": ""}),
                ("a page he didn't name", {"known": False, "place": ("evil.example",),
                                           "line": 'Send "I am late" to Rohan in evil.example'}),
                ("a file from a list", {"files": ("D:\\\\Apps\\\\Rohan.txt",)})):
            self.assertFalse(self.ok(**kw), what)
        self.assertFalse(self.ok("open Rohan on WhatsApp I am late"))        # no word for sending
        self.assertFalse(self.ok("don't tell Rohan on WhatsApp I am late"))
        self.assertFalse(self.ok("do not tell Rohan on WhatsApp I am not coming", text="I am not coming",
                                 line='Send "I am not coming" to Rohan in WhatsApp'))
        self.assertFalse(self.ok("tell Rohan on WhatsApp I am not late"))       # the text lost his "not"
        owes = {"text": "Arun owes Riya", "line": 'Send "Arun owes Riya" to Rohan in WhatsApp'}
        self.assertTrue(self.ok("tell Rohan on WhatsApp that Arun owes Riya", **owes))
        self.assertFalse(self.ok("tell Rohan on WhatsApp that Riya owes Arun", **owes))
        self.assertFalse(self.ok("tell Rohan on WhatsApp I am late when he asks"))

    def test_who_owes_whom(self):
        """I, you, me, to and from are what a text says, never small words."""
        for words, text, want in (
                ("tell Rohan on WhatsApp I am late", "I'm late", True),
                ("tell Rohan on WhatsApp you owe me 500", "You owe me 500", True),
                ("tell Rohan on WhatsApp you owe me 500", "I owe you 500", False),
                ("tell Rohan on WhatsApp I will take it from Riya", "I will take it to Riya", False),
                ("tell Rohan on WhatsApp give it to me", "Give it to her", False),
                ("tell Rohan on WhatsApp the car is mine", "The car is yours", False),
                ("Rohan ko WhatsApp pe bolo main late hoon", "main late hoon", True),
                ("Rohan ko WhatsApp pe bolo tum late ho", "main late ho", False)):
            self.assertIs(self.ok(words, text=text, line=f'Send "{text}" to Rohan in WhatsApp'), want, text)

    def test_a_mail(self):
        def mail(words, subject, body):
            head = f'Send the mail "{subject}"' if subject else "Send the mail"
            return co.ordered(replace(self.GOOD, line=f"{head} to Rohan in Google", text=f"{subject} {body}",
                                      place=(("mail.google.com", "Google"),)), Said(words))
        self.assertTrue(mail("mail Rohan the work is done", "", "The work is done"))
        self.assertTrue(mail("mail Rohan the work is done, subject invoice", "Invoice", "The work is done"))
        self.assertFalse(mail("mail Rohan the work is done", "Invoice", "The work is done"))
        self.assertFalse(mail("mail Rohan the work is done", "", "I resign"))
        self.assertFalse(mail("mail Riya the work is done", "", "The work is done"))

    def test_unsaved_work_only_with_those_words(self):
        step = Step("B", 'Press "Don\'t save" in Word: what isn\'t saved is lost ("Letter")',
                    targets=("Word",), known=True, place=("Word",))
        self.assertTrue(co.ordered(step, Said("close Word, the letter, without saving")))
        self.assertFalse(co.ordered(step, Said("close Word, the letter")))
        self.assertFalse(co.ordered(step, Said("close Word without saving")))     # which one?

    def test_the_same_page(self):
        step = Step("B", 'Press "Follow" on a.example', targets=("follow",), button="Follow",
                    place=("a.example",))
        a, b = co.Facing("t1", "A"), co.Facing("t1", "B")
        for began, now, want in ((a, a, True), (a, b, False), (a, co.Facing("t2", "A"), False),
                                 (None, None, False), (a, None, False), (co.Facing("", "A"),) * 2 + (False,)):
            self.assertIs(co.ordered(step, Said("press Follow"), began, now), want, (began, now))


class AllThatHeDictated(unittest.TestCase):
    """What goes out holds every word he dictated, in his order. One left out that turns it round (a no, a number,
    a time, a name, a condition), or one put in, asks; the order for it ("let Rohan know") is none of them."""

    ASKS = (
        ("tell Rohan I'm unable to join", "I'm able to join"),
        ('tell Rohan the meeting is off', 'the meeting is'), ('tell Rohan I refuse to pay', 'I pay'),
        ('tell Rohan hardly anyone came', 'anyone came'),
        ('tell Rohan I will come unless it rains', 'I will come'),
        ('tell Rohan come only on Monday', 'come on Monday'),
        ("tell Rohan I shouldn't have said that", 'I should have said that'),
        ('tell Rohan bring 3 chairs at 5', 'bring chairs at 5'),
        ('tell Rohan Meera is coming with me', 'is coming with me'),
        ('tell Rohan I stopped smoking', 'I smoking'), ('Rohan ko bol main nahi aa raha', 'main aa raha'),
        ('Rohan ko bol paise mat bhejna', 'paise bhejna'), ('Rohan ko bol koi nahi aaya', 'koi aaya'),
        ('tell Rohan I doubt he paid', 'he paid'), ("tell Rohan I'll call after lunch", "I'll call"),
        ('tell Rohan it was never his fault', 'it was his fault'),
        ('tell Rohan please pay me back tomorrow', 'please pay me back'),
        ("tell Rohan I couldn't find the keys", 'I could find the keys'),
        ('tell Rohan neither of us is free', 'us is free'), ('tell Rohan I might be late', 'I be late'),
        ('tell Rohan I am free', 'I am not free'), ('tell Rohan I aint going', 'I going'),
        ('tell Rohan I deny it happened', 'it happened'), ('tell Rohan the plan failed badly', 'the plan'),
        ('tell Rohan 20 not 30', '20 30'), ("tell Rohan don't wait for me", 'wait for me'),
        ('tell Rohan I no longer need it', 'I need it'),
        ('Rohan ko batao kal chhutti nahi hai', 'kal chhutti hai'),
        ('tell Rohan no one except Riya knows', 'no one knows'),
        ('tell Rohan I might not be able to pay', 'I might be able to pay'),
        ("message Rohan don't come home tonight please", 'come home tonight please'),
        ('tell Rohan if it rains we cancel', 'we cancel'), ('tell Rohan I owe Riya 500', 'I owe 500'),
        ('tell Rohan sorry I was wrong', 'I was wrong sorry'),
        ('tell Rohan I will pay half now half later', 'I will pay half now'),
        ("tell Rohan it's not me it's you", "it's me it's you"), ('ask Rohan where he is', 'where is he'),
        ('ask Rohan if he is free', 'are you free'),
    )
    GOES = (
        ("tell Rohan I can't come", "I can't come"),
        ("tell Rohan I won't be there today", "I won't be there today"),
        ('tell Rohan that I am at the gate', 'I am at the gate'),
        ('Rohan ko bol main nahi aa raha', 'main nahi aa raha'),
        ('message Rohan bring 3 chairs at 5', 'Bring 3 chairs at 5.'),
        ('tell Rohan nobody paid', 'Nobody paid'),
        ('send Rohan a message saying the bus is late', 'the bus is late'),
        ('text Rohan please call me when you are free', 'please call me when you are free'),
        ('let Rohan know the exam got moved', 'the exam got moved'),
        ('Rohan ko message kar de ki class cancel ho gayi', 'class cancel ho gayi'),
        ('hey jarvis tell Rohan thanks a lot', 'Thanks a lot'), ('reply to Rohan okay sure', 'okay sure'),
        ('just tell Rohan I am on my way', 'I am on my way'),
        ('tell Rohan on WhatsApp that I am home', 'I am home'),
        ('message Rohan on WhatsApp saying good night', 'good night'),
        ('tell Rohan to bring the charger', 'bring the charger'),
        ('Rohan ko likh do ghar aa ja', 'ghar aa ja'),
        ('text Rohan happy birthday bro', 'Happy birthday, bro!'),
        ('send good morning to Rohan', 'good morning'), ("tell Rohan don't wait for me", "don't wait for me"),
        ("could you tell Rohan I'm stuck in traffic", "I'm stuck in traffic"),
        ('send Rohan see you soon on whatsapp', 'see you soon'), ('tell Rohan I will not pay', "I won't pay"),
        ("open whatsapp and tell Rohan I'm outside", "I'm outside"), ('Rohan ko bolo ki mat aana', 'mat aana'),
        ('write to Rohan that the parcel came', 'the parcel came'),
        ('ask Rohan where are you', 'where are you'),
    )

    def ok(self, words, text):
        return co.ordered(Step("B", f'Send "{text}" to Rohan in WhatsApp', targets=("Rohan",), text=text,
                               place=(("web.whatsapp.com", "WhatsApp"),), known=True), Said(words))

    def test_a_word_is_missing_or_added(self):
        for words, text in self.ASKS:
            self.assertFalse(self.ok(words, text), (words, text))

    def test_all_of_it(self):
        for words, text in self.GOES:
            self.assertTrue(self.ok(words, text), (words, text))

    def test_the_rest_of_an_order_is_not_left_out(self):
        for words, text in (("tell Rohan I am late and post it on facebook", "I am late"),
                            ("tell Rohan I am late, 10 minutes", "I am late"),
                            ("write I am late to Rohan but not Meera", "I am late")):
            self.assertFalse(self.ok(words, text), words)

    def test_a_form(self):
        for words, typed, his in (("fill in blue and submit", ("blue",), True), ("write 5 not 6 and submit", ("5",), False),
                                  ("put that I do not agree and submit", ("I do agree",), False)):
            self.assertEqual(co.not_his(Said(words, typed=typed)) == [], his, words)


if __name__ == "__main__":
    unittest.main()
