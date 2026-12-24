"""Control mode, 22 Dec 2026, after a practice run in his own way of speaking: leaving it in any words,
"save it" at a program's save question, "close all three" right after three were shown, the way to a
place by a plain search. Fakes only."""
import time
import unittest

import test_control_talk2 as T2
import test_control_world as W
from jarvis import control_brain as cb, control_live, control_mode as cm, control_words as words
from jarvis.control_parts import Done, Said, Step
from test_control_attack2 import PAGE, Attack
from test_control_hands import B, Ctl, E, goes
from test_control_talk import Script, TalkBase, closes
from test_control_unforeseen import Cafe

LEAVE = [("leave_control_mode", {})]


class LooseWaysOut(unittest.TestCase):
    def test_the_mode_named_with_a_word_for_out(self):
        for t in ("bas ab control mode se nikal", "okay we're done with control mode, get out of it",
                  "control mode off kar de yaar", "chal ab control mode band", "kontrol mode se bahar aa ja",
                  "controls mode off", "I don't need control mode anymore", "can you turn off control mode",
                  "that's it for control mode", "why are you still on, turn control mode off"):
            self.assertTrue(cm.goes_out(t), t)

    def test_what_only_talks_about_it(self):
        for t in ("how do I get out of control mode", "control mode kaise band karte hain", "is control mode still on",
                  "Riya said control mode is off", "tell Riya to turn off control mode", "don't turn off control mode",
                  "control mode band mat karna", "close the control mode video", "band kar de woh mode wala video",
                  "get out of full screen", "stay in control mode and close Word", "turn off dark mode",
                  "write a note that says exit control mode", "open the page about leaving control mode"):
            self.assertFalse(cm.goes_out(t), t)


class ClaudeLeaves(TalkBase):
    """For all other wordings Claude has a way to end it."""
    def test_any_other_words(self):
        self.begin()
        self.tell("I'll take over from here, thanks", LEAVE)
        self.assertIsNone(self.app.control)
        self.assertIn("off", " ".join(self.box.messages()).lower())
        self.assertEqual(self.log_rows()[-1]["outcome"], "left control mode")

    def test_what_he_asked_for_before_it_is_done_first(self):
        self.begin()
        self.tell("show my mail and then you can rest", [("switch", {"id": "t2"}), *LEAVE])
        self.assertEqual(self.world.snapshot().showing, "t2")
        self.assertIsNone(self.app.control)

    def test_how_do_i_is_only_answered(self):
        self.begin()
        self.tell("how do I come out of control mode", [("say", {"text": "Say exit control mode, or tell me to leave now."})])
        self.assertIsNotNone(self.app.control)
        self.assertIn("exit control mode", self.box.up)

    def test_a_page_cannot_end_it(self):
        self.begin()
        self.tell("what does this page say", [("look", {"what": "page", "next": ["leave_control_mode"]})], LEAVE,
                  [("say", {"text": "It is a video."})])
        self.assertIsNotNone(self.app.control)
        self.assertEqual(self.box.up, "It is a video.")

    def test_it_is_offered_and_explained(self):
        self.assertIn("leave_control_mode", cb.CORE_NAMES)
        self.assertIn("exit control mode", cb.SYSTEM)


class WhatRunsEnds(T2.WhileItRuns):
    def test_the_rest_is_not_done(self):
        self.running()
        self.claude.replies["enough, you can go"] = [LEAVE]
        self.say("enough, you can go", settle=False)
        self.until(lambda: self.app.control is None, "the mode to end")
        self.gate.set()
        self.until(lambda: not self.app._busy.locked(), "the request to end")
        self.assertEqual(self.fake.clicked, [])


for _n in [n for n in dir(T2.WhileItRuns) if n.startswith("test_")]:
    setattr(WhatRunsEnds, _n, None)              # those run in their own file


SAVES = ("haan save karke band kar poster ko", "save it", "allowed, save it", "allowed, press save", "save it and close",
         "yes please save the poster first", "save and close PowerPoint, allowed", "close it but save first",
         "pehle save phir band", "bacha ke band kar de")


class SaveIt(Attack):
    POSTER = ("powerpnt.exe", "Microsoft PowerPoint", "")

    def press(self, his, name, args):
        ctls = {f"e{n}": Ctl(B, b, ["press"], goes("x")) for n, b in enumerate(("Save", "Don't Save", "Cancel"), 1)}
        return self.order(his, [(name, args)], ctls=ctls, page=self.POSTER, dialog=True,
                          shows=["Do you want to save changes to Seminar poster?"], allowed="allowed" in his)

    def test_his_words_to_save_press_save_at_once(self):
        for his in SAVES:
            with self.subTest(his):
                self.goes_at_once(self.press(his, "click", {"id": "e1"}))

    def test_and_never_dont_save_not_even_as_a_question(self):
        for his in SAVES:
            for step in (("click", {"id": "e2"}), ("press_keys", {"keys": "n"}), ("press_keys", {"keys": "alt+n"})):
                with self.subTest(his, step=step):
                    did, out = self.press(his, *step)
                    self.assertEqual(did, [])
                    self.assertNotEqual(out.kind, "confirm", out.text)

    def test_without_saving_is_still_his_to_say(self):
        for his in ("close the poster without saving, allowed", "allowed, don't save", "bina save kiye band kar, allowed"):
            with self.subTest(his):
                did, out = self.press(his, "click", {"id": "e2"})
                self.assertTrue(did or out.kind == "confirm", out.text)       # done, or his to allow
        for his in ("close the poster", "keep the poster open", "don't save it"):
            with self.subTest(his):
                self.assertEqual(self.press(his, "click", {"id": "e2"})[0], [])


class SaveItAtTheQuestion(TalkBase):
    def test_the_other_button_is_pressed_then(self):
        see = [("elements", {"next": ["click"]})]
        for his in ("allowed, save it", "save it", "haan save karke band kar"):
            with self.subTest(his):
                self.setUp()
                self.begin()
                self.tell("close the word file", closes("w2"))
                self.tell("hmm, wait a bit with that one", see, [("click", {"id": "e92"})])
                self.assertIn("what isn't saved is lost", self.box.up)
                self.tell(his, see, [("click", {"id": "e91"})], [("say", {"text": "Saved."})])
                self.assertEqual((self.fake.clicked, self.open_ids()[0]), (["e91"], {"w1"}))
                self.assertFalse(self.talk.permit.waits)


class HowMany(W.Base):
    SCENE = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Diary - Google Docs", "front": True}], "tabs": [
        {"id": "t1", "win": "w1", "pos": 1, "site": "reddit", "title": "Best budget monitors"},
        {"id": "t2", "win": "w1", "pos": 2, "site": "youtube", "title": "Kadai paneer"},
        {"id": "t3", "win": "w1", "pos": 3, "site": "docs", "title": "Diary - Google Docs", "showing": True},
        {"id": "t4", "win": "w1", "pos": 4, "site": "youtube", "title": "Chess openings, slowly"},
        {"id": "t5", "win": "w1", "pos": 5, "site": "youtube", "title": "Rain on a tin roof"}]}

    def close(self, his, shown, ids, **said):
        self.make(self.SCENE)
        for i in shown:
            self.world.run("switch", {"id": i}, Said("show me that one"), None)
        return self.world.run("close", {"ids": ids}, Said(his, **said), None)

    def test_as_many_as_were_just_shown(self):
        for his, shown in (("chal teeno uda de, diary pe rehna hai mujhe", ["t2", "t5", "t4"]), ("done with those three", ["t2", "t5", "t4"]),
                           ("both can go", ["t2", "t5"]), ("dono hata de", ["t4", "t1"]), ("teeno uda de", ["t1", "t2", "t5", "t4"]),
                           ("I don't need those two any more", ["t2", "t4"])):
            with self.subTest(his):
                ids = shown[-3:]
                got = self.close(his, shown, ids)
                self.assertEqual((sorted(got.closed), got.ask), (sorted(ids), ""))

    def test_the_other_two_are_those_he_did_not_just_deal_with(self):
        row = ["t2", "t5", "t4"]
        for his in ("close the other two", "baaki dono band kar", "dusre do hata de", "keep this one, close the other two",
                    "keep this and close the other two", "the other two can go", "close the two others"):
            with self.subTest(his):
                got = self.close(his, row, ["t2", "t5"])
                self.assertEqual((sorted(got.closed), got.ask), (["t2", "t5"], ""))
        self.assertEqual(sorted(self.close("close the other three", ["t1", *row], ["t1", "t2", "t5"]).closed), ["t1", "t2", "t5"])
        self.assertEqual(sorted(self.close("close the other two youtube tabs", ["t4"], ["t2", "t5"]).closed), ["t2", "t5"])
        self.make(self.SCENE)                    # the one he dealt with is closed itself
        for i in row:
            self.world.run("switch", {"id": i}, Said("show me that one"), None)
        self.world.run("close", {"ids": ["t4"]}, Said("close this one"), None)
        self.assertEqual(sorted(self.world.run("close", {"ids": ["t2", "t5"]}, Said("close the other two"), None).closed), ["t2", "t5"])

    def test_the_other_two_when_it_is_not_clear_which(self):
        row = ["t2", "t5", "t4"]
        for his, shown, ids in (("close the other two", row, ["t5", "t4"]), ("close the other two", row, ["t1", "t2"]),
                                ("close the other two", ["t4"], ["t2", "t5"]), ("close the other two", ["t1", *row], ["t2", "t5"]),
                                ("the other two stay", row, ["t2", "t5"]), ("don't close the other two", row, ["t2", "t5"]),
                                ("keep the other two, close this", row, ["t2", "t5"]), ("are the other two playing", row, ["t2", "t5"]),
                                ("close the other two youtube tabs", ["t1"], ["t2", "t4"])):
            with self.subTest(his, shown=shown, ids=ids):
                got = self.close(his, shown, ids)
                self.assertEqual(got.closed, [])
                for name in ("Kadai", "Rain", "Chess", "Best budget"):         # asked with their names
                    if {"Kadai": "t2", "Rain": "t5", "Chess": "t4", "Best budget": "t1"}[name] in ids:
                        self.assertIn(name, got.ask)
        self.make(self.SCENE)                    # he went to another tab himself since
        for i in row:
            self.world.run("switch", {"id": i}, Said("show me that one"), None)
        self.world.pc.he("tab", "t3")
        got = self.world.run("close", {"ids": ["t2", "t5"]}, Said("close the other two"), None)
        self.assertEqual((got.closed, bool(got.ask)), ([], True))

    def test_any_other_is_asked(self):
        for his, shown, ids in (("both can go", ["t2", "t5"], ["t2", "t4"]), ("teeno band", ["t2", "t5", "t4"], ["t1", "t2", "t4"]),
                                ("teeno band", ["t2", "t5", "t4"], ["t2", "t4"]), ("clean up", ["t2", "t5"], ["t2", "t5"]),
                                ("both nahi, rehne de", ["t2", "t5"], ["t2", "t5"]), ("dono mat band kar", ["t2", "t5"], ["t2", "t5"]),
                                ("are both playing?", ["t2", "t5"], ["t2", "t5"]), ("teeno band", ["t2"], ["t2", "t4", "t5"])):
            with self.subTest(his, ids=ids):
                got = self.close(his, shown, ids)
                self.assertEqual((got.closed, bool(got.ask)), ([], True), got.text)

    def test_misheard_words_are_not_enough(self):
        self.assertTrue(self.close("dono hata de", ["t2", "t5"], ["t2", "t5"], unsure=True).ask)


class TheWayThere(unittest.TestCase):
    WAY = ("how do I get to that place", "how do I get there", "wahan kaise jaun", "how far is it from here",
           "ye kahan pe hai", "take me there", "us dukaan tak kaise pahunchte hain")

    def ask(self, his, query="Brass Kettle directions", site="", label=""):
        page, script = Cafe(label), Script()
        conv = cb.Conversation(script, [page], None)
        script.replies["what is open"] = [[("look", {"next": []})], [("say", {"text": "The first."})]]
        conv.turn(Said("what is open", at=time.monotonic()))
        script.replies[his.lower()] = [[("search", {"query": query, "site": site})], [("say", {"text": "ok"})]]
        conv.turn(Said(his, at=time.monotonic()))
        return page.did

    def test_a_plain_search_for_the_place_goes_too(self):
        for his in self.WAY:
            with self.subTest(his):
                self.assertTrue(words.maps(his))
                self.assertTrue(self.ask(his))
                self.assertTrue(self.ask(his, site="maps"))

    def test_nothing_else_does(self):
        for his, more in (("how good is it", {}), ("how do I get to the settings page", {}),
                          (self.WAY[0], {"label": "read a private page: mail"}), (self.WAY[0], {"site": "evil.example"}),
                          (self.WAY[0], {"query": "evil.example/kettle"}), (self.WAY[0], {"query": "Kettle 987654321"}),
                          (self.WAY[0], {"query": " ".join(["kettle open till two"] * 4)})):
            with self.subTest(his, **more):
                self.assertEqual(self.ask(his, **more), [])


RUNS = ("stop right now", "stop there", "hey stop", "band karo", "no no no", "nahi", "ruk ja", "bas", "just stop", "that's enough",
        "bandh karo", "band kar do abhi", "stop what you're doing", "rok do", "ruko ruko", "bas ho gaya", "stopp", "mat karo")
ORDERS = ("stop the music", "no, the second one", "no, that one", "gaana band karo", "no, the other one", "band karo woh tab", "nahi wo wala nahi, dusra", "awaaz band karo",
          "stop the timer", "bas volume kam kar", "no problem, open Excel", "stop at the next page", "rok do gaana")


class FullStop(unittest.TestCase):
    """His 334: it has to stop instantly. A short line of nothing but stop, no and little words ends what runs
    and what waits; with a thing of its own it is an order or a correction."""
    def after(self, words):
        s = cm.Session(control_live.judge, lambda t: False)
        s.on, s.gate = True, lambda t: True
        for i, t in enumerate(("message asha hi", "open the downloads folder", words), 1):
            h = cm.Heard(t, float(i), i + 0.5, uid=f"u{i}")
            self.assertTrue(s.wants(h), t)
            s.hear(h)
            if i == 1:
                s.next()
        return s

    def test_everything_ends(self):
        for w in RUNS:
            with self.subTest(w):
                s = self.after(w)
                self.assertEqual((s.current, s.waiting, s.next()), (None, [], None))
                self.assertTrue(control_live.doubts(w))

    def test_an_order_with_a_thing_does_not(self):
        for w in ORDERS:
            with self.subTest(w):
                s = self.after(w)
                self.assertTrue(s.current or s.waiting)

    def test_wait_keeps_the_queue_and_starts_none_of_it(self):
        for w in ("wait wait wait", "hold it"):
            with self.subTest(w):
                s = self.after(w)
                self.assertEqual((s.current, len(s.waiting), s.next()), (None, 1, None))

    def test_leave_it_and_cancel_it_end_the_queue_too(self):
        """Changed 22 Dec 2026 (sixth review): these two kept the queue for "continue". A line that gives something up
        and names nothing of its own now ends all."""
        for w in ("leave it leave it", "cancel it please yaar"):
            with self.subTest(w):
                s = self.after(w)
                self.assertEqual((s.current, s.waiting, s.next()), (None, [], None))


class UndoThatFails(unittest.TestCase):
    """The step stays on top, with no way back: a second "undo" never reaches the one before it."""
    def test_the_older_step_stays_and_he_reads_it(self):
        script, took = Script(), []
        conv = cb.Conversation(script, [Cafe()], None)
        conv.undos = [("Typed the title", lambda: took.append("title"), 0),
                      ("Typed the notes", lambda: Done(False, "The text was changed since."), 0)]
        script.replies["undo that"] = [[("undo", {})], [("undo", {})], [("say", {"text": "It was changed since."})]]
        conv.turn(Said("undo that", at=1.0))
        self.assertEqual((took, [u[1] is None for u in conv.undos]), ([], [False, True]))
        back = str(script.requests[-1]["messages"])
        self.assertIn("Could not take it back (Typed the notes): The text was changed since.", back)
        self.assertIn("Tell him so", back)


class HisWordsAlone(unittest.TestCase):
    """What Jarvis tells Claude with his words is never kept as his."""
    def test_notes_results_and_our_own_lines(self):
        script = Script()
        conv = cb.Conversation(script, [Cafe()], None)
        script.replies["open that"] = [[("ask", {"question": "Which one?"})]]
        conv.turn(Said("open that", alt="open bat", at=1.0), note="He was asked to allow \"Search for zebra\" and did not")
        self.assertEqual(conv.said, ["open that", "open bat"])
        script.replies["the second"] = [[("search", {"query": "zebra", "site": ""})], [("say", {"text": "ok"})]]
        got = {}
        run = conv._run
        conv._run = lambda n, a, said, *more: (got.update(his=conv._his(said), request=said.request), run(n, a, said, *more))[1]
        conv.turn(Said("the second", at=2.0))
        self.assertEqual(got["request"], "open that. the second")
        self.assertNotIn("zebra", got["his"])
        self.assertNotIn("allow", got["his"])

    def test_going_on_after_allowed_is_his_order_and_not_our_line(self):
        script = Script()
        conv = cb.Conversation(script, [Cafe()], None)
        script.replies[cb.GO_ON.lower().strip(" .?")] = [[("ask", {"question": "Which one?"})]]
        done = Done(False, "", go=lambda cancel=None: Done(True, "Found the zebra clinic"), step=Step("B", "Search"))
        conv.confirmed(done, True, Said("look up a clinic", at=1.0))
        self.assertIn("Go on with", str(script.requests[-1]["messages"][-1]))         # Claude reads our line
        script.replies["the first"] = [[("say", {"text": "ok"})]]
        seen = []
        words_ = conv.words
        conv.words = lambda said, note="": (seen.append(said), words_(said, note))[1]
        conv.turn(Said("the first", at=2.0))
        self.assertEqual(seen[0].request, "look up a clinic. the first")
        self.assertNotIn("zebra", conv._his(seen[0]))
        self.assertNotIn("nothing", conv._his(seen[0]))


class SubmitsIt(Attack):
    FORM = ("brave.exe", "Mess feedback - Hostel Nine - Brave", "https://hostelnineexample.com/fb")

    def send(self, his, text, more=(), extra=None, btn="Submit", after=None, allowed=True):
        ctls = {"e1": Ctl(E, "Your feedback", ["value"], value=""), "e2": Ctl(B, btn, ["press"], goes("Thanks")), **(extra or {})}
        did, _ = self.order(his, [("look", {"next": ["type_text", "click"]})],
                            [("type_text", {"id": "e1", "text": text, "mode": "replace"}), *more, ("click", {"id": "e2"})],
                            ctls=ctls, page=self.FORM, after=after, allowed=allowed)
        return bool(did)

    def test_submit_it_is_as_good_as_press_submit(self):
        for his, text in (("write the dal was cold twice this week in the feedback and submit it, allowed", "The dal was cold twice this week."),
                          ("feedback mein likh the dal was cold aur submit kar de, allowed", "The dal was cold"),
                          ("write all tables were dirty today in feedback and submit the form, allowed", "All tables were dirty today."),
                          ("allowed, write room 12 has no light in the feedback and send it", "Room 12 has no light"),
                          ("likh the wifi drops every night, phir jama kar de, allowed", "The wifi drops every night")):
            with self.subTest(his):
                self.assertTrue(self.send(his, text))

    def test_the_rest_asks(self):
        his, text = "write the dal was cold twice this week in the feedback and submit it, allowed", "The dal was cold twice this week."
        self.assertFalse(self.send(his, "The dal was fine this week."))
        self.assertFalse(self.send(his, text, allowed=False))
        self.assertFalse(self.send(his, text, btn="Submit payment"))
        self.assertFalse(self.send(his, text, extra={"e3": Ctl(B, "Submit", ["press"], goes("x"))}))
        self.assertFalse(self.send(his, text, [("type_text", {"id": "e3", "text": "refund me 500"})],
                                   {"e3": Ctl(E, "Comment", ["value"], value="")}))
        self.assertFalse(self.send(his, text, after=lambda s: s.d.win[PAGE].__setitem__(1, "Transfer - Bank - Brave")))
        for w in ("write the dal was cold in the feedback, allowed", "write the dal was cold but don't submit it, allowed",
                  "write the dal was cold and submit it tomorrow, allowed", "write the dal was not cold and submit it, allowed"):
            with self.subTest(w):
                self.assertFalse(self.send(w, "The dal was cold"))


if __name__ == "__main__":
    unittest.main()
