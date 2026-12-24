"""Two orders of his that overlap: the later one wins, whichever lands last (control_later.py).
Real Conversation, a made-up PC, no Claude and no Windows."""
import logging
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fake_tools  # noqa: E402,F401
from jarvis import control_brain as cb, control_later as cl  # noqa: E402
from jarvis.control_parts import Done, Marks, Said  # noqa: E402
from tests.test_control_talk import Script  # noqa: E402

S = {"type": "string"}
N = {"type": "number"}


@Marks.register                              # stands for World, See or Hands
class PC:
    """Timers, a volume, notes, players, boxes and apps. Each says what it holds in the end."""

    def __init__(self):
        self.timers, self.volume, self.muted, self.n = {}, 50, False, 0
        self.notes, self.plays, self.box, self.opened = [], {}, "", []

    def specs(self):
        def spec(name, /, **props):
            return {"name": name, "description": "", "input_schema": {"type": "object", "properties": props}}
        flag = {"type": "boolean"}
        return [spec("timer", do=S, minutes=N, name=S, all=flag, text=S), spec("volume", level=N, by=N, mute=flag, app=S),
                spec("note", text=S), spec("play", query=S, where=S), spec("type_text", id=S, text=S),
                spec("open", items={"type": "array"})]

    def run(self, name, a, said, cancel):
        if name == "timer":
            who = str(a.get("name") or "").lower()
            if a["do"] == "cancel":
                gone = [i for i, (n, _) in self.timers.items() if a.get("all") or not who or n == who]
                for i in gone:
                    del self.timers[i]
                return Done(bool(gone), "Cancelled." if gone else "No timers running.")
            self.n += 1
            i = self.n
            self.timers[i] = (who, a["minutes"])
            return Done(True, "Timer set.", undo=lambda: Done(self.timers.pop(i, None) is not None, "Gone."))
        if name == "volume":
            if a.get("mute") is not None:
                self.muted = a["mute"]
            else:
                self.volume = a["level"] if a.get("level") is not None else self.volume + a["by"]
        elif name == "note":
            self.notes.append(a["text"])
        elif name == "play":
            self.plays[a["where"]] = a["query"]
        elif name == "type_text":
            self.box = a["text"]
        else:
            self.opened += [i["name"] for i in a["items"]]
        return Done(True, "Done.")


def cut(minutes, name=""):
    return ("timer", {"do": "set", "minutes": minutes, **({"name": name} if name else {})})


OFF = ("timer", {"do": "cancel"})


class Overlap(unittest.TestCase):
    def two(self, first, calls1, second, calls2, last):
        """Both are asked before either has landed; `last` lands last (1 or 2)."""
        self.pc, self.script = PC(), Script()
        conv = cb.Conversation(self.script, [self.pc])
        asked, done, out = [threading.Event(), threading.Event()], [threading.Event(), threading.Event()], {}

        def reply(i, calls):
            def go(req):
                asked[i].set()
                asked[1 - i].wait(5)             # the other one was asked too
                if last == i + 1:
                    done[1 - i].wait(5)
                return calls
            return go
        self.script.replies[first.lower()] = [reply(0, calls1), [("say", {"text": "ok"})]]
        self.script.replies[second.lower()] = [reply(1, calls2), [("say", {"text": "ok"})]]

        def turn(i, words):
            try:
                out[i] = conv.turn(Said(words, at=time.monotonic()))
            finally:
                done[i].set()
        ts = [threading.Thread(target=turn, args=(0, first)), threading.Thread(target=turn, args=(1, second))]
        ts[0].start()
        asked[0].wait(5)
        ts[1].start()
        for t in ts:
            t.join(10)
        self.out = out
        return self.pc

    def both_ways(self, first, calls1, second, calls2, get, want):
        for last in (1, 2):
            pc = self.two(first, calls1, second, calls2, last)
            got = get(pc)
            self.assertEqual(got, want, (first, second, f"the {'older' if last == 1 else 'later'} one landed last"))

    def test_a_second_timer_is_a_new_one_unless_his_words_correct(self):
        first = "timer for twelve minutes"
        for second, name in (("remind me in four minutes to switch it off", ""), ("four minute timer and name it rice", "rice"),
                             ("also a timer for four minutes", "")):
            self.both_ways(first, [cut(12)], second, [cut(4, name)], self.minutes, [4, 12])
        for second in ("no, make it four", "wait, make it four minutes", "nahi, chaar"):
            self.both_ways(first, [cut(12)], second, [cut(4)], self.minutes, [4])

    @staticmethod
    def minutes(pc):
        return sorted(m for _, m in pc.timers.values())

    def test_a_timer_he_corrects(self):
        for first, one, second, two in (
                ("give the rice eleven minutes", [cut(11, "rice")], "sorry, make that fourteen",
                 [("timer", {"do": "cancel", "name": "rice"}), cut(14, "rice")]),
                ("give the rice eleven minutes", [cut(11, "rice")], "sorry, make that fourteen", [cut(14, "rice")]),
                ("chawal ke liye gyarah minute ka timer", [cut(11, "chawal")], "nahi, chaudah",
                 [cut(14)]),
                ("chai ke liye gyarah minute", [cut(11)], "arre nahi, chaudah", [OFF, cut(14)]),
                ("\u091a\u093e\u092f \u0915\u0947 \u0932\u093f\u090f 11 \u092e\u093f\u0928\u091f", [cut(11, "\u091a\u093e\u092f")],
                 "no, 14 for the chai", [("timer", {"do": "cancel", "name": "chai"}), cut(14, "chai")]),
                ("wake me in eleven", [cut(11)], "actually fourteen", [cut(14)])):
            self.both_ways(first, one, second, two, self.minutes, [14])

    def test_timers_that_are_no_correction_stay(self):
        for first, one, second, two in (
                ("eleven minutes for the rice", [cut(11, "rice")], "fourteen for the dal", [cut(14, "dal")]),
                ("a timer for eleven minutes", [cut(11)], "a timer for fourteen minutes", [cut(14)]),
                ("eleven minutes for the rice", [cut(11, "rice")], "cancel the dal timer and set fourteen",
                 [("timer", {"do": "cancel", "name": "dal"}), cut(14)]),
                ("eleven minutes for the rice", [cut(11, "rice")], "also fourteen for the rice", [cut(14, "rice")])):
            pc = self.two(first, one, second, two, 2)
            self.assertEqual(self.minutes(pc), [11, 14], (first, second))
        for second, two in (("fourteen for the dal", [cut(14, "dal")]), ("a timer for fourteen minutes", [cut(14)])):
            self.assertEqual(self.minutes(self.two("eleven for the rice", [cut(11, "rice")], second, two, 1)), [11, 14])

    def test_he_wants_none(self):
        self.both_ways("eleven minutes for the rice", [cut(11, "rice")], "forget the timer", [OFF], self.minutes, [])

    def test_the_volume(self):
        for one, two, want in (({"level": 80}, {"level": 20}, 20), ({"by": 10}, {"level": 20}, 20),
                               ({"level": 80}, {"by": -10}, 70), ({"by": 10}, {"by": 10}, 70),
                               ({"level": 80, "app": "spotify"}, {"level": 20, "app": "Spotify"}, 20)):
            self.both_ways("volume there", [("volume", one)], "no, this much", [("volume", two)],
                           lambda pc: pc.volume, want)
        self.both_ways("mute it", [("volume", {"mute": True})], "sound back on", [("volume", {"mute": False})],
                       lambda pc: pc.muted, False)

    def test_what_plays_what_is_typed_what_is_opened(self):
        self.both_ways("play some jazz", [("play", {"query": "jazz", "where": "spotify"})], "put on Lata Mangeshkar",
                       [("play", {"query": "lata", "where": "spotify"})], lambda pc: pc.plays, {"spotify": "lata"})
        typed = [("type_text", {"id": "e1", "text": "Pune"})], "no, Nashik", [("type_text", {"id": "e1", "text": "Nashik"})]
        self.both_ways("write Pune there", *typed, lambda pc: pc.box, "Nashik")
        self.two("open the budget", [("open", {"items": [{"name": "budget"}]})], "sorry, the invoice",
                 [("open", {"items": [{"name": "invoice"}]})], 1)
        self.assertEqual(self.pc.opened, ["invoice"])
        self.two("open the budget", [("open", {"items": [{"name": "budget"}]})], "open the invoice",
                 [("open", {"items": [{"name": "invoice"}]})], 1)
        self.assertEqual(sorted(self.pc.opened), ["budget", "invoice"])

    def test_only_the_step_he_corrects_is_dropped(self):
        pc = self.two("rice eleven minutes and note buy milk", [cut(11, "rice"), ("note", {"text": "buy milk"})],
                      "sorry, fourteen", [cut(14, "rice")], 1)
        self.assertEqual((self.minutes(pc), pc.notes, self.out[0].kind), ([14], ["buy milk"], "done"))

    def test_what_he_is_told_and_what_is_logged(self):
        """The older order shows no box of its own, and the log has the kind, not his words."""
        logging.disable(logging.NOTSET)
        with self.assertLogs("jarvis", "INFO") as logs:
            self.two("rice eleven minutes", [cut(11, "rice"), ("say", {"text": "Eleven minutes for the rice."})],
                     "sorry, fourteen", [cut(14, "rice")], 1)
        self.assertEqual((self.out[0].kind, self.out[1].kind), ("later", "done"))
        self.assertEqual(self.script.n, 3)       # and Claude isn't asked about it again (the third: was that all?)
        self.assertIn("timer not run, a later order", "\n".join(logs.output))
        self.assertNotRegex("\n".join(logs.output), "rice|eleven|fourteen")


class AfterEachOther(unittest.TestCase):
    def test_one_after_the_other_is_as_before(self):
        """No race: Claude knew the first timer, and decides."""
        pc, script = PC(), Script()
        conv = cb.Conversation(script, [pc])
        for words, call in (("rice eleven", cut(11, "rice")), ("rice fourteen too", cut(14, "rice")),
                            ("volume eighty", ("volume", {"level": 80})), ("a bit less", ("volume", {"by": -10}))):
            script.replies[words] = [[call]]
            conv.turn(Said(words, at=time.monotonic()))
        self.assertEqual((sorted(m for _, m in pc.timers.values()), pc.volume), ([11, 14], 70))

    def test_what_goes_on_after_a_question_is_still_the_older_order(self):
        conv = cb.Conversation(Script(), [PC()])
        old, new = Said("volume eighty and the rest", at=1.0), Said("volume twenty", at=2.0)
        conv._ordered_at(old, 1)
        conv._ordered_at(new, 2)
        conv._ordered_at(Said(cb.GO_ON, request=old.request), 3)
        self.assertFalse(conv._orders[old.request].after(conv._orders[new.request]))

    def test_said_first_but_begun_later(self):
        a, b = cl.Order("x", 5, 1.0), cl.Order("y", 4, 2.0)
        self.assertTrue(b.after(a))
        self.assertFalse(a.after(b))


class PartDone(unittest.TestCase):
    def test_another_way_is_a_correction_too(self):
        """"Tell Riya I come at five", then "wait, make it six": the five may not land last."""
        five, six = {"text": "I come at five", "id": "e2"}, {"text": "I come at six", "id": "e2"}
        for words in ("wait, make it six", "make that six", "actually set it to six", "six instead", "usko six kar do",
                      "hmm I'd rather say six"):
            self.assertTrue(cl.overrides(cl.Order("tell Riya I come at five", 1), "type_text", five,
                                         cl.Order(words, 2), six), words)
        for words in ("also make it six for Meera", "tell Meera I come at six", "open the second one"):
            self.assertFalse(cl.overrides(cl.Order("tell Riya I come at five", 1), "type_text", five,
                                          cl.Order(words, 2), six), words)

    def test_undo_brings_back_what_a_step_did_before_it_asked(self):
        did = []

        class Part:
            def specs(self):
                return [{"name": n, "description": "", "input_schema": {"type": "object", "properties": {}}}
                        for n in ("mute", "shut")]

            def run(self, name, args, said, cancel):
                if name == "mute":
                    return Done(True, "Muted.", undo=lambda: did.append("sound") or Done(True, "Sound."))
                return Done(False, "Closed two. Report is not saved.", ask="Save Report, or close it without saving?",
                            need=need, closed=["w1", "w2"], undo=lambda: did.append("windows") or Done(True, "Back."))
        for need in ("choice", "ok"):
            did.clear()
            script = Script()
            script.replies.update({"mute it": [[("mute", {})]], "close all word windows": [[("shut", {})]],
                                   "undo that": [[("undo", {})]]})
            conv = cb.Conversation(script, [Part()])
            conv.turn(Said("mute it"))
            out = conv.turn(Said("close all word windows"))
            self.assertEqual(([n for n, _ in out.did], bool(out.text)), (["shut"], True))
            conv.turn(Said("undo that"))
            self.assertEqual(did, ["windows"], need)
            conv.turn(Said("undo that"))
            self.assertEqual(did, ["windows", "sound"], need)


if __name__ == "__main__":
    unittest.main()
