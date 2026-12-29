""""Undo" / "try again" without "Hey Jarvis" after a command (jarvis.listen_after). Fakes only: no mic, no models."""
import threading
import unittest
from collections import deque
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import again, listen_after, listener, loopback

from tests import test_small

TAKEN = ("undo", "Undo.", "undo that", "Undo it please.", "take it back", "No, take that back.", "wapas karo", "isko wapas kar do", "वापस करो",
         "इसे वापस कर दो", "undo karo", "अनडू करो", "try again", "Try again.", "Try again?", "try that again please", "try once again", "No, try again.",
         "Hey Jarvis, try again", "phir se try karo", "phir se karo", "dobara karo", "फिर से करो", "दोबारा ट्राई करो", "try again with Kesariya",
         "Try again with the second one", "try again, I meant mute", "try again I mean the left screen")

# Talk, film lines and song lyrics that must do nothing.
LEFT = (
    "try again later", "Try again tomorrow.", "try again in five minutes", "try again when you are free", "try again next week",
    "she told me to undo it", "don't undo that", "do not undo it", "I can't undo what I did", "you can't undo the past",
    "let's try again tomorrow", "let's try again", "we should try again", "I will try again", "I'll try again later",
    "maybe try again some other time", "never try again", "don't try again", "why would you try again", "he said try again",
    "she asked me to try again", "tell him to try again", "if at first you don't succeed, try again", "try and try again",
    "try again and again until you make it", "try again or give up", "try again but I don't care", "try again, she said",
    "try again, Mr Bond", "try again button", "click try again", "press the try again button", "play Try Again by Aaliyah",
    "try again later, the server is busy", "something went wrong, please try again later", "wrong password, try again in a minute",
    "undo my heart", "undo these chains", "undo the last sentence", "undo that change in the document", "undo that knot for me",
    "take it back to the shop", "I want to take it back", "you can't take it back now", "take it back, take it back, I never said that to you",
    "take that back or else", "give it back", "go back", "come back to me", "again", "once again the hero returns", "say it again",
    "do it again", "one more time", "not that one", "no", "okay", "stop", "pause", "open YouTube", "what is the time",
    "wapas aa jao", "vaapas ghar jao", "wapas aao", "wapas chalo", "wapas karo mere paise", "paise wapas karo mujhe", "main wapas aaunga",
    "tum wapas kab aaoge", "kal phir se milte hain", "phir se wahi baat", "phir se try karenge kal", "dobara mat karna", "ek baar aur",
    "वापस आ जाओ", "घर वापस जाओ", "मेरे पैसे वापस करो ना यार", "वापस करो मेरा फोन", "फिर से मिलेंगे", "दोबारा मत करना",
    "Thank you.", "Bye.", "you", "", None)


class Matcher(unittest.TestCase):
    def test_a_whole_sentence_is_taken(self):
        for words in TAKEN:
            self.assertTrue(again.alone(words), words)
        self.assertEqual(again.alone("Undo."), "undo that")

    def test_talk_is_left(self):
        self.assertGreaterEqual(len(LEFT), 60)
        self.assertEqual([w for w in LEFT if again.alone(w)], [])


X = np.full(1280, 0.1, np.float32)


def feed(w, talk, now=0.0):
    """talk: 1 / 0 per 80 ms block. The sentences that came out."""
    got = []
    for i, s in enumerate(talk):
        if (out := w.step(X, bool(s), now + i * .08, False)) is not None:
            got.append(out)
    return got


class Cut(unittest.TestCase):
    def test_one_sentence_with_a_second_of_lead(self):
        got = feed(listen_after.Sentences(0, .08), [0] * 50 + [1] * 10 + [0] * 12)
        self.assertEqual(len(got), 1)
        self.assertLessEqual(len(got[0][0]), 1280 * (13 + 10 + 10))

    def test_a_short_pause_stays_one_sentence(self):
        self.assertEqual(len(feed(listen_after.Sentences(0, .08), [1] * 8 + [0] * 6 + [1] * 8 + [0] * 12)), 1)

    def test_long_talk_and_its_tail_are_nothing(self):
        w = listen_after.Sentences(0, .08)
        self.assertEqual(feed(w, [1] * 150 + [0] * 12), [])
        self.assertEqual(len(feed(w, [1] * 10 + [0] * 12, 100)), 1)     # and the next one counts again

    def test_a_sentence_begun_in_time_is_heard_out(self):
        w = listen_after.Sentences(0, .08)
        w.step(X, True, listen_after.AFTER_S - .1, False)
        self.assertFalse(w.over(listen_after.AFTER_S + 1))
        self.assertEqual(len(feed(w, [0] * 12, listen_after.AFTER_S)), 1)
        self.assertTrue(w.over(listen_after.AFTER_S + 2))


def app(**kw):
    kw.setdefault("whisper", None)
    kw.setdefault("scribe", mock.Mock())
    return SimpleNamespace(dry_run=False, follow_up=None, memory=None, handle=mock.Mock(return_value=True), command_in_flight=mock.Mock(),
                           command_dropped=mock.Mock(), cancel_follow_up=mock.Mock(), **kw)


def ears(said=""):
    lis = listener.Listener.__new__(listener.Listener)
    lis.stt, lis.state, lis._gen, lis._running = {"min_silence": .5}, "idle", 0, True
    lis._state_lock, lis._final_lock, lis._voice_lock = threading.Lock(), threading.Lock(), threading.Lock()
    lis.vad = SimpleNamespace(accept_waveform=lambda x: setattr(lis, "_talk", bool(x[0])), is_speech_detected=lambda: lis._talk,
                              empty=lambda: True, reset=lambda: None)
    lis._hear_final = mock.Mock(return_value=said)
    lis.voice = SimpleNamespace(score_cmd=lambda a: 1.0, accept=lambda *a: (True, 1.0))
    lis.pc_sound = SimpleNamespace(playing=lambda: False, mic_taken=lambda: None, call_app=lambda: None)
    lis.echo, lis.control, lis._busy_sound, lis.online = None, None, None, mock.Mock()
    lis.loop = speakers()
    return lis


def speakers(sound=None):
    """The loopback: silent, or playing `sound`."""
    return SimpleNamespace(ok=True, sound=lambda since: [] if sound is None else [(1e9, 16000, sound)])


def voice(verdict="voice"):
    return SimpleNamespace(room_check=lambda now: verdict and {"verdict": verdict})


class Strict:
    """Anything done to this fails the test."""

    def __init__(self, what, **allowed):
        self.__dict__.update(allowed, _what=what)

    def __getattr__(self, name):
        raise AssertionError(f"{self._what}.{name} was touched")

    def __setattr__(self, name, value):
        raise AssertionError(f"{self._what}.{name} was set")


class Hear(unittest.TestCase):
    def test_a_bare_undo_costs_nothing(self):
        a = app()
        self.assertEqual(listen_after.hear(ears("Undo."), a, X, 16000), ("undo that", ""))
        a.scribe.transcribe.assert_not_called()

    def test_other_talk_never_reaches_the_paid_hearing(self):
        for said in ("try again later", "play something else", "Thank you.", ""):
            a = app()
            self.assertIsNone(listen_after.hear(ears(said), a, X, 16000), said)
            a.scribe.transcribe.assert_not_called()

    def test_the_words_with_a_try_again_are_heard_better_and_can_still_say_no(self):
        a = app()
        a.scribe.transcribe.return_value = "Try again with Kesariya."
        self.assertEqual(listen_after.hear(ears("try again with kesar ya"), a, X, 16000), ("Try again with Kesariya.", "try again with kesar ya"))
        a.scribe.transcribe.return_value = "try a game with me"
        self.assertIsNone(listen_after.hear(ears("try again with me"), a, X, 16000))
        a.scribe.transcribe.side_effect = OSError("no line")
        self.assertEqual(listen_after.hear(ears("try again with me"), a, X, 16000), ("try again with me", ""))

    def test_hindi_as_the_english_hearing_writes_it_is_taken_by_sound(self):
        for said in ("Wapus Kero.", "Bapas curdo", "Wap is lay low", "Isse wapas karo", "Vapass Karo!"):
            self.assertEqual(listen_after.hear(ears(said), app(), X, 16000), ("undo that", ""), said)
        for said in ("wapas chalo", "wapas kal", "vapes kill", "wipes car", "web scroll", "fish curry", "what a pass, cool", "vapas ka rasta"):
            self.assertIsNone(listen_after.hear(ears(said), app(), X, 16000), said)

    def test_words_the_pc_itself_said_are_not_his(self):
        for video in ("and then she said try again and left", "Undo.", "you can take it back now", "वापस करो"):
            lis, a = ears(), app()
            lis._hear_final = mock.Mock(side_effect=["try again", video])
            self.assertIsNone(listen_after.hear(lis, a, X, 16000, [X]), video)
            a.scribe.transcribe.assert_not_called()
        lis = ears()
        lis._hear_final = mock.Mock(side_effect=["undo that", "the weather in the hills is lovely today"])
        self.assertEqual(listen_after.hear(lis, app(), X, 16000, [X]), ("undo that", ""))

    def test_silence_is_not_heard(self):
        lis = ears("undo that")
        self.assertIsNone(listen_after.hear(lis, app(), X * 0, 16000))
        lis._hear_final.assert_not_called()


TALK, HUSH = X, X * 0


class Window(unittest.TestCase):
    def say(self, lis, a, blocks, t=0.0):
        for i, x in enumerate(blocks):
            if lis._after is not None:
                lis._after_step(x, a, t + i * .08)
        for th in threading.enumerate():
            if th.name == "after":
                th.join(5)

    def open(self, lis, a):
        lis._after_open(a, 0.0)

    def test_undo_runs_as_a_command_and_the_next_one_is_waited_for(self):
        lis, a = ears("undo that"), app()
        self.open(lis, a)
        self.say(lis, a, [TALK] * 10 + [HUSH] * 12)
        self.assertEqual(a.handle.call_args.args, ("undo that", {"alt": "", "strong": True, "gen": 0}))
        self.assertEqual((lis.state, lis._after, lis._after_due, lis._reset_due), ("idle", None, True, True))
        a.command_in_flight.assert_called_once_with(0)

    def test_a_question_of_the_second_try_is_listened_for(self):
        lis, a = ears("try again"), app()
        a.handle.side_effect = lambda *_: setattr(a, "follow_up", "Which one?") or False
        self.open(lis, a)
        self.say(lis, a, [TALK] * 10 + [HUSH] * 12)
        self.assertEqual((lis._follow_request, lis._after_due), ((0, "Which one?"), False))

    def test_other_talk_is_dropped_without_a_trace(self):
        lis, a = ears("so what are we eating"), app()
        lis.overlay, lis.voicelog = mock.Mock(), mock.Mock()
        self.open(lis, a)
        self.say(lis, a, [TALK] * 10 + [HUSH] * 12)
        self.assertEqual((a.handle.mock_calls, lis.overlay.mock_calls, lis.voicelog.mock_calls), ([], [], []))
        self.assertEqual(lis.state, "idle")

    def test_what_he_said_while_the_box_showed_counts(self):
        lis, a = ears("undo that"), app()
        lis._busy_sound = deque([(TALK, None)] * 10 + [(HUSH, None)] * 12)
        self.open(lis, a)
        self.say(lis, a, [])
        a.handle.assert_called_once()

    def runs(self, lis, a=None, blocks=None):
        a = a or app()
        self.open(lis, a)
        self.say(lis, a, blocks or [TALK] * 10 + [HUSH] * 12)
        return a.handle.call_count

    def playing(self, verdict="voice", video="the weather in the hills is lovely today", meter=True, sound=X):
        lis = ears()
        lis._hear_final = mock.Mock(side_effect=["try again", video])
        lis.pc_sound.playing = lambda: meter
        lis.echo, lis.loop = voice(verdict), speakers(sound)
        return lis

    def test_over_the_pcs_sound_it_takes_a_voice_and_other_words(self):
        for verdict, n in ((None, 0), ("pc", 0), ("unsure", 0), ("voice", 1)):
            self.assertEqual(self.runs(self.playing(verdict)), n, verdict)
        self.assertEqual(self.runs(self.playing(video="well, try again then")), 0)
        self.assertEqual(self.runs(self.playing("unsure", meter=False)), 0)      # another output: only the loopback has it

    def test_no_loopback_or_one_that_missed_the_sound_drops_it(self):
        for loop in (None, SimpleNamespace(ok=False)):
            lis = ears("undo that")
            lis.loop = loop
            self.assertEqual(self.runs(lis), 0)
        self.assertEqual(self.runs(self.playing(sound=None)), 0)                 # the speakers play, the loopback has nothing
        self.assertEqual(self.runs(self.playing(sound=X * 0)), 0)
        lis = self.playing()
        lis.loop = SimpleNamespace(ok=True, sound=lambda since: [(since, 16000, X)])      # it stopped listening long ago
        self.assertEqual(self.runs(lis, blocks=[TALK] * 40 + [HUSH] * 12), 0)

    def test_sound_in_the_second_before_the_sentence_counts(self):
        lis, a, played = ears("undo that"), app(), iter([True] * 40 + [False] * 30)
        lis.pc_sound.playing = lambda: next(played)
        self.assertEqual(self.runs(lis, a, [HUSH] * 40 + [TALK] * 10 + [HUSH] * 12), 0)     # loopback had nothing: unsure

    def test_a_video_and_talk_change_nothing_at_all(self):
        said = ["so what are we eating", "try again later", "try again", "she said try again", "undo", "she said undo", "वापस करो", "वापस करो"]
        lis = ears()
        lis._hear_final = mock.Mock(side_effect=said)                            # mic, then (for a match) the PC's own words
        lis.pc_sound = Strict("pc_sound", playing=lambda: True, mic_taken=lambda: None, call_app=lambda: None)
        lis.echo, lis.loop = voice(), speakers(X)
        for name in ("overlay", "voicelog", "learner", "ducker", "online", "wake", "control_log"):
            setattr(lis, name, Strict(name))
        a = Strict("app", whisper=None)                                          # no handle, no scribe, no follow_up
        self.open(lis, a)
        for i in range(5):
            self.say(lis, a, [TALK] * 10 + [HUSH] * 12, i * 2.0)
        self.assertEqual((lis.state, lis._hear_final.call_count), ("idle", len(said)))

    def test_a_call_a_dictation_or_control_mode_ends_it(self):
        for change in ({"pc_sound": {"call_app": lambda: "Zoom"}}, {"pc_sound": {"mic_taken": lambda: "Wispr Flow"}}, {"_watching": True},
                       {"control": object()}):
            lis, a = ears("undo that"), app()
            self.open(lis, a)
            for k, v in change.items():
                vars(lis.pc_sound).update(v) if k == "pc_sound" else setattr(lis, k, v)
            self.say(lis, a, [TALK] * 10 + [HUSH] * 12)
            self.assertEqual((a.handle.call_count, lis._after), (0, None), change)

    def test_a_new_command_cancels_it_also_while_it_is_being_heard(self):
        lis, a = ears("undo that"), app()
        self.open(lis, a)
        w = lis._after
        lis._after, lis.state = None, "listening"                    # _begin
        lis._after_hear(w, a, X)
        a.handle.assert_not_called()

    def test_hey_jarvis_in_the_window_starts_a_normal_command(self):
        lis, a = ears(), app()
        self.open(lis, a)
        lis.control = mock.Mock()                                    # the shortest real _begin: it clears the window first
        lis._begin(0.7, 1.0)
        self.assertEqual((lis._after, lis._after_due), (None, False))

    def test_nothing_is_heard_after_the_window(self):
        lis, a = ears("undo that"), app()
        self.open(lis, a)
        lis.vad.accept_waveform = mock.Mock()
        self.say(lis, a, [TALK] * 10, t=listen_after.AFTER_S + 1)
        lis.vad.accept_waveform.assert_not_called()


class Opens(test_small.Base):
    """app.handle's word for "listen for undo now"."""

    def setUp(self):
        super().setUp()
        a = self.app
        a._busy, a._stop_lock, a._lane_no = threading.Lock(), threading.Lock(), 0
        a._cut = threading.Event()
        for p in (mock.patch.object(again, "picture", lambda _: None), mock.patch("jarvis.games.is_gaming", lambda: False),
                  mock.patch.object(test_small.Jarvis, "_log_command", lambda *_: None),
                  mock.patch("jarvis.commands.match", lambda t, mode: ("media", {"action": "pause"}) if t == "pause" else None)):
            p.start()
            self.addCleanup(p.stop)

    def test_after_a_command_that_did_something(self):
        self.assertIs(self.app.handle("pause"), True)

    def test_not_when_nothing_ran(self):
        self.app.brain.decide.return_value = ("ignore", {})
        self.app.small.takes = lambda *a: None
        self.assertIs(self.app.handle("blah blah"), False)

    def test_not_after_an_undo_with_nothing_to_undo(self):
        self.assertIs(self.app.handle("undo that"), False)

    def test_after_an_undo_that_put_something_back(self):
        self.app.small.redo._go("pause", "pause", [])
        with mock.patch.object(again.Redo, "_undo", lambda *_: (["Put back playback."], [])):
            self.assertIs(self.app.handle("undo that"), True)

    def test_not_after_an_undo_of_something_gone_for_good(self):
        self.app.small.redo._go("send it", "send it", [])["final"] = ["sent"]
        with mock.patch.object(again.Redo, "_undo", lambda *_: ([], [])):
            self.assertIs(self.app.handle("undo that"), False)

    def test_not_after_a_try_again_with_nothing_to_try(self):
        self.assertIs(self.app.handle("try again"), False)

    def test_not_in_a_call_a_game_away_or_without_the_small_agent(self):
        for p in (mock.patch.object(type(self.app), "_in_call", lambda _: True), mock.patch("jarvis.games.is_gaming", lambda: True),
                  mock.patch.object(type(self.app), "is_away", lambda _: True)):
            with p:
                self.assertIs(self.app.handle("pause"), False)
        self.app.small = None
        self.assertIs(self.app.handle("pause"), False)


class EchoMoment(unittest.TestCase):
    def test_above_pc_looks_no_later_than_asked(self):
        t = np.arange(0, 12, .02)
        pc = np.sin(t * 7) - 3
        mic = pc.copy()
        mic[t > 9] = 0                                              # loud only after the moment asked about
        got = loopback.above_pc((t, mic), {"speakers": (t, pc)}, 8.5)
        self.assertEqual(got["above"], 0)


if __name__ == "__main__":
    unittest.main()
