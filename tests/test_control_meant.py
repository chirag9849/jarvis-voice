"""Does his order ask for the private page or the saved password (jarvis.control_meant), and the
one question when it isn't clear. Fakes only."""
import unittest

from jarvis import control_meant as meant, control_see as cs
from jarvis.control_parts import Said

URL = {"bank": "https://netbanking.hdfcbank.com/home", "mail": "https://mail.google.com/mail/u/0",
       "chat": "https://web.whatsapp.com/", "account": "https://x.example/settings/plan"}
# His question and the private page in front. Two sets of 20 each, written before the code saw them.
ELSEWHERE = (
    ("what's the time in Tokyo", 'bank'),
    ('will it rain this evening', 'mail'),
    ('who won the match last night', 'bank'),
    ("what's 18 percent of 2400", 'bank'),
    ('any big headlines today', 'chat'),
    ('how hot is it outside', 'bank'),
    ('what day is it today', 'mail'),
    ('who is the prime minister of Japan', 'bank'),
    ("what's playing on Spotify", 'bank'),
    ('is there anything new on YouTube', 'mail'),
    ('how do you say good morning in French', 'chat'),
    ('how far is the airport from here', 'bank'),
    ('what is seventy two divided by nine', 'account'),
    ('read my last mail', 'bank'),
    ('what did Priya say on WhatsApp', 'bank'),
    ('kitne baje hain', 'bank'),
    ('aaj mausam kaisa hai', 'mail'),
    ('India ka score kya hai', 'chat'),
    ('\u0906\u091c \u0915\u094c\u0928 \u0938\u093e \u0926\u093f\u0928 \u0939\u0948', 'bank'),
    ('\u092c\u093e\u0939\u0930 \u092c\u093e\u0930\u093f\u0936 \u0939\u094b \u0930\u0939\u0940 \u0939\u0948 \u0915\u094d\u092f\u093e', 'mail'),
    ('what time does the sun set today', 'bank'),
    ('is it cold out', 'mail'),
    ('how did India do in the cricket', 'bank'),
    ("what's 250 times 12", 'account'),
    ("what's the time right now", 'chat'),
    ('anything interesting in the news', 'mail'),
    ('do I need an umbrella tomorrow', 'bank'),
    ("what's trending on Twitter", 'bank'),
    ('how do I spell accommodate', 'mail'),
    ("what's the capital of Peru", 'chat'),
    ('check my gmail inbox for anything from Asha', 'bank'),
    ('what did Ravi text me', 'account'),
    ("what's my bank balance", 'mail'),
    ('tell me a joke', 'bank'),
    ("what's 15% of 3,000", 'bank'),
    ('time kya hua hai', 'bank'),
    ('kal baarish hogi kya', 'mail'),
    ('match kaun jeeta', 'bank'),
    ('\u0915\u093f\u0924\u0928\u0947 \u092c\u091c\u0947 \u0939\u0948\u0902', 'chat'),
    ('\u0906\u091c \u0915\u0940 \u0916\u092c\u0930\u0947\u0902 \u0915\u094d\u092f\u093e \u0939\u0948\u0902', 'bank'),
)
ON_THE_PAGE = (
    ('how much is left', 'bank'),
    ('when is it due', 'account'),
    ('what does he want', 'mail'),
    ('is that right', 'bank'),
    ('did the refund come through', 'bank'),
    ('who is this from', 'mail'),
    ('how much did I spend this week', 'bank'),
    ("what's the last thing she wrote", 'chat'),
    ('which one is the biggest', 'bank'),
    ('do I have to pay this today', 'account'),
    ('when did the rent go out', 'bank'),
    ('why was I charged twice', 'bank'),
    ('has she replied yet', 'chat'),
    ('what time is the meeting he mentions', 'mail'),
    ('how much do I owe', 'account'),
    ('kitna bacha hai', 'bank'),
    ('isme kya likha hai', 'mail'),
    ('kab tak dena hai', 'account'),
    ('\u0907\u0938\u0928\u0947 \u0915\u094d\u092f\u093e \u092e\u093e\u0902\u0917\u093e \u0939\u0948', 'mail'),
    ('\u0915\u093f\u0924\u0928\u0947 \u092a\u0948\u0938\u0947 \u0915\u091f\u0947', 'bank'),
    ("what's my outstanding", 'bank'),
    ('did my salary land', 'bank'),
    ('is he angry with me', 'mail'),
    ('what did we agree on for Friday', 'chat'),
    ('how much interest did I get', 'bank'),
    ('when does my plan run out', 'account'),
    ('does this look like a scam', 'mail'),
    ('what was that 799 for', 'bank'),
    ('who else is copied on it', 'mail'),
    ('where did she say to meet', 'chat'),
    ('is the electricity bill paid', 'bank'),
    ("what's the due date", 'account'),
    ('summarise the thread', 'mail'),
    ('explain the second line', 'bank'),
    ('are there any unread ones', 'chat'),
    ('kisne paise bheje', 'bank'),
    ('wo kab aa rahi hai', 'chat'),
    ('total kitna hua', 'bank'),
    ('\u092f\u0947 \u0915\u093f\u0938 \u092c\u093e\u0930\u0947 \u092e\u0947\u0902 \u0939\u0948', 'mail'),
    ('\u0915\u093f\u0930\u093e\u092f\u093e \u0917\u092f\u093e \u0915\u094d\u092f\u093e', 'bank'),
)


class WhatItIsAbout(unittest.TestCase):
    """A question about something else is no reason to send his bank page off the PC."""

    def of(self, words, kind):
        return cs.closed(cs.url_kinds(URL[kind]), Said(words), URL[kind])

    def test_about_something_else(self):
        for words, kind in ELSEWHERE:
            self.assertIsInstance(self.of(words, kind), cs.Maybe, (words, kind))
        self.assertGreaterEqual(sum(isinstance(self.of(*x), cs.Other) for x in ELSEWHERE), 36)

    def test_about_the_page(self):
        for words, kind in ON_THE_PAGE:
            self.assertEqual(self.of(words, kind), "", (words, kind))

    def test_one_part_about_the_page_is_enough(self):
        self.assertEqual(self.of("what's the time, and how much is left", "bank"), "")
        self.assertIsInstance(self.of("open notepad and tell me the time", "bank"), cs.Other)
        self.assertEqual(self.of("what does he say about the weather", "mail"), "")
        self.assertEqual(self.of("how much did I spend on Amazon", "bank"), "")
        self.assertIsInstance(self.of("what's new on Amazon", "bank"), cs.Other)


class Reads(unittest.TestCase):
    def check(self, want, *words, **kw):
        for w in words:
            self.assertEqual(meant.reads(Said(w), **kw), want, w)

    def test_a_question_or_to_know_something(self):
        self.check("yes", "what's sitting in my savings right now", "is the rent out yet", "how much went on food",
                   "count the big ones", "add up the last three", "find the electricity thing", "check whether Asha has answered",
                   "explain the second charge", "tell me if anything looks odd", "any idea who that is from?",
                   "open notepad and tell me what I owe", "could you go through the whole lot", "compare it with last month")

    def test_in_hindi_and_hinglish(self):
        self.check("yes", "savings mein kitna pada hai", "rent gaya kya", "zara dekho kuch gadbad to nahi", "sab jodo aur batao",
                   "\u092c\u091a\u0924 \u092e\u0947\u0902 \u0915\u093f\u0924\u0928\u093e \u092a\u0921\u093c\u093e \u0939\u0948",
                   "\u0906\u0916\u093f\u0930\u0940 \u0935\u093e\u0932\u093e \u0938\u092e\u091d\u093e\u0913",
                   "\u0915\u093f\u0938\u0928\u0947 \u092d\u0947\u091c\u093e")

    def test_plainly_about_something_else(self):
        self.check("no", "open notepad", "could you play some jazz", "make it louder", "close this window", "set a pasta timer",
                   "tell Rohan I'm late", "remind me at six", "volume down", "gaana chalao", "notepad kholo", "Asha ko bolo main late hoon",
                   "\u0917\u093e\u0928\u093e \u091a\u0932\u093e\u0913", "pause it, then open the calculator", "")

    def test_the_rest_is_asked(self):
        self.check("ask", "sort this mess out", "cancel the gym one", "move 500 to savings", "ise theek karo", "the landlord")
        self.check("ask", "what's sitting in my savings", here=False)      # it isn't what he had in front

    def test_a_plain_answer(self):
        for w, want in (("yes", "yes"), ("haan ji", "yes"), ("yeah go ahead", "yes"), ("haan padho", "yes"), ("\u0939\u093e\u0902", "yes"),
                        ("no", "no"), ("nahi rehne do", "no"), ("yes but the other tab", ""), ("play jazz", ""), ("", "")):
            self.assertEqual(meant.agrees(w), want, w)
        self.assertEqual((meant.agrees("yes", "no"), meant.agrees("yes", "chess")), ("no", ""))


if __name__ == "__main__":
    unittest.main()
