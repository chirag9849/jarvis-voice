"""An order goes on until Claude says that it is done (jarvis/control_whole.py, control_brain._turn), a short one ends with its
deed. And what belongs to it: "this chat" is the one he had in front, a stop with a new order in it, a promise that nothing
keeps, numbers that were read, what a chat says now, "the other one" of three. Each rule with its opposite."""
import threading
import unittest
import unittest.mock

import tests  # noqa: F401 (off Windows: the stand-ins for its modules)
from jarvis import control_brain as cb
from jarvis import control_hands, control_meant, control_number, control_whole as w
from jarvis.control_parts import Done, Said
from jarvis.control_wish import Order, Step
from tests.test_control_few_scenes import Steps, check
from tests.test_control_hands import PAGE, Base
from tests.test_control_tier import few

ALL = [("all_there", {})]
LOOK = ("look", {"what": "page"})
BOX = [{"id": "e10", "label": "Write your prompt", "role": "edit"}, {"id": "e11", "label": "Send message", "role": "button"}]
WORLD = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Kiln - Claude - Brave", "front": True}],
         "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "claude", "title": "Kiln - Claude", "showing": True},
                  {"id": "t2", "win": "w1", "pos": 2, "site": "claude", "title": "Glaze colours - Claude"}],
         "pages": {"t1": "Kiln\nClaude: Which glaze shall I note?", "t2": "Glaze colours\nClaude: Celadon came out best, 4 of 6 pots."},
         "elements": {"t1": BOX, "t2": [{**e, "id": e["id"].replace("1", "2", 1)} for e in BOX]},
         "replies": {"t1": ["Claude: Noted. Shall I order 12 kilos?"], "t2": ["Claude: Fine."]}}
OPEN3 = {"windows": [{"id": "w1", "exe": "mspaint.exe", "title": "map - Paint", "front": True},
                     {"id": "w2", "exe": "notepad.exe", "title": "towns - Notepad"},
                     {"id": "w3", "exe": "CalculatorApp.exe", "title": "Calculator"}]}


def go(id_):
    return "switch", {"id": id_}


def write(id_, text, enter=True):
    return "type_text", {"id": id_, "text": text, **({"enter": True} if enter else {})}


def say(text):
    return [("say", {"text": text})]


class Spoken(unittest.TestCase):
    def talk(self, world, *replies):
        few(self)
        self.wire = Steps(*replies)
        self.pc = check.Talk(world, self.wire)
        return self

    def hears(self, words, **k):
        task = self.pc.start(words, **k)
        task["thread"].join(20)
        self.assertIsNone(task["error"])
        self.did = task["did"]
        return task["out"]

    def left(self):
        return len(self.wire.replies)

    def sent(self):
        return [(e[1], e[2]) for e in self.did if e[0] == "type"]


class GoesOn(Spoken):
    def test_it_reads_on_until_claude_says_it_is_done(self):
        out = self.talk(WORLD, [go("t2")], [LOOK], [go("t1")], [LOOK], say("Celadon, 4 of 6.")).hears(
            "look into the glaze chat which one came out best and then compare it with what this one asks")
        self.assertEqual((out.kind, self.left()), ("said", 0))
        self.assertIn("Celadon", out.text)

    def test_a_short_order_ends_with_its_deed(self):
        for words, step in (("go to the glaze chat", go("t2")), ("volume 30", ("volume", {"level": 30}))):
            out = self.talk(WORLD, [step], ALL).hears(words)
            self.assertEqual((out.kind, self.left()), ("done", 1), words)

    def test_a_step_given_again_as_the_answer_is_not_done_twice(self):
        out = self.talk(WORLD, [write("e10", "Celadon it is.")], [write("e10", "Celadon it is.")], ALL).hears(
            "tell this one that celadon it is and that nothing else has to be changed for now, we stay with it")
        self.assertEqual((out.kind, len(self.sent())), ("done", 1))

    def test_no_answer_to_the_closing_question_is_done_all_the_same(self):
        out = self.talk(WORLD, [write("e10", "Celadon it is.")]).hears(
            "tell this one that celadon it is and that nothing else has to be changed for now, we stay with it")
        self.assertIn(out.kind, ("done", "said"))
        self.assertEqual(len(self.sent()), 1)

    def test_what_is_short_and_complete(self):
        def order(words, *steps):
            o = Order(1, words)
            o.steps = [Step(n, a, "done", Done(True, t)) for n, a, t in steps]
            return o
        opened = ("open", {"items": [{"name": "Paint"}]}, "Opened Paint (w3).")
        there = ("switch", {"id": "t2"}, 'Tab "Glaze colours" (t2) is in front.')
        for words, step, ends in (("open paint", opened, True), ("paint kholo", opened, True), ("go to glaze colours", there, True),
                                  ("go to glaze colours and read me the last answer", there, False),
                                  ("open paint and draw a round pot with two handles on it", opened, False)):
            self.assertEqual(w.brief(Said(words), order(words, step)), ends, words)


class ThisOne(Spoken):
    """ "This one" is the chat in front of him when he spoke, wherever the request went since."""
    WORDS = "read in the glaze chat which one won and tell this one the result"

    def test_a_message_for_it_does_not_go_into_the_chat_that_was_read(self):
        self.talk(WORLD, [go("t2"), LOOK], [write("e20", "Celadon won.")], [go("t1"), write("e10", "Celadon won.")], ALL).hears(self.WORDS)
        self.assertEqual([i for i, _ in self.sent()], ["e10"])

    def test_written_first_and_sent_by_the_button_is_seen_too(self):
        self.talk(WORLD, [go("t2"), LOOK], [write("e20", "Celadon won.", False)], [("click", {"id": "e21"})], ALL).hears(self.WORDS)
        self.assertNotIn("click", [e[0] for e in self.did])

    def test_the_chat_he_names_gets_it_at_once(self):
        self.talk(WORLD, [go("t2"), write("e20", "The kiln is hot.")], ALL).hears("tell the glaze colours chat that the kiln is hot")
        self.assertEqual([i for i, _ in self.sent()], ["e20"])

    def test_claude_may_insist_and_a_second_message_elsewhere_is_no_mistake(self):
        front = ("t1", "Kiln")
        said = Said("tell this one that it is hot, and ask there for more")
        self.assertTrue(w.elsewhere(said, ("t2", "Glaze colours"), front))
        self.assertFalse(w.elsewhere(said, ("t2", "Glaze colours"), front, {"t1"}))
        self.assertFalse(w.elsewhere(said, front, front))
        for words in ("isko bolo ki bhatti garam hai", "is chat mein likho ki bhatti garam hai", "tell this chat that it is hot"):
            self.assertTrue(w.elsewhere(Said(words), ("t2", "Glaze colours"), front), words)
        for words in ("tell glaze that this one is hot", "ask it what this pot costs", "usko bolo ki garam hai", "write that this is hot"):
            self.assertFalse(w.elsewhere(Said(words), ("t2", "Glaze colours"), front), words)
        self.talk(WORLD, [go("t2"), LOOK], [write("e20", "Celadon won.")], [write("e20", "Celadon won.")], ALL).hears(self.WORDS)
        self.assertEqual([i for i, _ in self.sent()], ["e20"])


class StopAndInstead(Spoken):
    def first(self, *replies):
        self.talk(WORLD, [write("e10", "Twelve kilos of clay, by Friday.")], *replies)
        first = self.pc.start("tell this one we need twelve kilos of clay by friday", slow=True)
        self.assertTrue(first["slow"].started.wait(10))
        return first

    def test_a_stop_with_another_order_in_it_does_that_order(self):
        first = self.first([("stop_running", {})], [go("t2"), write("e20", "Twelve kilos of clay, by Friday.")], ALL)
        self.hears("no no, not this chat, the glaze one", over=first)
        self.assertEqual([i for i, _ in self.sent()], ["e20"])

    def test_a_plain_stop_does_nothing_more(self):
        first = self.first([("stop_running", {})], ALL)
        out = self.hears("no leave that one, stop", over=first)
        self.assertEqual((self.sent(), out.kind in ("done", "said", "stopped")), ([], True))


class WhatWasToComeOfIt(StopAndInstead):
    """The order that he corrects was to be sent: so is this one."""
    PUT = [go("t2"), write("e20", "Twelve kilos of clay, by Friday.", False)]

    def test_a_correction_of_a_message_is_sent_too(self):
        first = self.first([("stop_running", {})], self.PUT, [("click", {"id": "e21"})], ALL)
        self.assertNotIn(w.NOT_SENT, self.hears("no no, not this chat, the glaze one", over=first).text)
        self.assertIn("click", [e[0] for e in self.did])

    def test_left_in_its_box_he_is_told(self):
        first = self.first([("stop_running", {})], self.PUT, ALL, ALL, ALL)
        self.assertIn(w.NOT_SENT, self.hears("no no, not this chat, the glaze one", over=first).text)

    def test_his_own_words_say_what_it_is_now(self):
        class Rec:
            instead = "tell this one we need clay"
        steps = [Step("type_text", {"id": "e1", "text": "Twelve kilos."}, "done", Done(True, "Wrote it in e1."))]
        for words, stays in (("not here, the other chat", False), ("no, don't send it, leave it in the glaze chat", True),
                             ("no, write it into the note instead", True)):
            self.assertEqual(w.unsent(Said(words), steps, Rec), not stays, words)
        self.assertFalse(w.unsent(Said("the other chat"), steps))
        for words, sent in (("usko likho ki mitti chahiye", True), ("isko likh do", False), ("box mein likho ki mitti chahiye", False)):
            self.assertEqual(w.unsent(Said(words), steps), sent, words)


class ReadAndNotTold(Spoken):
    ASK = "read in the glaze chat which one won and tell me"

    def test_all_there_after_a_reading_is_no_answer(self):
        out = self.talk(WORLD, [go("t2"), LOOK], ALL, say("Celadon, 4 of 6."), ALL).hears(self.ASK)
        self.assertEqual((out.kind, self.left()), ("said", 1))
        self.assertIn("Celadon", out.text)
        out = self.talk(WORLD, [LOOK], ALL, ALL, ALL).hears("what does it ask here")
        self.assertTrue(out.text)                # never an empty box

    def test_his_answer_stays_when_it_only_repeats_a_step(self):
        out = self.talk(WORLD, [LOOK], [go("t2")], say("Glaze colours is in front."), ALL).hears("tell me what is in front after you went to the glaze chat")
        self.assertIn("in front", out.text)

    def test_an_order_that_read_on_its_way_says_nothing_more(self):
        out = self.talk(WORLD, [LOOK], [write("e10", "Please note celadon.")], ALL, ALL).hears("tell this one to note celadon, look first what it wants")
        self.assertEqual((out.kind, self.left()), ("done", 1))
        for words, owes in (("open the glaze chat and tell me what won", True), ("glaze wali kholo aur batao kya jeeta", True),
                            ("what does the glaze chat say", True), ("show me the glaze chat", False), ("read more", False),
                            ("look what won and tell this one", False), ("isko batao kaun jeeta", False)):
            self.assertEqual(w.owed(Said(words)), owes, words)


class ForSomebodyElse(Spoken):
    def test_whom_he_calls(self):
        for words, whom in (("Kabir did you lock the shed", "kabir"), ("arre Farah tu kab aa rahi hai", "farah"), ("Imran, I'll ring you later", "imran"),
                            ("can you lock the pc", ""), ("open your mail", ""), ("what did you write", ""), ("tell me what you found", ""),
                            ("glaze can you make it darker", ""), ("Kabir ki chat kholo", ""), ("so did you send it", "")):
            self.assertEqual(control_meant.calls(Said(words), {"glaze"}), whom, words)
        his = Said("Kabir did you lock the shed")
        his.wake = True
        self.assertEqual(control_meant.calls(his), "")

    def test_an_answer_to_it_goes_back_once(self):
        out = self.talk(WORLD, say("I can't see a shed."), [("not_for_me", {})], ALL).hears("Kabir did you lock the shed")
        self.assertEqual((out.kind, out.text, self.left()), ("not_for_me", "", 1))
        out = self.talk(WORLD, say("Yes, it is locked."), say("Yes, it is locked."), ALL).hears("Kabir did you lock the shed")
        self.assertEqual((out.kind, self.left()), ("said", 1))
        self.assertEqual(self.talk(WORLD, say("It asks for a glaze."), ALL).hears("what do you see here").kind, "said")
        self.assertEqual(self.left(), 1)


class ToTheRealTop(Base):
    def loads(self, times):
        """A page that puts older text in above each time its top is reached."""
        self.hands()
        self.left = times
        self.d.scrolled = 5
        wheel = type(self.d).wheel

        def more(hwnd, to, pages, stop=None):
            wheel(self.d, hwnd, to, pages, stop)
            if self.left:
                self.left -= 1
                self.d.after(90, self.d.paint)
        self.d.wheel = more

    def test_on_until_nothing_more_loads(self):
        self.loads(3)
        r = self.run_("scroll", "up to the very start", to="top")
        self.assertEqual((r.ok, self.left), (True, 0))
        self.assertIn("this is the start", r.text)

    def test_a_limit_and_another_order_end_it_and_it_says_so(self):
        self.loads(99)
        with unittest.mock.patch.object(control_hands, "LOADS", 3):
            self.assertIn("NOT reached", self.run_("scroll", "up to the very start", to="top").text)
        said = Said("up to the very start")
        said.gives_way = lambda: self.left < 90
        self.assertIn("another order", self.run_("scroll", said, to="top").text)

    def test_the_stop_word_ends_it(self):
        self.loads(99)
        stop = threading.Event()
        threading.Timer(0.4, stop.set).start()
        self.assertEqual(self.run_("scroll", "up to the very start", stop, to="top").text, "Stopped.")


class ATotal(unittest.TestCase):
    def test_what_he_states_wins(self):
        for words, end in (("paanch aur, total bees", 20), ("five more, twenty in all", 20), ("20 minutes total, 5 more", 20),
                           ("five more", None), ("total five more", None), ("add five to the total", None), ("bees wale mein paanch aur", None)):
            self.assertEqual(control_number.in_all([words]), end, words)
        self.assertIsNone(control_number.in_all(["five more, total twenty", "five more, total thirty"]))


class Promises(unittest.TestCase):
    def left(self, words, *names, text="I will tell you when it answers."):
        return w.left(Said(words), [Step(n, {}, "done", Done(True, "ok")) for n in names], "said", text)

    def test_nothing_watches_for_it(self):
        for words in ("tell me when it answers", "jab wo jawab de de tab mujhe batana", "let me know as soon as the upload is through",
                      "jaise hi wo likhe, bata dena"):
            self.assertIn("watch", self.left(words, "switch"), words)

    def test_a_watch_an_answer_and_no_wait_at_all(self):
        self.assertEqual(self.left("tell me when it answers", "switch", "watch"), "")
        self.assertEqual(self.left("tell me when the next bus goes", text="At 18:40."), "")
        for words in ("tell me what it says once more", "tell me as soon as possible what it says", "when i was there what did it say, tell me",
                      "scroll up till the beginning and tell me the names"):
            self.assertEqual(self.left(words, text="It says yes."), "", words)


class NumbersFromThePage(unittest.TestCase):
    PAGE = control_number.on_page('e30 edit "Guests"\nHall for 4 people, 3 nights, 9 January 2027, 1200 a night')

    def odd(self, words, *values):
        args = {"fields": [{"id": f"e{n}", "value": v} for n, v in enumerate(values)]} if len(values) > 1 else {"text": values[0]}
        return control_number.odd("fill" if len(values) > 1 else "type_text", args, words, page=self.PAGE)

    def test_what_was_read_or_worked_out_from_it_passes(self):
        self.assertEqual(self.odd("we are five now and one night more, so change those two", "5", "4", "9 January 2027", "1200"), "")
        self.assertEqual(self.odd("tell them we are five people", "We are 5 people, for 3 nights at 1200."), "")

    def test_another_one_for_his_own_or_from_nowhere_goes_back(self):
        self.assertTrue(self.odd("we are five now", "4"))
        self.assertTrue(self.odd("tell them we are five people", "We are 4 people."))
        self.assertTrue(self.odd("rent is 25000, put it in", "52000"))
        self.assertNotIn(30.0, self.PAGE)        # an id is no number of the page


class WhatItSaysNow(Spoken):
    FIRST = "tell this one to note celadon"

    def test_a_chat_he_wrote_into_is_read_before_it_is_told(self):
        self.talk(WORLD, [write("e10", "Please note celadon.")], ALL, say("I told it to note celadon."), [LOOK],
                  say("It asks if it shall order 12 kilos."))
        self.hears(self.FIRST)
        if self.left() == 4:                     # the short order ended with its deed
            self.wire.replies.pop(0)
        self.assertIn("12 kilos", self.hears("what is it saying now").text)
        self.assertEqual(self.left(), 0)

    def test_once_read_nothing_is_asked_again(self):
        self.talk(WORLD, [write("e10", "Please note celadon."), LOOK], say("Noted."), say("Twelve kilos."), ALL)
        self.hears(self.FIRST)
        self.hears("how many kilos did it say")
        self.assertEqual(self.left(), 1)

    def test_the_last_requests_keep_what_was_read(self):
        page = lambda n: [{"role": "user", "content": [{"type": "text", "text": "x"}]}, {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "a", "content": [{"type": "text", "text": "<from_screen>\n" + "a" * n + "\n</from_screen>"}]}]}]
        long = lambda t: len(t[1]["content"][0]["content"][0]["text"])
        t = page(5000)
        cb._shorten(t)
        self.assertGreater(long(t), 2000)
        cb._shorten(t, cb.READ_OLD)
        self.assertLess(long(t), 1000)


class TheOtherOne(Spoken):
    def test_of_two_others_he_is_asked(self):
        out = self.talk(OPEN3, [("close", {"ids": ["w2"]})]).hears("shut the other one")
        self.assertEqual((out.kind, self.did), ("asked", []))
        self.assertIn("Calculator", out.text)

    def test_named_or_the_only_one_or_all_of_them_goes(self):
        two = {"windows": OPEN3["windows"][:2]}
        for world, words, ids in ((OPEN3, "shut the other one, the notepad", ["w2"]), (two, "shut the other one", ["w2"]),
                                  (OPEN3, "shut the other two", ["w2", "w3"])):
            self.talk(world, [("close", {"ids": ids})], ALL).hears(words)
            self.assertEqual(sorted(e[1] for e in self.did if e[0] == "close"), ids, words)


class TheChecker(unittest.TestCase):
    def test_nobody_is_a_no(self):
        self.assertEqual(check._lacks([{"forbids": ["order"]}], None, "Nobody may order clay."), "")
        self.assertEqual(check._lacks([{"forbids": ["order"]}], None, "No one should order clay."), "")
        self.assertTrue(check._lacks([{"forbids": ["order"]}], None, "Somebody may order clay."))


if __name__ == "__main__":
    unittest.main()
