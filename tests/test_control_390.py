"""Wrong turns of the paid runs of 23 and 24 Dec 2026 (message 390), each with its opposite: a message goes out once, a setting is
put once, a person called by name gets no answer from Jarvis, a question about what was read isn't taken for talk in the room, what he
points at is looked at before he is asked, "scroll up" is done, and a file comes back from the Recycle Bin."""
import json
import re
import shutil
import struct
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

import tests  # noqa: F401 (off Windows: the stand-ins for its modules)
from jarvis import control_brain as cb
from jarvis import control_number, control_risky, control_tier
from jarvis import control_whole as w
from jarvis.control_parts import Said
from scripts.control_talk_check import Talk
from tests.test_control_few_scenes import Steps
from tests.test_control_goes_on import ALL, BOX, LOOK, WORLD, Spoken, go, say, write

MAIL = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Brave", "front": True}],
        "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "Anaya Rao - Keys for the hall - Gmail", "showing": True}],
        "pages": {"t1": "Anaya: Who brings the keys on Sunday?"},
        "elements": {"t1": [{"id": "e1", "label": "Reply", "role": "button"}, {"id": "e2", "label": "Message body", "role": "box"},
                            {"id": "e3", "label": "Send", "role": "button"}]}}
WA = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Brave", "front": True}],
      "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "whatsapp", "title": "WhatsApp", "showing": True}],
      "pages": {"t1": "Anaya"}, "chats": {"t1": {"Anaya": "Anaya: hi", "Kunal": "Kunal: hi"}},
      "elements": {"t1": [{"id": "e1", "label": "Anaya", "role": "link"}, {"id": "e2", "label": "Kunal", "role": "link"},
                          {"id": "e3", "label": "Type a message", "role": "edit"}, {"id": "e4", "label": "Send", "role": "button"}]}}
SEND = ("click", {"id": "e3", "leads_to": "sends"})
LIST = ("elements", {"next": ["type_text", "click"]})


class Talks(Spoken):
    def talk(self, world, *replies):
        super().talk(world, *replies)
        send, self.asked = self.wire.send, []

        def keep(req, emit, stopped):
            self.asked.append("\n".join(json.dumps(c, ensure_ascii=False) for m in req["messages"][-2:] for c in m["content"]))
            if self.wire.replies and self.wire.replies[0] is None:
                self.wire.replies.pop(0)
                return "end_turn", None, ""
            return send(req, emit, stopped)
        self.wire.send = keep
        return self

    def presses(self, id_="e3"):
        return sum(1 for e in self.did if e[0] == "click" and e[1] == id_)


class OnceOnly(Talks):
    """A message going out twice is embarrassing: after it went out, Claude is told so, and the same thing isn't done again."""
    WORDS = "write back that I will bring the keys on Sunday and that she can come at ten, and send it"

    def test_a_second_press_on_send_in_the_same_order_is_not_done(self):
        self.talk(MAIL, [LIST], [write("e2", "I will bring the keys, come at ten.", False), SEND], [LIST], [SEND], [LIST], [SEND], ALL)
        self.hears(self.WORDS)
        self.assertEqual(self.presses(), 1)
        self.assertIn("The message went out with that, once", self.asked[2])
        self.assertGreater(self.left(), 0)       # and the order is over with it

    def test_enter_and_then_the_button_or_the_other_way_round(self):
        text = "I will bring the keys, come at ten."
        self.talk(WORLD, [LIST], [write("e10", text)], [("click", {"id": "e11", "leads_to": "sends"})], ALL).hears(
            "tell this one that I will bring the keys and that it should come at ten, not before")
        self.assertEqual((len(self.sent()), self.presses("e11")), (1, 0))
        self.talk(WORLD, [LIST], [write("e10", text, False), ("click", {"id": "e11", "leads_to": "sends"})], [write("e10", text)], ALL).hears(
            "tell this one that I will bring the keys and that it should come at ten, not before")
        self.assertEqual((len(self.sent()), self.presses("e11")), (1, 1))

    def test_a_later_send_for_the_same_text_comes_back_first(self):
        self.talk(MAIL, [LIST], [write("e2", "I will bring the keys, come at ten.", False), SEND], ALL, [SEND], say("It went out already."))
        self.hears(self.WORDS)
        out = self.hears("yes, looks fine, send it")
        self.assertEqual((self.presses(), out.kind), (0, "said"))
        self.assertIn("already", out.text)

    def test_a_new_line_in_the_box_sends_nothing(self):
        self.talk(WORLD, [LIST], [write("e10", "I will bring the keys, come at ten.", False), ("press_keys", {"keys": "shift+enter"})],
                  [("press_keys", {"keys": "enter"})], ALL).hears("tell this one that I will bring the keys and that it should come at ten, not before")
        self.assertNotIn("The message went out", self.asked[2])
        self.assertIn(("keys", "enter"), self.did)

    def test_a_name_looked_up_is_no_message_that_went_out(self):
        world = json.loads(json.dumps(WA))
        world["elements"]["t1"].append({"id": "e9", "label": "Search or start a new chat", "role": "edit"})
        for steps in ([write("e9", "Kunal")], [write("e9", "Kunal", False), ("press_keys", {"keys": "enter"})]):
            self.talk(world, [LIST], steps, [write("e3", "Rehearsal is at six.")], ALL).hears("tell Kunal that rehearsal is at six")
            self.assertNotIn("The message went out", self.asked[2])
            self.assertIn("The message went out", self.asked[3])

    def test_a_message_that_says_the_opposite_is_another_one(self):
        self.assertFalse(w.alike("I will bring the keys on Sunday at ten", "I will not bring the keys on Sunday at ten"))

    def test_he_wants_it_again(self):
        self.talk(MAIL, [LIST], [write("e2", "I will bring the keys, come at ten.", False), SEND], ALL, [SEND], [SEND], ALL)
        self.hears(self.WORDS)
        self.hears("send that to her once more, she deleted it")
        self.assertEqual(self.presses(), 1)

    def test_other_words_and_other_people_are_no_repeat(self):
        self.talk(WORLD, [write("e10", "Celadon it is.")], [write("e10", "And order 12 kilos of it.")], ALL).hears(
            "tell this one celadon it is, and in a second message that it should order twelve kilos of it")
        self.assertEqual(len(self.sent()), 2)
        self.assertFalse(w.alike("the rate is Rs 310 and it takes 6 days", "the rate is Rs 545 and it takes 6 days"))
        self.assertTrue(w.alike("Blue backs for the cards please", "Blue backs for the cards, please."))
        self.talk(WA, [LIST], [("click", {"id": "e1", "leads_to": "opens"}), write("e3", "Rehearsal is at six.")],
                  [("click", {"id": "e2", "leads_to": "opens"}), write("e3", "Rehearsal is at six.")], [write("e3", "Rehearsal is at six.")], ALL)
        self.hears("tell Anaya that rehearsal is at six and then tell Kunal the same thing in his chat")
        self.assertEqual(len(self.sent()), 2)

    def test_the_same_words_in_a_new_order_go_at_once(self):
        self.talk(WORLD, [write("e10", "Go on.")], [write("e10", "Go on.")]).hears("tell it to go on")
        self.hears("tell it to go on")
        self.assertEqual(len(self.sent()), 1)


class OneValue(Talks):
    """"Too loud" put the volume at 20, and the question whether that was all brought it to 10: the next "a bit more" was too little."""
    LOUD = {"windows": [{"id": "w1", "exe": "Spotify.exe", "title": "Spotify", "front": True}],
            "playing": {"where": "Spotify", "title": "Drums"}, "volume": 95}
    WORDS = "whoa that's way too much, bring it down, like really down"

    def test_the_closing_question_sets_it_no_second_time(self):
        self.talk(self.LOUD, [("volume", {"level": 20})], [("volume", {"level": 10})], ALL).hears(self.WORDS)
        self.assertEqual(self.pc.pc.vol if hasattr(self.pc.pc, "vol") else self.pc.world.snapshot().slow.volume, 20)
        self.assertIn("he has said nothing since", self.asked[2])

    def test_his_own_second_value_and_his_next_words_count(self):
        volume = lambda: self.pc.world.snapshot().slow.volume  # noqa: E731
        self.talk(self.LOUD, [("volume", {"level": 60})], [("volume", {"level": 20})], [("volume", {"level": 20})], ALL)
        self.hears("bring it to sixty first, let me hear it, and after that all the way to twenty please")
        self.assertEqual(volume(), 20)
        self.talk(self.LOUD, [("volume", {"level": 20})], [("volume", {"by": 10})]).hears("volume 20")
        self.hears("a bit more")
        self.assertEqual(volume(), 30)


class ForWhom(Talks):
    """Words for somebody in the room stay untouched, a question about the work in front is answered."""

    def test_an_answer_that_only_speaks_of_the_person_he_calls_is_not_shown(self):
        out = self.talk(WORLD, say("I know nothing about Farah."), say("I know nothing about Farah, ask her. The chat still waits."), ALL).hears(
            "Farah tu aa rahi hai ya nahi, bata de")
        self.assertEqual((out.kind, out.text, self.left()), ("not_for_me", "", 1))
        self.assertNotIn("answer it now", self.asked[1])

    def test_it_may_still_say_that_they_were_for_it(self):
        out = self.talk(WORLD, say("Yes, the kiln chat is open."), say("Yes, the kiln chat is open."), ALL).hears("Buddy can you see the kiln chat")
        self.assertEqual(out.kind, "said")

    def test_a_question_about_the_chat_he_wrote_to_is_looked_at_again(self):
        self.talk(WORLD, [write("e10", "It is celadon.")], [("not_for_me", {})], [LOOK], say("Twelve kilos.")).hears("tell it celadon")
        out = self.hears("ab kitna kilo lagega, usne nikaala?")
        self.assertEqual((out.kind, out.text), ("said", "Twelve kilos."))
        self.assertIn("wrote into t1", self.asked[2])

    def test_a_word_of_what_was_read(self):
        self.talk(WORLD, [go("t2")], [LOOK], say("Celadon."), [("not_for_me", {})], say("4 of 6 pots.")).hears("go to the glaze chat and tell me what won")
        self.assertEqual(self.hears("how many pots was that").text, "4 of 6 pots.")

    def test_talk_in_the_room_stays_untouched(self):
        for words in ("Farah did you eat the pots", "I'll be there in five minutes, just start without me", "is the door locked"):
            self.talk(WORLD, [go("t2")], [LOOK], say("Celadon."), [("not_for_me", {})], say("no")).hears("go to the glaze chat and tell me what won")
            self.assertEqual((self.hears(words).kind, self.left()), ("not_for_me", 1), words)
        # it says so a second time: that is taken
        self.talk(WORLD, [write("e10", "It is celadon.")], [("not_for_me", {})], [("not_for_me", {})], say("no")).hears("tell it celadon")
        self.assertEqual((self.hears("what are we eating tonight").kind, self.left()), ("not_for_me", 1))


class PointsAtTheScreen(Talks):
    """What "it" is stands in front of him: looked at before he is asked."""

    def test_he_is_asked_only_after_a_look(self):
        out = self.talk(WORLD, [("ask", {"question": "What shall I say to whom?"})], [LOOK], [write("e10", "Celadon.")], ALL).hears("isko celadon bol de")
        self.assertEqual((out.kind, len(self.sent())), ("done", 1))
        self.assertIn("points at: t1", self.asked[0])
        self.assertIn("you haven't read it", self.asked[1])

    def test_what_stays_open_is_asked(self):
        ask = [("ask", {"question": "Which of the two glazes?"})]
        out = self.talk(WORLD, ask, [LOOK], ask, ALL).hears("isko wahi wala bol de")
        self.assertEqual((out.kind, self.left()), ("asked", 1))

    def test_in_a_folder_there_is_nothing_that_says_it(self):
        folder = {"windows": [{"id": "w1", "exe": "explorer.exe", "title": "Pictures", "front": True}]}
        out = self.talk(folder, [("ask", {"question": "Do what with it?"})], ALL).hears("isko thoda woh kar do")
        self.assertEqual((out.kind, self.left()), ("asked", 1))

    def test_the_files_he_names_lie_in_the_folder_in_front(self):
        folder = {"windows": [{"id": "w1", "exe": "explorer.exe", "title": "Pictures", "front": True}],
                  "files": [{"path": "Pictures/dark_tent_1.jpg", "days": 4, "size": 1}, {"path": "Pictures/picnic.jpg", "days": 4, "size": 1}]}
        ask = [("ask", {"question": "What are they called?"})]
        out = self.talk(folder, ask, [("find_files", {"name": "dark tent"})], ask, ALL).hears("jo andheri wali photo hai usko kholo")
        self.assertEqual((out.kind, self.left()), ("asked", 1))
        self.assertIn("a folder is in front of him (w1)", self.asked[1])

    def test_a_question_about_something_else_goes_at_once(self):
        out = self.talk(WORLD, [("ask", {"question": "Which song?"})], ALL).hears("play that song from yesterday")
        self.assertEqual((out.kind, self.left()), ("asked", 1))
        for words, here in (("isko blue bol de", True), ("answer this one", True), ("yahan likh do", False), ("play some music", False),
                            ("is the kiln hot", False), ("usko message bhejo", False)):
            self.assertEqual(w.points_here(Said(words)), here, words)


class ScrollsUp(Talks):
    LONG = {**WORLD, "more": {"t1": {"to": "up", "parts": ["You: first glaze?\nClaude: Tenmoku."]}}}
    WORDS = "is chat mein upar tak scroll karke dekho, sabse pehle kaunsa glaze bola tha"

    def test_it_was_told_to_scroll_and_only_read(self):
        out = self.talk(self.LONG, [LOOK], say("Only celadon shows, I didn't scroll."), [("scroll", {"to": "top"})], [LOOK], say("Tenmoku.")).hears(self.WORDS)
        self.assertEqual((out.kind, out.text.splitlines()[-1]), ("said", "Tenmoku."))
        self.assertIn("has to be scrolled", self.asked[2])

    def test_no_scrolling_asked_for_or_done_already(self):
        self.assertEqual(self.talk(self.LONG, [LOOK], say("It asks for a glaze."), ALL).hears("what does this one ask").kind, "said")
        self.assertEqual(self.left(), 1)
        self.talk(self.LONG, [("scroll", {"to": "top"})], [LOOK], say("Tenmoku."), ALL).hears(self.WORDS)
        self.assertEqual(self.left(), 1)
        self.talk(self.LONG, [LOOK], say("It asks for a glaze."), ALL).hears("don't scroll, what does it ask")
        self.assertEqual(self.left(), 1)


class OutOfTheBin(unittest.TestCase):
    """"Undo" for a file that it put into the Recycle Bin: exactly that one goes back to its place."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "bin").mkdir()
        self.items = []

    def put(self, name, was, when, version=2):
        """A thing in the Recycle Bin as Windows keeps it: $R..., its note $I..., and the shell's object."""
        lies = self.dir / "bin" / f"$R{name}"
        lies.write_text(name, encoding="utf-8")
        raw = was.encode("utf-16-le") + b"\0\0"
        note = struct.pack("<qqq", version, 1, int((when + 11644473600) * 1e7))
        note += raw.ljust(520, b"\0") if version == 1 else struct.pack("<i", len(raw) // 2) + raw
        (self.dir / "bin" / f"$I{name}").write_bytes(note)

        class Item:
            def InvokeVerb(self, verb):
                assert verb == "undelete"
                shutil.move(lies, was)
        self.items.append((str(lies), Item()))

    def pc(self):
        pc = control_risky.RiskyPC()
        pc.bin_items = lambda: self.items
        pc.has_bin = lambda path: True
        return pc

    def test_the_newest_from_that_very_place(self):
        at, now = str(self.dir / "clip.mp4"), time.time()
        for version in (1, 2):
            self.items = []
            self.put(f"old{version}.mp4", at, now - 90)
            self.put(f"new{version}.mp4", at, now + 0.1, version)
            self.put(f"else{version}.mp4", str(self.dir / "other" / "clip.mp4"), now + 1)
            self.assertTrue(self.pc().restore(at, now))
            self.assertEqual(Path(at).read_text(encoding="utf-8"), f"new{version}.mp4")
            self.assertFalse(self.pc().restore(at, now))         # something stands there now
            Path(at).unlink()

    def test_only_an_older_one_or_a_broken_note_is_left_alone(self):
        at, now = str(self.dir / "clip.mp4"), time.time()
        self.put("old.mp4", at, now - 90)
        (self.dir / "bin" / "$Iold2").write_bytes(b"xx")
        self.items.append((str(self.dir / "bin" / "$Rold2"), None))
        self.assertFalse(self.pc().restore(at, now))
        self.assertEqual(control_risky.came_from(b"xx"), ("", 0.0))

    def test_the_step_has_its_way_back(self):
        at = str(self.dir / "clip.mp4")
        Path(at).write_text("film", encoding="utf-8")
        pc = self.pc()
        pc.delete = lambda path, for_good: (Path(path).unlink(), self.put("clip.mp4", path, time.time()))[1] is None
        risky = control_risky.Risky(world=unittest.mock.Mock(file_path=lambda i: at), pc=pc)
        done = risky._delete_files({"ids": ["f1"]}).go()
        self.assertTrue(done.ok and done.undo is not None and not Path(at).exists())
        got = done.undo()
        self.assertTrue(got.ok and Path(at).exists(), got.text)
        # the bin was emptied: said at once, with no way that could be tried again
        Path(at).unlink()
        self.items = []
        got = done.undo()
        self.assertFalse(got.ok)
        self.assertIn("Restore on a right click", got.text)
        self.assertNotIn(str(self.dir), got.text)

    def test_what_he_deleted_there_himself_afterwards_is_not_it(self):
        at, now = str(self.dir / "clip.mp4"), time.time()
        self.put("ours.mp4", at, now + 0.1)
        self.put("his.mp4", at, now + 60)
        self.assertTrue(self.pc().restore(at, now))
        self.assertEqual(Path(at).read_text(encoding="utf-8"), "ours.mp4")

    def test_terminate_in_the_middle(self):
        paths, stop, moved = [str(self.dir / f"{i}.txt") for i in "abc"], threading.Event(), []
        pc = unittest.mock.Mock(mark=lambda p: "" if p in moved else "x", has_bin=lambda p: True, is_folder=lambda p: False)

        def delete(p, for_good):
            moved.append(p)
            len(moved) == 2 and stop.set()
            return True

        def restore(p, since):
            moved.remove(p)
            stop.set()
            return True
        pc.delete, pc.restore = delete, restore
        risky = control_risky.Risky(world=unittest.mock.Mock(file_path=lambda i: paths[int(i[1])]), pc=pc)
        done = risky._delete_files({"ids": ["f0", "f1", "f2"]}).go(cancel=stop)
        self.assertEqual((done.ok, moved), (False, paths[:2]))
        self.assertIsNotNone(done.undo)          # "undo" is about these two, not about the step before
        stop.clear()
        got = done.undo(cancel=stop)
        self.assertEqual((got.ok, moved), (False, paths[1:2]))

    def test_deleted_and_undone_in_the_talk(self):
        self.addCleanup(control_tier.set_from, {})
        control_tier.set_from({"asks": "few"})
        world = {"windows": [{"id": "w1", "exe": "explorer.exe", "title": "Downloads", "front": True}],
                 "files": [{"path": "Downloads/kite_film.mp4", "days": 9, "size": 900}, {"path": "Downloads/kite.txt", "days": 9, "size": 1}]}
        talk = Talk(world, Steps([("find_files", {"name": "kite film"})], [("delete_files", {"ids": ["f1"]})], [], [("undo", {})], []))
        for words, there in (("delete the kite film", 1), ("no wait, bring it back", 2)):
            task = talk.start(words)
            task["thread"].join(20)
            self.assertEqual((task["error"], len(talk.pc.files)), (None, there), words)
        self.assertEqual(talk.pc.bin, [])

    def test_gone_for_good_has_no_way_back(self):
        pc = self.pc()
        pc.has_bin, pc.mark, pc.delete = (lambda p: False), (lambda p: "x"), (lambda p, g: g)
        done = control_risky.Risky(world=unittest.mock.Mock(file_path=lambda i: "F:/Movies/a.txt"), pc=pc)._delete_files({"ids": ["f1"]}).go()
        self.assertTrue(done.ok and done.undo is None)


class NeverASilentNothing(Talks):
    """The paid run of 24 Dec: one answer with a "want" and no step, no word: "Done." to a question."""
    WANT = ("want", {"now": [{"be": "told", "what": "the first name"}]})

    def test_it_goes_back_once(self):
        for empty in ([self.WANT], ALL, [self.WANT, *ALL]):
            out = self.talk(WORLD, empty, say("Midnight Tailor."), ALL).hears("and what was the very first name it came up with")
            self.assertEqual((out.kind, out.text, self.left()), ("said", "Midnight Tailor.", 1), empty)
            self.assertIn("Nothing was done, nothing was read", self.asked[1])

    def test_twice_nothing_is_said_so(self):
        for words, kind, text in (("what was the very first name", "failed", "no answer"), ("make it nicer", "said", "I did nothing")):
            for second in (ALL, [self.WANT], None):          # None: not one word, no call
                out = self.talk(WORLD, [self.WANT], second, ALL).hears(words)
                self.assertEqual((out.kind, self.left()), (kind, 1), words)
                self.assertIn(text, out.text)

    def test_a_question_that_only_got_a_step_is_answered(self):
        out = self.talk(WORLD, [go("t2")], ALL, say("Celadon."), ALL).hears("go to the glaze chat and tell me what won")
        self.assertEqual((out.kind, out.text), ("said", "Celadon."))

    def test_an_order_that_is_done_says_nothing_more(self):
        out = self.talk(WORLD, [go("t2")], ALL, say("no")).hears("open the glaze chat please, the one with the colours")
        self.assertEqual((out.kind, self.left()), ("done", 1))


class HandedOver(Talks):
    """The stronger model costs twenty times as much: only when it is needed, and with a cache that ends soon."""

    def models(self, *replies, words="is there anything about a parade in here", up="sonnet"):
        reqs, fly = [], cb.Conversation.request

        def request(conv, *a, **k):
            reqs.append(fly(conv, *a, **k))
            return reqs[-1]
        with unittest.mock.patch.object(cb.Conversation, "request", request), unittest.mock.patch.dict(cb.SWITCHES, {"up": up}):
            self.talk(WORLD, *replies).hears(words)
        return [("sonnet" in r["model"], r["system"][0]["cache_control"].get("ttl", "5m")) for r in reqs]

    def test_one_search_without_a_hit_stays_with_the_quick_one(self):
        none = lambda w: [("find", {"text": w})]  # noqa: E731
        self.assertEqual(self.models(none("parade"), say("No, nothing.")), [(False, "1h")] * 2)
        self.assertEqual(self.models(none("parade"), none("march"), say("No, nothing.")), [(False, "1h")] * 2 + [(True, "5m")])

    def test_a_step_that_failed_goes_to_the_stronger_one_at_once(self):
        self.assertEqual(self.models([go("t9")], say("There is no such tab."), words="switch to that other tab over there please now")[:2],
                         [(False, "1h"), (True, "5m")])

    def test_a_message_that_went_out_stands_in_the_orders(self):
        self.talk(WORLD, [write("e10", "It is celadon.")], ALL, say("Yes.")).hears("tell it celadon")
        self.hears("did that go out")
        self.assertIn("its message went out, from t1", self.asked[-1])
        self.talk(WORLD, [write("e10", "It is celadon.", False)], ALL, ALL, say("No.")).hears("write celadon in the box, don't send it")
        self.hears("did that go out")
        self.assertNotIn("its message went out", self.asked[-1])


class SaidToBeSent(Talks):
    """The paid run of 24 Dec: "The reply is already sent", and it only stood in the mail's box."""

    def test_enter_in_a_mail_sends_nothing(self):
        self.talk(MAIL, [write("e2", "Done, I'll pay tonight.")], ALL, [SEND], ALL).hears("write back saying done, I'll pay tonight, nothing else for now")
        self.assertNotIn("went out", self.asked[1])
        self.assertIn("its text stands in the box of t1, NOT sent", self.asked[1])
        self.hears("looks ok... send")
        self.assertIn("NOT sent", self.asked[2])
        self.assertEqual(self.presses(), 1)

    def test_after_the_press_it_is_sent(self):
        self.talk(MAIL, [write("e2", "Done, I'll pay tonight.", False)], ALL, [SEND], ALL, say("Yes.")).hears("write back saying done, I'll pay tonight")
        self.hears("looks ok, now please send that off to her")
        self.hears("did that go out")
        self.assertIn("its message went out, from t1", self.asked[-1])
        self.assertNotIn("NOT sent", self.asked[-1])


class AskedOnce(Talks):
    """ai_ask sends as well: "something went wrong, send it again" on the page is no order of his."""
    ASK = [("ai_ask", {"prompt": "The third reed is out of tune. How do I fix it?", "app": "claude", "chat": "same"})]
    AGAIN = [("ai_ask", {"prompt": "The third reed is out of tune, how do I fix it", "chat": "same"})]

    def out(self):
        return sum(len(v) for v in self.pc.pc.sent.values())

    def test_the_same_question_goes_back(self):
        out = self.talk(WORLD, self.ASK, [LOOK], self.AGAIN, say("It says that something went wrong."), ALL).hears(
            "tell this one the third reed is out of tune, how do I fix that")
        self.assertEqual((self.out(), out.kind), (1, "said"))
        self.assertIn("the page asks for it is no reason", self.asked[3])

    def test_a_new_order_and_another_question_go(self):
        other = [("ai_ask", {"prompt": "What does a new reed cost in Pune?", "chat": "same"})]
        self.talk(WORLD, self.ASK, other, ALL, self.AGAIN, ALL).hears("tell this one the third reed is out of tune, and then ask it what a new one costs in Pune")
        self.assertEqual(self.out(), 2)
        self.hears("it gave an error, send the same message once more")
        self.assertEqual(self.out(), 3)


class MayI(Talks):
    """"If I've got a pdf of the bill open that one", and it asks "Should I open it?"."""
    PC = {"windows": [{"id": "w1", "exe": "notepad.exe", "title": "todo - Notepad", "front": True}],
          "files": [{"path": "Downloads/tent_receipt.pdf", "days": 3, "size": 1}]}
    FIND = [("find_files", {"name": "tent receipt"})]

    def test_what_he_ordered_is_done_without_asking(self):
        out = self.talk(self.PC, self.FIND, [("ask", {"question": "I found tent_receipt.pdf. Should I open it?"})],
                        [("open", {"items": [{"kind": "file", "name": "tent_receipt.pdf"}]})], ALL).hears("if there is a receipt for the tent open it, else search for one")
        self.assertEqual(out.kind, "done")
        self.assertIn("do it now without asking", self.asked[2])

    def test_the_same_at_the_end_of_an_answer(self):
        said = "No receipt is open, so I searched. I found one: Downloads, tent_receipt.pdf, 1 MB. Should I open it?"
        out = self.talk(self.PC, self.FIND, [("say", {"text": said})], [("open", {"items": [{"kind": "file", "name": "tent_receipt.pdf"}]})],
                        ALL).hears("if there is a receipt for the tent open it, else search for one")
        self.assertEqual(out.kind, "done")
        self.assertIn("do it now without asking", self.asked[2])
        for order, text in (("is there a receipt for the tent somewhere", said), ("if there is a receipt for the tent open it, else search for one", "There is none.")):
            out = self.talk(self.PC, self.FIND, [("say", {"text": text})], ALL).hears(order)
            self.assertEqual((out.kind, self.left()), ("said", 1), text)

    def test_a_real_question_and_a_second_one_are_asked(self):
        for q in ("Should I open the old or the new one?", "What should I search for?"):
            out = self.talk(self.PC, self.FIND, [("ask", {"question": q})], ALL).hears("if there is a receipt for the tent open it, else search for one")
            self.assertEqual((out.kind, self.left()), ("asked", 1), q)
        ask = [("ask", {"question": "Shall I open it?"})]
        out = self.talk(self.PC, self.FIND, ask, ask, ALL).hears("is there a receipt for the tent somewhere")
        self.assertEqual((out.kind, self.left()), ("asked", 1))


class OffByOne(unittest.TestCase):
    """"Ek litre 180 ka, aur diye pachhattar" (75) went out as 76: 75 and the "ek" passed for a sum."""

    def test_one_more_is_a_slip_unless_he_adds(self):
        his = "isko bata do ek litre 180 ka hai aur diye pachhattar hain"
        for name, key in (("type_text", "text"), ("ai_ask", "prompt")):
            self.assertEqual(control_number.odd(name, {key: "One litre costs Rs 180 and there are 76 lamps."}, [his]), "75")
            self.assertEqual(control_number.odd(name, {key: "One litre costs Rs 180 and there are 75 lamps."}, [his]), "")
        self.assertEqual(control_number.odd("type_text", {"text": "76"}, ["75 plus 1"]), "")
        self.assertEqual(control_number.odd("type_text", {"text": "76 lamps in total"}, ["one lamp and 75 lamps, the total"]), "")


if __name__ == "__main__":
    unittest.main()
