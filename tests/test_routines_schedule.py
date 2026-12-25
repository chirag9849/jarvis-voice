"""jarvis.routineclock: a routine at a set time. Fake clock, fake hooks, temp files: no real
waiting, box, lock screen, process list, microphone or routine."""
import shutil
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np

from jarvis import extras, routineclock, routines, timers
from jarvis.control_gate import Risk, tool as gate_tool
from tests import test_routines as R

FRI_8PM = R.START                                             # Friday 2026-11-20 20:00 IST
DECIDE = dict(R.DECIDE, **{"like this video": ("like", {}, "Like"),
                           "shut the youtube tab": ("close_thing", {"what": "youtube"}, "Close tab"),
                           "message mom": ("screen_task", {"goal": "message mom", "message": "hi"}, "Send")})


def at(day, hour, minute=0, second=0):
    return datetime(2026, 11, day, hour, minute, second, tzinfo=R.IST).timestamp()


class Hooks(R.Hooks):
    def __init__(self):
        super().__init__()
        self.state = {"locked": False, "rekordbox_open": False, "is_gaming": False, "recording": False,
                      "in_command": False}
        self.on_show = None
        self.ears = None
        self.results_shown = []

    def decide(self, text):
        if text not in DECIDE:
            raise RuntimeError("I couldn't work that out")
        return DECIDE[text]

    def show(self, text, status="Jarvis", error=False, color=None, hold_s=None):
        self.shown.append((text, status, hold_s))
        if self.on_show:
            self.on_show(text)

    def locked(self):
        return self.state["locked"]

    def rekordbox_open(self):
        return self.state["rekordbox_open"]

    def is_gaming(self):
        return self.state["is_gaming"]

    def recording(self):
        return self.state["recording"]

    def in_command(self):
        return self.state["in_command"]

    def countdown_ears(self, callback):
        self.ears = callback

    def run_scheduled(self, label, fn):
        self.results_shown.append(fn())
        return True


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.files = (timers.FILE, routines.FILE)
        self.world = (routineclock._spawn, routineclock._mono, routineclock._sleep)
        timers.FILE, routines.FILE = self.dir / "timers.json", self.dir / "routines.json"
        self.clock = R.Clock()
        self.slept = []
        self.on_sleep = None
        routineclock._spawn = lambda fn: fn()                  # on this thread
        routineclock._mono = self.clock
        routineclock._sleep = self.sleep
        self.hooks = Hooks()
        self.boot()
        for name in ("work setup", "morning", "night", "dj setup"):
            self.make(name, ["pause spotify", "open outlook"])

    def boot(self):
        timers.enable(clock=self.clock, tz=R.IST, hooks=self.hooks)
        routines.enable({}, hooks=self.hooks, clock=self.clock)

    def off(self):
        routines.disable()
        timers.disable()

    def tearDown(self):
        self.off()
        timers.FILE, routines.FILE = self.files
        routineclock._spawn, routineclock._mono, routineclock._sleep = self.world
        shutil.rmtree(self.dir, ignore_errors=True)

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.assertLess(len(self.slept), 5000, "it waits for ever")
        self.clock.add(seconds)
        if self.on_sleep:
            self.on_sleep()

    def make(self, name, steps):
        routines._store["routines"][name] = {"steps": list(steps), "made": ""}
        routines._save()

    def do(self, text, alt=None):
        got = routines.match(text, alt)
        self.assertIsNotNone(got, text)
        return routines.plan(*got).run()

    def go(self, when):
        self.clock.t = when
        timers.tick()

    def ran(self):
        return [s for s, _ in self.hooks.ran]

    def texts(self):
        return [s[0] for s in self.hooks.shown]


class Words(Base):
    def args(self, text):
        got = routines.match(text)
        self.assertIsNotNone(got, text)
        self.assertEqual(got[0], "routine", text)
        return got[1]

    def test_repeating(self):
        for text, name, repeat, hm in [
                ("run my work setup every weekday at 9", "work setup", "every weekday", "09:00"),
                ("Hey Jarvis, can you run my work setup every weekday at 9.", "work setup", "every weekday", "09:00"),
                ("start my morning routine every day at 8", "morning", "every day", "08:00"),
                ("every day at 8 start my morning routine", "morning", "every day", "08:00"),
                ("run my night routine every day at 11", "night", "every day", "23:00"),
                ("schedule work setup for every day at 9 a.m.", "work setup", "every day", "09:00"),
                ("schedule my work setup to run every day at half past 9", "work setup", "every day", "09:30"),
                ("run work setup every day at nine", "work setup", "every day", "09:00"),
                ("run work setup on saturdays at 10", "work setup", "every saturday", "10:00"),
                ("run work setup every friday at midnight", "work setup", "every saturday", "00:00")]:
            with self.subTest(text):
                a = self.args(text)
                self.assertEqual((a["op"], a["name"], a["repeat"], a["at"]), ("schedule", name, repeat, hm))

    def test_once(self):
        for text, name, ts in [
                ("run DJ setup on Saturday at 7 pm", "dj setup", at(21, 19)),
                ("at 11 pm run my night routine", "night", at(20, 23)),
                ("run night routine at 11", "night", at(20, 23)),
                ("run my morning routine at 7", "morning", at(21, 7)),
                ("run work setup at 9", "work setup", at(20, 21)),
                ("run work setup tomorrow at 9", "work setup", at(21, 9)),
                ("run work setup tonight at 10", "work setup", at(20, 22)),
                ("run work setup on saturday night at 1", "work setup", at(22, 1)),
                ("run work setup on friday at 9", "work setup", at(27, 9))]:
            with self.subTest(text):
                a = self.args(text)
                self.assertEqual((a["op"], a["name"]), ("schedule", name))
                self.assertEqual(a["at_ts"], ts, datetime.fromtimestamp(a["at_ts"], R.IST))

    def test_list_and_stop(self):
        self.assertEqual(self.args("what's scheduled?"), {"op": "scheduled"})
        self.assertEqual(self.args("Which routines are scheduled"), {"op": "scheduled"})
        for text in ["stop running work setup every day", "cancel the scheduled work setup",
                     "cancel the work setup schedule", "unschedule work setup"]:
            with self.subTest(text):
                a = self.args(text)
                self.assertEqual((a["op"], a["name"]), ("unschedule", "work setup"))

    def test_near_misses(self):
        self.do("run night routine every day at 11")
        for text in ["don't run work setup at 9", "don't stop running work setup every day",
                     "did you run work setup at 9", "should i run work setup every day at 9",
                     "when does work setup run every day", "what did the night routine do at 11",
                     "i run my work setup every day at 9", "remind me to run work setup every day at 9",
                     "play my morning playlist every day at 8", "every day at 8 play my morning playlist",
                     "play work setup at 9", "open work setup every day at 9", "start a timer at 9",
                     "run the dishwasher every day at 8", "schedule a meeting every monday at 10",
                     "send john the work setup at 9",
                     "what's scheduled for tomorrow", "what's on my calendar", "what's on at 9",
                     "cancel everything", "cancel all timers", "stop work setup", "cancel night",
                     "cancel the scheduled meeting", "stop running", "stop", "skip", "cancel",
                     "run work setup today", "can you tell me how to run a setup at 9",
                     "is the work setup scheduled every day"]:
            with self.subTest(text):
                got = routines.match(text)
                self.assertFalse(got and got[1].get("op") in ("schedule", "unschedule", "scheduled", "skip"),
                                 f"{text} -> {got}")

    def test_said_not_done(self):
        for text, part in [("run gym setup every day at 9", "There's no routine called gym setup. Your routines: "),
                           ("run my gym routine at 9", "There's no routine called gym."),
                           ("start study mode every day at 9", "Only your own routines"),
                           ("run work setup every 2 hours", "clock time"),
                           ("every 2 hours run work setup", "clock time"),
                           ("run work setup every day until friday", "clock time"),
                           ("run work setup in 10 minutes", "clock time"),
                           ("run work setup every day", "What time?"),
                           ("run work setup tomorrow", "What time?"),
                           ("run work setup today at 7 pm", "has passed")]:
            with self.subTest(text):
                self.assertIn(part, self.do(text))
        self.assertEqual(timers.jobs(), [])
        self.assertEqual(self.ran(), [])

    def test_the_other_hearing_must_agree(self):
        self.assertIsNone(routines.match("run work setup every day at 9", "one work setup every day at 9"))

    def test_the_gate_knows_the_new_ops(self):
        for op in ("schedule", "unschedule", "scheduled", "skip"):
            self.assertNotIsInstance(gate_tool("routine", {"op": op, "name": "work setup"}), Risk, op)


class SaidWithSomethingElse(Base):
    def test_a_routine_with_a_time_and_another_thing_does_nothing(self):
        for text in ["run work setup at 9 and open Spotify", "open Spotify and run work setup at 9",
                     "run work setup every day at 9 and then mute", "run work setup and open Spotify at 9",
                     "run work setup at 9 and open notion", "run work setup at 9, open Spotify",
                     "open Spotify, run work setup at 9", "run work setup at 9. Open Spotify.",
                     "can you run work setup tomorrow and pause", "mute and at 9 pm run my night routine",
                     "run work setup and pause in 10 minutes", "run work setup in 10 minutes and pause",
                     "every day at 9 run work setup and mute", "open spotify and run work setup at nine thirty",
                     "run work setup at half past nine and then mute", "work setup every day at 9 and mute",
                     "run work setup at 9 and remind me to call mom", "work setup every day at 9",
                     "run work setup at 9 thanks"]:
            with self.subTest(text):
                self.assertIn("I did nothing. Say them separately", self.do(text))
        self.assertEqual(timers.jobs(), [])
        self.assertEqual(self.ran(), [])

    def test_the_routine_it_names_is_in_the_advice(self):
        self.assertIn("'run dj setup every day at 9'", self.do("pause and run dj setup at 8"))

    def test_a_name_with_and_in_it_is_one_routine(self):
        self.make("lights and music", ["pause spotify"])
        self.do("run lights and music every day at 9")
        self.assertEqual([j["name"] for j in timers.jobs()], ["lights and music"])

    def test_the_other_hearing_cannot_let_it_through(self):
        got = routines.match("run work setup at 9 and open spotify", "run work setup and open spotify")
        self.assertIn("say", got[1])

    def test_near_misses(self):
        for text in ["run work setup and open spotify", "open spotify and run work setup",
                     "run work setup and then mute", "run work setup today and open spotify",
                     "run work setup and what's the weather tomorrow", "run work setup and what is on at 9",
                     "run work setup and remind me to call mom at 9", "run work setup and set an alarm at 9",
                     "run work setup and open the calendar for tomorrow", "run work setup and set volume at 10",
                     "run work setup and turn it down by 10", "remind me to stretch and run work setup at 9",
                     "type run work setup at 9 and send", "don't run work setup at 9 and open spotify",
                     "did you run work setup at 9 and open spotify", "i run work setup at 9 and open spotify",
                     "search how to run work setup at 9", "add open spotify at 9 to work setup",
                     "play work setup at 9 and mute", "open spotify and pause at 9",
                     "what does work setup do and is it 9", "run the dishwasher at 9 and open spotify"]:
            with self.subTest(text):
                got = routines.match(text)
                self.assertFalse(got and "say" in got[1], f"{text} -> {got}")


class TimesInWords(Base):
    def test_a_routine_at_a_time_in_words(self):
        for said, hm in [("nine thirty", "09:30"), ("half past nine", "09:30"), ("quarter to seven", "18:45"),
                         ("seven fifteen pm", "19:15"), ("nine oh five", "09:05"),
                         ("nine forty five", "09:45"), ("nine-thirty", "09:30")]:
            with self.subTest(said):
                got = routines.match(f"run work setup every weekday at {said}")
                self.assertEqual((got[1].get("repeat"), got[1].get("at")), ("every weekday", hm), got)
                self.assertEqual(got, routines.match(f"every weekday at {said} run work setup"))
        got = routines.match("schedule work setup every weekday at nine")
        self.assertEqual(got[1]["at"], "09:00")
        self.assertIn("today at 9:30 pm", self.do("run work setup at nine thirty"))

    def test_reminders_read_the_same_words(self):
        for said, digits in [("at nine thirty", "at 9:30"), ("at half past nine", "at 9:30"),
                             ("at quarter to seven", "at 6:45"), ("at seven fifteen pm", "at 7:15 pm")]:
            for sentence in ("remind me {} to call mom", "remind me to call mom {}",
                             "remind me every day {} to stretch", "remind me tomorrow {} to call Mom"):
                with self.subTest(sentence.format(said)):
                    want = timers.match(sentence.format(digits))
                    self.assertIsNotNone(want)
                    self.assertEqual(timers.match(sentence.format(said)), want)

    def test_words_that_are_no_time(self):
        for text in ["look at one thirty second clip", "stop at nine thirty percent", "sell at two fifty rupees",
                     "at one hundred", "skip at ten seconds", "the nine thirty show", "at thirty",
                     "for one twenty", "at nine or thirty"]:
            with self.subTest(text):
                self.assertEqual(timers._spoken_clock(text), text)

    def test_hearings_in_words_and_digits_agree(self):
        from jarvis.turn import one_sided
        self.assertFalse(one_sided("run work setup at 9:30", "run work setup at nine thirty"))
        self.assertTrue(one_sided("run work setup at nine thirty", "run work setup"))


class Scheduling(Base):
    def test_said_listed_kept_and_ended_by_name_only(self):
        self.assertEqual(self.do("run my work setup every weekday at 9"),
                         "Scheduled: work setup every weekday at 9:00 am (next: Mon 23 Nov).")
        self.assertIn("Already scheduled", self.do("run my work setup every weekday at 9"))
        self.assertEqual(self.do("run DJ setup on Saturday at 7 pm"), "Scheduled: dj setup tomorrow at 7:00 pm.")
        self.assertEqual(self.do("what's scheduled"),
                         "Scheduled:\nDj setup: tomorrow at 7:00 pm.\n"
                         "Work setup: every weekday at 9:00 am (next: Mon 23 Nov).")
        timers.cancel("", True)
        for text in ("cancel everything", "cancel all reminders"):
            got = timers.match(text)
            if got:
                timers.plan(*got).run()
        self.off()
        self.boot()                                            # a restart keeps them
        self.assertEqual(len(timers.jobs()), 2)
        self.assertEqual(self.do("stop running work setup every day"),
                         "Stopped: work setup every weekday at 9:00 am. The routine itself stays.")
        self.assertIn("work setup", routines.names())
        self.assertEqual(self.do("cancel the scheduled work setup"), "Work setup isn't scheduled.")
        self.assertEqual([j["name"] for j in timers.jobs()], ["dj setup"])

    def test_two_times_and_a_day_named(self):
        self.do("run work setup every day at 9")
        self.assertIn("It's also set every day at 9:00 am", self.do("run work setup every saturday at 11"))
        self.assertIn("Nothing like that", self.do("stop running work setup on sundays"))
        self.assertIn("I can't skip just one day", self.do("cancel the scheduled work setup tomorrow"))
        self.assertEqual(self.do("stop running work setup on saturdays"),
                         "Stopped: work setup every Saturday at 11:00 am. The routine itself stays.")
        self.assertEqual(len(timers.jobs()), 1)

    def test_deleting_the_routine_ends_its_schedule(self):
        self.do("run work setup every day at 9")
        self.do("delete the work setup routine")
        self.assertEqual(self.do("yes"), "Deleted the work setup routine and its schedule.")
        self.assertEqual(timers.jobs(), [])

    def test_a_step_that_needs_allowed_is_never_scheduled(self):
        for step in ("shut the youtube tab", "like this video", "message mom", "dance a jig"):
            with self.subTest(step):
                self.make("party", ["pause spotify", step])
                said = self.do("run party every day at 9")
                self.assertTrue(said.startswith(f"I didn't schedule party. Step 2, '{step}': "), said)
        self.assertEqual(timers.jobs(), [])


class Firing(Base):
    def schedule(self, text="run work setup every day at 9"):
        self.clock.t = at(20, 20)
        self.assertTrue(self.do(text).startswith("Scheduled"))

    def test_the_box_then_the_run_once_a_day(self):
        self.schedule()
        self.go(at(21, 8, 59, 59))
        self.assertEqual(self.hooks.shown, [])
        self.go(at(21, 9))
        self.assertEqual(self.hooks.shown, [("Work setup in 15 seconds. Say stop to skip.", "Routine", 15)])
        self.assertEqual(sum(self.slept), 16)
        self.assertEqual(self.ran(), ["pause spotify", "open outlook"])
        self.assertIsNone(self.hooks.ears)
        for t in (at(21, 9, 0, 30), at(21, 8, 59), at(21, 9), at(21, 23, 59), at(22, 0, 0, 1)):
            self.go(t)                                         # the clock set back, midnight
        self.assertEqual(len(self.ran()), 2)
        self.go(at(22, 9))
        self.assertEqual(len(self.ran()), 4)

    def test_midnight_runs_once(self):
        self.schedule("run work setup every day at midnight")
        for t in (at(21, 0), at(21, 0, 0, 30), at(20, 23, 59, 59), at(21, 0, 0, 40)):
            self.go(t)
        self.assertEqual(len(self.ran()), 2)

    def test_a_one_off_is_gone_after(self):
        self.schedule("run work setup at 9")
        self.go(at(20, 21))
        self.assertEqual(self.ran(), ["pause spotify", "open outlook"])
        self.assertEqual(timers.jobs(), [])

    def test_stop_skips(self):
        for how in ("a command", "the ears", "terminate"):
            with self.subTest(how):
                self.hooks.shown.clear()
                self.schedule("run work setup at 9")

                def stop(text, how=how):
                    if "Say stop" not in text:
                        return
                    if how == "a command":
                        self.assertEqual(self.do("stop"), "Skipped work setup.")
                    elif how == "the ears":
                        self.hooks.ears()
                    else:
                        routines.terminated()
                self.hooks.on_show = stop
                self.go(at(20, 21))
                self.assertEqual(self.ran(), [])
                self.assertEqual(timers.jobs(), [])
                self.assertEqual(len(self.hooks.shown), 2 if how == "the ears" else 1)
                self.assertFalse(routines.counting())
                self.assertIsNone(routines.match("stop"))

    def test_a_stop_that_waited_for_the_box_still_skips(self):
        """Typed and a late "Hey Jarvis": the command gets the lane only when the 15 s box goes."""
        self.schedule("run work setup at 9")

        def late():
            if self.clock.t == at(20, 21, 0, 16) and routines.counting():
                self.assertEqual(self.do("stop"), "Skipped work setup.")
        self.hooks.on_show = lambda text: self.clock.add(15)       # show() blocks as long as the box
        self.on_sleep = late
        self.go(at(20, 21))
        self.assertEqual((self.ran(), timers.jobs()), ([], []))

    def test_unscheduled_while_it_counts(self):
        self.schedule()
        self.hooks.on_show = lambda text: self.do("cancel the scheduled work setup")
        self.go(at(21, 9))
        self.assertEqual(self.ran(), [])
        self.assertEqual(timers.jobs(), [])

    def test_waits_for_a_free_moment(self):
        for what in ("locked", "rekordbox_open", "is_gaming", "recording", "in_command"):
            with self.subTest(what):
                self.hooks.ran.clear()
                self.hooks.shown.clear()
                self.schedule("run work setup at 9")
                self.hooks.state[what] = True

                def free(what=what):
                    if self.clock.t >= at(20, 21, 9):
                        self.hooks.state[what] = False
                self.on_sleep = free
                self.go(at(20, 21))
                self.assertEqual(self.ran(), ["pause spotify", "open outlook"])
                self.assertEqual(self.texts(), ["Work setup in 15 seconds. Say stop to skip."])

    def test_skips_after_ten_minutes_and_says_so(self):
        for what, why in (("locked", "the PC was locked"), ("recording", "you were in a call or recording")):
            with self.subTest(what):
                self.hooks.shown.clear()
                self.schedule("run work setup at 9")
                self.hooks.state[what] = True
                self.go(at(20, 21))
                self.assertEqual(self.ran(), [])
                self.assertEqual(timers.jobs(), [])
                self.assertTrue(600 <= self.clock.t - at(20, 21) <= 610)
                self.hooks.state[what] = False
                timers.tick()
                self.assertEqual(self.hooks.shown[-1][:2], (f"Skipped work setup: {why} for 10 minutes.", "Routine"))

    def test_a_game_begun_during_the_countdown(self):
        self.schedule("run work setup at 9")

        def game(text):
            self.hooks.state["is_gaming"] = True
        self.hooks.on_show = game
        self.go(at(20, 21))
        self.assertEqual(self.ran(), [])
        self.assertTrue(any(t.startswith("Skipped work setup: a game was on") for t in self.texts()) or
                        timers._pending)

    def test_missed_while_off_is_said_once_and_not_run(self):
        self.schedule()
        self.off()
        self.clock.t = at(21, 10)
        self.hooks.shown.clear()
        self.boot()
        timers.tick()
        self.assertEqual(self.ran(), [])
        self.assertEqual(self.texts(), ["Not run, I was off: work setup (9:00 am)."])
        self.off()
        self.boot()
        timers.tick()
        self.assertEqual(len(self.hooks.shown), 1)
        self.go(at(22, 9))                                     # the next day's runs
        self.assertEqual(len(self.ran()), 2)

    def test_missed_by_more_than_12_hours_says_nothing(self):
        self.schedule("run work setup at 9")
        self.off()
        self.clock.t = at(21, 9, 30)
        self.hooks.shown.clear()
        self.boot()
        timers.tick()
        self.assertEqual((self.hooks.shown, self.ran(), timers.jobs()), ([], [], []))

    def test_asleep_at_its_time(self):
        self.schedule()
        self.go(at(21, 8, 59))
        self.go(at(21, 11))
        self.assertEqual(self.ran(), [])
        self.assertEqual(self.texts(), ["Not run, the PC was asleep: work setup (9:00 am)."])

    def test_jarvis_closing_while_it_waits(self):
        self.schedule()
        self.hooks.state["is_gaming"] = True
        self.on_sleep = routineclock._stop.set
        self.go(at(21, 9))
        self.assertEqual((self.ran(), len(timers.jobs())), ([], 1))
        self.assertIsNotNone(timers.jobs()[0]["wait"])         # the next start says it

    def test_a_run_never_gets_his_allowed(self):
        self.schedule()
        self.make("work setup", ["pause spotify", "like this video"])      # changed after
        from jarvis.tools import Confirm
        self.hooks.results["like this video"] = Confirm("Like it?", lambda: self.fail("done without his OK"))
        self.go(at(21, 9))
        self.assertIn("not done, it needs 'allowed, allowed'", self.hooks.results_shown[-1])


class Ears(unittest.TestCase):
    def listener(self, heard):
        from jarvis.listener import Listener
        lis = Listener.__new__(Listener)
        lis.pc_sound, lis.stop_model, lis.personal, lis.stop_word = None, None, None, "terminate"
        lis.online = mock.Mock()
        lis.online.is_ready.return_value = False
        lis.online.get_result.return_value = heard
        return lis

    def test_stop_and_skip_only_while_a_countdown_asks(self):
        from jarvis.apphooks import AppHooks
        for heard, words, called in (("STOP", True, 1), ("please skip", True, 1), ("terminate", True, 1),
                                     ("unstoppable", True, 0), ("stop", False, 0)):
            with self.subTest(heard, words=words):
                lis = self.listener(heard)
                calls, app = [], mock.Mock()
                app.listener = lis
                hooks = AppHooks(app)
                if words:
                    hooks.countdown_ears(lambda: calls.append(1))
                else:
                    lis.idle_stop = lambda: calls.append(1)       # the switch-off's warning
                lis._hear_idle_stop(np.zeros(1600, dtype=np.float32))
                self.assertEqual(len(calls), called)
                hooks.countdown_ears(None)

    def test_the_switch_offs_ears_are_left_alone(self):
        from jarvis.apphooks import AppHooks
        app = mock.Mock()
        theirs = app.listener.idle_stop = mock.Mock()
        app.listener.idle_stop_words = ()
        hooks = AppHooks(app)
        hooks.countdown_ears(lambda: None)
        hooks.countdown_ears(None)
        self.assertIs(app.listener.idle_stop, theirs)


class InTheApp(unittest.TestCase):
    def test_run_scheduled_is_a_command_of_its_own(self):
        from jarvis.apphooks import AppHooks
        app = mock.Mock()
        app._stopping = False
        app._busy, app._stop_lock = threading.Lock(), threading.Lock()
        app.tools.screen_allowed, app.tools.heard = False, "old"
        seen = []
        app._run_plan.side_effect = lambda plan, *a, **k: seen.append(
            (app._busy.locked(), app._handle_done, app.tools.screen_allowed)) or plan.run()
        hooks = AppHooks(app)
        self.assertTrue(hooks.run_scheduled("Routine  ·  x", lambda: "X\n1. Done."))
        self.assertEqual(seen, [(True, False, True)])
        self.assertEqual(app._flash.call_args[0][0], "X\n1. Done.")
        self.assertEqual((app._busy.locked(), app._handle_done, app.tools.screen_allowed, app.tools.heard),
                         (False, True, False, "old"))

    def test_stop_during_the_countdown_reaches_the_plan(self):
        from tests.test_habits import run, wired_app
        a, mod = wired_app()
        a._extras_on = mock.Mock(return_value=True)
        with mock.patch.object(routineclock, "_counting", "work setup"):
            entry = run(a, mod, "Stop.")
        self.assertEqual((entry["tool"], entry["args"]), ("routine", {"op": "skip"}))


class SaidToTheApp(Base):
    def test_the_words_reach_routines(self):
        from tests.test_habits import run, wired_app
        for text, op in (("Run my work setup every weekday at 9.", "schedule"),
                         ("At 11 p.m. run my night routine.", "schedule"), ("What's scheduled?", "scheduled"),
                         ("Stop running work setup every day.", "unschedule"),
                         ("Cancel the scheduled work setup.", "unschedule"),
                         ("Run work setup at 9 and open Spotify.", "schedule"),
                         ("Open Spotify and run work setup at 9.", "schedule")):
            with self.subTest(text):
                a, mod = wired_app()
                a._extras_on = mock.Mock(return_value=True)
                with mock.patch.object(extras, "_on", True):
                    entry = run(a, mod, text)
                self.assertEqual((entry["tool"], entry["args"]["op"]), ("routine", op))
                a.brain.decide.assert_not_called()

    def test_claude_never_runs_one_now_that_has_a_time(self):
        run = ("routine", {"op": "run", "name": "work setup"})
        two = ("steps", {"steps": [{"tool": "routine", "args": run[1]},
                                   {"tool": "open_app", "args": {"name": "Spotify"}}]})
        for decided, text in ((run, "Kindly run work setup at 9."), (run, "I'd like work setup in ten minutes."),
                              (run, "Could we have work setup at nine thirty?"),
                              (two, "I want you to run work setup at nine and open Spotify."),
                              (two, "Kindly run work setup every day and open Spotify.")):
            got = routineclock.claude_ran_now(decided, text, None)
            self.assertIsNotNone(got, text)
            self.assertIn("I did nothing", got[1]["say"])
        self.assertIsNotNone(routineclock.claude_ran_now(run, "Kindly run work setup.", "Kindly run work setup at 9."))
        for decided, text in ((run, "Kindly run work setup."), (two, "Kindly run work setup and open Spotify."),
                              (run, "Kindly run work setup and remind me at 9 to call mom."),
                              (run, "Kindly run work setup and set a timer for 10 minutes."),
                              (run, "Kindly run work setup and join my meeting at 9."),
                              (("open_app", {"name": "Spotify"}), "Open Spotify at 9."), (("ignore", {}), "x at 9")):
            self.assertIsNone(routineclock.claude_ran_now(decided, text, None), text)

    def test_the_app_asks_it_of_claudes_answer(self):
        from tests.test_habits import wired_app
        a, _mod = wired_app()
        a.brain.decide.return_value = ("routine", {"op": "run", "name": "work setup"})
        for text, op in (("Kindly run work setup at 9.", "schedule"), ("Kindly run work setup.", "run")):
            self.assertEqual(a._ask_brain(text, {}, None, None, {}, 0.0)[1]["op"], op)


if __name__ == "__main__":
    unittest.main()
