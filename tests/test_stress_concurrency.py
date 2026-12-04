"""Stress: the listener thread, the finish thread (app.handle runs the whole action there)
and the stop word, together (design note: "when I'm running my PC, it is doing some
action. How will they operate together"). Rules 20 ("terminate" is a hard stop), 21, 29.

Tests marked expectedFailure prove a defect that isn't fixed yet; when it is, remove the
mark (unittest then reports an "unexpected success" until you do).
Fakes only: no mic, no models, no Claude, no windows, keys, media or volume, no data/.
"""
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import app as app_mod
from jarvis import progress
from jarvis.tools import Plan, Question

from test_stress_helpers import (FakeBrain, FakeMedia, FakeTools, follow_question,
                                 listening_listener, make_app, make_listener, tone)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(app_mod.time, "sleep")      # _flash and friends: no waiting
        self.sleep = p.start()
        self.addCleanup(p.stop)

    def app(self, answer=("open_app", {"name": "youtube"}), special=None):
        return make_app(self.tmp.name, FakeBrain(answer), FakeTools(special))


class TerminateDuringTranscriptionTest(_Base):
    """'terminate' said after the command ended but while it is still being turned into
    text (Whisper English + Hindi pass, Parakeet: 0.2 s to 6.5 s, the 23:57 command took
    5.6 s). The listener is already 'busy', so both ears run (listener._busy_step), but:
    the trained ear's app._heard_stop returns at once because app._busy isn't held yet,
    and the speech ear's app.request_stop sets _cancel, which app._handle then clears at
    its start. The command runs anyway."""

    def run_with_stop_during_whisper(self, ear):
        app = self.app()
        lis = make_listener(app.overlay)

        def transcribe(audio, timeout=None, language=None):
            ear(app)                             # the listener thread hears "terminate" now
            return "Open YouTube."
        app.whisper = mock.Mock(ready=True, cfg={"timeout": 3.0, "hindi": False},
                                transcribe=transcribe)
        lis._finish(tone(), "open youtube", app, "open youtube")
        return app

    def test_spoken_terminate_while_transcribing_stops_it(self):
        app = self.run_with_stop_during_whisper(lambda a: a.request_stop())
        self.assertEqual(app.tools.ran, [])              # was: ['open_app']
        self.assertEqual(app.brain.calls, 0)             # not even decided
        self.assertIn("Stopped.", app.overlay.messages())
        self.assertIsNone(app._flight)

    def test_trained_terminate_while_transcribing_stops_it(self):
        app = self.run_with_stop_during_whisper(lambda a: a._heard_stop())
        self.assertEqual(app.tools.ran, [])              # was: ['open_app']
        self.assertEqual(app.overlay.last_visible()[0], "hide")

    def test_terminate_during_transcription_brings_the_sound_back(self):
        app = self.app()
        app.duck_for_wake(strong=True)
        lis = make_listener(app.overlay)

        def transcribe(audio, timeout=None, language=None):
            app._heard_stop()
            return "Open YouTube."
        app.whisper = mock.Mock(ready=True, cfg={"timeout": 3.0, "hindi": False},
                                transcribe=transcribe)
        lis._finish(tone(), "open youtube", app, "open youtube")
        self.assertEqual(app.tools.ran, [])
        self.assertIsNone(app._duck)
        self.assertEqual(app.ducker.restores, 1)

    def test_an_old_stop_doesnt_stop_the_next_command(self):
        # "terminate" said when nothing ran, then a real command: it runs.
        app = self.app()
        app.request_stop()
        app._heard_stop()
        lis = make_listener(app.overlay)
        lis._finish(tone(), "open youtube", app, "open youtube")
        self.assertEqual(app.tools.ran, ["open_app"])

    def test_a_dropped_command_leaves_nothing_in_flight(self):
        # Too quiet: never reaches the app. A stop afterwards (idle) does nothing.
        app = self.app()
        lis = make_listener(app.overlay)
        lis._finish(np.zeros(8000, np.float32), "", app, "")
        self.assertIsNone(app._flight)
        app._heard_stop()
        self.assertFalse(app._cancel.is_set())
        self.assertNotIn("working", [c[0] for c in app.overlay.calls])

    def test_a_stop_for_the_new_command_isnt_taken_by_the_replaced_one(self):
        # Rule 29: the old command (gen 0) is dropped after a second "Hey Jarvis"; the
        # new one (gen 1) is in flight and "terminate" comes: the new one stops.
        app = self.app()
        app.command_in_flight(0)
        app.restart_for_wake(1)
        app.command_in_flight(1)
        app._heard_stop()
        app.command_dropped(0)                       # the old one's finish thread
        app.handle("open youtube", {"gen": 1})
        self.assertEqual(app.tools.ran, [])
        self.assertIsNone(app._flight)


class TerminateAtEachStageTest(_Base):
    """What held up: 'terminate' while listening, deciding, showing and between steps."""

    def test_while_listening_drops_the_command_and_restores_the_sound(self):
        app = self.app()
        app.duck_for_wake(strong=True)
        lis = listening_listener(app, partial="play the terminate")
        lis._listen_step(np.zeros(1280, np.float32), app)
        self.assertEqual(lis.state, "idle")
        self.assertIsNone(app._duck)
        self.assertEqual(app.ducker.restores, 1)
        self.assertEqual(app.tools.ran, [])

    def test_while_deciding_both_ears(self):
        for ear in (lambda a: a._heard_stop(), lambda a: a.request_stop()):
            app = self.app()

            def decide(text, a=app, e=ear):
                e(a)
                return "open_app", {"name": "youtube"}
            app.brain.answer = decide
            app.duck_for_wake(strong=True)
            app.handle("open youtube", {"strong": True})
            self.assertEqual(app.tools.ran, [])
            self.assertIn("Stopped.", app.overlay.messages())
            self.assertIsNone(app._duck)                  # sound back up
            self.assertFalse(app._busy.locked())

    def test_while_the_box_shows_the_action(self):
        app = self.app()
        real_final = app.overlay.final

        def final(text, action=None):
            real_final(text, action)
            app._heard_stop()
        app.overlay.final = final
        app.handle("open youtube", {})
        self.assertEqual(app.tools.ran, [])

    def test_between_steps(self):
        app = self.app(("steps", {"steps": [{"tool": "a", "args": {}},
                                            {"tool": "b", "args": {}}]}),
                       special={"a": lambda args, ran: Plan(
                           "A", lambda: (ran.append("a"), app._heard_stop())[1])})
        app.handle("do a then b", {})
        self.assertEqual(app.tools.ran, ["a"])
        self.assertIn("Stopped.", app.overlay.messages())

    def test_a_question_then_terminate_while_answering_clears_it(self):
        app = self.app(("video", {"vague": True}),
                       special={"video": lambda args, ran: Plan("", lambda: None,
                                                                ask="Which video?")})
        app.duck_for_wake(strong=True)
        app.handle("play a video", {"strong": True})
        self.assertIsNotNone(app._pending)
        self.assertIsNotNone(app._duck)                   # kept down for the answer
        lis = listening_listener(app, partial="terminate", follow=True)
        lis._listen_step(np.zeros(1280, np.float32), app)
        self.assertIsNone(app._pending)
        self.assertIsNone(app._duck)
        self.assertEqual(lis.state, "idle")


class MicThreadBlockedTest(_Base):
    """Mistakes not to repeat: "Keep slow calls out of the mic loop". After a sure
    'Hey Jarvis' over a video with nothing said, _listen_step (the mic thread) calls
    app.wake_ended -> end_duck(pause=True), which talks to the media helper (two tries,
    4-10 s timeout each when it is stuck or restarting), writes memory.json and the
    command log, all before the next mic block is read."""

    def test_pausing_after_silence_isnt_done_on_the_mic_thread(self):
        app = self.app()
        app.duck_for_wake(strong=True)
        media = FakeMedia()
        lis = listening_listener(app, waited_s=6.0)        # 6 s, nothing said
        with mock.patch("jarvis.media.shared", return_value=media):
            lis._listen_step(np.zeros(1280, np.float32), app)
            media.called.wait(2.0)                         # done on a worker
            for t in threading.enumerate():
                if t.name == "wake-ended":
                    t.join(5)
        self.assertEqual(lis.state, "idle")
        self.assertTrue(media.pause_threads)
        self.assertNotEqual(media.pause_threads[0], threading.get_ident())   # was: same
        self.assertIsNone(app._duck)
        self.assertEqual(app.ducker.restores, 1)            # and the sound comes back

    def test_a_stuck_media_helper_doesnt_hold_the_mic_thread(self):
        app = self.app()
        app.duck_for_wake(strong=True)
        release, entered, finished = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)

        class Stuck(FakeMedia):
            def pause_playing(self, want=""):
                entered.set()
                release.wait(5)                            # the helper hangs
                finished.set()
                return []
        lis = listening_listener(app, waited_s=6.0)
        with mock.patch("jarvis.media.shared", return_value=Stuck()):
            lis._listen_step(np.zeros(1280, np.float32), app)   # returns at once
            self.assertFalse(finished.is_set())             # the helper is still stuck
            self.assertTrue(entered.wait(5))
            self.assertEqual(lis.state, "idle")             # the next block is read now
            release.set()
            for t in threading.enumerate():
                if t.name == "wake-ended":
                    t.join(5)
        self.assertEqual(app.ducker.restores, 1)

    def test_a_dead_media_helper_still_brings_the_sound_back(self):
        app = self.app()
        app.duck_for_wake(strong=True)
        media = FakeMedia()
        media.fail = True
        with mock.patch("jarvis.media.shared", return_value=media), \
                self.assertLogs("jarvis", "WARNING"):
            app.wake_ended(said_nothing=True)
        self.assertEqual(len(media.pause_threads), 2)       # two tries, then gives up
        self.assertEqual(app.ducker.restores, 1)
        self.assertIsNone(app._duck)


class WakeModelResetThreadTest(_Base):
    """sherpa-onnx / openWakeWord state is not thread-safe (Mistakes: the 2026-11-17
    access violation). _finish (finish thread) used to call _reset_wake ->
    personal.reset() (openWakeWord AudioFeatures.reset rebuilds its buffers) while the
    listener thread's _busy_step scores the same object for the trained 'terminate'.
    Fixed 2026-11-18 by the second-wake work (_reset_due, done in Listener._step)."""

    def test_personal_model_is_reset_only_on_the_listener_thread(self):
        app = self.app(("ignore", {}))
        lis = make_listener(app.overlay)
        seen = []
        lis.personal = mock.Mock()
        lis.personal.reset.side_effect = lambda: seen.append(threading.current_thread().name)
        th = threading.Thread(target=lis._finish, name="finish",
                              args=(tone(), "so then", app, "so then"))
        th.start()
        th.join(10)
        self.assertNotIn("finish", seen)                      # fails: ['finish']


class FollowUpHandOverTest(_Base):
    """What held up: a question hands the listening over to the listener thread (never
    _begin on the finish thread), and a dropped answer ends the question."""

    def test_question_goes_to_the_listener_thread(self):
        app = self.app(("video", {"vague": True}),
                       special={"video": lambda args, ran: Plan("", lambda: None,
                                                                ask="Which video?")})
        lis = make_listener(app.overlay)
        lis._finish(tone(), "play a video", app, "play a video")
        self.assertEqual(follow_question(lis), "Which video?")
        self.assertIsNone(app.follow_up)
        self.assertEqual(lis.state, "busy")          # until the listener thread takes it

    def test_too_quiet_answer_clears_the_question(self):
        app = self.app()
        app._pending = {"request": "play a video", "question": "Which?", "rounds": 1,
                        "at": app_mod.time.monotonic()}
        app.follow_up = None
        lis = make_listener(app.overlay)
        lis._follow = True
        lis._finish(np.zeros(8000, np.float32), "", app, "")
        self.assertIsNone(app._pending)
        self.assertEqual(lis.state, "idle")

    def test_question_from_the_action_itself(self):
        # (not a media-starting tool: those pause what was turned down first, by design)
        app = self.app(("whatsapp_open", {}),
                       special={"whatsapp_open": lambda args, ran: Plan(
                           "WhatsApp", lambda: Question("Which chat?"))})
        app.duck_for_wake(strong=True)
        app.handle("open my chat", {"strong": True})
        self.assertEqual(app.follow_up, "Which chat?")
        self.assertIsNotNone(app._duck)              # down until the answer
        app.cancel_follow_up()
        self.assertIsNone(app._duck)


class HammerTest(_Base):
    """Commands back to back while other threads fire the trained stop ear and progress
    notes at random moments. Whatever the timing, nothing may be left behind: the busy
    lock free, the sound back up, no progress sink, no question half set."""

    def test_invariants_hold_under_racing_threads(self):
        app = self.app()
        stop = threading.Event()

        def stopper():
            while not stop.is_set():
                app._heard_stop()
                stop.wait(0.0005)

        def notes():
            while not stop.is_set():
                progress.say("Looking at the screen")
                stop.wait(0.0003)
        others = [threading.Thread(target=stopper), threading.Thread(target=notes)]
        for t in others:
            t.start()
        try:
            for i in range(300):
                if i % 3 == 0:
                    app.duck_for_wake(strong=bool(i % 2))
                app.handle(f"open youtube {i}", {"strong": True})
                if app.follow_up:
                    app.follow_up = None
                    app.cancel_follow_up()
        finally:
            stop.set()
            for t in others:
                t.join(5)
        self.assertFalse(app._busy.locked())
        self.assertIsNone(app._duck)
        self.assertEqual(app.ducker.ducks, app.ducker.restores)
        self.assertIsNone(progress._sink)
        self.assertIsNone(app._pending)
        self.assertEqual(app.overlay.errors(), [])


class SecondWakeDuringMessageTest(_Base):
    """Rule 29 (second "Hey Jarvis" starts over), with the message of the command before
    still on screen: _flash sleeps the message's reading time (1.4 s, up to 8 s for an
    error or answer) with a plain time.sleep while holding app._busy. restart_for_wake
    sets _cancel and gates the box, but the sleep isn't cut short, so the new command's
    handle waits on _busy for the rest of it (and the box shows nothing new meanwhile)."""

    def test_new_command_doesnt_wait_for_the_old_message(self):
        if not hasattr(app_mod.Jarvis, "restart_for_wake"):
            self.skipTest("no second-wake support in this app.py")
        app = self.app(("answer", {"text": "word " * 30}))      # an 8 s answer
        app.listener = SimpleNamespace(learner=None)    # voice commands: a wake can come
        showing, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        real_message = app.overlay.message

        def message(text, status="Jarvis", error=False):
            real_message(text, status, error)
            if threading.current_thread().name == "old":
                showing.set()                    # the old answer is on screen
        app.overlay.message = message

        def fake_sleep(seconds):
            # A plain sleep for the reading time (the defect) would hold the new command
            # up until `release`. (The fix waits on an event the restart sets.)
            if threading.current_thread().name == "old":
                release.wait(5)
        self.sleep.side_effect = fake_sleep
        old = threading.Thread(target=app.handle, args=("what's the time", {}), name="old")
        old.start()
        self.assertTrue(showing.wait(5))
        app.restart_for_wake(app._gen + 1)       # his second "Hey Jarvis" now
        app.brain.answer = ("open_app", {"name": "netflix"})
        new = threading.Thread(target=app.handle, name="new",
                               args=("open netflix", {"gen": app._gen}))
        new.start()
        new.join(1.0)
        ran_in_time = list(app.tools.ran)
        release.set()
        old.join(5)
        new.join(5)
        self.assertEqual(ran_in_time, ["open_app"])        # was: [] (waited)

    def test_terminate_ends_a_long_message_at_once(self):
        app = self.app(("answer", {"text": "word " * 30}))
        app.listener = SimpleNamespace(learner=None)
        showing = threading.Event()
        real_message = app.overlay.message

        def message(text, status="Jarvis", error=False):
            real_message(text, status, error)
            showing.set()
        app.overlay.message = message
        th = threading.Thread(target=app.handle, args=("what's the time", {}))
        th.start()
        self.assertTrue(showing.wait(5))
        app._heard_stop()                           # the trained ear, mid-message
        th.join(2.0)                                # an 8 s message would still be up
        self.assertFalse(th.is_alive())
        self.assertEqual(app.overlay.last_visible()[0], "hide")
        self.assertFalse(app._busy.locked())


class LateStopBoxTest(_Base):
    """app._heard_stop (the trained 'terminate', listener thread) checks app._busy and
    then shows "Stopping · Terminate" with overlay.working, which opens the island if it
    is hidden. app.handle still holds _busy after the box was told to hide: while it
    fades out (hide().wait(1.0)), and in the finally (end_duck, command log, learning,
    credit note). A 'terminate' that lands then (he says it because the action is wrong,
    the action finishes first) opens "Stopping" after the last hide, and nothing hides
    it: the island stays up until the next wake."""

    def test_terminate_as_the_box_fades_out_leaves_no_box(self):
        app = self.app(special={"open_app": lambda args, ran: Plan(
            "Open  ·  YouTube", lambda: "It's already open.")})
        fired = []

        def as_it_fades():
            if not fired:
                fired.append(1)
                app._heard_stop()                    # the ear fires during the fade-out
        app.overlay.on_hide_wait = as_it_fades
        app.handle("open youtube", {})
        self.assertTrue(fired)
        self.assertEqual(app.overlay.last_visible()[0], "hide")   # was: 'working'
        self.assertFalse(app._stop_box)

    def test_terminate_after_the_command_ended_shows_nothing(self):
        # handle() is done (its tail), _busy not yet released, or long released: no box.
        app = self.app()
        app.handle("open youtube", {})
        n = len(app.overlay.calls)
        with app._busy:                              # as if in the last instant of handle
            app._heard_stop()
        app._heard_stop()
        self.assertEqual(app.overlay.calls[n:], [])

    def test_terminate_as_a_question_goes_up_drops_the_question(self):
        # Rule 20: "terminate" is a hard stop. It lands as the question shows: no
        # "Stopping" left on screen, no answer listened for, the sound back up.
        app = self.app(("video", {"vague": True}),
                       special={"video": lambda args, ran: Plan("", lambda: None,
                                                                ask="Which video?")})
        app.duck_for_wake(strong=True)
        real_message = app.overlay.message

        def message(text, status="Jarvis", error=False):
            real_message(text, status, error)
            app._heard_stop()
        app.overlay.message = message
        lis = make_listener(app.overlay)
        lis._finish(tone(), "play a video", app, "play a video")
        self.assertEqual(app.overlay.last_visible()[0], "hide")
        self.assertIsNone(follow_question(lis))
        self.assertIsNone(app._pending)
        self.assertIsNone(app._duck)
        self.assertEqual(lis.state, "idle")


if __name__ == "__main__":
    unittest.main()
