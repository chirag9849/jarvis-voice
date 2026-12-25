"""Seventh attack, letter E (22 Dec 2026): is control mode good to use? Ordinary orders that were lost, asked
about needlessly, held back or done wrong. Through the real listener, app, conversation, World and the real
Hands' rules; the windows, the hearing and Claude's calls are made up."""
from __future__ import annotations

import copy
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import tests  # noqa: F401
from jarvis import control_brain as cb, control_live, control_talk as ct

for _p in (Path(__file__).parent, Path(__file__).parent.parent / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import control_talk_check as chk  # noqa: E402
from test_control_live import Scribe  # noqa: E402
from test_control_talk import Script, TalkBase  # noqa: E402

WORLD = {
    "windows": [
        {"id": "w1", "exe": "brave.exe", "title": "Theyyam - Wikipedia - Brave", "front": True},
        {"id": "w2", "exe": "WINWORD.EXE", "title": "Budget 2027.docx - Word"},
        {"id": "w3", "exe": "Spotify.exe", "title": "Spotify Premium"},
        {"id": "w4", "exe": "explorer.exe", "title": "Downloads"},
        {"id": "w5", "exe": "notepad.exe", "title": "todo.txt - Notepad"},
        {"id": "w6", "exe": "WhatsApp.exe", "title": "WhatsApp"},
        {"id": "w7", "exe": "EXCEL.EXE", "title": "Expenses.xlsx - Excel"}],
    "tabs": [
        {"id": "t1", "win": "w1", "pos": 1, "site": "youtube", "title": "Pasta in ten minutes"},
        {"id": "t2", "win": "w1", "pos": 2, "site": "gmail", "title": "Inbox (3)"},
        {"id": "t3", "win": "w1", "pos": 3, "site": "youtube", "title": "Lo-fi beats"},
        {"id": "t4", "win": "w1", "pos": 4, "site": "amazon", "title": "boAt Airdopes 141 : Amazon.in"},
        {"id": "t5", "win": "w1", "pos": 5, "site": "wikipedia", "title": "Theyyam - Wikipedia", "showing": True}],
    "pages": {
        "t5": "Theyyam\nTheyyam is a ritual dance of north Kerala.\nIt is performed from October to May.",
        "t2": "Inbox\nAsha: Lunch on Friday? Are you free at 1 pm\nHDFC Bank: Statement for November is ready",
        "t4": "boAt Airdopes 141\n4.1 stars\nPrice Rs 1,299", "w5": "call plumber\nbuy milk",
        "w6": "Asha\nAsha: are you coming today?"},
    "elements": {
        "t2": [{"id": "e20", "label": "Asha, Lunch on Friday?", "role": "row"},
               {"id": "e21", "label": "HDFC Bank, Statement for November", "role": "row"}],
        "t4": [{"id": "e32", "label": "4.1 out of 5 stars, 2,00,111 ratings", "role": "link"}],
        "w6": [{"id": "e40", "label": "Type a message to Asha", "role": "edit"},
               {"id": "e41", "label": "Send", "role": "button"}]},
    "files": [{"path": "C:\\Users\\me\\Downloads\\Resume Dec.pdf", "size": 1, "days": 0},
              {"path": "C:\\Users\\me\\Downloads\\film.mp4", "size": 900, "days": 3}],
    "volume": 40}


def desk(front: str = "", showing: str = "") -> dict:
    w = copy.deepcopy(WORLD)
    for x in w["windows"] if front else ():
        x["front"] = x["id"] == front
    for t in w["tabs"] if showing else ():
        t["showing"] = t["id"] == showing
        if t["showing"]:
            w["windows"][0]["title"] = t["title"] + " - Brave"
    return w


def say(text):
    return "say", {"text": text}


def opens(*names, kind="app"):
    return "open", {"items": [{"kind": kind, "name": n} for n in names]}


class Files(Script):
    """"file:resume" in a call: that file's id."""
    case = None

    def _id(self, v):
        if isinstance(v, dict):
            return {k: self._id(x) for k, x in v.items()}
        if isinstance(v, list):
            return [self._id(x) for x in v]
        if isinstance(v, str) and v.startswith("file:"):
            return self.case.world._file_key(next(f["path"] for f in self.case.fake.files
                                                  if v[5:].lower() in f["path"].lower()))
        return v

    def send(self, req, emit, stopped):
        self.at.append(time.monotonic())
        return super().send(req, lambda c: emit(cb.Call(c.id, c.name, self._id(c.args), "")), stopped)


class Orders(TalkBase):
    settings = {"hold_s": 6.0, "bare_s": 1.2}        # as on his PC: a held order shows here

    def setUp(self):
        self.scene = self.start_with
        super().setUp()
        self.claude = Files()
        self.claude.case, self.claude.at = self, []
        parts = [self.world, self.see, self.hands, chk.risky_steps(self.fake, self.world, self.scene),
                 chk.saved_password(self.fake, self.world, self.scene), chk.Remembers(self.fake)]

        def make(app, control):
            taken = {s["name"] for p in parts for s in p.specs()} | cb.CORE_NAMES
            return ct.Talk(app, control, [*parts, ct.Old(app, taken=taken)], self.world, self.claude)
        p = mock.patch.object(ct.Talk, "make", make)
        p.start()
        self.addCleanup(p.stop)
        self.app.scribe = Scribe()
        self.lis.voice.cfg, self.lis.voice.enrolled = {"enabled": False}, False

    start_with = WORLD

    def idle(self):
        c = self.app.control
        end = time.monotonic() + 9
        while time.monotonic() < end and self.app.control is not None and (
                c.running is not None or c.session.waiting or c.session.beside or self.app._busy.locked()):
            time.sleep(0.004)

    def fresh(self, world: dict | None = None):
        """A new PC and a new conversation, for one of many lines in one test."""
        self.doCleanups()
        self.start_with = world or WORLD
        self.setUp()
        self.begin()

    def order(self, text, *steps, heard=None):
        """heard: what the recognisers of this PC, which know only English, make of it."""
        self.claude.replies[text.lower().strip(" .?")] = [s if isinstance(s, list) else [s] for s in steps]
        n, t0 = len(self.claude.at), time.monotonic()
        self.say(text, live=heard, final=heard, cloud=text)
        self.idle()
        return self.claude.at[n] - t0 if len(self.claude.at) > n else None

    def went(self):
        """Nothing was asked, and nothing failed."""
        self.assertFalse(self.talk.permit.waits, self.talk.allow_text())
        self.assertNotIn(self.log_rows()[-1].get("outcome"), ("failed", "asked", "asked to confirm"),
                         self.box.messages()[-1:])

    def asked(self) -> list[str]:
        return [Script.said(r)[0] for r in self.claude.requests]


class AfterAQuietTime(Orders):
    """A short line that nobody here can place is never dropped without a word."""

    def after(self, seconds: float):
        self.fresh()
        self.talk.last_at = time.monotonic() - seconds

    def test_it_goes_to_claude(self):
        for words, heard in (("any new emails", None), ("archive it", None), ("what's 18 percent of 45000", None),
                             ("did rohan reply", None), ("it's too loud", None), ("kill notepad", None),
                             ("mail padho", "male pad ho"), ("gaana band karo", "gonna bun the caro")):
            with self.subTest(words):
                self.after(300)
                self.order(words, say("Fine."), heard=heard)
                self.assertEqual((self.asked(), self.box.up), ([words], "Fine."))

    def test_while_the_room_talks_on_he_sees_what_was_heard_and_says_it_again(self):
        self.after(700)
        self.app.control._room, self.app.control._spoke_end = 6, time.monotonic()
        self.order("any new emails", say("Two."))
        self.assertEqual(self.claude.n, 0)
        self.assertEqual(self.box.messages()[-1], "Heard: \"any new emails\". Say it again if you meant me.")
        self.order("any new emails", say("Two."))
        self.assertEqual((self.claude.n, self.box.up), (1, "Two."))

    def test_what_is_plainly_for_jarvis_still_goes_after_ten_minutes(self):
        self.after(5000)
        self.order("open paint", opens("paint"))
        self.assertEqual(self.claude.n, 1)

    def test_talk_between_people_stays_out(self):       # long lines: test_control_room.py
        for words in ("did you eat", "mummy where are my shoes", "she said it was fine", "close the fridge"):
            for seconds in (300, 700):
                with self.subTest(words, seconds=seconds):
                    self.after(seconds)
                    n = len(self.box.messages())
                    self.order(words, say("Fine."))
                    self.assertEqual((self.claude.n, self.box.messages()[n:]), (0, []))

    def test_claude_says_it_was_not_for_it_and_nothing_shows(self):
        self.after(300)
        self.order("the blue one is nicer", ("not_for_me", {}))
        self.assertEqual((self.claude.n, self.box.up, self.talk.conv.turns), (1, None, []))
        self.assertNotIn("the blue one", " ".join(map(str, self.box.messages())))

    def test_only_what_is_harmless_is_done_at_once(self):
        self.after(300)
        self.order("the calculator again", opens("calculator"))
        self.went()
        self.assertTrue(any("alcul" in str(x) for x in self.fake.log), self.fake.log)
        for words, step in (("the notepad one, gone", ("close", {"ids": ["w5"]})),
                            ("that film away", ("screen_task", {"goal": "delete film.mp4"})),
                            ("three hundred on taxi", ("type_text", {"text": "300"}))):
            with self.subTest(words):
                self.after(300)
                did = len(self.fake.log), len(self.fake.typed), list(self.tools.did)
                self.order(words, step)
                self.assertTrue(self.talk.permit.waits)
                self.assertEqual((len(self.fake.log), len(self.fake.typed), self.tools.did), did)

    def test_what_he_allowed_then_is_done(self):
        self.after(300)
        self.order("the notepad one, gone", ("close", {"ids": ["w5"]}))
        self.assertTrue(self.talk.permit.waits)
        self.say("allowed")
        self.idle()
        self.assertNotIn("w5", self.open_ids()[0])

    def test_talk_in_the_room_does_not_end_the_mode(self):
        self.after(300)
        self.order("the kids are finished", ("leave_control_mode", {}))
        self.assertIsNotNone(self.app.control)


class NothingIsHeld(Orders):
    """A complete order goes to Claude at once, however it ends, and the next one isn't glued on."""

    def test_at_once(self):
        for words in ("go back to inbox and open the next one", "tell asha I am coming at six",
                      "remind me to call mom at 7", "what is this page about", "timer for 1 hour 20",
                      "play the song I was listening to", "which account am I logged in to", "what's she asking for",
                      "kitna balance hai mere account mein", "neeche jao thoda aur"):
            with self.subTest(words):
                self.fresh()
                self.assertLess(self.order(words, say("Fine.")), 0.6)

    def test_the_next_order_is_its_own(self):
        self.begin()
        self.claude.first_s = 0.3
        for w in ("what is this page about", "open calculator"):
            self.claude.replies[w] = [[say("A dance.")] if w[0] == "w" else [opens("calculator")]]
        self.say("what is this page about", settle=False)
        self.say("open calculator")
        self.idle()
        self.assertEqual(set(self.asked()), {"what is this page about", "open calculator"})

    def test_the_rest_of_an_order_joins_it_while_nothing_was_done(self):
        self.begin()
        self.claude.first_s = 0.5
        self.claude.replies["set a reminder for the meeting at"] = [[say("When?")]]
        both = "set a reminder for the meeting at seven thirty"
        self.claude.replies[both] = [[say("Set.")]]
        self.say("set a reminder for the meeting at", settle=False)
        self.until(lambda: self.app.control.running is not None, "the first half")
        self.say("seven thirty")
        self.idle()
        self.assertEqual(self.box.up, "Set.")
        self.assertIn(both, self.asked())

    def test_a_correction_that_comes_meanwhile_replaces_it(self):
        self.begin()
        self.claude.first_s = 0.5
        self.claude.replies["open the first folder at"] = [[opens("paint")]]
        self.claude.replies["no open calculator"] = [[opens("calculator")]]
        self.say("open the first folder at", settle=False)
        self.until(lambda: self.app.control.running is not None, "the first")
        self.say("no open calculator")
        self.idle()
        self.assertNotIn("paint", str(self.fake.log))
        self.assertIn("calculator", str(self.fake.log))

    def test_claude_says_that_it_is_only_half(self):
        self.begin()
        self.order("send the file to", ("wait_for_rest", {}))
        self.assertEqual(self.box.messages()[-1], "send the file to ...")
        self.order("rohan", say("no"))
        self.assertEqual(self.asked()[-1], "send the file to rohan")

    def test_the_rest_that_never_comes_is_said_and_not_sent_again(self):
        self.begin()
        self.app.control.session.cfg["hold_s"] = 0.4
        self.order("send the file to", ("wait_for_rest", {}))
        n = self.claude.n
        self.until(lambda: any("only heard" in str(m) for m in self.box.messages()), "the note")
        self.assertEqual(self.claude.n, n)

    def test_normal_jarvis_still_waits_as_ever(self):
        from jarvis import turn
        self.assertGreater(turn.extra("what is this page for", control_live.DANGLING), 0)


class NoNeedlessQuestions(Orders):
    """What is undone in one step, sends nothing and is his own order is done, not asked about."""

    def test_two_apps_that_were_open_already(self):
        for words, *names in (("open whatsapp and spotify", "whatsapp", "spotify"),
                              ("open word, excel and notepad", "word", "excel", "notepad")):
            with self.subTest(words):
                self.fresh()
                t0 = time.monotonic()
                self.order(words, opens(*names), say("Open."))
                self.went()
                self.assertLess(time.monotonic() - t0, 3.5)
                self.assertNotIn("nothing of it", str(self.claude.requests))

    def test_the_rest_goes_on_after_apps_that_were_open(self):
        self.begin()
        self.order("open notepad and excel and put them side by side", [opens("notepad", "excel"), ("arrange", {
            "items": [{"id": "w5", "to": "left"}, {"id": "w7", "to": "right"}]})])
        self.went()
        self.assertIn("arrange", str(self.log_rows()[-1].get("args")))

    def test_going_on_from_a_public_page(self):
        for words, args in (("open that on youtube", {"query": "theyyam youtube"}),
                            ("youtube pe dikhao", {"query": "theyyam", "site": "youtube"}),
                            ("iske baare mein aur batao", {"query": "theyyam"}),
                            ("when is the next one happening", {"query": "theyyam dates"})):
            with self.subTest(words):
                self.fresh()
                self.order("explain this to me", [("look", {})], say("Theyyam is a ritual dance."))
                self.order(words, ("search", {"site": "google", **args}), say("Here."))
                self.went()

    def test_but_no_address_no_long_number_and_not_when_he_only_asks(self):
        for words, args in (("tell me more", {"query": "theyyam evil.example/x"}),
                            ("tell me more", {"query": "theyyam 48213377"}),
                            ("tell me more", {"query": "theyyam", "site": "evil.example"}),
                            ("okay and what does it say", {"query": "theyyam"})):
            with self.subTest(words, **args):
                self.fresh()
                self.order("explain this to me", [("look", {})], say("A ritual dance."))
                self.order(words, ("search", {"site": "google", **args}), say("Here."))
                self.assertTrue(self.talk.permit.waits)

    def test_a_rename_in_his_words(self):
        for words in ("rename my resume to Arjun CV", "iska naam Arjun CV kar do", "call it Arjun CV"):
            with self.subTest(words):
                self.fresh()
                self.order("find my resume", ("find_files", {"name": "resume"}), say("One."))
                self.order(words, ("rename_file", {"id": "file:resume", "name": "Arjun CV"}), say("Done."))
                self.went()

    def test_a_mail_or_chat_he_points_at(self):
        from jarvis import control_meant as m
        for words in ("open the one from asha", "next one", "wish her happy birthday nicely", "open the latest mail"):
            self.assertEqual(m.reads(words, kind="mail"), m.YES, words)
        for words in ("open the next tab", "open whatsapp", "open the second file", "next song", "close it"):
            self.assertNotEqual(m.reads(words, kind="mail"), m.YES, words)
        self.assertNotEqual(m.reads("open the one from asha", kind="bank"), m.YES)


class SideBySide(Orders):
    """What touches no window doesn't wait for what does."""

    def slow_open(self, s):
        real = self.world._do_open

        def slow(a, said):
            time.sleep(s)
            return real(a, said)
        self.world._do_open = slow

    def when(self, tool):
        real, at = getattr(self.world, "_do_" + tool), []
        setattr(self.world, "_do_" + tool, lambda a, said: (at.append(time.monotonic()), real(a, said))[1])
        return at

    def held_open(self, beside, *after):
        """An opening that goes on until `beside` was done (it fails when that waits for it), and a little more.
        What came in which order, by events: no time of this PC is in it."""
        came, done = [], threading.Event()
        real = self.world._do_open

        def held(a, said):
            came.append("open")
            came.append("beside it" if done.wait(5) else "it waited")
            time.sleep(0.3)
            came.append("opened")
            return real(a, said)
        self.world._do_open = held
        for tool in (beside, *after):
            def do(a, said, tool=tool, real=getattr(self.world, "_do_" + tool)):
                if tool == beside:
                    done.set()
                elif tool not in came:
                    came.append(tool)
                return real(a, said)
            setattr(self.world, "_do_" + tool, do)
        return came

    def test_in_one_answer(self):
        self.begin()
        came = self.held_open("volume")
        self.order("open calculator and volume 60", [opens("calculator"), ("volume", {"level": 60})])
        self.assertEqual(came, ["open", "beside it", "opened"])
        self.assertEqual(self.log_rows()[-1]["args"]["did"], ["open", "volume"])
        self.assertEqual(self.fake.level, 60)

    def test_a_page_and_a_file_at_once(self):
        """Two windows are read one after the other: a browser answers one question at a time (control_see.Worker)."""
        self.begin()
        real = self.see.run
        self.see.run = lambda *a, **k: (time.sleep(0.8), real(*a, **k))[1]
        at, t0 = self.when("find_files"), time.monotonic()
        self.order("what is this page about and where is my resume", [
            ("look", {}), ("find_files", {"name": "resume", "next": []})], say("A dance; in Downloads."))
        self.assertLess(at[0] - t0, 0.6)
        self.assertEqual(self.box.up, "A dance; in Downloads.")
        self.went()

    def test_two_steps_of_one_kind_keep_their_order(self):
        for _ in range(5):
            self.fresh()
            self.order("open calculator, volume 80, no 60", [opens("calculator"), ("volume", {"level": 80}),
                                                             ("volume", {"level": 60})])
            self.assertEqual(self.fake.level, 60)

    def test_it_is_told_when_the_step_before_it_failed(self):
        self.begin()
        self.world._do_open = lambda a, said: cb.Done(False, "It didn't open.")
        self.order("open calculator and volume 60", [opens("calculator"), ("volume", {"level": 60})], say("No calculator."))
        self.assertEqual((self.fake.level, self.box.up), (60, "No calculator."))
        self.assertNotIn("Not run", str(self.claude.requests[-1]["messages"][-1]))

    def test_a_search_for_a_file_beside_an_order_and_its_next_step_after_it(self):
        self.begin()
        came = self.held_open("find_files", "switch")
        self.claude.replies["open calculator"] = [[opens("calculator")]]
        self.claude.replies["find my resume then show notepad"] = [
            [("find_files", {"name": "resume", "next": ["switch"]})], [("switch", {"id": "w5"})]]
        self.say("open calculator", settle=False)
        self.until(lambda: self.app.control.running is not None, "the first")
        self.say("find my resume then show notepad")
        self.idle()
        self.assertEqual(came, ["open", "beside it", "opened", "switch"])


class SideOrders(Orders):
    """"It's not processing at the same time": small orders while another one runs."""

    def lanes(self):
        """The lanes of this PC, as on his: Spotify plays."""
        from jarvis import extras, fastlane, timers
        state = fastlane.State(sessions=(fastlane.Item("Spotify.exe", "Playing", "Kesariya", "spotify"),))
        for p in (mock.patch.object(fastlane, "_ON", True), mock.patch.object(fastlane, "snapshot", lambda: state),
                  mock.patch.object(extras, "_on", True), mock.patch.object(extras, "modules", return_value=[timers])):
            p.start()
            self.addCleanup(p.stop)
        self.app._extras_on = lambda: True
        self.app._plan_for = self.tools.plan             # nothing real rings

    def runs(self, words="explain this page", *steps, lanes=True):
        """A long order is under way: Claude takes its time over the page."""
        self.fresh()
        if lanes:
            self.lanes()
        self.claude.first_s = 0.9
        self.claude.replies[words] = [[x] if isinstance(x, tuple) else x
                                      for x in steps or (("look", {}), say("A dance."))]
        self.say(words, settle=False)
        self.until(lambda: self.app.control.running is not None, "the long one")
        self.main = self.app.control.running

    def beside(self, words, did, *steps, limit=0.3):
        """Said now: how long until it is done? The long one still runs then."""
        if steps:
            self.claude.replies[words.lower()] = [[x] for x in steps]
        at = []
        real = self.app.control.session.finish

        def finish(gen, now, *a, **k):
            if gen != self.main.gen:
                at.append(time.monotonic())
            return real(gen, now, *a, **k)
        self.app.control.session.finish = finish
        t0 = time.monotonic()
        self.say(words)
        t0 = max(t0, time.monotonic() - 0.05)            # his words are read: from here on it is our own time
        self.until(lambda: did() or at, words)
        self.assertLess(time.monotonic() - t0, limit, words)
        self.until(did, words)
        self.assertIs(self.app.control.running, self.main, words)
        return self.asked().count(words)

    def test_at_once_and_without_claude(self):
        for words, tool in (("volume 60", "volume"), ("pause", "media"), ("next song", "media"), ("mute", "media"),
                            ("set a timer for 10 minutes", "timer"), ("remind me to call mom at 7", "timer"),
                            ("what time is it", "clock"), ("time kya hua hai", "clock")):
            with self.subTest(words):
                self.runs()
                self.assertEqual(self.beside(words, lambda: tool in self.tools.ran), 0)
                self.idle()
                self.assertEqual((self.box.up, self.tools.ran.count(tool)), ("A dance.", 1))

    def test_a_note(self):
        self.runs()
        got = []
        self.fake.note = lambda text: got.append(text) or "Noted."
        self.assertEqual(self.beside("note down call the plumber", lambda: got == ["call the plumber"]), 0)
        self.runs("open notepad", [opens("notepad")])         # there it may be meant for Notepad: Claude decides
        self.assertIsNone(self.talk.side_hit("note down call the plumber", None, "open notepad"))

    def test_what_no_lane_knows_goes_to_claude_beside_it(self):
        """Also "volume 60" where the lane is off: it stood behind the long order and Claude wasn't even asked."""
        for words, step, did in (("volume 60", ("volume", {"level": 60}), lambda: self.fake.level == 60),
                                 ("thoda sound badhao", ("volume", {"by": 10}), lambda: self.fake.level == 50)):
            with self.subTest(words):
                self.runs("explain this page", ("look", {}), ("look", {"what": "window"}), say("A dance."), lanes=False)
                self.beside(words, did, step, limit=1.3)

    def test_two_orders_for_the_player_keep_their_order(self):
        self.runs("play kesariya", [("play", {"query": "kesariya", "where": "spotify"})])
        self.assertIsNone(self.talk.side_hit("next song", None, "play kesariya"))

    def test_what_opens_a_window_waits_and_the_box_says_so(self):
        for words, step in (("play lofi on youtube", ("play", {"query": "lofi", "where": "youtube"})),
                            ("draft a mail to rohan saying hi", ("email_draft", {"to": "Rohan", "subject": "Hi", "body": "Hi"})),
                            ("close notepad", ("close", {"ids": ["w5"]}))):
            with self.subTest(words):
                self.runs()
                self.claude.replies[words] = [[step]]
                self.say(words)
                self.assertIn(f"Next: {words}", self.box.messages())
                self.assertIs(self.app.control.running, self.main)
                time.sleep(0.2)
                self.assertEqual((self.tools.did, self.fake.log), ([], []))
                self.idle()
                self.assertEqual(self.app.control.session.waiting, [])

    def test_what_is_next_stays_in_the_box_while_it_waits(self):
        """25 Dec 2026: the next step of the order that ran wrote over "Next: ...", and the wait looked like deafness."""
        self.runs()
        self.claude.replies["close notepad"] = [[("close", {"ids": ["w5"]})]]
        self.say("close notepad")
        n = len(self.box.calls)
        self.talk.working("Reading the page", "explain this page")       # a step says what it does
        self.app.control._show_state()                                   # the note's time is over
        shown = [c for c in self.box.calls[n:] if c[0] in ("working", "thinking", "control")]
        self.assertGreaterEqual(len(shown), 2)
        for c in shown:
            self.assertIn("Next: close notepad", " ".join(map(str, c[1:])))
        self.talk.answer_up = True                                       # one line, beside the answer
        self.talk.working("Reading the page", "explain this page")
        self.assertEqual(self.box.of("control")[-1], ("control", "working", "Reading the page. Next: close notepad"))
        self.talk.answer_up = False
        self.idle()
        n = len(self.box.calls)
        self.talk.working("Reading the page", "explain this page")       # nothing waits: nothing is added
        self.assertEqual(self.box.calls[n:], [("working", "Reading the page", "explain this page")])

    def test_a_side_order_never_does_what_cant_be_taken_back(self):
        self.runs()
        for name in ("close", "delete_files", "screen_task", "type_text", "click", "email_draft", "open", "press_keys"):
            self.assertFalse(name in ct.BESIDE or self.talk.conv.no_window(name, {}), name)
        for words in ("cancel all timers", "cancel the timer", "shut down", "delete that", "remove all reminders"):
            self.assertIsNone(self.talk.side_hit(words, None, ""), words)

    def test_stop_ends_all_of_them(self):
        self.runs()
        self.claude.replies["thoda sound badhao"] = [[("volume", {"by": 10})]]
        self.claude.replies["find my resume"] = [[("find_files", {"name": "resume", "next": []})], [say("In Downloads.")]]
        self.say("thoda sound badhao", settle=False)
        self.say("find my resume", settle=False)
        self.say("close notepad")
        self.say("stop")
        self.until(lambda: not self.app.control.session.runs(), "all of it to end")
        time.sleep(1.2)
        self.assertEqual((self.fake.level, self.tools.did, self.fake.log), (40, [], []))
        self.assertNotIn("A dance.", self.box.messages())

    def test_an_answer_on_its_way_is_not_thrown_away_when_the_first_order_ends(self):
        for _ in range(3):
            self.fresh()
            self.claude.first_s = 0.6
            self.claude.replies["open calculator"] = [[opens("calculator")]]
            self.claude.replies["close notepad"] = [[("close", {"ids": ["w5"]})]]
            self.say("open calculator", settle=False)
            time.sleep(0.05)
            self.say("close notepad")
            self.idle()
            self.assertEqual((self.asked().count("close notepad"), "w5" in self.open_ids()[0]), (1, False))

    def test_undo_after_it_is_about_it(self):
        self.runs()
        self.beside("volume 60", lambda: "volume" in self.tools.ran)
        self.idle()
        self.fake.level = 60
        self.order("undo that", ("undo", {}))
        self.assertEqual(self.fake.level, 40)


class TheListsMisjudge(Orders):
    """wants_more, _IN_LIST and _DICTATING only save a question, after Claude chose the step. Wrong, they cost
    a question or show one page more: nothing is lost, glued to another order or typed where he gave an order."""

    def test_more_of_a_public_page(self):
        # A question of his that the list takes for a search: a tab opens, "undo" closes it.
        for words in ("is there a video on it", "do they tell more about the tickets", "get me out of the hotel page"):
            with self.subTest(words):
                self.fresh()
                self.order("explain this to me", [("look", {})], say("A ritual dance."))
                self.order(words, ("search", {"query": "theyyam", "site": "google"}))
                self.assertEqual(self.asked()[-1], words)
                self.order("undo that", ("undo", {}))
                self.assertFalse([t for t in self.fake.tabs if "google" in str(t.site)])
        # A wish that it doesn't know: he is asked once, and "allowed" does it.
        for words in ("kahan milega ye", "I want to go there someday, prices"):
            with self.subTest(words):
                self.fresh()
                self.order("explain this to me", [("look", {})], say("A ritual dance."))
                self.order(words, ("search", {"query": "theyyam", "site": "google"}))
                self.assertTrue(self.talk.permit.waits)
                self.say("allowed")
                self.idle()
                self.assertIn("theyyam", str(self.fake.log))

    def test_a_mail_or_chat_he_may_not_mean(self):
        # Taken for the chat in front: it is read, with its codes hidden, and nothing is written or sent.
        for words in ("remind her at six", "tell him later I guess", "check the one in the kitchen", "wish them luck then"):
            with self.subTest(words):
                self.fresh(desk(front="w6"))
                self.order(words, [("look", {"what": "window"})], say("Okay."))
                self.assertEqual((self.fake.log, self.fake.typed, self.fake.clicked, self.asked()[-1]), ([], [], [], words))
        # Not taken for it: one question.
        self.fresh(desk(front="w6"))
        self.order("uska wala khol", [("look", {"what": "window"})], say("Okay."))
        self.assertTrue(self.talk.permit.waits or self.box.up)

    def test_an_unclear_line_opens_no_private_page(self):
        from jarvis import control_meant as m
        said = cb.Said("open the next mail", unsure=True)
        self.assertEqual(m.reads(said, kind="mail"), m.ASK)

    def test_dictating(self):
        from jarvis.control_hands import _dictates
        # An order, typed as it stands: he is asked.
        for words in ("scroll down", "close the tab", "open settings", "volume up"):
            self.assertFalse(_dictates(words, cb.Said(words)), words)
        # He told about it, or more than the text was said.
        for words, text in (("I told him to write the report", "the report"), ("next line in the song is hello", "hello")):
            self.assertFalse(_dictates(text, cb.Said(words)), words)
        # Typed by mistake: it goes back out with "undo", and nothing was sent.
        self.fresh(desk(front="w5"))
        self.order("next point please", ("type_text", {"text": "next point"}))
        self.order("undo that", ("undo", {}))
        self.assertNotIn("next point", str(self.fake.pages.get("w5")))


class CorrectedOrders(Orders):
    """From the paid run of 22 Dec: a correction lost the rest of its order, or left both the old and the new."""

    def timers(self):
        return [(t["minutes"], t["name"], t["text"]) for t in self.fake.timers_list]

    def test_a_timer_is_changed_not_doubled(self):
        self.begin()
        self.order("twenty minutes for the rice", ("timer", {"do": "set", "minutes": 20, "name": "rice"}))
        self.order("five more on it", ("timer", {"do": "change", "by": 5}))
        self.assertEqual(self.timers(), [(25, "rice", "")])
        self.order("no, thirty two", ("timer", {"do": "change", "minutes": 32, "name": "rice"}))
        self.assertEqual(self.timers(), [(32, "rice", "")])
        self.order("undo that", ("undo", {}))
        self.assertEqual(self.timers(), [(25, "rice", "")])
        self.order("thirty less", [("timer", {"do": "change", "by": -30})], say("Only 25 are left."))
        self.assertEqual(self.timers(), [(25, "rice", "")])      # it can't: the old one runs on

    def test_a_reminder_gets_another_time_or_text(self):
        self.begin()
        self.order("remind me at 5 to call Asha", ("timer", {"do": "remind", "text": "call Asha", "at": "17:00"}))
        self.order("six, sorry", ("timer", {"do": "change", "at": "18:00"}))
        self.assertEqual([(t["text"], t["at"][-5:]) for t in self.fake.timers_list], [("call Asha", "18:00")])
        self.order("I meant Ravi", ("timer", {"do": "change", "text": "call Ravi"}))
        self.assertEqual([(t["text"], t["at"][-5:]) for t in self.fake.timers_list], [("call Ravi", "18:00")])

    def test_which_one_it_changes(self):
        self.begin()
        for n, m in (("rice", 20), ("eggs", 6)):
            self.order(f"{m} minutes for the {n}", ("timer", {"do": "set", "minutes": m, "name": n}))
        self.order("two more", ("timer", {"do": "change", "by": 2}))
        self.assertEqual(sorted(self.timers()), [(8, "eggs", ""), (20, "rice", "")])        # the newest
        self.order("the rice needs ten more", ("timer", {"do": "change", "by": 10, "name": "eggs"}))
        self.assertIn("Which one", str(self.box.calls[-4:]))     # his words name another one
        self.assertEqual(sorted(self.timers()), [(8, "eggs", ""), (20, "rice", "")])

    def test_everything_an_order_did_goes_back(self):
        self.begin()
        self.order("calculator, and sound to ten", [opens("calculator"), ("volume", {"level": 10})])
        self.order("put it all back", ("undo", {"all": True}))
        self.assertEqual((self.fake.level, [w for w in self.fake.windows if "calc" in w.exe]), (40, []))

    def test_undo_all_stays_with_one_order(self):
        self.begin()
        self.order("sound to ten", ("volume", {"level": 10}))
        self.order("open calculator", opens("calculator"))
        self.order("undo all that", ("undo", {"all": True}))
        self.assertEqual((self.fake.level, [w for w in self.fake.windows if "calc" in w.exe]), (10, []))

    def test_a_note_he_corrects(self):
        self.begin()
        self.order("note buy oil by friday", ("note", {"text": "Buy oil by Friday."}))
        self.order("saturday", ("note", {"text": "Buy oil by Saturday.", "corrects": True}))
        self.assertIn("is still there too", str(self.box.calls))


class AQuestionGetsAnAnswer(Orders):
    def test_a_click_alone_is_no_answer(self):
        self.fresh(desk(showing="t4"))
        self.order("how many people rated it", ("click", {"id": "e32"}), [("look", {})], say("Two lakh."))
        self.assertEqual(self.box.up, "Two lakh.")

    def test_an_order_ends_with_its_click(self):
        self.fresh(desk(showing="t4"))
        self.order("click the ratings", ("click", {"id": "e32"}))
        self.assertEqual(self.claude.n, 1)


if __name__ == "__main__":
    unittest.main()
