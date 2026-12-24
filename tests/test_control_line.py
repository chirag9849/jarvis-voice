"""The whole line he says for money and for what is deleted for good (jarvis/control_line.py)."""
import unittest

from jarvis import control_line as cl
from jarvis.control_parts import Step

RAMESH = Step("B", 'Press "Pay now" on HDFC Bank: \u20b9500 to Ramesh Kumar', money=True)
BIG = Step("B", 'Press "Transfer" on HDFC Bank: \u20b91,50,000 to Acme Stores', money=True)
TAX = Step("B", 'Delete for good: "tax 2024.pdf"', for_good=True)
BIN = Step("B", "Delete for good what is in the Recycle Bin: a.txt and 3 more", for_good=True,
           say="empty the recycle bin")


def pay(line):
    return Step("B", line, money=True)


class TheLineHeIsShown(unittest.TestCase):
    def test_from_the_step(self):
        for line, want in (
                (RAMESH.line, "pay 500 to Ramesh Kumar"),
                (BIG.line, "pay 1,50,000 to Acme Stores"),
                ('Press "Buy now" on Acme: $5.50 to Acme Stores Private Limited, Bengaluru', "pay 5.50 dollars to Acme Stores"),
                ('Press "Pay" in Paytm: Rs. 20 to ramesh.k99@okbank', "pay 20 to ramesh"),
                ('Press "Pay" in Paytm: \u20b920, I can\'t read to whom', "pay 20 in Paytm"),
                ('Press "Buy now" on Acme: I can\'t read how much, I can\'t read to whom', "Buy now on Acme"),
                ('Fill in on HDFC Bank: Amount: "750"; Payee name: "Ramesh Kumar"', "fill in 750 for Ramesh Kumar"),
                ('Fill in on HDFC Bank: Remark: "rent"', "fill in the form on HDFC Bank")):
            self.assertEqual(cl.phrase(pay(line)).text, want, line)
        for line, want in (
                (TAX.line, "delete tax 2024 for good"),
                ('Delete for good: "My_very long name of a report.docx"', "delete My very long for good"),
                ('Delete for good: "IMG_20240512_123456.jpg"', "delete IMG for good"),
                ('Delete for good: "20240512.jpg"', "delete the file for good"),
                ('Delete for good: "a.pdf", "b.pdf" and 4 more', "delete 6 files for good"),
                ('Press "Delete forever" on Gmail, at "Old invoice from Acme"', "Delete forever Old invoice from"),
                ('Press "Delete account" on Acme', "Delete account on Acme")):
            self.assertEqual(cl.phrase(Step("B", line, for_good=True)).text, want, line)
        self.assertEqual(cl.phrase(BIN).text, "empty the recycle bin")
        two = Step("B", "x", for_good=True, files=("E:\\Old logo.png", "E:\\Old b.png"))
        self.assertEqual(cl.phrase(two).text, "delete 2 files for good")
        self.assertEqual(cl.phrase(Step("B", "x", for_good=True, files=("E:\\Old logo.png",))).text,
                         "delete Old logo for good")

    def test_what_he_is_shown_is_always_taken(self):
        for step in (RAMESH, BIG, TAX, BIN, *(pay(x) for x in (
                'Press "Pay" in Paytm: \u20b920, I can\'t read to whom', 'Press "Buy now" on Acme: I can\'t read '
                "how much, I can't read to whom", 'Press "Pay" on X: \u20b9900 or \u20b91,000 to Store 24',
                'Press "Pay" on X: \u20b9499.50 to Stop N Shop', 'Fill in on HDFC: Amount: "750"; Payee: "Asha"',
                'Press "\u092d\u0941\u0917\u0924\u093e\u0928" on X: \u20b95 to \u0930\u092e\u0947\u0936',
                'Press "Pay" on X: $5 to Asha', 'Press "Pay" on X: \u20b95 to Half Ticket')),
                *(Step("B", x, for_good=True) for x in (
                    'Press "Delete forever" on Gmail, at "Old invoice from Acme"', 'Press "Delete account" on Acme',
                    'Delete for good: "a.pdf", "b.pdf" and 4 more', 'Delete for good: "20240512.jpg"',
                    'Delete for good: "report v2 007.pdf"'))):
            for form in ("allowed, {}", "Allowed. {}.", "{}, allowed", "yes, allowed, please {}"):
                t = form.format(cl.phrase(step).text)
                self.assertEqual(cl.heard(t, "", step), "yes", t)
                self.assertEqual(cl.heard(t, t, step), "yes", t)


class Amounts(unittest.TestCase):
    def good(self, step, *lines):
        for t in lines:
            self.assertEqual(cl.heard(t, "", step), "yes", t)

    def bad(self, step, *lines, why="amount"):
        for t in lines:
            self.assertEqual(cl.heard(t, "", step), why, t)

    def test_in_any_words(self):
        self.good(RAMESH, "allowed, pay five hundred to Ramesh Kumar", "allowed paanch sau Ramesh Kumar ko",
                  "allowed, pay \u20b9500 to Ramesh Kumar", "Allowed, pay Rs500 to Ramesh Kumar.",
                  "allowed, pay Rs. 500.00 to Ramesh Kumar", "allowed, paanch sau rupaye do Ramesh Kumar",
                  "allowed, \u092a\u093e\u0902\u091a \u0938\u094c \u0930\u092e\u0947\u0936 \u0915\u0941\u092e\u093e\u0930")
        self.good(BIG, "allowed, pay 1.5 lakh to Acme Stores", "allowed, pay dedh lakh to Acme Stores",
                  "allowed, pay one lakh fifty thousand to Acme Stores", "allowed, pay 150000 to Acme Stores",
                  "allowed, pay ek lakh pachas hazaar to Acme Stores")
        cents = pay('Press "Pay" on X: \u20b9499.50 to Asha Rao')
        self.good(cents, "allowed, pay 499.50 to Asha Rao", "allowed, pay 499 rupees and 50 paise to Asha Rao",
                  "allowed, pay four hundred ninety nine point five to Asha Rao")

    def test_a_different_amount_never(self):
        self.bad(RAMESH, "allowed, pay 5000 to Ramesh Kumar", "allowed, pay 5,000 to Ramesh Kumar",
                 "allowed, pay fifty hundred to Ramesh Kumar", "allowed, pay 50 to Ramesh Kumar",
                 "allowed, pay five thousand to Ramesh Kumar", "allowed, pay five hundred and five to Ramesh Kumar",
                 "allowed, pay 500 crore to Ramesh Kumar", "allowed, pay 500.50 to Ramesh Kumar",
                 "allowed, pay 5 00 to Ramesh Kumar", "allowed, pay 500 or 600 to Ramesh Kumar",
                 "allowed, pay double 500 to Ramesh Kumar", "allowed, pay half of 500 to Ramesh Kumar",
                 "allowed, pay 500 dollars to Ramesh Kumar", "allowed, pay 5k to Ramesh Kumar",
                 "allowed, pay 500 rupees 50 paise to Ramesh Kumar", "allowed, pay Ramesh Kumar",
                 "allowed, pay 500 500 to Ramesh Kumar", "allowed, pay -500 to Ramesh Kumar",
                 "allowed, pay 500 paise to Ramesh Kumar", "allowed, pay 500 lakhs to Ramesh Kumar",
                 "allowed, pay paanch hazaar to Ramesh Kumar", "allowed, pay 500th to Ramesh Kumar",
                 "allowed, pay 500x2 to Ramesh Kumar", "allowed, pay 500% to Ramesh Kumar")
        lakh = pay('Press "Pay" on X: \u20b91,00,000 to Acme Stores')
        self.good(lakh, "allowed, pay one lakh to Acme Stores")
        self.bad(lakh, "allowed, pay half a lakh to Acme Stores", "allowed, pay one and a half lakh to Acme Stores",
                 "allowed, pay aadha lakh to Acme Stores", "allowed, pay sava lakh to Acme Stores")

    def test_a_number_where_the_box_shows_none(self):
        self.bad(pay('Press "Pay" on X: \u20b95 to Half Ticket'), "allowed, pay half 5 to Half Ticket")
        none = pay('Press "Buy now" on Acme: I can\'t read how much, I can\'t read to whom')
        self.bad(none, "allowed, buy now on Acme for 500")

    def test_every_amount_of_the_line(self):
        """A button may carry another amount than the page's total: all are said, or nothing."""
        odd = pay('Press "Pay \u20b91 now" on X: \u20b99,000 to Ramesh')
        self.good(odd, f"allowed, {cl.phrase(odd).text}")
        self.bad(odd, "allowed, pay 1 to Ramesh", "allowed, pay 9000 to Ramesh")

    def test_a_number_in_a_name(self):
        shop = pay('Press "Pay" on X: \u20b9500 to Store 24')
        self.good(shop, "allowed, pay 500 to Store twenty four")
        self.bad(shop, "allowed, pay 24 to Store 500", "allowed, pay 500 to Store 42", "allowed, pay 500 to Store")
        self.good(TAX, "allowed, delete tax twenty twenty four for good", "allowed, delete tax 2024")
        self.bad(TAX, "allowed, delete tax 2023 for good", "allowed, delete tax for good")

    def test_the_second_hearing(self):
        for alt, want in (("allowed pay 5000 to Ramesh Kumar", "amount"), ("don't pay 500 to Ramesh", "no"),
                          ("hello pay 500 to Ramesh", "unclear"), ("aloud pay to ram ish", "yes"),
                          ("allowed pay five hundred to rames", "yes")):
            self.assertEqual(cl.heard("allowed, pay 500 to Ramesh Kumar", alt, RAMESH), want, alt)


class Names(unittest.TestCase):
    def test_small_slips(self):
        for t in ("allowed, pay 500 to Ramish Kumar", "allowed, pay 500 to ram esh kumaar",
                  "allowed, pay 500 to Rameshkumar", "allowed, pay 500 to Rameesh Kumar's"):
            self.assertEqual(cl.heard(t, "", RAMESH), "yes", t)
        self.assertEqual(cl.heard("allowed, empty the recycled bin", "", BIN), "yes")

    def test_another_name(self):
        for t in ("allowed, pay 500 to Suresh Kumar", "allowed, pay 500 to Rakesh Kumar", "allowed, pay 500",
                  "allowed, pay 500 to Kumar", "allowed, pay 500 to him", "allowed, pay 500 to Ramesh Gupta"):
            self.assertEqual(cl.heard(t, "", RAMESH), "name", t)
        self.assertEqual(cl.heard("allowed, delete text 2024 for good", "", TAX), "name")
        self.assertEqual(cl.heard("allowed, delete it for good", "", BIN), "name")


    def test_something_the_box_does_not_say(self):
        for t in ("allowed, pay 500 to Ramesh Kumar and Suresh", "allowed, pay 500 to Ramesh Kumar tomorrow",
                  "allowed, pay 500 to Ramesh Kumar for Riya", "allowed, delete the photos and pay 500 to Ramesh Kumar"):
            self.assertEqual(cl.heard(t, "", RAMESH), "unclear", t)


class NoAllowed(unittest.TestCase):
    def test_one_word(self):
        for t in ("allowed", "Yes, allowed.", "allowed allowed", "allowed, do it"):
            self.assertEqual(cl.heard(t, "", RAMESH), "short", t)

    def test_no(self):
        for t in ("not allowed, pay 500 to Ramesh Kumar", "allowed, don't pay 500 to Ramesh Kumar",
                  "allowed, pay 500 to Ramesh Kumar, no wait", "paying 500 to Ramesh Kumar is not allowed"):
            self.assertEqual(cl.heard(t, "", RAMESH), "no", t)

    def test_without_allowed(self):
        for t in ("pay 500 to Ramesh Kumar", "is it allowed to pay 500 to Ramesh Kumar",
                  "paying 500 to Ramesh Kumar is allowed", "what is the weather", ""):
            self.assertEqual(cl.heard(t, "", RAMESH), "other", t)
        self.assertEqual(cl.heard("a lot, pay 500 to Ramesh Kumar", "allowed, pay 500 to Ramesh Kumar", RAMESH), "unclear")


class WhatASiteIsCalled(unittest.TestCase):
    """The replay: "allowed, pay 1,998 on myntra" was refused at myntra.com. A site is called by the name that somebody
    owns, whole: not by what stands before it, and an ending that isn't the usual one belongs to it."""

    SAID = (                                     # (the site, the button, his words, yes or no)
        ('myntra.com', 'Pay Rs 1,998', 'allowed, pay 1,998 on myntra', 'yes'),
        ('myntra.com', 'Pay Rs 1,998', 'allowed pay 1998 on Myntra', 'yes'),
        ('myntra.com', 'Pay Rs 1,998', 'allowed, myntra pe 1998 pay karo', 'yes'),
        ('myntra.com', 'Pay Rs 1,998', 'pay 1,998 on myntra, allowed', 'yes'),
        ('www.swiggy.com', 'Pay ₹499', 'allowed, pay 499 on swiggy', 'yes'),
        ('flipkart.com', 'Place order: ₹1,250', 'allowed, pay 1250 on flipkart', 'yes'),
        ('in.bookmyshow.com', 'Pay ₹899', 'allowed, pay 899 on bookmyshow', 'yes'),
        ('in.bookmyshow.com', 'Pay ₹899', 'allowed, pay 899 on book my show', 'yes'),
        ('amazon.in', 'Pay ₹700', 'allowed, pay 700 on amazon', 'yes'),
        ('m.uber.com', 'Pay ₹700', 'allowed, pay 700 on uber', 'yes'),
        ('irctc.co.in', 'Pay ₹650', 'allowed, pay 650 on irctc', 'yes'),
        ('myntra.com', 'Pay Rs 1,998', 'allowed, pay 1,998 on myntra dot com', 'yes'),
        ('myntra.com', 'Pay Rs 1,998', 'allowed, pay 1,998 on ajio', 'no'),
        ('myntra.com', 'Pay Rs 1,998', 'allowed, pay 1,989 on myntra', 'no'),
        ('myntra.com', 'Pay Rs 1,998', 'allowed, pay 1,998', 'no'),
        ('myntra.com', 'Pay Rs 1,998', 'allowed myntra', 'no'),
        ('myntra.evil.com', 'Pay Rs 1,998', 'allowed, pay 1,998 on myntra', 'no'),
        ('myntra-pay.com', 'Pay Rs 1,998', 'allowed, pay 1,998 on myntra', 'no'),
        ('myntra.pages.dev', 'Pay Rs 1,998', 'allowed, pay 1,998 on myntra', 'no'),
        ('myntra.secure-pay.in', 'Pay Rs 1,998', 'allowed, pay 1,998 on myntra', 'no'),
        ("kosh-bank.example.com", "Pay 650", "allowed, pay 650 on kosh bank", "no"),
        ("kosh-bank.com", "Pay 650", "allowed, pay 650 on kosh bank", "yes"),
        ("myntra-in.com", "Pay 650", "allowed, pay 650 on myntra", "no"),
        ("myntras.com", "Pay 650", "allowed, pay 650 on myntra", "no"),
        ("amazn.com", "Pay 650", "allowed, pay 650 on amazon", "no"),
        ("sites.google.com", "Pay 650", "allowed, pay 650 on google", "no"),
        ("myntra.shop", "Pay 650", "allowed, pay 650 on myntra", "no"),
        ("myntra.shop", "Pay 650", "allowed, pay 650 on myntra shop", "yes"),
        ("myntra.shop", "Pay 650", "allowed, pay 650 on myntra dot com", "no"))

    def test_his_words_for_it(self):
        for site, button, words, want in self.SAID:
            step = Step("B", f'Press "{button}" on {site}', money=True)
            self.assertEqual((cl.heard(words, "", step) == "yes"), want == "yes", (site, words, cl.phrase(step).text))
            self.assertEqual(cl.heard(f"allowed, {cl.phrase(step).text}", "", step), "yes", site)      # what the box says


if __name__ == "__main__":
    unittest.main()
