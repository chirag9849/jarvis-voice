"""jarvis.whenends: "when this ends, close popcorn" (2026-12-25). Scripted session lists and a
fake clock; nothing real is read, shown or switched."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import extras, phoneir, vlc as vlcmod, whenends
from jarvis.media import MediaSessions, Session

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from test_screen_tiers import make_app  # noqa: E402


def vlc(title="Show S01E01", status="Playing", pos=0.0, length=0.0, app="Brave"):
    return Session(app, status, title, "", pos, length)


def netflix(pos, length=1500.0, status="Playing"):
    return Session("Brave", status, "Netflix", "", pos, length)


class FakeWorld(whenends.World):
    def __init__(self):
        self.t = 1000.0
        self.playing: object = []          # a list, an Exception, or a function of the time
        self.is_busy = self.is_gaming = False
        self.box = False
        self.warned = []                   # (time, text)
        self.said = []                     # (text, error)
        self.offs = []                     # (time, scene)
        self.listen = None
        self.why = None
        self.paused_by_jarvis = set()
        self.ours_last = True              # his last command was about the switch off
        self.started = False               # the command that set it also started something
        self.fail = None

    def now(self):
        return self.t

    def sessions(self):
        got = self.playing(self.t) if callable(self.playing) else self.playing
        if isinstance(got, Exception):
            raise got
        return list(got)

    def recently_paused(self):
        return self.paused_by_jarvis

    def ready(self):
        return self.why

    def busy(self):
        return self.is_busy

    def gaming(self):
        return self.is_gaming

    def warn(self, text):
        self.warned.append((self.t, text))
        self.box = True
        return True

    def held(self):
        return self.box

    def unwarn(self):
        self.box = False

    def say(self, text, error=False):
        self.said.append((text, error))

    def off(self, scene):
        if self.fail:
            raise self.fail
        self.offs.append((self.t, scene))
        return f"Told your phone to turn {scene} off."

    def last_was_ours(self):
        return self.ours_last

    def just_started(self):
        return self.started

    def wake(self):
        pass                               # no thread: the test ticks


class Screen:
    """The box: how often it changed, and what it shows."""
    def __init__(self):
        self.boxes, self.text = 0, None

    def message(self, text, **kw):
        self.boxes, self.text = self.boxes + 1, text

    def hide(self):
        self.boxes, self.text = self.boxes + 1, None


class BoxWorld(FakeWorld):
    """The app's real held box (App.held_by, AppHooks.show_until_input), a fake screen."""
    def warn(self, text):
        ok = whenends.World.warn(self, text)
        if ok:
            self.warned.append((self.t, text))
        return ok

    held = whenends.World.held
    unwarn = whenends.World.unwarn


class Case(unittest.TestCase):
    def setUp(self):
        self.w = FakeWorld()
        p = mock.patch.object(whenends, "WORLD", self.w)
        p.start()
        self.addCleanup(p.stop)
        # control mode tests run earlier in the same process leave a start of theirs here
        p = mock.patch.object(whenends, "_talk_start", None)
        p.start()
        self.addCleanup(p.stop)
        whenends.enable({})
        self.addCleanup(whenends.disable)

    def arm(self, sessions, text="when this ends close popcorn"):
        self.w.playing = sessions
        got = whenends.match(text)
        self.assertIsNotNone(got, text)
        return whenends.plan(*got).run()

    def run_for(self, seconds, playing=None):
        """The watching thread's loop on the fake clock."""
        if playing is not None:
            self.w.playing = playing
        end = self.w.t + seconds
        for _ in range(100000):
            delay = whenends.tick()
            if delay is None or self.w.t >= end:
                break
            self.w.t += min(delay, end - self.w.t)
        self.w.t = max(self.w.t, end)


class Words(Case):
    def test_requests(self):
        for text, scene in (
                ("When this ends, close popcorn.", "popcorn"),
                ("turn everything off when this episode finishes", "popcorn"),
                ("Turn off everything after this movie.", "popcorn"),
                ("after this episode switch it all off", "popcorn"),
                ("Jarvis, close cinema when this video is over", "projector"),
                ("can you turn off the speaker once this song finishes please", "speaker"),
                ("close popcorn after this", "popcorn"),
                ("turn everything off when it's over", "popcorn"),
                ("switch the projector off at the end of this movie", "projector"),
                ("Close popcorn. When this ends.", "popcorn"),
                ("yeh khatam ho jaye to sab band kar do", "popcorn")):
            got = whenends.match(text)
            self.assertIsNotNone(got, text)
            self.assertEqual((got[1]["op"], got[1]["scene"]), ("set", scene), text)

    def test_not_ours(self):
        for text in ("close popcorn", "turn everything off", "switch off the projector",
                     "turn off the pc when this ends", "shut down when this ends",
                     "shut everything down when this episode finishes",
                     "close everything when this ends", "when this ends pause it",
                     "tell me when this is done", "when this episode ends we turn everything off",
                     "what happens when this ends", "cancel that", "keep it on",
                     "close popcorn when this season ends",
                     "stop the timer when this ends", "next episode"):
            self.assertIn(whenends.match(text), (None, ("ends_off", {"op": "cant"})), text)

    def test_several_switch_offs_are_one_request(self):
        for text, scene in (
                ("When this ends, turn off the projector and turn off the speaker.", "popcorn"),
                ("When this ends, turn off the projector and the speaker.", "popcorn"),
                ("turn off the speaker and the projector when this ends", "popcorn"),
                ("Turn off the projector when this ends and turn off the speaker", "popcorn"),
                ("when this ends close cinema and turn off the projector", "projector"),
                ("turn both off when this ends", "popcorn")):
            got = whenends.match(text)
            self.assertIsNotNone(got, text)
            self.assertEqual((got[1]["op"], got[1].get("scene")), ("set", scene), text)

    def test_the_rest_is_not_done_now_but_said(self):
        cant = ("ends_off", {"op": "cant"})
        for text, alt in (("When this ends, stop the music and close popcorn.", None),
                          ("Stop the music and close popcorn when this ends.", None),
                          ("pause it when this ends", None),
                          ("shut down when this ends", None),
                          ("When this ends, shift Brave to second monitor and close popcorn.", None),
                          ("When this ends, what time is it and close popcorn.", None),
                          ("shift Brave to second monitor when this ends", None),
                          ("Close popcorn in ten minutes", None),
                          ("Close popcorn.", "Close popcorn in ten minutes"),
                          ("Close popcorn when I fall asleep", None),
                          ("Close popcorn later", None),
                          ("close popcorn when this season ends", None),
                          ("Stop the music and close popcorn.",
                           "Stop the music and close popcorn when this ends.")):
            self.assertEqual(whenends.match(text, alt), cant, text)
        self.assertEqual(whenends.plan(*cant).run(), whenends.CANT)
        self.assertFalse(whenends.armed())
        for text in ("play the episode after this one", "play When It's Over",
                     "type I'll call you when this is over", "what happens when this ends",
                     "tell me when this is done", "play the song after the party is over",
                     "when this episode ends we turn everything off",
                     "Play the next episode and close popcorn when it ends."):
            self.assertIsNone(whenends.match(text), text)

    def test_either_hearing_has_the_clause(self):
        for text, alt in (("Close popcorn.", "close popcorn when this ends"),
                          ("Close popcorn when this ends.", "Close popcorn.")):
            got = whenends.match(text, alt)
            self.assertEqual((got[1]["op"], got[1]["scene"]), ("set", "popcorn"))
        self.assertEqual(whenends.match("Close popcorn.", "close cinema when this ends"),
                         ("ends_off", {"op": "cant"}))

    def test_one_hearing_says_dont(self):
        said, dont = "close popcorn when this ends", "don't close popcorn when this ends"
        phoneir.enable({})
        self.addCleanup(phoneir.disable)
        with mock.patch.object(extras, "_on", True):
            for pair in ((said, dont), (dont, said)):
                self.assertIsNone(extras.match(*pair), pair)

    def test_second_hearing(self):
        said = "when this ends close popcorn"
        self.assertIsNotNone(whenends.match(said, "when this end close popcorn"))
        self.assertIsNotNone(whenends.match(said, "close popcorn"))     # delayed is the safer
        self.assertIsNone(whenends.match(said, "how was the pretty account"))
        self.assertIsNone(whenends.match(said, "when this ends close cinema"))

    def test_routed_before_the_scene_that_would_switch_off_at_once(self):
        phoneir.enable({})
        self.addCleanup(phoneir.disable)
        with mock.patch.object(extras, "_on", True):
            self.assertEqual(extras.match("Close popcorn. When this ends.",
                                          "Close popcorn.")[0], "ends_off")
            self.assertEqual(extras.match("close popcorn")[0], "phone_scene")
            self.assertEqual(extras.match("turn everything off when this episode finishes")[0],
                             "ends_off")

    def test_through_the_app_no_model(self):
        a, _ = make_app()
        a.extras_on = True
        a._run_plan = mock.Mock(return_value="ok")
        a._pace = mock.Mock(return_value=(0, 0))
        a._note_start = a._ran = mock.Mock()
        a._resume_after = mock.Mock(return_value=False)
        a.control = None
        a.cfg["control_mode"] = {}
        entry = {}
        with mock.patch.object(extras, "_on", True):
            a._decide_and_act("turn everything off when this episode finishes", 0, None, entry)
        self.assertEqual(entry.get("tool"), "ends_off", entry)
        a.brain.decide.assert_not_called()


class Arming(Case):
    def test_confirms_what_will_happen(self):
        out = self.arm([netflix(100)], "turn everything off when this episode finishes")
        self.assertEqual(out, 'When this episode ends: projector and speaker off. Say '
                              '"cancel that" to drop it.')
        self.assertTrue(whenends.armed())

    def test_not_set_when_it_cannot_tell(self):
        for playing, words in (
                ([], "can't see anything playing"),
                (RuntimeError("no helper"), "can't read"),
                ([vlc("A"), vlc("B", app="Spotify.exe"), vlc("C", app="vlc.exe")], "Two things"),
                ([netflix(0, length=0)], "doesn't tell Windows when an episode ends")):
            self.assertIn(words, self.arm(playing))
            self.assertFalse(whenends.armed())

    def test_not_set_without_sinric(self):
        self.w.why = phoneir.NOT_SET
        self.assertEqual(self.arm([netflix(5)]), phoneir.NOT_SET)
        self.assertFalse(whenends.armed())

    def test_which_session(self):
        music = Session("Spotify.exe", "Playing", "Song", "Artist")
        self.arm([music, vlc("Film")], "close popcorn when this movie ends")
        self.assertEqual(whenends._watch.app, "Brave")
        self.arm([music, vlc("Film")], "close popcorn when this song ends")
        self.assertEqual(whenends._watch.app, "Spotify.exe")
        self.arm([music, vlc("Old", "Paused")])        # "this" is what plays
        self.assertEqual(whenends._watch.app, "Spotify.exe")
        self.w.paused_by_jarvis = {("Brave", "Film")}
        self.arm([vlc("Old", "Paused", app="vlc.exe"), vlc("Film", "Paused")])
        self.assertEqual(whenends._watch.title, "Film")

    def test_two_requests_one_switch_off(self):
        self.arm([vlc("A")])
        out = self.arm([vlc("A")], "when this ends close cinema")
        self.assertTrue(out.startswith("Replaced the earlier one. "), out)
        self.run_for(300, [])
        self.assertEqual([s for _, s in self.w.offs], ["projector"])

    def test_cancel_and_status_and_restart(self):
        self.arm([vlc("A")])
        status = whenends.plan(*whenends.match("is the switch off set")).run()
        self.assertTrue(status.startswith("Yes: projector and speaker off"), status)
        self.assertEqual(whenends.plan(*whenends.match("cancel that")).run(),
                         "Dropped. I won't switch anything off.")
        self.run_for(300, [])
        self.assertEqual(self.w.offs, [])
        self.assertIsNone(whenends.match("cancel that"))
        self.arm([vlc("A")])
        whenends.enable({})                      # a restart of Jarvis
        self.assertIn("forgotten", whenends.plan(*whenends.match("is the switch off set")).run())

    def test_cancel_that_about_something_else(self):
        self.arm([vlc("A")])
        self.w.ours_last = False                 # he just set a timer
        for text in ("cancel that", "never mind that", "keep it on", "leave it on",
                     "don't turn it off"):
            self.assertIsNone(whenends.match(text), text)
        for text in ("cancel the switch off", "keep everything on"):
            self.assertEqual(whenends.match(text), ("ends_off", {"op": "cancel"}), text)
        whenends._watch.phase = "due"            # it ended: the warning is up or coming
        self.assertEqual(whenends.match("cancel that"), ("ends_off", {"op": "cancel"}))

    def test_whose_command_was_last(self):
        w = whenends.World()
        steps = {"steps": [{"tool": "next_episode", "args": {}},
                           {"tool": "ends_off", "args": {"op": "set"}}]}
        for last, ours, started in ((None, False, False), ({"tool": "timer"}, False, False),
                                    ({"tool": "ends_off"}, True, False),
                                    ({"tool": "steps", "args": steps}, True, True)):
            from jarvis.app import Jarvis
            app = SimpleNamespace(_last_cmd=last, STARTS_MEDIA=Jarvis.STARTS_MEDIA)
            with mock.patch.object(whenends, "_hooks", SimpleNamespace(app=app)):
                self.assertEqual((w.last_was_ours(), w.just_started()), (ours, started), last)

    def test_no_by_name_while_it_waits(self):
        no = ("ends_off", {"op": "cancel"})
        for text in ("don't close popcorn when this ends", "don't close popcorn", "keep popcorn on",
                     "don't switch off the projector when this ends", "leave the projector on"):
            self.arm([vlc("A")])
            self.w.ours_last = False
            self.assertEqual(whenends.match(text), no, text)
            with mock.patch.object(extras, "_on", True):       # either hearing
                for pair in ((text, "close popcorn when this ends"), ("close popcorn", text)):
                    self.assertEqual(extras.match(*pair), no, pair)
            whenends._cancel()
            self.assertNotEqual(whenends.match(text), no, text)
        self.arm([vlc("A")], "when this ends close cinema")
        self.assertIsNone(whenends.match("keep the speakers on"))      # only the projector waits

    def test_undo_right_after_setting_it(self):
        self.arm([vlc("A")])
        self.assertEqual(whenends.match("undo that"), ("ends_off", {"op": "cancel"}))
        self.w.ours_last = False
        self.assertIsNone(whenends.match("undo that"))

    def test_named_cancel_words(self):
        for text in ("never mind the switch off", "cancel the switch off",
                     "don't turn everything off when this ends"):
            self.assertEqual(whenends.match(text), ("ends_off", {"op": "cancel"}), text)


class Ending(Case):
    def test_title_change_warns_twenty_seconds_then_off(self):
        self.arm([vlc("E1")])
        self.run_for(60)
        self.assertEqual(self.w.warned, [])
        self.run_for(60, [vlc("E2")])
        self.assertEqual([t for _, t in self.w.warned], [whenends.WARNING])
        (at, scene), = self.w.offs
        self.assertEqual(scene, "popcorn")
        self.assertGreaterEqual(at - self.w.warned[0][0], 20)
        self.assertLess(at - self.w.warned[0][0], 23)
        self.assertFalse(whenends.armed())
        self.run_for(600, [vlc("E3")])            # one shot
        self.assertEqual(len(self.w.offs), 1)

    def test_a_short_other_title_is_not_an_end(self):
        self.arm([vlc("E1")])
        self.run_for(5, [vlc("An advert")])
        self.run_for(60, [vlc("E1")])
        self.assertEqual(self.w.warned, [])

    def test_an_advert_that_ends_during_the_warning(self):
        self.arm([vlc("E1")])
        self.run_for(20, [vlc("A long advert")])
        self.assertEqual(len(self.w.warned), 1)
        self.run_for(60, [vlc("E1")])
        self.assertEqual(self.w.offs, [])
        self.assertTrue(whenends.armed())

    def test_closed_player_but_not_a_reload(self):
        self.arm([vlc("E1")])
        self.run_for(5, [])
        self.run_for(30, [vlc("E1")])
        self.assertEqual(self.w.warned, [])
        self.run_for(60, [])
        self.assertEqual(len(self.w.offs), 1)

    def test_a_snack_pause_never_counts(self):
        self.arm([vlc("E1", pos=300, length=1500)])
        self.run_for(3600, [vlc("E1", "Paused", 320, 1500)])
        self.assertEqual(self.w.warned, [])
        self.assertTrue(whenends.armed())
        self.run_for(30, [vlc("E1", "Playing", 325, 1500)])
        self.assertEqual(self.w.warned, [])

    def test_paused_then_another_tab_is_not_an_end(self):
        # with a timeline, even a pause of a few seconds: the position says mid-way
        self.arm([netflix(600)])
        self.run_for(10)
        self.run_for(20, [netflix(610, status="Paused")])
        self.run_for(300, [vlc("a clip on the phone", pos=1, length=60)])
        self.assertEqual(self.w.warned, [])

    def test_up_next_gap_without_a_timeline(self):
        self.arm([vlc("E1")])
        self.run_for(10, [vlc("E1", "Paused")])   # the player's "up next" countdown
        self.run_for(60, [vlc("E2")])
        self.assertEqual(len(self.w.offs), 1)

    def test_long_pause_without_a_timeline_then_another_title(self):
        self.arm([vlc("E1")])
        self.run_for(120, [vlc("E1", "Paused")])
        self.run_for(300, [vlc("something else")])
        self.assertEqual(self.w.warned, [])

    def test_netflix_goes_on_to_the_next_episode(self):
        start = self.w.t
        self.arm([netflix(1300)])
        self.run_for(30, lambda t: [netflix(1300 + (t - start))])
        self.assertEqual(self.w.warned, [])
        later = self.w.t
        self.run_for(40, lambda t: [netflix(t - later + 1, length=1420)])
        self.assertEqual(len(self.w.warned), 1)
        self.assertEqual([s for _, s in self.w.offs], ["popcorn"])

    def test_next_episode_resumed_half_way(self):
        self.arm([netflix(1450)])
        self.run_for(35)
        self.run_for(40, [netflix(600, length=1420)])
        self.assertEqual(len(self.w.offs), 1)

    def test_set_in_the_credits_with_the_next_one_asked_for(self):
        # "Play the next episode and close popcorn when it ends"
        self.arm([netflix(1450)], "close popcorn when it ends")
        start = self.w.t
        self.run_for(5)
        self.run_for(1300, lambda t: [netflix(t - start, length=1420)])
        self.assertEqual(self.w.warned, [])       # the new one is what he meant
        self.assertTrue(whenends.armed())
        later = self.w.t
        self.run_for(200, lambda t: [netflix(1300 + t - later, length=1420)] if t - later < 115
                     else [netflix(t - later - 114, length=1400)])
        self.assertEqual(len(self.w.offs), 1)

    def test_the_next_one_however_it_was_started(self):
        # Netflix's is an app_control, another site's a task on the screen: neither counted as
        # starting something, so the new title was "the end" (2026-12-25).
        for tool, args in (("app_control", {"app": "netflix", "action": "next_episode"}),
                           ("screen_task", {"goal": "next episode"}), ("media", {"action": "next"})):
            with self.subTest(tool):
                self.w.offs.clear()
                self.arm([vlc("E1", "Playing", 600, 1500)], "close popcorn when it ends")
                self.command("steps", steps=[{"tool": tool, "args": args},
                                             {"tool": "ends_off", "args": {"op": "set"}}])
                self.run_for(8)
                self.run_for(1200, [vlc("E2", "Playing", 5, 1500)])
                self.assertEqual(self.w.offs, [])
                self.run_for(60, [vlc("E3", "Playing", 5, 1500)])
                self.assertEqual(len(self.w.offs), 1)

    def test_the_same_on_a_player_with_titles(self):
        self.w.started = True
        self.arm([vlc("E1")], "close popcorn when it ends")
        self.run_for(300, [vlc("E2")])
        self.assertEqual(self.w.warned, [])
        self.run_for(60, [vlc("E3")])
        self.assertEqual(len(self.w.offs), 1)

    def test_rewinding_or_seeking_is_not_the_next_episode(self):
        self.arm([netflix(1400)])
        self.run_for(10)
        self.run_for(30, [netflix(1100)])         # back five minutes
        self.run_for(30, [netflix(200)])          # not near the end any more
        self.run_for(30, [netflix(10)])
        self.assertEqual(self.w.warned, [])

    def test_stopped_at_the_end_needs_a_quiet_minute(self):
        self.arm([vlc("E1", pos=1490, length=1500)])
        ended = vlc("E1", "Paused", 1500, 1500)
        self.run_for(50, [ended])
        self.assertEqual(self.w.warned, [])
        self.run_for(200, [ended, Session("Spotify.exe", "Playing", "Song", "A")])
        self.assertEqual(self.w.warned, [])      # something is playing
        self.run_for(100, [ended])
        self.assertEqual(len(self.w.offs), 1)

    def test_stopped_without_a_timeline(self):
        self.arm([vlc("E1")])
        self.run_for(100, [vlc("E1", "Stopped")])
        self.assertEqual(len(self.w.offs), 1)

    def test_replay_during_the_warning(self):
        self.arm([vlc("E1")])
        self.run_for(70, [vlc("E1", "Stopped")])
        self.assertEqual(len(self.w.warned), 1)
        self.run_for(60, [vlc("E1")])
        self.assertEqual(self.w.offs, [])
        self.assertTrue(whenends.armed())

    def command(self, tool, **args):
        """His command ran just now: what the app remembers of it."""
        from jarvis.app import Jarvis
        app = SimpleNamespace(_last_cmd={"tool": tool, "args": args, "at": self.w.t},
                              STARTS_MEDIA=Jarvis.STARTS_MEDIA, held_by=lambda: whenends.OURS)
        self.w.just_started = lambda: whenends.World.just_started(self.w)
        p = mock.patch.object(whenends, "_hooks", SimpleNamespace(app=app))
        p.start()
        self.addCleanup(p.stop)

    def test_the_next_episode_asked_for_during_the_warning(self):
        for tool, args in (("app_control", {"app": "netflix", "action": "next_episode"}),
                           ("next_episode", {}), ("media", {"action": "next"}),
                           ("screen_task", {"goal": "next episode"})):
            for before in ([vlc("E1", "Paused", 1498, 1500)], []):       # ended, or closed
                with self.subTest(tool, before=len(before)):
                    self.w.warned.clear()
                    self.w.offs.clear()
                    self.arm([vlc("E1", "Playing", 1400, 1500)])
                    self.command("ends_off", op="set")
                    self.run_for(10)
                    self.run_for(70 if before else 20, before)
                    self.assertEqual(len(self.w.warned), 1)
                    self.command(tool, **args)
                    self.run_for(15)                                     # it loads
                    self.run_for(1200, [vlc("E2", "Playing", 5, 1500)])
                    self.assertEqual((len(self.w.warned), self.w.offs), (1, []))
                    self.assertTrue(whenends.armed())
                    self.run_for(120, [])                                # its own end counts
                    self.assertEqual((len(self.w.warned), len(self.w.offs)), (2, 1))

    def watch(self, pos=1400):
        self.w.warned.clear()
        self.w.offs.clear()
        self.w.said.clear()
        self.arm([vlc("E1", "Playing", pos, 1500)])
        self.command("ends_off", op="set")
        self.run_for(40)

    def test_something_he_started_before_the_end_is_waited_for(self):
        """ "Next episode" in the credits, or another film midway: it warned and switched off 20
        to 30 s into what he had asked for (review, 2026-12-25)."""
        for tool, args, title, pos in (
                ("app_control", {"app": "netflix", "action": "next_episode"}, "E2", 1400),
                ("video", {"query": "Dune"}, "Dune", 700)):
            for volume in (False, True):          # another command right after it
                with self.subTest(title, volume=volume):
                    self.watch(pos)
                    self.command(tool, **args)
                    self.run_for(6)
                    if volume:
                        self.command("volume", level=20)
                    self.run_for(1000, [vlc(title, "Playing", 5, 9000)])
                    self.assertEqual((self.w.warned, self.w.offs), ([], []))
                    self.run_for(100, [])         # its own end counts
                    self.assertEqual(len(self.w.offs), 1)

    def test_the_next_one_in_the_credits_on_netflix(self):
        self.arm([netflix(1440)])
        self.command("ends_off", op="set")
        self.run_for(40)
        self.command("app_control", app="netflix", action="next_episode")
        t0 = self.w.t
        self.run_for(1000, lambda t: [netflix(t - t0, length=1420)])
        self.assertEqual((self.w.warned, self.w.offs), ([], []))
        self.assertTrue(whenends.armed())

    def test_the_next_one_after_autoplay_began_during_the_warning(self):
        self.watch()
        self.run_for(20, [vlc("E2", "Playing", 5, 1500)])
        self.assertEqual(len(self.w.warned), 1)
        self.command("video", query="Dune")
        self.run_for(12)                          # E2 goes on while it is found
        self.run_for(1000, [vlc("Dune", "Playing", 5, 9000)])
        self.assertEqual((len(self.w.warned), self.w.offs), (1, []))
        self.assertTrue(whenends.armed())

    def test_a_plain_resume_is_not_a_start(self):
        """Paused, then "play" under a minute before the end: "You started something else" (review)."""
        for tool, args in (("media", {"action": "play"}), ("media", {"action": "play_pause"}),
                           ("app_control", {"app": "netflix", "action": "play"}),
                           ("steps", {"steps": [{"tool": "volume", "args": {"level": 20}},
                                                {"tool": "media", "args": {"action": "play"}}]}), (None, {"do": "play"})):
            with self.subTest(tool, args=args):
                self.watch(1400)
                self.run_for(20, [vlc("E1", "Paused", 1470, 1500)])
                if tool:
                    self.command(tool, **args)
                else:
                    with mock.patch.object(whenends, "_talk_start", None):
                        whenends.he_ran("media", args)
                        self.run_for(6)
                self.run_for(28, [vlc("E1", "Playing", 1475, 1500)])
                self.run_for(100, [vlc("E1", "Stopped", 1500, 1500)])
                self.assertEqual((len(self.w.warned), len(self.w.offs)), (1, 1))

    def test_play_that_went_to_another_app_still_counts(self):
        dune = Session("vlc.exe", "Playing", "Dune", "")
        self.watch(700)
        self.run_for(20, [vlc("E1", "Paused", 740, 1500)])
        self.command("app_control", app="vlc", action="play")
        self.run_for(300, [vlc("E1", "Paused", 740, 1500), dune])
        self.run_for(60, [dune])
        self.assertEqual((self.w.offs, self.w.said), ([], [(whenends.STARTED, True)]))

    def test_set_just_after_he_asked_for_the_next_one(self):
        """The old title is still up as he says it: the new one is what he means (review)."""
        for talk in (True, False):
            with self.subTest(talk=talk), mock.patch.object(whenends, "_talk_start", None):
                self.w.warned.clear()
                self.w.offs.clear()
                if talk:
                    whenends.he_ran("next_episode", {})
                else:
                    self.command("next_episode")
                self.w.t += 2
                self.arm([vlc("E1", "Playing", 1000, 1500)])
                self.command("ends_off", op="set")
                self.run_for(4)
                self.run_for(600, [vlc("E2", "Playing", 5, 1500)])
                self.assertEqual((self.w.warned, self.w.offs), ([], []))
                self.run_for(60, [])
                self.assertEqual(len(self.w.offs), 1)

    def test_plain_words_after_his_start_are_about_that(self):
        self.watch(1490)
        self.run_for(20, [])
        self.assertEqual(whenends.match("stop"), ("ends_off", {"op": "cancel"}))
        self.command("next_episode")
        self.run_for(5, [vlc("E2")])
        self.assertIsNone(whenends.match("stop"))       # the warning is gone: the video's word

    def test_what_he_started_is_in_another_app(self):
        for app in ("vlc.exe", "Spotify.exe"):
            dune = Session(app, "Playing", "Dune", "")
            for end in ([], [vlc("E1", "Paused", 1499, 1500)]):
                with self.subTest(app, end=len(end)):
                    self.watch(1490)
                    self.run_for(70 if end else 20, end)
                    self.assertEqual(len(self.w.warned), 1)
                    self.command("video", query="Dune")
                    self.run_for(60, end + [dune])
                    self.assertEqual(self.w.said, [(whenends.STARTED, True)])
                    self.assertFalse(whenends.armed())
                    self.run_for(2000)
                    self.assertEqual(self.w.offs, [])

    def test_another_app_midway_then_the_old_one_is_closed(self):
        dune = Session("vlc.exe", "Playing", "Dune", "")
        self.watch(700)
        self.command("video", query="Dune")
        self.run_for(900, [vlc("E1", "Paused", 740, 1500), dune])
        self.assertTrue(whenends.armed())         # nothing ended yet
        self.run_for(60, [dune])
        self.assertEqual((self.w.warned, self.w.offs), ([], []))
        self.assertEqual(self.w.said, [(whenends.STARTED, True)])

    def test_music_midway_and_he_watches_on(self):
        self.watch(700)
        self.command("spotify_play", query="lofi")
        self.run_for(300)
        self.run_for(60, [Session("Spotify.exe", "Playing", "Song", "")])
        self.assertEqual(len(self.w.offs), 1)     # E1 went on after it: its end counts

    def test_a_slow_start_never_switches_off(self):
        self.watch(1490)
        self.run_for(20, [])
        self.command("netflix_open", title="Dune")
        t0 = self.w.t
        self.run_for(1000, lambda t: [] if t - t0 < 35 else [vlc("Dune", "Playing", 5, 9000)])
        self.assertEqual(self.w.offs, [])
        self.assertEqual(len(self.w.warned), 1)
        self.assertTrue(whenends.armed() or self.w.said == [(whenends.STARTED, True)])

    def test_an_advert_after_his_start_is_not_what_he_started(self):
        self.watch(700)
        self.command("spotify_play", query="lofi")
        self.run_for(20, [vlc("A long advert")])
        self.run_for(300, [vlc("E1", "Playing", 760, 1500)])
        self.assertEqual((self.w.warned, self.w.offs), ([], []))
        self.assertTrue(whenends.armed())

    def test_the_players_own_next_one_still_switches_off(self):
        self.watch()
        self.run_for(60, [vlc("E2", "Playing", 5, 1500)])
        self.assertEqual(len(self.w.offs), 1)

    def test_another_command_during_the_warning_changes_nothing(self):
        for tool, args in (("volume", {"level": 20}), ("media", {"action": "pause"})):
            self.w.offs.clear()
            self.arm([vlc("E1")])
            self.run_for(20, [])
            self.command(tool, **args)
            self.run_for(40)
            self.assertEqual(len(self.w.offs), 1, tool)

    def test_played_again_from_the_start_during_the_warning(self):
        self.arm([vlc("E1", "Playing", 1400, 1500)])
        self.run_for(10)
        self.run_for(70, [vlc("E1", "Paused", 1498, 1500)])
        self.assertEqual(len(self.w.warned), 1)
        self.run_for(300, [vlc("E1", "Playing", 20, 1500)])
        self.assertEqual((len(self.w.warned), self.w.offs), (1, []))
        self.assertTrue(whenends.armed())

    def test_a_live_match_paused_at_its_edge(self):
        self.arm([vlc("Match", pos=3000, length=3000)], "when this match ends close popcorn")
        self.run_for(5, [vlc("Match", pos=3005, length=3005)])
        self.run_for(600, [vlc("Match", "Paused", 3005, 3005)])
        self.assertEqual(self.w.warned, [])

    def test_unreadable_sessions_never_act(self):
        self.arm([vlc("E1")])
        self.run_for(600, RuntimeError("media helper didn't answer"))
        self.assertEqual(self.w.warned, [])
        self.assertTrue(whenends.armed())
        self.run_for(20, [])                      # gone, seen twice over gone_s
        self.assertEqual(len(self.w.warned), 1)
        self.run_for(30, RuntimeError("media helper didn't answer"))
        self.assertEqual(self.w.offs, [])
        self.assertIn((whenends.UNREADABLE, True), self.w.said)

    def test_the_pc_slept(self):
        self.arm([vlc("E1")])
        self.run_for(5, [])
        self.w.t += 3600
        whenends.tick()
        self.assertEqual(self.w.warned, [])       # the wait for "gone" starts again

    def test_forgotten_after_some_hours(self):
        self.arm([vlc("E1")])
        self.w.t += 7 * 3600
        self.assertIsNone(whenends.tick())
        self.assertFalse(whenends.armed())
        self.assertEqual(self.w.said, [(whenends.FORGOT, True)])       # never silently


class VlcWorld(FakeWorld):
    """The real list of what plays; a fake Windows, VLC and saved file under it."""
    sessions = whenends.World.sessions


class Vlc(Case):
    """VLC has no media session: its window's title and its own saved list (2026-12-25)."""
    A, B = "Show S01E01.mkv", "Show S01E02.mkv"

    def setUp(self):
        super().setUp()
        self.w = VlcWorld()
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.ini = Path(d.name) / "vlc-qt-interface.ini"
        self.browser = []                          # Windows' own list
        self.windows = [(1, 70, self.A + " - VLC media player")]
        self.pids = [70]                           # the running vlc.exe
        self.sound = True
        procs = lambda attrs: [SimpleNamespace(pid=p, info={"name": "vlc.exe"})  # noqa: E731
                               for p in self.pids]
        for p in (mock.patch.object(whenends, "WORLD", self.w),
                  mock.patch("jarvis.media.shared",
                             return_value=SimpleNamespace(sessions=lambda: list(self.browser))),
                  mock.patch.object(vlcmod, "INI", self.ini),
                  mock.patch.dict(sys.modules, {
                      "jarvis.winfocus": SimpleNamespace(top_windows=lambda: self.windows),
                      "jarvis.control": SimpleNamespace(
                          player_playing=lambda *a: self.sound)}),
                  mock.patch("psutil.process_iter", procs)):
            p.start()
            self.addCleanup(p.stop)

    def saved(self, *items):
        """VLC's list, newest first: (file, where it was left; 0 = at its end)."""
        self.ini.write_text("[RecentsMRL]\nlist=" + ", ".join(
            "file:///C:/v/" + n.replace(" ", "%20") for n, _ in items) + "\ntimes=" +
            ", ".join(str(t) for _, t in items) + "\n", encoding="utf-8")

    def show(self, title=None):
        """What VLC's window says; None: nothing loaded."""
        self.windows = [(1, 70, f"{title} - VLC media player" if title else "VLC media player")]

    def set(self, text="when this ends close popcorn"):
        return whenends.plan(*whenends.match(text)).run()

    def assert_kept_unsure(self):
        self.assertEqual((self.w.warned, self.w.offs), ([], []))
        self.assertEqual(self.w.said, [(whenends.UNSURE, True)])
        self.assertFalse(whenends.armed())

    def test_vlc_plays_and_a_browser_video_is_paused(self):
        self.browser = [vlc("Old clip", "Paused")]
        self.assertEqual(self.set(), "When VLC stops, closes or starts another file: projector "
                                     "and speaker off. Say \"cancel that\" to drop it.")
        self.assertEqual((whenends._watch.app, whenends._watch.title), ("vlc.exe", self.A))
        self.run_for(300, None)
        self.browser = []                          # the browser video isn't what he meant
        self.run_for(300)
        self.assertEqual(self.w.warned, [])

    def test_which_one_is_unsure_without_sound(self):
        self.sound = False                         # paused, muted, or a silent scene
        self.browser = [vlc("Old clip", "Paused")]
        for paused in (set(), {("Brave", "Old clip")}):
            self.w.paused_by_jarvis = paused
            self.assertIn("Two things", self.set())
        self.browser = [vlc("Clip")]               # only this one is known to play
        self.set()
        self.assertEqual(whenends._watch.app, "Brave")
        self.browser = []
        self.set()
        self.assertEqual(whenends._watch.app, "vlc.exe")

    def test_nothing_loaded_or_no_window_is_not_set(self):
        self.show(None)
        self.assertIn("can't see anything playing", self.set())
        self.windows = []                          # in the tray or on another desktop
        self.assertIn("doesn't tell Windows when", self.set())
        self.assertFalse(whenends.armed())

    def test_the_file_ends(self):
        self.set()
        self.run_for(1200)
        self.show(None)                            # also what "play and stop" does
        self.sound = False
        self.run_for(50)
        self.assertEqual(self.w.warned, [])
        self.run_for(60)
        self.assertEqual((len(self.w.warned), len(self.w.offs)), (1, 1))

    def test_a_pause_never_counts(self):
        self.set()
        self.sound = False                         # the title stays, full screen or minimised
        self.run_for(3 * 3600)
        self.assertEqual((self.w.warned, self.w.said), ([], []))
        self.assertTrue(whenends.armed())

    def test_a_second_empty_vlc_is_not_the_end(self):
        self.set()
        self.sound = False
        self.pids.append(71)
        self.windows.append((2, 71, "VLC media player"))
        self.run_for(600)
        self.assertEqual(self.w.warned, [])

    def test_closed_or_play_and_exit(self):
        self.set()
        self.windows, self.pids = [], []
        self.run_for(60)
        self.assertEqual(len(self.w.offs), 1)

    def test_the_next_file_in_the_playlist(self):
        self.saved((self.A, -1), ("Older.mkv", 0))
        self.set()
        self.run_for(1200)
        self.show(self.B)
        self.saved((self.B, -1), (self.A, 0), ("Older.mkv", 0))
        self.run_for(60)
        self.assertEqual((len(self.w.warned), len(self.w.offs)), (1, 1))

    def test_another_title_that_proves_nothing(self):
        for name, title, items in (
                ("left half way", self.B, ((self.B, -1), (self.A, 600))),
                ("the stream's or tag's title", "A tag", ((self.A, 0), ("Older.mkv", 0))),
                ("not in its list", self.B, ((self.B, -1), ("Older.mkv", 0))),
                ("no list kept", self.B, ())):
            with self.subTest(name):
                self.w.said.clear()
                self.show(self.A)
                self.set()
                self.run_for(60)
                self.show(title)
                self.saved(*items)
                self.run_for(120)
                self.assert_kept_unsure()

    def test_out_of_sight_is_said_not_acted_on(self):
        self.set()
        self.windows = []
        self.run_for(30)
        self.show(self.A)                          # back: still waiting
        self.run_for(30)
        self.assertEqual((self.w.said, whenends.armed()), ([], True))
        self.windows = []
        self.run_for(120)
        self.assert_kept_unsure()

    def test_played_again_during_the_warning(self):
        self.set()
        self.show(None)
        self.run_for(75)
        self.assertEqual(len(self.w.warned), 1)
        self.show(self.A)
        self.sound = False                         # a silent opening
        self.run_for(60)
        self.assertEqual(self.w.offs, [])
        self.assertTrue(whenends.armed())

    def test_the_next_episode_he_asked_for_in_the_same_breath(self):
        self.w.started = True
        self.set("close popcorn when it ends")
        self.show(self.B)
        self.run_for(1200)
        self.assertEqual((self.w.warned, self.w.said), ([], []))
        self.show(None)
        self.run_for(120)
        self.assertEqual(len(self.w.offs), 1)

    def test_a_browser_video_ended_but_vlc_plays_on(self):
        self.show(None)
        self.browser = [vlc("Clip")]
        self.set()
        self.browser = [vlc("Clip", "Stopped")]
        self.show(self.A)
        self.run_for(300)
        self.assertEqual(self.w.warned, [])
        self.sound = False                         # a paused VLC doesn't hold it up
        self.run_for(120)
        self.assertEqual(len(self.w.offs), 1)

    def test_nothing_is_read_while_nothing_waits(self):
        with mock.patch.object(vlcmod, "sessions") as read:
            self.assertIsNone(whenends.tick())
        read.assert_not_called()


class Warning_(Case):
    def warn(self):
        self.arm([vlc("E1")])
        for _ in range(100):
            if self.w.warned:
                break
            self.w.playing = []
            self.w.t += whenends.tick() or 0
        whenends.tick()
        self.assertEqual(whenends._watch.phase, "counting")

    def assert_kept(self):
        self.run_for(120)
        self.assertEqual(self.w.offs, [])
        self.assertFalse(whenends.armed())
        self.assertIn((whenends.KEPT, False), self.w.said)

    def test_terminate_keeps_it_on(self):
        self.warn()
        self.assertTrue(whenends.keep_on())       # what the listener's stop ears call
        self.assert_kept()

    def test_click_or_key_keeps_it_on(self):
        self.warn()
        self.w.box = False                        # app._input_stop took the held box
        self.assert_kept()

    def test_hey_jarvis_terminate_keeps_it_on(self):
        self.warn()
        a, _ = make_app()
        a._stopped("terminate", {})
        self.assert_kept()

    def test_cancel_that_during_the_warning(self):
        self.warn()
        self.assertIsNotNone(whenends.match("don't switch off", "switch off"))
        whenends.plan(*whenends.match("cancel that")).run()
        self.run_for(120)
        self.assertEqual(self.w.offs, [])
        self.assertFalse(self.w.box)

    def test_every_plain_no_to_the_warning(self):
        for text in ("don't", "no don't", "no", "cancel", "cancel it", "never mind", "wait", "not yet",
                     "stop it", "undo that", "don't close popcorn", "don't turn off the projector",
                     "keep popcorn on", "keep the projector on", "no, keep it on",
                     "actually don't close popcorn"):
            with self.subTest(text):
                self.w.warned.clear()
                self.warn()
                whenends._watch.phase = "due"      # the listening box covers the warning
                self.w.ours_last = False
                self.assertEqual(whenends.match(text), ("ends_off", {"op": "cancel"}))
                self.assertEqual(whenends.match("pause", text), ("ends_off", {"op": "cancel"}))
                whenends.disable()
                whenends.enable({})

    def test_plain_words_only_while_the_warning_is_up(self):
        self.arm([vlc("E1")])
        self.w.ours_last = False
        for phase in ("watching", "due"):          # due: it ended, no warning shown yet
            whenends._watch.phase = phase
            for text in ("no", "don't", "cancel", "never mind", "wait", "stop it", "undo that"):
                self.assertIsNone(whenends.match(text), (phase, text))

    def test_terminate_long_before_the_end_leaves_it_waiting(self):
        self.arm([vlc("E1")])
        self.assertFalse(whenends.keep_on())
        self.assertTrue(whenends.armed())

    def test_waits_while_he_is_talking_to_jarvis(self):
        self.warn()
        self.w.is_busy = True
        self.run_for(60)
        self.assertEqual(self.w.offs, [])
        self.w.is_busy = False
        self.run_for(2)
        self.assertEqual(len(self.w.offs), 1)

    def test_waits_for_a_game_to_end(self):
        self.arm([vlc("E1")])
        self.w.is_gaming = True
        self.run_for(120, [])
        self.assertEqual(self.w.warned, [])
        self.w.is_gaming = False
        self.run_for(40)
        self.assertEqual(len(self.w.offs), 1)

    def test_a_failed_off_is_said(self):
        self.w.fail = RuntimeError("Home IR isn't connected.")
        self.arm([vlc("E1")])
        self.run_for(100, [])
        self.assertIn(("Home IR isn't connected.", True), self.w.said)


class TheBox(Case):
    """Whose held box is on screen (2026-12-25): the app's own code, a fake screen."""
    def setUp(self):
        super().setUp()
        from jarvis.apphooks import AppHooks
        self.app, _ = make_app()
        self.app.overlay, self.app._held_box = Screen(), False
        self.app._busy = threading.Lock()
        self.app.listener = SimpleNamespace(idle_stop=None, state="idle")
        self.app._forward_away = mock.Mock()
        self.hooks = AppHooks(self.app)
        whenends.enable({}, self.hooks)
        self.w = BoxWorld()
        p = mock.patch.object(whenends, "WORLD", self.w)
        p.start()
        self.addCleanup(p.stop)
        self.arm([vlc("E1")])

    def alert(self):
        self.hooks.show_until_input("Timer done", status="Timer", color="orange")

    def test_warns_then_switches_off(self):
        self.run_for(60, [])
        self.assertEqual((len(self.w.warned), len(self.w.offs)), (1, 1))
        self.assertIsNone(self.app.overlay.text)

    def test_waits_while_a_timers_alert_is_up(self):
        self.alert()
        self.run_for(60, [])                      # up to a minute for him to take it away
        self.assertEqual((self.app.overlay.text, self.w.warned, self.w.offs),
                         ("Timer done", [], []))
        self.app._held_box = False                # his key press took it
        self.app.overlay.hide()
        self.run_for(40)
        self.assertEqual((len(self.w.warned), len(self.w.offs)), (1, 1))

    def test_an_alert_over_the_warning_stays(self):
        self.run_for(20, [])
        self.assertEqual(self.app.overlay.text, whenends.WARNING)
        self.alert()
        self.run_for(50)
        self.assertEqual((self.app.overlay.text, self.w.offs), ("Timer done", []))
        self.assertTrue(self.app._held_box)
        whenends.plan("ends_off", {"op": "cancel"}).run()
        self.assertEqual(self.app.overlay.text, "Timer done")

    def test_an_alert_nobody_takes_away_does_not_keep_it_on_all_night(self):
        self.alert()
        self.run_for(75, [])                      # ended, a minute, and the countdown runs
        self.assertIsNotNone(self.app.listener.idle_stop)       # "terminate" is heard
        self.assertEqual(self.w.offs, [])
        self.run_for(30)
        self.assertEqual([s for _, s in self.w.offs], ["popcorn"])
        self.assertEqual((self.app.overlay.text, self.app._held_box), ("Timer done", True))
        self.assertIsNone(self.app.listener.idle_stop)

    def test_terminate_while_the_alert_stays(self):
        self.alert()
        self.run_for(75, [])
        self.app.listener.idle_stop()
        self.run_for(200)
        self.assertEqual((self.w.offs, self.app.overlay.text), ([], "Timer done"))
        self.assertIn((whenends.KEPT, False), self.w.said)

    def test_the_warning_shows_as_soon_as_the_box_is_free(self):
        self.alert()
        self.run_for(75, [])
        self.app._held_box = False                # his key took the alert away, not the switch off
        self.app.overlay.hide()
        self.run_for(3)
        self.assertEqual(self.app.overlay.text, whenends.WARNING)
        self.assertEqual(self.w.offs, [])
        self.run_for(30)
        self.assertGreaterEqual(self.w.offs[0][0] - self.w.warned[0][0], 20)

    def test_what_it_did_is_said_when_the_alert_goes(self):
        self.alert()
        shown = []
        self.hooks.show = lambda text, **kw: shown.append(text)
        waits = [0]

        def wait(_):
            waits[0] += 1
            if waits[0] == 1000:
                self.app._held_box = False
        with mock.patch.object(whenends, "_stopping", SimpleNamespace(wait=wait)), \
                mock.patch.object(whenends, "_watch", None):
            whenends.World.say(self.w, "Off.")
        self.assertEqual((shown, waits), (["Off."], [1000]))

    def test_a_commands_box_over_the_warning_warns_again(self):
        self.run_for(20, [])
        self.assertEqual(len(self.w.warned), 1)
        self.app.overlay.message("It's 9 pm")
        self.app.overlay.hide()
        self.run_for(60)
        self.assertEqual(len(self.w.warned), 2)
        self.assertGreaterEqual(self.w.offs[0][0] - self.w.warned[1][0], 20)

    def test_his_key_still_keeps_it_on(self):
        self.run_for(20, [])
        self.app._held_box = False
        self.app.overlay.hide()
        self.run_for(60)
        self.assertEqual(self.w.offs, [])
        self.assertIn((whenends.KEPT, False), self.w.said)

    def test_the_real_box_counts_its_changes(self):
        from jarvis.overlay import Overlay
        box = Overlay.__new__(Overlay)
        box._q = mock.Mock()
        seen = []
        for do in (lambda: box.message("a"), lambda: box.listening(), lambda: box.hide()):
            do()
            seen.append(box.boxes)
        box._put("control", ("working", ""))
        self.assertEqual((seen, box.boxes), ([1, 2, 3], 3))


class OtherCommands(Case):
    """What his other commands do to the switch off (2026-12-25)."""
    def app(self):
        a, _ = make_app()
        a.memory = mock.Mock(data={})
        a._flash = mock.Mock()
        return a

    def test_terminate_of_another_command_before_any_warning(self):
        self.arm([vlc("E1")])
        self.w.is_busy = True                      # a long command runs as it ends
        self.run_for(60, [])
        self.assertEqual(whenends._watch.phase, "due")
        self.app()._stopped("open the report", {"tool": "screen_task"})
        self.w.is_busy = False
        self.run_for(60)
        self.assertEqual((len(self.w.warned), len(self.w.offs)), (1, 1))

    def test_switched_off_by_hand(self):
        phoneir.enable({"popcorn_split": False, "speaker_check": False})
        self.addCleanup(phoneir.disable)

        def say(scene, state="Off"):
            with mock.patch.object(phoneir, "run_scene", return_value="ok"):
                phoneir.plan("phone_scene", {"scene": scene, "state": state}).run()
        for armed, hand, left in (("popcorn", "popcorn", None), ("cinema", "projector", None),
                                  ("cinema", "popcorn", None), ("popcorn", "projector", "speaker"),
                                  ("popcorn", "speaker", "projector"), ("cinema", "speaker", "projector")):
            with self.subTest(armed=armed, hand=hand):
                self.w.offs.clear()
                self.arm([vlc("E1")], f"when this ends close {armed}")
                say(hand)
                self.run_for(120, [])
                self.assertEqual([s for _, s in self.w.offs], [left] if left else [])
        self.arm([vlc("E1")])
        say("popcorn", "On")
        with mock.patch.object(phoneir, "run_scene", side_effect=RuntimeError("offline")), \
                self.assertRaises(RuntimeError):
            phoneir.plan("phone_scene", {"scene": "popcorn", "state": "Off"}).run()
        self.assertTrue(whenends.armed())          # on, or an off that failed: it still waits

    def test_the_warning_closes_a_routines_question(self):
        from jarvis import routines
        self.arm([vlc("E1")])                      # else "okay" to the warning would delete it
        with mock.patch.object(routines, "_del_pending", {"name": "x", "at": routines._clock()}):
            self.run_for(5, [])
            self.assertTrue(routines.waiting())
            self.run_for(15)
            self.assertEqual(len(self.w.warned), 1)
            self.assertFalse(routines.waiting())

    def by_hand(self, scene, state):
        with mock.patch.object(phoneir, "run_scene", return_value="ok"):
            return phoneir.plan("phone_scene", {"scene": scene, "state": state}).run()

    def test_switched_off_and_on_again_by_hand(self):
        phoneir.enable({"popcorn_split": False, "speaker_check": False})
        self.addCleanup(phoneir.disable)
        for armed, hand, off in (("popcorn", ("speaker",), "popcorn"), ("popcorn", ("projector",), "popcorn"),
                                 ("popcorn", ("popcorn",), "popcorn"), ("cinema", ("projector",), "projector"),
                                 ("popcorn", ("speaker", "projector"), "popcorn"),
                                 ("cinema", ("popcorn",), "projector")):
            with self.subTest(armed=armed, hand=hand):
                self.w.offs.clear()
                self.arm([vlc("E1")], f"when this ends close {armed}")
                for scene in hand:
                    said = self.by_hand(scene, "Off")
                self.assertEqual("dropped" in said, not whenends.armed())      # never silently
                for scene in hand:
                    said = self.by_hand(scene, "On")
                self.run_for(120, [])
                self.assertEqual([s for _, s in self.w.offs], [off])

    def test_on_again_does_not_bring_back_what_is_over(self):
        phoneir.enable({"popcorn_split": False, "speaker_check": False})
        self.addCleanup(phoneir.disable)
        for change in ("late", "gone", "his no", "after its end"):
            with self.subTest(change):
                self.arm([vlc("E1")])
                if change == "after its end":
                    self.run_for(20, [])
                self.by_hand("popcorn", "Off")
                if change == "late":
                    self.w.t += 3600                 # another evening
                elif change == "gone":
                    self.w.playing = [vlc("Dune")]
                elif change == "his no":
                    whenends.plan("ends_off", {"op": "cancel"}).run()
                self.assertEqual(self.by_hand("popcorn", "On"), "ok")
                self.assertFalse(whenends.armed())

    def test_hey_jarvis_terminate_covers_the_warning(self):
        self.arm([vlc("E1")])
        self.run_for(20, [])
        self.w.covered = lambda: True              # the listening box
        self.w.is_busy = True
        self.run_for(5)
        self.assertEqual(whenends._watch.phase, "due")
        self.app()._stopped("terminate", {})
        self.assertFalse(whenends.armed())


class RealWorld(unittest.TestCase):
    def test_off_goes_through_the_phone_scene_code(self):
        phoneir.enable({})
        self.addCleanup(phoneir.disable)
        cancel = threading.Event()
        cancel.set()
        hooks = SimpleNamespace(app=SimpleNamespace(_cancel=cancel))
        with mock.patch.object(whenends, "_hooks", hooks), \
                mock.patch.object(phoneir, "run_popcorn", return_value="off") as pop, \
                mock.patch.object(phoneir, "run_scene") as scene:
            self.assertEqual(whenends.World().off("popcorn"), "off")
        pop.assert_called_once_with("Off")
        scene.assert_not_called()
        self.assertFalse(cancel.is_set())

    def test_warn_holds_the_box_and_opens_the_stop_ears(self):
        listener = SimpleNamespace(idle_stop=None)
        app = SimpleNamespace(_held_box=False, listener=listener, overlay=mock.Mock())
        app.held_by = lambda: app._held_box or None
        hooks = SimpleNamespace(app=app, busy=lambda: False)
        hooks.show_until_input = lambda text, owner=True, **kw: setattr(app, "_held_box", owner)
        with mock.patch.object(whenends, "_hooks", hooks):
            w = whenends.World()
            self.assertTrue(w.warn(whenends.WARNING))
            self.assertIsNotNone(listener.idle_stop)
            w.unwarn()
            self.assertIsNone(listener.idle_stop)
            self.assertFalse(app._held_box)
            hooks.show_until_input = lambda text, **kw: None      # dropped: stayed busy
            self.assertFalse(w.warn(whenends.WARNING))

    def test_the_thread_stops(self):
        whenends.enable({})
        self.addCleanup(whenends.disable)
        whenends.World().wake()
        t = whenends._thread
        whenends.stop()
        t.join(2)
        self.assertFalse(t.is_alive())

    def test_sessions_carry_position_and_length(self):
        m = MediaSessions()
        rows = [{"app": "Brave", "status": "Playing", "title": "Netflix", "pos": 12.5, "len": 90},
                {"app": "Spotify.exe", "status": "Paused", "title": "Song"}]
        with mock.patch.object(m, "_ask", return_value={"ok": True, "sessions": rows}):
            a, b = m.sessions()
        self.assertEqual((a.pos, a.length, b.pos, b.length), (12.5, 90, 0, 0))
        self.assertEqual(a, Session("Brave", "Playing", "Netflix"))


class IdleStopEars(unittest.TestCase):
    def listener(self, words="", score=0.0, taken=None):
        from jarvis.listener import Listener
        lis = Listener.__new__(Listener)
        lis.pc_sound = SimpleNamespace(mic_taken=lambda: taken)
        lis.stop_model = SimpleNamespace(threshold=0.9, score=lambda f: score)
        lis.personal = SimpleNamespace(last=None)
        lis.online = mock.Mock()
        lis.online.is_ready.return_value = False
        lis.online.get_result.return_value = words
        lis.stop_word = "terminate"
        self.heard = []
        lis.idle_stop = lambda: self.heard.append(1)
        lis._hear_idle_stop(np.zeros(1280, np.float32))
        return lis

    def test_either_ear(self):
        for kw in ({"words": "terminate"}, {"score": 0.99}):
            lis = self.listener(**kw)
            self.assertEqual((self.heard, lis.idle_stop), ([1], None), kw)

    def test_other_talk_and_dictation(self):
        for kw in ({"words": "the terminal"}, {"words": "terminate", "taken": "Wispr Flow"}):
            self.listener(**kw)
            self.assertEqual(self.heard, [], kw)


if __name__ == "__main__":
    unittest.main()
