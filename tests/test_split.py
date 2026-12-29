"""jarvis.split: finding the parts of one request (design note), and words that wait for an
end never running now. Fakes only: a fake habit lane, fake plans, a fake brain; never real
windows, media, network, Claude or data/ files."""
import sys
import threading
import unittest
from unittest import mock

from jarvis import commands, split
from jarvis.tools import Plan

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
        a._quick_lane = mock.Mock(side_effect=fake_habit)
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


class ReviewFixesTest(unittest.TestCase):
    """The 2026-11-22 review: typing parts, lead words and titles."""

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
        with mock.patch.object(extras, "_on", True):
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

    def test_a_no_in_the_second_hearing(self):
        for pair in (("Close popcorn.", "Please don't close popcorn."),
                     ("Please don't close popcorn.", "Close popcorn."),
                     ("Open Netflix and close popcorn when it ends.",
                      "Don't open Netflix and close popcorn when it ends.")):
            ran, _ = self.run_it(*pair)
            self.assertFalse([n for n, _ in ran if n in ("phone_scene", "open_app")], pair)

    def test_later_in_one_hearing_only_is_not_split(self):
        ran, asked = self.run_it("Pause Spotify and open Netflix.",
                                 "Pause Spotify and open Netflix later.")
        self.assertEqual((ran, len(asked)), ([("answer", {"text": "Hm."})] if ran else [], 1))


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


if __name__ == "__main__":
    unittest.main()
