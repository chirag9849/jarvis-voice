"""When a reminder or task is due, at the edges (full run 2026-12-22): a time already gone,
a day the month doesn't have, midnight. Each of these gave a time in the past or today
instead of the day he named, and a task due in the past never reminds him."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from jarvis import guardian, timers

IST = timezone(timedelta(hours=5, minutes=30))


def due(words, *now):
    return guardian.resolve_when(words, datetime(*now, tzinfo=IST))[0]


class TaskDue(unittest.TestCase):
    def test_a_weekday_whose_time_has_gone_is_next_week(self):
        self.assertEqual(due("on Friday at 5 pm", 2026, 12, 25, 20, 0)[:16], "2027-01-01T17:00")
        self.assertEqual(due("on Friday at 5 pm", 2026, 12, 25, 10, 0)[:16], "2026-12-25T17:00")
        self.assertEqual(due("today at 9 am", 2026, 12, 25, 20, 0)[:16], "2026-12-25T09:00")

    def test_a_day_this_month_doesnt_have(self):
        self.assertEqual(due("on the 30th at 5 pm", 2027, 2, 15, 10, 0)[:16], "2027-03-30T17:00")
        self.assertEqual(due("on the 30th", 2027, 1, 31, 10, 0), "2027-03-30")
        self.assertEqual(due("5th at 6", 2026, 12, 22, 20, 0)[:16], "2027-01-05T18:00")

    def test_a_date_that_isnt_there_is_not_today(self):
        for words in ("30 feb at 5 pm", "31/4 at 5 pm"):
            self.assertEqual(guardian.resolve_when(words, datetime(2026, 12, 22, 10, 0, tzinfo=IST)),
                             (None, "", False), words)

    def test_midnight_and_after(self):
        self.assertEqual(due("tonight at 12", 2026, 12, 31, 20, 0)[:16], "2027-01-01T00:00")
        self.assertEqual(due("at 12 at night", 2026, 12, 22, 20, 0)[:16], "2026-12-23T00:00")
        self.assertEqual(due("tonight at 1", 2026, 12, 22, 0, 20)[:16], "2026-12-22T01:00")
        self.assertEqual(due("tonight at 9", 2026, 12, 22, 20, 0)[:16], "2026-12-22T21:00")
        self.assertEqual(due("tomorrow at 12", 2026, 12, 22, 20, 0)[:16], "2026-12-23T12:00")


class ReminderTonight(unittest.TestCase):
    def say(self, words, *now):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(timers, "FILE", Path(tmp) / "timers.json"):
            timers.enable({}, clock=lambda: datetime(*now).timestamp())
            try:
                name, args = timers.match(words)
                return timers.plan(name, args).run()
            finally:
                timers.disable()

    def test_the_small_hours_are_this_coming_night(self):
        for words, at in (("remind me at 12 tonight to sleep", "12:00 am"),
                          ("remind me tonight at 12 to sleep", "12:00 am"),
                          ("remind me at 1 am to sleep", "1:00 am")):
            self.assertEqual(self.say(words, 2026, 12, 31, 20, 0),
                             f"Reminder set: sleep at {at}.", words)

    def test_the_wording_it_suggests_means_the_same_time(self):
        said = self.say("remind me at 6 am to run", 2026, 12, 22, 20, 0)
        self.assertIn("already passed", said)
        words = said.split("'remind me ")[1].split("'")[0]
        self.assertEqual(due(words, 2026, 12, 22, 20, 0)[:16], "2026-12-23T06:00")


if __name__ == "__main__":
    unittest.main()
