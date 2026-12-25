"""jarvis.split: one request with several parts, some local, some for Claude (design note). Fakes only: a fake habit lane, fake plans, a fake brain; never real
windows, media, network, Claude or data/ files."""
import sys
import threading
import time
import unittest
from unittest import mock

from jarvis import commands, split
from jarvis.tools import Confirm, Plan

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from test_screen_tiers import make_app  # noqa: E402

HABITS = {
    "pause spotify": ("media", {"action": "pause", "app": "spotify"}),
    "open netflix": ("open_app", {"name": "netflix"}),
    "open prime video": ("open_app", {"name": "prime video"}),
    "next": ("media", {"action": "next"}),
}


def fake_habit(text, alt=None, snap=None, entry=None, source="voice"):
    key = commands.normalize(text or "")
    hit = HABITS.get(key)
    if hit and alt and commands.normalize(alt) != key:
        return None                       # the second hearing says something else
    return hit


class World:
    """A fake app: the habit lane knows HABITS, the plans record what ran, the brain
    answers from `claude` (words -> decision) and records what it was asked."""

    def __init__(self, claude=None, slow_claude=None):
        a, mod = make_app()
        self.a, self.mod = a, mod
        self.claude = dict(claude or {})
        self.asked = []                  # (words, context, alt, time)
        self.ran = []                    # (name, args)
        self.events = []
        self.claude_started = threading.Event()
        self.local_done = threading.Event()
        self.slow_claude = slow_claude
        a.extras_on = False
        a._habit_lane = mock.Mock(side_effect=fake_habit)
        a.brain.decide.side_effect = self.decide
        a.brain.last_source = "claude"
        a.brain.last_backup = None
        a._plan_for = self.plan_for
        a._run_plan = mock.Mock(side_effect=lambda plan, *x, **k: plan.run())
        a._pace = mock.Mock(return_value=(0.0, 0.0))
        a._take_agent_report = mock.Mock()
        a._feed_second_brain = mock.Mock()
        a._ran = mock.Mock()
        a._linger = mock.Mock()
        a._resume_after = mock.Mock(return_value=False)
        self.local_wait = {}             # words -> callable run before the action

    def decide(self, text, memory, context=None, alt=None, answering=False, hindi=None,
               last=None, sure=None):
        self.asked.append((text, context, alt))
        self.events.append(("claude start", text))
        self.claude_started.set()
        if self.slow_claude:
            self.slow_claude(self)
        self.events.append(("claude end", text))
        return self.claude.get(text, ("answer", {"text": "Hm."}))

    def plan_for(self, name, args):
        if name == "answer":
            return Plan("Answer", lambda: args["text"])
        if name == "ask":
            return Plan("", lambda: None, ask=args["question"])

        def run():
            self.events.append(("run", name, dict(args)))
            hook = self.local_wait.get((name, str(args)))
            if hook:
                return hook()
            self.ran.append((name, args))
            return None
        return Plan(f"{name} {args}", run)

    def say(self, text, meta=None, pending=None):
        entry = {}
        with mock.patch.object(self.mod.time, "sleep"):
            self.a._decide_and_act(text, 0, pending, entry,
                                   dict({"strong": True}, **(meta or {})))
        return entry


class FindTest(unittest.TestCase):
    def words(self, text):
        got = split.find(text)
        return [p.words for p in got] if got else None

    def test_clear_joins_split(self):
        self.assertEqual(self.words("pause Spotify and what's the weather in Tokyo"),
                         ["pause Spotify", "what's the weather in Tokyo"])
        self.assertEqual(self.words("open Netflix and search YouTube for lofi beats"),
                         ["open Netflix", "search YouTube for lofi beats"])
        self.assertEqual(self.words("move Brave to screen one and tell me who won the match"),
                         ["move Brave to screen one", "tell me who won the match"])
        self.assertEqual(self.words("pause the music plus open YouTube"),
                         ["pause the music", "open YouTube"])
        self.assertEqual(self.words("Pause Spotify. Also, what's the weather?"),
                         ["Pause Spotify", "what's the weather?"])
        self.assertEqual(self.words("Spotify band karo aur weather kaisa hai"),
                         ["Spotify band karo", "weather kaisa hai"])
        self.assertEqual(self.words("exit full screen and play the second video"),
                         ["exit full screen", "play the second video"])
        self.assertEqual(self.words("Open the sidebar and escape video"),
                         ["Open the sidebar", "escape video"])

    def test_shift_the_windows_beside_another_action(self):
        # His word for moving windows (2026-12-25): the whole request went to Claude.
        self.assertEqual(self.words("shift everything to the third monitor and play lofi"),
                         ["shift everything to the third monitor", "play lofi"])
        self.assertEqual(self.words("pause the video and shift everything to the third monitor"),
                         ["pause the video", "shift everything to the third monitor"])
        for text in ("press control and shift", "press control shift and enter", "hold alt and shift",
                     "shift the player to the third screen and full screen"):
            self.assertIsNone(self.words(text), text)

    def test_then_joins_are_marked(self):
        got = split.find("pause Spotify and then open Netflix")
        self.assertEqual([(p.words, p.then) for p in got],
                         [("pause Spotify", False), ("open Netflix", True)])
        got = split.find("Pause the video, uske baad Netflix kholo")
        self.assertEqual([(p.words, p.then) for p in got],
                         [("Pause the video", False), ("Netflix kholo", True)])

    def test_names_and_content_with_and_are_not_split(self):
        for text in ("play Tom and Jerry", "play Fast and Furious on Netflix",
                     "type salt and pepper", "type hello and open Netflix",
                     'search "cats and open dogs" on YouTube', "play Show and Tell",
                     "play Stop and Go", "remind me to call mom and open Netflix",
                     "tell Mom I'm late and open Netflix", "watch Dr. Strange on Disney",
                     "open Netflix", "and then", "", "pause and next",
                     "pause it and next"):
            self.assertIsNone(split.find(text), text)

    def test_a_name_stays_whole_inside_a_split(self):
        self.assertEqual(self.words("play Romeo and Juliet then open Netflix"),
                         ["play Romeo and Juliet", "open Netflix"])

    def test_at_most_three_parts(self):
        self.assertIsNone(split.find("pause Spotify and open Netflix and mute and next"))
        self.assertEqual(len(split.find("pause Spotify and open Netflix and next")), 3)

    def test_the_first_part_must_be_a_request(self):
        self.assertIsNone(split.find("we pause the show and then open Netflix"))


class AllLocalTest(unittest.TestCase):
    def test_every_part_local_runs_as_steps_without_claude(self):
        w = World()
        entry = w.say("pause Spotify and open Netflix")
        w.a.brain.decide.assert_not_called()
        self.assertEqual(w.ran, [("media", {"action": "pause", "app": "spotify"}),
                                 ("open_app", {"name": "netflix"})])
        self.assertEqual(entry["source"], "split")
        self.assertEqual(entry["tool"], "steps")
        self.assertEqual(entry["split"]["local"], ["pause Spotify", "open Netflix"])
        self.assertEqual(entry["split"]["ai"], [])
        self.assertTrue(entry["outcome"].startswith("done"))

    def test_a_whole_habit_is_not_split(self):
        w = World()
        HABITS["pause spotify and open netflix"] = ("media", {"action": "pause"})
        try:
            entry = w.say("pause Spotify and open Netflix")
        finally:
            del HABITS["pause spotify and open netflix"]
        self.assertEqual(entry["source"], "habit")
        self.assertNotIn("split", entry)

    def test_off_in_config(self):
        w = World()
        w.a.cfg["split"] = {"enabled": False}
        w.say("pause Spotify and open Netflix")
        self.assertEqual(w.asked[0][0], "pause Spotify and open Netflix")


class MixedTest(unittest.TestCase):
    def test_claude_gets_only_its_part_and_starts_before_the_local_part_ends(self):
        def local_part():
            # Claude must already be thinking while the local action runs.
            w.events.append(("local sees claude", w.claude_started.wait(2.0)))
            w.ran.append(("media", "pause"))
            w.local_done.set()
            return None

        def slow(world):
            world.local_done.wait(2.0)       # still thinking while the pause runs

        w = World(claude={"what's the weather in Tokyo": ("answer", {"text": "Sunny, 21 C."})},
                  slow_claude=slow)
        w.local_wait[("media", str({"action": "pause", "app": "spotify"}))] = local_part
        entry = w.say("pause Spotify and what's the weather in Tokyo")
        self.assertEqual([a[0] for a in w.asked], ["what's the weather in Tokyo"])
        self.assertIn('"pause Spotify"', w.asked[0][1])          # the note: done locally
        self.assertIn(("local sees claude", True), w.events)
        i_claude = w.events.index(("claude start", "what's the weather in Tokyo"))
        i_local = w.events.index(("local sees claude", True))
        i_end = w.events.index(("claude end", "what's the weather in Tokyo"))
        self.assertLess(i_claude, i_local)
        self.assertLess(i_local, i_end)                          # ran meanwhile
        w.a._flash.assert_called_once()
        self.assertIn("Sunny, 21 C.", w.a._flash.call_args[0][0])
        self.assertEqual(entry["source"], "split")
        self.assertEqual(entry["split"]["ai"], ["what's the weather in Tokyo"])
        self.assertEqual(entry["split"]["local"], ["pause Spotify"])
        self.assertEqual([s["tool"] for s in entry["args"]["steps"]], ["media", "answer"])
        self.assertTrue(entry["outcome"].startswith("done"))
        w.a._feed_second_brain.assert_called_once()
        fed = w.a._feed_second_brain.call_args[0]
        self.assertEqual([s["tool"] for s in fed[2]["steps"]], ["media", "answer"])

    def test_order_kept_when_parts_depend(self):
        w = World(claude={"play the second video": ("pick_video", {"n": 2})})
        entry = w.say("pause Spotify and then play the second video")
        self.assertEqual([a[0] for a in w.asked], ["play the second video"])
        self.assertEqual(w.ran, [("media", {"action": "pause", "app": "spotify"}),
                                 ("pick_video", {"n": 2})])
        self.assertEqual(entry["split"]["claude"][0]["words"], "play the second video")

    def test_a_claude_action_first_runs_first(self):
        w = World(claude={"play lofi beats on YouTube": ("youtube_play", {"query": "lofi beats"})})
        w.say("play lofi beats on YouTube and open Netflix")
        self.assertEqual([r[0] for r in w.ran], ["youtube_play", "open_app"])

    def test_a_question_first_does_not_hold_up_the_local_part(self):
        w = World(claude={"what's the weather in Tokyo": ("answer", {"text": "Rain."})})
        entry = w.say("what's the weather in Tokyo and pause Spotify")
        self.assertEqual(w.ran, [("media", {"action": "pause", "app": "spotify"})])
        self.assertEqual([s["tool"] for s in entry["args"]["steps"]], ["media", "answer"])
        self.assertIn("Rain.", w.a._flash.call_args[0][0])

    def test_a_title_with_and_is_still_one_call(self):
        w = World(claude={"play Tom and Jerry on Netflix tonight": (
            "netflix_open", {"title": "Tom and Jerry"})})
        entry = w.say("play Tom and Jerry on Netflix tonight")
        self.assertEqual([a[0] for a in w.asked], ["play Tom and Jerry on Netflix tonight"])
        self.assertNotIn("split", entry)

    def test_each_claude_part_gets_its_own_call(self):
        w = World(claude={
            "play lofi on YouTube": ("youtube_play", {"query": "lofi"}),
            "make it full screen": ("app_control", {"app": "youtube", "action": "full_screen"})})
        w.say("pause Spotify and play lofi on YouTube and make it full screen")
        self.assertEqual(sorted(a[0] for a in w.asked),
                         ["make it full screen", "play lofi on YouTube"])
        self.assertEqual([r[0] for r in w.ran], ["media", "youtube_play", "app_control"])

    def test_claude_steps_for_its_part_run_in_place(self):
        w = World(claude={"play lofi on YouTube in full screen": (
            "steps", {"steps": [{"tool": "youtube_play", "args": {"query": "lofi"}},
                                {"tool": "app_control", "args": {"app": "youtube",
                                                                 "action": "full_screen"}}]})})
        w.say("pause Spotify and play lofi on YouTube in full screen")
        self.assertEqual([a[0] for a in w.asked], ["play lofi on YouTube in full screen"])
        self.assertEqual([r[0] for r in w.ran], ["media", "youtube_play", "app_control"])


WHOLE = "exit full screen and play the second video"


class AllClaudeTest(unittest.TestCase):
    """Design note: asked whole, Claude often did one part and dropped the
    other ("exit full screen and play the second video" -> only exit_full_screen)."""

    def test_two_claude_parts_two_calls_at_once_both_run_in_order(self):
        both = threading.Barrier(2, timeout=2.0)

        def slow(world):
            both.wait()                      # neither returns before both have started
        w = World(claude={
            "exit full screen": ("app_control", {"app": "youtube",
                                                 "action": "exit_full_screen"}),
            "play the second video": ("pick_video", {"n": 2})}, slow_claude=slow)
        entry = w.say(WHOLE)
        self.assertEqual(sorted(a[0] for a in w.asked),
                         ["exit full screen", "play the second video"])
        starts = [k for k, e in enumerate(w.events) if e[0] == "claude start"]
        ends = [k for k, e in enumerate(w.events) if e[0] == "claude end"]
        self.assertLess(max(starts), min(ends))          # both started before either ended
        self.assertEqual([r[0] for r in w.ran], ["app_control", "pick_video"])
        note = dict((a[0], a[1]) for a in w.asked)["play the second video"]
        self.assertIn('before it: "exit full screen"', note)
        self.assertIn("do NOT do them", note)
        self.assertEqual(entry["split"]["ai"], ["exit full screen", "play the second video"])
        self.assertNotIn("fallback", entry["split"])

    def test_a_part_that_makes_no_sense_alone_asks_about_the_whole_request(self):
        w = World(claude={
            "exit full screen": ("app_control", {"app": "youtube",
                                                 "action": "exit_full_screen"}),
            "play the second video": ("ask", {"question": "Which video?"}),
            WHOLE: ("pick_video", {"n": 2})})
        entry = w.say(WHOLE)
        self.assertEqual(w.asked[-1][0], WHOLE)                   # the old way, once
        self.assertIn('already did: "exit full screen"', w.asked[-1][1])
        self.assertEqual(len(w.asked), 3)
        self.assertEqual([r[0] for r in w.ran], ["app_control", "pick_video"])
        self.assertEqual(entry["split"]["fallback"]["why"], "ask")
        self.assertTrue(entry["split"]["claude"][-1]["whole"])
        self.assertIsNone(w.a._pending)

    def test_an_ignored_part_falls_back_too(self):
        w = World(claude={
            "Open the sidebar": ("ignore", {}),
            "escape video": ("app_control", {"app": "youtube", "action": "exit_full_screen"}),
            "Open the sidebar and escape video": (
                "steps", {"steps": [{"tool": "app_control", "args": {"app": "youtube",
                                                                    "action": "sidebar"}},
                                    {"tool": "app_control", "args": {
                                        "app": "youtube", "action": "exit_full_screen"}}]})})
        entry = w.say("Open the sidebar and escape video")
        # The parts are asked in parallel, so "escape video" may still be in flight when
        # the whole request goes out: check that it was asked once, not its position.
        self.assertEqual([a[0] for a in w.asked].count("Open the sidebar and escape video"), 1)
        self.assertEqual([r[1]["action"] for r in w.ran], ["sidebar", "exit_full_screen"])
        self.assertEqual(entry["split"]["fallback"]["why"], "ignore")


class StopsTest(unittest.TestCase):
    def test_a_question_stops_the_chain_and_says_what_was_left(self):
        ask = ("ask", {"question": "What should I play?"})
        w = World(claude={"play something": ask,
                          "pause Spotify and play something and open Netflix": ask})
        entry = w.say("pause Spotify and play something and open Netflix")
        self.assertEqual(w.ran, [("media", {"action": "pause", "app": "spotify"})])
        self.assertIn("What should I play?", w.a.follow_up)
        self.assertIn("Not done: open Netflix", w.a.follow_up)
        self.assertEqual(w.a._pending["request"],
                         "pause Spotify and play something and open Netflix")
        self.assertEqual(entry["split"]["dropped"], ["open Netflix"])
        self.assertEqual(entry["split"]["fallback"]["why"], "ask")

    def test_allowed_allowed_stops_the_chain(self):
        w = World(claude={"what's the time": ("answer", {"text": "Noon."})})
        w.local_wait[("media", str({"action": "pause", "app": "spotify"}))] = \
            lambda: Confirm("Pause it for everyone?", lambda: "ok")
        entry = w.say("pause Spotify and open Netflix and what's the time")
        self.assertNotIn(("open_app", {"name": "netflix"}), w.ran)
        self.assertIn("confirm", w.a._pending)
        self.assertIn("Not done: open Netflix; what's the time", w.a.follow_up)
        self.assertTrue(entry["outcome"].startswith("asked to confirm"))

    def test_allowed_allowed_in_an_all_local_chain_drops_the_rest(self):
        # Every part local: app._run_steps, which asks and drops the steps after it.
        w = World()
        w.local_wait[("media", str({"action": "pause", "app": "spotify"}))] = \
            lambda: Confirm("Pause it for everyone?", lambda: "ok")
        w.say("pause Spotify and open Netflix")
        self.assertEqual(w.ran, [])
        self.assertIn("confirm", w.a._pending)
        w.a.brain.decide.assert_not_called()

    def test_terminate_while_claude_thinks_stops_the_rest(self):
        def slow(world):
            world.a._cancel.set()            # "terminate" (or his click) meanwhile
            time.sleep(0.15)
        w = World(claude={"play lofi on YouTube": ("youtube_play", {"query": "lofi"})},
                  slow_claude=slow)
        entry = w.say("play lofi on YouTube and open Netflix")
        self.assertEqual(w.ran, [])
        self.assertEqual(entry["outcome"], "stopped")

    def test_never_after_an_unsure_wake(self):
        w = World(claude={"pause Spotify and open Netflix": ("ignore", {})})
        entry = w.say("pause Spotify and open Netflix", meta={"unsure": True})
        self.assertNotIn("split", entry)
        self.assertEqual(w.ran, [])

    def test_a_hard_request_is_never_split(self):
        w = World()
        entry = w.say("pause Spotify and delete my downloads folder")
        self.assertNotIn("split", entry)
        self.assertEqual([a[0] for a in w.asked],
                         ["pause Spotify and delete my downloads folder"])

    def test_shut_down_as_a_part_is_left_whole(self):
        w = World()
        w.say("pause Spotify and shut down")
        self.assertEqual([a[0] for a in w.asked], ["pause Spotify and shut down"])
        self.assertEqual(w.ran, [])


class AltHearingTest(unittest.TestCase):
    def test_the_second_hearing_must_split_the_same_way(self):
        w = World()
        entry = w.say("pause Spotify and open Netflix",
                      meta={"alt": "Pause Spotify, open Netflix and then mute and next"})
        self.assertEqual(entry["split"]["skipped"], "the second hearing splits differently")
        self.assertEqual([a[0] for a in w.asked], ["pause Spotify and open Netflix"])

    def test_a_part_the_second_hearing_disagrees_on_is_not_local(self):
        w = World(claude={"open Netflix": ("open_app", {"name": "netflix"})})
        entry = w.say("pause Spotify and open Netflix",
                      meta={"alt": "Pause Spotify and open Nest flicks"})
        self.assertEqual(entry["split"]["local"], ["pause Spotify"])
        self.assertEqual(entry["split"]["ai"], ["open Netflix"])
        self.assertEqual(w.asked[0][0], "open Netflix")
        self.assertEqual(w.asked[0][2], "open Nest flicks")      # Claude sees both hearings

    def second_try(self, w, failing, text, alt):
        """What app._second_try got for the step `failing`, which doesn't reach its goal."""
        from jarvis.tools import Failed
        w.local_wait[(failing[0], str(failing[1]))] = lambda: Failed("nothing found")
        w.a._second_try = mock.Mock(side_effect=lambda t, n, a, p, r, *x, **k: (n, a, p, r))
        w.say(text, meta={"alt": alt})
        w.a._second_try.assert_called_once()
        call = w.a._second_try.call_args
        return call[0][0], call[0][6]["alt"], call[1]["others"]

    def test_a_second_try_is_judged_by_its_own_part(self):
        pause, net = ("media", {"action": "pause", "app": "spotify"}), ("open_app", {"name": "netflix"})
        yt = ("youtube_play", {"query": "lofi"})
        w = World(claude={"play lofi": yt})
        self.assertEqual(self.second_try(w, yt, "pause Spotify and play lofi and open Netflix",
                                         "Pause Spotify, and play low fi, and open Netflix."),
                         ("play lofi", "play low fi", [pause, net]))
        w = World()                       # no second hearing; a local part that fails
        w.claude["play lofi"] = yt
        self.assertEqual(self.second_try(w, pause, "pause Spotify and play lofi", None),
                         ("pause Spotify", None, []))

    def test_no_second_try_when_another_part_says_not_to(self):
        from jarvis.tools import Failed
        yt = ("spotify_play", {"query": "lofi"})
        for text, alt in (("pause Spotify and never open YouTube and play lofi", None),
                          ("Spotify pause karo aur YouTube mat kholo aur lofi chalao", None),
                          ("pause Spotify and play lofi", "Pause Spotify and don't play lofi")):
            a, _mod = make_app()
            a._run_plan = mock.Mock(return_value=Failed("nothing found"))
            a._take_agent_report, a._undo_starts, a._second_try = mock.Mock(), mock.Mock(), mock.Mock()
            m = split._Mixed(a, text, 0, {}, {"alt": alt}, [], None, [])
            m._step(*yt, Plan("lofi", lambda: None), "play lofi", [])
            a._second_try.assert_not_called()
            self.assertEqual((m.notes, m.failed), (["nothing found"], 1))

    def test_both_hearings_agreeing_is_local(self):
        w = World()
        entry = w.say("pause Spotify and open Netflix",
                      meta={"alt": "Pause Spotify, and open Netflix."})
        w.a.brain.decide.assert_not_called()
        self.assertEqual(entry["split"]["local"], ["pause Spotify", "open Netflix"])


class TypedTest(unittest.TestCase):
    def test_telegram_words_ask_claude_only_for_its_part(self):
        w = World(claude={"what's the weather in Tokyo": ("answer", {"text": "Sunny."})})
        decided = w.a._decide_words("pause Spotify and what's the weather in Tokyo")
        self.assertEqual([a[0] for a in w.asked], ["what's the weather in Tokyo"])
        self.assertIn('"pause Spotify"', w.asked[0][1])
        self.assertEqual(decided, ("steps", {"steps": [
            {"tool": "media", "args": {"action": "pause", "app": "spotify"}},
            {"tool": "answer", "args": {"text": "Sunny."}}]}))
        out = w.a._run_decided(*decided, "pause Spotify and what's the weather in Tokyo",
                               "telegram")
        self.assertEqual(w.ran, [("media", {"action": "pause", "app": "spotify"})])
        self.assertEqual(out, "Sunny.")

    def test_typed_all_local_needs_no_claude(self):
        w = World()
        decided = w.a._decide_words("pause Spotify then open Netflix")
        w.a.brain.decide.assert_not_called()
        self.assertEqual([s["tool"] for s in decided[1]["steps"]], ["media", "open_app"])

    def test_typed_question_stops_at_that_part(self):
        from jarvis.tools import Question
        ask = ("ask", {"question": "What should I play?"})
        w = World(claude={"play something": ask,
                          "pause Spotify and play something and open Netflix": ask})
        decided = w.a._decide_words("pause Spotify and play something and open Netflix")
        out = w.a._run_decided(*decided, "x", "telegram")
        self.assertIsInstance(out, Question)
        self.assertEqual(w.ran, [("media", {"action": "pause", "app": "spotify"})])

    def test_typed_two_claude_parts_two_calls(self):
        w = World(claude={
            "exit full screen": ("app_control", {"app": "youtube",
                                                 "action": "exit_full_screen"}),
            "play the second video": ("pick_video", {"n": 2})})
        decided = w.a._decide_words(WHOLE)
        self.assertEqual(sorted(a[0] for a in w.asked),
                         ["exit full screen", "play the second video"])
        self.assertEqual([s["tool"] for s in decided[1]["steps"]],
                         ["app_control", "pick_video"])

    def test_typed_fallback_to_the_whole_request(self):
        w = World(claude={
            "exit full screen": ("app_control", {"app": "youtube",
                                                 "action": "exit_full_screen"}),
            "play the second video": ("ignore", {}),
            WHOLE: ("pick_video", {"n": 2})})
        decided = w.a._decide_words(WHOLE)
        self.assertEqual(w.asked[-1][0], WHOLE)
        self.assertEqual([s["tool"] for s in decided[1]["steps"]],
                         ["app_control", "pick_video"])

    def test_typed_title_with_and_is_one_call(self):
        w = World()
        w.a._decide_words("play Tom and Jerry on Netflix tonight")
        self.assertEqual([a[0] for a in w.asked], ["play Tom and Jerry on Netflix tonight"])


class ReviewFixesTest(unittest.TestCase):
    """The 2026-11-22 review: typing parts, lead words, titles, the typed wait, a part
    run twice after the fallback."""

    def words(self, text):
        got = split.find(text)
        return [(p.words, p.said) for p in got] if got else None

    def test_never_carry_a_place_into_typing(self):
        for text, first in (("open Notepad++ and type hello world", "open Notepad++"),
                            ("open Notepad and type hello world", "open Notepad"),
                            ("open Brave and type hello world", "open Brave"),
                            ("open notepad and write a poem about rain", "open notepad")):
            got = self.words(text)
            self.assertEqual(len(got), 2, text)
            self.assertEqual(got[0], (first, ""), text)
            self.assertFalse(got[1][1], text)

    def test_lead_words_still_carry_the_place(self):
        for text, said in (("can you open YouTube and play lofi beats",
                            "play lofi beats on YouTube"),
                           ("Jarvis open Prime Video and play Mockingjay",
                            "play Mockingjay on Prime Video"),
                           ("now open Spotify and play Believer", "play Believer on Spotify")):
            self.assertEqual(self.words(text), [(said, said)], text)

    def test_not_a_place(self):
        self.assertEqual(self.words("open a new tab and search for cats"),
                         [("open a new tab", ""), ("search for cats", "")])
        self.assertEqual(self.words("start the timer and play some music"),
                         [("start the timer", ""), ("play some music", "")])

    def test_titles_after_a_play_stay_whole(self):
        for text in ("play Kiss and Make Up on Spotify", "play Wake Me Up and Take Me Home",
                     "play Hit and Run on Spotify"):
            self.assertIsNone(split.find(text), text)
        self.assertEqual([w for w, _ in self.words(
            "play the song Stop and Stare and pause Netflix")],
            ["play the song Stop and Stare", "pause Netflix"])
        self.assertEqual([w for w, _ in self.words(
            "play lofi on YouTube and make it full screen")],
            ["play lofi on YouTube", "make it full screen"])
        self.assertEqual([w for w, _ in self.words(
            "search for Tom and Jerry and play the first one")],
            ["search for Tom and Jerry", "play the first one"])

    def test_after_the_fallback_a_part_never_runs_twice(self):
        exit_fs = ("app_control", {"app": "youtube", "action": "exit_full_screen"})
        w = World(claude={
            "exit full screen": exit_fs,
            "play the second video": ("ask", {"question": "Which video?"}),
            WHOLE: ("steps", {"steps": [{"tool": exit_fs[0], "args": exit_fs[1]},
                                        {"tool": "pick_video", "args": {"n": 2}}]})})
        w.say(WHOLE)
        self.assertEqual([r[0] for r in w.ran], ["app_control", "pick_video"])

    def test_typed_fallback_drops_a_step_already_decided(self):
        exit_fs = ("app_control", {"app": "youtube", "action": "exit_full_screen"})
        w = World(claude={
            "exit full screen": exit_fs,
            "play the second video": ("ignore", {}),
            WHOLE: ("steps", {"steps": [{"tool": exit_fs[0], "args": exit_fs[1]},
                                        {"tool": "pick_video", "args": {"n": 2}}]})})
        decided = w.a._decide_words(WHOLE)
        self.assertEqual([s["tool"] for s in decided[1]["steps"]],
                         ["app_control", "pick_video"])

    def test_typed_wait_has_a_limit(self):
        from jarvis.tools import ToolError
        gate = threading.Event()

        def slow(world):
            gate.wait(2.0)
        w = World(claude={"exit full screen": ("app_control", {"app": "youtube",
                                                               "action": "exit_full_screen"})},
                  slow_claude=slow)
        with mock.patch.object(split, "TYPED_WAIT_S", 0.2):
            t0 = time.monotonic()
            with self.assertRaises(ToolError):
                w.a._decide_words(WHOLE)
            self.assertLess(time.monotonic() - t0, 1.5)
        gate.set()

    def test_typed_wait_stops_on_terminate(self):
        from jarvis.tools import ToolError
        gate = threading.Event()

        def slow(world):
            world.a._cancel.set()
            gate.wait(2.0)
        w = World(slow_claude=slow)
        t0 = time.monotonic()
        with self.assertRaises(ToolError):
            w.a._decide_words(WHOLE)
        self.assertLess(time.monotonic() - t0, 1.5)
        gate.set()


class WhenItEnds(unittest.TestCase):
    """"When this ends, X and Y" is never cut into parts that run now (2026-12-25)."""
    def run_it(self, text, alt=None, claude=None):
        from jarvis import extras, phoneir, whenends
        w = World(claude)
        w.a.extras_on = True
        w.a.control, w.a.cfg["control_mode"] = None, {}
        whenends.enable({})
        phoneir.enable({})
        self.addCleanup(whenends.disable)
        self.addCleanup(phoneir.disable)
        with mock.patch.object(extras, "_on", True), \
                mock.patch.object(split, "_evidence", return_value=True):
            w.say(text, {"alt": alt} if alt else None)
        return w.ran, w.asked

    def test_nothing_in_it_runs_now(self):
        for text, alt, op in (
                ("When this ends, turn off the projector and turn off the speaker.", None, "set"),
                ("When this ends, pause Spotify and close popcorn.", None, "cant"),
                ("Pause Spotify and close popcorn when this ends.", None, "cant"),
                ("Pause Spotify and close popcorn.",
                 "Pause Spotify and close popcorn when this ends.", "cant")):
            ran, asked = self.run_it(text, alt)
            self.assertEqual([(n, a["op"]) for n, a in ran], [("ends_off", op)], text)
            self.assertEqual(asked, [])

    def test_other_words_for_a_wait(self):
        for text, op in (
                ("When this end, pause Spotify and close popcorn", "cant"),
                ("When the credits roll. Close popcorn.", "cant"),
                ("When I fall asleep. Close popcorn and turn off the speaker.", "cant"),
                ("When this is all over. Close popcorn.", "set"),
                ("Close popcorn and turn off the speaker in ten minutes", "cant"),
                ("In ten minutes close popcorn and turn off the speaker", "cant"),
                ("Turn off the speaker and close popcorn at 11", "cant"),
                ("Pause Spotify and close popcorn when the credits roll", "cant")):
            ran, asked = self.run_it(text)
            self.assertEqual([(n, a.get("op")) for n, a in ran], [("ends_off", op)], text)
            self.assertEqual(asked, [])

    def test_a_part_that_waits_keeps_them_together(self):
        for text in ("Pause Spotify and open Netflix in ten minutes",
                     "Open Netflix in 10 minutes and pause Spotify",
                     "When the match starts, open Netflix and pause Spotify",
                     "Pause Spotify and open Netflix later",
                     "Pause Spotify. When the match starts, open Netflix."):
            ran, asked = self.run_it(text)
            self.assertEqual(len(asked), 1, text)             # Claude gets it whole
            self.assertNotIn("media", [n for n, _ in ran], text)
        for text in ("When is the next match and pause Spotify",
                     "Pause Spotify and skip in ten seconds",
                     "Pause Spotify and what's the weather tomorrow",
                     "Pause Spotify and remind me in ten minutes to call"):
            self.assertFalse(split._put_off(text), text)

    def test_a_no_in_the_second_hearing(self):
        for pair in (("Close popcorn.", "Please don't close popcorn."),
                     ("Please don't close popcorn.", "Close popcorn."),
                     ("Open Netflix and close popcorn when it ends.",
                      "Don't open Netflix and close popcorn when it ends.")):
            ran, _ = self.run_it(*pair)
            self.assertFalse([n for n, _ in ran if n in ("phone_scene", "open_app")], pair)

    def test_start_something_and_switch_off_after_it(self):
        for alt in (None, "Open Netflix and close popcorn."):
            ran, _ = self.run_it("Open Netflix and close popcorn when it ends.", alt)
            self.assertEqual([n for n, _ in ran], ["open_app", "ends_off"], alt)
            self.assertEqual(ran[1][1]["op"], "set")

    def test_later_in_one_hearing_only_is_not_split(self):
        ran, asked = self.run_it("Pause Spotify and open Netflix.",
                                 "Pause Spotify and open Netflix later.")
        self.assertEqual((ran, len(asked)), ([("answer", {"text": "Hm."})] if ran else [], 1))


if __name__ == "__main__":
    unittest.main()


class PlaceTest(unittest.TestCase):
    """Design note: "Open Prime Video and play Mockingjay Part 1" was split and
    "play Mockingjay Part 1" alone went to Netflix."""

    def words(self, text):
        got = split.find(text)
        return [p.words for p in got] if got else None

    def test_the_place_is_carried(self):
        self.assertEqual(self.words("Open Prime Video and play Mockingjay Part 1."),
                         ["play Mockingjay Part 1 on Prime Video"])
        self.assertEqual(self.words("open YouTube and search lofi beats"),
                         ["search lofi beats on YouTube"])
        self.assertEqual(self.words("Open Prime Video and play Mockingjay and pause Spotify"),
                         ["play Mockingjay on Prime Video", "pause Spotify"])

    def test_not_carried(self):
        self.assertEqual(self.words("open Prime Video and what's the weather in Tokyo"),
                         ["open Prime Video", "what's the weather in Tokyo"])
        self.assertEqual(self.words("open Spotify and play Kesariya on Spotify"),
                         ["open Spotify", "play Kesariya on Spotify"])

    def test_a_search_in_the_browser_has_no_site(self):
        """25 Dec 2026: "open Brave and search X" searched for "X on Brave"."""
        self.assertEqual(self.words("Open the browser and search red kettles"),
                         ["search red kettles"])
        self.assertEqual(self.words("Open Brave and look for red kettles"),
                         ["look for red kettles"])
        self.assertEqual(self.words("Open YouTube and search red kettles"),
                         ["search red kettles on YouTube"])

    def test_two_volumes_in_one_sentence(self):
        self.assertEqual(self.words("Set Spotify volume to 30 and Netflix volume to 50"),
                         ["Set Spotify volume to 30", "Netflix volume to 50"])
        self.assertIsNone(split.find("Play Pump up the volume and volume to 11"))
        self.assertIsNone(split.find("Set the volume to 20 and Spotify is too loud"))

    def test_said_again_goes_to_the_local_lane(self):
        w = World()
        w.a.extras_on = True
        prime = ("streaming", {"site": "prime", "op": "play", "title": "Mockingjay Part 1"})
        with mock.patch("jarvis.extras.match",
                        side_effect=lambda t, a=None: prime if "on Prime Video" in t else None), \
                mock.patch("jarvis.extras.waiting", return_value=False), \
                mock.patch("jarvis.extras.enabled", return_value=True), \
                mock.patch("jarvis.fastlane.enabled", return_value=False), \
                mock.patch.object(split, "_evidence", return_value=True):
            entry = w.say("Open Prime Video and play Mockingjay Part 1.")
        self.assertEqual(w.asked, [])                    # no Claude at all
        self.assertEqual(w.ran, [prime])
        self.assertEqual(entry["split"]["said"], "play Mockingjay Part 1 on Prime Video")

    def test_a_part_asked_alone_keeps_the_site(self):
        got = split._right_site("open Prime Video then do the weather and play Mockingjay",
                                ("netflix_open", {"title": "Mockingjay"}))
        self.assertEqual(got, ("streaming", {"site": "prime", "op": "play",
                                             "title": "Mockingjay"}))
        self.assertEqual(split._right_site("play Mockingjay", ("netflix_open",
                                                               {"title": "Mockingjay"})),
                         ("netflix_open", {"title": "Mockingjay"}))
