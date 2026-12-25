"""jarvis.timers: phrases, box texts, ends, game / busy hold, restart, the thread.
Fake clock, fake hooks, temp files: never the real box, data/ or the PC."""
import json
import shutil
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jarvis import timers

IST = timezone(timedelta(hours=5, minutes=30))
START = datetime(2026, 11, 20, 17, 32, 0, tzinfo=IST).timestamp()


class Clock:
    def __init__(self, t=START):
        self.t = t

    def __call__(self):
        return self.t

    def add(self, seconds):
        self.t += seconds


class Hooks:
    def __init__(self):
        self.shown = []          # (text, status, color)
        self.gaming = False
        self.is_busy = False
        self.event = threading.Event()

    def show_until_input(self, text, status="Jarvis", color=None):
        self.shown.append((text, status, color))
        self.event.set()

    def show(self, text, status="Jarvis", error=False, color=None, hold_s=None):
        self.shown.append((text, status, color))

    def is_gaming(self):
        return self.gaming

    def busy(self):
        return self.is_busy


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self._file = timers.FILE
        timers.FILE = self.dir / "timers.json"
        self.clock = Clock()
        self.hooks = Hooks()
        timers.enable(clock=self.clock, tz=IST, hooks=self.hooks)

    def tearDown(self):
        timers.disable()
        timers.FILE = self._file
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_plan(self, text):
        got = timers.match(text)
        self.assertIsNotNone(got, text)
        return timers.plan(*got).run()


class Phrases(Base):
    def test_set_phrases(self):
        cases = {
            "set a 25 minute timer": {"op": "set", "seconds": 1500},
            "Hey Jarvis, set a 25-minute timer.": {"op": "set", "seconds": 1500},
            "a 10 minute timer called pasta": {"op": "set", "seconds": 600, "name": "pasta"},
            "timer for 90 seconds": {"op": "set", "seconds": 90},
            "1 hour 30 minute timer": {"op": "set", "seconds": 5400},
            "set a timer for 1.5 hours": {"op": "set", "seconds": 5400},
            "set an hour and a half timer": {"op": "set", "seconds": 5400},
            "half an hour timer": {"op": "set", "seconds": 1800},
            "start a timer for twenty five minutes": {"op": "set", "seconds": 1500},
            "set a pasta timer for 10 minutes": {"op": "set", "seconds": 600, "name": "pasta"},
            "set a timer for 10 minutes for pasta": {"op": "set", "seconds": 600,
                                                     "name": "pasta"},
            "set a new timer for 5 minutes": {"op": "set", "seconds": 300},
            "25 minute ka timer lagao": {"op": "set", "seconds": 1500},
            "do minute ka timer laga do": {"op": "set", "seconds": 120},
            "can you set a timer for 3 minutes please": {"op": "set", "seconds": 180},
        }
        for text, args in cases.items():
            self.assertEqual(timers.match(text), ("timer", args), text)

    def test_other_ops(self):
        self.assertEqual(timers.match("how long is left on the pasta timer"),
                         ("timer", {"op": "left", "name": "pasta"}))
        self.assertEqual(timers.match("check my timers"), ("timer", {"op": "left"}))
        self.assertEqual(timers.match("kitna time bacha hai"), ("timer", {"op": "left"}))
        self.assertEqual(timers.match("cancel the timer"), ("timer", {"op": "cancel"}))
        self.assertEqual(timers.match("cancel the pasta timer"),
                         ("timer", {"op": "cancel", "name": "pasta"}))
        self.assertEqual(timers.match("cancel all timers"),
                         ("timer", {"op": "cancel", "all": True}))
        self.assertEqual(timers.match("timer band karo"), ("timer", {"op": "cancel"}))

    def test_generic_left_only_while_running(self):
        self.assertIsNone(timers.match("how much time is left"))
        timers.add(600, "pasta")
        self.assertEqual(timers.match("how much time is left"), ("timer", {"op": "left"}))
        self.assertEqual(timers.match("how much time is left on pasta"),
                         ("timer", {"op": "left", "name": "pasta"}))
        self.assertIsNone(timers.match("how much time is left in the movie"))

    def test_a_reminder_on_his_tasks_is_a_task(self):
        """25 Dec 2026: it became a timer that kept the words "on my tasks"."""
        self.assertEqual(timers.match("remind me on my tasks to call the plumber at 6 pm"),
                         ("add_task", {"title": "Call the plumber", "when": "at 6 pm"}))
        self.assertEqual(timers.match("set a reminder in my to-do list to pay rent on friday"),
                         ("add_task", {"title": "Pay rent", "when": "on friday"}))
        for said, text in (("remind me on the task force call at 5", "on the task force call"),
                           ("remind me to work on my tasks at 5 pm", "work on my tasks")):
            self.assertEqual(timers.match(said), ("timer", {"op": "remind", "at": "17:00",
                                                            "text": text}))

    def test_reminders(self):
        self.assertEqual(timers.match("remind me at 6 to call mom"),
                         ("timer", {"op": "remind", "at": "18:00", "text": "call mom"}))
        self.assertEqual(timers.match("remind me in 20 minutes to check the oven"),
                         ("timer", {"op": "remind", "seconds": 1200, "text": "check the oven"}))
        self.assertEqual(timers.match("remind me to check the oven in 20 minutes"),
                         ("timer", {"op": "remind", "seconds": 1200, "text": "check the oven"}))
        self.assertEqual(timers.match("set a reminder for 5:30 pm to leave"),
                         ("timer", {"op": "remind", "at": "17:30", "text": "leave"}))
        self.assertEqual(timers.match("remind me at 7 in the morning to run")[1]["at"], "07:00")
        # 9 am has passed at 5:32 pm: 9 means 9 pm
        self.assertEqual(timers.match("remind me at 9 to sleep")[1]["at"], "21:00")

    def test_later_day_is_a_task(self):
        self.assertEqual(timers.match("remind me tomorrow at 6 to call mom"),
                         ("add_task", {"title": "Call mom", "when": "tomorrow at 6"}))
        self.assertEqual(timers.match("remind me on Friday to pay rent"),
                         ("add_task", {"title": "Pay rent", "when": "on friday"}))
        self.assertEqual(timers.match("remind me to call mom tomorrow at 6 pm"),
                         ("add_task", {"title": "Call mom", "when": "tomorrow at 6 pm"}))

    def test_negatives(self):
        for text in ["I need to set a timer later", "the timer on the bomb",
                     "he said set a timer", "timer", "what a great timer",
                     "remind me what you said", "remind me to call mom",
                     "the oven timer was broken", "set the table for 10 minutes",
                     "I set a 10 minute timer yesterday", "that reminds me",
                     "how long is the movie", "stop", "cancel"]:
            self.assertIsNone(timers.match(text), text)

    def test_alt_says_something_else(self):
        self.assertIsNone(timers.match("set a 10 minute timer",
                                       alt="Said a ten minute dinner was fine."))
        self.assertEqual(timers.match("set a 10 minute timer", alt="Set a 10 min timer.")[0],
                         "timer")
        self.assertEqual(timers.match("set a 10 minute timer", alt="set a timer thing")[0],
                         "timer")

    def test_asks_with_filler(self):
        self.assertEqual(timers.asks("I want you to set a 5 minute timer for me"),
                         ("timer", {"op": "set", "seconds": 300}))

    def test_commands_examples_match(self):
        timers.add(600, "pasta")
        for c in timers.COMMANDS:
            for say in c["say"]:
                self.assertIsNotNone(timers.match(say), say)


class Texts(Base):
    def test_set_left_cancel(self):
        self.assertEqual(self.run_plan("a 10 minute timer called pasta"),
                         "Timer set: pasta, 10 minutes (ends 5:42 pm).")
        self.clock.add(220)
        self.assertEqual(self.run_plan("how long is left on the pasta timer"),
                         "Pasta: 6 minutes 20 seconds left.")
        self.assertEqual(self.run_plan("cancel the pasta timer"), "Cancelled the pasta timer.")
        self.assertEqual(self.run_plan("cancel the timer"), "No timers running.")
        self.assertEqual(self.run_plan("check my timers"), "No timers running.")

    def test_unnamed_and_several(self):
        self.assertEqual(self.run_plan("set a 25 minute timer"),
                         "Timer set: 25 minutes (ends 5:57 pm).")
        self.run_plan("a 10 minute timer called pasta")
        self.run_plan("a 5 minute timer called pasta")
        names = [t["name"] for t in timers.active()]
        self.assertIn("pasta 2", names)
        self.assertIn("Say which one", self.run_plan("cancel the timer"))
        self.assertEqual(self.run_plan("cancel all timers"), "Cancelled 3 timers.")

    def test_reminder_texts(self):
        self.assertEqual(self.run_plan("remind me at 6 to call mom"),
                         "Reminder set: call mom at 6:00 pm.")
        self.assertEqual(self.run_plan("remind me in 20 minutes to check the oven"),
                         "Reminder set: check the oven in 20 minutes (5:52 pm).")
        self.assertIn("Reminder to call mom: at 6:00 pm", self.run_plan("check my timers"))
        p = timers.plan("timer", {"op": "remind", "at": "17:00", "text": "eat"})
        self.assertIn("has already passed today", p.run())

    def test_too_long_and_bad_args(self):
        from jarvis.tools import ToolError
        self.assertIn("up to 24 hours", timers.plan("timer", {"op": "set",
                                                             "seconds": 25 * 3600}).run())
        with self.assertRaises(ToolError):
            timers.plan("timer", {"op": "set", "seconds": 0})
        with self.assertRaises(ToolError):
            timers.plan("timer", {"op": "explode"})
        self.assertIsNone(timers.plan("media", {}))

    def test_off_writes_nothing(self):
        timers.disable()
        timers.FILE = self.dir / "off.json"
        self.assertEqual(timers.plan("timer", {"op": "set", "seconds": 60}).run(),
                         "Timers are off.")
        self.assertFalse((self.dir / "off.json").exists())


class Ends(Base):
    def test_end_shows_orange_box_until_input(self):
        self.run_plan("a 10 minute timer called pasta")
        self.assertAlmostEqual(timers.tick(), 600)
        self.clock.add(600)
        self.assertIsNone(timers.tick())
        self.assertEqual(self.hooks.shown,
                         [("Pasta timer is done (10 minutes).", "Timer", "orange")])
        self.assertEqual(timers.active(), [])
        saved = json.loads(timers.FILE.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"timers": [], "pending": []})

    def test_reminder_end(self):
        self.run_plan("remind me at 6 to call mom")
        self.clock.t = datetime(2026, 11, 20, 18, 0, tzinfo=IST).timestamp()
        timers.tick()
        self.assertEqual(self.hooks.shown[0][0], "Reminder: call mom (6:00 pm).")

    def test_unnamed_end(self):
        self.run_plan("set a 25 minute timer")
        self.clock.add(1500)
        timers.tick()
        self.assertEqual(self.hooks.shown[0][0], "Timer is done (25 minutes).")

    def test_game_holds_the_box(self):
        self.run_plan("a 10 minute timer called pasta")
        self.hooks.gaming = True
        self.clock.add(600)
        self.assertEqual(timers.tick(), 5.0)
        self.assertEqual(self.hooks.shown, [])
        self.clock.add(300)
        self.assertEqual(timers.tick(), 5.0)
        self.hooks.gaming = False
        self.clock.add(300)
        timers.tick()
        self.assertEqual(self.hooks.shown[0][0],
                         "Pasta timer is done (10 minutes). It ended at 5:42 pm during your "
                         "game, 10 minutes ago.")
        self.assertEqual(len(self.hooks.shown), 1)

    def test_busy_shows_right_after(self):
        self.run_plan("timer for 90 seconds")
        self.hooks.is_busy = True
        self.clock.add(90)
        self.assertEqual(timers.tick(), 1.0)
        self.assertEqual(self.hooks.shown, [])
        self.hooks.is_busy = False
        self.clock.add(2)
        timers.tick()
        self.assertEqual(self.hooks.shown[0][0], "Timer is done (1 minute 30 seconds).")

    def test_two_end_together_one_box(self):
        self.run_plan("a 10 minute timer called pasta")
        self.run_plan("a 10 minute timer called tea")
        self.clock.add(600)
        timers.tick()
        self.assertEqual(len(self.hooks.shown), 1)
        self.assertIn("Pasta timer is done", self.hooks.shown[0][0])
        self.assertIn("Tea timer is done", self.hooks.shown[0][0])

    def test_ended_since_and_listener(self):
        seen = []
        timers.on_end(lambda t: seen.append(t["name"]))
        mark = self.clock()
        self.run_plan("a 10 minute timer called pasta")
        self.clock.add(600)
        timers.tick()
        self.assertEqual(seen, ["pasta"])
        self.assertEqual(timers.ended_since(mark), ["your pasta timer ended at 5:42 pm"])
        self.assertEqual(timers.ended_since(self.clock() + 1), [])


class Restart(Base):
    def test_ended_while_off_shown_once(self):
        self.run_plan("a 10 minute timer called pasta")
        self.run_plan("a 60 minute timer called bread")
        timers.disable()
        self.clock.add(20 * 60)
        timers.enable(clock=self.clock, tz=IST, hooks=self.hooks)
        self.assertEqual([t["name"] for t in timers.active()], ["bread"])
        timers.tick()
        self.assertEqual(self.hooks.shown,
                         [("While I was off, your pasta timer ended at 5:42 pm.", "Timer",
                           "orange")])
        timers.disable()
        timers.enable(clock=self.clock, tz=IST, hooks=self.hooks)
        timers.tick()
        self.assertEqual(len(self.hooks.shown), 1)          # once only
        self.assertEqual([t["name"] for t in timers.active()], ["bread"])

    def test_ended_yesterday_says_so(self):
        self.run_plan("a 10 minute timer called pasta")
        timers.disable()
        self.clock.add(24 * 3600)
        timers.enable(clock=self.clock, tz=IST, hooks=self.hooks)
        timers.tick()
        self.assertEqual(self.hooks.shown[0][0],
                         "While I was off, your pasta timer ended yesterday at 5:42 pm.")

    def test_waiting_box_survives_restart(self):
        self.run_plan("a 10 minute timer called pasta")
        self.hooks.gaming = True
        self.clock.add(600)
        timers.tick()
        timers.disable()
        self.hooks.gaming = False
        timers.enable(clock=self.clock, tz=IST, hooks=self.hooks)
        timers.tick()
        self.assertEqual(self.hooks.shown[0][0], "Pasta timer is done (10 minutes).")

    def test_bad_file_starts_empty(self):
        timers.disable()
        timers.FILE.write_text("{not json", encoding="utf-8")
        with self.assertLogs("jarvis.timers", "WARNING"):
            timers.enable(clock=self.clock, tz=IST, hooks=self.hooks)
        self.assertEqual(timers.active(), [])


class Thread(Base):
    def test_thread_shows_and_stops(self):
        timers.start(self.hooks)
        self.assertTrue(timers.running())
        self.run_plan("timer for 90 seconds")
        self.clock.add(91)
        timers._poke()
        self.assertTrue(self.hooks.event.wait(2.0))
        self.assertEqual(self.hooks.shown[0][0], "Timer is done (1 minute 30 seconds).")
        t0 = time.monotonic()
        timers.stop()
        self.assertLess(time.monotonic() - t0, 1.2)
        self.assertFalse(timers.running())

    def test_stop_with_nothing_running_is_quick(self):
        timers.start(self.hooks)
        t0 = time.monotonic()
        timers.stop()
        self.assertLess(time.monotonic() - t0, 1.2)
        self.assertFalse(timers.running())


class ClockTimeTimers(Base):
    """His log of 29 Nov 2026: "Set a 12:45 PM timer" got "I can't set timers yet", "Stop
    the 12:46 timer that we set" became a to-do. START is 5:32 pm."""

    def test_a_timer_until_a_clock_time(self):
        for said, secs in {
                "Set a 5:45 PM timer.": 13 * 60,
                "set a timer for 5:45 pm": 13 * 60,
                "set a timer until 6": 28 * 60,
                "set a timer till 6 o'clock": 28 * 60,
                "Set a 35 minute reminder.": 35 * 60,
                "remind me in half an hour": 30 * 60}.items():
            with self.subTest(said):
                self.assertEqual(timers.match(said), ("timer", {"op": "set", "seconds": secs}))

    def test_an_unclear_clock_time_is_left_alone(self):
        for said in ("timer for 5:30", "set a timer for 25:70 pm", "set a timer for 13 pm"):
            with self.subTest(said):
                self.assertIsNone(timers.match(said))

    def test_stop_the_one_that_ends_then(self):
        self.run_plan("set a timer for 5:45 pm")
        self.run_plan("set a 35 minute timer")
        self.assertEqual(self.run_plan("Stop the 5:45 timer that we set."),
                         "Cancelled the timer.")
        self.assertEqual([t["seconds"] for t in timers.active()], [35 * 60])
        self.assertEqual(self.run_plan("cancel the 20 minute timer"),
                         "No timer of 20 minutes is running.")
        self.run_plan("cancel the 35 minute timer")
        self.assertEqual(timers.active(), [])

    def test_a_box_that_fails_to_show_is_tried_again(self):
        self.run_plan("remind me in 10 minutes to call back")
        self.clock.add(600)
        show, self.hooks.show_until_input = self.hooks.show_until_input, None   # broken
        with self.assertLogs("jarvis.timers", "ERROR"):
            self.assertEqual(timers.tick(), timers.SHOW_AGAIN_S)
        self.hooks.show_until_input = show
        self.clock.add(5)
        timers.tick()
        self.assertEqual(len(self.hooks.shown), 1)
        self.assertIn("call back", self.hooks.shown[0][0].lower())
        timers.tick()
        self.assertEqual(len(self.hooks.shown), 1)              # once only

    def test_the_day_goes_before_the_time_not_into_the_words(self):
        t = timers.add(600, kind="reminder", text="look at the oven")
        line = timers.offline_text(t, self.clock() + 86400)
        self.assertRegex(line, r"look at the oven.* yesterday at 5:42 pm")


if __name__ == "__main__":
    unittest.main()
