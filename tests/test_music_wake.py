"""2026-11-18 16:04 (owner: "I said hey Jarvis like 5 to 6 times when it was playing
Spotify and it didn't pick it up one time"): over the music his trained model scored
0.58-0.78 (trigger 0.9) and the stock one 0.001-0.07, so nothing woke; and the learner
kept all those tries as his ordinary talk. Fakes only: no mic, sound, models or files."""
import unittest
from collections import deque
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import listener, wakelearn


def make(mine, stock=0.003, playing=True, room="voice", taken=None, media=True,
         judge=None):
    lis = listener.Listener.__new__(listener.Listener)
    lis.state = "idle"
    lis._ring = deque(maxlen=30)
    lis._stock_recent = deque(maxlen=6)
    lis.wake = mock.Mock()
    lis.wake.predict.return_value = {"hey_jarvis": stock}
    lis.wake_name = "hey_jarvis"
    lis.threshold = 0.3
    lis.personal = SimpleNamespace(score=lambda x: mine, threshold=0.9, gate=0.02,
                                   play_gate=0.02, last=None)
    lis._check_model_file = lambda now: None
    lis._last_wake = 0.0
    lis._mic_hint_at = float("-inf")   # never shown (0.0 is "recent" on a machine up < 120 s)
    lis.overlay = mock.Mock()
    lis.voice = SimpleNamespace(score_wake=lambda audio: 0.5,
                                wake_is_plausible=lambda v, **kw: False)
    verdict = room if room is not None else "unknown"
    lis.echo = SimpleNamespace(
        judge=lambda: (judge or ("voice" if room == "voice" else "unknown"), 1.0),
        room_check=lambda: None if room is None else {
            "verdict": room, "above": 40, "r": 0.3, "lag_ms": 500, "pc_level": -8.6,
            "voice_level": -0.1, "device": "Headphones"})
    lis.learner = None
    lis.pc_sound = SimpleNamespace(playing=lambda: playing, media_playing=lambda: media,
                                   mic_taken=lambda: taken)
    lis._begin = mock.Mock()
    lis._app = SimpleNamespace(duck_for_wake=mock.Mock())
    lis.cfg = {"wake": {"on_media": "duck"}}
    lis._verdict = verdict
    return lis


def step(lis):
    lis._idle_step(np.zeros(1280, np.float32))
    return lis._begin.called


class MusicWakeTest(unittest.TestCase):
    def test_his_tries_over_spotify_now_wake_and_get_checked(self):
        for mine in (0.58, 0.66, 0.78):
            lis = make(mine)
            self.assertTrue(step(lis), mine)
            self.assertTrue(lis._unsure, mine)        # Whisper must hear "Jarvis"
            self.assertFalse(lis._soft, mine)         # the strict check, not "Hey ..."
            self.assertTrue(lis._wake_meta["unsure"])
            # The music isn't turned down yet: only once the check hears "Jarvis".
            lis._app.duck_for_wake.assert_not_called()
            self.assertIsNotNone(lis._on_wake_yes)
            lis._on_wake_yes()
            lis._app.duck_for_wake.assert_called_once()

    def test_the_check_turns_it_down_once_on_the_first_yes(self):
        lis = make(0.7)
        step(lis)
        duck = lis._app.duck_for_wake
        lis._unsure, lis._pause_only = True, False
        lis._wake_clip = np.zeros(16000, np.float32)
        lis.pc_sound = SimpleNamespace(mic_taken=lambda: None)
        lis._app.dry_run = False
        lis._app.whisper = SimpleNamespace(ready=True, transcribe=lambda a, timeout=3.0:
                                           "Hey Jarvis.")
        lis._app.scribe = SimpleNamespace(transcribe=lambda a, hints, language="en":
                                          "Hey, Jarvis.")
        lis._check_wake()
        done, box = lis._wake_check
        self.assertTrue(done.wait(2.0))               # one thread: Whisper, then maybe Scribe
        duck.assert_called_once()
        self.assertIsNone(lis._on_wake_yes)

    def test_a_no_never_turns_it_down(self):
        lis = make(0.7)
        step(lis)
        duck = lis._app.duck_for_wake
        lis._unsure, lis._pause_only = True, False
        lis._wake_clip = np.zeros(16000, np.float32)
        lis.pc_sound = SimpleNamespace(mic_taken=lambda: None)
        lis._app.dry_run = False
        lis._app.whisper = SimpleNamespace(ready=True, transcribe=lambda a, timeout=3.0:
                                           "Hey, what's up.")
        lis._app.scribe = None
        lis._check_wake()
        done, _ = lis._wake_check
        self.assertTrue(done.wait(2.0))
        duck.assert_not_called()

    def test_pause_mode_never_pauses_on_an_unchecked_wake(self):
        lis = make(0.7)
        lis.cfg = {"wake": {"on_media": "pause"}}
        self.assertFalse(step(lis))

    def test_the_songs_own_voice_never_wakes(self):
        for room in ("pc", "unknown", None):
            self.assertFalse(step(make(0.7, room=room)), room)

    def test_below_the_music_bar_nothing(self):
        self.assertFalse(step(make(0.45)))

    def test_no_sound_playing_keeps_the_old_bar(self):
        self.assertFalse(step(make(0.78, playing=False)))

    def test_another_app_on_the_mic(self):
        self.assertFalse(step(make(0.7, taken="Wispr Flow")))

    def test_an_unsure_wake_over_media_dips_only_after_the_check(self):
        # His model sure, the stock one barely: unsure (as before), and with the new echo
        # cancelling a video's word can do this now and then: no dip until "Jarvis".
        lis = make(0.99, stock=0.05)
        self.assertTrue(step(lis))
        self.assertFalse(lis._soft)
        self.assertTrue(lis._unsure)
        lis._app.duck_for_wake.assert_not_called()
        self.assertIsNotNone(lis._on_wake_yes)

    def test_a_sure_wake_still_dips_at_once(self):
        # Strong over the sound (both models on it, 2026-12-13: stock 0.6 is checked now).
        lis = make(0.99, stock=0.75)
        self.assertTrue(step(lis))
        self.assertFalse(lis._unsure)
        lis._app.duck_for_wake.assert_called_once()

    def test_loud_music_hides_him_from_the_raw_checks_whisper_decides(self):
        # A song 10 dB over him: the raw-mic checks say "the PC's sound", but his model
        # on the cleaned mic is at its trigger. Checked, never dropped, no dip yet.
        for room, judge in (("pc", "unknown"), (None, "echo"), ("unknown", "echo")):
            lis = make(0.97, room=room, judge=judge)
            self.assertTrue(step(lis), (room, judge))
            self.assertTrue(lis._unsure, (room, judge))
            self.assertFalse(lis._soft, (room, judge))       # strict: "Jarvis" must be heard
            lis._app.duck_for_wake.assert_not_called()

    def test_a_wake_that_needs_a_yes_is_dropped_without_one(self):
        lis = make(0.97, room="pc", judge="echo")
        step(lis)
        meta = dict(lis._wake_meta)
        self.assertTrue(meta["needs_yes"])
        self.assertEqual(listener.wake_drop_reason(meta), "no yes in time")
        listener.Listener._settle_wake(meta, None)            # no check ran: still no
        self.assertEqual(listener.wake_drop_reason(meta), "no yes in time")
        meta["unsure"] = False                                # the check heard "Jarvis"
        self.assertIsNone(listener.wake_drop_reason(meta))
        # An ordinary unsure wake (not over loud sound) keeps today's behaviour.
        self.assertIsNone(listener.wake_drop_reason({"unsure": True}))
        self.assertEqual(listener.wake_drop_reason({"unsure": True, "not_jarvis": True}),
                         "every hearing said no")

    def test_loud_music_below_his_trigger_still_dropped(self):
        for mine in (0.6, 0.85):
            self.assertFalse(step(make(mine, room="pc", judge="echo")), mine)


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class LearnerTriesTest(unittest.TestCase):
    def run_steps(self, scores, playing=False, gap=0.08):
        """scores: personal score per 80 ms step (None = a pause of `gap` seconds with
        nothing near)."""
        clock = Clock()
        L = wakelearn.LiveLearner(folder=None, clock=clock)
        L.flush = lambda wait=False: None
        f = np.ones(wakelearn.DIM)
        for s in scores:
            L.observe(f, s, 0.0, 0.0, 0.9, playing=playing)
            clock.t += gap
        clock.t += 30.0
        L.observe(f, 0.0, 0.0, 0.0, 0.9)        # settles everything
        return L

    def tries(self, n, score=0.6, quiet_steps=40):
        out = []
        for _ in range(n):
            out += [score] * 4 + [0.1] * quiet_steps
        return out

    def test_over_music_a_near_miss_is_never_kept(self):
        L = self.run_steps(self.tries(3), playing=True)
        kept = len(L._neg)
        L2 = self.run_steps([0.1] * len(self.tries(3)), playing=True)
        self.assertLess(kept, len(L2._neg))          # only the low talk windows stay
        self.assertEqual(self.run_steps([0.6] * 12, playing=True)._neg, [])

    def test_without_music_near_misses_stay_talk(self):
        # His everyday talk scores 0.5-0.8 all day; those windows keep false wakes down.
        L = self.run_steps(self.tries(3))
        self.assertGreater(len(L._neg), 0)
        self.assertGreater(len(self.run_steps([0.6] * 12)._neg), 0)


if __name__ == "__main__":
    unittest.main()
