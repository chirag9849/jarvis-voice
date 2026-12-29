"""Control mode's conversation, second round (22 Dec 2026): a step that may have happened, another
window in front, "wait" heard while something runs, a request during another one, what is dropped
and what the log says of it, words that only sound forbidden, saved passwords. Same fakes as
test_control_talk: nothing real is read, clicked, typed or asked."""
import logging
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from jarvis import control_brain as cb, control_live, control_talk as ct
from jarvis.control_parts import Done, Said
from test_control_talk import TalkBase

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

class WhileItRuns(TalkBase):
    pass


    def setUp(self):
        super().setUp()
        self.lis.voice.cfg, self.lis.voice.enrolled = {"enabled": False}, False   # as his is

    def test_what_holds(self):
        for t in ("stop", "wait", "no the other one", "ruko", "nahi woh nahi", "open it no wait",
                  "write stop here", 'reply "no"'):         # maybe a stop: only until it is read
            self.assertTrue(control_live.doubts(t), t)
        for t in ("type no thanks", "search for no country for old men",
                  "note that nobody comes", "scroll down"):
            self.assertFalse(control_live.doubts(t), t)

    def test_the_rest_is_waited_for(self):
        for t in ("open the second one i mean", "close it matlab", "the first and", "this or",
                  "open the"):
            self.assertGreater(control_live._more_s(t), 0, t)
        for t in ("what does this mean", "close it"):
            self.assertEqual(control_live._more_s(t), 0, t)


class Dropped(TalkBase):
    """Why words were dropped is in the log: the reason and the kind, never a word of them."""

    def lines(self, do):
        out = []

        class H(logging.Handler):
            def emit(s, r):
                out.append(r.getMessage())
        h, log = H(), logging.getLogger("jarvis")
        level, off = log.level, logging.root.manager.disable
        logging.disable(logging.NOTSET)
        log.setLevel(logging.DEBUG)
        log.addHandler(h)
        try:
            do()
        finally:
            log.removeHandler(h)
            log.setLevel(level)
            logging.disable(off)
        return out

    def dropped(self, do):
        return [x for x in self.lines(do) if "not taken" in x]

    def test_every_way_words_get_lost_leaves_its_reason_and_length(self):
        """28 Dec 2026: speech with no recognised word, in a game or while another app has the microphone left nothing."""
        self.begin()
        self.assertRegex(" ".join(self.dropped(lambda: self.say(""))), r"\(0 words, [\d.]+ s, PC sound off\)")

        def taken():
            self.lis.online.text = "open the downloads folder"
            self.blocks(6, speech=True)
            self.pc.mic_taken = lambda: "Dictation"
            self.blocks(6, speech=True)
        got = self.dropped(taken)
        self.assertEqual(len(got), 1, got)
        self.assertIn("another app took the microphone", got[0])
        self.assertNotIn("downloads", got[0])
        del self.pc.mic_taken
        self.blocks(3)

        def game():
            self.app.control.elsewhere = "game"
            self.blocks(10, speech=True)
            self.blocks(3)
        got = self.dropped(game)
        self.assertEqual(len(got), 1, got)
        self.assertRegex(got[0], r"a game is in front \(0\.8 s\)")

    def test_an_order_that_is_taken_leaves_none(self):
        self.begin()
        self.talk.last_at = -1e9
        self.assertEqual(self.dropped(lambda: self.say("open the downloads folder")), [])

class InTheMiddleOfIt(TalkBase):
    """While he works with Jarvis, only Claude can tell whether words are for it."""

    def test_nothing_with_meaning_is_dropped_here(self):
        for t in ("and there's some exchange offer na, how much", "her office is where", "by when",
                  "clothes calculator", "without sugar", "and 5", "final wala"):
            self.assertTrue(ct.for_jarvis(t, True, control_live.judge), t)
        for t in ("hmm", "ok thanks", ""):
            self.assertFalse(ct.for_jarvis(t, True, control_live.judge), t)

    def test_room_talk_never_acts_without_claude(self):
        self.begin()
        for t in ("turn off the fan", "open the door for papa", "khana laga do",
                  "close the window it is raining", "bring the bottle from the fridge"):
            self.assertIsNone(self.talk.local(t, None), t)
            self.say(t)
            self.idle()
        self.assertEqual((self.tools.did, self.fake.clicked), ([], []))


    def test_an_order_with_a_reason_reaches_claude_and_nothing_acts_on_the_verb_alone(self):
        self.begin()
        for t in ("close it, I'm done with it", "make it louder, I can't hear",
                  "shut it tight or the cat gets in", "close it fast, the milk is boiling over"):
            self.assertTrue(ct.for_jarvis(t, True, control_live.judge), t)
            self.assertIsNone(self.talk.local(t, None), t)

    def test_long_after_a_name_that_is_open_counts(self):
        names = frozenset(("bottle", "steel"))
        self.assertTrue(ct.for_jarvis("close the bottle one", False, control_live.judge, names))
        self.assertFalse(ct.for_jarvis("close the bottle", False, control_live.judge))
        self.assertFalse(ct.for_jarvis("her office is where", False, control_live.judge, names))


class OlderQuestions(unittest.TestCase):
    """What an older action asks is a step like the others (the safety review, 22 Dec)."""

    def setUp(self):
        self.tab = types.SimpleNamespace(title="(3) Inbox", site="mail.example")
        self.at = types.SimpleNamespace(front="w1", looking_at=lambda: "t1", get=lambda i: self.tab)
        world = types.SimpleNamespace(snapshot=lambda: self.at)
        self.old = types.SimpleNamespace(world=world, _SEND=ct.Old._SEND, _SMALL_SEND=ct.Old._SMALL_SEND)
        self.old._front = lambda: ct.Old._front(self.old)
        self.step = lambda q: ct.Old._step(self.old, q)

    def test_money_and_for_good(self):
        for q, money, gone in (("Pay 500 to Ramesh on UPI?", True, False), ("Buy the tickets?", True, False),
                               ("Delete the draft?", False, True), ("Close the Word window?", False, False),
                               ('Send "I will pay 500 tomorrow, delete it" to Asha Shah on WhatsApp?', False, False)):
            s = self.step(q)
            self.assertEqual((s.money, s.for_good), (money, gone), q)

    def test_whom_it_is_for(self):
        s = self.step('Send "tell Asha hi" to Asha Shah on WhatsApp?')
        self.assertEqual((s.targets, s.text), (("Asha Shah",), "tell Asha hi"))
        for words, want in (("tell Asha Shah tell Asha hi", True), ("message Asha tell Asha hi", False)):
            self.assertEqual(ct.allow.ahead_counts(Done(False, "", ask="x", step=s), Said(words, allowed=True), -1e9), want)
        self.assertEqual(self.step("Close it?").targets, ())

    def test_another_page_in_front(self):
        done = Done(False, "", ask="x", step=self.step("Subscribe to this channel?"))
        self.tab.title = "(4) Inbox"                     # one more mail is no other page
        self.assertFalse(ct.allow.changed(done))
        self.tab.title = "Drafts"
        self.assertTrue(ct.allow.changed(done))
        self.at.looking_at = mock.Mock(side_effect=OSError)
        self.assertTrue(ct.allow.changed(done))
        self.assertTrue(ct.allow.changed(Done(False, "", ask="x", step=self.step("Subscribe?"))))


class OlderStepsStop(unittest.TestCase):
    """"Terminate" reaches what an older action does after his "allowed" (World's finding)."""

    def setUp(self):
        self.stop, self.did = threading.Event(), []
        self.gives = False

        def run_plan(plan, words, hide=True):
            return plan.run()
        app = types.SimpleNamespace(_take_agent_report=lambda e: None, _screen_failed=lambda e: False,
                                    _run_plan=run_plan, _control_gives=lambda *a: self.gives)
        self.old = ct.Old.__new__(ct.Old)
        self.old.app, self.old.entry, self.old.meta, self.old.world = app, {}, {}, None

    def many(self, cancel=None):
        for i in range(5):
            if cancel is not None and cancel.is_set():
                return f"Closed {i} windows."
            self.did.append(i)
            if i == 1:
                self.stop.set()
        return "Closed 5 windows."

    def test_a_task_is_added_at_once(self):
        """Easy to take back, so kind A; its title is no payment."""
        from jarvis.tools import Confirm

        def add():
            return Confirm("Add \"pay the rent, 5000\" to your tasks?", lambda: self.did.append("task"), kind="task")
        self.assertTrue(self.old._result(add(), "", "remind me to pay the rent", self.stop).ok)
        self.assertEqual(self.did, ["task"])
        self.old.meta = {"unsure": True}
        self.assertTrue(self.old._result(add(), "", "remind me to pay the rent", self.stop).ask)
        self.assertEqual(self.did, ["task"])

    def test_what_nobody_saw_is_neither_done_nor_failed(self):
        for text, ok, unsure in (("I picked the \"Mail\" tab, but couldn't see it come up.", False, True), ("Closed Mail.", True, False),
                                 ("I couldn't find that tab.", False, False)):
            done = self.old._result(text, "", "show my mail tab")
            self.assertEqual((done.ok, done.unsure, done.text), (ok, unsure, text))

    def ask(self, resume):
        from jarvis.tools import Confirm
        return self.old._result(Confirm("Close all 5 windows?", resume), "", "close them all", self.stop)

    def test_the_signal_goes_through_his_allowed(self):
        done = self.ask(self.many)
        self.assertEqual((done.need, self.did), ("ok", []))
        got = cb.Conversation(types.SimpleNamespace(), []).confirmed(done, Said("allowed"), cancel=self.stop)
        self.assertEqual(self.did, [0, 1])
        self.assertIn("Closed 2 windows", got.text)

    def test_and_when_his_command_was_the_ok(self):
        self.gives = True
        got = self.ask(self.many)
        self.assertEqual(self.did, [0, 1])
        self.assertEqual((got.ok, got.unsure), (False, True))

    def test_nothing_begins_after_it(self):
        done = self.ask(lambda: self.did.append("sent"))
        self.stop.set()
        got = done.go(self.stop)
        self.assertEqual((self.did, got.ok), ([], False))
        self.gives = True
        self.ask(lambda: self.did.append("sent"))
        self.assertEqual(self.did, [])

    def test_a_second_question_is_not_asked_after_it(self):
        from jarvis.tools import Confirm

        def resume():
            self.stop.set()
            return Confirm("Send it too?", lambda: self.did.append("sent"))
        got = self.ask(resume).go(self.stop)
        self.assertEqual((got.ask, self.did), ("", []))

    def test_one_without_a_signal_runs_as_before(self):
        self.assertTrue(self.ask(lambda: self.did.append("sent") or "Sent.").go(self.stop).ok)
        self.assertEqual(self.did, ["sent"])


if __name__ == "__main__":
    unittest.main()
