"""Faults found in the feature modules on 25 Dec 2026: times (timers, the Guardian's words, history
after midnight), a routine that calls itself, study mode over a restart, and the Telegram link (a long
reply, an update that comes twice, a tap that comes late). Fake clocks, fake hooks, temp files."""
import shutil
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from jarvis import guardian, history, routines, timers
from jarvis import telegram_link as tg

IST = timezone(timedelta(hours=5, minutes=30))


class Clock:
    def __init__(self, *when):
        self.set(*when)

    def set(self, *when):
        self.t = datetime(*when, tzinfo=IST).timestamp()

    def __call__(self):
        return self.t


class Hooks:
    def __init__(self):
        self.shown, self.ran = [], []

    def show(self, text, **kw):
        self.shown.append(text)

    show_until_input = show

    def is_gaming(self):
        return False

    busy = is_gaming

    def decide(self, text):
        return "open_app", {"name": text}, "Opening"

    def run_command(self, text, source="routine", **kw):
        """As the app does it: the modules' own phrases first, then the rest."""
        self.ran.append(text)
        if len(self.ran) > 30:
            raise AssertionError("the routine keeps calling itself")
        got = routines.match(text)
        return routines.plan(*got).run() if got else "Done"


class TimeBase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.files = timers.FILE, routines.FILE
        timers.FILE, routines.FILE = self.dir / "timers.json", self.dir / "routines.json"
        self.clock, self.hooks = Clock(2026, 12, 31, 14, 0), Hooks()
        self.start()

    def start(self):
        """Jarvis starts (again): both modules read their files."""
        timers.enable(clock=self.clock, tz=IST, hooks=self.hooks)
        routines.enable(hooks=self.hooks, clock=self.clock, pause_media=lambda kind: [],
                        front_title=lambda: "")

    def tearDown(self):
        routines.disable()
        timers.disable()
        timers.FILE, routines.FILE = self.files
        shutil.rmtree(self.dir, ignore_errors=True)

    def ends(self, said):
        """(when it ends, its words) of the timer the words set, or None for no timer."""
        got = timers.match(said)
        if not got or got[0] != "timer":
            return None
        timers._timers.clear()
        timers.plan(*got).run()
        t = timers.active()
        return (datetime.fromtimestamp(t[0]["end"], IST).strftime("%d %H:%M"), t[0]["text"]) if t else "none"


class ReminderWords(TimeBase):
    def test_every_clock_time_with_a_space_is_the_same_as_with_a_colon(self):
        for h in range(1, 13):
            for m in (5, 10, 30, 45, 59):
                for form in ("remind me at {} to call mom", "remind me to call mom at {}",
                             "remind me at {} pm to call mom"):
                    with self.subTest(form=form, h=h, m=m):
                        self.assertEqual(self.ends(form.format(f"{h} {m:02d}")),
                                         self.ends(form.format(f"{h}:{m:02d}")))

    def test_what_is_left_of_a_time_never_becomes_the_words(self):
        for said in ("remind me at 10 to 6 to call mom", "remind me in an hour and a quarter to call mom",
                     "remind me in 1 hour 30 to call mom", "remind me at 4 and 6 to call mom",
                     "remind me at 7 10 minutes before the call"):
            with self.subTest(said):
                self.assertIsNone(self.ends(said))

    def test_a_number_that_belongs_to_the_words_stays(self):
        self.assertEqual(self.ends("remind me in 20 minutes about 2 pm meeting"), ("31 14:20", "2 pm meeting"))
        self.assertEqual(self.ends("remind me in 20 minutes to 3d print it"), ("31 14:20", "3d print it"))

    def test_twelve_after_noon_is_midnight(self):
        self.clock.set(2026, 12, 31, 22, 10)
        self.assertEqual(self.ends("remind me at 12 to sleep"), ("01 00:00", "sleep"))
        self.assertEqual(self.ends("remind me at 12:30 to sleep"), ("01 00:30", "sleep"))
        self.assertEqual(self.ends("remind me at 0:15 to sleep"), ("01 00:15", "sleep"))
        self.assertEqual(self.ends("remind me at 12 pm to eat"), "none")          # said so: it has passed
        self.clock.set(2026, 12, 31, 9, 0)
        self.assertEqual(self.ends("remind me at 12 to eat"), ("31 12:00", "eat"))

    def test_noon_and_today_at_twelve_are_never_midnight(self):
        for said in ("remind me at 12 noon to eat lunch", "remind me today at 12 to eat lunch",
                     "remind me at 12 today to eat lunch", "remind me to eat lunch at 12 today"):
            with self.subTest(said):
                self.assertEqual(self.ends(said), "none")          # 14:00: it has passed
        self.clock.set(2026, 12, 31, 9, 0)
        self.assertEqual(self.ends("remind me at 12 noon to eat lunch"), ("31 12:00", "eat lunch"))

    def test_a_number_before_the_time_is_never_its_hour(self):
        self.assertIsNone(self.ends("remind me to watch episode 5 10 pm"))

    def test_half_a_day_is_no_other_day(self):
        self.assertNotEqual((timers.match("remind me in half a day to call mom") or ("",))[0], "add_task")

    def test_another_day_is_never_set_for_today(self):
        now = timers.now_dt()
        for said, due in (("remind me to pay rent on 5 may at 6 pm", "2027-05-05T18:00"),
                          ("remind me to pay rent on may 5 at 6", "2027-05-05T18:00"),
                          ("remind me on may 5 at 6 to pay rent", "2027-05-05T18:00"),
                          ("remind me to pay rent on march 5 at 6", "2027-03-05T18:00"),
                          ("remind me to pay rent in four days at 6", "2027-01-04T18:00"),
                          ("remind me in four days to pay rent", "2027-01-04")):
            with self.subTest(said):
                name, args = timers.match(said)
                self.assertEqual((name, args["title"]), ("add_task", "Pay rent"))
                self.assertTrue(guardian.resolve_when(args["when"], now)[0].startswith(due))

    def test_point_five(self):
        self.assertEqual(timers.match("set a timer for .5 hours"), ("timer", {"op": "set", "seconds": 1800}))

    def test_another_timers_letters_are_not_its_name(self):
        timers.add(300, "tea")
        self.assertEqual(timers.plan(*timers.match("cancel the steak timer")).run(), "No timer called steak.")
        self.assertEqual(timers.plan(*timers.match("cancel the green tea timer")).run(), "Cancelled the tea timer.")


    def test_cancelling_reminders_leaves_the_timers(self):
        def go(said):
            return timers.plan(*timers.match(said)).run()
        for said, left, answer in (("cancel all my reminders", ["pasta"], "Cancelled 2 reminders."),
                                   ("cancel the reminder to call mom", ["pasta", ""], "Cancelled the reminder to call mom."),
                                   ("cancel all timers", [], "Cancelled 3 timers.")):
            with self.subTest(said):
                timers._timers.clear()
                timers.add(600, "pasta")
                go("remind me in 20 minutes to call mom")
                go("remind me in 30 minutes to water the plants")
                self.assertEqual(go(said), answer)
                self.assertEqual([t["name"] for t in timers.active()], left)
        timers._timers.clear()
        timers.add(600, "pasta")
        go("remind me in 20 minutes to call mom")
        self.assertEqual(go("cancel the reminder"), "Cancelled the reminder to call mom.")
        go("cancel the pasta timer")
        go("set a 35 minute reminder")                       # a plain countdown, called a reminder
        self.assertEqual(go("cancel the reminder"), "Cancelled the timer.")


class GuardianLengths(unittest.TestCase):
    def test_a_length_counts_in_full(self):
        now = datetime(2026, 12, 31, 23, 0, tzinfo=IST)
        for words, minutes in (("in an hour and a half", 90), ("in 1 hour 30 minutes", 90),
                               ("in two and a half hours", 150), ("after 2 hours and 15 minutes", 135),
                               ("in twenty five minutes", 25), ("in 1.5 hours", 90), ("in half an hour", 30),
                               ("in 45 minutes", 45), ("in a couple of hours", 120)):
            with self.subTest(words):
                due, _, ok = guardian.resolve_when(words, now)
                self.assertTrue(ok)
                self.assertEqual(datetime.fromisoformat(due), now + timedelta(minutes=minutes))


class HistoryAfterMidnight(unittest.TestCase):
    def test_this_evening_said_after_midnight(self):
        now = datetime(2027, 1, 1, 0, 30).timestamp()
        for words in ("tonight", "this evening"):
            a, b = history.time_range(words, now)
            self.assertEqual((a, b), (datetime(2026, 12, 31, 17, 0).timestamp(), now))

    def test_no_time_words_give_a_range_that_ends_before_it_starts(self):
        for hour in range(24):
            now = datetime(2027, 1, 1, hour, 20).timestamp()
            for words in ("tonight", "this evening", "last night", "today", "yesterday", "just now", "2 hours ago"):
                a, b = history.time_range(words, now)
                if words in ("tonight", "this evening") and 5 <= hour < 17:
                    continue                     # it hasn't come yet
                self.assertLess(a, b, (words, hour))


class Routines(TimeBase):
    def save(self, name, *steps):
        routines._store["routines"][name] = {"steps": list(steps), "made": ""}
        routines._save()

    def test_a_step_that_reads_like_the_routines_own_name_runs_once(self):
        self.save("notion", "launch notion", "pause the music")
        out = routines.plan(*routines.match("notion")).run()
        self.assertEqual(self.hooks.ran, ["launch notion", "pause the music"])
        self.assertEqual(out, "Notion:\n1. Launch notion: Done.\n2. Pause the music: Done.")
        self.assertEqual(routines.match("run notion"), ("routine", {"op": "run", "name": "notion"}))

    def test_a_length_is_one_step(self):
        self.assertEqual(routines.split_steps("set a timer for 1 hour and 30 minutes, pause spotify"),
                         ["set a timer for 1 hour and 30 minutes", "pause spotify"])
        self.assertEqual(routines.split_steps("set a timer for an hour and a half and pause spotify"),
                         ["set a timer for an hour and a half", "pause spotify"])
        self.assertEqual(routines.split_steps("pause the music and 10 minute timer"),
                         ["pause the music", "10 minute timer"])

    def test_study_mode_goes_on_over_a_restart(self):
        routines.study_start(50)
        self.clock.t += 600
        routines.stop()
        self.start()
        routines.start(self.hooks)
        self.assertEqual(routines.study_start(50), "Study mode is already on: 40 minutes left.")
        self.assertEqual(routines.study_stop(), "Study mode off after 10 minutes.")
        self.assertEqual(timers.active(), [])

    def test_goodnight_after_midnight_shows_the_morning_that_comes(self):
        def slot(d, h):
            s = datetime(2027, 1, d, h, 0, tzinfo=IST)
            return {"start": s.isoformat(), "end": (s + timedelta(hours=1)).isoformat()}
        state = {"tasks": [{"title": "Gym", "status": "open", "slot": slot(1, 7)},
                           {"title": "Notes", "status": "open", "slot": slot(2, 8)}]}
        with mock.patch.object(guardian, "enabled", return_value=True), \
                mock.patch.object(guardian, "fetch_state", return_value=(state, "")):
            self.assertEqual(routines._tomorrow_event(datetime(2027, 1, 1, 0, 30, tzinfo=IST)),
                             "Today first: Gym at 7:00 am.")
            self.assertEqual(routines._tomorrow_event(datetime(2027, 1, 1, 23, 0, tzinfo=IST)),
                             "Tomorrow first: Notes at 8:00 am.")


class Telegram(unittest.TestCase):
    CHAT = 777

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        p = mock.patch.object(tg, "FILE", self.dir / "telegram.json")
        p.start()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(p.stop)
        self.now, self.t, self.away = [1_800_000_000.0], [1000.0], [True]
        self.ran, self.done = [], threading.Event()
        tg.enable({}, now=lambda: self.now[0], clock=lambda: self.t[0], is_away=lambda: self.away[0])
        tg._save({"chat_id": self.CHAT})

    def tearDown(self):
        tg.stop()
        while not tg._outbox.empty():
            tg._outbox.get_nowait()

    def poll(self, *batches):
        """The poll loop over these answers of getUpdates ((seconds later, updates)), then stop."""
        todo = list(batches)

        def call(method, params, timeout, which="api"):
            if params.get("offset") == -1:
                return []
            self.offsets.append(params["offset"])
            if not todo:
                tg._stop.set()
                return []
            later, got = todo.pop(0)
            self.now[0] += later
            return got
        self.offsets = []
        hooks = mock.Mock(last_remote=None)
        hooks.run_command = lambda text, **kw: self.ran.append(text) or "ok"
        tg._st["hooks"] = hooks
        tg._stop.clear()
        with mock.patch.object(tg, "_api_call", side_effect=call):
            tg._poll_loop()

    def msg(self, uid, text):
        return {"update_id": uid, "message": {"chat": {"id": self.CHAT, "type": "private"}, "text": text,
                                              "date": int(self.now[0])}}

    def tap(self, uid):
        return {"update_id": uid, "callback_query": {"id": "q", "data": "b:r0", "from": {"id": self.CHAT},
                                                     "message": {"chat": {"id": self.CHAT}}}}

    def test_an_update_that_comes_twice_runs_once(self):
        m = self.msg(50, "next song")
        self.poll((1, [m]), (1, [m]), (1, [m, self.msg(51, "pause")]))
        self.assertEqual(self.ran, ["next song", "pause"])

    def test_ids_that_start_again_lower_run_once_and_move_on(self):
        # After a quiet week Telegram may number from a new, lower place.
        low = self.msg(7, "pause")
        self.poll((1, [self.msg(900, "next song")]), (1, [low]), (1, [low]), (1, []))
        self.assertEqual(self.ran, ["next song", "pause"])
        self.assertEqual(self.offsets[2], 8)

    def test_a_tap_from_before_the_pc_slept_does_nothing(self):
        buttons = mock.Mock(resolve=lambda data: "next song", options=lambda out: None, after=lambda *a: None)
        with mock.patch.object(tg, "_buttons", return_value=buttons):
            self.poll((25, [self.tap(1)]), (3600, [self.tap(2)]), (25, [self.tap(3)]))
        self.assertEqual(self.ran, ["next song", "next song"])
        side = [p.get("text") for m, p in tg._st["side"] if m == "answerCallbackQuery"]
        self.assertEqual([bool(x) for x in side], [False, True, False])

    def test_a_long_reply_fits_telegrams_count(self):
        def units(s):
            return len(s.encode("utf-16-le")) // 2
        for text in ("\U0001F600" * 5000, "a" * 9001, "word " * 2000, ("line of text \U0001F3B5\n") * 700, "", "ok"):
            parts = tg._chunks(text)
            self.assertTrue(all(units(p) <= 4096 for p in parts))
            self.assertEqual("".join(parts), text)
            if text:
                self.assertTrue(all(p.strip() for p in parts))
        parts = tg._chunks("line of text\n" * 700)
        self.assertTrue(all(p.endswith("\n") for p in parts))              # cut between lines

    def test_the_same_box_text_is_sent_again_later(self):
        tg._st["hooks"] = Hooks()
        with mock.patch.object(tg, "running", return_value=True):
            self.assertTrue(tg.forward("Timer is done (10 minutes)."))
            self.assertFalse(tg.forward("Timer is done (10 minutes)."))
            self.t[0] += 600
            self.assertTrue(tg.forward("Timer is done (10 minutes)."))


if __name__ == "__main__":
    unittest.main()
