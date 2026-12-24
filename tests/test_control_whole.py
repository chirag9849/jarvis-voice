"""Is the whole order done before it is called done (jarvis/control_whole.py)? An order that stopped half way gets one more
question, a done one none, and what he holds back or breaks off stays as it is. A scripted Claude on a made-up PC."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests  # noqa: F401 (off Windows: the stand-ins for its modules)
from jarvis import control_brain as cb
from jarvis import control_whole as w
from jarvis.control_parts import Done, Said
from jarvis.control_wish import Step
from scripts import control_talk_check
from tests import fake_world
from tests.test_control_carry import FOUND, WORLD
from tests.test_control_few_scenes import Steps, check
from tests.test_control_hands import B, E, L, PAGE, Base, Ctl, goes
from tests.test_control_tier import few

TABS = (("t1", "Boat build - Claude"), ("t2", "Glue tests"), ("t3", "WhatsApp"))
THERE = [("all_there", {})]


def step(name, text="ok", state="", /, **args):
    return Step(name, args, state or ("read" if name in ("look", "elements") else "done"), Done(True, text))


TO_GLUE = step("switch", 'chatgpt tab "Glue tests" (t2) is in front.', id="t2")
TYPED = step("type_text", "Wrote it in e1.", id="e1", text="Epoxy held 41 kilos.")


class Rule(unittest.TestCase):
    def left(self, said, *steps, kind="done", text="", **k):
        return w.left(Said(said), steps, kind, text, TABS, "t1", **k)

    def test_half_an_order_is_seen(self):
        for said, steps, kind in (
                ("tell the glue tests chat that epoxy is out", [TO_GLUE], "done"),
                ("glue wale ko bolo epoxy khatam ho gaya", [TO_GLUE], "done"),
                ("glue tests chat ko likh ke bhej do ki epoxy khatam hai", [TO_GLUE], "done"),
                ("tell this chat epoxy held 41 and send it", [TYPED], "done"),
                ("isko likh ke bhej do ki epoxy ne 41 kilo uthaya", [TYPED], "done"),
                ("see what the glue tests found, and give the numbers to this chat", [TO_GLUE, step("look")], "said"),
                ("go to the glue tests, see how many samples were broken by the cold", [TO_GLUE], "done"),
                ("tell this one to use epoxy, and then look after the glue tests",
                 [step("type_text", id="e1", text="Use epoxy.", enter=True)], "done")):
            self.assertTrue(self.left(said, *steps, kind=kind, text="41 kilos."), said)

    def test_a_done_order_is_left_alone(self):
        paste = step("press_keys", "Pressed ctrl+v.", keys="ctrl+v")
        sent = step("type_text", id="e1", text="Epoxy is out.", enter=True)
        for said, steps, kind in (
                ("open the glue tests", [TO_GLUE], "done"), ("go to the glue tests chat please", [TO_GLUE], "done"),
                ("open whatsapp", [step("switch", "WhatsApp (t3)", id="t3")], "done"),
                ("whatsapp kholo", [step("switch", "WhatsApp (t3)", id="t3")], "done"),
                ("type hello", [step("type_text", id="e1", text="hello")], "done"),
                ("message box mein likho ki kaam ho gaya", [step("type_text", id="e1", text="Kaam ho gaya")], "done"),
                ("type tell mom I am late", [step("type_text", id="e1", text="tell mom I am late")], "done"),
                ("tell the glue tests chat that epoxy is out", [TO_GLUE, sent], "done"),
                ("tell this chat epoxy held 41 and send it", [TYPED, step("press_keys", keys="enter")], "done"),
                ("tell this chat epoxy held 41 and send it", [TYPED, step("click", 'Clicked "Send message" (e2).', id="e2")], "done"),
                ("write here that the glue tests are done", [step("type_text", id="e1", text="The glue tests are done.")], "done"),
                ("copy that and paste it in the glue tests chat", [TO_GLUE, paste], "done"),
                ("share this page with the others", [step("click", 'Clicked "Share" (e4).', id="e4")], "done"),
                ("put on that lecture about glue now", [TO_GLUE], "done"),
                ("I'll type it myself, open the glue tests", [TO_GLUE], "done"),
                ("what does the glue tests chat say?", [TO_GLUE, step("look")], "said"),
                ("tell me what the glue tests chat says", [TO_GLUE, step("look")], "said"),
                ("bata do glue wale mein kya likha hai", [TO_GLUE, step("look")], "said")):
            self.assertEqual(self.left(said, *steps, kind=kind, text="41 kilos."), "", said)

    def test_what_he_holds_back_and_what_breaks_off_is_not_half_done(self):
        for said in ("tell this chat that epoxy held 41. Don't send it yet, I'm still explaining",
                     "isko likho ki epoxy khatam hai, abhi bhejna mat"):
            self.assertEqual(self.left(said, TYPED), "", said)
        for said in ("so the glue tests chat, tell it that the epoxy should be, uh,", "tell the glue tests chat that the"):
            self.assertEqual(self.left(said, TO_GLUE), "", said)

    def test_a_no_inside_the_message_holds_nothing_back(self):
        self.assertTrue(self.left("tell this chat that it must not send the samples again", TYPED))

    def test_no_question_after_one_to_him_or_when_it_failed(self):
        said = "tell the glue tests chat that epoxy is out"
        self.assertEqual(self.left(said, TO_GLUE, kind="said", text="Which epoxy, 330 or 420?"), "")
        for kind in ("asked", "confirm", "failed", "stopped", "not_for_me", "half"):
            self.assertEqual(self.left(said, TO_GLUE, kind=kind), "", kind)

    def test_a_correction_carries_the_order_before_it(self):
        before = "tell this chat that epoxy is out"
        self.assertTrue(self.left("no, the glue tests one", TO_GLUE, before=before))
        self.assertEqual(self.left("no, the glue tests one", TO_GLUE), "")


class Spoken(unittest.TestCase):
    def setUp(self):
        few(self)
        hosts = mock.patch.dict(fake_world.HOSTS, {"claude": "claude.ai"})
        hosts.start()
        self.addCleanup(hosts.stop)

    def say(self, words, *replies, talk=None):
        self.talk = talk or check.Talk(WORLD, Steps())
        self.talk.wire.replies, asked = list(replies), []
        self.models, self.results = [], []
        send = type(self.talk.wire).send
        self.asked = asked

        def one(req, emit, stopped):
            asked.append(req["messages"][-1]["content"][-1]["text"])
            self.models.append("sonnet" in req["model"])
            self.results += [b for b in req["messages"][-1]["content"] if b.get("type") == "tool_result"]
            return send(self.talk.wire, req, emit, stopped)
        self.talk.wire.send = one
        task = self.talk.start(words)
        task["thread"].join(20)
        self.assertIsNone(task["error"])
        return task["out"]

    GO = ("switch", {"id": "t3"})
    WRITE = ("type_text", {"id": "e1", "text": "Epoxy is out."})


class Talks(Spoken):
    TELL = "tell the glue tests chat that epoxy is out"

    def test_it_goes_on_after_the_tab_and_sends_once(self):
        out = self.say("tell the whatsapp chat that epoxy is out", [self.GO], [("type_text", {**self.WRITE[1], "enter": True})], THERE)
        self.assertEqual((out.kind, len(self.asked)), ("done", 3))
        self.assertIn("Is all that he asked for done now?", self.asked[1])
        self.assertEqual(self.talk.pc.log.count(("keys", "enter")), 1)

    def test_typed_and_not_sent(self):
        out = self.say("tell this chat that epoxy is out and send it", [self.WRITE], [("press_keys", {"keys": "enter"})], THERE)
        self.assertEqual((out.kind, len(self.asked)), ("done", 3))
        self.assertIn("was not sent", self.asked[1])
        self.assertNotIn(w.NOT_SENT, out.text)

    def test_claude_may_say_that_all_is_done(self):
        for answer in (THERE, ):
            out = self.say("tell the whatsapp chat that epoxy is out", [self.GO], answer, [self.WRITE])
            self.assertEqual((out.kind, len(self.asked), len(self.talk.wire.replies)), ("done", 2, 1))
            self.assertNotIn(("keys", "enter"), self.talk.pc.log)

    def test_twice_at_most_and_only_when_something_came_between(self):
        self.say("tell the whatsapp chat that epoxy is out", [self.GO], [("switch", {"id": "t2"})], THERE, [self.GO], [self.GO])
        self.assertEqual(len(self.asked), 3)     # it was told what is missing with the results, and says that this was all

    def test_still_not_sent_is_said_and_known_to_the_next_question(self):
        out = self.say("tell this chat that epoxy is out and send it", [self.WRITE], THERE)
        self.assertTrue(out.text.endswith(w.NOT_SENT), out.text)
        self.say("what did it say?", [("say", {"text": "Nothing yet, your message was not sent."})], talk=self.talk)
        self.assertIn(w.NOT_SENT, self.asked[0])

    def test_he_was_told_and_the_chat_was_not(self):
        words = "see what the glue tests chat found, and tell this chat the numbers"
        told = ("say", {"text": "Epoxy held 41 kilos."})
        send = [("switch", {"id": "t1"}), ("type_text", {"id": "e1", "text": FOUND, "enter": True})]
        out = self.say(words, [("switch", {"id": "t2"}), ("look", {})], [told], send)
        self.assertIn("only he himself was told", self.asked[2])
        self.assertIn(("keys", "enter"), self.talk.pc.log)
        self.assertEqual(out.kind, "said")
        self.assertIn("41 kilos", out.text)
        out = self.say(words, [("switch", {"id": "t2"}), ("look", {})], [told], THERE)        # nothing more came: his answer stands
        self.assertEqual((out.kind, out.text), ("said", "Epoxy held 41 kilos."))

    NUMBERS = "see what the glue tests chat found, and tell this chat the numbers"
    READ = [("switch", {"id": "t2"}), ("look", {"next": ["switch", "type_text"]})]
    TOLD = [("say", {"text": "Epoxy held 41 kilos."})]
    SEND = [("switch", {"id": "t1"}), ("type_text", {"id": "e1", "text": FOUND, "enter": True})]

    def strong(self):
        on = mock.patch.dict(cb.SWITCHES, {"up": "sonnet"})
        on.start()
        self.addCleanup(on.stop)

    def test_the_stronger_model_takes_the_second_round(self):
        self.strong()
        for small in (THERE, [("say", {"text": "That is all I found."})], []):
            out = self.say(self.NUMBERS, self.READ, self.TOLD, small, self.SEND)
            self.assertEqual(self.models[:4], [False, False, False, True], small)
            self.assertEqual(self.talk.pc.log.count(("keys", "enter")), 1)
            self.assertEqual(out.kind, "said")
            self.assertIn("41 kilos", out.text)              # what he was told first isn't lost

    def test_its_word_is_the_last(self):
        self.strong()
        out = self.say(self.NUMBERS, self.READ, self.TOLD, THERE, THERE, self.SEND)
        self.assertEqual((out.kind, out.text, len(self.asked)), ("said", "Epoxy held 41 kilos.", 4))
        self.assertNotIn(("keys", "enter"), self.talk.pc.log)

    def test_without_one_the_small_model_is_not_asked_again(self):
        out = self.say(self.NUMBERS, self.READ, self.TOLD, THERE, self.SEND)
        self.assertEqual((out.text, len(self.asked)), ("Epoxy held 41 kilos.", 3))

    def test_a_done_order_never_reaches_it(self):
        self.strong()
        self.say("tell the whatsapp chat that epoxy is out", [self.GO], [("type_text", {**self.WRITE[1], "enter": True})], THERE)
        self.assertEqual(self.models, [False, False, False])
        self.say("open whatsapp", [self.GO])
        self.assertEqual(self.models, [False])

    def test_simple_orders_cost_what_they_did(self):
        for words, *steps in (("open whatsapp", self.GO), ("go to the glue tests chat", ("switch", {"id": "t2"})),
                              ("type hello", ("type_text", {"id": "e1", "text": "hello"})),
                              ("tell this chat epoxy is out", ("type_text", {**self.WRITE[1], "enter": True})),
                              ("tell this chat epoxy is out. Don't send it yet", self.WRITE)):
            out = self.say(words, steps)
            self.assertEqual((out.kind, len(self.asked)), ("done", 1), words)

    def test_off_with_the_check(self):
        with mock.patch.dict(cb.SWITCHES, {"check": "off"}):
            self.say("tell the whatsapp chat that epoxy is out", [self.GO])
        self.assertEqual(len(self.asked), 1)


class AnIf(Spoken):
    """Claude names itself what his order hangs on: nothing that depends on it comes before that was looked up."""
    SAID = "if I have a pdf of the power bill open that, otherwise search for it"

    def setUp(self):
        super().setUp()
        self.files = mock.patch.dict(WORLD, {"files": [{"path": "Downloads/power_bill.pdf", "days": 3, "size": 1}]})
        self.files.start()
        self.addCleanup(self.files.stop)

    def want(self, tool="find_files"):
        return ("want", {"now": [{"be": "open", "what": "power bill"}], **({"hangs_on": tool} if tool else {})})

    def test_it_is_looked_up_first(self):
        search = ("search", {"query": "power bill pdf"})
        self.say(self.SAID, [self.want(), search], [("find_files", {"name": "power bill", "next": ["open"]})], [("open", {"items": [{"kind": "file", "name": "power_bill"}]})], THERE)
        self.assertIn("find_files can tell", str(self.results))
        self.assertEqual((len(self.asked), self.talk.pc.searched), (4, []))

    def test_open_looks_for_a_file_by_itself_and_a_look_opens_the_way(self):
        self.say(self.SAID, [self.want(), ("open", {"items": [{"kind": "file", "name": "power_bill"}]})], THERE)
        self.assertEqual(len(self.asked), 2)
        self.say(self.SAID, [self.want(), ("find_files", {"name": "power bill", "next": ["search"]}), ("search", {"query": "power bill pdf"})], THERE)
        self.assertEqual(len(self.talk.pc.searched), 1)

    def test_told_once_and_only_by_its_own_word(self):
        search = ("search", {"query": "power bill pdf"})
        self.say(self.SAID, [self.want(), search], [search], THERE)
        self.assertEqual(len(self.talk.pc.searched), 1)      # it knew better: <open> said so
        for tool in ("", "no_such_tool", "search"):
            self.say(self.SAID, [self.want(tool), search])
            self.assertEqual((len(self.asked), len(self.talk.pc.searched)), (1, 1), tool)

    def test_a_timer_beside_it_waits_too(self):
        self.say("if there is a power bill set a timer for ten minutes", [self.want(), ("timer", {"do": "set", "minutes": 10})], [("say", {"text": "No."})])
        self.assertEqual(self.talk.pc.timers_list, [])


class ScenesCostNothingMore(unittest.TestCase):
    def test_a_claude_that_does_all_of_it_is_never_asked_again(self):
        """The sets with a stand-in that does the whole order: every extra question there is one too many."""
        few(self)
        extra, real = [], w.Check.ask

        def ask(check, said, *a, **k):
            line = real(check, said, *a, **k)
            extra.extend([str(said)] if line else [])
            return line
        for name in ("g", "sky_a"):
            data = control_talk_check.json.loads(Path(__file__).with_name(f"control_talk_scenes_{name}.json").read_text(encoding="utf-8"))
            with mock.patch.object(w.Check, "ask", ask), tempfile.TemporaryDirectory() as d:
                run = control_talk_check.Run(data, control_talk_check.KnowingWire(), Path(d) / "o.jsonl", 0.3, 0.05, say=lambda line: None)
                try:
                    run.play()
                finally:
                    run.close()
        self.assertEqual(extra, [])


class ABookToRead(Base):
    def press(self, name, role=B):
        self.setUp()
        self.d.win[PAGE][1:3] = ["Library - Brave", "https://library.example/x"]
        self.hands(e1=Ctl(role, name, ["press"], goes("x")))
        return self.run_("click", "read all of these", id="e1")

    def test_a_list_of_books_is_no_booking(self):
        few(self)
        for name in ("Book list", "Book club", "Book summary", "Book report"):
            for role in (B, L):
                self.assertTrue(self.press(name, role).ok, name)

    def test_a_booking_still_is(self):
        few(self)
        for name in ("Book now", "Book tickets", "Book a table", "Book cab", "Book fair tickets", "Book"):
            r = self.press(name)
            self.assertTrue(r.ask and r.step.money, name)
            self.assertEqual(self.d.log, [], name)


class AReplyBox(Base):
    def reply(self, url):
        self.d.win[PAGE][1:3] = ["Boat build - Claude - Brave", url]
        self.hands(e1=Ctl(E, "Reply...", focus=True))
        return self.run_("type_text", "tell it that epoxy is out", id="e1", text="Epoxy is out.", enter=True)

    def test_a_box_called_reply_asks_nothing_and_refuses_nothing(self):
        few(self)
        for url in ("https://claude.ai/chat/1", "https://forum.example/t/4"):
            self.setUp()
            r = self.reply(url)
            self.assertFalse(r.ask, (url, r))


if __name__ == "__main__":
    unittest.main()
