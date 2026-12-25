"""jarvis.routines: making, checking, saving, running and editing routines; the built-in
I'm leaving / study mode / goodnight; away mode. Fake clock, fake hooks, fake media,
front window and Guardian, temp files: never the real box, media, volume or data/."""
import json
import shutil
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from jarvis import routines, timers
from jarvis.tools import Confirm, Question

IST = timezone(timedelta(hours=5, minutes=30))
START = datetime(2026, 11, 20, 20, 0, 0, tzinfo=IST).timestamp()

# What the real app's decide gives (labels copied from tools.py's Plans).
DECIDE = {
    "pause spotify": ("media", {"action": "pause", "app": "spotify"}, "Pause  ·  Spotify"),
    "open netflix": ("open_app", {"name": "Netflix"}, "Opening Netflix"),
    "set netflix volume to 40": ("volume", {"app": "netflix", "level": 40}, "Volume 40%"),
    "dim the lights": ("lights", {"level": 20}, "Lights 20%"),
    "close the youtube tab": ("close_tab", {"query": "youtube"}, "Close tab  ·  YouTube"),
    "open outlook": ("open_app", {"name": "Outlook"}, "Opening Outlook"),
    "open google tasks": ("open_app", {"name": "Google Tasks"}, "Opening Google Tasks"),
    "dance a jig": ("answer", {"text": "I can't dance."}, "Answer"),
}


class Clock:
    def __init__(self, t=START):
        self.t = t

    def __call__(self):
        return self.t

    def add(self, s):
        self.t += s


class Hooks:
    def __init__(self):
        self.ran = []           # (text, source)
        self.shown = []         # (text, status, color)
        self.results = {}       # step -> result (str or a callable giving one)
        self.resumed = []

    def decide(self, text):
        if text not in DECIDE:
            raise RuntimeError("I couldn't work that out")
        return DECIDE[text]

    def run_command(self, text, source="voice"):
        self.ran.append((text, source))
        r = self.results.get(text, "Done")
        return r() if callable(r) else r

    def show(self, text, status="Jarvis", error=False, color=None, hold_s=None):
        self.shown.append((text, status, color))

    def show_until_input(self, text, status="Jarvis", color=None):
        self.shown.append((text, status, color))

    def is_gaming(self):
        return False

    def busy(self):
        return False


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self._files = (timers.FILE, routines.FILE)
        timers.FILE = self.dir / "timers.json"
        routines.FILE = self.dir / "routines.json"
        self.clock = Clock()
        self.hooks = Hooks()
        self.paused = []
        self.front = [""]
        timers.enable(clock=self.clock, tz=IST, hooks=self.hooks)
        self.enable()

    def enable(self, **cfg):
        routines.enable(cfg, hooks=self.hooks, clock=self.clock,
                        pause_media=self._pause, front_title=lambda: self.front[0],
                        next_event=lambda: "Next block: Valuation notes, 21:00–22:00.",
                        tomorrow_event=lambda: "Tomorrow first: Gym at 7:00 am.")

    def _pause(self, kind):
        self.paused.append(kind)
        return ["Spotify (Artist - Song)"] if kind == "all" else ["YouTube in Brave (Talk)"]

    def tearDown(self):
        routines.disable()
        timers.disable()
        timers.FILE, routines.FILE = self._files
        shutil.rmtree(self.dir, ignore_errors=True)

    def do(self, text, alt=None):
        got = routines.match(text, alt)
        self.assertIsNotNone(got, text)
        return routines.plan(*got).run()

    def make_movie_time(self):
        q = self.do("When I say movie time, pause Spotify, open Netflix and set Netflix "
                    "volume to 40.")
        self.assertIsInstance(q, Question)
        self.assertEqual(self.do("save it"), "Saved. Say 'movie time' to run it.")


class Making(Base):
    def test_test_run_then_save(self):
        q = self.do("When I say movie time, pause Spotify, open Netflix and set Netflix "
                    "volume to 40.")
        self.assertEqual(q.text, "Movie time will:\n1. Pause spotify.\n2. Open netflix.\n"
                                 "3. Set netflix volume to 40.\nSay 'save it' to keep it.")
        self.assertTrue(routines.waiting())
        self.assertEqual(self.hooks.ran, [])                  # nothing ran
        self.assertEqual(self.do("save it"), "Saved. Say 'movie time' to run it.")
        saved = json.loads(routines.FILE.read_text(encoding="utf-8"))
        self.assertEqual(saved["routines"]["movie time"]["steps"],
                         ["pause spotify", "open netflix", "set netflix volume to 40"])
        self.assertFalse(routines.waiting())

    def test_other_forms(self):
        got = routines.match("make a routine called work mode: open Outlook and then open "
                             "Google Tasks")
        self.assertEqual(got, ("routine", {"op": "create", "name": "work mode",
                                           "steps": ["open outlook", "open google tasks"]}))
        got = routines.match("create a routine named work mode that does open outlook, "
                             "open google tasks")
        self.assertEqual(got[1]["steps"], ["open outlook", "open google tasks"])
        got = routines.match("whenever I say work mode do open outlook then open google tasks")
        self.assertEqual(got[1]["name"], "work mode")

    def test_no_drops_it(self):
        self.do("When I say movie time, pause Spotify, open Netflix.")
        self.assertEqual(routines.answer("no"), ("routine", {"op": "answer", "yes": False}))
        self.assertEqual(routines.plan("routine", {"op": "answer", "yes": False}).run(),
                         "Didn't save movie time.")
        self.assertEqual(routines.names(), [])

    def test_another_command_drops_it_and_runs(self):
        # 2026-12-25: "close popcorn" was taken for a "no" and never done.
        for text in ("close popcorn", "what's the weather"):
            self.do("When I say movie time, pause Spotify, open Netflix.")
            self.assertIsNone(routines.answer(text), text)
            self.assertFalse(routines.waiting())
            self.assertIsNone(routines.answer("save it"))
            self.assertEqual(routines.names(), [])

    def test_terminate_drops_it(self):
        from test_screen_tiers import make_app
        self.do("When I say movie time, pause Spotify, open Netflix.")
        a, _ = make_app()
        a.memory, a._flash = mock.Mock(data={}), mock.Mock()
        a._stopped("terminate", {})
        self.assertFalse(routines.waiting())

    def app_says(self, text, pending=None):
        """The app's own way to a decision, up to where it would run something."""
        from jarvis import extras, whenends
        from test_screen_tiers import make_app
        a, _ = make_app()
        a.memory, a._flash, a._extras_on = mock.Mock(data={}), mock.Mock(), lambda: True
        a._followup_on = lambda: False
        a._plan_for = mock.Mock(side_effect=lambda n, args: self.fail_plan(n, args))
        entry = {}
        self.planned = []
        with mock.patch.object(extras, "_on", True), \
                mock.patch.object(extras, "modules", return_value=[routines, timers, whenends]), \
                mock.patch("jarvis.fastlane.enabled", lambda: False), mock.patch("jarvis.split.voice", lambda *a, **k: None):
            a._decide_and_act(text, 0, pending, entry, {"strong": True})
        return entry

    def fail_plan(self, name, args):
        from jarvis.tools import ToolError
        self.planned.append((name, args))
        raise ToolError("not in a test")

    def ask_delete(self):
        self.do("When I say movie time, pause Spotify, open Netflix.")
        self.do("save it")
        routines.plan("routine", {"op": "delete", "name": "movie time"}).run()
        self.assertTrue(routines.waiting())
        return {"question": "Delete the movie time routine?", "request": "delete movie time",
                "at": time.monotonic()}

    def test_no_to_the_question_closes_it(self):
        # "Okay, I'll leave it", and a "yes" to another question deleted it (review, 2026-12-25).
        for text in ("no", "never mind"):
            entry = self.app_says(text, self.ask_delete())
            self.assertEqual(entry["tool"], "answer_cancel")
            self.assertFalse(routines.waiting(), text)

    def test_any_other_command_closes_it(self):
        self.ask_delete()                          # an answer to a later question of another lane
        with mock.patch("jarvis.answers.fill", return_value=("netflix_open", {"title": "Dune"})):
            self.app_says("Dune", {"question": "Which show?", "request": "open netflix", "fill": {"x": 1},
                                   "at": time.monotonic()})
        self.assertFalse(routines.waiting())

    def warning(self):
        from jarvis import whenends
        w = whenends.Watch(mock.Mock(app="Brave", title="E1", status="Playing", pos=0, length=0),
                           "popcorn", "", whenends.WORLD.now())
        w.phase, w.seen = "due", whenends.WORLD.now()     # the listening box covers it
        for p in (mock.patch.object(whenends, "_on", True), mock.patch.object(whenends, "_watch", w)):
            p.start()
            self.addCleanup(p.stop)

    def test_cancel_that_to_the_warning_with_an_older_question_open(self):
        for text in ("cancel that", "no", "never mind"):
            question = self.ask_delete()
            self.warning()
            for pending in (question, dict(question, question="Which show?"), None):
                self.app_says(text, pending)
                self.assertEqual(self.planned, [("ends_off", {"op": "cancel"})], (text, pending))
                self.assertFalse(routines.waiting())

    def test_never_mind_to_a_question_while_a_switch_off_only_waits(self):
        from jarvis import whenends
        question = self.ask_delete()
        self.warning()
        whenends._watch.phase, whenends._watch.seen = "watching", None
        with mock.patch.object(whenends.WORLD, "last_was_ours", lambda: True):
            self.assertEqual(self.app_says("cancel that", question)["tool"], "answer_cancel")

    def test_late_answer_doesnt_count(self):
        self.do("When I say movie time, pause Spotify, open Netflix.")
        self.clock.add(61)
        self.assertFalse(routines.waiting())
        self.assertIsNone(routines.match("save it"))
        self.assertIsNone(routines.answer("save it"))

    def test_undecidable_step_not_saved(self):
        r = self.do("When I say party, pause Spotify, dance a jig and bake a cake.")
        self.assertEqual(r, "I didn't save party:\nStep 2, 'dance a jig': I can't dance.\n"
                            "Step 3, 'bake a cake': I couldn't work that out.\n"
                            "Say the routine again with that step changed.")
        self.assertFalse(routines.waiting())

    def test_hard_tier_step_refused(self):
        r = self.do("When I say clean up, pause Spotify and delete my downloads folder.")
        self.assertIn("Step 2, 'delete my downloads folder': that's something I never do "
                      "(delete).", r)
        self.assertEqual(routines.names(), [])

    def test_names_taken(self):
        self.assertIn("taken", self.do("When I say goodnight, pause Spotify."))
        self.assertIn("taken", self.do("When I say pause, open Netflix."))

    def test_too_many_steps(self):
        r = self.do("when I say big, open netflix, open netflix, open netflix, open netflix, "
                    "open netflix, open netflix, open netflix, open netflix, open netflix")
        self.assertEqual(r, "A routine can have up to 8 steps; that was 9.")

    def test_name_only_asks_for_steps(self):
        self.assertIn("Tell me the steps", self.do("make a routine called movie time"))


class Hunt(Base):
    def test_a_step_is_no_part_of_the_name(self):
        """No comma after the name: "open Notion" went into it and only the rest ran (2026-12-25)."""
        self.assertIsNone(routines.match("When I say work mode open Notion, Spotify and Chrome."))
        self.assertEqual(routines.match("When I say work mode, open Notion, Spotify and Chrome.")[1]["name"], "work mode")


class Running(Base):
    def test_run_in_order(self):
        self.make_movie_time()
        self.hooks.results = {"pause spotify": "Paused Spotify."}
        for text in ("movie time", "start movie time", "run the movie time routine"):
            self.hooks.ran.clear()
            r = self.do(text)
            self.assertEqual(self.hooks.ran, [("pause spotify", "routine"),
                                              ("open netflix", "routine"),
                                              ("set netflix volume to 40", "routine")])
        self.assertEqual(r, "Movie time:\n1. Pause spotify: Paused Spotify.\n"
                            "2. Open netflix: Done.\n3. Set netflix volume to 40: Done.")

    def test_easier_step_needs_allowed(self):
        self.make_movie_time()
        self.do("add close the youtube tab to movie time")
        done = []
        self.hooks.results = {"close the youtube tab": lambda: Confirm(
            "Close the YouTube tab?", lambda: done.append(1) or "Closed it.")}
        r = self.do("movie time")
        self.assertIn("4. Close the youtube tab: not done, it needs 'allowed, allowed' "
                      "(Close the YouTube tab?). Say 'movie time, allowed allowed'", r)
        self.assertEqual(done, [])
        got = routines.match("movie time, allowed allowed")
        self.assertEqual(got, ("routine", {"op": "run", "name": "movie time",
                                           "pre_allowed": True}))
        r = routines.plan(*got).run()
        self.assertEqual(done, [1])
        self.assertIn("4. Close the youtube tab: Closed it.", r)

    def test_allowed_covers_four_steps_at_most(self):
        routines._store["routines"]["many"] = {"steps": ["open netflix"] * 5, "made": ""}
        self.hooks.results = {"open netflix": lambda: Confirm("Open?", lambda: "Opened.")}
        r = routines.plan("routine", {"op": "run", "name": "many", "pre_allowed": True}).run()
        self.assertEqual(r.count("Opened."), 4)
        self.assertIn("covers 4 steps at most", r)

    def test_question_or_refusal_stops(self):
        self.make_movie_time()
        self.hooks.results = {"open netflix": Question("Which show?")}
        r = self.do("movie time")
        self.assertIn("2. Open netflix: stopped, it asked: Which show?", r)
        self.assertEqual(len(self.hooks.ran), 2)

    def test_run_negatives(self):
        self.make_movie_time()
        for text in ["movie time was great", "it was movie time yesterday",
                     "what a movie", "I love movie time", "play movie time"]:
            self.assertIsNone(routines.match(text), text)

    def test_alt_disagrees(self):
        self.make_movie_time()
        self.assertIsNone(routines.match("movie time", alt="Movie time was fun."))
        self.assertEqual(routines.match("movie time", alt="Movie time.")[1]["op"], "run")


class Editing(Base):
    def test_add_remove_show_list(self):
        self.make_movie_time()
        self.assertEqual(self.do("add dim the lights to movie time"),
                         "Added to movie time: 4. Dim the lights.")
        self.assertEqual(self.do("what does movie time do"),
                         "Movie time does:\n1. Pause spotify.\n2. Open netflix.\n"
                         "3. Set netflix volume to 40.\n4. Dim the lights.")
        r = self.do("remove the second step from movie time")
        self.assertTrue(r.startswith("Removed 'open netflix' from movie time. Now:"))
        self.do("remove the last step from movie time")
        self.assertEqual(routines.steps_of("movie time"),
                         ["pause spotify", "set netflix volume to 40"])
        self.do("remove pause spotify from movie time")
        self.assertEqual(routines.steps_of("movie time"), ["set netflix volume to 40"])
        self.assertIn("only step", self.do("remove the first step from movie time"))
        self.assertEqual(self.do("what routines do I have"),
                         "Your routines: movie time (1 step).\n"
                         "Built in: I'm leaving, study mode, goodnight.")
        self.assertIn("Study mode starts a timer",
                      routines.plan("routine", {"op": "show", "name": "study mode"}).run())

    def test_add_bad_step(self):
        self.make_movie_time()
        self.assertIn("I didn't add 'delete my files'",
                      self.do("add delete my files to movie time"))
        self.assertEqual(len(routines.steps_of("movie time")), 3)

    def test_delete_asks_first(self):
        self.make_movie_time()
        q = self.do("delete the movie time routine")
        self.assertEqual(q, Question("Delete the movie time routine? Say yes or no."))
        self.assertEqual(self.do("no"), "Kept movie time.")
        self.assertEqual(routines.names(), ["movie time"])
        self.do("delete the movie time routine")
        self.assertEqual(self.do("keep it"), "Kept movie time.")     # keep = no here
        self.assertEqual(routines.names(), ["movie time"])
        self.do("delete the movie time routine")
        self.assertEqual(self.do("yes"), "Deleted the movie time routine.")
        self.assertEqual(routines.names(), [])
        self.assertIsNone(routines.match("movie time"))

    def test_survives_restart(self):
        self.make_movie_time()
        routines.disable()
        self.enable()
        self.assertEqual(routines.names(), ["movie time"])

    def test_edit_negatives(self):
        self.make_movie_time()
        for text in ["add milk to my shopping list", "add this song to my playlist",
                     "delete the routine", "remove the second step",
                     "what routines does he have", "save it", "yes"]:
            self.assertIsNone(routines.match(text), text)


class Leaving(Base):
    def test_leaving_and_welcome_back(self):
        changes = []
        routines.on_away(changes.append)
        r = self.do("I'm leaving")
        self.assertEqual(r, "Paused Spotify (Artist - Song).\n"
                            "Next block: Valuation notes, 21:00–22:00.\n" +
                            routines.AWAY_ON_TEXT)
        self.assertEqual(self.paused, ["all"])
        self.assertTrue(routines.is_away())
        timers.add(600, "pasta")
        self.clock.add(700)
        timers.tick()
        text = routines.input_seen()
        self.assertEqual(text, "Welcome back.\nWhile you were away, your pasta timer ended "
                               "at 8:10 pm.")
        self.assertFalse(routines.is_away())
        self.assertEqual(changes, [True, False])
        self.assertEqual(self.hooks.shown[-1], (text, "Jarvis", None))
        self.assertEqual(routines.input_seen(), "")           # not away: nothing

    def test_leaving_phrases(self):
        for text in ["I'm leaving", "I'm heading out", "going out", "I am leaving now",
                     "Hey Jarvis, I'm heading out for a bit.", "main bahar ja raha hoon",
                     "I'm leaving Jarvis"]:
            self.assertEqual(routines.match(text), ("routine", {"op": "leaving"}), text)
        self.assertEqual(routines.match("turn on away mode"), ("away", {"op": "on"}))
        for text in ["I'm leaving this for later", "he said I'm leaving", "are you leaving",
                     "I'm leaving the company next year", "she is going out"]:
            self.assertIsNone(routines.match(text), text)
        self.assertIsNone(routines.match("I'm leaving", alt="I'm leaving this for later"))


class Study(Base):
    def test_study_mode(self):
        r = self.do("study mode for 45 minutes")
        self.assertEqual(r, "Study mode on for 45 minutes (until 8:45 pm).\n"
                            "Paused YouTube in Brave (Talk).\n"
                            "I'll nudge you once if YouTube or Netflix comes up.")
        self.assertEqual(self.paused, ["videos"])
        self.assertEqual([t["kind"] for t in timers.active()], ["study"])
        self.assertFalse(routines.study_check())               # nothing in front
        self.clock.add(13 * 60)
        self.front[0] = "Funny cats - YouTube - Brave"
        self.assertTrue(routines.study_check())
        self.assertEqual(self.hooks.shown, [("Study mode: 32 minutes left.", "Study mode",
                                             "orange")])
        self.assertFalse(routines.study_check())               # one nudge only
        self.assertIn("already on", self.do("start study mode"))
        self.assertEqual(self.do("stop study mode"), "Study mode off after 13 minutes.")
        self.assertEqual(timers.active(), [])
        self.assertEqual(self.do("stop study mode"), "Study mode isn't on.")

    def test_default_length_and_playlist(self):
        routines.disable()
        self.enable(study_playlist="Deep Focus", study_volume=25)
        r = self.do("start study mode")
        self.assertIn("for 50 minutes", r)
        self.assertEqual(self.hooks.ran, [("play Deep Focus on Spotify", "routine"),
                                          ("set Spotify volume to 25", "routine")])
        routines.stop()

    def test_timer_end_ends_study(self):
        self.do("focus mode")
        self.clock.add(50 * 60)
        timers.tick()
        self.assertEqual(self.hooks.shown[-1][0],
                         "Study mode is done (50 minutes). Time for a break.")
        self.assertIsNone(routines.study_left())
        self.assertEqual(self.do("stop study mode"), "Study mode isn't on.")

    def test_cancelled_timer_ends_study(self):
        self.do("start study mode")
        timers.cancel(every=True)
        self.front[0] = "Netflix - Brave"
        self.assertFalse(routines.study_check())
        self.assertIsNone(routines.study_left())

    def test_distracting(self):
        for t in ["Funny cats - YouTube - Brave", "Netflix - Brave", "Netflix",
                  "Prime Video: Reacher - Brave", "JioHotstar - Google Chrome"]:
            self.assertTrue(routines.distracting(t), t)
        for t in ["", "Spotify Premium", "youtube.py - Visual Studio Code",
                  "Gmail - Brave", "Netflix stock falls - Reuters"]:
            self.assertFalse(routines.distracting(t), t)

    def test_watcher_thread_stops_on_shutdown(self):
        routines.disable()
        self.enable(study_check_s=0.02)
        self.do("start study mode")
        t0 = time.monotonic()
        routines.stop()
        self.assertLess(time.monotonic() - t0, 1.2)
        self.assertFalse(any(th.name == "jarvis-study" and th.is_alive()
                             for th in threading.enumerate()))

    def test_watcher_thread_nudges(self):
        routines.disable()
        self.enable(study_check_s=0.02)
        self.do("start study mode")
        self.front[0] = "Netflix - Brave"
        for _ in range(100):
            if self.hooks.shown:
                break
            time.sleep(0.01)
        self.assertEqual(self.hooks.shown[0][1:], ("Study mode", "orange"))
        routines.stop()

    def test_study_phrases(self):
        self.assertEqual(routines.match("start study mode"), ("routine", {"op": "study"}))
        self.assertEqual(routines.match("study mode for an hour"),
                         ("routine", {"op": "study", "minutes": 60}))
        self.assertEqual(routines.match("I'm done studying"), ("routine", {"op": "study_stop"}))
        for text in ["study mode is great", "I should study more", "what is study mode"]:
            self.assertIsNone(routines.match(text), text)


class Goodnight(Base):
    def test_goodnight(self):
        self.hooks.results = {"set PC volume to 20": "Volume 20% (was 45%)."}
        r = self.do("goodnight")
        self.assertEqual(r, "Goodnight.\nPaused Spotify (Artist - Song).\n"
                            "Volume 20% (was 45%).\nTomorrow first: Gym at 7:00 am.")
        self.assertEqual(self.hooks.ran, [("set PC volume to 20", "routine")])
        self.assertFalse(routines.is_away())

    def test_goodnight_phrases(self):
        for text in ["goodnight", "Good night, Jarvis.", "Hey Jarvis good night", "gn"]:
            self.assertEqual(routines.match(text), ("routine", {"op": "goodnight"}), text)
        for text in ["goodnight everyone", "good night and good luck", "say goodnight",
                     "goodnight moon"]:
            self.assertIsNone(routines.match(text), text)


class Contract(Base):
    def test_commands_examples_match(self):
        self.make_movie_time()
        routines._store["routines"]["work mode"] = {"steps": ["open outlook"], "made": ""}
        for c in routines.COMMANDS:
            for say in c["say"]:
                if say.startswith("delete the"):
                    continue          # matches, but leaves a question waiting
                self.assertIsNotNone(routines.match(say), say)
                routines._draft = None

    def test_other_actions(self):
        self.assertIsNone(routines.plan("timer", {"op": "left"}))
        self.assertEqual(routines.ACTIONS, frozenset({"routine", "away"}))

    def test_off(self):
        routines.disable()
        routines.FILE = self.dir / "off.json"
        self.assertEqual(routines.plan("routine", {"op": "list"}).run(), "Routines are off.")
        self.assertFalse((self.dir / "off.json").exists())


if __name__ == "__main__":
    unittest.main()
