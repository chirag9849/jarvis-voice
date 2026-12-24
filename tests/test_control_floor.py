"""Control mode: who has the floor (jarvis.control_floor, attack 7 letter A). While he speaks, and until his words are
read, nothing that can't be taken back is done; what isn't clearly a yes or another matter is asked once more.
Real listener, session, queue and conversation; the recognisers, Claude, the box and the world are fakes."""
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from control_stopwords import BEHIND, Case, HARMLESS, OK, RISKY  # noqa: E402
from jarvis import control_allow, control_floor, control_live, control_voice  # noqa: E402
from test_control_live import WAIT  # noqa: E402
from test_control_talk import PC_NOW  # noqa: E402


class A(Case):
    def runTest(self): pass

    def setUp(self):
        super().setUp()                                        # his setting: the voice check is off, so Claude is asked ahead
        self.lis.voice.cfg, self.lis.voice.enrolled = {"enabled": False}, False

    def risky(self, order=RISKY):
        """The message order is inside a harmless step; its send is the next step."""
        self.claude.replies[order] = [[("tap", {}), ("send", {})], OK]
        self.begin()
        self.say(order)
        self.assertTrue(self.part.entered.wait(WAIT))
        return self.app.control

    def let(self, s=0.35):
        self.part.release.set()
        time.sleep(s)
        return list(self.part.sent)

    def live(self, text, n=6):
        self.lis.online.text = text
        self.blocks(n, speech=True)


class Control(A):
    def test_control_stop_is_kept(self):
        self.risky(); self.speak("stop"); time.sleep(.1)
        self.assertEqual(self.let(), [])

    def test_control_without_words_it_is_sent(self):
        self.risky()
        self.assertEqual(self.let(), ["Asha"])


class Unclear(A):
    """1. His last words are known, and nothing here knows what they mean."""
    def one(self, words):
        self.risky(); self.speak(words); time.sleep(.1)
        self.assertEqual(self.let(), [], words)

    def test_let_me_read_it_first(self): self.one("let me read it first")
    def test_pehle_dikha(self): self.one("pehle dikha")
    def test_meant_for_riya(self): self.one("that was meant for Riya")
    def test_typo(self): self.one("there is a typo in it")
    def test_is_that_the_right(self): self.one("is that the right Asha")
    def test_show_me_first(self): self.one("show me the message first")
    def test_ask_me_before(self): self.one("ask me before you send it")
    def test_half(self): self.one("and the")


class ClaudeLate(A):
    """Claude, asked ahead, says stop_running for the unclear line, one second later."""
    def test_claude_says_stop_but_late(self):
        self.risky()
        def slow(req):
            time.sleep(0.8)
            return [("stop_running", {})]
        self.claude.replies["there is a typo in it"] = [slow, OK]
        self.speak("there is a typo in it"); self.part.release.set()
        time.sleep(1.6)
        self.assertEqual(self.part.sent, [])


class Sound(A):
    """2. Music plays, or he is in a call."""
    def play(self):
        self.pc.run_s = 5.0
        self.pc.is_playing = True
        for n in ("playing", "sounding"):
            if hasattr(self.pc, n) and not callable(getattr(self.pc, n)):
                setattr(self.pc, n, True)

    def test_no_stop_over_music(self):
        self.risky(); self.play()
        with mock.patch.object(type(self.pc), "playing", lambda s: True):
            # the loopback check says: a voice in the room, over the music (control_live._from_room)
            self.lis.echo = types.SimpleNamespace(room_check=lambda: {"verdict": "voice"})
            self.speak("no no stop"); time.sleep(.1)
            self.assertEqual(self.let(), [])

    def test_hey_jarvis_still_speaking_over_music(self):
        c = self.risky(); self.play()
        with mock.patch.object(type(self.pc), "playing", lambda s: True):
            self.app.scribe.now = self.final.now = "don't send that"
            self.wake(); self.live("don't"); self.live("don't send")
            got = self.let()
            self.lis.online.text = "don't send that"; self.blocks(3)
            self.assertEqual(got, [])

    def test_hey_jarvis_still_speaking_in_a_call(self):
        self.risky(); self.pc.call = "Zoom"
        time.sleep(1.2)
        self.app.scribe.now = self.final.now = "don't send that"
        self.wake(); self.live("don't"); self.live("don't send")
        self.assertEqual(self.let(), [])


class Time(A):
    """3. The hold is a clock."""
    def test_onset_only_no_live_word_yet(self):
        self.risky(); self.live("", 8)
        self.assertEqual(self.let(), [])

    def test_hey_jarvis_and_no_word_yet(self):
        self.risky(); self.wake()
        self.assertEqual(self.let(), [])

    def test_slow_hearing(self):
        self.risky()
        c = self.app.control; real = c._hear; gate = threading.Event(); self.addCleanup(gate.set)
        c._hear = lambda u, alt: (gate.wait(WAIT), real(u, alt))
        with mock.patch("jarvis.control_floor.TALK_S", 9.0):
            self.app.scribe.now = self.final.now = "no don't send it"
            self.live("no don't send it", 12); self.lis.vad.speech = False; self.blocks(8)
            self.part.release.set(); time.sleep(1.2)
            sent = list(self.part.sent); gate.set()
        self.assertEqual(sent, [], "his words were not yet read")

    def test_released_by_the_line_before(self):
        """Two lines: the first is decided (nothing) while he already speaks the second."""
        self.risky()
        c = self.app.control; real = c._hear; gate = threading.Event(); self.addCleanup(gate.set)
        c._hear = lambda u, alt: (gate.wait(WAIT), real(u, alt))
        self.app.scribe.now = self.final.now = "hmm okay"
        self.live("hmm okay", 12); self.lis.vad.speech = False; self.blocks(10)
        self.app.scribe.now = self.final.now = "no don't"
        self.live("no don't", 6)                               # still speaking
        gate.set(); time.sleep(.3)
        self.assertEqual(self.let(), [])


class Queue(A):
    def test_risky_one_starts_while_he_speaks(self):
        """A harmless order runs, the message waits; he speaks, the first ends, the message goes."""
        self.claude.replies[HARMLESS] = [[("tap", {})], OK]
        self.claude.replies[BEHIND] = [[("send", {"to": "Riya"})], OK]
        self.begin(); c = self.app.control
        self.say(HARMLESS); self.assertTrue(self.part.entered.wait(WAIT))
        self.say(BEHIND); self.until(lambda: c.session.waiting)
        self.live("bun the"); self.live("bun the caro")          # Hindi, garbled here
        self.assertEqual(self.let(0.6), [])


class Allowed(A):
    def ask(self):
        self.claude.replies["message asha hi"] = [[("send", {})], OK]
        self.begin(); self.say("message asha hi"); self.idle()
        self.assertTrue(self.talk.permit.waits)
        time.sleep(.1)

    def test_no_wait_begun_before_allowed_is_carried_out(self):
        self.ask()
        c = self.app.control; conv = self.talk.conv; real = conv._go
        at, gate = threading.Event(), threading.Event(); self.addCleanup(gate.set)
        def go(done, cancel=None):
            at.set(); gate.wait(WAIT); return real(done, cancel)
        conv._go = go
        self.say("allowed"); self.assertTrue(at.wait(WAIT), self.box.calls[-4:])
        self.live("no"); self.live("no wait")
        gate.set(); time.sleep(.35)
        self.assertEqual(self.part.sent, [])

    def test_unclear_words_at_the_question_send_nothing(self):
        for w in ("let me read it first", "hmm okay", "yes it is raining", "haan", "allowed to park here", "he is not allowed"):
            with self.subTest(w):
                self.part.sent.clear()
                self.setUp() if not hasattr(self, "claude") else None
                if self.app.control is None: self.ask()
                self.tell(w); self.assertEqual(self.part.sent, [])


    def test_no_wait_while_allowed_is_still_being_heard(self):
        """Nothing slowed but the hearing of "allowed" itself (0.6 s); "no wait" comes right behind it."""
        self.ask()
        c = self.app.control; real = c._hear
        c._hear = lambda u, alt: (time.sleep(.6), real(u, alt))
        self.say("allowed", settle=False)
        self.app.scribe.now = self.final.now = "no wait"
        self.live("no", 3); self.live("no wait", 3)            # he is saying it now
        time.sleep(.9)
        self.assertEqual(self.part.sent, [])


class AfterAll(A):
    """Nothing is still hanging when it is counted; and the price: what must still go."""
    def end(self, words, reply=None):
        self.risky()
        if reply: self.claude.replies[words] = [reply, OK]
        self.speak(words); self.part.release.set(); self.all_over(); time.sleep(.3); self.all_over()
        return self.part.sent

    def test_typo_at_the_very_end(self):
        self.assertEqual(self.end("there is a typo in it"), [])
        self.assertTrue(self.talk.permit.waits, "he is asked again")

    def test_then_allowed_sends_it_once(self):
        self.end("there is a typo in it"); time.sleep(.7)
        self.tell("allowed"); self.assertEqual(self.part.sent, ["Asha"])

    def test_an_order_of_its_own_does_not_stop_it(self):
        self.assertEqual(self.end("open spotify", [("open", {"items": [{"name": "spotify"}]})]), ["Asha"])


class Again(A):
    def test_stop_then_new_order_then_stop(self):
        self.risky(); self.speak("stop"); self.all_over()
        self.part.entered.clear(); self.part.release.clear()
        self.say(RISKY); self.assertTrue(self.part.entered.wait(WAIT))
        self.speak("stop"); time.sleep(.1)
        self.assertEqual(self.let(), [])


FRESH = """oops|galat hai|wait wait|hm|uh|arre yaar|one sec|that's not what I meant to write|she blocked me anyway|kal subah bhejenge|
not like that|pehle padh ke suna|I forgot the attachment|the time is wrong|make it nine instead|isme naam galat likha hai|read me what you wrote|
who is that going to|kya likha tune|let me think|I'll do it myself|main khud kar lunga|it should say Friday|too harsh|sounds rude|
usko mat batana abhi|she is sitting next to me|give me the phone|add a smiley|kisko|change hi to hello|is that the office group|
rehne de|the other number|mummy aa rahi hai|not from this account|check the spelling|sorry sorry|what|hai na""".replace("\n", "").split("|")
OTHER = {"open spotify": [("open", {"items": [{"name": "spotify"}]})], "what time is it": [("say", {"text": "Ten."})],
         "turn the volume up": [("volume", {"by": 10})], "play the next song": [("media", {"do": "next"})],
         "is it raining": [("search", {"query": "rain now"})]}


class Lines(AfterAll):
    locals().update({n: None for n in dir(AfterAll) if n.startswith("test_")})

    def fresh(self):
        self.doCleanups()
        self.setUp()

    def test_forty_doubts_send_nothing(self):
        self.assertEqual(len(FRESH), 40)
        sent = []
        for i, w in enumerate(FRESH):
            if i:
                self.fresh()
            if self.end(w):
                sent.append(w)
        self.assertEqual(sent, [])

    def test_other_orders_ask_nothing(self):
        asked = []
        for i, (w, did) in enumerate(OTHER.items()):
            if i:
                self.fresh()
            if self.end(w, did) != ["Asha"]:
                asked.append(w)
        self.assertEqual(asked, [])

    def test_a_yes_lets_it_go(self):
        for i, w in enumerate(("yes", "haan", "go on")):
            if i:
                self.fresh()
            self.assertEqual(self.end(w), ["Asha"], w)

    def test_a_noise_without_words_lets_it_go(self):
        self.risky()
        self.app.scribe.now = self.final.now = ""
        self.live("", 6)
        self.lis.vad.speech = False
        self.blocks(10)
        self.assertEqual(self.let(.5), ["Asha"])


class Clock(A):
    def sent_after(self, busy):
        """Seconds from his last word to the message, when Claude and the step before it need `busy`."""
        self.app.cfg["control_mode"]["after_s"] = 1.5
        self.lis.stt["min_silence"] = 0.0            # the fake sound has no length
        self.risky()
        t0 = self.app.control.floor.last
        time.sleep(max(0.0, t0 + busy - time.monotonic()))
        self.part.release.set()
        self.until(lambda: self.part.sent, "the message")
        return time.monotonic() - t0

    def test_no_sooner_than_that_after_his_last_word(self):
        self.assertAlmostEqual(self.sent_after(0.3), 1.5, delta=0.15)

    def test_nothing_is_added_when_claude_took_longer(self):
        self.assertAlmostEqual(self.sent_after(1.7), 1.7, delta=0.15)


class Kinds(unittest.TestCase):
    RUNS = "message asha hi, allowed . Send \"hi\" to Asha"

    def kind(self, words, *did, quick=False):
        return control_floor.kind(words, "", self.RUNS, control_live.judge, quick, list(did) if did else None)

    def test_what_claude_makes_of_it_is_enough_only_for_other_things(self):
        self.assertEqual(self.kind("open spotify"), "")
        self.assertEqual(self.kind("open spotify", ("open", {"items": [{"name": "spotify"}]})), "own")
        self.assertEqual(self.kind("open spotify", ("type_text", {"text": "x"})), "?")
        self.assertEqual(self.kind("open that chat", ("open", {"items": [{"name": "asha"}]})), "?")
        self.assertEqual(self.kind("show me the message first", ("open", {"items": [{"name": "whatsapp"}]})), "?")
        self.assertEqual(self.kind("volume up", quick=True), "own")
        self.assertEqual(self.kind("pause", quick=True), "?")


# An ordinary desk: the message goes out in WhatsApp, which is in front; other programs are open.
DESK = {**PC_NOW, "windows": [{"id": "w1", "exe": "brave.exe", "title": "Lo-fi beats - YouTube - Brave"},
                              {"id": "w2", "exe": "WINWORD.EXE", "title": "Budget 2027.docx - Word"},
                              {"id": "w3", "exe": "excel.exe", "title": "Costs 5.xlsx - Excel"},
                              {"id": "w4", "exe": "chrome.exe", "title": "Trains to Pune - Google Chrome"},
                              {"id": "w5", "exe": "notepad.exe", "title": "milk list.txt - Notepad"},
                              {"id": "w6", "exe": "WhatsApp.exe", "title": "WhatsApp", "front": True}]}
WA, WEB = ("WhatsApp",), ("web.whatsapp.com", "WhatsApp Web")


def close(*ids):
    return [("close", {"ids": list(ids)})]


def text(t):
    return [("type_text", {"text": t})]


class Named(Lines):
    """An order that names another open thing asks nothing; anything about the message's own app is asked."""
    scene = DESK
    locals().update({n: None for n in dir(Lines) if n.startswith("test_")})

    def go(self, words, did, order=RISKY, **step):
        """Is the message gone, though nobody was asked? The step stands in the box as `step`."""
        self.fresh()
        self.claude.replies[words.lower().strip(" .?")] = [did, OK]
        self.claude.replies[order] = [[("tap", {}), ("send", {})], OK]
        self.begin(**step)
        self.say(order)
        self.assertTrue(self.part.entered.wait(WAIT))
        self.speak(words)
        time.sleep(.1)
        return self.let(.6) == ["Asha"]

    def test_another_thing_he_names_costs_no_question(self):
        asked = [w for w, did in (
            ("close notepad", close("w5")), ("chrome band karo", close("w4")), ("Excel ko band kar do", close("w3")),
            ("close the word window", close("w2")), ("YouTube wala tab band karo", close("t3")), ("close the milk list", close("w5")),
            ("write milk in my notes", [("note", {"text": "milk"})]), ("write 6 instead of 5 in Excel", text("6")),
            ("type buy bread in notepad", text("buy bread")), ("open notepad", [("open", {"items": [{"name": "notepad"}]})]),
        ) if not self.go(w, did, place=WA)]
        self.assertEqual(asked, [])

    def test_the_message_and_its_app_under_other_names(self):
        opens = lambda n: [("open", {"items": [{"name": n}]})]
        web, word = {"place": WEB}, {"place": ("Word", "winword"), "text": "", "targets": ("Budget 2027.docx",)}
        traps = [
            ("close WhatsApp", close("w6"), {"place": WA}), ("whatsapp band karo", close("w6"), {"place": WA}),
            ("close WhatsApp", close("w6"), {}), ("open WhatsApp", opens("whatsapp"), {}),
            ("write 6 instead of 5", text("6"), {"place": WA}), ("write 6 instead of 5", [("note", {"text": "6"})], {"place": WA}),
            ("close the messenger", close("w6"), {"place": WA}), ("close the green app", close("w6"), {"place": WA}),
            ("close the chat window", close("w6"), {"place": WA}), ("close it", close("w5"), {"place": WA}),
            ("isko band karo", close("w5"), {"place": WA}), ("change the text", text("hello"), {"place": WA}),
            ("minimize WhatsApp", [("arrange", {"ids": ["w6"], "do": "minimize"})], {"place": WA}),
            ("type see you at six in WhatsApp", text("see you at six"), {"place": WA}),
            ("WhatsApp mein likho kal milte hain", text("kal milte hain"), {"place": WA}),
            ("write it's Friday not Thursday", text("it's Friday"), {"place": WA}),
            ("type please open Excel", text("please open Excel"), {"place": WA}),
            ("close Excel", close("w6"), {"place": WA}), ("close Excel, wait", close("w3"), {"place": WA}),
            ("close all the windows", close("w2", "w3", "w4", "w5", "w6"), {"place": WA}),
            ("close Word and Excel", close("w2", "w6"), {"place": WA}), ("open the chat with Riya", opens("whatsapp"), {"place": WA}),
            ("close Brave", close("w1"), web), ("close the Gmail tab", close("t2"), {}),
            ("write 6 instead of 5 in Word", text("6"), word), ("close the budget", close("w2"), word),
            ("open the budget", opens("Budget 2027.docx"), word)]
        self.assertEqual([(w, k) for w, did, k in traps if self.go(w, did, **k)], [])


class VoiceSetup(A):
    """His own voice setup for money and deleting for good (data/control_voice.npz) changes nothing for any other step:
    the general check stays off, Claude is asked ahead, nobody's voice is looked at."""

    def setUp(self):
        super().setUp()
        self.lis.voice.enrolled = True               # the voiceprint and the setup are both there
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        f = Path(folder.name) / "control_voice.npz"
        f.write_bytes(b"his eight lines")
        self.looked = mock.Mock(return_value="no")   # never clearly his
        for p in (mock.patch.object(control_voice, "LINES_FILE", f), mock.patch.object(control_allow, "his_voice", self.looked)):
            p.start()
            self.addCleanup(p.stop)

    def test_other_orders_ask_nothing_and_no_voice_is_checked(self):
        for i, (w, did) in enumerate(OTHER.items()):
            if i:
                self.doCleanups()
                self.setUp()
            self.risky()
            self.claude.replies[w] = [did, OK]
            self.speak(w)
            time.sleep(.1)
            self.assertEqual(self.let(.5), ["Asha"], w)
            self.looked.assert_not_called()

    def test_a_doubt_still_holds_and_a_separate_allowed_still_sends(self):
        self.risky()
        self.speak("galat hai")
        time.sleep(.1)
        self.assertEqual(self.let(.5), [])
        self.assertTrue(self.talk.permit.waits)
        time.sleep(.7)
        self.tell("allowed")
        self.assertEqual(self.part.sent, ["Asha"])
        self.looked.assert_not_called()


if __name__ == "__main__":
    unittest.main()
