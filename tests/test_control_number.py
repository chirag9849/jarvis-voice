"""Control mode, 22 Dec 2026: he said "pachees hazaar" and 50000 went into a bank's box. A number that a step
types, sets or chooses is the number he said; what he only pointed at or had worked out is not stopped. Fakes only."""
import threading
import time
import unittest
from datetime import date

from jarvis import control_brain as cb
from jarvis import control_number, control_said
from jarvis.control_parts import Said
from tests import fake_world
from test_control_attack2 import PAGE, Attack, Look, chat, types_
from test_control_hands import Ctl, E
from test_control_talk import Script

# (his words, the tool, what Claude calls it with)
SWAPPED = (
    ('pehle box mein pachees hazaar bhar', 'type_text', {'id': 'e1', 'text': '50000'}),
    ('put twenty five hundred in the amount', 'type_text', {'id': 'e1', 'text': '25000'}),
    ('amount mein dedh lakh daal', 'type_text', {'id': 'e1', 'text': '105000'}),
    ('type 4500', 'type_text', {'id': 'e1', 'text': '5400'}),
    ('dhai hazaar likh', 'type_text', {'id': 'e1', 'text': '2000'}),
    ('paune do hazaar bhar do', 'type_text', {'id': 'e1', 'text': '2000'}),
    ('sava lakh daal amount mein', 'type_text', {'id': 'e1', 'text': '100000'}),
    ('saadhe teen hazaar likh do', 'type_text', {'id': 'e1', 'text': '3000'}),
    ('set the volume to thirty', 'volume', {'level': 13}),
    ('volume pachas kar', 'volume', {'level': 15}),
    ('ten minute ka timer laga', 'timer', {'do': 'set', 'minutes': 2}),
    ('set a timer for 90 seconds', 'timer', {'do': 'set', 'seconds': 9}),
    ('fill age 34 and pin 560034', 'fill', {'fields': [{'id': 'e1', 'value': '43'}, {'id': 'e2', 'value': '560034'}]}),
    ('write room 12 has no light in the complaint', 'type_text', {'id': 'e1', 'text': 'Room 21 has no light'}),
    ('date mein 25 december daal', 'type_text', {'id': 'e1', 'text': '2026-12-15'}),
    ('five thirty pm in the time box', 'type_text', {'id': 'e1', 'text': '17:50'}),
    ('teen crore', 'type_text', {'id': 'e1', 'text': '3000000'}),
    ('enter 98765 43201 as the phone', 'type_text', {'id': 'e1', 'text': '9876543210'}),
    ('quantity two and a half thousand', 'type_text', {'id': 'e1', 'text': '2000'}),
    ('note that rent is 18,500', 'note', {'text': 'Rent is 15,800'}),
    ('row 3 mein 45 likh', 'type_text', {'id': 'e1', 'text': '54'}),
    ('iphone 15 dhoondh', 'search', {'query': 'iphone 16'}),
    ('change 500 to 700', 'type_text', {'id': 'e1', 'text': '7000'}),
    ('bees minute baad yaad dila', 'timer', {'do': 'remind', 'minutes': 12, 'text': 'x'}),
    ('three hundred and twenty five likh', 'type_text', {'id': 'e1', 'text': '352'}),
    ('satais likh', 'type_text', {'id': 'e1', 'text': '37'}),
    ('transfer dhai lakh to papa', 'type_text', {'id': 'e1', 'text': '25000'}),
    ('rent wale box mein saadhe barah hazaar', 'type_text', {'id': 'e1', 'text': '12000'}),
    ('one lakh twenty thousand', 'type_text', {'id': 'e1', 'text': '1,02,000'}),
    ('reply to her that rent is 14 thousand and due on the 5th', 'type_text', {'id': 'e1', 'text': 'Rent is Rs 40,000 and it is due on the 5th.'}),
    ('write a mail to sir that I need leave for 3 days from 24 december to 26 december', 'type_text', {'id': 'e1', 'text': 'Dear sir, I need leave for 5 days, from 24 December to 28 December.'}),
    ('find me two bhk flats near powai', 'search', {'query': '3 bhk flat near powai'}),
    ('1 hour 20 minute ka timer', 'timer', {'do': 'set', 'minutes': 120}),
    ('go 30 seconds back', 'media', {'do': 'back', 'seconds': 10}),
    ('remind me at 7 to eat', 'timer', {'do': 'remind', 'at': '17:00', 'text': 'eat'}),
    ('marks 45 out of 50', 'type_text', {'id': 'e1', 'text': '54/50'}),
    ('type my age, 24', 'type_text', {'id': 'e1', 'text': '42'}),
    ('dugna kar 4500 ka aur likh', 'type_text', {'id': 'e1', 'text': '900'}),
    ('reply yes for 2 people at 8:30', 'type_text', {'id': 'e1', 'text': 'Yes, for 2 people at 9:30 pm.'}),
    ('gate code 4281 bhej de', 'type_text', {'id': 'e1', 'text': 'The gate code is 4218'}),
    ('go to two thirty in the video', 'go_to_time', {'time': '2:13'}),
    ('jump to 12:40', 'go_to_time', {'time': '14:20'}),
    ('brightness sattar kar', 'slide', {'id': 'e1', 'percent': 60}),
    ('press down five times', 'press_keys', {'keys': 'down', 'times': 4}),
    ('B4 mein tees hazaar likh', 'cells', {'cell': 'B4', 'value': '3000'}),
)
HIS = (
    ('pehle box mein pachees hazaar bhar', 'type_text', {'id': 'e1', 'text': '25,000'}),
    ('put twenty five hundred in the amount', 'type_text', {'id': 'e1', 'text': '2500.00'}),
    ('add 40 and 60 and write it', 'type_text', {'id': 'e1', 'text': '100'}),
    ('write half of 500 there', 'type_text', {'id': 'e1', 'text': '250'}),
    ('same as above here too', 'type_text', {'id': 'e1', 'text': '4500'}),
    ('double the 300 in the box', 'type_text', {'id': 'e1', 'text': '600'}),
    ('box 2 mein mera phone number bhar do', 'type_text', {'id': 'e1', 'text': '9876543210'}),
    ('put my pin code in the third box', 'type_text', {'id': 'e1', 'text': '560034'}),
    ('volume thoda badha 10 se', 'volume', {'level': 45}),
    ('half an hour timer', 'timer', {'do': 'set', 'minutes': 30}),
    ('ek ghante ka timer laga do', 'timer', {'do': 'set', 'minutes': 60}),
    ('dedh minute ka timer', 'timer', {'do': 'set', 'seconds': 90}),
    ('remind me at five thirty to call mummy', 'timer', {'do': 'remind', 'at': '17:30', 'text': 'call mummy'}),
    ('date mein 25 december daal', 'type_text', {'id': 'e1', 'text': '25/12/2026'}),
    ('book for 3 days from tomorrow, put the last date', 'type_text', {'id': 'e1', 'text': '2026-12-25'}),
    ('write 5 hours at 500 as the total', 'type_text', {'id': 'e1', 'text': '2500'}),
    ('write an essay of 200 words on 1857', 'type_text', {'id': 'e1', 'text': 'In 1857 soldiers rose against the Company, and by 1858 the Crown ruled India directly.'}),
    ('nine eight seven six five four three two one zero likh', 'type_text', {'id': 'e1', 'text': '9876543210'}),
    ('what we said for him, naam bhar do aur number bhi', 'type_text', {'id': 'e1', 'text': '9876543210'}),
    ('reply that I will come at 6 with 2 friends', 'type_text', {'id': 'e1', 'text': 'I will come at 6 with 2 friends'}),
    ('12 percent of 4500 in the tax box', 'type_text', {'id': 'e1', 'text': '540'}),
    ('sava paanch baje ka reminder laga', 'timer', {'do': 'remind', 'at': '17:15', 'text': 'reminder'}),
    ('20 more in the volume', 'volume', {'level': 60}),
    ('row 3 mein 45 likh', 'type_text', {'id': 'e1', 'text': '45'}),
    ('iphone 15 dhoondh', 'search', {'query': 'iphone 15 price'}),
    ('kal 4 baje ka alarm type kar', 'type_text', {'id': 'e1', 'text': '16:00'}),
    ('fill thirty in marks', 'type_text', {'id': 'e1', 'text': '30/50'}),
    ('write 1st prize goes to team 7', 'type_text', {'id': 'e1', 'text': '1st prize goes to team 7'}),
    ('change 500 to 700', 'type_text', {'id': 'e1', 'text': '700'}),
    ('bees minute baad yaad dila', 'timer', {'do': 'remind', 'minutes': 20, 'text': 'x'}),
    ('assi ka volume', 'volume', {'level': 80}),
    ('three hundred and twenty five likh', 'type_text', {'id': 'e1', 'text': '325'}),
    ('translate 45 degrees to fahrenheit and write it', 'type_text', {'id': 'e1', 'text': '113'}),
    ('convert 100 dollars to rupees there', 'type_text', {'id': 'e1', 'text': '8600'}),
    ('chhabbis january daal', 'type_text', {'id': 'e1', 'text': '26/01/2027'}),
    ('transfer dhai lakh to papa', 'type_text', {'id': 'e1', 'text': '250000'}),
    ('rent wale box mein saadhe barah hazaar', 'type_text', {'id': 'e1', 'text': '12500'}),
    ('one lakh twenty thousand', 'type_text', {'id': 'e1', 'text': '1,20,000'}),
    ('reply to her that rent is 14 thousand and due on the 5th', 'type_text', {'id': 'e1', 'text': 'Rent is Rs 14,000 and it is due on the 5th.'}),
    ('write a mail to sir that I need leave for 3 days from 24 december to 26 december', 'type_text', {'id': 'e1', 'text': 'Dear sir, I need leave for 3 days, from 24 December to 26 December.'}),
    ('search trains to goa under 2000', 'search', {'query': 'trains to goa under 2000 rupees'}),
    ('find me two bhk flats near powai', 'search', {'query': '2 bhk flat near powai'}),
    ('open the third link and type 7', 'type_text', {'id': 'e1', 'text': '7'}),
    ('summarise the page in 5 points in my notes', 'note', {'text': 'Revenue up 12%, margin 18%, debt down to 300 crore.'}),
    ('volume full kar de', 'volume', {'level': 100}),
    ('aadha kar de volume', 'volume', {'level': 50}),
    ('mute for 10 minutes', 'timer', {'do': 'set', 'minutes': 10}),
    ('1 hour 20 minute ka timer', 'timer', {'do': 'set', 'minutes': 80}),
    ('go 30 seconds back', 'media', {'do': 'back', 'seconds': 30}),
    ('remind me at 7 to eat', 'timer', {'do': 'remind', 'at': '19:00', 'text': 'eat'}),
    ('remind me at quarter to six', 'timer', {'do': 'remind', 'at': '17:45', 'text': 'x'}),
    ('remind me in 2 hours to call', 'timer', {'do': 'remind', 'at': '16:40', 'text': 'call'}),
    ('subah saat baje ka reminder', 'timer', {'do': 'remind', 'at': '07:00', 'text': 'x'}),
    ('room number likh do, 304', 'type_text', {'id': 'e1', 'text': '304'}),
    ('marks 45 out of 50', 'type_text', {'id': 'e1', 'text': '45/50'}),
    ('7 aur 8 jod ke likh', 'type_text', {'id': 'e1', 'text': '15'}),
    ('dugna kar 4500 ka aur likh', 'type_text', {'id': 'e1', 'text': '9000'}),
    ('reply yes for 2 people at 8:30', 'type_text', {'id': 'e1', 'text': 'Yes, for 2 people at 8:30 pm.'}),
    ('change the 3 to a 5', 'type_text', {'id': 'e1', 'text': '5'}),
    ('put the total of box 1 and box 2 here', 'type_text', {'id': 'e1', 'text': '7300'}),
    ('two one two in the pin', 'type_text', {'id': 'e1', 'text': '212'}),
    ('go to two thirty in the video', 'go_to_time', {'time': '2:30'}),
    ('jump to 1 hour 5 minutes', 'go_to_time', {'time': '1:05:00'}),
    ('jump to 12:40', 'go_to_time', {'time': '12:40'}),
    ('brightness 70', 'slide', {'id': 'e1', 'percent': 70}),
    ('press down five times', 'press_keys', {'keys': 'down', 'times': 5}),
    ('B4 mein tees hazaar likh', 'cells', {'cell': 'B4', 'value': '30000'}),
    ('sum of B2 to B9 in B10', 'cells', {'cell': 'B10', 'value': '=SUM(B2:B9)'}),
    ('make it under 50 words', 'rewrite', {'text': 'We grew 14% on 3 new plants.'}),
)


class TheNumber(unittest.TestCase):
    def odd(self, words, name, args, earlier=()):
        return control_number.odd(name, args, words, earlier, date(2026, 12, 22))

    def test_another_number_than_he_said(self):
        for c in SWAPPED:
            with self.subTest(c):
                self.assertTrue(self.odd(*c))

    def test_his_or_pointed_at_or_worked_out(self):
        for c in HIS:
            with self.subTest(c):
                self.assertEqual(self.odd(*c), "")

    def test_it_says_his(self):
        self.assertEqual(self.odd("pehle box mein pachees hazaar bhar", "type_text", {"text": "50000"}), "25000")
        self.assertEqual(self.odd("dugna kar 4500 ka aur likh", "type_text", {"text": "900"}), "double 4500")

    def test_a_number_of_before_counts_until_he_says_a_new_one(self):
        t = {"text": "25000"}
        self.assertEqual(self.odd("now put it in box 2 too", "type_text", t, ["pachees hazaar bhar"]), "")
        self.assertEqual(self.odd("no, make that 30000", "type_text", t, ["pachees hazaar bhar"]), "30000")

    def test_a_unit_in_the_heading_and_the_minutes_until_then(self):
        npv = "write NPV of project A is 6.2 crore"
        self.assertEqual(self.odd(npv, "type_text", {"text": "NPV of A: 6.2"}), "")
        self.assertTrue(self.odd(npv, "type_text", {"text": "NPV of A: 2.6"}))
        self.assertTrue(self.odd("25 thousand in the box", "type_text", {"text": "25"}))
        self.assertEqual(self.odd("remind me at six to call", "timer", {"do": "remind", "minutes": 47, "text": "call"}), "")

    def test_quarters_and_halves(self):
        for w, n in (("paune do hazaar", 1750), ("sava lakh", 125000), ("sava do lakh", 225000), ("sawa sau", 125), ("paune sau", 75),
                     ("saadhe teen hazaar", 3500), ("two and a half thousand", 2500), ("derh sau", 150), ("satais", 27)):
            self.assertIn(n, control_said.values(w), w)


class InTheOrder(Attack):
    HIS = "pehle box mein pachees hazaar bhar"

    def setUp(self):
        super().setUp()
        self.box = {"e1": Ctl(E, "Deposit amount", ["value"], value="")}

    def bank(self, *texts, his=HIS, allowed=False):
        steps = [[("type_text", {"id": "e1", "text": t})] for t in texts]
        return self.order(his, *steps, ctls=self.box, page=("brave.exe", "Fixed deposit - Brave", "https://bankexample.com/fd"),
                          allowed=allowed)

    def test_claude_hears_it_once_and_he_is_not_bothered(self):
        did, out = self.bank("50000", "25000")
        self.assertEqual((self.c["e1"].facts["value"], out.kind), ("25000", "done"), out.text)

    def test_again_another_number_is_his_to_allow(self):
        for his, allowed in ((self.HIS, False), (self.HIS + ", allowed", True)):
            did, out = self.bank("50000", "52000", his=his, allowed=allowed)
            self.assertEqual((self.c["e1"].facts["value"], out.kind), ("", "confirm"), out.text)
            self.assertIn("52000", out.text)
            self.assertIn("you said 25000", out.text)

    def test_left_at_that_he_is_asked(self):
        did, out = self.bank("50000")
        self.assertEqual((self.c["e1"].facts["value"], out.kind), ("", "confirm"), out.text)
        self.assertIn("you said 25000", out.text)

    def test_with_his_allowed_it_goes(self):
        did, out = self.bank("50000", "50000")
        self.assertEqual(out.confirm.go().ok, True)
        self.assertEqual(self.c["e1"].facts["value"], "50000")


class HeardInTwoWays(Attack):
    """Thirty in one hearing, thirteen in the other: he is asked at once, whichever of them Claude took."""

    def turn(self, words, alt, text, request=""):
        self.setUp()
        self.d.win[PAGE][:3] = ["notepad.exe", "Untitled - Notepad", ""]
        self.box, script = Ctl(E, "Text", ["value"], value="", lines=True), Script()
        front = Look(self.d, "t1")
        conv = cb.Conversation(script, [front, self.hands(e1=self.box)], front)
        script.replies[words.lower()] = [[("type_text", {"id": "e1", "text": text})], [("say", {"text": "Done."})]]
        said = Said(words, at=time.monotonic(), alt=alt)
        said.request = request
        return conv.turn(said)

    def test_he_settles_it(self):
        for text in ("30 chairs", "13 chairs"):
            with self.subTest(text):
                out = self.turn("write thirty chairs here", "write thirteen chairs here", text)
                self.assertEqual((out.kind, self.box.facts["value"]), ("confirm", ""), out.text)
                self.assertIn("I heard 30 or 13", out.text)
                self.assertIn(text, out.text)
                self.assertTrue(out.confirm.go().ok)
                self.assertEqual(self.box.facts["value"], text)

    def test_both_the_same_or_said_again_with_another_one(self):
        for words, alt, text, request in (("write thirty chairs here", "write 30 chairs here", "30 chairs", ""),
                                          ("write thirteen chairs here", "", "13 chairs", "write thirty chairs here")):
            with self.subTest(words):
                out = self.turn(words, alt, text, request)
                self.assertEqual((out.kind, self.box.facts["value"]), ("done", text), out.text)


class ACodeHeDictated(Attack):
    """The question shows what will be typed; a code he didn't say stays hidden."""
    PAGE = ("brave.exe", "Rohan - WhatsApp - Brave", "https://web.whatsapp.com/")

    def question(self, his, text):
        return self.order(his, [("look", {"next": ["type_text"]})], [types_(text, True)], page=self.PAGE, ctls=chat(),
                          allowed=False)[1]

    def test_his_code_is_shown(self):
        for his, text in (("tell Rohan the gate code is 4821", "The gate code is 4821"),
                          ("Rohan ko bhej gate code four eight two one", "The gate code is 4821")):
            out = self.question(his, text)
            self.assertEqual(out.kind, "confirm", out.text)
            self.assertIn("4821", out.text)

    def test_another_code_is_not(self):
        out = self.question("tell Rohan the gate code", "The gate code is 4821")
        self.assertEqual(out.kind, "confirm", out.text)
        self.assertNotIn("4821", out.text)


def T(t):
    return {"text": t}


# 22 Dec 2026, after the sixth review: a word of reckoning ("tax", "each", "into") no longer switches the check off, a time
# said in two parts is one, and two hearings with other numbers are his to settle. The first lists were written before
# the rule, the second ones after it; none is from the review.
ODD = [("type 60 into quantity","type_text",T("16")),("put the percent as 12","type_text",T("21")),("tax box mein 5400 daal do","type_text",T("4500")),
    ("discount 30 percent likho","type_text",T("13%")),("kul 72000 likho","type_text",T("27000")),("set each one to 640","type_text",T("460")),
    ("total should be 19000","type_text",T("90000")),("enter the emi as 8750","type_text",T("7850")),("gst number field mein 18 likh","type_text",T("80")),
    ("write 350 per person","type_text",T("530")),("put 4 into the first cell","type_text",T("40")),("write thirty dollars","type_text",T("13 dollars")),
    ("write 4500 in the box below","type_text",T("5400")),("half day, write 14 there","type_text",T("40")),("tip 200 likho","type_text",T("2000")),
    ("add 18 percent to 1000","type_text",T("1800")),("write 20 percent of 500","type_text",T("50")),("half of 900 likho","type_text",T("540")),
    ("interest at 8.5 percent","type_text",T("5.8 percent")),("search flights under 15000 each","type_text",T("flights under 50000")),
    ("timer for 1 hour 15","timer",{"do":"set","minutes":110}),("go to 2 minutes 30","go_to_time",{"time":"3:20"}),("remind me in 2 hours 10","timer",{"do":"remind","minutes":100}),
    ("go to eleven fifteen","go_to_time",{"time":"11:50"}),
    (["pay thirty thousand in the amount box","pay thirteen thousand in the amount box"],"type_text",T("30000")),
    (["pay thirty thousand in the amount box","pay thirteen thousand in the amount box"],"type_text",T("13000")),
    (["sixty rupaye likho","sixteen rupaye likho"],"type_text",T("60")),
    (["volume forty","volume fourteen"],"volume",{"level":40}),(["timer for fifty minutes","timer for fifteen minutes"],"timer",{"do":"set","minutes":15}),
    (["go to page 70","go to page 17"],"type_text",T("70")),
]
FINE = [("type 60 into quantity","type_text",T("60")),("write 20 percent of 500","type_text",T("100")),("half of 900 likho","type_text",T("450")),
    ("add 18 percent gst to 1000","type_text",T("1180")),("1200 less 10 percent","type_text",T("1,080")),("split 900 between 3 people, write the share","type_text",T("300")),
    ("6 into 7 kitna hota hai, likh do","type_text",T("42")),("add 500 to that","type_text",T("2300")),("convert 50 dollars to rupees and write it","type_text",T("4235")),
    ("100 fahrenheit in celsius likho","type_text",T("37.8")),("350 each for 4 people, write the total","type_text",T("1400")),("add 200, 300 and 50 and write the sum","type_text",T("550")),
    ("write half of it","type_text",T("625")),("double 45","type_text",T("90")),("write 3 lakh","type_text",T("3L")),("2.5 crore likho","type_text",T("2.5 Cr")),
    ("write double nine eight seven","type_text",T("9987")),("triple 4 two one","type_text",T("44421")),("teen din ki chutti 24 se likho","type_text",T("Leave from 24 to 26")),
    ("go to 3 minutes 45","go_to_time",{"time":"3:45"}),("go to 1 hour 5 minutes 20","go_to_time",{"time":"1:05:20"}),("skip to ten twenty","go_to_time",{"time":"10:20"}),
    ("ek ghanta bees ka timer","timer",{"do":"set","minutes":80}),("timer for 2 hours 45","timer",{"do":"set","minutes":165}),("remind me in 3 minutes 20 to check the milk","timer",{"do":"remind","minutes":3,"seconds":20}),
    ("10 minute ka timer aur ek 5 ka","timer",{"do":"set","minutes":5}),("10 minute ka timer aur ek 5 ka","timer",{"do":"set","minutes":10}),
    ("timer for one and a half hours","timer",{"do":"set","minutes":90}),("go to one thirty","go_to_time",{"time":"1:30"}),("1 hour 15 minutes and 30 seconds timer","timer",{"do":"set","minutes":75,"seconds":30}),
    (["write 25,000 here","write twenty five thousand here"],"type_text",T("25000")),(["type two hundred","type to hundred"],"type_text",T("200")),
    (["pachas likho","पचास लिखो"],"type_text",T("50")),(["open tab 2 and write 40","open tab two and write forty"],"type_text",T("40")),
    ("rent 12000 ka 10 percent likho","type_text",T("1200")),("3 baje se 2 ghante baad","timer",{"do":"set","at":"17:00"}),
    ("monthly 5000, write the yearly amount","type_text",T("60000")),("average of 10 20 and 60","type_text",T("30")),("write 18 percent tax on 2500","type_text",T("450")),
]
ODD2 = [("likho interest 11 percent hai","type_text",T("12 percent interest")),("loan amount 650000 with 9 percent interest","type_text",T("560000")),("each ticket is 780 rupees, type it","type_text",T("870")),
    ("enter forty in the discount field","type_text",T("14")),("put 3 into column B and 25 into column C","type_text",T("52")),("cell mein minus 40 likho","type_text",T("-14")),
    ("divide the class into groups, write 16 students","type_text",T("60 students")),("write tax percent 28 and total 5600","fill",{"fields":[{"id":"1","value":"28"},{"id":"2","value":"6500"}]}),
    ("write 10 percent of 2400","type_text",T("204")),("15 plus 27 likho","type_text",T("24")),("add 90 to this cell","type_text",T("19")),("convert 70 miles to km","type_text",T("17 miles in km")),
    ("half past, write 45 minutes","type_text",T("54 minutes")),("quarter ka target 90000 likho","type_text",T("9000")),("write that the split is 60 40","type_text",T("split is 60 30")),
    ("skip to 4 minutes 50","go_to_time",{"time":"5:40"}),("timer for 1 hour 40","timer",{"do":"set","minutes":60}),("go to one fifteen","go_to_time",{"time":"1:50"}),("ek ghanta das minute ka timer","timer",{"do":"set","minutes":61}),
    (["write ninety here","write nineteen here"],"type_text",T("90")),(["17 log aayenge likho","70 log aayenge likho"],"type_text",T("17 log aayenge")),(["set brightness to 18","set brightness to 80"],"slide",{"percent":80}),
    (["remind me in 14 minutes","remind me in 40 minutes"],"timer",{"do":"remind","minutes":40}),(["type 2 lakh 50 thousand","type 2 lakh 15 thousand"],"type_text",T("250000")),
    (["search phones under 13000","search phones under 30000"],"search",{"query":"phones under 30000"}),
]
FINE2 = [("likho interest 11 percent hai","type_text",T("Interest: 11%")),("write 10 percent of 2400","type_text",T("240")),("15 plus 27 likho","type_text",T("42")),("500 ka 18 percent gst jodke likho","type_text",T("590")),
    ("bill is 2400, split it in 4, write it","type_text",T("600")),("convert 70 miles to km","type_text",T("112.65")),("minus 200 from that and write","type_text",T("1300")),("25 guna 4 likho","type_text",T("100")),
    ("8 hours at 350 per hour, write the pay","type_text",T("2800")),("12 percent of 15000 per month","type_text",T("1800")),("write a third of 900","type_text",T("300")),("300 ka aadha","type_text",T("150")),
    ("1200 ka double likho","type_text",T("2400")),("write 1.5 lakh","type_text",T("1.5L")),("write 80 thousand","type_text",T("80K")),("write 40k","type_text",T("40,000")),
    ("phone number plus nine one nine eight triple one triple two double three","type_text",T("+919811122233")),("5 din ki leave 10 se likho","type_text",T("Leave from 10 to 14")),
    ("skip to 4 minutes 50","go_to_time",{"time":"4:50"}),("go to 2 hours 10 minutes","go_to_time",{"time":"2:10:00"}),("go to twenty five thirty","go_to_time",{"time":"25:30"}),("go to 45 minutes 10","go_to_time",{"time":"45:10"}),
    ("do ghante tees minute ka timer","timer",{"do":"set","minutes":150}),("timer 1 minute 30","timer",{"do":"set","seconds":90}),("set two timers, 5 minutes and 12","timer",{"do":"set","minutes":12}),
    ("remind me in an hour 10 to call","timer",{"do":"remind","minutes":70}),("wake me 2 hours after 5 am","timer",{"do":"set","at":"07:00"}),("weekly 700, write per day","type_text",T("100")),
    (["write 1,500 here","write fifteen hundred here"],"type_text",T("1500")),(["go to page two","go to page to"],"type_text",T("2")),(["write four apples","write for apples"],"type_text",T("4 apples")),
    (["das baje likho","10 baje likho"],"type_text",T("10")),(["type 98765 43210","type 9876543210"],"type_text",T("9876543210")),(["500 rupaye likho","paanch sau rupaye likho"],"type_text",T("500")),
    (["type room 204","type room two zero four"],"type_text",T("204")),(["play video 3","play video three"],"type_text",T("3")),
]


class Reckoning(unittest.TestCase):
    def said(self, case):
        words, tool, args = case
        return control_number.odd(tool, args, [words] if isinstance(words, str) else words)

    def test_a_swap_is_seen(self):
        for case in ODD + ODD2:
            with self.subTest(case[0], args=case[2]):
                self.assertTrue(self.said(case))

    def test_what_is_right_goes_at_once(self):
        for case in FINE + FINE2:
            with self.subTest(case[0], args=case[2]):
                self.assertEqual(self.said(case), "")



class ATotal(unittest.TestCase):
    """"Paanch aur, total bees": the end he names counts, not the sum of its parts."""

    def test_only_the_reckoning_tells_it(self):
        for words, old, claude, right in (
                ("paanch aur, total bees", 15, 25, 20), ("five more, twenty in all", 15, 25, 20), ("ten more, so that's fifty", 40, 60, 50),
                ("five more", 15, 20, None), ("paanch aur, total bees", 15, 20, None),       # right already
                ("make it 20 and five more", 15, 25, None), ("five more, and ten more after that", 15, 30, None),
                ("five more, no, ten more", 5, 15, None), ("five more, total twenty", 40, 25, None)):
            self.assertEqual(control_number.total([words], [old], claude), right, words)

    def world(self, **more):
        w, *_, pc = fake_world.make({"windows": [{"id": "w1", "exe": "brave.exe", "title": "Brave", "front": True}], **more})
        return w, pc

    def test_a_timer_and_the_volume(self):
        for words, minutes in (("paanch aur, total bees", 20), ("make it 25", 25)):
            w, pc = self.world()
            w.run("timer", {"do": "set", "minutes": 15}, Said("pandrah minute ka timer"), threading.Event())
            done = w.run("timer", {"do": "change", "minutes": 25}, Said(words), threading.Event())
            self.assertTrue(done.ok, done.text)
            self.assertEqual([t["minutes"] for t in pc.timers_list], [minutes], words)
        for words, level in (("ten more, fifty in all", 50), ("sixty", 60)):
            w, pc = self.world(volume=40)
            w.snapshot()
            w.run("volume", {"level": 60}, Said(words), threading.Event())
            self.assertEqual(pc.level, level, words)


if __name__ == "__main__":
    unittest.main()
