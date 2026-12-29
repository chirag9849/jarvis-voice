"""A second "Hey Jarvis" starts the command over (design note: "say I say hey
Jarvis open YouTube, but then I instantly say hey Jarvis open Netflix, then it should
cancel the open YouTube and open Netflix instead"; "Hey Jarvis shouldn't catch another
hey Jarvis within it ever").

Fakes only: no mic, no models, no GPU, no Claude, no real windows / media / volume, no
writes under data/. Threads wait on Events and are joined with timeouts."""
import threading
import time
import unittest
from collections import deque
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import app as app_mod
from jarvis import listener
from jarvis.listener import Listener, after_wake, only_name

WAIT = 5.0          # a generous upper bound; every wait below normally ends in ms


def block(amp=0.3):
    t = np.arange(listener.BLOCK) / listener.RATE
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


class FakeWake:
    """The stock model: the test sets .score; reset() is counted."""
    def __init__(self):
        self.score, self.resets = 0.0, 0

    def predict(self, x):
        return {"hey_jarvis": self.score}

    def reset(self):
        self.resets += 1


class FakePersonal:
    threshold, gate, play_gate = 0.9, 0.03, 0.03

    def __init__(self):
        self.mine, self.last, self.resets = 0.0, None, 0

    def score(self, x):
        return self.mine

    def reset(self):
        self.resets += 1


class FakeOnline:
    """The streaming recogniser: one shared live text, streams counted."""
    def __init__(self):
        self.text, self.streams = "", 0

    def create_stream(self):
        self.streams += 1
        return SimpleNamespace(accept_waveform=lambda rate, x: None, input_finished=lambda: None)

    def is_ready(self, s):
        return False

    def get_result(self, s):
        return self.text


class FakeVAD:
    def __init__(self):
        self.speech, self.resets = False, 0

    def reset(self):
        self.resets += 1

    def accept_waveform(self, x):
        pass

    def is_speech_detected(self):
        return self.speech

    def empty(self):
        return True

    def pop(self):
        pass


class FakeFinal:
    """Parakeet: hands out the queued texts; `hold` (an Event) makes a decode wait."""
    def __init__(self, *texts):
        self.texts, self.hold, self.entered = list(texts), None, threading.Event()

    def create_stream(self):
        return SimpleNamespace(accept_waveform=lambda rate, a: None,
                               result=SimpleNamespace(text=""))

    def decode_stream(self, st):
        self.entered.set()
        if self.hold is not None:
            self.hold.wait(WAIT)
        st.result.text = self.texts.pop(0) if self.texts else ""


class FakePC:
    def __init__(self):
        self.is_playing, self.media, self.taken = False, False, None

    def playing(self):
        return self.is_playing

    def media_playing(self):
        return self.media

    def mic_taken(self):
        return self.taken


def make_listener(app=None, final=None):
    lis = Listener.__new__(Listener)
    lis.cfg = {"wake": {}}
    lis.state = "idle"
    lis._running = True
    lis._ring = deque(maxlen=int(listener.WAKE_CLIP_S * listener.RATE / listener.BLOCK) + 1)
    lis._stock_recent = deque(maxlen=6)
    lis.wake, lis.wake_name, lis.threshold = FakeWake(), "hey_jarvis", 0.3
    lis.personal = FakePersonal()
    lis.overlay = mock.Mock()
    lis.voice = SimpleNamespace(score_wake=lambda a: 0.7, score_cmd=lambda a: 0.5,
                                wake_is_plausible=lambda v, **k: True,
                                accept=lambda *a: (True, 1.0), probably_owner=lambda v: False)
    lis.pc_sound = FakePC()
    lis.online, lis.vad = FakeOnline(), FakeVAD()
    lis.final = final or FakeFinal()
    lis.stt = {"no_speech_timeout": 30, "max_command": 30}
    lis.stop_word = "terminate"
    lis._app = app
    lis._wake_voice, lis._wake_s = 0.7, 1.6
    lis._wake_meta = {"stock": 0.5, "personal": 0.99, "voice": 0.7, "echo": "voice",
                      "strong": True, "unsure": False}
    lis._check_model_file = lambda now: None     # never reads the real model file
    lis._last_wake, lis._mic_hint_at = 0.0, float("-inf")   # hint never shown yet
    return lis


def start_listening(lis, prompt=None, quiet=False):
    """As if "Hey Jarvis" was heard long enough ago for a second one to count."""
    lis._begin(0.7, 1.6, prompt=prompt, quiet=quiet)
    lis._last_wake = time.monotonic() - 10.0


def fake_app(ducked=False):
    return SimpleNamespace(restart_for_wake=mock.Mock(return_value=ducked),
                           duck_for_wake=mock.Mock(), wake_ended=mock.Mock(),
                           cancel_follow_up=mock.Mock(), handle=mock.Mock(),
                           request_stop=mock.Mock(), follow_up=None, whisper=None)


def real_app(duck=None):
    """The real Jarvis pipeline around a fake decision step, with nothing real behind
    it: no box (Mock), no ducker (Mock), no command log, no memory file."""
    a = app_mod.Jarvis.__new__(app_mod.Jarvis)
    a.cfg = {"overlay": {"hold_ms": 0}, "commands": {}, "general": {}}
    a.dry_run, a.credit_check, a._stopping = False, False, False
    a._busy, a._cancel = threading.Lock(), threading.Event()
    a._pending, a.follow_up, a._ctx, a.listener = None, None, None, None
    a._duck, a.ducker = duck, mock.Mock()
    a.overlay, a.memory = mock.Mock(), mock.Mock(recent=[])
    a._log_command = mock.Mock()                 # never data/command_log.jsonl
    a.prefetch_context = lambda: None            # never reads his real tabs / media
    a.whisper = None
    return a


class TextRuleTest(unittest.TestCase):
    def test_keeps_only_what_follows_the_last_hey_jarvis(self):
        for said, rest in (
                ("Open YouTube. Hey Jarvis, open Netflix.", "open Netflix."),
                ("open youtube hey jarvis open netflix", "open netflix"),
                ("Hey Javis play music", "play music"),
                ("Hi Jarvis, pause the video.", "pause the video."),
                ("hey jarvis open youtube hey jarvis open netflix", "open netflix"),
                ("Hey-Jarvis full screen", "full screen"),
                ("हे जार्विस नेटफ्लिक्स खोलो", "नेटफ्लिक्स खोलो"),
                ("यूट्यूब खोलो हे, जार्विस, नेटफ्लिक्स खोलो", "नेटफ्लिक्स खोलो")):
            self.assertEqual(after_wake(said), (rest, True), said)

    def test_nothing_after_it(self):
        for said in ("hey jarvis.", "Open YouTube. Hey, Jarvis.", "Hey Jarvis!"):
            self.assertEqual(after_wake(said), ("", True), said)

    def test_other_words_are_left_alone(self):
        for said in ("Bye Jarvis", "play the jarvis soundtrack", "open YouTube",
                     "they jarvis", "", "Jarvis, open Netflix"):
            self.assertEqual(after_wake(said), (said, False), said)

    def test_every_hearing(self):
        text, alt, hindi, empty = Listener._after_last_wake(
            "Open YouTube. Hey Jarvis, open Netflix.", "open youtube hey jarvis open netflix",
            "यूट्यूब खोलो हे जार्विस नेटफ्लिक्स खोलो")
        self.assertEqual((text, alt, hindi, empty),
                         ("open Netflix.", "open netflix", "नेटफ्लिक्स खोलो", False))
        # Whisper stopped at "Hey Jarvis" but the second hearing caught the words.
        self.assertEqual(Listener._after_last_wake("Hey Jarvis.", "hey jarvis open netflix", ""),
                         ("open netflix", "", "", False))
        self.assertEqual(Listener._after_last_wake("Open YouTube, hey Jarvis.", "", ""),
                         ("", "", "", True))
        self.assertEqual(Listener._after_last_wake("Open YouTube.", "open you tube", ""),
                         ("Open YouTube.", "open you tube", "", False))

    def test_the_command_reaching_the_app_has_no_hey_jarvis(self):
        app = fake_app()
        lis = make_listener(app, FakeFinal("Open YouTube. Hey Jarvis, open Netflix."))
        lis.state, lis._follow, lis._pause_only = "busy", False, False
        lis._finish(np.concatenate([block()] * 10), "open youtube", app,
                    "open youtube hey jarvis open netflix")
        text, meta = app.handle.call_args.args
        self.assertEqual(text, "open Netflix.")
        self.assertEqual(meta["alt"], "open netflix")
        self.assertEqual(meta["gen"], 0)
        self.assertEqual(lis.state, "idle")
        self.assertTrue(lis._reset_due)            # done on the listener thread (_step)

    def test_only_his_name_listens_again(self):
        # 24 Dec 2026 23:56: "Jarvis," went to Claude and waited 9 s.
        for alt in ("", "Travis."):
            app = fake_app()
            lis = make_listener(app, FakeFinal("Jarvis,"))
            lis.state, lis._follow, lis._pause_only = "busy", False, False
            lis._finish(np.concatenate([block()] * 10), "", app, alt)
            app.handle.assert_not_called()
            self.assertEqual(lis._relisten_gen, 0)

    def test_only_his_name_after_a_false_wake_is_dropped(self):
        app = fake_app()
        lis = make_listener(app, FakeFinal("Jarvis,"))
        lis.state, lis._follow, lis._pause_only = "busy", False, False
        done = threading.Event()
        done.set()
        lis._wake_meta = {"unsure": True}
        lis._wake_check = (done, {"whisper": "Yeah.", "scribe": "Yeah. Yeah."})
        lis._finish(np.concatenate([block()] * 10), "", app, "")
        app.handle.assert_not_called()
        self.assertIsNone(lis._relisten_gen)
        self.assertEqual(lis.state, "idle")

    def test_more_than_his_name_does_not(self):
        for text, alt in (("Jarvis, pause.", ""), ("Jarvis,", "Jarvis, pause"), ("Jarvis,", "Pause."),
                          ("Travis.", ""), ("", "")):
            self.assertFalse(only_name(text, alt), (text, alt))

    def test_ending_with_hey_jarvis_listens_again(self):
        app = fake_app(ducked=True)
        lis = make_listener(app, FakeFinal("Open YouTube. Hey Jarvis."))
        start_listening(lis, quiet=True)
        lis.state, lis._follow = "busy", False
        lis._finish(np.concatenate([block()] * 10), "open youtube", app,
                    "open youtube hey jarvis")
        app.handle.assert_not_called()
        app.wake_ended.assert_not_called()        # the turned-down video stays down
        self.assertEqual(lis.state, "busy")       # the listener thread takes it from here
        self.assertEqual(lis._relisten_gen, 0)
        streams = lis.online.streams
        with self.assertLogs("jarvis", "INFO") as logs:
            lis._step(block(), app)
        self.assertIn("listening for the command again", "\n".join(logs.output))
        self.assertEqual(lis.state, "listening")
        self.assertEqual(lis._gen, 1)
        app.restart_for_wake.assert_called_once_with(1)
        self.assertEqual(lis.online.streams, streams + 1)
        self.assertTrue(lis._no_box)              # still quiet: the sound stays down
        app.wake_ended.assert_not_called()


class RestartWhileListeningTest(unittest.TestCase):
    def test_a_second_wake_starts_the_command_over(self):
        app = fake_app()
        lis = make_listener(app)
        start_listening(lis)
        lis.vad.speech = True                     # the live words are Scribe's
        lis._live = mock.Mock(partial="open youtube", error=None, asked_at=None, skipped="")
        lis._live_fed = True
        for _ in range(4):
            lis._step(block(), app)
        self.assertEqual(len(lis._audio), 4)
        self.assertEqual(lis._partial, "open youtube")
        streams, vad_resets = lis.online.streams, lis.vad.resets
        lis.wake.score = 0.6                      # "Hey Jarvis" again
        with self.assertLogs("jarvis", "INFO") as logs:
            lis._step(block(), app)
        self.assertIn("second Hey Jarvis: starting over", "\n".join(logs.output))
        self.assertIn("stock 0.60", "\n".join(logs.output))
        self.assertEqual(lis.state, "listening")
        self.assertEqual((lis._audio, lis._raw_audio, lis._partial), ([], [], ""))
        self.assertIsNone(lis._speech_at)
        self.assertEqual(lis.online.streams, streams + 1)     # a fresh recogniser stream
        self.assertEqual(lis.vad.resets, vad_resets + 1)
        self.assertEqual(lis._gen, 1)
        app.restart_for_wake.assert_called_once_with(1)
        self.assertEqual((lis.wake.resets, lis.personal.resets), (1, 1))
        self.assertTrue(lis._wake_meta["again"])
        self.assertEqual(lis.overlay.listening.call_count, 2)  # "Listening" again
        # The same "Hey Jarvis" can't fire twice.
        lis._step(block(), app)
        self.assertEqual(lis._gen, 1)

    def test_a_question_is_dropped_and_the_turned_down_video_stays_down(self):
        a = real_app(duck={"strong": False})
        a._pending = {"request": "play netflix", "question": "Which show?", "rounds": 1,
                      "at": time.monotonic()}
        a.follow_up = None
        lis = make_listener(a)
        start_listening(lis, prompt="Which show?")
        self.assertTrue(lis._follow)
        lis.wake.score = 0.6
        lis._step(block(), a)
        self.assertEqual(lis._gen, 1)
        self.assertIsNone(a._pending)
        self.assertFalse(lis._follow)
        self.assertEqual(a._duck, {"strong": True})            # still down, surely him
        a.ducker.restore.assert_not_called()
        a.ducker.duck.assert_not_called()                      # it was already down
        self.assertFalse(a._cancel.is_set())                   # nothing was running
        self.assertTrue(lis._no_box)                           # quiet listen, box hidden
        lis.overlay.hide.assert_called()

    def test_a_video_playing_now_is_turned_down_to_listen(self):
        app = fake_app(ducked=False)
        lis = make_listener(app)
        start_listening(lis)
        lis.pc_sound.is_playing = lis.pc_sound.media = True
        lis.wake.score = 0.6
        lis._step(block(), app)
        app.duck_for_wake.assert_called_once_with(True)
        self.assertTrue(lis._no_box)
        self.assertFalse(lis._pause_only)


class DetectionRuleTest(unittest.TestCase):
    """Stricter than an idle wake: his own talk set his model off at 0.9-1.0 with the
    stock model at 0.03 (2026-11-17)."""

    def again(self, stocks, mine, state="listening", setup=None):
        app = fake_app()
        lis = make_listener(app)
        start_listening(lis)
        if state == "busy":
            lis.state = "busy"
            lis._finisher = SimpleNamespace(is_alive=lambda: True)
        if setup:
            setup(lis)
        for i, s in enumerate(stocks):
            lis.wake.score = s
            lis.personal.mine = mine if i == len(stocks) - 1 else 0.0
            lis._step(block(), app)
        return lis._gen == 1, lis, app

    def test_the_rule(self):
        self.assertTrue(self.again([0.35], 0.0)[0])                 # stock alone
        self.assertTrue(self.again([0.12, 0.02], 0.99)[0])          # his model + stock 0.12
        self.assertFalse(self.again([0.03], 0.99)[0])               # his talk: idle would wake
        self.assertFalse(self.again([0.05, 0.05, 0.03], 0.99)[0])
        self.assertFalse(self.again([0.2], 0.5)[0])                 # under both levels
        self.assertTrue(self.again([0.35], 0.0, state="busy")[0])

    def test_not_in_the_first_moments_after_the_wake(self):
        clock = [1000.0]
        with mock.patch.object(listener.time, "monotonic", lambda: clock[0]):
            app = fake_app()
            lis = make_listener(app)
            lis._begin(0.7, 1.6)
            lis._last_wake = 1000.0
            lis.wake.score = 0.9                  # the models still hold the first one
            for t in (1000.1, 1000.8, 1001.4):
                clock[0] = t
                lis._step(block(), app)
            self.assertEqual(lis._gen, 0)
            clock[0] = 1001.6
            lis._step(block(), app)
            self.assertEqual(lis._gen, 1)

    def test_not_while_another_app_records(self):
        def taken(lis):
            lis.pc_sound.taken = "Wispr Flow"
        ok, lis, app = self.again([0.6], 0.0, state="busy", setup=taken)
        self.assertFalse(ok)
        app.restart_for_wake.assert_not_called()
        app.request_stop.assert_not_called()
        self.assertEqual(lis.state, "busy")

    def test_not_during_jarvis_own_dictation(self):
        def dictating(lis):
            lis.speech_watch(True)
        ok, lis, app = self.again([0.6], 0.0, state="busy", setup=dictating)
        self.assertFalse(ok)
        self.assertEqual(lis.state, "busy")

    def test_busy_without_a_command_running_isnt_a_restart(self):
        def no_command(lis):
            lis._finisher = SimpleNamespace(is_alive=lambda: False)   # pause-on-wake
        ok, lis, _ = self.again([0.6], 0.0, state="busy", setup=no_command)
        self.assertFalse(ok)

    def test_the_pcs_own_sound_and_other_voices(self):
        def echo(lis):
            lis.echo = SimpleNamespace(judge=lambda: ("echo", 1.0), room_check=lambda: None)
        self.assertFalse(self.again([0.6], 0.0, setup=echo)[0])

        def video_voice(lis):
            lis.pc_sound.is_playing = True
            lis.echo = SimpleNamespace(judge=lambda: ("unknown", 1.0), room_check=lambda: None)
            lis.voice.score_wake = lambda a: 0.4
            lis.voice.wake_is_plausible = lambda v, **k: v >= 0.6
        self.assertFalse(self.again([0.6], 0.0, setup=video_voice)[0])

        def pc_only(lis):
            lis.pc_sound.is_playing = True
            lis.echo = SimpleNamespace(judge=lambda: ("voice", 1.0),
                                       room_check=lambda: {"verdict": "pc"})
        self.assertFalse(self.again([0.15], 0.99, setup=pc_only)[0])

    def test_his_ordinary_words_dont_cut_the_command(self):
        # His model fires on his talk all through a long command; the stock model stays
        # low: the command is never restarted and every block is kept.
        app = fake_app()
        lis = make_listener(app)
        start_listening(lis)
        lis.vad.speech = True
        lis.personal.mine = 0.97
        for s in (0.02, 0.04, 0.03, 0.06, 0.01, 0.05, 0.03, 0.02):
            lis.wake.score = s
            lis._step(block(), app)
        self.assertEqual(lis._gen, 0)
        self.assertEqual(len(lis._audio), 8)


class CancelWhileBusyTest(unittest.TestCase):
    """The real app pipeline: "open YouTube" is being decided when "Hey Jarvis" comes
    again. It must stop, and nothing it does while winding down may touch the new listen,
    its box or the turned-down video."""

    def setUp(self):
        self.a = real_app(duck={"strong": False})
        self.decided, self.started = [], threading.Event()
        a = self.a

        def decide(text, hold, pending, entry, meta):
            self.decided.append((text, meta.get("gen")))
            a.overlay.thinking(text)
            if text.lower().startswith("open youtube"):
                self.started.set()
                if a._cancel.wait(WAIT):                # blocks until cancelled
                    return a._stopped(text, entry)
            entry["outcome"] = "done"
        a._decide_and_act = decide
        self.lis = make_listener(a, FakeFinal("Open YouTube.", "Open Netflix."))
        self.lis.overlay = a.overlay                     # one box, as in Jarvis
        self.ov = a.overlay

    def say(self, words):
        """Speech, then the first quiet block ends the command (busy, finish thread)."""
        lis, before = self.lis, self.lis._finisher
        lis.vad.speech, lis.online.text = True, words
        for _ in range(3):
            lis._step(block(), self.a)
        lis.vad.speech = False
        lis._step(block(), self.a)
        # (Not the state: a quick finish thread may already have set it back to idle.)
        self.assertIsNotNone(lis._finisher)
        self.assertIsNot(lis._finisher, before)
        return lis._finisher

    def test_cancel_then_the_new_command_runs(self):
        lis, a = self.lis, self.a
        start_listening(lis, quiet=True)
        old = self.say("open youtube")
        self.assertTrue(self.started.wait(WAIT))         # "open YouTube" is being decided
        lis.wake.score = 0.6
        lis._step(block(), a)                            # "Hey Jarvis" again
        self.assertEqual((lis.state, lis._gen), ("listening", 1))
        seen = len(self.ov.method_calls)
        old.join(WAIT)
        self.assertFalse(old.is_alive())
        # The old command stopped and left everything to the new listen.
        self.assertEqual(self.ov.method_calls[seen:], [])     # no "Stopped.", no hide
        self.assertEqual(lis.state, "listening")
        self.assertIsNone(lis._follow_request)
        self.assertFalse(lis._reset_due)
        self.assertIsNotNone(a._duck)                         # still turned down
        a.ducker.restore.assert_not_called()
        entry = a._log_command.call_args.args[0]
        self.assertEqual((entry["outcome"], entry["replaced"]), ("stopped", "a second Hey Jarvis"))
        self.assertIsNone(a._cmd_gen)

        # The new command runs normally, with the box back.
        lis.wake.score = 0.0
        new = self.say("open netflix")
        new.join(WAIT)
        self.assertFalse(new.is_alive())
        self.assertEqual(self.decided, [("Open YouTube.", 0), ("Open Netflix.", 1)])
        self.ov.thinking.assert_called_with("Open Netflix.")
        a.ducker.restore.assert_called_once()                 # its own end: sound back up
        self.assertEqual(lis.state, "idle")
        self.assertTrue(lis._reset_due)

    def test_a_restart_before_the_app_got_the_words(self):
        lis, a = self.lis, self.a
        lis.final.hold = threading.Event()               # the hearing is still running
        start_listening(lis, quiet=True)
        old = self.say("open youtube")
        self.assertTrue(lis.final.entered.wait(WAIT))
        lis.wake.score = 0.6
        lis._step(block(), a)
        seen = len(self.ov.method_calls)
        lis.final.hold.set()
        old.join(WAIT)
        self.assertFalse(old.is_alive())
        self.assertEqual(self.decided, [])               # "open YouTube" never ran
        self.assertEqual(self.ov.method_calls[seen:], [])
        self.assertEqual(lis.state, "listening")
        a.ducker.restore.assert_not_called()

    def test_an_old_command_that_reaches_the_app_late_doesnt_run(self):
        a = self.a
        a.restart_for_wake(1)
        a.handle("open youtube", {"gen": 0})
        self.assertEqual(self.decided, [])
        a.ducker.restore.assert_not_called()
        a.handle("open netflix", {"gen": 1})
        self.assertEqual(self.decided, [("open netflix", 1)])


class AppPiecesTest(unittest.TestCase):
    def test_the_box_is_quiet_only_for_a_replaced_command(self):
        a = real_app()
        real = a.overlay
        a.restart_for_wake(1)
        self.assertIsInstance(a.overlay, app_mod._BoxGate)
        a._cmd_gen = 0                                   # the replaced one is winding down
        a.overlay.message("Stopped.")
        a.overlay.hide().wait(1.0)
        real.message.assert_not_called()
        real.hide.assert_not_called()
        a.overlay.set_theme("sui")                       # not a display call: passes
        real.set_theme.assert_called_once_with("sui")
        a._cmd_gen = 1                                   # the new command
        a.overlay.message("Opening Netflix")
        real.message.assert_called_once_with("Opening Netflix")
        a._cmd_gen = None                                # between commands
        a.overlay.hide()
        real.hide.assert_called_once()

    def test_a_running_command_is_cancelled_like_terminate(self):
        a = real_app(duck={"strong": True})
        with a._busy:
            self.assertTrue(a.restart_for_wake(1))       # the sound is down
            self.assertTrue(a._cancel.is_set())
        self.assertEqual(a._gen, 1)
        a.restart_for_wake(0)
        self.assertEqual(a._gen, 1)                      # never goes back

    def test_flash_of_a_replaced_command_doesnt_wait(self):
        a = real_app()
        a._gen, a._cmd_gen = 1, 0
        with mock.patch.object(app_mod.time, "sleep") as sleep:
            a._flash("Stopped.")
        sleep.assert_not_called()
        a.overlay.message.assert_not_called()


class ListenerThreadRequestsTest(unittest.TestCase):
    def test_an_old_question_doesnt_take_over_a_new_listen(self):
        app = fake_app()
        lis = make_listener(app)
        start_listening(lis)
        lis._gen = 1
        lis._follow_request = (0, "Which show?")
        listening = lis.overlay.listening.call_count
        lis._step(block(), app)
        self.assertIsNone(lis._follow_request)
        self.assertEqual(lis.overlay.listening.call_count, listening)
        self.assertFalse(lis._follow)

    def test_model_reset_happens_on_the_listener_thread(self):
        lis = make_listener()
        lis._reset_due = True
        lis._ring.append(block())
        lis._step(block(), None)                         # idle
        self.assertFalse(lis._reset_due)
        self.assertEqual(lis.wake.resets, 1)


if __name__ == "__main__":
    unittest.main()
