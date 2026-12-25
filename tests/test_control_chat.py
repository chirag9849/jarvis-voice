"""Control mode opens a WhatsApp chat by its name in one step (jarvis/control_chat.py), on a made-up WhatsApp: a list,
the search box over it, its results, the header and the message box. The real Hands press and type."""
import logging
import threading
import types
import unittest
from unittest import mock

from tests.test_control_hands import E, OTHER, PAGE, Ctl, FakeDesk, FakeSee

from jarvis import agent, control_chat as cc, control_hands as ch, control_see, control_talk as ct, control_tier, eyes, tools
from jarvis.control_parts import Own, Said

ROW, CELL, TEXT = "ListItemControl", "DataItemControl", "TextControl"
AFR = "Class AI applications for accounting and FR"
CHATS = [("Mom", "18:02", "Ok beta"), ("Rohan Sharma", "17:40", "See you"), (AFR, "17:31", "Prof: slides are up"),
         ("Priyal Shah", "Yesterday", "Mom said hi"), ("Badminton Sunday", "Monday", "AFR people are coming too")]
WEB = "https://web.whatsapp.com/"


class WhatsApp(FakeDesk):
    """shown: how many chats the list shows; the search box finds the others."""

    def __init__(self, chats=CHATS, shown=4, web=True):
        super().__init__()
        self.chats, self.shown, self.open, self.asleep, self.named = list(chats), shown, "", False, True
        self.header, self.nested, self.finds_after, self.under = True, True, 120, ()
        self.click_opens, self.press_opens = True, True
        self.win[PAGE] = ["brave.exe", "(3) WhatsApp - Brave", WEB, (0, 0, 1200, 900)] if web else \
            ["whatsapp.root.exe", "WhatsApp", "", (0, 0, 1200, 900)]
        self.search = Ctl(E, "Search or start a new chat", rect=(20, 80, 380, 120), kind="search box")
        self.box = Ctl(E, "Type a message", rect=(420, 840, 1100, 880), lines=True)
        self.query, self.rows_now, self.at_top = "", [], {}
        self.fill_list()

    # --- the page
    def goes(self, name, how):
        def then(desk, c):
            if how():
                self.open = name
                self.paint()
        return then

    def a_row(self, name, time_, last, y):
        out = [Ctl(ROW, f"{name} {time_} {last}", ["press"], rect=(20, y, 380, y + 70),
                   then=self.goes(name, lambda: self.press_opens))]
        if self.nested:
            out.append(Ctl(CELL, f"{name} {time_} {last}", rect=(22, y + 2, 378, y + 68)))
        return [*out, *(Ctl(TEXT, t, rect=(90, y, 300, y + 20)) for t in (name, time_, last))]

    def fill_list(self):
        q = self.query.lower().split()
        found = [c for c in self.chats if all(any(w.startswith(x) for w in c[0].lower().split()) for x in q)] if q else \
            self.chats[:self.shown]
        self.rows_now, y = [], 140
        for c in found:
            self.rows_now += self.a_row(*c, y)
            y += 72
        if q and self.under:
            self.rows_now.append(Ctl(TEXT, "Messages", rect=(20, y, 380, y + 20)))
            for c in self.under:
                y += 72
                self.rows_now += self.a_row(*c, y)

    def tick(self):
        super().tick()
        now = self.search.facts["value"]
        if now != self.query:
            self.query = now
            self.after(self.finds_after, self.fill_list)

    def right(self):
        if not self.open:
            return []
        self.box.name = f"Type a message to {self.open}" if self.named else "Type a message"
        head = [Ctl(TEXT, self.open, rect=(480, 20, 800, 44))] if self.header else []
        # A message of the open chat is a row for a browser too.
        return [*head, Ctl(ROW, "Rohan Sharma 17:00 hello", ["press"], rect=(420, 300, 1100, 360),
                           then=lambda d, c: d.log.append(("BUBBLE",))), self.box]

    def controls(self, hwnd, *roles):
        self.tick()
        if hwnd != PAGE or self.asleep:
            return []
        return [(c, c.name, c.role) for c in [self.search, *self.rows_now, *self.right()] if c.role in roles]

    def do(self, c, what):
        if what != "press" or self.press_opens:
            return super().do(c, what)
        self.log.append((what, c.name))

    def click(self, x, y, n, stop=None):
        self.at = (x, y)
        self.log.append(("click", x, y, n))
        for c in self.rows_now:
            l, t, r, b = c.facts["rect"]
            if c.role == ROW and l <= x < r and t <= y < b and self.click_opens:
                self.open = next(n for n, t, _ in [*self.chats, *self.under] if c.name.startswith(f"{n} {t}"))
                self.paint()


class Chat(unittest.TestCase):
    def setUp(self):
        self.d = WhatsApp()
        self.shows = []

    def hands(self):
        return ch.Hands(None, None, FakeSee(self.d), desk=self.d, known=lambda: [])

    def go(self, name, heard=(), number=None, cancel=None, show=None):
        self.h = self.hands()
        self.got = cc.Chats(self.h).open(name, show or (lambda: self.shows.append(1)), heard=heard, number=number,
                                         cancel=cancel)
        self.assertEqual(self.d.box.facts["value"], "", "the message box was typed in")
        self.assertNotIn(("BUBBLE",), self.d.log)
        self.assertFalse([x for x in self.d.log if x[0] == "press" and "send" in x[1].lower()])
        return self.got

    def typed(self):
        return [x[1] for x in self.d.log if x[0] == "keys" and x[1]] + [x[2] for x in self.d.log if x[0] == "value"]

    def opened(self, title):
        self.assertEqual(self.d.open, title, self.got)
        self.assertNotIsInstance(self.got, (tools.Failed, tools.Question))
        self.assertIn(title, self.got)
        self.assertEqual(self.d.search.facts["value"], "")

    # ---- the order of the ways

    def test_a_chat_that_is_open_already(self):
        self.d.open = AFR
        self.go("AFR")
        self.opened(AFR)
        self.assertIn("already", self.got)
        self.assertFalse([x for x in self.d.log if x[0] in ("press", "click", "keys", "key", "value")])

    def test_a_row_that_shows_is_pressed_without_a_search(self):
        for name, title in (("Mom", "Mom"), ("the Rohan Sharma chat", "Rohan Sharma"), ("AFR", AFR), ("A F R", AFR)):
            with self.subTest(name):
                self.d = WhatsApp()
                self.go(name)
                self.opened(title)
                self.assertEqual(self.typed(), [])
                self.assertEqual(len([x for x in self.d.log if x[0] == "press"]), 1)

    def test_the_name_as_it_was_heard(self):
        self.go("Chat, AI application for accounting and FR")
        self.opened(AFR)

    def test_a_chat_further_down_is_searched_and_the_search_goes_again(self):
        self.go("Badminton")
        self.opened("Badminton Sunday")
        self.assertEqual(self.typed(), ["Badminton"])

    def test_the_app_too(self):
        self.d = WhatsApp(web=False)
        self.d.nested = False
        self.go("Badminton Sunday")
        self.opened("Badminton Sunday")
        self.d = WhatsApp(web=False)
        self.go("Mom")
        self.opened("Mom")

    def test_whatsapp_is_opened_first_and_waited_for(self):
        self.d.front = OTHER

        def show():
            self.shows.append(1)
            self.d.front, self.d.asleep = PAGE, True
            self.d.after(700, lambda: setattr(self.d, "asleep", False))
        self.go("Mom", show=show)
        self.assertEqual(self.shows, [1])
        self.opened("Mom")

    def test_a_list_that_never_comes(self):
        self.d.asleep = True
        with mock.patch.object(cc, "READY_S", 0.4):
            self.assertIsInstance(self.go("Mom"), tools.Failed)
        self.assertEqual(self.d.open, "")

    def test_the_header_says_it_when_the_message_box_names_nobody(self):
        self.d.named = False
        self.go("Mom")
        self.opened("Mom")

    def test_nothing_says_which_chat_is_open(self):
        self.d.named = self.d.header = False
        with mock.patch.object(cc, "OPENS_S", 0.3):
            self.go("Mom")
        self.assertIsInstance(self.got, tools.Failed)
        self.assertIn("can't see", self.got)

    def test_a_row_without_its_own_action_is_clicked(self):
        self.d.press_opens = False
        with mock.patch.object(cc, "OPENS_S", 0.3):
            self.go("Mom")
        self.opened("Mom")
        self.assertTrue([x for x in self.d.log if x[0] == "click"])

    def test_enter_only_when_nothing_else_opens_it_and_only_in_the_search_box(self):
        self.d.press_opens = self.d.click_opens = False
        with mock.patch.object(cc, "OPENS_S", 0.3):
            self.go("Mom")
            self.assertIsInstance(self.got, tools.Failed)
            self.assertNotIn(("key", "enter"), self.d.log)           # the cursor isn't in the search box
            self.d = WhatsApp()
            self.d.press_opens = self.d.click_opens = False
            self.d.search.then = lambda d, c: setattr(d, "open", "Badminton Sunday")
            self.go("Badminton")
        self.assertEqual(self.d.log.count(("key", "enter")), 1)
        self.opened("Badminton Sunday")

    # ---- never a guess between people

    def test_two_that_fit_are_given_back(self):
        self.d = WhatsApp([*CHATS, ("Rohan Verma", "Monday", "ok")])
        got = self.go("Rohan")
        self.assertIsInstance(got, tools.Question)
        for n in ("Which one", "Rohan Sharma", "Rohan Verma"):
            self.assertIn(n, got.text)
        self.assertNotIn("Mom", got.text)
        self.assertEqual((self.d.open, self.d.search.facts["value"]), ("", ""))

    def test_a_first_name_with_one_chat(self):
        self.go("Rohan")
        self.opened("Rohan Sharma")

    def test_a_surname_with_one_chat_and_with_two(self):
        for said in ("Sharma", "Sharma ji"):
            self.d = WhatsApp()
            self.go(said)
            self.opened("Rohan Sharma")
            self.assertNotIn("ji", " ".join(self.typed()).lower().split())       # WhatsApp's search finds nothing with it
        for said in ("Sharma", "Sharma ji", "Sharma sir"):
            self.d = WhatsApp([*CHATS, ("Neha Sharma", "Monday", "ok")])
            got = self.go(said)
            self.assertIsInstance(got, tools.Question, said)
            self.assertIn("Which one", got.text)
            self.assertEqual(self.d.open, "")

    def test_a_name_that_only_sounds_like_it_is_asked_about(self):
        got = self.go("Priya")
        self.assertIsInstance(got, tools.Question)
        self.assertIn("Priyal Shah", got.text)
        self.assertEqual(self.d.open, "")

    def test_the_whole_name_wins_over_a_longer_one(self):
        self.d = WhatsApp([("Mom office", "18:10", "x"), *CHATS])
        self.go("Mom")
        self.opened("Mom")

    def test_two_chats_of_one_name(self):
        self.d = WhatsApp([("Riya", "18:10", "x"), ("Riya", "18:00", "y")])
        self.assertIsInstance(self.go("Riya"), tools.Failed)
        self.assertEqual(self.d.open, "")

    def test_no_such_chat_and_a_preview_is_no_name(self):
        for name in ("Ankit", "beta", "slides"):
            with self.subTest(name):
                self.d = WhatsApp()
                got = self.go(name)
                self.assertIsInstance(got, tools.Failed)
                self.assertIn("no chat", got)
                for n, _, _ in CHATS:
                    self.assertNotIn(n, got)
                self.assertEqual((self.d.open, self.d.search.facts["value"]), ("", ""))

    def test_messages_that_have_the_word_are_not_chats_twice(self):
        self.d.under = [("Badminton Sunday", "17:00", "badminton?"), ("Mom", "16:00", "badminton")]
        self.go("Badminton")
        self.opened("Badminton Sunday")

    def test_the_second_hearing(self):
        self.go("Bad mint", heard=("open the bad mint chat", "open Badminton chat"))
        self.opened("Badminton Sunday")

    def test_a_name_like_it_is_still_asked_about_when_the_other_hearing_finds_nothing(self):
        got = self.go("Priya", heard=("open Priya chat", "open Freya chat"))
        self.assertIsInstance(got, tools.Question)
        self.assertIn("Priyal Shah", got.text)
        self.assertEqual(self.d.search.facts["value"], "")

    # ---- a saved number

    def test_a_saved_number_is_surer_than_a_name_like_it(self):
        calls = []
        self.go("Rohan", number=lambda: calls.append(1))
        self.assertEqual((calls, self.d.open), ([1], ""))
        self.go("Mom", number=lambda: calls.append(1))
        self.assertEqual(calls, [1])
        self.opened("Mom")

    # ---- he and "terminate" come first

    def test_stopped_in_the_middle(self):
        for at in ("before", "searching", "ready"):
            with self.subTest(at):
                self.d, stop = WhatsApp(), threading.Event()
                if at == "before":
                    stop.set()
                elif at == "ready":
                    self.d.asleep = True
                    self.d.after(300, stop.set)
                else:
                    self.d.finds_after = 5000
                    self.d.after(1500, stop.set)
                got = self.go("Badminton", cancel=stop)
                self.assertNotIsInstance(got, tools.Question)
                self.assertEqual(self.d.open, "")
                self.assertFalse([x for x in self.d.log if x[0] in ("press", "click")])
                if at == "searching":
                    self.assertIn("still stands in WhatsApp's search box", got)

    def test_his_own_mouse_wins(self):
        self.d.busy_until = 1e12
        got = self.go("Mom")
        self.assertIsInstance(got, tools.Failed)
        self.assertIn("mouse or keyboard", got)
        self.assertEqual(self.d.open, "")

    def test_another_window_comes_up(self):
        self.d.after(1200, lambda: setattr(self.d, "front", OTHER))
        self.d.finds_after = 5000
        got = self.go("Badminton")
        self.assertIsInstance(got, tools.Failed)
        self.assertEqual(self.d.open, "")

    # ---- what stays as it was

    def test_what_he_typed_last_is_still_that(self):
        h = self.hands()
        h.wrote = mark = ch.Wrote(ch.El("e1", self.d.box, PAGE, "Notes", E), "", "hello", "", "hello")
        cc.Chats(h).open("Badminton", lambda: None)
        self.assertIs(h.wrote, mark)

    def test_no_name_in_the_log(self):
        with self.assertLogs("jarvis", logging.DEBUG) as logs:
            self.go("Badminton")
            self.go("Ankit")
        for n in ("Badminton", "Rohan", "Mom", "Priyal", "Ankit"):
            self.assertNotIn(n, " ".join(logs.output))

    def test_remove_the_search_is_one_fill(self):
        for web in (True, False):
            self.d = WhatsApp(web=web)
            self.d.search.facts["value"] = "accounting"
            h = ch.Hands(None, None, FakeSee(self.d, e1=self.d.search, e2=self.d.box), desk=self.d, known=lambda: [])
            r = h.run("fill", {"fields": [{"id": "e1", "value": ""}]}, Said("remove the search"))
            self.assertTrue(r.ok, r)
            self.assertEqual(self.d.search.facts["value"], "")
            self.d.open = "Mom"
            self.d.right()
            self.d.box.facts["value"] = "half a message"
            r = h.run("fill", {"fields": [{"id": "e2", "value": ""}]}, Said("remove the search"))
            self.assertFalse(r.ok, r)
            self.assertEqual(self.d.box.facts["value"], "half a message")

    def test_an_empty_search_with_keys(self):
        self.d.search.facts.update(value="accounting", lines=True)       # a web editor takes no set value
        h = ch.Hands(None, None, FakeSee(self.d, e1=self.d.search), desk=self.d, known=lambda: [])
        r = h.run("type_text", {"id": "e1", "text": "", "mode": "replace"}, Said("clear the search"))
        self.assertTrue(r.ok, r)
        self.assertEqual(self.d.search.facts["value"], "")


class PressTheRow(unittest.TestCase):
    """The row of a chat, pressed by its id (25 Dec 2026): one that fits opens without a question, also by its surname; two that
    fit are asked about, which the time in the row had hidden."""
    TWO = [*CHATS, ("Neha Sharma", "Monday", "ok")]

    def press(self, said, title, chats=CHATS, bare=False, few=True, timed=True):
        self.d = d = WhatsApp(chats, shown=9)
        for c in d.rows_now:
            if bare and c.role != TEXT:
                c.name = next(x[0] for x in chats if c.name.startswith(x[0]))
        if not timed:
            d.rows_now = [c for c in d.rows_now if c.role != TEXT]
        row = next(c for c in d.rows_now if c.role == ROW and c.name.startswith(title))
        control_tier.set_from({"asks": "few" if few else "careful"})
        self.addCleanup(control_tier.set_from, {})
        h = ch.Hands(None, None, FakeSee(d, e1=row), desk=d, known=lambda: [])
        return h.run("click", {"id": "e1"}, said if isinstance(said, Said) else Said(said), None)

    def test_the_only_one_that_fits_opens(self):
        for few in (True, False):
            for said in ("open Sharma", "Sharma ji ka chat kholo", "message Sharma that I am late", "open Rohan", "tell Rohan I am late"):
                for bare in (True, False):
                    r = self.press(said, "Rohan Sharma", bare=bare, few=few)
                    self.assertEqual((r.ok, self.d.open), (True, "Rohan Sharma"), (said, bare, few, r.ask or r.text))

    def test_two_that_fit_are_asked_about(self):
        for said in ("open Sharma", "Sharma ji ka chat kholo", "message Sharma that I am late", "ask Sharma if he is coming"):
            for bare in (True, False):
                r = self.press(said, "Rohan Sharma", self.TWO, bare)
                self.assertEqual((r.need, r.ask, self.d.open), ("choice", 'Which one: "Rohan Sharma" or "Neha Sharma"?', ""), (said, bare))
        for said in ("open Rohan Sharma", "message Rohan Sharma hi", Said("the first", asked='Which one: "Rohan Sharma" or "Neha Sharma"?', request="open Sharma")):
            self.assertTrue(self.press(said, "Rohan Sharma", self.TWO).ok, said)
        self.assertTrue(self.press("open Mom", "Mom", [*CHATS, ("Mom office", "18:10", "x")]).ok)       # the whole name

    def test_a_title_or_another_name_is_not_this_one(self):
        some = [("Karan Singh", "18:02", "ok"), ("Dr Mehta", "17:00", "ok")]
        for said, title in (("open Sahib Singh", "Karan Singh"), ("message Dr Rao I am late", "Dr Mehta"), ("open doctor saab", "Dr Mehta")):
            r = self.press(said, title, some, bare=True, few=False)
            self.assertEqual((r.ok, self.d.open), (False, ""), said)

    def test_what_he_did_not_name_and_what_may_be_no_chat(self):
        self.assertEqual(self.press("open Neha", "Rohan Sharma", bare=True, few=False).step.kind, "B")
        self.assertEqual(self.press("open Sharma", "Rohan Sharma", bare=True, timed=False, few=False).step.kind, "B")   # no time beside it: it may be a command
        self.assertEqual(self.d.open, "")


class SendToWhom(unittest.TestCase):
    """Before a message goes out: is the open chat the one of the person he named (25 Dec 2026)? "Tell Priya I'm late" went to Karan."""

    def send(self, said, open_="Karan Mehta", text="I'm late", few=True, named=True, header=True, press=False):
        control_tier.set_from({"asks": "few" if few else "careful"})
        self.addCleanup(control_tier.set_from, {})
        self.d = d = WhatsApp([("Karan Mehta", "18:02", "hi"), ("Priya", "17:00", "yo"), ("Mummy", "16:00", "ok")])
        d.open, d.named, d.header = open_, named, header
        d.right()
        self.h = ch.Hands(None, None, FakeSee(d, e5=d.box), desk=d, known=lambda: [])
        said = said if isinstance(said, Said) else Said(said)
        if not press:
            return self.h.run("type_text", {"id": "e5", "text": text, "enter": True}, said, None)
        self.h.run("type_text", {"id": "e5", "text": text}, said, None)
        return self.h.run("press_keys", {"keys": "enter"}, said, None)

    def entered(self):
        return [x for x in self.d.log if x == ("key", "enter")]

    def test_another_person_is_asked_about_first(self):
        for said in ("tell Priya I'm late", "go to the whatsapp tab and tell Priya I'm late", "Priya ko bolo I'm late", "message mom I'm late",
                     "send a message to Priya that I'm late", "open Priya's chat and write I'm late", "tell priya i'm late",
                     "Text Priya, I'm late.", "send this to Priya", "Send Priya I'm late", "open Priya and write I'm late", "tell Rohan Mehta I'm late"):
            for press in (False, True):
                r = self.send(said, press=press)
                self.assertFalse(r.ok, (said, press))
                self.assertIn("This is Karan Mehta's chat", r.ask, said)
                self.assertFalse(control_tier.passes(r.step), said)
                self.assertEqual(self.entered(), [], said)
        self.assertTrue(r.go() is not None and self.entered())              # his yes sends it, once

    def test_no_name_to_be_read_is_asked_about_too(self):
        r = self.send("tell Priya I'm late", named=False)
        self.assertIn("This is Karan Mehta's chat", r.ask)                  # the name stands over the chat
        # Nowhere to be read: only where sending is asked about anyway, or a page that never says it would always ask.
        r = self.send("tell Priya I'm late", named=False, header=False, few=False)
        self.assertIn("I can't read whose chat this is", r.ask)
        self.assertEqual(self.entered(), [])

    def test_no_needless_question(self):
        for said, open_ in (("tell Karan I'm late", "Karan Mehta"), ("tell Mehta ji I'm late", "Karan Mehta"), ("tell Karen I'm late", "Karan Mehta"),
                            ("tell Kan Mehta I'm late", "Karan Mehta"), ("Send I'm late to Karan on WhatsApp.", "Karan Mehta"), ("send it to myself", "Karan Mehta"),
                            ("wahi message dobara bhej de", "Karan Mehta"), ("aur message mein likho I'm late", "Karan Mehta"), ("seed packets wale ko bolna I'm late", "Karan Mehta"),
                            ("stop count wali chat mein likho I'm late", "Karan Mehta"),
                            ("mummy ko bolo I'm late", "Mummy"), ("tell mom I'm late", "Mummy"), ("message my brother I'm late", "Karan Mehta"),
                            ("type I'm late and send", "Karan Mehta"), ("tell him I'm late", "Karan Mehta"), ("tell this one I'm late", "Karan Mehta"),
                            ("send I'm late", "Karan Mehta"), ("tell Priya and Karan I'm late", "Karan Mehta"), ("press enter", "Karan Mehta"),
                            (Said("tell Karin I'm late", alt="tell Karan I'm late"), "Karan Mehta"), (Said("the first one", request="tell Karan I'm late"), "Karan Mehta")):
            r = self.send(said, open_)
            self.assertEqual(r.ask, "", said)
            self.assertTrue(self.entered(), said)
        r = self.send("type I am going to Goa and send", text="I am going to Goa")
        self.assertEqual(r.ask, "")

    def test_a_name_that_only_sounds_like_it(self):
        rows = ("Priyal 18:02 Priya is here", "Priya 17:00 yo", "Karan Mehta Yesterday thanks")
        for said, whose, asks in (("tell Priya hi", "Priyal", True), ("tell Priyal hi", "Priyal", False), ("tell Priya Shah hi", "Priya Sharma", True),
                                  ("tell Amit Kumar hi", "Amit Kapoor", True), ("tell Rohan Verma hi", "Rohan Varma", False), ("tell Ada Mehta hi", "Asha Mehta", False),
                                  ("tell Karen hi", "Karan", False), ("tell Riya Office hi", "Riya", True), ("tell Priya hi", "Priya Sharma", False)):
            self.assertEqual(bool(cc.not_theirs(said, "hi", [whose], rows)), asks, (said, whose))
        self.assertEqual(cc.not_theirs("tell Priya hi", "hi", ["Priyal"], rows[:1]), "")

    def test_words_that_are_no_name(self):
        rows = ("Karan Mehta 18:02 thanks", "Priya 17:00 good morning")
        for said, text in (("message thanks", "thanks"), ("text good morning", "Good morning!"), ("ask can we meet", "Can we meet?"), ("message daalo ki late hoon", "Late hoon"),
                           ("tell my landlord I will pay", "I will pay."), ("tell Karan Happy birthday", "Happy birthday!"), ("tell Karan Yes I will come", "Yes, I will come.")):
            self.assertEqual(cc.not_theirs(said, text, ["Karan Mehta"], rows), "", said)
        self.assertEqual(cc.not_theirs("tell priya hi", "hi", ["Karan Mehta"], rows), "priya")

    def test_a_site_is_nobody(self):
        for t in ("Instagram \u2022 Messages", "Inbox \u2022 Chats", "(2) Messaging", "LinkedIn", "Google Messages for web", "Facebook"):
            self.assertTrue(ch._NO_CHAT.fullmatch(t), t)
        for t in ("Priya", "Priya (DM)", "Home Group Mumbai", "@Priya"):
            self.assertFalse(ch._NO_CHAT.fullmatch(t), t)

    def test_the_question_that_was_there_stays(self):
        for said in ("tell Karan I'm late", "type I'm late and send"):
            self.assertIn("Send \"I'm late\" to Karan Mehta", self.send(said, few=False).ask)
        r = self.send(Said("tell Priya I'm late", allowed=True), few=False)
        self.assertIn("This is Karan Mehta's chat", r.ask)
        self.assertFalse(r.step.targets)                                    # no "allowed" in the order counts for it


class Names(unittest.TestCase):
    def test_how_well_a_name_fits(self):
        for said, title, least, most in (
                ("Mom", "Mom", 6, 6), ("mom", "MOM", 6, 6), ("AFR", "Accounting and FR", 3, 3), ("a f r", "Accounting & FR", 3, 3),
                ("accounting and FR", "AFR", 3, 3), ("AFR", AFR, 2, 3), ("Rohan", "Rohan Sharma", 4, 4),
                ("sharma", "Rohan Sharma", 4, 4), ("Rohan Verma", "Rohan Sharma", 0, 0), ("Priya", "Priyal", 1, 1),
                ("Rohan Sharma", "Rohan Sharmila", 1, 1), ("Badminton group", "Badminton Sunday", 4, 4),
                ("acc FR", "Accounting and FR", 2, 2), ("Mom", "Rohan", 0, 0), ("AFR", "Africa trip", 0, 1),
                ("applications for accounting", AFR, 4, 4), ("", "Mom", 0, 0), ("Mom", "", 0, 0)):
            with self.subTest(f"{said} / {title}"):
                n, _ = cc.rank(said, title)
                self.assertTrue(least <= n <= most, n)

    def test_a_surname_as_he_says_it_to_him(self):
        """25 Dec 2026: "Sharma ji" found no chat, though one Sharma was there."""
        all_ = ("Rohan Sharma", "Dr. Meera Pillai", "Kabir Mehta", "Asha")
        for said, title in (("Sharma", "Rohan Sharma"), ("Sharma ji", "Rohan Sharma"), ("sharma ji ka chat", "Rohan Sharma"), ("Doctor Pillai", "Dr. Meera Pillai"),
                            ("Asha ji", "Asha")):
            n, _, fit = cc.best(cc._called(said), all_)
            self.assertEqual((n >= cc.PART, fit), (True, [title]), said)
        for said, title in (("Mehta sir", "Kabir Mehta"), ("Mr Mehta", "Kabir Mehta"), ("Pillai ma'am", "Dr. Meera Pillai")):
            self.assertEqual(cc.best(cc._called(said), all_), (cc.WEAK, False, [title]), said)       # it may be somebody else: he is asked
        two = ("Rohan Sharma", "Neha Sharma")
        for said in ("Sharma", "Sharma ji", "Mr Sharma"):
            self.assertEqual(sorted(cc.best(said, two)[2]), sorted(two), said)                        # two fit: which one
        self.assertEqual(cc.best("Sharma ji", (*two, "Sharma ji"))[2], ["Sharma ji"])
        for said, title in (("Sahib Singh", "Karan Singh"), ("Doctor saab", "Dr Mehta"), ("saab", "Dr Mehta"), ("Dr Rao", "Dr Mehta")):
            self.assertEqual(cc.best(cc._called(said), [title])[0], 0, said)         # somebody else, or nobody in particular
        self.assertEqual(cc.best("Doctor", ["Dr Mehta"])[0], cc.WEAK)
        self.assertEqual(cc.best("Sahib Singh", ("Karan Singh", "Sahib Singh"))[2], ["Sahib Singh"])
        self.assertEqual([cc._no_ji(x) for x in ("Sahib Singh", "Sharma ji", "ji")], ["Sahib Singh", "Sharma", "ji"])
        for said in ("Verma ji", "ji", "sir", "Sharma uncle", "Rohan bhai"):
            self.assertEqual(cc.best(said, two)[0], 0, said)

    def test_the_title_of_a_row(self):
        for name, texts, title in (
                ("Mom 18:02 Ok beta", ["Mom", "18:02", "Ok beta"], "Mom"),
                ("Badminton Sunday Monday ok", ["Bad", "minton Sunday", "Monday", "ok"], "Badminton Sunday"),
                ("Mom", ["Mom"], "Mom"), ("Riya Yesterday see 10:30", ["Riya", "Yesterday", "see 10:30"], "Riya")):
            self.assertEqual(cc.title_of(name, texts), title)


class InControlMode(unittest.TestCase):
    """The tool as Claude calls it, with the picture rule of control mode."""

    def setUp(self):
        self.d = WhatsApp()
        hands = ch.Hands(None, None, FakeSee(self.d), desk=self.d, known=lambda: [])
        t = self.t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {"browser": "x", "country_code": "91"}, "whatsapp": {"web": True}}
        t.memory = mock.Mock()
        t.memory.contact.return_value = None
        t.cancel = threading.Event()
        t._browse_how = mock.Mock(return_value="switched")
        t._screen_ready = lambda: True
        t._run_screen = mock.Mock(return_value="agent")
        self.app = types.SimpleNamespace(
            tools=t, _plan_for=t.plan, _run_plan=lambda plan, words, hide=True: plan.run(),
            _take_agent_report=lambda entry: None, _screen_failed=lambda entry: False, _control_gives=lambda *a: False)
        self.old = ct.Old(self.app, hands=hands)

    @staticmethod
    def rule(hwnd=0, exe=None, title="", url=""):
        return control_see.no_picture(exe or "", title, url)

    def test_why_the_screen_agent_did_nothing(self):
        """The cause (23 Dec 2026): the picture of the first step is refused, so there is no first step, no Claude call
        and no money, only "not done"."""
        d = agent_desk()
        client = mock.Mock()
        with eyes.guarded(self.rule):
            task = agent.ScreenTask("In WhatsApp, open the chat with Mom", None, lambda *a: None, None, client=client,
                                    cfg={"settle_s": 0}, desktop=d, sleep=lambda s: None)
            res = task.run()
        self.assertFalse(res.as_tuple()[0])
        self.assertEqual((task.step, d.captures, client.mock_calls), (0, [], []))

    def test_one_step_without_a_picture_or_claude(self):
        with eyes.guarded(self.rule), mock.patch.object(eyes, "picture_no", side_effect=AssertionError("a picture")), \
                mock.patch.object(agent, "ScreenTask", side_effect=AssertionError("the agent")):
            done = self.old.run("whatsapp_open", {"contact": "AFR"}, Said("Open the AFR chat"), None)
        self.assertTrue(done.ok, done)
        self.assertEqual(self.d.open, AFR)
        self.assertNotIsInstance(done.text, Own)     # the chat's name was read on the page
        self.t._run_screen.assert_not_called()
        self.t._browse_how.assert_not_called()

    def test_which_one(self):
        self.d.chats.append(("Rohan Verma", "Monday", "ok"))
        with eyes.guarded(self.rule):
            done = self.old.run("whatsapp_open", {"contact": "Rohan"}, Said("open Rohan's chat"), None)
        self.assertEqual((done.ok, done.need), (False, "choice"))
        self.assertIn("Rohan Verma", done.ask)

    def test_stop(self):
        stop = threading.Event()
        stop.set()
        with eyes.guarded(self.rule):
            self.assertFalse(self.old.run("whatsapp_open", {"contact": "Mom"}, Said("open Mom"), stop).ok)
        self.assertEqual(self.d.open, "")

    def test_a_message_is_not_typed_or_sent(self):
        with eyes.guarded(self.rule):
            self.old.run("whatsapp_open", {"contact": "Mom"}, Said("open Mom"), None)
            got = self.t._send_message("tell Rohan hi", "whatsapp", "hi", "Rohan Sharma", {"kind": "send"})
            note = self.old.run("whatsapp_open", {"contact": "Mom", "voice_note": True}, Said("play it"), None)
        self.assertIsInstance(got, tools.Failed)
        self.assertEqual(self.d.open, "Mom")
        self.assertIn("Rohan Sharma", got)
        self.assertIn("isn't played", note.text)
        self.assertEqual(self.d.box.facts["value"], "")
        self.t._run_screen.assert_not_called()

    def test_outside_control_mode_nothing_changed(self):
        self.t.chat_by_name = mock.Mock(side_effect=AssertionError("control mode's way"))
        with mock.patch.object(self.t.cancel, "wait", return_value=False):
            self.assertEqual(self.t.plan("whatsapp_open", {"contact": "Ankit"}).run(), "agent")

    def test_claude_is_told_once(self):
        said = {s["name"]: s["description"] for s in self.old.specs()}["whatsapp_open"]
        plain = {s["name"]: s["description"] for s in ct.Old(self.app).specs()}["whatsapp_open"]
        self.assertTrue(said.startswith(plain) and "call this once" in said)
        self.assertNotIn("call this once", plain)


def agent_desk():
    from tests.test_agent import FakeDesktop
    return FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")


if __name__ == "__main__":
    unittest.main()
