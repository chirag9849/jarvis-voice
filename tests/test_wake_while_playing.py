"""False wakes while media plays (design note: "it wakes falsely a lot from YouTube /
Netflix / Spotify"). From the command log of 11-12 Dec, media playing, the sound check
saying "voice", voice id off:
  A: his model alone on a video's speech (stock 0.001-0.018, his model 0.54-0.96);
  B: the stock model alone while Netflix played ("Pause." at 0.517 with his model 0.0).
While media plays, a wake that is not strong over the sound is checked like an unsure
wake and needs a yes; every unsure wake needs a yes; the loose "Hey ..." rule is off.
Nothing changes while no media plays. Fakes only: no mic, sound, media, models or APIs."""
import threading
import unittest
from collections import deque
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import listener


def make(mine, stock, playing=True, media=True, room="voice", gate=0.02, play_gate=0.02,
         plausible=True, wake_cfg=None):
    lis = listener.Listener.__new__(listener.Listener)
    lis.state = "idle"
    lis._ring = deque(maxlen=30)
    lis._stock_recent = deque(maxlen=6)
    lis.wake = mock.Mock()
    lis.wake.predict.return_value = {"hey_jarvis": stock}
    lis.wake_name = "hey_jarvis"
    lis.threshold = 0.3
    lis.personal = SimpleNamespace(score=lambda x: mine, threshold=0.9, gate=gate,
                                   play_gate=play_gate, last=None)
    lis._check_model_file = lambda now: None
    lis._last_wake = 0.0
    lis._mic_hint_at = float("-inf")
    lis.overlay = mock.Mock()
    lis.voice = SimpleNamespace(score_wake=lambda audio: 0.5,
                                wake_is_plausible=lambda v, **kw: plausible)
    lis.echo = SimpleNamespace(
        judge=lambda: ("voice" if room == "voice" else "unknown", 1.0),
        room_check=lambda: None if room is None else {
            "verdict": room, "above": 40, "r": 0.3, "lag_ms": 500, "pc_level": -8.6,
            "voice_level": -0.1, "device": "Headphones"})
    lis.learner = None
    lis.pc_sound = SimpleNamespace(playing=lambda: playing, media_playing=lambda: media,
                                   mic_taken=lambda: None)
    lis._begin = mock.Mock()
    lis._app = SimpleNamespace(duck_for_wake=mock.Mock())
    lis.cfg = {"wake": dict({"on_media": "duck"}, **(wake_cfg or {}))}
    return lis


def step(lis):
    lis._idle_step(np.zeros(1280, np.float32))
    return lis._begin.called


def run_check(lis, whisper, scribe=None):
    """The wake check as _begin starts it, with fake hearings; returns the finished
    (done, box)."""
    lis._pause_only = False
    lis.pc_sound = SimpleNamespace(mic_taken=lambda: None)
    lis._app.dry_run = False
    lis._app.whisper = SimpleNamespace(ready=True,
                                       transcribe=lambda a, timeout=3.0: whisper)
    lis._app.scribe = None if scribe is None else SimpleNamespace(
        transcribe=lambda a, hints, language="en": scribe)
    lis._check_wake()
    done, box = lis._wake_check
    assert done.wait(2.0)
    return done, box


def settled(lis, check):
    meta = dict(lis._wake_meta)
    listener.Listener._settle_wake(meta, check, wait_s=0.05)
    return meta


B_CASES = ((0.517, 0.0), (0.553, 0.008), (0.522, 0.0))
A_CASES = ((0.001, 0.806), (0.002, 0.77), (0.018, 0.544), (0.006, 0.961),
           (0.001, 0.859), (0.001, 0.599))


class StockOnlyOverMediaTest(unittest.TestCase):
    """B: the stock model alone, a show's own line, media playing."""

    def test_checked_and_needs_a_yes(self):
        for stock, mine in B_CASES:
            lis = make(mine, stock)
            self.assertTrue(step(lis), stock)
            self.assertTrue(lis._unsure, stock)
            self.assertFalse(lis._soft, stock)
            meta = lis._wake_meta
            self.assertTrue(meta["unsure"] and meta["needs_yes"] and meta["play_check"])
            # Not turned down yet: only at the check's yes; the box waits too.
            lis._app.duck_for_wake.assert_not_called()
            self.assertIsNotNone(lis._on_wake_yes)

    def test_dropped_without_a_yes(self):
        lis = make(0.0, 0.517)
        step(lis)
        meta = settled(lis, None)                          # no check could run
        self.assertEqual(listener.wake_drop_reason(meta), "no yes in time")
        meta = settled(lis, (threading.Event(), {}))       # no answer in time
        self.assertEqual(listener.wake_drop_reason(meta), "no yes in time")
        lis2 = make(0.0, 0.517)
        step(lis2)
        meta = settled(lis2, run_check(lis2, "is your uniform. Buzz!"))
        self.assertIsNotNone(listener.wake_drop_reason(meta))

    def test_kept_with_whisper_hey_jarvis(self):
        lis = make(0.0, 0.522)
        step(lis)
        check = run_check(lis, "Hey Jarvis.")
        lis._app.duck_for_wake.assert_called_once()        # turned down at the yes
        meta = settled(lis, check)
        self.assertFalse(meta["unsure"])
        self.assertIsNone(listener.wake_drop_reason(meta))

    def test_low_stock_soft_wakes_need_a_yes_too(self):
        for stock in (0.30, 0.32, 0.34):
            lis = make(0.0, stock)
            self.assertTrue(step(lis), stock)
            self.assertTrue(lis._soft and lis._unsure, stock)
            self.assertTrue(lis._wake_meta["needs_yes"], stock)
            meta = settled(lis, (threading.Event(), {}))
            self.assertEqual(listener.wake_drop_reason(meta), "no yes in time")


class PersonalOnlyOverMediaTest(unittest.TestCase):
    """A: his model alone on a video's speech, the room check saying "voice"."""

    def test_needs_a_yes_and_is_dropped_on_no_answer(self):
        for stock, mine in A_CASES:
            # play_gate under the stock score: the by_mine path (not by_music), where
            # an unsure wake had no needs_yes before.
            lis = make(mine, stock, play_gate=0.0005)
            self.assertTrue(step(lis), (stock, mine))
            self.assertTrue(lis._unsure, (stock, mine))
            self.assertTrue(lis._wake_meta["needs_yes"], (stock, mine))
            lis._app.duck_for_wake.assert_not_called()
            meta = settled(lis, (threading.Event(), {}))
            self.assertEqual(listener.wake_drop_reason(meta), "no yes in time")

    def test_his_model_at_its_trigger_from_the_video(self):
        lis = make(0.961, 0.006, play_gate=0.001)
        step(lis)
        meta = settled(lis, run_check(lis, "and then we went down to the river"))
        self.assertIsNotNone(listener.wake_drop_reason(meta))
        lis = make(0.961, 0.006, play_gate=0.001)
        step(lis)
        meta = settled(lis, run_check(lis, "Hey Jarvis, pause."))
        self.assertIsNone(listener.wake_drop_reason(meta))


class LooseRuleTest(unittest.TestCase):
    def test_off_while_media_plays(self):
        lis = make(0.0, 0.32)                             # a soft wake over a video
        step(lis)
        self.assertTrue(lis._soft and lis._play_wake)
        _, box = run_check(lis, "Hey, what's up.")
        self.assertNotIn("ok", box)
        meta = settled(lis, lis._wake_check)
        self.assertIsNotNone(listener.wake_drop_reason(meta))

    def test_on_when_not_playing(self):
        lis = make(0.0, 0.32, playing=False, media=False)
        self.assertTrue(step(lis))
        self.assertTrue(lis._soft)
        self.assertFalse(lis._play_wake)
        self.assertNotIn("needs_yes", lis._wake_meta)
        _, box = run_check(lis, "Hey, what's up.")
        self.assertIn("ok", box)

    def test_wake_heard_ok_itself_unchanged(self):
        self.assertTrue(listener.wake_heard_ok("whisper", "Hey, what's up.", loose=True))
        self.assertFalse(listener.wake_heard_ok("whisper", "Hey, what's up."))
        self.assertTrue(listener.wake_heard_ok("whisper", "Hey Jarvis."))


class StrongOverSoundTest(unittest.TestCase):
    def test_rule(self):
        f = listener.strong_over_sound
        self.assertTrue(f(0.9, 0.0, 0.9))
        self.assertTrue(f(0.85, 0.0, None))
        self.assertTrue(f(0.75, 0.95, 0.9))
        self.assertFalse(f(0.75, 0.5, 0.9))
        self.assertFalse(f(0.75, 0.95, None))
        self.assertFalse(f(0.6, 1.0, 0.9))

    def test_a_strong_wake_dips_at_once(self):
        for stock, mine in ((0.9, 0.0), (0.75, 0.95)):
            lis = make(mine, stock)
            self.assertTrue(step(lis))
            self.assertFalse(lis._unsure, (stock, mine))
            self.assertNotIn("needs_yes", lis._wake_meta)
            self.assertNotIn("play_check", lis._wake_meta)
            lis._app.duck_for_wake.assert_called_once()

    def test_config_keys(self):
        lis = make(0.0, 0.9, wake_cfg={"play_sure_stock_alone": 0.95})
        step(lis)
        self.assertTrue(lis._wake_meta.get("needs_yes"))
        lis = make(0.95, 0.65, wake_cfg={"play_sure_stock": 0.6})
        step(lis)
        self.assertFalse(lis._unsure)
        lis._app.duck_for_wake.assert_called_once()

    def test_pause_mode_never_pauses_on_an_unchecked_wake(self):
        lis = make(0.0, 0.52, wake_cfg={"on_media": "pause"})
        self.assertFalse(step(lis))


class NotPlayingUnchangedTest(unittest.TestCase):
    """No media: the same wakes as before the change."""

    def test_stock_only(self):
        for playing in (False, True):                     # sound but no media, too
            lis = make(0.0, 0.52, playing=playing, media=False)
            self.assertTrue(step(lis))
            self.assertFalse(lis._unsure)
            self.assertFalse(lis._soft)
            self.assertFalse(lis._play_wake)
            self.assertNotIn("needs_yes", lis._wake_meta)
            self.assertNotIn("play_check", lis._wake_meta)

    def test_soft_wake(self):
        lis = make(0.0, 0.32, playing=False, media=False)
        step(lis)
        self.assertTrue(lis._soft and lis._unsure)
        self.assertNotIn("needs_yes", lis._wake_meta)
        meta = settled(lis, (threading.Event(), {}))
        self.assertIsNone(listener.wake_drop_reason(meta))   # no answer: stays unsure

    def test_personal_only(self):
        lis = make(0.96, 0.006, playing=False, media=False, gate=0.001)
        self.assertTrue(step(lis))
        self.assertTrue(lis._unsure)
        self.assertNotIn("needs_yes", lis._wake_meta)
        meta = settled(lis, (threading.Event(), {}))
        self.assertIsNone(listener.wake_drop_reason(meta))

    def test_sure_wake(self):
        lis = make(0.95, 0.6, playing=False, media=False)
        step(lis)
        self.assertFalse(lis._unsure)
        self.assertEqual(lis._begin.call_args.kwargs.get("pause_only"), False)


if __name__ == "__main__":
    unittest.main()
