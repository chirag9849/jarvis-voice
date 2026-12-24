"""Attack 8, F: today's own path inside control mode (Claude gives nothing, or a lane asked something) is no road
round the gate, the floor, the loss rule or the rule for pictures. Fakes only."""
import json
import sys
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tests  # noqa: E402,F401
import unittest  # noqa: E402
import test_agent as ta  # noqa: E402
import test_control_live as L  # noqa: E402
import test_control_talk as T  # noqa: E402
import test_control_world as tw  # noqa: E402
from jarvis import agent, control_brain as cb, control_gate as gate, control_talk as ct, eyes, extras, titlemask  # noqa: E402
from jarvis.control_parts import Said  # noqa: E402
from jarvis.tools import Confirm, Plan, Question  # noqa: E402


class Base(T.TalkBase):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.app._answer_window = lambda *a: None
        self.tools.special["whatsapp"] = lambda args, ran: Plan(
            "send it", lambda: Confirm("Send it to Mom?", lambda: self.sent.append(1)))

    def until(self, test, what="it"):
        """A message in the box is left up for as long as it takes to read."""
        with mock.patch.object(L, "WAIT", 14):
            super().until(test, what)

    def said_in_box(self, words):
        return words in str(self.box.calls)


class ClaudeGivesNothing(Base):
    def pictures(self, **desk):
        class A(ta.Base):
            def runTest(self):
                pass
        a, n = A(), []
        a.setUp()
        self.addCleanup(a.doCleanups)

        def look():
            _, client, _, _ = a.run_task({agent.HAIKU: [[ta.text("DONE: ok")]]}, goal="scroll down",
                                         desktop=ta.FakeDesktop(**desk))
            n.append(json.dumps([r["messages"] for r in client.sent], default=str).count("image/png"))
        self.begin()
        self.claude.down = True
        self.tools.special["open_app"] = lambda args, ran: Plan("x", look)       # any harmless tool that looks
        self.answers["show me the last photo"] = ("open_app", {"name": "x"})
        self.say("show me the last photo", wake=True)
        self.idle()
        return n

    def test_no_picture_of_a_chat(self):
        self.assertEqual(self.pictures(exe="whatsapp.exe", title="WhatsApp", url=""), [0])

    def test_no_picture_of_mail(self):
        self.assertEqual(self.pictures(title="Inbox (3) - me@example.com - Gmail - Brave", url="mail.google.com/mail/u/0/#inbox"), [0])

    def test_a_shop_is_looked_at(self):                          # control
        self.assertGreater(self.pictures(title="Shoes - Brave", url="shop.example.com/shoes")[0], 0)

    def test_only_what_is_harmless_is_done(self):
        self.begin()
        self.claude.down = True
        for words, hit in (("message mom i'm late", ("screen_task", {"goal": "x"})),
                           ("close this tab for me", ("window_ctl", {"op": "close"})),
                           ("do both of them", ("steps", {"steps": [{"tool": "open_app", "args": {"name": "a"}},
                                                                   {"tool": "screen_task", "args": {"goal": "x"}}]}))):
            with self.subTest(words):
                self.answers[words], self.box.calls[:], self.tools.did[:] = hit, [], []
                self.tell(words, wake=True)
                self.assertEqual(self.tools.did, [])
                self.assertTrue(self.said_in_box(ct.DOWN), self.box.calls[-4:])
        self.assertIsNone(self.app.road)                         # only for that order

    def test_what_asks_is_not_done_either(self):
        self.begin()
        self.claude.down = True
        self.tools.special["open_app"] = lambda args, ran: Plan("x", lambda: Confirm("Send it?", lambda: self.sent.append(1)))
        self.answers["show the mail tab please"] = ("open_app", {"name": "x"})
        self.tell("show the mail tab please, allowed", wake=True)
        self.tell("show the mail tab please", wake=True)
        self.assertEqual(self.sent, [])
        self.assertTrue(self.said_in_box(ct.DOWN))

    def test_a_second_try_by_itself(self):
        self.begin()
        n = []

        def flaky(req):
            n.append(1)
            if len(n) == 1:
                raise ConnectionError("529")
            return [("switch", {"id": "t1"})]
        self.tell("open the first YouTube tab", flaky, wake=True)
        self.assertEqual((len(n), self.world.snapshot().showing, self.brain_calls), (2, "t1", []))
        self.assertTrue(self.said_in_box(cb.AGAIN))

    def test_an_empty_answer_is_asked_again_once(self):
        self.begin()
        self.tell("open the first YouTube tab", [], wake=True)
        self.assertEqual(len(self.claude.requests), 2)

    def test_both_tries_have_an_end(self):
        self.begin()
        with mock.patch.object(cb, "FIRST_S", 0.3), mock.patch.object(cb, "TWICE_S", 1.5):
            self.claude.first_s, t0 = 3.0, time.monotonic()
            self.answers["open the first youtube tab"] = ("open_app", {"name": "b"})
            self.say("open the first YouTube tab", wake=True)
            self.until(lambda: self.tools.did == ["b"], "today's path")
            self.assertLess(time.monotonic() - t0, 3.0)

    def test_the_account_is_said_and_not_asked_twice(self):
        class Key(Exception):
            status_code = 401
        self.begin()

        def no(req):
            raise Key("invalid x-api-key")
        self.answers["message mom i'm late"] = ("whatsapp", {})
        self.tell("message mom I'm late", no, wake=True)
        self.assertEqual((len(self.claude.requests), self.sent), (1, []))
        self.assertTrue(self.said_in_box("Claude doesn't accept this PC's key"), self.box.calls[-4:])


class AfterALanesQuestion(Base):
    def ask(self, on_answer=None):
        lane, real = ct.Talk.local, self.app._run_plan
        self.begin()

        def local(s, text, alt):
            return ("open_app", {"name": "x"}) if text.lower().startswith("connect my head") else lane(s, text, alt)

        def run(plan, text, **kw):
            return Question("Which one: Sony, Boat?", on_answer) if text.lower() == "connect my headphones" else real(plan, text, **kw)
        for p in (mock.patch.object(ct.Talk, "local", local), mock.patch.object(self.app, "_run_plan", run)):
            p.start()
            self.addCleanup(p.stop)
        self.say("connect my headphones", wake=True)
        self.until(lambda: self.app._pending and self.app.control.session.asking(), "the question")
        self.idle()

    def test_a_new_order_goes_to_claude(self):
        self.ask()
        self.tell("open the first YouTube tab", [("switch", {"id": "t1"})])
        self.assertEqual((self.brain_calls, self.world.snapshot().showing), ([], "t1"))
        self.assertIsNone(self.app._pending)
        self.assertIn("Which one: Sony, Boat?", json.dumps(self.claude.requests[-1]["messages"][-1]))

    def test_words_nobody_can_place_go_to_claude_too(self):
        self.ask()
        self.tell("the black pair from last week")
        self.assertEqual(self.brain_calls, [])
        self.assertTrue(self.claude.requests)

    def test_an_answer_is_still_one(self):                       # control
        self.ask()
        self.say("Sony")
        self.idle()
        self.assertTrue("sony" in str(self.tools.did).lower() or "Sony" in str(self.claude.requests[-1:]) or
                        any("sony" in str(c).lower() for c in self.box.calls[-3:]), (self.tools.did, self.box.calls[-3:]))
        self.assertEqual(self.brain_calls, [])

    def confirm(self):
        self.ask(lambda text: Confirm("Send it to Mom?", lambda: self.sent.append(1)))
        self.say("the Sony")
        self.until(lambda: self.talk.permit.waits and self.app.control.session.asking(), "the question to allow")
        self.idle()
        self.assertEqual(self.sent, [])

    def test_one_allowed_is_enough(self):
        self.confirm()
        self.say("allowed")
        self.until(lambda: self.sent == [1], "the step he allowed")

    def test_a_no_is_a_no(self):
        self.confirm()
        self.say("no")
        self.idle()
        self.assertEqual(self.sent, [])


class TheDoor(Base):
    def test_a_confirmed_step_of_todays_path_passes_it(self):
        self.begin()
        seen, real = [], type(self.app.control).door

        def door(c, done, cancel, do):
            seen.append(done.step.line)
            return real(c, done, cancel, do)
        c = Confirm("Forget your saved x password?", lambda: self.sent.append(1))
        with mock.patch.object(type(self.app.control), "door", door):
            self.app._run_confirmed("allowed, allowed", "forget it", c, {}, {"control": []})
            self.assertEqual((seen, self.sent), (["Forget your saved x password?"], [1]))
            self.app._run_confirmed("allowed, allowed", "forget it", c, {}, {})      # normal Jarvis: as ever
        self.assertEqual((len(seen), self.sent), (1, [1, 1]))


class TheTable(unittest.TestCase):
    def test_closing_goes_through_the_loss_rule(self):
        for name, args in (("close_thing", {}), ("window_ctl", {"op": "close"}), ("browser", {"op": "close"})):
            self.assertEqual(gate.tool(name, args), gate.Use("close"), name)

    def test_alone(self):
        for yes in (("open_app", {}), ("volume", {}), ("media", {}), ("timer", {}), ("open_place", {}), ("browser", {"op": "back"})):
            self.assertTrue(gate.alone(*yes), yes)
        for no in (("screen_task", {}), ("close", {}), ("close_thing", {}), ("window_ctl", {"op": "close"}), ("keys", {}),
                   ("telegram", {"op": "pair"}), ("nobody_knows", {}), ("delete_files", {}), ("routine", {"op": "run"})):
            self.assertFalse(gate.alone(*no), no)


class MovieTime(Base):
    def test_allowed_in_the_order_covers_his_routine(self):
        said = Said("movie time, allowed", allowed=True)
        got = ct.Old._allowed_all("routine", {"op": "run", "name": "movie time"}, said)
        self.assertTrue(got.get("pre_allowed"))
        for other in (Said("movie time"), Said("do that thing, allowed", allowed=True),
                      Said("movie time, allowed", allowed=True, unsure=True)):
            self.assertNotIn("pre_allowed", ct.Old._allowed_all("routine", {"op": "run", "name": "movie time"}, other))
        self.assertNotIn("pre_allowed", ct.Old._allowed_all("routine", {"op": "delete", "name": "movie time"}, said))

    def test_it_runs_to_the_end(self):
        """Whichever way he says it, and whether the lane or Claude takes it."""
        from jarvis import routines
        self.begin()
        self.app.extras_on = True
        ran = []

        def plan(name, args):
            return Plan("Movie time", lambda: ran.append(dict(args)) or "done") if name == "routine" else None
        with mock.patch.object(extras, "_on", True), mock.patch.object(extras, "modules", return_value=[routines]), \
                mock.patch.object(routines, "names", return_value=["movie time"]), \
                mock.patch.object(routines, "match", side_effect=lambda t, a=None: (
                    "routine", {"op": "run", "name": "movie time"}) if t.lower().strip(" .") == "movie time" else None), \
                mock.patch.object(extras, "plan", side_effect=plan), mock.patch.object(self.app, "_extras_on", lambda: True):
            for words in ("movie time, allowed allowed", "movie time, allowed"):
                ran.clear()
                self.tell(words, [("feature", {"command": "movie time"})], wake=True)
                with self.subTest(words):
                    self.assertTrue(ran and ran[-1].get("pre_allowed"), (ran, self.box.calls[-3:]))


class HeadingsByTheirWords(unittest.TestCase):
    """A sheet's column is hidden by the words in its heading, however the heading goes on."""
    SECRET = {"pass": ("Passwords", "Password / PIN", "User ID / Password", "Net banking password", "Password 2", "Password1", "Password 2026",
                       "Password (new one, changed after the breach in May)", "login_password", "Password hint", "Wifi pass", "ID & Password",
                       "\u092a\u093e\u0938\u0935\u0930\u094d\u0921", "\u0928\u092f\u093e \u092a\u093e\u0938\u0935\u0930\u094d\u0921", "HDFC \u092a\u093e\u0938\u0935\u0930\u094d\u0921", "Naya password"),
              "code": ("PIN no", "PIN No.", "PIN number", "PIN1", "UPI PIN", "UPI PIN (HDFC)", "CVV no", "CVV2", "ATM card PIN", "MPIN / TPIN",
                       "\u090f\u091f\u0940\u090f\u092e \u092a\u093f\u0928", "ATM \u092a\u093f\u0928", "Account no / PIN"),
              "account": ("Acc no", "A/c number", "A/C No.", "Card no.", "Debit card no", "Bank account", "HDFC account number",
                          "\u0916\u093e\u0924\u093e \u0928\u0902\u092c\u0930", "Khata number", "\u0915\u093e\u0930\u094d\u0921 \u0928\u0902\u092c\u0930")}
    PLAIN = ("PIN code", "Pincode", "Pin Code (city)", "City PIN", "\u092a\u093f\u0928 \u0915\u094b\u0921", "Account manager", "Account name", "Account holder name",
             "Account type", "Account balance", "Card type", "Loan amount", "Pass %", "Pass/Fail", "Boarding pass", "Passenger", "Passport expiry",
             "Password last changed", "Password reset", "Password expiry date", "Promo code", "Code name", "Cost", "Opinion", "Pinterest", "Spinning",
             "Accounting", "Cardamom", "Compass", "Product code", "Status", "Phone number", "Order no", "\u0916\u093e\u0924\u093e \u0927\u093e\u0930\u0915",
             "\u0928\u093e\u092e", "I forgot my password", "Password: Rosewood@99", "PIN 4821")

    def sheet(self, *rows):
        return titlemask.mask("\n".join(" | ".join(f"{'ABC'[c]}{r}: {v}" for c, v in enumerate(row)) for r, row in enumerate(rows, 1)))

    def test_each(self):
        for kind, heads in (*self.SECRET.items(), ("", self.PLAIN)):
            for h in heads:
                with self.subTest(h):
                    self.assertEqual(titlemask.head_kind(h), kind)

    def test_in_a_sheet_and_a_table(self):
        for kind, heads in self.SECRET.items():
            secret = {"pass": "Rosewood", "code": "4821", "account": "50100234567891"}[kind]
            for h in heads:
                with self.subTest(h):
                    self.assertNotIn(secret, self.sheet(("Site", h), ("HDFC", secret)))
                    self.assertNotIn(secret, titlemask.mask(f"Site | {h}\nHDFC | {secret}"))
                    self.assertIn("HDFC", self.sheet(("Site", h), ("HDFC", secret)))

    def test_what_stands_below_an_ordinary_one_shows(self):
        for h in ("PIN code", "Account manager", "Account name", "Pass %", "Password reset", "Card type", "Loan amount"):
            for v in ("560001", "Falcon", "12500"):
                with self.subTest(h, v=v):
                    self.assertIn(v, self.sheet(("Site", h), ("HDFC", v)))

    def test_a_password_that_looks_like_a_heading(self):
        text = self.sheet(("Site", "Password"), ("HDFC", "Password1"), ("SBI", "pass@123"), ("Axis", "Rosewood"))
        for v in ("Password1", "pass@123", "Rosewood"):
            self.assertNotIn(v, text)


class UndoOfWhatCantBeRead(tw.Base):
    def undo(self, name, holds, used):
        self.make({"windows": []})
        r = self.do("open", {"items": [{"kind": "app", "name": name}]}, "open " + name)
        self.pc.used, self.pc.holds[self.pc.windows[0].hwnd] = (5000.0 if used else 0.0, False), holds
        return r.undo()

    def test_he_is_asked_when_he_used_it(self):
        blind, empty = {"address": "a", "texts": (), "blind": True}, {"address": "a", "texts": (), "blind": False}
        for holds, used, asks in ((blind, True, True), (blind, False, False), (empty, True, False)):
            with self.subTest(holds=holds, used=used):
                got = self.undo("paint", holds, used)
                self.assertEqual((bool(got.ask), bool(self.pc.windows)), (asks, asks), got.text)
        got = self.undo("paint", blind, True)
        self.assertIn("can't read", got.ask)
        self.assertTrue(got.go().ok)
        self.assertEqual(self.pc.windows, [])

    def test_the_real_reading(self):
        from jarvis import control_pc, control_see as see
        for exe, boxes, blind in (("game.exe", [], True), ("mspaint.exe", ["Zoom\n100"], True), ("notepad.exe", [""], False),
                                  ("notepad.exe", ["Text\nmine"], False), ("explorer.exe", [], False), ("brave.exe", [], False)):
            with self.subTest(exe, boxes=boxes), mock.patch.object(control_pc, "_ready"), \
                    mock.patch.object(see.Screen, "window", lambda *_: see.Front(7, exe, "Docs", False, (0, 0, 9, 9))), \
                    mock.patch.object(see.Screen, "address", lambda *_: "a.com"), mock.patch.object(see.Screen, "written", lambda *_, **k: boxes):
                got = control_pc.PC().inside(control_pc.Win(7, 1, exe, "x", "Docs"))
                self.assertEqual((got["blind"], len(got["texts"])), (blind, sum(map(bool, boxes))))


class TwoQuestions(Base):
    """A routine that he allowed waits on unsaved work; what he says to something else never starts its other steps."""
    STEPS = {"close it": ("close_thing", {"what": "tab", "app": ""}), "close word": ("close_thing", {"what": "app", "app": "word"}),
             "open netflix": ("open_app", {"name": "netflix"}), "text mom": ("whatsapp", {}), "text dad": ("whatsapp", {"to": "dad"})}
    CLOSES = [("close", {"ids": ["t1"]})]

    def begin(self, *steps):
        from jarvis import apphooks, routines, wincontrol
        from tests.test_control_att8_g import _Desk
        super().begin()
        self.app.extras_on, self.opened, desk = True, [], _Desk(self.fake)
        self.tools.special["close_thing"] = lambda args, ran: Plan("close", lambda: wincontrol.close(world=desk, **args))
        self.tools.special["open_app"] = lambda args, ran: Plan("open", lambda: self.opened.append(args["name"]) or "Opened.")
        self.tools.special["whatsapp"] = lambda a, ran: Plan("send", lambda: Confirm(
            f"Send \"hi\" to {a.get('to', 'mom')}?", lambda: self.sent.append(a.get("to", "mom")) or "Sent.", "send"))
        for p in (mock.patch.object(extras, "_on", True), mock.patch.object(extras, "modules", return_value=[routines]),
                  mock.patch.object(self.app, "_extras_on", lambda: True), mock.patch.object(routines, "_hooks", apphooks.AppHooks(self.app)),
                  mock.patch.object(routines, "names", return_value=["movie time"]), mock.patch.object(routines, "steps_of", lambda n: list(steps)),
                  mock.patch.object(routines, "match", lambda t, a=None: (
                      "routine", {"op": "run", "name": "movie time"}) if t.lower().strip(" .") == "movie time" else None),
                  mock.patch.object(extras, "plan", lambda n, a: Plan("Movie time", lambda: routines.run(a["name"], a.get("pre_allowed", False)))
                                    if n == "routine" else None),
                  mock.patch.object(self.app, "_decide_words", lambda t: self.STEPS[t])):
            p.start()
            self.addCleanup(p.stop)

    def routine(self, *steps, typed=False):
        self.doCleanups()
        self.setUp()
        self.begin("close it" if typed else "close word", *(steps or ("text mom", "open netflix")))
        if typed:
            self.world.snapshot()
            self.world.typed(self.fake.windows[0].hwnd, "I have worked at Kaveri for two years", lambda: True)
        self.tell("movie time, allowed", [("feature", {"command": "movie time"})], wake=True)
        self.assertIsNotNone(self.talk.old.asks, self.box.calls[-3:])

    def nothing_more(self):
        self.assertEqual((self.sent, self.opened), ([], []), self.box.calls[-4:])

    def test_another_order_that_asks(self):
        for typed in (False, True):
            for words in ("no", "leave it", "nahi", "don't close it", "yes", "allowed"):
                with self.subTest(words, typed=typed):
                    self.routine(typed=typed)
                    self.tell("close the calculator", self.CLOSES, wake=True)
                    self.assertTrue(self.said_in_box("The rest of Movie time was left"), self.box.calls[-3:])
                    self.assertIsNone(self.talk.old.asks)
                    self.tell(words, [("say", {"text": "ok"})])
                    self.tell("no, leave it", [("say", {"text": "ok"})])
                    self.nothing_more()

    def test_any_other_order(self):
        """One that is done at once, one with "no" before it, one that Claude only answers, and a question back."""
        for words, step in (("volume 60", ("volume", {"level": 60})), ("no, volume 60", ("volume", {"level": 60})),
                            ("what is the capital of france", ("say", {"text": "Paris."})), ("play something", ("say", {"text": "Which one?"}))):
            for after in ("no", "allowed"):
                with self.subTest(words, after=after):
                    self.routine()
                    self.tell(words, [step], wake=True)
                    self.assertTrue(self.said_in_box("The rest of Movie time was left"), self.box.calls[-3:])
                    self.tell(after, [("say", {"text": "ok"})])
                    self.nothing_more()

    def test_the_other_question_closes_the_very_window(self):
        """He closes Word himself by another order: that is no answer to the routine either."""
        self.routine()
        self.tell("close the calculator", self.CLOSES, wake=True)
        self.fake.windows[:] = [w for w in self.fake.windows if w.id != "w2"]
        self.tell("allowed")
        self.nothing_more()

    def test_talk_in_the_room_ends_nothing(self):
        self.routine("open netflix")
        self.tell("the blue one is nicer", [("not_for_me", {})])
        self.assertIsNotNone(self.talk.old.asks, self.box.calls[-3:])
        self.assertFalse(self.said_in_box("was left"))

    def test_no_and_dont_save_give_no_send(self):
        """The rest goes on, and what can't be taken back asks by itself."""
        for words, steps in (("no", ()), ("leave it", ()), ("don't save", ([("elements", {"next": ["click"]})], [("click", {"id": "e92"})]))):
            for then, sent in (("allowed", ["mom"]), ("no", []), ("yes", [])):
                with self.subTest(words, then=then):
                    self.routine()
                    self.tell(words, *steps)
                    self.assertEqual((self.sent, self.opened), ([], []), self.box.calls[-4:])
                    self.assertTrue(self.talk.permit.waits)
                    self.assertIn("mom", self.talk.allow_text())
                    self.tell(then, [("say", {"text": "ok"})])
                    self.assertEqual(self.sent, sent, self.box.calls[-4:])
                    if then != "yes":
                        self.assertEqual(self.opened, ["netflix"], self.box.calls[-4:])

    def test_his_allowed_to_the_routine_covers_it(self):
        self.routine(typed=True)
        self.tell("allowed")
        self.assertEqual((self.sent, self.opened), (["mom"], ["netflix"]), self.box.calls[-4:])

    def test_one_allowed_is_for_one_message(self):
        self.routine("text mom", "text dad", "open netflix")
        self.tell("no")
        self.tell("allowed")
        self.assertEqual((self.sent, self.opened), (["mom"], []), self.box.calls[-4:])
        self.assertIn("dad", self.talk.allow_text())
        self.tell("terminate")
        self.tell("allowed", [("say", {"text": "ok"})])
        self.assertEqual((self.sent, self.opened), (["mom"], []))

    def test_a_routine_that_was_changed_meanwhile(self):
        from jarvis import routines
        self.routine("open netflix")
        with mock.patch.object(routines, "steps_of", lambda n: ["close word", "text mom", "text dad"]):
            self.tell("no")
        self.assertEqual((self.sent, self.opened), ([], ["netflix"]))


if __name__ == "__main__":
    unittest.main()
