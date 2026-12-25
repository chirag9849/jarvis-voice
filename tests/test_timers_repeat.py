"""jarvis.timers: reminders that repeat (2026-12-25: "every day at 6" was set once, silently).
Fake clock, fake hooks, temp files, as in tests/test_timers.py."""
import json
import unittest
from datetime import datetime

from jarvis import control_timer, timers
from tests.test_control_world import Base as WBase
from tests.test_timers import IST, Base


def ts(day, h, m=0, s=0):
    """December 2026: the 25th is a Friday."""
    return datetime(2026, 12, day, h, m, s, tzinfo=IST).timestamp()


class Repeat(Base):
    def setUp(self):
        super().setUp()
        self.clock.t = ts(25, 11, 50)

    def restart(self):
        timers.enable(clock=self.clock, tz=IST, hooks=self.hooks)

    def at(self, t):
        self.clock.t = t
        timers.tick()
        shown, self.hooks.shown = [x[0] for x in self.hooks.shown], []
        return shown

    def clear(self):
        for t in timers.active():
            timers.cancel_id(t["id"])

    def next(self):
        self.assertEqual(len(timers.active()), 1)
        return timers.active()[0]["end"]


class Words(Repeat):
    def check(self, text, repeat, at, what="drink water"):
        with self.subTest(text):
            self.assertEqual(timers.match(text), ("timer", {
                "op": "remind", "at": at, "text": what, "repeat": repeat}))

    def test_every_day(self):
        for text in ("remind me every day at 6 to drink water",
                     "Hey Jarvis, remind me to drink water every day at 6.",
                     "remind me at 6 every day to drink water",
                     "remind me at 6 to drink water every day",
                     "remind me every day to drink water at 6 pm",
                     "remind me daily at 6 to drink water",
                     "remind me to drink water daily at 6",
                     "remind me everyday at 6 pm to drink water",
                     "remind me every evening at 6 to drink water",
                     "every day at 6 remind me to drink water",
                     "set a daily reminder at 6 to drink water",
                     "set a daily reminder to drink water at 6",
                     "set a reminder for 6 every day to drink water",
                     "can you remind me every single day at 6 to drink water please",
                     "remind me roz 6 baje to drink water",
                     "roz 6 baje remind me to drink water",
                     "remind me har din 6 baje to drink water",
                     "mujhe roz shaam 6 baje yaad dilana to drink water"):
            self.check(text, "every day", "18:00")
        self.check("roz 6 baje paani peene ki yaad dilana", "every day", "18:00", "paani peene")
        self.check("har din subah 7 baje dawai lene ke liye yaad dila do", "every day", "07:00",
                   "dawai lene")
        self.check("remind me to drink water roz 6 baje", "every day", "18:00")
        self.check("6 baje paani peene ki roz yaad dilana", "every day", "18:00", "paani peene")
        self.check("remind me every morning at 7 to stretch", "every day", "07:00", "stretch")
        self.check("remind me every night at 12 to lock up", "every day", "00:00", "lock up")

    def test_weekdays(self):
        self.check("remind me every weekday at 9 to drink water", "every weekday", "09:00")
        self.check("remind me on weekdays at 9:30 am to drink water", "every weekday", "09:30")
        self.check("remind me every Monday to Friday at 9 to drink water", "every weekday", "09:00")
        self.check("remind me at 9 every Monday to Friday to drink water", "every weekday", "09:00")
        self.check("remind me Monday to Friday at 9 to drink water", "every weekday", "09:00")
        self.check("remind me every Monday at 9 to drink water", "every monday", "09:00")
        self.check("remind me on Mondays at 9 to drink water", "every monday", "09:00")
        self.check("remind me to drink water at 9 every Tuesday and Thursday",
                   "every tuesday and thursday", "09:00")
        self.check("remind me every Monday, Wednesday and Friday at 9 to drink water",
                   "every monday, wednesday and friday", "09:00")
        self.check("remind me every Friday night at 12 to drink water", "every saturday", "00:00")

    def test_spoken_clock_times(self):
        for said, at in (("at noon", "12:00"), ("at 12 noon", "12:00"), ("at midnight", "00:00"),
                         ("at half past 6", "18:30"), ("at half past six", "18:30"),
                         ("at half past 6 in the morning", "06:30"),
                         ("at quarter to 9", "08:45"), ("at a quarter to nine", "08:45"),
                         ("at quarter to 9 pm", "20:45"), ("at quarter past 10", "10:15"),
                         ("at quarter to 12 am", "23:45"), ("at quarter to 12 pm", "11:45"),
                         ("at quarter to 1", "12:45"), ("at half past 12", "12:30")):
            self.check(f"remind me every day {said} to drink water", "every day", at)
            self.check(f"remind me to drink water every day {said}", "every day", at)
        self.check("roz saade 6 baje paani peene ki yaad dilana", "every day", "18:30",
                   "paani peene")
        self.check("remind me every Friday at midnight to drink water", "every saturday", "00:00")
        self.check("remind me every Friday night at quarter to 12 to drink water",
                   "every friday", "23:45")
        self.assertIsNone(timers.match("remind me every day at 9 to eat at noon"))

    def test_its_own_words_are_read_back(self):
        for mask in range(1, 128):
            days = frozenset(d for d in range(7) if mask >> d & 1)
            self.assertEqual(timers._days_of(timers._days_text(days)), days)

    def test_other_repeats_are_never_set_once(self):
        for text in ("remind me every other Tuesday at 6 to water the plants",
                     "remind me to water the plants every other day at 6",
                     "remind me at 6 every other day to water the plants",
                     "remind me every 2 hours to drink water",
                     "remind me every two days at 6 to drink water",
                     "remind me every hour to drink water",
                     "remind me every month at 6 to pay rent",
                     "remind me to pay rent at 6 on the 1st of every month",
                     "remind me at 6 to pay rent every month",
                     "remind me every first Monday at 9 to pay rent",
                     "remind me weekly at 6 to call home", "remind me at 6 to call home weekly",
                     "remind me at 6 to call home twice a week",
                     "remind me every weekend at 6 to call home",
                     "remind me at 6 har hafte to call home",
                     "remind me every day at 9 and 6 to take the tablets",
                     "remind me every day at 9 to take the tablets and at 6",
                     "remind me every day at 10 to 6 to leave",
                     "remind me every day at 6 to drink water and at 9 to sleep",
                     "remind me every day at 6 except Sunday to drink water",
                     "remind me every day at 6 until Friday to drink water",
                     "remind me every day at 6 for 5 days to drink water",
                     "remind me every day at 6 for five days to drink water",
                     "remind me every day at 6 to take the tablets for five days",
                     "remind me every day from Monday at 6 to drink water",
                     "remind me tomorrow at 6 to practise every day",
                     "remind me every day to drink water",
                     "remind me on weekends at 10 to call home",
                     "remind me at 10 to call home on weekends",
                     "remind me on alternate days at 6 to water the plants",
                     "remind me at 6 to water the plants on alternate days",
                     "remind me nightly at 10 to lock up", "remind me at 10 to lock up nightly",
                     "remind me every 2nd Tuesday at 6 to water the plants",
                     "remind me at 6 to water the plants every 3rd day",
                     "remind me Tuesdays at 6 to water the plants",
                     "set a reminder on my tasks to drink water every day at 6",
                     "every other day at 6 remind me to drink water"):
            with self.subTest(text):
                got = timers.match(text) or timers.asks(text)
                self.assertIsNone(got)

    def test_single_ones_stay_single(self):
        for text, at, what in (
                ("remind me at 6 to call mom", "18:00", "call mom"),
                ("remind me at 6 to send the daily report", "18:00", "send the daily report"),
                ("remind me to attend the daily at 6", "18:00", "attend the daily"),
                ("remind me at 6 to send the weekly report", "18:00", "send the weekly report"),
                ("remind me to call Roz at 6", "18:00", "call roz"),
                ("remind me at 6 to call Roz", "18:00", "call roz"),
                ("remind me to pay Roz at 6", "18:00", "pay roz"),
                ("remind me at 6 to pay Roz", "18:00", "pay roz"),
                ("remind me at 6 to check the nightly build", "18:00", "check the nightly build"),
                ("remind me at 6 to check every room", "18:00", "check every room"),
                ("remind me at 6 to thank everyone", "18:00", "thank everyone")):
            with self.subTest(text):
                self.assertEqual(timers.match(text),
                                 ("timer", {"op": "remind", "at": at, "text": what}))
        self.assertEqual(timers.match("remind me on Friday at 6 to call mom")[0], "add_task")


class Runs(Repeat):
    def test_box_and_list_say_it_repeats(self):
        self.assertEqual(self.run_plan("remind me every day at 6 to drink water"),
                         "Every day at 6:00 pm: drink water (next: today).")
        self.assertEqual(self.run_plan("remind me every Monday and Thursday at 9 to stretch"),
                         "Every Monday and Thursday at 9:00 am: stretch (next: Mon 28 Dec).")
        self.assertEqual(self.run_plan("check my reminders"),
                         "Every day at 6:00 pm: drink water (next: today).\n"
                         "Every Monday and Thursday at 9:00 am: stretch (next: Mon 28 Dec).")
        self.assertEqual(self.run_plan("show my daily reminders"),
                         "Every day at 6:00 pm: drink water (next: today).")

    def test_none_skipped_none_double(self):
        self.clock.t += 0.6                  # not on a whole second
        self.run_plan("remind me every day at 6 to drink water")
        tid = timers.active()[0]["id"]
        for day in (25, 26, 27, 28):
            self.assertEqual(self.next(), ts(day, 18))
            self.assertEqual(self.at(ts(day, 18) - 0.1), [])
            late = 14 * (day - 24)           # a box that came late never moves the next one
            self.assertEqual(self.at(ts(day, 18, 0, late)), ["Reminder: drink water (6:00 pm)."])
            self.assertEqual(self.at(ts(day, 18, 1)), [])
        self.assertEqual(timers.active()[0]["id"], tid)

    def test_time_gone_today_starts_tomorrow(self):
        self.clock.t = ts(25, 18)
        self.assertEqual(self.run_plan("remind me every day at 6 to drink water"),
                         "Every day at 6:00 pm: drink water (next: tomorrow).")
        self.assertEqual(self.next(), ts(26, 18))
        self.assertEqual(self.at(ts(25, 18, 0, 5)), [])

    def test_weekday_over_the_weekend(self):
        self.clock.t = ts(25, 8)
        self.run_plan("remind me every weekday at 9 to stand up")
        self.assertEqual(len(self.at(ts(25, 9))), 1)
        self.assertEqual(self.next(), ts(28, 9))
        self.assertEqual(self.at(ts(26, 9)) + self.at(ts(27, 9)), [])
        self.assertEqual(len(self.at(ts(28, 9))), 1)
        self.assertEqual(self.next(), ts(29, 9))

    def test_a_week_ahead(self):
        self.clock.t = ts(25, 9, 1)
        self.run_plan("remind me every Friday at 9 am to stand up")
        self.assertEqual(self.next(), datetime(2027, 1, 1, 9, tzinfo=IST).timestamp())

    def test_midnight(self):
        self.run_plan("remind me every night at 12 to lock up")
        self.assertEqual(self.next(), ts(26, 0))
        self.assertEqual(len(self.at(ts(26, 0))), 1)
        self.assertEqual(self.next(), ts(27, 0))

    def test_restart(self):
        self.run_plan("remind me every day at 6 to drink water")
        self.restart()
        self.assertEqual(self.next(), ts(25, 18))
        self.at(ts(25, 18))
        self.restart()
        self.assertEqual(self.next(), ts(26, 18))
        self.assertEqual(self.at(ts(25, 18, 1)), [])

    def test_missed_while_off_shows_once_then_goes_on(self):
        self.run_plan("remind me every day at 6 to drink water")
        self.clock.t = ts(28, 10)            # three missed
        self.restart()
        self.restart()                       # and a second start doesn't repeat it
        self.assertEqual(self.at(ts(28, 10)), [
            "While I was off, your reminder to drink water was due yesterday at 6:00 pm."])
        self.assertEqual(self.next(), ts(28, 18))
        self.restart()
        self.assertEqual(self.at(ts(28, 10, 1)), [])
        self.assertEqual(len(self.at(ts(28, 18))), 1)

    def test_asleep_over_the_time(self):
        self.run_plan("remind me every day at 6 to drink water")
        self.assertEqual(self.at(ts(27, 20)), [
            "Reminder: drink water (6:00 pm). It ended at 6:00 pm, 2 hours ago."])
        self.assertEqual(self.next(), ts(28, 18))
        self.assertEqual(self.at(ts(27, 20, 1)), [])

    def test_sleep_over_midnight(self):
        self.run_plan("remind me every day at 11:59 pm to lock up")
        self.assertEqual(self.at(ts(26, 0, 10)), [
            "Reminder: lock up (11:59 pm). It ended at 11:59 pm, 11 minutes ago."])
        self.assertEqual(self.next(), ts(26, 23, 59))
        self.assertEqual(self.at(ts(26, 0, 11)), [])

    def test_a_clock_that_jumped_ahead_and_back(self):
        for again in (False, True):
            with self.subTest(restart=again):
                timers.cancel("daily", every=True)
                self.clock.t = ts(25, 11, 50)
                self.run_plan("remind me every day at 6 to drink water")
                self.at(datetime(2027, 6, 1, 12, tzinfo=IST).timestamp())
                self.clock.t = ts(25, 12)
                if again:
                    self.restart()
                self.assertEqual(self.at(ts(25, 12)), [])
                self.assertEqual(self.next(), ts(25, 18))
                self.assertEqual(json.loads(timers.FILE.read_text(encoding="utf-8"))
                                 ["timers"][0]["end"], ts(25, 18))

    def test_two_at_the_same_minute(self):
        self.run_plan("remind me every day at 6 to drink water")
        self.run_plan("remind me every weekday at 6 to stretch")
        both = ["Reminder: drink water (6:00 pm).\nReminder: stretch (6:00 pm)."]
        self.assertEqual(self.at(ts(25, 18)), both)
        self.assertEqual([t["end"] for t in timers.active()], [ts(26, 18), ts(28, 18)])
        self.assertEqual(self.at(ts(26, 18)), ["Reminder: drink water (6:00 pm)."])
        self.at(ts(27, 18))
        self.restart()
        self.assertEqual(sorted(self.at(ts(28, 18))[0].splitlines()), both[0].splitlines())

    def test_never_twice_the_same_day_after_a_restart(self):
        self.run_plan("remind me every day at 6 to drink water")
        self.assertEqual(len(self.at(ts(25, 18))), 1)
        for t in (ts(25, 18), ts(25, 18, 0, 1), ts(25, 17, 59, 58), ts(25, 20), ts(25, 23, 59)):
            self.clock.t = t                 # also with the PC clock set back a little
            self.restart()
            self.assertEqual(self.at(t), [])
            self.assertEqual(self.next(), ts(26, 18))
        self.restart()
        self.assertEqual(len(self.at(ts(26, 18))), 1)

    def test_a_restart_while_the_box_waits_for_a_game(self):
        self.run_plan("remind me every day at 6 to drink water")
        self.hooks.gaming = True
        self.assertEqual(self.at(ts(25, 18)), [])
        self.clock.t = ts(25, 18, 1)
        self.restart()
        self.hooks.gaming = False
        self.assertEqual(self.at(ts(25, 18, 1)), ["Reminder: drink water (6:00 pm)."])
        self.restart()
        self.assertEqual(self.at(ts(25, 18, 2)), [])

    def test_the_pc_time_zone(self):
        timers.enable(clock=self.clock, hooks=self.hooks)      # no fixed zone, as in the app
        self.run_plan("remind me every day at 6 to drink water")
        self.assertEqual(datetime.fromtimestamp(self.next()).strftime("%H:%M:%S"), "18:00:00")


class Cancel(Repeat):
    def test_each_way_ends_the_series(self):
        for words in ("cancel the water reminder", "stop the daily reminder",
                      "cancel the reminder", "cancel the daily water reminder",
                      "cancel the 6 pm reminder", "stop reminding me to drink water",
                      "stop reminding me to drink water every day at 6",
                      "cancel the reminder to drink water every day",
                      "stop the daily reminder to drink water", "cancel the repeating reminder",
                      "roz wala reminder band karo"):
            self.clear()
            with self.subTest(words):
                self.run_plan("remind me every day at 6 to drink water")
                self.assertEqual(self.run_plan(words),
                                 "Cancelled the reminder to drink water, every day at 6:00 pm.")
                self.assertEqual(timers.active(), [])
                self.restart()
                self.assertEqual(self.at(ts(25, 18)), [])
            self.clock.t = ts(25, 11, 50)

    def test_every_reminder_is_all_of_them(self):
        for words in ("cancel every reminder", "cancel all reminders"):
            self.clear()
            with self.subTest(words):
                self.run_plan("remind me every day at 6 to drink water")
                self.run_plan(words)
                self.assertEqual(len(timers.active()), 1)

    def test_the_right_one(self):
        self.run_plan("remind me every day at 6 to drink water")
        self.run_plan("remind me every Monday at 9 to stretch")
        self.run_plan("remind me at 5 to read the daily paper")
        self.assertEqual(self.run_plan("cancel the Monday reminder"),
                         "Cancelled the reminder to stretch, every Monday at 9:00 am.")
        self.assertIn("drink water", self.run_plan("stop the daily reminder"))
        self.assertEqual([t["text"] for t in timers.active()], ["read the daily paper"])

    def test_two_daily_ones_he_says_which(self):
        self.run_plan("remind me every day at 6 to drink water")
        self.run_plan("remind me every day at 9 to stretch")
        self.assertIn("Say which one", self.run_plan("stop the daily reminder"))
        self.assertEqual(len(timers.active()), 2)

    def test_plural_cancels_all_that_match_and_names_them(self):
        for words in ("cancel the daily reminders", "cancel all my daily reminders",
                      "stop my every day reminders", "roz wale reminders band karo"):
            with self.subTest(words):
                self.clear()
                self.run_plan("remind me every day at 6 to drink water")
                self.run_plan("remind me every day at 9 pm to stretch")
                self.run_plan("remind me every Monday at 9 to run")
                self.run_plan("remind me at 5 to send the daily report")
                self.assertEqual(self.run_plan(words),
                                 "Cancelled 2 reminders: drink water (every day at 6:00 pm), "
                                 "stretch (every day at 9:00 pm).")
                self.assertEqual([t["text"] for t in timers.active()],
                                 ["send the daily report", "run"])
        self.assertEqual(self.run_plan("cancel the Monday reminders"),
                         "Cancelled the reminder to run, every Monday at 9:00 am.")
        self.assertEqual(self.run_plan("cancel the daily reminders"), "No timer called daily.")
        self.assertEqual(len(timers.active()), 1)
        self.assertIsNone(timers.match("cancel the water reminders"))      # as before: Claude

    STAY = " The daily ones stay: say 'cancel the daily reminders' to end those too."

    def test_a_series_is_no_timer(self):
        """Review 2026-12-25: "stop everything" and "stop the timer" deleted the daily one."""
        self.run_plan("remind me every day at 6 to drink water")
        for words in ("stop everything", "turn off everything", "cancel all", "how much time is left"):
            self.assertIsNone(timers.match(words), words)
        for words in ("stop the timer", "cancel all timers", "cancel the timers", "stop the 6 pm timer",
                      "timer band karo", "cancel all timers and reminders", "cancel my reminders"):
            with self.subTest(words):
                self.run_plan(words)
                self.assertEqual(len(timers.active()), 1)
        self.assertEqual(self.run_plan("cancel the timer"), "No timers running.")
        for words in ("stop everything", "cancel all timers", "cancel the timer", "stop the timer"):
            with self.subTest(words):
                self.run_plan("set a 5 minute timer")
                self.assertTrue(self.run_plan(words).startswith("Cancelled the timer."))
                self.assertEqual([t["text"] for t in timers.active()], ["drink water"])

    def test_all_reminders_leaves_the_series_and_says_so(self):
        self.run_plan("remind me every day at 6 to drink water")
        self.assertEqual(self.run_plan("cancel all reminders"), "Nothing cancelled." + self.STAY)
        self.run_plan("remind me at 4 to call mom")
        self.assertEqual(self.run_plan("cancel all reminders"),
                         "Cancelled the reminder to call mom." + self.STAY)
        self.run_plan("remind me at 4 to call mom")
        self.run_plan("remind me at 5 to call dad")
        self.assertEqual(self.run_plan("cancel my reminders"), "Cancelled 2 reminders." + self.STAY)
        self.run_plan("remind me every Monday at 9 to run")
        self.assertEqual(self.run_plan("cancel all reminders"), "Nothing cancelled. The repeating "
                         "ones stay: say 'cancel the repeating reminders' to end those too.")
        self.assertTrue(self.run_plan("cancel the repeating reminders").startswith("Cancelled 2"))
        self.assertEqual(timers.active(), [])

    def test_a_single_one_with_the_same_words(self):
        for words in ("stop the daily reminder to drink water", "cancel the daily water reminder",
                      "cancel the reminder to drink water every day"):
            with self.subTest(words):
                self.run_plan("remind me every day at 6 to drink water")
                self.run_plan("remind me at 4 to drink water")
                self.assertIn("every day at 6:00 pm", self.run_plan(words))
                self.assertEqual([t.get("repeat") for t in timers.active()], [None])
                self.clear()
        self.run_plan("remind me every day at 6 to drink water")
        self.run_plan("remind me at 4 to drink water")
        for words in ("cancel the water reminder", "stop reminding me to drink water"):
            self.assertIn("reminder to drink water (every day at 6:00 pm). Say which one",
                          self.run_plan(words))
        self.assertEqual(len(timers.active()), 2)
        self.run_plan("cancel the 4 pm reminder")
        self.assertEqual([t.get("repeat") for t in timers.active()], ["every day"])

    def test_the_days_he_names(self):
        self.run_plan("remind me every weekday at 9 to stretch")
        self.run_plan("remind me every day at 6 to stretch")
        self.assertIn("every day at", self.run_plan("stop the daily reminder to stretch"))
        self.assertEqual([t["repeat"] for t in timers.active()], ["every weekday"])

    def test_put_back_still_repeats(self):
        self.run_plan("remind me every day at 6 to drink water")
        was = timers.active()
        timers.cancel_id(was[0]["id"])
        timers.put_back(was)
        self.at(ts(25, 18))
        self.assertEqual(self.next(), ts(26, 18))


class Files(Repeat):
    OLD = {"id": "a1", "kind": "reminder", "name": "", "text": "call mom", "seconds": 60,
           "start": ts(25, 11), "end": ts(25, 18)}

    def load(self, **more):
        timers.FILE.write_text(json.dumps({"timers": [dict(self.OLD, **more)], "pending": []}),
                               encoding="utf-8")
        self.restart()

    def test_an_old_file(self):
        self.load()
        self.assertEqual(timers.active(), [self.OLD])
        self.at(ts(25, 18))
        self.assertEqual(timers.active(), [])

    def test_a_broken_repeat_rings_once(self):
        for bad in ({"repeat": "every day"}, {"repeat": "every blue moon", "at": "18:00"},
                    {"repeat": 7, "at": "18:00"}, {"repeat": "every day", "at": "25:00"},
                    {"repeat": None, "at": None}, {"repeat": ["every day"], "at": 18}):
            with self.subTest(bad):
                self.load(**bad)
                self.assertEqual(timers.active(), [self.OLD])

    def test_what_an_older_jarvis_reads(self):
        # It takes these keys, with these types, and ignores the rest.
        self.run_plan("remind me every day at 6 to drink water")
        t = json.loads(timers.FILE.read_text(encoding="utf-8"))["timers"][0]
        for key, kind in (("id", str), ("kind", str), ("name", str), ("text", str),
                          ("seconds", int), ("start", float), ("end", float)):
            self.assertIsInstance(t[key], kind)

    def test_a_repeat_that_plan_cannot_read_is_refused(self):
        from jarvis.tools import ToolError
        for args in ({"repeat": "every 2 hours", "at": "18:00"}, {"repeat": "every day"}):
            with self.assertRaises(ToolError):
                timers.plan("timer", {"op": "remind", "text": "drink water", **args})


class ControlMode(Repeat):
    def test_the_instant_lane_sets_the_series(self):
        """Control mode's own way for timers knows no repeat: it would ring once."""
        import inspect
        from unittest import mock

        from jarvis import control_talk
        owner = next(c for _, c in inspect.getmembers(control_talk, inspect.isclass)
                     if "_instant" in vars(c) and "_timer" in vars(c))
        for words, own in (("remind me every weekday at 9 to stand up", False),
                           ("remind me at 6 to call mom", True)):
            with self.subTest(words):
                me = mock.MagicMock()
                me._timer.side_effect = lambda *a: None
                me.control.hold_step.return_value = me.app._starts_media.return_value = False
                me.app._plan_for = lambda name, args, *a, **k: timers.plan(name, args)
                me.app._run_plan.side_effect = lambda plan, *a, **k: plan.run()
                with mock.patch.object(control_talk.Old, "_allowed_all", lambda n, a, s: a):
                    owner._instant(me, words, timers.match(words), {}, {"gen": 1})
                self.assertEqual(me._timer.called, own)
                self.assertEqual([t.get("repeat") for t in timers.active()],
                                 [] if own else ["every weekday"])
                self.clear()
        for words in ("cancel the daily reminders", "stop the daily reminder"):
            # Its own cancel took every reminder for the first, and found none for the second.
            with self.subTest(words):
                self.run_plan("remind me every day at 6 to drink water")
                self.run_plan("remind me at 6 to call mom")
                owner._instant(me, words, timers.match(words), {}, {"gen": 1})
                self.assertEqual([t["text"] for t in timers.active()], ["call mom"])
                self.clear()


class ControlCancel(WBase):
    """Control mode's own cancel: a daily one goes only when he names it or says reminder."""
    WORLD = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Gmail", "front": True}],
             "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "Inbox",
                       "showing": True}],
             "timers": [{"minutes": 10, "name": "pasta", "text": ""},
                        {"minutes": 200, "name": "", "text": "call the bank"},
                        {"minutes": 300, "name": "", "text": "drink water", "repeat": "every day",
                         "at": "18:00"}]}

    def off(self, words, args, only_series=False):
        self.make(self.WORLD)
        if only_series:
            self.pc.timers_list = self.pc.timers_list[2:]
        got = self.do("timer", {"do": "cancel", **args}, words)
        return [t["name"] or t["text"] for t in self.pc.timers_list], got

    def test_it_stays(self):
        for words in ("stop everything", "cancel all timers", "stop the timer", "cancel all reminders"):
            for args in ({}, {"all": True}, {"name": "drink water"}):
                for only in (True, False):
                    with self.subTest(words, args=args, only=only):
                        self.assertIn("drink water", self.off(words, args, only)[0])
        self.assertIn("cancel the daily reminders", self.off("cancel all reminders", {"all": True})[1].text)

    def test_it_goes(self):
        for words, args in (("cancel the water reminder", {"name": "water"}),
                            ("stop the daily reminder", {"name": "daily"}),
                            ("cancel the daily reminders", {"all": True}),
                            ("stop reminding me to drink water", {"name": "drink water"}),
                            ("cancel that", {"name": "drink water"})):
            with self.subTest(words):
                self.assertEqual(self.off(words, args)[0], ["pasta", "call the bank"])
        self.assertEqual(self.off("cancel the reminder", {}, True)[0], [])


class Hunt(Repeat):
    """The phrase hunt of 25 Dec 2026: each of these did something else than he said."""

    def runs(self, text):
        self.clear()
        got = timers.match(text)
        self.assertIsNotNone(got, text)
        said = timers.plan(*got).run()
        self.assertTrue(timers.active(), said)
        t = timers.active()[0]
        return datetime.fromtimestamp(t["end"], IST).strftime("%d %H:%M"), t["name"] or t["text"]

    def test_the_right_time_and_words(self):
        for text, want in {
                "Set a timer for quarter of an hour.": ("25 12:05", ""),
                "Set a timer for three quarters of an hour.": ("25 12:35", ""),
                "Remind me in a quarter of an hour to stretch.": ("25 12:05", "stretch"),
                "Remind me in an hour and a half to eat.": ("25 13:20", "eat"),
                "Remind me in an hour and 15 minutes to eat.": ("25 13:05", "eat"),
                "Remind me in 10 minutes from now to eat.": ("25 12:00", "eat"),
                "Remind me in 10 minutes time to eat.": ("25 12:00", "eat"),
                "Remind me at 2 at night to sleep.": ("26 02:00", "sleep"),
                "Remind me at 10 at night to sleep.": ("25 22:00", "sleep"),
                "Remind me at 6 pm sharp to leave.": ("25 18:00", "leave"),
                "Remind me every day at 6 pm sharp to run.": ("25 18:00", "run"),
                "Set a reminder at 6 pm called call mom.": ("25 18:00", "call mom"),
                "Remind me at 6 not to eat.": ("25 18:00", "not to eat"),
                "Remind me at 5 in the evening to call mom and dad.": ("25 17:00", "call mom and dad")}.items():
            with self.subTest(text):
                self.assertEqual(self.runs(text), want)

    def test_one_o_clock_at_night(self):
        for now, text, want in ((ts(25, 23, 40), "Remind me at 1 to sleep.", "26 01:00"),
                                (ts(26, 0, 30), "Remind me at 2 to sleep.", "26 02:00"),
                                (ts(26, 0, 30), "Remind me at 2 pm to eat.", "26 14:00"),
                                (ts(26, 0, 30), "Remind me at 6 to run.", "26 18:00"),
                                (ts(25, 11, 50), "Remind me at 1 to eat.", "25 13:00")):
            with self.subTest(text, now=now):
                self.clock.t = now
                self.assertEqual(self.runs(text)[0], want)

    def test_two_times_or_no_words_go_to_claude(self):
        for text in ("Remind me at 10 past 6 to call mom.", "Remind me at 10 minutes past 6 to call mom.",
                     "Remind me at 5 minutes to 6 to leave.", "Remind me every day at 10 past 6 to run.",
                     "Remind me at 6 or 7 to call mom.", "Remind me in an hour or two to eat.",
                     "Remind me at 6 instead of 5 to call mom.", "Remind me at 6 not 7 to call mom.",
                     "Remind me at 6 and at 9 to take medicine.", "Remind me at 6 pm.",
                     "Remind me at 5 in the evening.", "Remind me at 6 to call mom and at 7 to call dad.",
                     "Remind me to call mom at 6 and dad at 7.",
                     "Remind me in 10 minutes and again in 20 minutes to stretch.",
                     "Remind me to stretch in 10 minutes and again in 20 minutes.",
                     "Remind me in 10 minutes, 20 minutes and 30 minutes to stretch.",
                     "Set a timer for 5 minutes, 10 minutes and 15 minutes.",
                     "Set a timer for 5 minutes and 10 minutes.", "Set a 10 minute timer for tomorrow.",
                     "Remind me tomorrow at 9 and 6 to take medicine.", "Remind me on the 1st and 15th to pay.",
                     "Remind me on Monday and Thursday at 9 to run.",
                     "Remind me tomorrow at 9 to call mom and at 5 to call dad.",
                     "Remind me two days before Friday to submit the form.",
                     "Remind me an hour before the match tomorrow.", "Remind me every 1st at 9 to pay rent.",
                     "Remind me what is on Friday.", "Remind me what we did at 6.",
                     "Remind me how to cook in 10 minutes."):
            with self.subTest(text):
                self.assertIsNone(timers.match(text))

    def test_another_day_keeps_its_time(self):
        for text, title, when in (
                ("Remind me tomorrow at quarter past 6 to call the bank.", "Call the bank", "tomorrow at 6:15"),
                ("Remind me at quarter past 6 tomorrow to call the bank.", "Call the bank", "at 6:15 tomorrow"),
                ("Remind me to call mom at quarter past 6 tomorrow.", "Call mom", "at 6:15 tomorrow"),
                ("Remind me tomorrow to call the bank at 9.", "Call the bank", "tomorrow at 9"),
                ("Remind me the day after tomorrow at 9 to call.", "Call", "day after tomorrow at 9"),
                ("Remind me tomorrow at midnight to sleep.", "Sleep", "tomorrow at midnight")):
            with self.subTest(text):
                self.assertEqual(timers.match(text), ("add_task", {"title": title, "when": when}))

    def test_cancel_never_the_one_he_keeps(self):
        timers.add(600, "pasta")
        timers.add(900, "rice")
        for text in ("Cancel all except the pasta timer.", "Cancel everything but the pasta timer.",
                     "Cancel the pasta and rice timer.", "Cancel the reminder for tomorrow."):
            with self.subTest(text):
                self.assertIsNone(timers.match(text))
        self.assertEqual(timers.match("Saare timer band karo."), ("timer", {"op": "cancel", "all": True}))
        self.assertEqual(timers.match("Cancel the reminder for 6 pm."),
                         ("timer", {"op": "cancel", "at": "6:00 pm", "kind": "reminder"}))
        timers.add(1200, "mac and cheese")
        self.assertEqual(timers.match("Cancel the mac and cheese timer."),
                         ("timer", {"op": "cancel", "name": "mac and cheese"}))

    def test_the_evening_reminder_is_not_the_morning_one(self):
        timers.add(0, kind="reminder", text="stretch", repeat="every day", at="07:00")
        self.assertIn("No timer called evening", timers.plan(*timers.match("Cancel my evening reminder.")).run())
        self.assertEqual(len(timers.active()), 1)
        timers.plan(*timers.match("Cancel my morning reminder.")).run()
        self.assertEqual(timers.active(), [])

    def test_time_left_on_the_timer(self):
        for text in ("How much time is left on the timer?", "How much time is left on my timers?",
                     "How long is left on the reminder?", "Show me the timer.", "Show me my reminders."):
            with self.subTest(text):
                self.assertEqual(timers.match(text), ("timer", {"op": "left"}))


class ControlWords(unittest.TestCase):
    """jarvis.control_timer, same hunt."""
    NOW = datetime(2026, 12, 25, 11, 50)

    def test_weeks_and_dates(self):
        for words, day in (("Remind me in 2 weeks at 9", (2027, 1, 8)), ("Remind me in one week at 9", (2027, 1, 1)),
                           ("do hafte baad yaad dilana 9 baje", (2027, 1, 8)),
                           ("Remind me a week from Monday at 9", (2027, 1, 4)),
                           ("Remind me on 31/12 at 9", (2026, 12, 31)), ("Remind me in 2 days at 9", (2026, 12, 27))):
            with self.subTest(words):
                self.assertEqual(control_timer.due([words], "09:00", self.NOW), (datetime(*day, 9), ""))
        for words in ("Remind me this weekend at 9", "Remind me in a couple of weeks at 9",
                      "Remind me at the end of the month at 9"):
            with self.subTest(words):
                self.assertEqual(control_timer.due([words], "09:00", self.NOW), (None, "Which day should I remind you?"))
        self.assertEqual(control_timer.due(["Remind me at 6 to plan the weekend"], "18:00", self.NOW,
                                           "plan the weekend"), (None, ""))

    def test_all_but_one(self):
        recs = [{"id": str(i), "kind": k, "name": n, "text": t, "label": n or t} for i, (k, n, t) in enumerate(
            (("timer", "pasta", ""), ("timer", "rice", ""), ("reminder", "", "keep milk out")))]
        for words in ("Cancel all timers except pasta", "Cancel all but the pasta timer",
                      "Keep the pasta timer and cancel the rest", "Saare timer band karo pasta chhod ke"):
            with self.subTest(words):
                got, why, _ = control_timer.meant(recs, "", True, [words])
                self.assertEqual(([r["name"] for r in got], why), (["rice"], ""))
        self.assertEqual(control_timer.meant(recs[:1], "", True, ["Cancel all except pasta"])[0], [])
        self.assertEqual(control_timer.meant(recs, "keep milk out", False, ["Cancel the reminder to keep milk out"])[0],
                         recs[2:])


if __name__ == "__main__":
    unittest.main()
