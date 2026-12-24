"""Control mode, 22 Dec 2026, a day of ordinary use: what goes on after a mail was read (notes, reminders, a site
he names), orders that point at a row of the mail list, "don't save" to Jarvis's own question, and a list of
buttons that Claude asked for without saying what comes after. Fakes only."""
import unittest
from types import SimpleNamespace

import tests  # noqa: F401
from jarvis import control_allow as allow, control_brain as cb, control_meant as meant, control_number, control_words as words
from jarvis.control_parts import Done, Said, Step
from test_control_talk import TalkBase

DAY = {
    "windows": [{"id": "w1", "exe": "brave.exe", "title": "Inbox (3) - Gmail - Brave", "front": True},
                {"id": "w2", "exe": "WINWORD.EXE", "title": "Cover letter.docx - Word", "saved": False},
                {"id": "w3", "exe": "notepad.exe", "title": "list.txt - Notepad"}],
    "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail.com", "title": "Inbox (3)", "showing": True},
             {"id": "t2", "win": "w1", "pos": 2, "site": "economictimes.com", "title": "Rates stay as they are"}],
    "pages": {"t1": "Inbox\n1 HDFC Bank: Your December statement\n2 Placement Office: Interview slot 24 Dec 11:00",
              "t2": "Rates stay as they are\nBank shares rose.", "w2": "Dear Hiring Manager,", "w3": "milk"},
    "elements": {"t1": [{"id": "e10", "label": "HDFC Bank: Your December statement", "role": "row"},
                        {"id": "e11", "label": "Placement Office: Interview slot 24 Dec 11:00", "role": "row"},
                        {"id": "e12", "label": "Delete"}],
                 "t2": [{"id": "e20", "label": "Accept all cookies"}, {"id": "e21", "label": "Bank shares rose", "role": "link"}]}}


def look(*after):
    return [("look", {"what": "page", "next": list(after)})]


def lists(**a):
    return [("elements", a)]


def site(address):
    return [("open", {"items": [{"kind": "address", "name": address}]})]


SLOT = [("say", {"text": "A slot on 24 December."})]


class Day(TalkBase):
    scene = DAY

    def after_a_mail(self):
        self.begin()
        self.tell("read this mail page", look(), SLOT)
        self.assertTrue(self.talk.conv.private)

    def asked(self):
        return self.talk.allow_text() if self.talk.permit.waits else ""

    def there(self, word):
        s = self.world.snapshot()
        return any(word in f"{x.title} {getattr(x, 'site', '')}".lower() for x in (*s.windows, *s.tabs))


class KeptAfterAMail(Day):
    def remind(self, says, **a):
        self.tell(says, [("timer", {"do": "remind", **a})])

    def test_his_words_and_a_day_go_at_once(self):
        self.after_a_mail()
        self.remind("remind me to buy a shirt tomorrow at 6", text="buy a shirt", at="18:00", day="2026-12-23")
        self.assertEqual((self.asked(), len(self.fake.timers_list)), ("", 1))

    def test_other_words_are_shown_and_a_yes_sets_it(self):
        self.after_a_mail()
        self.remind("kal subah 8 baje yaad dilana ki gym jana hai", text="go to the gym", at="08:00")
        self.assertEqual(self.asked(), 'Set this reminder: "go to the gym", at 08:00? Say "yes".')
        self.assertEqual(self.fake.timers_list, [])
        self.tell("haan")
        self.assertEqual((self.asked(), len(self.fake.timers_list)), ("", 1))

    def test_a_no_sets_nothing(self):
        self.after_a_mail()
        self.remind("kal subah 8 baje yaad dilana ki gym jana hai", text="go to the gym", at="08:00")
        self.tell("no")
        self.assertEqual((self.asked(), self.fake.timers_list), ("", []))

    def test_that_mail_in_his_notes(self):
        self.after_a_mail()
        saved = []
        self.fake.note = lambda text: saved.append(text) or True
        self.tell("put that mail in my notes", [("note", {"text": "Interview slot 24 Dec 11:00, Placement Office"})])
        self.assertEqual(self.asked(), 'Save this note: "Interview slot 24 Dec 11:00, Placement Office"? Say "yes".')
        self.assertEqual(saved, [])
        self.tell("yes")
        self.assertEqual(saved, ["Interview slot 24 Dec 11:00, Placement Office"])

    def test_a_question_saves_nothing_and_asks_nothing(self):
        self.after_a_mail()
        self.tell("what does this mail say", look(), [("note", {"text": "Transfer 5000 to Placement"})], SLOT)
        self.assertEqual(self.asked(), "")

    def test_for_good_stays_his_own_words_and_says_so_to_him(self):
        self.after_a_mail()
        conv, said = self.talk.conv, Said("remember that")
        done = conv._asks_to_keep(None, "remember", {"text": "the slot is at 11"}, said)
        self.assertFalse(done.ask)
        self.assertNotRegex(conv._for_him(done, "remember", {}), r"\b(?:he|him|his)\b")

    def test_a_time_that_is_none_is_text(self):
        self.after_a_mail()
        new = self.talk.conv._not_kept("timer", {"do": "remind", "text": "call", "at": "interview 11"}, Said("remind me to call"))
        self.assertIn("interview", new)


class WrittenForClaude(Day):
    def test_no_box_talks_about_him(self):
        self.begin()
        for text, line in (("Not run: he said so.", 'I couldn\'t do this: Note "milk".'),
                           ("Nothing was typed. Ask him in one line what he wants.", "Nothing was typed.")):
            self.assertEqual(self.talk.conv._for_him(Done(False, text), "note", {"text": "milk"}), line)

    def test_a_plain_line_stays(self):
        self.begin()
        for text in ("There is no tab t9 any more.", '"Is he there" isn\'t open.'):
            self.assertEqual(self.talk.conv._for_him(Done(False, text), "note", {}), text)


class RowsOfTheList(Day):
    def test_what_points_at_a_row(self):
        for t in ("star the placement one", "snooze the bank one", "delete the bank one", "pin the first one", "open the latest",
                  "archive the mail", "bank wala star karo", "pehla wala delete kar do"):
            self.assertEqual(meant.reads(Said(t), kind="mail"), meant.YES, t)

    def test_what_does_not(self):
        for t in ("close the bank one", "play the first one", "open the first tab", "open the latest excel file",
                  "delete the second file", "switch to the other one", "excel wala save karo", "netflix wala chala do"):
            self.assertNotEqual(meant.reads(Said(t), kind="mail"), meant.YES, t)
        self.assertNotEqual(meant.reads(Said("star the placement one"), kind="bank"), meant.YES)

    def test_it_goes_at_once(self):
        self.begin()
        self.tell("star the placement one", lists(match="Placement", next=["click"]), [("click", {"id": "e11"})])
        self.assertEqual((self.asked(), self.fake.clicked), ("", ["e11"]))


class ASiteHeNames(Day):
    def test_it_opens_at_once(self):
        self.after_a_mail()
        self.tell("open the go indigo website", site("https://www.goindigo.in"))
        self.assertEqual(self.asked(), "")
        self.assertTrue(self.there("goindigo"))

    def test_more_than_the_site_asks_and_says_why(self):
        self.after_a_mail()
        self.tell("open the kotak careers page", site("https://www.kotak.com/en/zq71.html"))
        self.assertIn("an address that you didn't say", self.asked())
        self.assertNotIn("from what I read", self.asked())

    def test_words_of_the_mail_are_called_that(self):
        self.after_a_mail()
        self.tell("open the kotak careers page", site("https://www.kotak.com/interview-slot"))
        self.assertIn("with words from what I read", self.asked())

    def test_the_rule(self):
        his, page, seen = ["open indigo website"], {"slot", "myindigo"}, {"indigox.com/pay"}
        for a in ("indigo.in", "https://www.indigo.in/", "http://indigo.co.in"):
            self.assertTrue(words.his_site(a, his, page, seen), a)
        for a in ("goindigo.in", "indigo.evil.com", "slot.goindigo.in", "goindigo.in/slot", "goindigo.in?x=1", "goindigo.in:81", "a:@goindigo.in",
                  "indigo-refund.com", "indigorefund.com", "indigo24.com", "myindigo.com", "indigox.com", "example.com"):
            self.assertFalse(words.his_site(a, his, page, seen), a)


class DontSave(Day):
    ASKED = 'Word "Cover letter.docx" is still open with unsaved work. Save it, or close it without saving?'
    LINE = "Close Cover letter.docx in Word without saving? If you press don't save, what isn't saved is lost"

    def told(self, text, asked=ASKED, line=LINE, **kw):
        said = Said(text)
        said.asked = asked
        for k, v in kw.items():
            setattr(said, k, v)
        return allow.told_to_lose(Done(False, "", ask=line, step=Step("B", line)), said)

    def test_his_clear_word(self):
        for t in ("don't save", "don't save it", "close it without saving", "no, don't save", "bina save kiye band karo"):
            self.assertTrue(self.told(t), t)

    def test_anything_else_is_asked(self):
        for t in ("no", "yes", "save it", "don't save, leave it open", "don't save it yet", "maybe don't save", "why not save it",
                  "don't save the excel one", "what if I don't save"):
            self.assertFalse(self.told(t), t)
        self.assertFalse(self.told("don't save", asked=""))                       # nobody asked him
        self.assertFalse(self.told("don't save", asked=self.ASKED.replace("Cover letter", "Other")))
        self.assertFalse(self.told("don't save", asked="Close \"Cover letter.docx\"?"))      # not that question
        self.assertFalse(self.told("don't save", alt="save it"))
        self.assertFalse(self.told("don't save", unsure=True))
        self.assertFalse(self.told("don't save", room=False))
        self.assertFalse(self.told("don't save", line="Send \"hi\" to Riya"))

    def test_the_question_reads_well(self):
        got = allow.shown_line(Done(False, "", ask=self.LINE, step=Step("B", self.LINE)))
        self.assertEqual(got, "Close Cover letter.docx in Word without saving? Then what isn't saved is lost; to keep it, say \"save it\"")

    def test_word_from_the_question_to_the_end(self):
        self.begin()
        self.tell("close word", [("close", {"ids": ["w2"]})])
        self.assertIn(self.ASKED, str(self.box.up))
        self.tell("don't save", lists(next=["click"]), [("click", {"id": "e92"})])
        self.assertEqual((self.asked(), self.there("cover letter")), ("", False))

    def test_the_core_uses_it(self):
        self.begin()
        conv, went = self.talk.conv, []
        waits = lambda: Done(False, "He has to allow it first.", ask=self.LINE, step=Step("B", self.LINE),
                             go=lambda cancel=None: went.append(1) or Done(True, "Closed."))
        self.hands.run = lambda name, args, said, cancel: waits()
        ui, stop = cb.NoUi(), SimpleNamespace(is_set=lambda: False, wait=lambda s=0: False)
        self.assertTrue(conv._run("click", {"id": "e90"}, Said("close word without saving"), ui, stop).ask)
        self.assertEqual(went, [])
        said = Said("don't save")
        said.asked = self.ASKED
        self.assertTrue(conv._run("click", {"id": "e90"}, said, ui, stop).ok)
        self.assertEqual(went, [1])


class NothingSaidAboutAfter(Day):
    """Claude left out `next`."""
    def test_an_order_goes_on_to_its_press(self):
        self.begin()
        self.tell("archive the bank wala mail", lists(match="HDFC"), [("click", {"id": "e10"})])
        self.assertEqual((self.asked(), self.fake.clicked), ("", ["e10"]))

    def test_which_orders(self):
        for t in ("open her chat", "open the second one", "ye cookies wala hatao", "archive the bank wala mail", "riya wala kholo"):
            self.assertTrue(meant.leads_to_a_press(Said(t)), t)
        for t in ("what does this page say", "read this page", "set a timer for ten minutes", "volume up", ""):
            self.assertFalse(meant.leads_to_a_press(Said(t)), t)

    def test_a_question_only_reads(self):
        self.begin()
        self.tell("switch to the rates tab", [("switch", {"id": "t2"})])
        self.tell("what does this page say", lists(), [("click", {"id": "e20"})], SLOT)
        self.assertEqual(self.fake.clicked, [])

    def test_only_a_press_and_only_after_the_list(self):
        self.begin()
        self.tell("switch to the rates tab", [("switch", {"id": "t2"})])
        self.tell("accept the cookies here", lists(), [("open", {"items": [{"kind": "address", "name": "bank-shares.example"}]})])
        self.assertFalse(self.there("bank-shares"))
        self.assertTrue(self.asked())
        self.tell("no")
        self.tell("open the second one", [("look", {"what": "page"})], [("click", {"id": "e21"})])
        self.assertEqual(self.fake.clicked, [])


def timer(**a):
    return ("timer", {"do": "set", **a})


OFF = ("timer", {"do": "cancel", "all": True})


class NumberOrders(Day):
    """Fifteen orders with a number as he says them. A timer, a reminder and the volume are done at once and seen in the
    box; a figure in a sheet is held against his words, sums and corrections understood."""

    def left(self):
        return [t["at"] or t["minutes"] for t in self.fake.timers_list]

    def started(self, minutes=25):
        self.begin()
        self.tell(f"{minutes} minute ka timer laga do", [timer(minutes=minutes)])
        self.assertEqual(self.left(), [minutes])

    def test_a_running_timer_is_changed(self):
        for says, new in (("add ten more minutes", 35), ("das minute aur jod de", 35), ("make it half", 12.5), ("double kar do isko", 50),
                          ("paanch minute kam kar", 20), ("no, thirty", 30), ("nahi nahi chalis minute", 40)):
            with self.subTest(says):
                self.setUp()
                self.started()
                self.tell(says, [OFF, timer(minutes=new)])
                self.assertEqual((self.left(), self.asked()), ([new], ""))

    def test_a_correction_in_the_same_breath(self):
        for says, at in (("remind me at five, no, six to call mummy", "18:00"),
                         ("yaad dilana paanch baje, nahi chhe baje, mummy ko call", "18:00")):
            with self.subTest(says):
                self.setUp()
                self.started(10)
                self.tell(says, [("timer", {"do": "remind", "at": at, "text": "call mummy"})])
                self.assertEqual((len(self.left()), self.asked()), (2, ""))
                self.assertIn("18:00", str(self.left()[1]))

    def test_the_volume_goes_at_once(self):
        self.begin()
        self.tell("volume forty, no, thirty", [("volume", {"level": 30})])
        self.assertEqual((self.fake.level, self.asked()), (30, ""))

    def test_figures_for_a_sheet(self):
        odd = lambda words, value, *before: control_number.odd("cells", {"cell": "B4", "value": value}, words, before)
        for says, right, wrong in (("add 500 to that", "1700", "5000"), ("500 aur jod do", "1700", "50"), ("B4 mein 200 kam kar de", "1000", "2000"),
                                   ("put 500, no, 600 in B4", "600", "500"), ("B4 mein tees hazaar nahi chalis hazaar likh", "40000", "30000"),
                                   ("write 600 in B4, not 500", "600", "500"), ("badha ke 700 kar do", "700", "900")):
            with self.subTest(says):
                self.assertEqual(odd(says, right), "")
                self.assertTrue(odd(says, wrong))
        self.assertEqual(odd("double it", "2400", "put 1200 in B4"), "")

    def test_no_and_a_number_takes_the_place_of_those_before(self):
        self.begin()
        self.fake.windows[0].exe, self.fake.windows[0].title = "excel.exe", "Budget.xlsx - Excel"
        put = lambda v: [("cells", {"cell": "B4", "value": v})]
        self.tell("put 1200 in B4", put("1200"))
        self.tell("add 500 to that", put("1700"))
        self.assertNotIn("you said", self.asked())
        self.tell("double it", put("2400"))
        self.assertNotIn("you said", self.asked())
        self.tell("no, make it 5000", put("500"))
        self.assertIn("you said 5000", self.asked())

    def test_only_this_orders_numbers_each_once(self):
        both = ["b4 mein tees hazaar likh", "B4 mein 30000 likh"]
        self.assertEqual(control_number.odd("cells", {"cell": "B4", "value": "3000"}, both), "30000")
        self.assertEqual(control_number._clock("09:00", ["remind me at 5 or 6", "remind me at five or six"]), "5 6 o'clock")

    def test_what_is_no_correction(self):
        same = lambda w: self.assertEqual(control_number.last_word(w), w)
        for w in ("flat no 6 in lane 5", "no, make it 7", "write 9 people said no", "house 5 flat no 6", "5 logon ne nahi bola aur 6 ne haan"):
            same(w)


class NeverWithoutATimer(Day):
    """The old timer is off and the new one waits, fails or never comes."""

    def run_out(self, says, *steps):
        self.begin()
        self.tell("25 minute ka timer", [timer(minutes=25)])
        self.tell(says, *steps)
        return [t["minutes"] for t in self.fake.timers_list]

    def fails(self):
        act = self.world._act

        def acts(what, *a):
            if what == "timer" and a[0] == "set" and a[1] == 35 * 60:
                raise RuntimeError("the clock is stuck")
            return act(what, *a)
        self.world._act = acts

    def test_the_new_one_fails(self):
        self.setUp()
        self.fails()
        self.assertEqual(self.run_out("add ten more minutes", [OFF, timer(minutes=35)], [("say", {"text": "It didn't work."})]), [25])

    def test_claude_asks_after_the_cancel(self):
        self.assertEqual(self.run_out("make it a bit longer", [OFF, ("ask", {"question": "How long?"})]), [25])
        self.tell("40", [OFF, timer(minutes=40)])
        self.assertEqual([t["minutes"] for t in self.fake.timers_list], [40])

    def test_claude_stops_answering(self):
        def down(req):
            raise ConnectionError("down")
        self.assertIn(25, self.run_out("add ten more minutes", [OFF, ("look_again", {})], down))

    def test_it_waits_for_his_yes(self):
        self.after_a_mail()
        self.tell("25 minute ka timer", [timer(minutes=25)])
        self.tell("no, remind me then to eat", [OFF, ("timer", {"do": "remind", "minutes": 25, "text": "eat the interview lunch"})])
        self.assertEqual([t["text"] for t in self.fake.timers_list], [""])
        self.assertTrue(self.asked())
        self.tell("yes")
        self.assertEqual([t["text"] for t in self.fake.timers_list], ["eat the interview lunch"])

    def test_a_no_leaves_the_old_one(self):
        self.after_a_mail()
        self.tell("25 minute ka timer", [timer(minutes=25)])
        self.tell("no, remind me then to eat", [OFF, ("timer", {"do": "remind", "minutes": 25, "text": "eat the interview lunch"})])
        self.tell("no")
        self.assertEqual([t["minutes"] for t in self.fake.timers_list], [25])

    def test_one_undo_brings_the_old_one_back(self):
        self.assertEqual(self.run_out("add ten more minutes", [OFF, timer(minutes=35)]), [35])
        self.tell("undo that", [("undo", {})])
        self.assertEqual([t["minutes"] for t in self.fake.timers_list], [25])

    def test_what_he_wanted_off_stays_off(self):
        self.assertEqual(self.run_out("cancel the timer", [OFF]), [])
        self.setUp()
        self.assertEqual(self.run_out("cancel the timer and open the moon file", [OFF, ("open", {"items": [{"kind": "file", "name": "moon.xyz"}]})]), [])


del Day, TalkBase

if __name__ == "__main__":
    unittest.main()
