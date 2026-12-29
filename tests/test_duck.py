"""Turning a video down while Jarvis listens, instead of pausing it (2026-11-17 19:03:
the owner's own talk set the trained wake model off over a video and paused it)."""
import json
import tempfile
import threading
import time
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from tests.fakesmall import FakeSmall  # noqa: E402
from jarvis import duck, listener
from jarvis.tools import Plan


class FakeVol:
    def __init__(self, level):
        self.level = level

    def GetMasterVolume(self):
        return self.level

    def SetMasterVolume(self, level, ctx):
        self.level = level


class DuckerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "ducked.json"
        self.brave = FakeVol(0.8)
        self.spotify_paused = FakeVol(1.0)
        self.game = FakeVol(1.0)
        self.sessions = [("brave.exe", 10, 1, self.brave),
                         ("spotify.exe", 11, 0, self.spotify_paused),   # not playing
                         ("game.exe", 12, 1, self.game)]                # not a media app
        self.d = duck.Ducker(self.file, lister=lambda: self.sessions, sync=True,
                             duck_to=duck.DUCK_TO)
        patcher = mock.patch.object(duck.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_playing_media_apps_go_down_and_come_back(self):
        self.d.duck()
        self.assertAlmostEqual(self.brave.level, 0.8 * duck.DUCK_TO)
        self.assertEqual(self.spotify_paused.level, 1.0)
        self.assertEqual(self.game.level, 1.0)
        self.assertTrue(self.file.exists())          # saved before changing anything
        self.d.restore()
        self.assertAlmostEqual(self.brave.level, 0.8)
        self.assertFalse(self.file.exists())
        self.assertFalse(self.d.active)

    def test_a_second_wake_doesnt_duck_twice(self):
        self.d.duck()
        self.d.duck()
        self.d.restore()
        self.assertAlmostEqual(self.brave.level, 0.8)

    def test_a_volume_the_owner_changed_is_left_alone(self):
        self.d.duck()
        self.brave.level = 0.5                       # he moved the slider meanwhile
        self.d.restore()
        self.assertEqual(self.brave.level, 0.5)

    def test_recover_after_a_crash_while_ducked(self):
        self.d.duck()
        fresh = duck.Ducker(self.file, lister=lambda: self.sessions, sync=True)
        fresh.recover()
        self.assertAlmostEqual(self.brave.level, 0.8)
        self.assertFalse(self.file.exists())

    def test_recover_after_dying_on_the_way_back_up(self):
        """Review 2026-11-18: the steps back up weren't saved, so a crash then left the
        app at 22-68%."""
        self.d.duck()
        self.brave.level = 0.8 * 0.45                    # part way back up
        fresh = duck.Ducker(self.file, lister=lambda: self.sessions, sync=True)
        fresh.recover()
        self.assertAlmostEqual(self.brave.level, 0.8)

    def test_an_app_closed_while_down_is_fixed_at_a_later_start(self):
        """Review 2026-11-18: Brave closed while ducked kept 15% for good (Windows
        remembers it) because recover deleted the saved level."""
        self.d.duck()
        nothing = duck.Ducker(self.file, lister=lambda: [], sync=True)
        nothing.recover()                                 # Brave isn't running
        self.assertTrue(self.file.exists())
        later = duck.Ducker(self.file, lister=lambda: self.sessions, sync=True)
        later.recover()
        self.assertAlmostEqual(self.brave.level, 0.8)
        self.assertFalse(self.file.exists())

    def test_recover_with_nothing_saved_does_nothing(self):
        self.d.recover()
        self.assertEqual(self.brave.level, 0.8)

    def test_restore_without_duck_is_harmless(self):
        self.d.restore()
        self.assertEqual(self.brave.level, 0.8)


class LoggingVol(FakeVol):
    """Records every level set, and whether the saved file existed at the first one."""

    def __init__(self, level, file):
        super().__init__(level)
        self.file, self.sets, self.saved_first = file, [], None

    def SetMasterVolume(self, level, ctx):
        if self.saved_first is None:
            self.saved_first = self.file.exists()
        self.sets.append(level)
        super().SetMasterVolume(level, ctx)


class FadeTest(unittest.TestCase):
    """Design note: notice the duck less. It fades down instead of dropping."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "ducked.json"
        self.vol = LoggingVol(0.8, self.file)
        self.d = duck.Ducker(self.file, lister=lambda: [("brave.exe", 10, 1, self.vol)],
                             sync=True, duck_to=0.15)
        self.sleeps = []
        p = mock.patch.object(duck.time, "sleep", side_effect=self.sleeps.append)
        p.start()
        self.addCleanup(p.stop)

    def test_fades_down_in_even_steps_after_saving(self):
        self.d.duck()
        self.assertTrue(self.vol.saved_first)            # saved before the first change
        self.assertEqual(len(self.vol.sets), duck.FADE_STEPS)
        self.assertAlmostEqual(self.vol.sets[-1], 0.8 * 0.15)
        ratios = [b / a for a, b in zip([0.8] + self.vol.sets, self.vol.sets)]
        for r in ratios:
            self.assertAlmostEqual(r, ratios[0], places=2)   # even steps in dB
        self.assertAlmostEqual(sum(self.sleeps), duck.FADE_S * (duck.FADE_STEPS - 1)
                               / duck.FADE_STEPS)
        saved = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual(len(saved[0]["levels"]), duck.FADE_STEPS)

    def test_fades_back_up_to_where_it_was(self):
        self.d.duck()
        self.vol.sets.clear()
        self.d.restore()
        self.assertEqual(len(self.vol.sets), duck.RAMP_STEPS)
        self.assertEqual(self.vol.sets, sorted(self.vol.sets))
        self.assertAlmostEqual(self.vol.level, 0.8)

    def test_owner_moving_it_mid_fade_is_left_alone(self):
        real = self.vol.SetMasterVolume

        def owner_moves(level, ctx):
            real(level, ctx)
            if len(self.vol.sets) == 2:
                FakeVol.SetMasterVolume(self.vol, 0.6, ctx)   # he drags the slider
        self.vol.SetMasterVolume = owner_moves
        self.d.duck()
        self.assertEqual(self.vol.level, 0.6)
        self.assertFalse(self.d.active)
        self.assertFalse(self.file.exists())
        self.d.restore()
        self.assertEqual(self.vol.level, 0.6)

    def test_recover_after_dying_mid_fade(self):
        self.d.duck()
        self.vol.level = self.vol.sets[1]                 # part way down when it died
        fresh = duck.Ducker(self.file, lister=lambda: [("brave.exe", 10, 1, self.vol)],
                            sync=True, duck_to=0.15)
        fresh.recover()
        self.assertAlmostEqual(self.vol.level, 0.8)

    def test_depth_comes_from_the_config(self):
        with mock.patch("jarvis.config.load_config",
                        return_value={"wake": {"duck_to": 0.3}}):
            self.assertAlmostEqual(duck.Ducker(self.file, sync=True).duck_to, 0.3)
        with mock.patch("jarvis.config.load_config",
                        return_value={"wake": {"duck_to": -1}}):
            self.assertAlmostEqual(duck.Ducker(self.file, sync=True).duck_to, 0.02)
        with mock.patch("jarvis.config.load_config", side_effect=OSError):
            self.assertAlmostEqual(duck.Ducker(self.file, sync=True).duck_to, duck.DUCK_TO)


class WatchdogTest(unittest.TestCase):
    def test_never_stays_down(self):
        with tempfile.TemporaryDirectory() as tmp:
            vol = FakeVol(1.0)
            # duck_to given: not his config.toml's [wake] duck_to (review 2026-11-18).
            d = duck.Ducker(Path(tmp) / "d.json", lister=lambda: [("brave.exe", 1, 1, vol)],
                            duck_to=0.15)
            with mock.patch.object(duck, "MAX_DUCK_S", 0.1), \
                    mock.patch.object(duck, "RAMP_S", 0.0):
                d.duck()
                d.wait()
                self.assertLess(vol.level, 0.5)
                end = time.monotonic() + 3
                while vol.level < 0.99 and time.monotonic() < end:
                    time.sleep(0.05)
            self.assertAlmostEqual(vol.level, 1.0)


YT = SimpleNamespace(label=lambda: "YouTube in Brave (x)")


def make_app(tool="ignore", args=None, plan=None, strong=False):
    from jarvis import app as app_mod
    a = app_mod.Jarvis.__new__(app_mod.Jarvis)
    a.cfg = {"overlay": {"hold_ms": 0}, "general": {}, "commands": {"mode": "model"}}
    a.dry_run = False
    a.memory = mock.Mock(recent=[])
    a.overlay = mock.Mock()
    a.brain = mock.Mock()
    a.brain.decide.return_value = (tool, args or {})
    a.small = FakeSmall(a)
    a.tools = mock.Mock()
    a.tools.plan.return_value = plan or Plan("", lambda: None)
    a.listener = None
    a.ducker = mock.Mock()
    a._busy = threading.Lock()
    a._stopping = False
    a._pending = None
    a.follow_up = None
    a._cancel = threading.Event()
    a._wake_paused_at = 0.0
    a._wake_paused = None
    a._duck = None
    a._log_command = mock.Mock()
    a._learn = mock.Mock()
    a._pause_what_plays = mock.Mock(return_value=[YT])
    a.duck_for_wake(strong)
    return a


class AppDuckTest(unittest.TestCase):
    def setUp(self):
        from jarvis import app as app_mod
        p = mock.patch.object(app_mod.time, "sleep")
        p.start()
        self.addCleanup(p.stop)

    def test_talk_brings_the_sound_back_without_pausing(self):
        a = make_app("ignore")
        a.ducker.duck.assert_called_once()
        a.handle("so I told him it's fine", {"strong": False})
        a._pause_what_plays.assert_not_called()
        a.ducker.restore.assert_called_once()
        self.assertIsNone(a._duck)

    def test_a_pause_request_pauses_then_sound_back(self):
        ran = []
        a = make_app("media", {"action": "pause"},
                     Plan("Pause  ·  YouTube", lambda: ran.append("pause")))
        a.handle("pause the video", {"strong": True})
        self.assertEqual(ran, ["pause"])              # the media action paused it
        a._pause_what_plays.assert_not_called()       # not paused twice
        a.ducker.restore.assert_called_once()

    def test_full_screen_runs_and_sound_comes_back(self):
        a = make_app("app_control", {"app": "youtube", "action": "full_screen"},
                     Plan("YouTube · full screen", lambda: None))
        a.handle("make it full screen", {"strong": True})
        a._pause_what_plays.assert_not_called()
        a.ducker.restore.assert_called_once()

    def test_something_new_to_play_pauses_the_old_one_first(self):
        order = []
        a = make_app("spotify_resume", {}, Plan("♫  Spotify  ·  play",
                                                lambda: order.append("spotify")))
        a._pause_what_plays.side_effect = lambda: order.append("pause") or [YT]
        a.handle("play spotify", {"strong": True})
        self.assertEqual(order, ["pause", "spotify"])
        a.ducker.restore.assert_called_once()

    def test_play_what_already_plays_doesnt_pause_it(self):
        a = make_app("media", {"action": "play", "app": "youtube"},
                     Plan("", lambda: "YouTube is already playing."))
        a.handle("play the video", {"strong": True})
        a._pause_what_plays.assert_not_called()

    def test_opening_a_folder_doesnt_pause(self):
        a = make_app("open_place", {"query": "downloads"}, Plan("Downloads", lambda: None))
        a.handle("open downloads", {"strong": True})
        a._pause_what_plays.assert_not_called()

    def test_a_question_keeps_it_down_until_answered_or_dropped(self):
        a = make_app("video", {"query": "", "vague": True},
                     Plan("", lambda: None, ask="Which video?"))
        a.handle("play a video", {"strong": True})
        a.ducker.restore.assert_not_called()          # still listening for the answer
        a.cancel_follow_up()                          # no answer came
        a.ducker.restore.assert_called_once()
        a._pause_what_plays.assert_not_called()

    def test_nothing_said_after_a_sure_wake_pauses(self):
        a = make_app(strong=True)
        a.wake_ended(said_nothing=True)
        a._pause_what_plays.assert_called_once()
        a.ducker.restore.assert_called_once()

    def test_nothing_said_after_an_unsure_wake_just_comes_back(self):
        a = make_app(strong=False)
        a.wake_ended(said_nothing=True)
        a._pause_what_plays.assert_not_called()
        a.ducker.restore.assert_called_once()

    def test_rejected_words_come_back_without_pausing(self):
        a = make_app(strong=True)
        a.wake_ended(said_nothing=False)
        a._pause_what_plays.assert_not_called()
        a.ducker.restore.assert_called_once()


class ListenerDuckTest(unittest.TestCase):
    def listener(self, app):
        lis = listener.Listener.__new__(listener.Listener)
        lis.cfg = {"wake": {}}
        lis.state = "idle"
        lis._ring = deque(maxlen=30)
        lis._stock_recent = deque(maxlen=6)
        lis.wake = mock.Mock()
        # Strong over the video's sound (2026-12-13: under listener.PLAY_SURE_STOCK_ALONE
        # with no trained model, a wake over media is checked first).
        lis.wake.predict.return_value = {"hey_jarvis": 0.9}
        lis.wake_name = "hey_jarvis"
        lis.threshold = 0.3
        lis.personal = None
        lis._last_wake = 0.0
        lis._mic_hint_at = float("-inf")   # never shown (0.0 is "recent" on a machine up < 120 s)
        lis.overlay = mock.Mock()
        lis.voice = SimpleNamespace(score_wake=lambda a: 0.7,
                                    wake_is_plausible=lambda *a, **k: True)
        lis.echo = SimpleNamespace(judge=lambda: ("voice", 3.0), room_check=lambda: None)
        lis.pc_sound = SimpleNamespace(playing=lambda: True, media_playing=lambda: True,
                                       mic_taken=lambda: None)
        lis._begin = mock.Mock()
        lis._app = app
        return lis

    def test_wake_over_a_video_turns_it_down_and_listens(self):
        app = SimpleNamespace(duck_for_wake=mock.Mock(), pause_from_wake=mock.Mock())
        lis = self.listener(app)
        lis._idle_step(np.zeros(1280, np.float32))
        app.duck_for_wake.assert_called_once_with(True)
        app.pause_from_wake.assert_not_called()
        # His voice in the room over the video: the box at once (design note:
        # "it didn't turn on"); hidden only when the sound check can't tell.
        self.assertFalse(lis._begin.call_args.kwargs.get("quiet"))

    def test_wake_over_a_video_with_an_unknown_voice_listens_without_the_box(self):
        app = SimpleNamespace(duck_for_wake=mock.Mock(), pause_from_wake=mock.Mock())
        lis = self.listener(app)
        lis.echo = SimpleNamespace(judge=lambda: ("unknown", 1.0), room_check=lambda: None)
        lis._idle_step(np.zeros(1280, np.float32))
        app.duck_for_wake.assert_called_once()
        self.assertTrue(lis._begin.call_args.kwargs.get("quiet"))

    def test_pause_mode_still_pauses(self):
        app = SimpleNamespace(duck_for_wake=mock.Mock(), pause_from_wake=mock.Mock())
        lis = self.listener(app)
        lis.cfg = {"wake": {"on_media": "pause"}}
        with mock.patch.object(listener.threading, "Thread") as th:
            lis._idle_step(np.zeros(1280, np.float32))
        app.duck_for_wake.assert_not_called()
        th.assert_called_once()                      # the pause thread
        lis._begin.assert_not_called()

    def test_ending_without_a_command_tells_the_app(self):
        app = SimpleNamespace(wake_ended=mock.Mock())
        listener.Listener._ended(app, said_nothing=True)
        app.wake_ended.assert_called_once_with(True)
        listener.Listener._ended(SimpleNamespace(), said_nothing=True)   # older apps


if __name__ == "__main__":
    unittest.main()
