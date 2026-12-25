"""Control mode's conversation, second round (22 Dec 2026): a step that may have happened, another
window in front, "wait" heard while something runs, a request during another one, what is dropped
and what the log says of it, words that only sound forbidden, saved passwords. Same fakes as
test_control_talk: nothing real is read, clicked, typed or asked."""
import json
import logging
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import fake_tools  # noqa: E402,F401
from jarvis import control_floor, control_meant as meant, control_tier
from jarvis import control_brain as cb, control_live, control_talk as ct, passwords as P, timing, typer
from jarvis.control_parts import Done, Said
from test_control_live import WAIT, Base
from test_control_talk import Script, TalkBase, closes, opens
from test_passwords import BOX, LOGIN, SECRET, FakeStore, FakeWorld, page

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import speed_report  # noqa: E402

SAY = [("say", {"text": "ok"})]


class Acts:
    """A part with one tool that acts and one that reads."""

    def __init__(self, *results):
        self.results, self.ran = list(results), []

    def specs(self):
        obj = {"type": "object", "properties": {"n": {"type": "integer"}}}
        return [{"name": "press", "description": "", "input_schema": obj},
                {"name": "look", "description": "", "input_schema": obj, "reads": True}]

    def run(self, name, args, said, cancel):
        self.ran.append(name)
        if name == "look":
            return Done(True, "text", untrusted=True)
        got = self.results.pop(0) if self.results else Done(True, "Pressed.")
        if isinstance(got, Exception):
            raise got
        return got


class MayHaveHappened(unittest.TestCase):
    LOOK = ("look", {"next": ["press"]})

    def turn(self, part, *steps):
        self.script = Script()
        self.script.replies["go"] = list(steps)
        self.conv = cb.Conversation(self.script, [part])
        return self.conv.turn(Said("go"))

    def test_not_repeated_before_a_look_whatever_the_arguments(self):
        for first in (RuntimeError("timeout"), Done(False, "No answer.", unsure=True)):
            part = Acts(first)
            self.turn(part, [("press", {"n": 1}), ("press", {"n": 1})], [("press", {"n": 2})],
                      [self.LOOK], [("press", {"n": 1})])
            self.assertEqual(part.ran, ["press", "look", "press"])

    def test_a_plain_failure_may_be_tried_again(self):
        part = Acts(Done(False, "No such button."))
        self.turn(part, [("press", {"n": 1})], [("press", {"n": 2})])
        self.assertEqual(part.ran, ["press", "press"])

    def test_claude_gone_after_it_is_known_to_the_caller(self):
        part = Acts(RuntimeError("timeout"))

        def gone(req):
            raise ConnectionError("down")
        with self.assertRaises(cb.ClaudeDown) as e:
            self.turn(part, [("press", {})], gone)
        self.assertTrue(e.exception.maybe and e.exception.done)
        self.assertEqual(e.exception.ran, [])


class ClaudeDropsOut(TalkBase):
    def drop_after(self, words, *calls):
        def gone(req):
            raise ConnectionError("down")
        self.answers["pause the music"] = ("media", {"action": "pause"})
        self.tell(words, [*calls, ("look_again", {})], gone, wake=True)

    def test_the_backup_gets_only_what_is_left(self):
        self.begin()
        seen = []
        real = self.app._plan_for
        self.app._plan_for = lambda n, a, *x: (seen.append((n, a)), real(n, a, *x))[1]
        self.drop_after("open paint and pause the music", *opens("paint"))
        self.assertEqual(sum("paint" in w.title.lower() for w in self.world.snapshot().windows), 1)
        self.assertNotIn("paint", json.dumps([seen, [c[0] for c in self.brain_calls],
                                              self.tools.did]).lower())
        self.assertTrue(seen or self.brain_calls or self.tools.did)      # and the rest is done

    def test_nothing_again_when_it_isnt_plain_what_is_left(self):
        self.begin()
        self.drop_after("open paint and close it", *opens("paint"))
        self.assertEqual((self.brain_calls, self.tools.did), ([], []))
        self.assertTrue(any("stopped answering" in m for m in self.box.messages()))

    def test_nothing_again_when_a_step_may_have_happened(self):
        self.begin()
        self.hands._t_click = mock.Mock(side_effect=RuntimeError("timeout"))
        self.drop_after("click subscribe and pause the music", ("click", {"id": "e1"}))
        self.assertEqual((self.brain_calls, self.tools.did), ([], []))
        self.assertTrue(any("may or may not" in m for m in self.box.messages()))


class AnotherWindow(TalkBase):
    def setUp(self):
        super().setUp()
        self.front = "w1"
        self.world.front_id = lambda: self.front

    def test_keys_scroll_and_typing_dont_go_to_a_popup(self):
        self.begin()
        for call in (("press_keys", {"keys": "end"}), ("scroll", {}), ("type_text", {"text": "hi"})):
            self.front = "w1"

            def steps(req, call=call):
                self.front = "?"                 # it comes up while Claude thinks
                return [call]
            self.tell(f"do the {call[0]} thing", steps, SAY)
        self.assertEqual((self.fake.keys, self.fake.scrolled, self.fake.typed), ([], [], []))

    def test_one_that_names_its_element_is_no_blind_step(self):
        self.begin()

        def steps(req):
            self.front = "?"
            return [("type_text", {"id": "e1", "text": "hi"})]
        self.tell("write hi in the box", steps)
        self.assertEqual(len(self.fake.typed), 1)

    def test_a_sound_step_does_not_bless_the_popup(self):
        self.begin()

        def steps(req):
            self.front = "?"
            return [("volume", {"level": 20}), ("press_keys", {"keys": "end"})]
        self.tell("volume 20 and go to the end", steps, SAY)
        self.assertEqual(self.fake.keys, [])

    def test_what_comes_up_after_a_click_stops_the_rest(self):
        self.begin()
        real = self.hands._t_click

        def click(a):
            self.front = "w2" if a["id"] == "e1" else self.front
            return real(a)
        self.hands._t_click = click
        self.tell("subscribe and then next", [("click", {"id": "e1"}), ("click", {"id": "e2"})], SAY)
        self.assertEqual(self.fake.clicked, ["e1"])
        self.assertIn("came to the front", json.dumps(self.claude.requests[-1]["messages"]))

    def test_a_dialog_the_hands_saw_stops_the_rest(self):
        self.begin()
        self.hands._t_click = lambda a: Done(True, "Clicked.", halt="a dialog opened: Save <as>")
        self.tell("save it and scroll down", [("click", {"id": "e1"}), ("scroll", {})], SAY)
        self.assertEqual(self.fake.scrolled, [])
        self.assertNotIn("Save <as>", json.dumps(self.claude.requests[-1]["messages"]))


class WhileItRuns(TalkBase):
    def setUp(self):
        super().setUp()
        self.lis.voice.cfg, self.lis.voice.enrolled = {"enabled": False}, False   # as his is
        self.gate, self.inside = threading.Event(), threading.Event()
        self.addCleanup(self.gate.set)
        real = self.hands._t_scroll

        def slow(a):
            self.inside.set()
            self.gate.wait(WAIT)
            return real(a)
        self.hands._t_scroll = slow

    def running(self, *more):
        self.begin()
        self.claude.replies["scroll down and click next"] = [
            [("scroll", {}), ("click", {"id": "e2"}), *more]]
        self.say("scroll down and click next", settle=False)
        self.assertTrue(self.inside.wait(WAIT))

    def live(self, text, n=6):
        """His live words so far; he is still talking."""
        self.lis.online.text = text
        self.blocks(n, speech=True)

    def test_a_loud_one_is_done_beside_it(self):
        self.running()
        self.claude.replies["and make it louder a bit"] = [[("volume", {"level": 70})]]
        self.say("and make it louder a bit", settle=False)
        self.until(lambda: self.fake.level == 70, "the volume")
        self.assertEqual(self.fake.clicked, [])          # the first one still runs
        self.gate.set()
        self.idle()
        self.assertEqual(self.fake.clicked, ["e2"])      # and was finished

    def test_the_longer_one_is_told_what_came_of_it(self):
        self.running(("look_again", {}))
        self.claude.replies["scroll down and click next"].append(SAY)
        self.claude.replies["and make it louder a bit"] = [[("volume", {"level": 70})]]
        self.say("and make it louder a bit", settle=False)
        self.until(lambda: self.fake.level == 70, "the volume")
        self.until(lambda: not self.app.control.session.beside, "its end")
        self.gate.set()
        self.idle()
        last = self.claude.requests[-1]
        self.assertEqual(Script.said(last), ("scroll down and click next", 1))
        self.assertRegex(last["messages"][-1]["content"][-1]["text"],
                         r"<meanwhile>\n.*louder a bit.*done.*Volume is 70")

    def test_one_that_needs_the_screen_waits(self):
        self.running()
        self.claude.replies["show my mail tab"] = [[("switch", {"id": "t2"})]]
        self.say("show my mail tab", settle=False)
        time.sleep(0.2)
        self.assertEqual(self.world.snapshot().showing, "t3")
        self.gate.set()
        self.idle()
        self.assertEqual((self.fake.clicked, self.world.snapshot().showing), (["e2"], "t2"))

    def test_a_correction_costs_one_call_and_is_remembered_as_one(self):
        self.running()
        self.claude.replies["no not that, the mail tab"] = [
            [("stop_running", {}), ("switch", {"id": "t2"})]]
        n = self.claude.n
        self.say("no not that, the mail tab", settle=False)
        time.sleep(0.2)
        self.gate.set()
        self.idle()
        self.until(lambda: self.world.snapshot().showing == "t2", "the mail tab")
        self.assertEqual(self.fake.clicked, [])
        self.assertEqual(self.claude.n - n, 1)
        past = json.dumps(self.talk.conv.turns)
        self.assertIn("his next words change it", past)
        self.assertNotIn("He stopped this here", past)

    def adds(self, words, asked, early=False):
        """He says `words` while the first step runs; asked: what Claude would do for them alone."""
        c = self.app.control
        c.cfg["more_s"] = c.session.cfg["more_s"] = 3.0      # as on his PC, and the next one too
        control_tier.set_from({"asks": "few"})
        self.addCleanup(control_tier.set_from, {})

        def then(req):
            return [("click", {"id": "e1"})] if "to this same request" in json.dumps(req["messages"][-1]) else [("all_there", {})]
        self.claude.replies["scroll down and click next"].append(then)
        self.claude.replies[words] = [asked]
        n = self.claude.n
        if early:
            self.live(words)
            self.gate.set()
            time.sleep(0.4)
            self.assertEqual(self.fake.clicked, [])      # it waits for his last word
        self.say(words, settle=False)
        time.sleep(0.2)
        self.gate.set()
        self.idle()
        return self.claude.n - n

    def test_what_he_adds_while_a_step_runs_comes_before_the_next_one(self):
        for i, (words, early) in enumerate((("the subscribe one i mean", False), ("and the subscribe button too", True))):
            if i:
                self.setUp()
            self.running()
            self.assertLessEqual(self.adds(words, [("click", {"id": "e1"})], early=early), 3, words)
            self.assertEqual(self.fake.clicked, ["e1"], words)       # was e2, e1: the wrong one and then his
            self.assertEqual(len([x for x in self.fake.log if x[0] == "scroll"]), 1, words)      # what is done stays done
            self.assertIn(cb.ADDED[:30], json.dumps(self.claude.requests[-1]["messages"]))

    def test_words_handed_to_it_by_claude_come_before_the_next_step_too(self):
        self.running()
        self.assertLessEqual(self.adds("the subscribe one i mean", [("join_running", {})]), 3)
        self.assertEqual(self.fake.clicked, ["e1"])

    def test_talk_a_question_and_another_order_change_nothing_of_it(self):
        for i, (words, asked) in enumerate((("the blue shirt suits you", ("not_for_me", {})), ("what is the capital of france", ("say", {"text": "Paris."})),
                                            ("show my mail tab", ("switch", {"id": "t2"})))):
            if i:
                self.setUp()
            self.running()
            self.adds(words, [asked])
            self.assertEqual(self.fake.clicked, ["e2"], words)

    def test_the_steps_of_an_order_wait_once_for_what_he_may_add(self):
        """Talk in the room goes on: one step after the other waited 3 s for it, twice each (review, 25 Dec 2026)."""
        self.running()
        c = self.app.control
        c.cfg["more_s"] = 0.3
        run, u = c.running, types.SimpleNamespace(speech_at=1, stop_only=False, partial="and the weather was lovely", at=time.monotonic())
        with mock.patch.object(c.floor, "open", lambda *a: [u]), mock.patch.object(c.session, "adds_to", lambda *a: True), \
                mock.patch.object(c.session, "added", lambda *a: None):
            t = time.monotonic()
            for _ in range(4):
                c._adding(run)
            took = time.monotonic() - t
        self.gate.set()
        self.idle()
        self.assertGreater(took, 0.25)
        self.assertLess(took, 0.7)

    def test_while_a_message_goes_out_nothing_is_added_to_it(self):
        for soft in (True, False):                   # False: as if this very step were the one that sends
            self.setUp()
            with mock.patch.object(cb.Conversation, "_soft", lambda *a, soft=soft: soft):
                self.running()                       # the step is under way
                self.assertEqual(self.app.control.session.current.job.fixed, not soft)
                self.gate.set()
                self.idle()

    def test_after_something_went_out_it_is_the_next_order(self):
        c, said = cb.Conversation.__new__(cb.Conversation), Said("press it")
        c._wishes, c._called = {}, {}
        for leads in ("sends", "buys", "deletes", "access", "installs", "joins", "unsure"):
            said.leads_to = leads
            self.assertFalse(c._soft("click", {"id": "e2"}, Done(True, "Clicked."), said, 1), leads)
        said.leads_to = "opens"
        self.assertTrue(c._soft("click", {"id": "e2"}, Done(True, "Clicked."), said, 1))
        self.assertTrue(c._soft("scroll", {}, Done(True, ""), said, 1))
        for name, args in (("ai_ask", {}), ("add_task", {}), ("delete_files", {}), ("type_text", {"text": "hi", "enter": True}), ("press_keys", {"keys": "delete"})):
            self.assertFalse(c._soft(name, args, Done(True, ""), said, 1), name)
        self.running()
        self.app.control.session.current.job.fixed = True
        self.adds("the subscribe one i mean", [("click", {"id": "e1"})])
        self.assertEqual(self.fake.clicked, ["e2", "e1"])

    def test_wait_holds_the_next_step_until_his_last_word(self):
        self.running()
        self.live("wait")
        self.gate.set()
        time.sleep(0.4)
        self.assertEqual(self.fake.clicked, [])          # held, not cancelled
        self.assertIsNotNone(self.app.control.running)
        self.claude.replies["wait what is the time"] = [SAY]
        self.say("wait what is the time")                # it was only a question
        self.idle()
        self.assertEqual(self.fake.clicked, ["e2"])

    def test_wait_alone_stops_it(self):
        self.running()
        self.live("stop")
        self.gate.set()
        self.say("stop")
        self.idle()
        self.assertEqual(self.fake.clicked, [])

    def test_a_forgotten_hold_ends_by_itself(self):
        with mock.patch.object(control_floor, "TALK_S", 0.3):
            self.running()
            self.live("no")
            self.gate.set()
            self.until(lambda: self.fake.clicked == ["e2"], "the next step")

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


class Order(TalkBase):
    """What is undone, taken up again and remembered, and in which order."""

    def setUp(self):
        super().setUp()
        self.lis.voice.cfg, self.lis.voice.enrolled = {"enabled": False}, False
        self.gate, self.inside = threading.Event(), threading.Event()
        self.addCleanup(self.gate.set)
        real = self.hands._t_scroll

        def slow(a):
            self.inside.set()
            self.gate.wait(WAIT)
            return real(a)
        self.hands._t_scroll = slow

    def test_undo_never_reaches_past_a_step_without_a_way_back(self):
        self.gate.set()
        self.begin()
        self.tell("sound at thirty please", [("volume", {"level": 30})])
        self.tell("scroll a bit now", [("scroll", {})])
        self.tell("undo that now", [("undo", {})], [("say", {"text": "That can't be undone."})])
        self.assertEqual(self.fake.level, 30)
        self.assertEqual(self.box.up, "That can't be undone.")

    def test_undo_after_the_instant_lane(self):
        self.gate.set()
        self.begin()
        self.tell("open paint for a bit now", opens("paint"))
        self.talk.conv.noted(Done(True, "Volume 30", undo=lambda: Done(True, "back")))
        self.tell("undo that now", [("undo", {})])
        self.assertTrue(any("paint" in w.title.lower() for w in self.world.snapshot().windows))

    def start_slow(self):
        self.begin()
        self.claude.replies["scroll down and click next"] = [
            [("scroll", {}), ("click", {"id": "e2"})]]
        self.say("scroll down and click next", settle=False)
        self.assertTrue(self.inside.wait(WAIT))

    def test_carry_on_takes_up_what_he_stopped_before_the_queue(self):
        self.start_slow()
        self.claude.replies["show my mail tab"] = [[("switch", {"id": "t2"})]]
        self.say("show my mail tab", settle=False)
        self.until(lambda: self.app.control.session.waiting, "the queue")
        self.say("wait", settle=False)
        self.gate.set()
        self.until(lambda: self.app.control.running is None, "the stop")
        self.assertEqual((self.fake.clicked, self.world.snapshot().showing), ([], "t3"))
        self.claude.replies["ok carry on"] = [[("click", {"id": "e2"})]]
        self.say("ok carry on")
        self.until(lambda: self.world.snapshot().showing == "t2", "the queue")
        self.idle()     # the tab shows before its request is stored: on a loaded machine the list was one short
        self.assertEqual(self.fake.clicked, ["e2"])
        self.assertEqual([t[0]["content"][0]["text"].split("\n")[0] for t in self.talk.conv.turns],
                         ["scroll down and click next", "ok carry on", "show my mail tab"])

    def test_what_he_gave_up_is_not_taken_up(self):
        self.start_slow()
        self.claude.replies["show my mail tab"] = [[("switch", {"id": "t2"})]]
        self.say("show my mail tab", settle=False)
        self.until(lambda: self.app.control.session.waiting, "the queue")
        showing = self.world.snapshot().showing
        self.say("cancel it", settle=False)
        # Changed 22 Dec 2026 (sixth review): a cancel that names nothing of its own ends the queue too. It used
        # to wait for "continue".
        self.gate.set()
        self.until(lambda: self.app.control.running is None, "the stop")
        self.assertEqual(self.app.control.session.waiting, [])
        self.say("continue")
        self.idle()
        self.assertEqual((self.fake.clicked, self.world.snapshot().showing), ([], showing))

    def test_done_beside_another_it_is_remembered_after_it(self):
        self.start_slow()
        self.claude.replies["and make it louder a bit"] = [[("volume", {"level": 70})]]
        self.say("and make it louder a bit", settle=False)
        self.until(lambda: self.fake.level == 70, "the volume")
        self.gate.set()
        self.idle()
        past = [t[0]["content"][0]["text"] for t in self.talk.conv.turns]
        self.assertEqual(past, ["scroll down and click next", "and make it louder a bit"])

    def test_each_order_has_its_own_times(self):
        """When Claude was asked, its first call and its steps: in the record of the order itself, also of one that is
        done beside another (jarvis.timing, 25 Dec 2026: the records had no Claude marks for control mode)."""
        rows = []
        timing.enable({}, path=self.dir / "timing.jsonl", sink=rows.append)
        self.addCleanup(timing.disable)
        self.start_slow()
        self.claude.replies["and make it louder a bit"] = [[("volume", {"level": 70})]]
        self.say("and make it louder a bit", settle=False)
        self.until(lambda: rows, "the record of the one beside it")
        self.gate.set()
        self.idle()
        self.until(lambda: len(rows) >= 2, "both records")
        side, main = rows[0], rows[1]
        for r in (side, main):
            ms = r["ms"]
            self.assertEqual((r["lane"], speed_report.route(r)), ("talk", "talk"))
            self.assertLessEqual(ms["asked"], ms["tool"])
            self.assertLessEqual(ms["tool"], ms["dispatch"])
            self.assertLessEqual(ms["usable"], ms["dispatch"])
            self.assertLessEqual(ms["dispatch"], ms["done"])
            self.assertLessEqual(ms["done"], ms["end_all"])
        self.assertGreaterEqual(main["asks"], 2)
        self.assertLess(main["ms"]["asked"], main["ms"]["done"])
        self.assertNotIn("louder", json.dumps(rows))     # numbers only

    def test_one_that_waited_is_asked_once(self):
        flights, real = [], cb.Conversation.ahead
        self.start_slow()
        self.claude.replies["show my mail tab"] = [[("switch", {"id": "t2"})]]
        with mock.patch.object(cb.Conversation, "ahead", lambda c, *a, **kw: (
                flights.append(real(c, *a, **kw)), flights[-1])[1]):
            self.say("show my mail tab", settle=False)
            self.until(lambda: flights and flights[-1].finished.is_set(), "the whole early answer")
        self.assertEqual(self.claude.n, 2)
        self.gate.set()
        self.idle()
        self.until(lambda: self.world.snapshot().showing == "t2", "the mail tab")
        self.assertEqual(self.claude.n, 3)       # the third: whether that was all of the one that ran

    def test_what_leans_on_the_running_one_is_asked_again(self):
        conv = cb.Conversation(Script(), [], None)
        f = types.SimpleNamespace(finished=threading.Event(), names={}, got=[cb.Call("a", "say", {})])
        f.finished.set()
        conv.world = types.SimpleNamespace(snapshot=lambda: types.SimpleNamespace(
            windows=[types.SimpleNamespace(id="w1", title="A")], tabs=[]))
        self.assertTrue(conv._stands(f, "show my mail tab"))
        self.assertFalse(conv._stands(f, "close it"))
        f.got = [cb.Call("a", "close", {"ids": ["w1"]})]
        f.names = {"w1": "B"}
        self.assertFalse(conv._stands(f, "close the paint window"))      # w1 is another page now

    def test_old_requests_leave_a_line(self):
        conv = cb.Conversation(Script(), [], None)
        for i in range(90):
            use = {"type": "tool_use", "id": f"u{i}", "name": "open", "input": {}}
            conv._store([
                {"role": "user", "content": [{"type": "text", "text": f"open number {i} " + "x" * 900}]},
                {"role": "assistant", "content": [use]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"u{i}",
                 "content": [{"type": "text", "text": f"Opened App{i} (w{i})."}]}]}], f"open {i}")
        text = conv.request(conv.words("hm"))["messages"][0]["content"][0]["text"]
        self.assertRegex(text, r"\d+ older requests are left out")
        self.assertRegex(text, r"Opened App\d+ \(w\d+\)")
        self.assertLess(len(text), 9000)

    def test_heard_over_sound_is_said_to_claude(self):
        w = cb.Conversation.words
        self.assertIn("PC played sound", w(Said("now click insert", sound=True))[0]["content"][0]["text"])
        self.assertNotIn("PC played", w(Said("now click insert", sound=True, wake=True))[0]["content"][0]["text"])


class Meanwhile(unittest.TestCase):
    """What he says while a longer request goes on is dealt with on its own: the longer one is
    told in one line what came of it."""

    def after(self, *steps, results=()):
        """The last block that the longer request sends once a side order was handled."""
        script = Script()
        script.replies.update({"read this": [[("look", {"next": []})],
                                             [("say", {"text": "It says no."})]],
                               "volume a little down": list(steps)})
        side = Acts(*results)

        class Part(Acts):
            def run(self, name, args, said, cancel):
                if str(said) == "read this":
                    try:
                        conv.turn(Said("volume a little down"))
                    except cb.ClaudeDown:
                        pass
                    return Done(True, "page", untrusted=True)
                return side.run(name, args, said, cancel)
        self.conv = conv = cb.Conversation(script, [Part()])
        conv.turn(Said("read this"))
        mine = [r for r in script.requests if Script.said(r) == ("read this", 1)]
        self.assertEqual(len(mine), 1)
        return mine[0]["messages"][-1]["content"][-1]["text"]

    def test_done_not_done_and_asked(self):
        got = self.after([("press", {})], results=[Done(True, "Volume is 50 (was 60).")])
        self.assertRegex(got, r"<meanwhile>\n.*volume a little down.*done.*Volume is 50 \(was 60\)")
        got = self.after([("press", {})], [("say", {"text": "No sound here."})],
                         results=[Done(False, "There is <no> sound.")])
        self.assertRegex(got, r"volume a little down.*No sound here")
        got = self.after([("ask", {"question": "How far down?"})])
        self.assertRegex(got, r"volume a little down.*asked.*How far down\?")

    def test_claude_gone_for_it(self):
        def gone(req):
            raise ConnectionError("down")
        self.assertRegex(self.after(gone), r"volume a little down.*not done")

    def test_room_talk_is_not_told_and_nothing_stays_for_the_next_request(self):
        self.assertNotIn("meanwhile", self.after([("not_for_me", {})]))
        self.after([("press", {})])
        self.conv.turn(Said("read this"))
        self.conv.turn(Said("something else"))
        self.assertNotIn("<meanwhile>", json.dumps(self.conv.wire.requests[-1]["messages"]))

    def test_one_still_under_way_is_told_too(self):
        conv = cb.Conversation(Script(), [Acts()])
        conv._active = {1: "read this", 2: "volume <down>"}
        text = conv.request(conv.words("read this"), seq=1)["messages"][-1]["content"][-1]["text"]
        self.assertRegex(text, r"volume .down.*being done")
        self.assertNotIn("<down>", text)


class AnswersHim(unittest.TestCase):
    """After a reading he gets the answer, never a remark on how the work goes."""
    REMARK = "No new words from him, the results above are for the last request. Nothing more to do."

    def turn(self, *steps):
        self.script = Script()
        self.script.replies["what was the sample size"] = list(steps)
        self.conv = cb.Conversation(self.script, [Acts()])
        return self.conv.turn(Said("what was the sample size"))

    def text(self, words, then=None):
        """Claude writes plain words, without a tool; then: what it does when asked again."""
        def step(req):
            if then and cb.FOR_HIM in json.dumps(req["messages"][-1]):
                return then
            self.script.text = words
            return []
        return step

    def setUp(self):
        real = Script.send

        def send(script, req, emit, stopped):
            script.text = ""
            stop, usage, _ = real(script, req, emit, stopped)
            return ("end_turn" if script.text else stop), usage, script.text
        p = mock.patch.object(Script, "send", send)
        p.start()
        self.addCleanup(p.stop)

    LOOK = [("look", {"next": []})]

    def test_results_come_with_the_request_they_are_for(self):
        self.turn(self.LOOK, [("say", {"text": "142."})])
        last = self.script.requests[-1]["messages"][-1]["content"][-1]["text"]
        self.assertIn('"what was the sample size"', last)

    def test_a_remark_is_dropped_and_he_gets_the_answer(self):
        answer = [("say", {"text": "The sample size is 142."})]
        for remark in (self.text(self.REMARK, answer), [("say", {"text": self.REMARK})]):
            out = self.turn(self.LOOK, remark, answer)
            self.assertEqual((out.kind, out.text), ("said", "The sample size is 142."))
            self.assertEqual(self.script.n, 3)
            self.assertEqual(self.conv.shown, ["The sample size is 142."])

    def test_twice_a_remark_is_never_shown(self):
        for remark in (self.text(self.REMARK), [("say", {"text": self.REMARK})]):
            out = self.turn(self.LOOK, remark, remark)
            self.assertEqual((out.kind, self.script.n), ("failed", 3))
            self.assertNotIn("new words", out.text)
            self.assertTrue(out.text)

    def test_after_a_step_only_it_is_simply_done(self):
        out = self.turn([("press", {}), ("look_again", {})], self.text(self.REMARK))
        self.assertEqual((out.kind, out.text, self.script.n), ("done", "Pressed.", 2))

    def test_real_answers_pass(self):
        for t in ("The search results show three phones.", "You have two friend requests.",
                  "She asked for the results by Friday.", "There are no new messages from Meera.",
                  "His request was refused, the page says.",
                  "Nothing more to do on your list today.", "You have no new requests.",
                  "No new messages from him."):
            self.assertEqual(self.turn(self.LOOK, [("say", {"text": t})]).text, t)


class LastOrder(TalkBase):
    """What one order did belongs together: "it" right after it is all of that."""

    settings = {"switches": "old"}               # the block <last_order>, for when the ledger is switched off

    def block(self):
        """What the newest question to Claude said about his last order."""
        text = self.claude.requests[-1]["messages"][-1]["content"][-1]["text"]
        return text.partition("<last_order>")[2].partition("</last_order>")[0]

    def titles_of(self, *words):
        return [w for w in words if any(w in x.title.lower() or w in x.app.lower()
                                        for x in self.world.snapshot().windows)]

    def test_two_opened_one_after_the_other_are_one_it(self):
        self.begin()
        self.tell("get the calculator and paint up", [*opens("calculator"), *opens("paint")])
        both = [self.new("calculator"), self.new("paint")]
        self.tell("close it", closes(*both))
        for i in both:
            self.assertIn(i, self.block())
        self.assertIn("get the calculator and paint up", self.block())
        self.assertIsNone(self.box.up)                    # not asked: they are what he means
        self.assertEqual(self.titles_of("calculator", "paint"), [])

    def test_talk_and_sound_in_between_dont_change_it(self):
        self.begin()
        self.tell("get the calculator and paint up", opens("calculator", "paint"))
        self.tell("sound at thirty please", [("volume", {"level": 30})])
        self.tell("what is seven times six", SAY)
        self.assertRegex(self.block(), r"[Cc]alculator.*[Pp]aint")

    def test_one_that_is_gone_or_a_newer_order_replaces_it(self):
        self.begin()
        self.tell("get the calculator and paint up", opens("calculator", "paint"))
        paint = self.new("paint")
        self.tell("close the paint one", closes(paint))
        self.tell("what is seven times six", SAY)
        self.assertNotIn(paint, self.block())
        self.assertRegex(self.block(), "[Cc]alculator")
        self.tell("show the mail tab now", [("switch", {"id": "t1"}), ("switch", {"id": "t2"})])
        self.tell("what is seven times six", SAY)
        self.assertIn("t2", self.block())                 # where it ended, not all it passed
        self.assertNotIn("t1", self.block())

    def test_one_alone_is_still_one(self):
        self.begin()
        self.tell("get the calculator up", opens("calculator"))
        self.tell("get paint up", opens("paint"))
        calc, paint = self.new("calculator"), self.new("paint")
        self.tell("close it", closes(paint))
        self.assertNotIn(calc, self.block())
        self.assertEqual(self.titles_of("calculator", "paint"), ["calculator"])


class UndoInACorrection(TalkBase):
    """"No no, the other one": what he asks for now is done, whatever becomes of the undo."""

    def correct(self, stop_after=1):
        """The mail tab is switched to and the request is then stopped; he wanted the first one."""
        conv, cancel = self.talk.conv, threading.Event()
        steps = [("switch", {"id": "t2"}), ("press_keys", {"keys": "end"})]

        def first(req):
            if not stop_after:
                cancel.set()
            return steps
        real = self.hands._t_press_keys
        self.hands._t_press_keys = lambda a: (cancel.set(), real(a))[1]
        self.claude.replies.update({
            "the mail tab": [first],
            "no no the first one": [[("stop_running", {}), ("undo", {}), ("switch", {"id": "t1"})]]})
        conv.turn(Said("the mail tab"), cancel=cancel)
        n = self.claude.n
        out = conv.turn(Said("no no the first one"))
        self.assertEqual(self.world.snapshot().showing, "t1")
        self.assertEqual(self.claude.n - n, 1)            # and Claude isn't asked again for it
        return out, json.dumps(conv.turns[-1])

    def test_a_cancelled_run_doesnt_stop_its_own_undo(self):
        self.begin()
        self.talk.conv.turn(Said("nothing"))
        self.claude.replies["the mail tab"] = [[("switch", {"id": "t2"})]]
        cancel = threading.Event()
        self.talk.conv.turn(Said("the mail tab"), cancel=cancel)
        cancel.set()                                       # stopped just after its last step
        self.claude.replies["back"] = [[("undo", {})]]
        self.assertEqual(self.talk.conv.turn(Said("back")).kind, "done")
        self.assertEqual(self.world.snapshot().showing, "t3")

    def test_stopped_before_it_did_anything_there_is_nothing_to_take_back(self):
        self.begin()
        self.tell("sound at thirty please", [("volume", {"level": 30})])
        out, turn = self.correct(stop_after=0)
        self.assertEqual(self.fake.level, 30)              # an older order is not touched
        self.assertIn("othing to take back", turn)
        self.assertNotIn("is_error", turn)
        self.assertNotIn("take back", out.text)            # he only reads what was done

    def test_a_failed_undo_says_why_and_blocks_nothing(self):
        from jarvis.control_world import Problem
        self.begin()

        def gone():
            raise Problem("What was in front before is not open any more.")
        real = self.talk.conv.noted
        with mock.patch.object(self.talk.conv, "noted", lambda d, *a, **k: (
                setattr(d, "undo", gone if d.undo else None), real(d, *a, **k))[1]):
            self.hands._t_press_keys = lambda a: Done(False, "Stopped.")
            _, turn = self.correct()
        self.assertIn("What was in front before is not open any more.", turn)
        self.assertNotIn("may or may not", turn)

    def test_a_failed_undo_alone_goes_back_to_claude(self):
        self.begin()
        self.tell("undo that now", [("undo", {}), ("say", {"text": "Taken back."})],
                  [("say", {"text": "There was nothing to undo."})])
        self.assertEqual(self.box.up, "There was nothing to undo.")


class Shown(unittest.TestCase):
    def test_the_parts_know_what_he_was_shown_until_the_mode_ends(self):
        got = []

        class Part(Acts):
            def run(self, name, args, said, cancel):
                got.append(said.shown)
                return super().run(name, args, said, cancel)
        script = Script()
        script.replies.update({"the rate": [[("say", {"text": "The rate is 12 percent."})]],
                               "note that": [[("press", {})]]})
        conv = cb.Conversation(script, [Part()])
        for words in ("the rate", "note that"):
            conv.turn(Said(words))
        conv.clear()
        conv.turn(Said("note that"))
        self.assertEqual(got, [("The rate is 12 percent.",), ()])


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

    def test_the_reason_and_no_words(self):
        self.begin()
        self.talk.last_at = -1e9                         # long after his last request
        got = self.lines(lambda: self.say("my brother forgot the umbrella again"))
        mine = [x for x in got if "not taken" in x]
        self.assertEqual(len(mine), 1, got)
        self.assertRegex(mine[0], r"\(6 words, [\d.]+ s, PC sound off\)")
        for word in ("brother", "umbrella", "forgot"):
            self.assertNotIn(word, " ".join(got).lower())
        self.assertEqual(self.claude.n, 0)

    def test_over_sound_it_says_so_once(self):
        self.begin()
        self.pc.is_playing = self.pc.media = True
        for _ in range(2):
            got = self.lines(lambda: self.say("open the downloads folder"))
        hints = [m for m in self.box.messages() if "Hey Jarvis" in m]
        self.assertEqual(len(hints), 1, self.box.messages())
        self.assertTrue(any("PC sound on" in x for x in got if "not taken" in x), got)
        self.assertEqual(self.claude.n, 0)
        self.assertNotIn("downloads", " ".join(got).lower())


class OnlySoundsForbidden(TalkBase):
    def test_his_words_dont_forbid_the_action_does(self):
        self.begin()
        self.tell("remind me to buy milk in half an hour", [("timer", {"do": "remind", "text": "buy milk",
                                                              "minutes": 30})])
        self.assertTrue(self.fake.timers_list)
        self.tell("should I buy this one or the one in the other tab",
                  [("look", {"what": "page", "next": ["switch"]})], [("switch", {"id": "t1"})],
                  [("look", {"what": "page", "next": ["switch"]})],
                  [("switch", {"id": "t3"}), ("say", {"text": "The other one."})])
        self.assertEqual((self.box.up, self.world.snapshot().showing), ("The other one.", "t3"))
        self.assertEqual([c[1] for c in self.box.of("answer")], ["The other one."])
        self.assertEqual(len([r for r in self.claude.requests if "should I buy" in
                              Script.said(r)[0]]), 4)    # the answer wasn't written twice

    def test_a_forbidden_feature_command_is_refused_where_it_is_given(self):
        self.app._extras_on = lambda: True
        old = ct.Old(self.app)
        with mock.patch.object(self.app, "_plan_for", side_effect=AssertionError("planned")):
            got = old.run("feature", {"command": "empty the recycle bin"}, Said("tidy up"), None)
        self.assertFalse(got.ok)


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
        self.assertEqual(self.talk.conv.turns, [])        # not_for_me is kept nowhere

    def test_room_talk_in_the_other_hearing_keeps_the_local_lanes_out(self):
        """25 Dec 2026: only the first hearing was asked."""
        self.begin()
        hit = ("press_keys", {"keys": "ctrl+t"})
        with mock.patch.object(self.talk, "_new_tab", return_value=hit) as lane:
            for alt in ("papa is sleeping", "khana laga do"):
                self.assertIsNone(self.talk.local("pause the video", alt), alt)
            lane.assert_not_called()
            for alt in (None, "", "pause the video"):
                self.assertEqual(self.talk.local("pause the video", alt), hit, alt)

    def test_an_order_with_a_reason_reaches_claude_and_nothing_acts_on_the_verb_alone(self):
        self.begin()
        for t in ("close it, I'm done with it", "make it louder, I can't hear",
                  "shut it tight or the cat gets in", "close it fast, the milk is boiling over"):
            self.assertTrue(ct.for_jarvis(t, True, control_live.judge), t)
            self.assertIsNone(self.talk.local(t, None), t)

    def test_the_first_words_after_opening_count(self):
        self.begin()
        self.tell("difference between ebit and ebitda", [("say", {"text": "Depreciation."})])
        self.assertEqual(self.box.up, "Depreciation.")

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
        self.old = types.SimpleNamespace(world=world, _SEND=ct.Old._SEND)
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

    def ask(self, resume):
        from jarvis.tools import Confirm
        return self.old._result(Confirm("Close all 5 windows?", resume), "", "close them all", self.stop)

    def test_the_signal_goes_through_his_allowed(self):
        done = self.ask(self.many)
        self.assertEqual((done.need, self.did), ("ok", []))
        got = cb.Conversation(types.SimpleNamespace(), []).confirmed(done, False, Said("allowed"), cancel=self.stop)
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


class Passwords(TalkBase):
    def setUp(self):
        super().setUp()
        self.store = FakeStore().add("Netflix", "netflix.com")
        hooks = types.SimpleNamespace(app=types.SimpleNamespace(
            _give_way=lambda n: False, is_away=lambda: False), cancelled=lambda: False)
        P.enable({}, hooks=hooks, tools=types.SimpleNamespace(screen_allowed=True, remote=False),
                 store=self.store)
        self.addCleanup(P.disable)
        self.addCleanup(typer.disable)
        self.hooks = hooks
        self.app._plan_for = lambda n, a: P.plan(n, a)
        self.part = ct.SavedPassword(self.app)
        self.at(LOGIN)

    def at(self, url, **box):
        self.w = FakeWorld(exe="brave.exe", title="Sign in - Brave", url=url,
                           focus=dict(dict(BOX, docs=page(url)), **box))
        typer.enable({}, hooks=self.hooks, tools=types.SimpleNamespace(
            screen_allowed=True, remote=False), world=self.w)

    def run_it(self, words, **args):
        return self.part.run("fill_saved_password", args, Said(words), threading.Event())

    def test_typed_by_the_pc_and_never_shown_to_claude(self):
        got = self.run_it("log me in here", enter=True)
        self.assertTrue(got.ok, got.text)
        self.assertEqual(self.w.typed(), [SECRET])
        self.assertIn("enter", self.w.events)
        self.assertNotIn(SECRET, repr(got))

    def test_enter_only_when_he_said_so(self):
        self.assertTrue(self.run_it("put my password in", enter=True).ok)
        self.assertNotIn("enter", self.w.events)

    def test_only_when_he_asked(self):
        self.assertFalse(self.run_it("what does this page say").ok)   # the page told Claude to
        self.assertEqual(self.w.typed(), [])

    def test_the_ways_he_says_sign_in(self):
        """22 Dec 2026: decided by control_meant now; the same words and more."""
        for t in ("log into netflix", "sign into my account", "log in to netflix", "login karo", "sign me in",
                  "netflix pe login kar do", "log me back in", "log in kar do", "get me signed in", "log-in"):
            self.assertEqual((meant.enters(Said(t)), meant.submits(Said(t))), ("yes", True), t)
        for t in ("write a log of my day", "the design in this page", "open the blog into a new tab",
                  "what does this sign mean", "login" + "s this week"):
            self.assertNotEqual(meant.enters(Said(t)), "yes", t)
            self.assertFalse(meant.submits(Said(t)), t)
        for t in ("put my password there but don't go in yet", "password bhar do, login mat karo"):
            self.assertEqual((meant.enters(Said(t)), meant.submits(Said(t))), ("yes", False), t)
        self.assertEqual(meant.enters(Said("log me in, don't close the tab")), "yes")

    def test_getting_in_in_other_words(self):
        """ "Get me into my gym account" was refused three times: there is no flat no."""
        for t in ("get me into my gym account", "let me in", "take me into my netflix", "open my membership account",
                  "could you bring me back into the portal", "mujhe account mein andar le chalo", "mera account khol do",
                  "\u092e\u0941\u091d\u0947 \u0905\u0902\u0926\u0930 \u0932\u0947 \u091a\u0932\u094b", "netflix kholo"):
            self.at(LOGIN)
            got = self.run_it(t, enter=True)
            self.assertTrue(got.ok, (t, got.text))
            self.assertEqual(self.w.typed(), [SECRET], t)
            self.assertIn("enter", self.w.events)

    def test_not_for_a_question_or_another_thing_to_do(self):
        for t in ("what does this page say", "how do I log in here", "play some jazz", "close this window",
                  "don't sign me in", "ye page kya hai", "tell Rohan I'm late"):
            self.at(LOGIN)
            got = self.run_it(t, enter=True)
            self.assertEqual((got.ok, got.ask, self.w.typed()), (False, "", []), t)
            self.assertNotIn("say", got.text)

    def test_asked_once_when_it_is_not_clear(self):
        said = Said("sort out my plan")
        got = self.part.run("fill_saved_password", {}, said, threading.Event())
        self.assertEqual((got.ask, got.need, got.step.easy, self.w.typed()),
                         ("Sign in to Netflix with your saved password?", "ok", "do", []))
        self.assertFalse(ct.allow.ahead_counts(got, Said("sort out my plan, allowed", allowed=True), -1e9))
        self.assertEqual(self.part.run("fill_saved_password", {}, said, threading.Event()).ask, "")
        self.assertTrue(got.go().ok)
        self.assertEqual((self.w.typed(), "enter" in self.w.events), ([SECRET], True))

    def test_the_same_words_later_are_a_new_order(self):
        """An unanswered question is asked again, and an old yes is over; within one order it is asked once."""
        def run(at, words="sort out my plan", request=""):
            return self.part.run("fill_saved_password", {}, Said(words, at=at, request=request), threading.Event())
        first = run(100.0)
        self.assertEqual([bool(first.ask), run(100.0).ask, run(5000.0).ask], [True, "", first.ask])
        self.assertTrue(run(9000.0).go().ok)                     # his yes to this one ...
        self.assertEqual(self.w.typed(), [SECRET])
        self.assertEqual(run(0.0, cb.GO_ON, "sort out my plan").ask, "")       # ... and what goes on after it
        self.at(LOGIN)
        later = run(12000.0)
        self.assertEqual((later.ask, self.w.typed()), (first.ask, []))

    def test_a_page_he_did_not_have_in_front(self):
        """A page may send Claude to another site: his order was for the one he saw."""
        for words, asked in (("sign me in", True), ("log me into netflix", False)):
            self.at(LOGIN)
            got = self.part.run("fill_saved_password", {}, Said(words, moved=lambda: True), threading.Event())
            self.assertEqual((bool(got.ask), self.w.typed()), (asked, [] if asked else [SECRET]), words)

    def test_the_question_does_not_loosen_the_checks(self):
        for url in ("https://netflix.com.evil.example/login", "http://netflix.com/login"):
            self.at(LOGIN)
            self.part._whether = []
            got = self.run_it("sort out my plan")
            self.at(url)                                 # the page changed before his yes
            self.assertFalse(got.go().ok)
            self.assertEqual(self.w.typed(), [], url)
            self.assertNotIn("Sign in to", self.run_it("fix my plan").ask)

    def test_none_saved_is_his_to_type(self):
        self.at("https://bank.example/login")
        got = self.run_it("log into my bank")
        self.assertEqual((got.need, got.step.kind), ("him", "C"))
        self.assertEqual(self.w.typed(), [])

    def test_another_site_and_none_saved(self):
        self.at("https://netflix.com.evil.example/login")
        line = "This is netflix.com.evil.example, your password is saved for netflix.com. I did not fill it in."
        for args in ({"name": "Netflix"}, {}):           # the coordinator's ruling, 22 Dec: both addresses
            got = self.run_it("sign me in", **args)
            self.assertEqual((got.ask, got.need, got.ok, self.w.typed()), (line, "choice", False, []))
        self.at("https://shop.example/login")
        got = self.run_it("sign me in")
        self.assertIn("save a password", got.text)
        self.assertEqual((self.w.typed(), got.need), ([], "him"))
        self.assertEqual(self.run_it("sign me in", name="Shop").need, "ok")      # no such name: again without

    def test_a_page_that_looks_like_his(self):
        for host in ("netflix-login.co", "netf1ix.com", "nettflix.com", "my.net-flix.example", "xn--ntflix-bva.com"):
            self.at(f"https://{host}/login")
            got = self.run_it("sign me in")
            self.assertEqual((got.need, got.ask.split(",")[0]), ("choice", f"This is {host}"))
            self.assertIn("saved for netflix.com", got.ask)
        self.at("https://members.example/login")         # nothing alike, but he says which one
        self.assertIn("saved for netflix.com", self.run_it("log me into netflix").ask)

    def test_only_https_on_the_usual_port(self):
        """The safety review: the site was right, the way to it was not looked at."""
        for url, docs, ok in ((LOGIN, None, True), ("https://netflix.com:443/login", None, True),
                              ("netflix.com/login", page(LOGIN), True),                # the bar without https
                              ("netflix.com/login", page("http://netflix.com/login"), False),
                              ("netflix.com/login", page("https://netflix.com:8443/login"), False),
                              ("netflix.com:8443/login", page(LOGIN), False),
                              ("http://netflix.com/login", page(LOGIN), False), ("netflix.com/login", [], False)):
            self.at(url)
            if docs is not None:
                self.w.focus = dict(self.w.focus, docs=docs)
            got = self.run_it("sign me in")
            self.assertEqual((bool(self.w.typed()), got.ok, got.need), (ok, ok, "ok"), (url, docs))
        self.assertFalse(P.HTTPS_ONLY)                   # normal Jarvis is as it was

    def test_what_looks_alike(self):
        for a, b, want in (("hdfcbank-login.co", "hdfcbank.com", True), ("hdfcbamk.com", "hdfcbank.com", True),
                           ("sbi-kyc.in", "sbi.co.in", True), ("accounts.zoho.com", "accounts.google.com", False),
                           ("spoonswap.example", "flixhub.example", False), ("weather.com", "hdfcbank.com", False)):
            self.assertEqual(ct.alike(a, [b]), want, (a, b))

    def test_he_is_never_asked_to_type_it_there(self):
        at = types.SimpleNamespace(looking_at=lambda: "t1", get=lambda i: types.SimpleNamespace(title="Sign in"))
        self.part.world = types.SimpleNamespace(snapshot=lambda: at)
        self.assertEqual(self.part.no_turn(Said("x")), "")
        self.at("https://netflix-login.co/x")
        line = self.run_it("sign me in").ask
        for part_says in ("Type your password into the box", "Type the code"):    # Hands' own hand-over
            ask = Done(False, "he", ask=part_says, need="him")
            conv = cb.Conversation(types.SimpleNamespace(), [self.part])
            got = conv._by_him(ask, mock.Mock(), threading.Event(), Said("just let me in"))
            self.assertEqual((got.ask, got.ok), ("", False))
        yes, no = Said("yes that address is right"), Said("no close it")
        yes.asked = no.asked = line
        self.assertTrue(self.part.no_turn(no))
        self.assertEqual(self.part.no_turn(yes), "")
        yes.request = "sign me in. yes that address is right"
        got = self.part.run("fill_saved_password", {"name": "Netflix"}, yes, threading.Event())
        self.assertEqual((got.ask, self.w.typed()), ("", []))
        self.assertIn("he can type it himself", got.text)
        at.looking_at = lambda: "t2"                     # another page: as ever
        self.assertEqual(self.part.no_turn(Said("x")), "")

    def test_not_a_password_box(self):
        self.at(LOGIN, password=False)
        got = self.run_it("sign me in")
        self.assertEqual((got.ok, self.w.typed()), (False, []))
        self.assertIn("click", got.text)


if __name__ == "__main__":
    unittest.main()
