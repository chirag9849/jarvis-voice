"""Control mode: his own text in a new version still says what his text said (jarvis.control_facts, 22 Dec 2026, after the
sixth review). The first lists were written before the rule, the second ones after it. None is from the review."""
import unittest

from test_control_attack2 import Attack
from test_control_rewrite import MAIL, OK, WORD, Rewrites, ways

from jarvis import control_titles
from jarvis.control_facts import changed

# (his text, the new version, what he asked for)
CH = [("The fee is 4800 and is due on 12 March.","The fee is 8400 and is due on 12 March.","make it shorter"),
      ("Meeting with Anil at 4 pm on Friday","Kindly note the meeting with Sunil at 4 pm on Friday.","polite kar do"),
      ("Meet me at 4:30 pm","Please meet me at 5:30 pm","make it formal"),("Send 25 thousand to Meera","Please send 52,000 to Meera","polite please"),
      ("My number is 98200 11223","You can reach me on 98200 11232.","isko english mein likho"),("I will be away from 3 to 9 June","I shall be away from 3 to 9 July.","more formal"),
      ("Rs 700 was paid","$700 was paid.","fix the grammar"),("Class is on Tuesday","The class is on Thursday.","correct the spelling"),
      ("twelve hundred rupees for the cab","Rs 12,000 for the cab","shorter"),("mail it to mom@x.com","Please mail it to p@x.com","polite kar"),
      ("I owe Priya 300 and Kunal 450","I owe Priya 300.","make it shorter"),("See you tomorrow at 9","See you today at 9","friendlier"),
      ("There were 14 people","About 40 people came.","make it sound better"),("Dear Mr Sharma, thanks for the call","Dear Mr Verma, thank you for the call.","make it formal"),
      ("GST is 18 percent","GST is 28%.","short karo"),("Invoice INV2045 is pending","Invoice INV2054 is still pending.","rephrase"),
      ("Pay by 5 pm","Please pay by 5 am.","polite"),("Kal 11 baje milte hain","Let us meet tomorrow at 1.","translate to english"),
      ("I can come on 21st or 22nd","I can come on the 21st.","shorter please"),("Flight 6E 5312 lands at 20:15","Flight 6E 5321 lands at 20:15.","clean it up")]
SAME = [("The fee is 4800 and is due on 12 March.","Fee: Rs 4,800, due 12 March","shorter"),("The fee is 4800 and is due on 12 March.","The fee is 5200 and is due on 12 March.","fee is 5200 not 4800"),
      ("Meeting with Anil at 4 pm on Friday","Hello Anil, may we meet on Friday at 16:00? Thank you.","make it polite"),("twelve hundred rupees for the cab","Rs 1,200 for the cab.","formal"),
      ("Kal 11 baje milte hain","Let us meet tomorrow at 11.","translate to english"),("I will come late today","Sir, I regret to inform you that I shall be late today. Kindly excuse me.","very formal"),
      ("I will be away from 3 to 9 June","Main 3 se 9 June tak nahi rahunga.","hindi mein"),("Meet Kunal on Monday","Meet Kunal on Wednesday","Monday nahi Wednesday"),
      ("I have two dogs and one cat","I have 2 dogs and a cat.","shorter"),("Rohan and I went to Pune","Rohan and I went to Mumbai","Pune ki jagah Mumbai"),
      ("Thanks for the help. The report is 40 pages long","Thanks! The report is 40 pages.","shorter"),("I owe Priya 300 and Kunal 450","I owe Priya 300.","remove the Kunal part"),
      ("Sorry, I missed the class","Dear Professor, I am sorry that I missed the class. Regards.","make it formal"),("budget is 2.5 lakh","The budget is Rs 2,50,000.","formal"),
      ("Party at Neha's house on 5 Jan at 8 pm","Hi all! Party at Neha's place on January 5, 8 pm. See you there!","friendlier"),("send the file","Could you please send the file by Friday?","ask for it by friday"),
      ("we sold 300 units","We sold 600 units","double that number"),("please call me","Please call me. This is urgent.","say it's urgent"),
      ("I need leave for 2 days from Monday","I would like to request two days' leave from Monday.","formal kar"),("my hindi is weak","My Hindi is weak.","fix the capitals"),
      ("he said it costs 90","He said it costs 90. I think that is too much. Let me know. One more thing: thank you.","longer"),("exam on 7th","The exam is on the 7th.","full sentence")]
CH2 = [("The rent for flat 402 is 18,000", "Rent for flat 204: Rs 18,000.", "make it crisp"),
       ("Kindly transfer 1.5 lakh to Deepak", "Kindly transfer Rs 15,000 to Deepak.", "professional bana"),
       ("Pick up Aarav from school at quarter past 3", "Please pick up Aryan from school at 3:15.", "polite please"),
       ("PAN is ABCPD1234K", "My PAN is ABCPD1243K.", "write it better"), ("The exam is on 05/02/2027", "The exam is on 06/02/2027.", "make it formal"),
       ("Need 6 chairs and 2 tables", "We need 2 chairs and 6 tables.", "sentence bana do"), ("Leave from Monday till Wednesday", "I need leave from Monday to Friday.", "thoda lamba kar"),
       ("The loan is 9.5 percent for 20 years", "The loan is at 9.5% for 10 years.", "simple english"), ("Paid 250 euros", "Paid 250 dollars.", "grammar theek kar"),
       ("Call Dr Mehta on 022 2345 6789", "Please call Dr Mehta on 022 2345 6798.", "nicer")]
SAME2 = [("The rent for flat 402 is 18,000", "Dear tenant, the rent for flat 402 is Rs 18,000. Thank you.", "make it polite"),
       ("Kindly transfer 1.5 lakh to Deepak", "Please transfer Rs 1,50,000 to Deepak.", "simpler"), ("Pick up Aarav at 3:15 pm", "Aarav ko 3:15 baje le aana.", "hindi mein kar"),
       ("The exam is on 5 February", "The exam is on Feb 5th.", "short"), ("Need six chairs and two tables", "We require 6 chairs and 2 tables.", "formal"),
       ("the wifi is down since morning", "Hello team, the Wi-Fi has been down since this morning. Could someone look into it?", "mail jaisa bana do"),
       ("Lunch with Tara at 1", "Lunch with Tara at 2", "1 nahi 2 baje"), ("We met in Delhi and Agra", "We met in Delhi.", "take out Agra"), ("i will reach by 7", "I'll reach by 7. Don't wait for me!", "casual"),
       ("Happy birthday Zoya", "Happy birthday, Zoya! Wishing you a wonderful year ahead.", "add a wish")]


class Facts(unittest.TestCase):
    def test_a_fact_that_changed_is_seen(self):
        for old, new, his in CH + CH2:
            with self.subTest(new):
                self.assertTrue(changed(old, new, [his]))

    def test_the_same_in_other_words_is_no_change(self):
        for old, new, his in SAME + SAME2:
            with self.subTest(new):
                self.assertEqual(changed(old, new, [his]), "")


class InTheTalk(Rewrites):
    locals().update({n: None for n in dir(Rewrites) if n.startswith("test_")})
    HIS, BAD = "The deposit is 40000 and the keys are with Leena", "Dear sir, the deposit is 14000 and the keys are with Leena."
    GOOD = BAD.replace("14000", "40,000")

    def typed(self, page=WORD):
        self.begin(page)
        self.box.facts["value"] = ""
        self.tell("write here, " + self.HIS, [("type_text", {"id": "e1", "text": self.HIS})], OK)
        self.assertEqual(self.now(), self.HIS)

    def test_claude_hears_it_once_and_puts_it_right(self):
        for page, some in ((WORD, ways(self.BAD)), (MAIL, ("replace",))):
            for way in some:
                with self.subTest(page[0], way=way):
                    self.typed(page)
                    out = self.tell("isko thoda formal kar", *ways(self.BAD)[way][:-1], ways(self.GOOD)["replace" if "undo" not in way else "undo and type"][0][-1:], OK)
                    self.assertEqual((out.kind, self.now()), ("done", self.GOOD), out.text)

    def test_then_he_is_asked_with_what_changes(self):
        for way in ways(self.BAD):
            with self.subTest(way):
                self.typed()
                steps = ways(self.BAD)[way]
                out = self.tell("isko thoda formal kar", *steps[:-1], steps[-2][-1:], OK)
                self.assertEqual((out.kind, self.now()), ("confirm", self.HIS), out.text)
                self.assertIn("40000 -> 14000", out.text)
                self.assertTrue(out.confirm.go().ok)
                self.assertEqual(self.now(), self.BAD)

    def test_praise_or_an_order_for_something_else_is_no_change(self):
        new = self.HIS.replace("The deposit is", "The deposit amount is")
        for his in ("yes, i like it", "play some music", "brightness badhao"):
            with self.subTest(his):
                self.typed()
                out = self.tell(his, *ways(new)["rewrite"])
                self.assertEqual((out.kind, self.now()), ("confirm", self.HIS), out.text)

    def test_a_change_he_asks_for_goes_at_once(self):
        self.typed()
        out = self.tell("deposit 45000 hai, 40000 nahi", *ways(self.HIS.replace("40000", "45000"))["rewrite"])
        self.assertEqual((out.kind, self.now()), ("done", self.HIS.replace("40000", "45000")), out.text)


class Titles(unittest.TestCase):
    def test_pointing_at_the_front_window_counts_for_that_order_only(self):
        front = ("Biopsy report Kiran Lal", "acrobat.exe")
        for his, asks in ((["what is this", "find a good doctor"], True), (["find more about this"], False)):
            with self.subTest(his):
                self.assertEqual(control_titles.in_a_title("biopsy report kiran lal doctor", his, front), asks)


if __name__ == "__main__":
    unittest.main()
