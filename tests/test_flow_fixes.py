"""2026-11-18 probes of the brain's decisions (flow, everyday PC, media, hearing): talk
that started playback, multi-step replies turned into searches, answers and corrections
dropped, Hinglish dropped, screens taken as names, refusals, reminders, misheard names.
Everything here is offline: no Claude, no windows, no sleeps."""
import json
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import brain, cloud_brain, credit, tools
from jarvis.memory import Memory
from jarvis.tools import Plan

_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")


def setUpModule():
    _CREDIT.start()


def tearDownModule():
    _CREDIT.stop()


SCR = ("Screens (the user's numbers): 1 = right, 144 Hz; 2 = middle, 240 Hz, main; 3 = "
       "left, projector. The window in front is on screen 2.")
YT = ("Right now: Playing: YouTube in Brave (Funniest ohnepixel Clips This Year so Far... "
      "(2026)). Paused: Spotify (Post Malone - Chemical). In front: Brave (YouTube), Funniest "
      "ohnepixel Clips This Year so Far... (2026). YouTube videos open in Brave (* = the tab "
      "on screen): * Funniest ohnepixel Clips This Year so Far... (2026) | SIDEMEN FIRST TO "
      "ESCAPE THE MANSION | AI Just Crossed the Terrifying Line - Now What? " + SCR)
TABS = ("Right now: Paused: Netflix in Brave. Spotify is closed. In front: Claude, Claude. "
        "YouTube videos open in Brave (* = the tab on screen): Funniest ohnepixel Clips This "
        "Year so Far... (2026) | SIDEMEN FIRST TO ESCAPE THE MANSION | SIDEMEN MAFIA IS BACK")
NF = ("Right now: Playing: Netflix in Brave. Paused: Spotify (Don Toliver - You). In front: "
      "Brave, Netflix. No YouTube videos are open in Brave. " + SCR)
VLC = "Right now: Spotify is closed. In front: VLC (video player), Modern Family S02E05.mkv."
SIDEMEN = "SIDEMEN FIRST TO ESCAPE THE MANSION"
S = brain.sanity_check


def asked(request, question):
    return ('\nEarlier the user said: "%s". You asked: "%s". The request below is their '
            'answer; combine both and act.' % (request, question))


class TalkIsNotARequestTest(unittest.TestCase):
    """Class 1: one asking word was enough; now the words must be a request to Jarvis."""

    def test_stray_talk_never_starts_or_changes_playback(self):
        for said, tool, args, ctx in (
                ("Put the music on, we're starting the party!", "spotify_resume", {}, NF),
                ("Play it cool, man.", "media", {"action": "play", "app": "spotify"}, NF),
                ("Play it cool, man.", "spotify_play", {"query": "Play it cool"}, NF),
                ("I think the Sidemen one was better.", "youtube_play", {"query": SIDEMEN},
                 TABS),
                ("Let me just continue with this one.", "media",
                 {"action": "play", "app": "youtube"}, YT),
                ("Skip it, we don't have time.", "media", {"action": "next"}, NF),
                ("Don't forget to like and subscribe, and watch the next video.",
                 "app_control", {"app": "youtube", "action": "next"}, YT),
                ("On today's episode of Think School, we look at trains.", "youtube_play",
                 {"query": "Think School"}, YT),
                ("Let's play a game.", "media", {"action": "play"}, NF),
                ("Did you listen to the new Arijit song?", "spotify_play",
                 {"query": "Arijit Singh"}, None)):
            self.assertEqual(S(said, tool, dict(args), ctx), ("ignore", {}), said)

    def test_talk_to_others_does_nothing_else_either(self):
        self.assertEqual(S("We should search for a better flat.", "web_search",
                           {"query": "better flat"}), ("ignore", {}))
        self.assertEqual(S("Jarvis keeps pausing my video.", "ask",
                           {"question": "Should I stop pausing it?"}), ("ignore", {}))
        self.assertEqual(S("Why does Jarvis keep playing random videos?", "answer",
                           {"text": "It picks the best match."}), ("ignore", {}))
        # Pausing stays allowed (safe), and real questions still get answers.
        self.assertEqual(S("Stop, he said.", "media", {"action": "pause"})[0], "media")
        self.assertEqual(S("is it gonna rain today", "web_search", {"query": "rain"})[0],
                         "web_search")

    def test_real_requests_said_many_ways_still_play(self):
        for said, tool, args, ctx in (
                ("I want to watch the Sidemen video", "youtube_play", {"query": SIDEMEN}, YT),
                ("I wanna hear Kesariya", "spotify_play", {"query": "Kesariya"}, None),
                ("let's play some lofi", "spotify_play", {"query": "lofi"}, None),
                ("that sidemen thing, the mansion one", "youtube_play", {"query": SIDEMEN},
                 YT),
                ("can you put on some kishore kumar", "spotify_play",
                 {"query": "Kishore Kumar"}, None),
                ("yaar woh sidemen wala video chala do", "youtube_play", {"query": SIDEMEN},
                 YT),
                ("Play Netflix, that's on my browser right now.", "media",
                 {"action": "play", "app": "netflix"}, NF),
                ("On the Think School tab that we have, play the second video.", "pick_video",
                 {"n": 2, "tab": "think school"}, YT),
                ("something by arijit", "spotify_play", {"query": "Arijit Singh"}, None),
                ("Put something on.", "media", {"action": "play"}, None),
                ("Please fortify.", "media", {"action": "play", "app": "spotify"}, None)):
            self.assertEqual(S(said, tool, dict(args), ctx)[0], tool, said)

    def test_the_judgement_itself(self):
        self.assertTrue(brain.asks_jarvis("bhai koi accha sa lofi laga do", True))
        self.assertTrue(brain.asks_jarvis("uh can you like put something chill on", True))
        self.assertFalse(brain.asks_jarvis("Put it on the big screen, he said.", True))
        self.assertFalse(brain.asks_jarvis("Mom, did you see my charger?"))
        self.assertFalse(brain.asks_jarvis("The video was so funny yesterday.", True))
        self.assertTrue(brain.talks_to_others("Okay, so now we're done here"))
        self.assertFalse(brain.talks_to_others("open the tab that we have"))


class HinglishAndShortTest(unittest.TestCase):
    """Classes 5 and 13: Hinglish, one-word and misheard-"play" commands."""

    def test_hinglish_controls(self):
        for said, tool, args in (
                ("Band karo.", "media", {"action": "pause"}),
                ("Gaana band karo.", "media", {"action": "pause", "app": "spotify"}),
                ("Agla gaana.", "media", {"action": "next"}),
                ("Pichla gaana.", "media", {"action": "previous"}),
                ("Ruko.", "media", {"action": "pause"}),
                ("Rok do.", "media", {"action": "pause"}),
                ("Isko band kar do.", "media", {"action": "pause"}),
                ("Chup karo.", "media", {"action": "mute"}),
                ("Aage badhao.", "app_control", {"app": "youtube", "action": "forward"}),
                ("Thoda aage karo.", "app_control", {"app": "youtube", "action": "forward"}),
                ("YouTube ki awaaz thodi badha do.", "app_control",
                 {"app": "youtube", "action": "volume_up"}),
                ("Awaaz badhao.", "volume", {"direction": "up"})):
            self.assertEqual(S(said, tool, dict(args), YT)[0], tool, said)

    def test_misheard_play_at_the_start(self):
        for said, q in (("Place Kesariya.", "Kesariya"), ("Player Pasoori.", "Pasoori"),
                        ("Plain Brown Munde.", "Brown Munde")):
            self.assertEqual(S(said, "spotify_play", {"query": q})[0], "spotify_play", said)
        # The Hindi hearing's "प्ले" comes out as "ple".
        self.assertEqual(S("See they mout.", "spotify_play", {"query": "Seedhe Maut"},
                           alt="ple seedhe maut")[0], "spotify_play")
        # Not in the middle of talk.
        self.assertEqual(S("the place was great", "spotify_play", {"query": "great"}),
                         ("ignore", {}))


class SeveralActionsTest(unittest.TestCase):
    """Classes 2, 6, 16, 26: steps keep their own actions; the question comes last."""

    def steps(self, text, calls, ctx=YT, second=None):
        return cloud_brain.combine_steps(text, [{"tool": t, "args": a} for t, a in calls],
                                         ctx, None, False, second=second)

    def test_no_youtube_search_for_stray_words(self):
        out = self.steps("Close full screen and play the next one.",
                         [("app_control", {"app": "youtube", "action": "exit_full_screen"}),
                          ("app_control", {"app": "youtube", "action": "next"})])
        self.assertEqual(out[0], "steps")
        self.assertEqual([s["tool"] for s in out[1]["steps"]], ["app_control", "app_control"])
        out = self.steps("Pause Spotify and play the next video.",
                         [("media", {"action": "pause", "app": "spotify"}),
                          ("app_control", {"app": "youtube", "action": "next"})])
        self.assertNotIn("video", [s["tool"] for s in out[1]["steps"]])
        out = self.steps("Close full screen and play Kesariya.",
                         [("app_control", {"app": "youtube", "action": "exit_full_screen"}),
                          ("spotify_play", {"query": "Kesariya", "kind": "track"})])
        self.assertEqual(out[1]["steps"][0]["tool"], "app_control")

    def test_one_action_rewrite_keeps_only_title_words(self):
        self.assertEqual(S("can you put on that impractical jokers thing again", "app_control",
                           {"app": "youtube", "action": "previous"}, YT),
                         ("video", {"query": "impractical jokers", "vague": False}))
        for said, action in (("Play it at 2x speed.", "faster"),
                             ("play it in HD", "other"),
                             ("chala do 2x pe", "speed"),
                             ("Close full screen and play the next one.", "next"),
                             # live 23:58 (his retry)
                             ("Shift the video I'm playing on monitor to and play it at 8 "
                              "lower volume", "volume_down")):
            got = S(said, "app_control", {"app": "youtube", "action": action}, YT)
            self.assertEqual(got[0], "app_control", said)

    def test_question_last_and_the_fourth_action_said(self):
        # The probe's case: the question survives (as "video", which checks the open
        # tabs first and asks only if none matches), after the pause.
        out = self.steps("Pause the music and play a Sidemen video.",
                         [("media", {"action": "pause", "app": "spotify"}),
                          ("ask", {"question": "Which Sidemen video?"})])
        self.assertEqual(out[1]["steps"][1], {"tool": "video",
                                              "args": {"query": "sidemen", "vague": True}})
        out = self.steps("Mute it and put something on.",
                         [("ask", {"question": "What should I play?"}),
                          ("media", {"action": "mute", "app": "youtube"})])
        self.assertEqual([s["tool"] for s in out[1]["steps"]], ["media", "ask"])
        out = self.steps("Pause the video, open WhatsApp, then open Gmail and Netflix.",
                         [("media", {"action": "pause"}),
                          ("open_app", {"name": "WhatsApp"}), ("open_app", {"name": "Gmail"}),
                          ("open_app", {"name": "Netflix"})])
        tools_ = [s["tool"] for s in out[1]["steps"]]
        self.assertEqual(tools_, ["media", "open_app", "open_app", "answer"])
        self.assertIn("first 3", out[1]["steps"][-1]["args"]["text"])
        out = self.steps("Play something on Spotify, and what's the time?",
                         [("media", {"action": "play", "app": "spotify"}),
                          ("answer", {"text": "It's 11:40 PM."})], ctx=None)
        self.assertEqual([s["tool"] for s in out[1]["steps"]], ["media", "answer"])

    def test_same_action_per_hearing_is_one_request(self):
        out = self.steps("Play the sideman video", [
            ("youtube_play", {"query": SIDEMEN}), ("youtube_play", {"query": "Sideman"})],
            second="Play the Sidemen video")
        self.assertNotEqual(out[0], "steps")                    # one action, not two


class AnswersTest(unittest.TestCase):
    """Classes 3 and 15: the earlier request and the options count as said."""
    Q_SIDE = asked("Play a Sidemen video.", "Which Sidemen video? The latest one, or "
                                            "something specific?")
    Q_WHICH = asked("Play the YouTube video I was watching.", "Which one: Funniest ohnepixel "
                    "Clips This Year so Far... (2026), or SIDEMEN FIRST TO ESCAPE THE MANSION, "
                    "or SIDEMEN MAFIA IS BACK?")

    def test_the_latest_one_and_an_option_by_place(self):
        for ctx in ("Right now: Spotify is closed.", TABS):
            for said in ("The latest one.", "Latest wala.", "The newest one."):
                got = S(said, "youtube_play", {"query": "Sidemen", "newest": True},
                        ctx + self.Q_SIDE, answering=True)
                self.assertEqual(got, ("youtube_play", {"query": "Sidemen", "newest": True}),
                                 said)
        for said, title in (("The second one.", SIDEMEN), ("The last one.", "SIDEMEN MAFIA IS "
                                                                            "BACK")):
            got = S(said, "youtube_play", {"query": title}, TABS + self.Q_WHICH,
                    answering=True)
            self.assertEqual(got, ("youtube_play", {"query": title}), said)

    def test_not_answers(self):
        self.assertEqual(S("Put it on the big screen, he said.", "youtube_play",
                           {"query": "Sidemen video", "monitor": 2}, TABS + self.Q_SIDE,
                           answering=True), ("ignore", {}))
        talk = asked("Ohnepixel is so funny.", "Want me to play one of his clips?")
        self.assertEqual(S("Yeah.", "media", {"action": "play", "app": "youtube"}, YT + talk,
                           answering=True), ("ignore", {}))
        real = asked("Play Netflix.", "Which show?")
        self.assertEqual(S("Yes.", "media", {"action": "play", "app": "netflix"}, NF + real,
                           answering=True)[0], "media")
        what = asked("Put something on.", "What should I play, and where: Spotify, YouTube "
                                          "or Netflix?")
        self.assertEqual(S("Put it on, put it on!", "media", {"action": "play", "app":
                                                               "spotify"}, NF + what,
                           answering=True), ("ignore", {}))
        self.assertEqual(S("Netflix.", "media", {"action": "play", "app": "netflix"},
                           NF + what, answering=True)[0], "media")
        # The title said again and misheard again (19:58 live, "Seedhe Maut").
        again = asked("Play and see them out on Spotify.", "Which song or artist should I "
                                                           "play on Spotify?")
        self.assertEqual(S("See they want.", "spotify_play", {"query": "Seedhe Maut"},
                           NF + again, alt="See them what?", answering=True)[0],
                         "spotify_play")
        self.assertEqual(S("He joined us.", "spotify_play", {"query": "Seedhe Maut"},
                           NF + again, answering=True), ("ignore", {}))

    def test_a_seek_needs_a_direction(self):
        self.assertEqual(S("Uh yeah, the both six seconds.", "app_control",
                           {"app": "youtube", "action": "forward", "seconds": 6}, YT,
                           alt="Thank you."), ("ignore", {}))
        self.assertEqual(S("go back 30 seconds", "app_control",
                           {"app": "youtube", "action": "back", "seconds": 30}, YT)[0],
                         "app_control")


class CorrectionsTest(unittest.TestCase):
    """Class 4: right after a command, correction words accept the same kind of action."""
    LAST_VIDEO = {"tool": "video", "args": {"query": SIDEMEN}, "heard": "x", "age": 12.0}

    def test_corrections(self):
        self.assertEqual(S("No, I meant Think School.", "youtube_play",
                           {"query": "Think School"}, YT, last=self.LAST_VIDEO)[0],
                         "youtube_play")
        self.assertEqual(S("Not that one, the other one.", "youtube_play",
                           {"query": "SIDEMEN MAFIA IS BACK"}, TABS, last=self.LAST_VIDEO)[0],
                         "youtube_play")
        full = {"tool": "app_control", "args": {"action": "full_screen"}, "age": 5}
        self.assertEqual(S("Undo that.", "app_control",
                           {"app": "youtube", "action": "exit_full_screen"}, YT,
                           last=full)[0], "app_control")
        vol = {"tool": "volume", "args": {"direction": "down"}, "age": 5}
        self.assertEqual(S("Undo that.", "volume", {"direction": "up"}, YT, last=vol)[0],
                         "volume")

    def test_not_corrections(self):
        old = dict(self.LAST_VIDEO, age=200.0)                 # too long ago
        self.assertEqual(S("No, I meant Think School.", "youtube_play",
                           {"query": "Think School"}, YT, last=old), ("ignore", {}))
        vol = {"tool": "volume", "args": {"direction": "down"}, "age": 5}
        self.assertEqual(S("Undo that.", "youtube_play", {"query": "undo"}, YT, last=vol),
                         ("ignore", {}))                          # another kind of action
        self.assertEqual(S("No I meant the other one, he said.", "youtube_play",
                           {"query": "x"}, YT, last=self.LAST_VIDEO), ("ignore", {}))


class SitesAndScreensTest(unittest.TestCase):
    """Classes 8, 9, 20, 28."""

    def test_sites_without_open(self):
        for said, name in (("Check my mail.", "Gmail"), ("Any new emails?", "Gmail"),
                           ("Go to Gmail.", "Gmail"), ("Pull up ChatGPT.", "ChatGPT"),
                           ("Show me Behance.", "Behance"), ("Take me to Amazon.", "Amazon"),
                           ("Can I see my calendar?", "Calendar"), ("Gmail pe jao.", "Gmail"),
                           ("Check my tasks.", "Google Tasks"),
                           ("Search for wireless earbuds on Amazon.", "Amazon")):
            self.assertEqual(S(said, "open_app", {"name": name})[0], "open_app", said)
        self.assertEqual(S("did you see Gmail is down", "open_app", {"name": "Gmail"}),
                         ("ignore", {}))
        self.assertEqual(S("Gmail is down again", "open_app", {"name": "Gmail"}),
                         ("ignore", {}))

    def test_screens_are_where_not_what(self):
        for said, n in (("Open YouTube on the projector.", 3),
                        ("Open YouTube on my second monitor.", 2),
                        ("Open YouTube on screen 1.", 1)):
            self.assertEqual(S(said, "open_app", {"name": "YouTube", "monitor": 1}, YT),
                             ("open_app", {"name": "YouTube", "monitor": n}), said)
        self.assertEqual(S("Open Think School on YouTube on my second screen", "open_app",
                           {"name": "YouTube Think School", "monitor": 2}, YT),
                         ("youtube_open", {"query": "think school", "monitor": 2}))
        self.assertEqual(brain.youtube_target("open youtube on the big screen"), "")
        self.assertEqual(brain.youtube_target("open youtube on the 240 hertz monitor"), "")

    def test_spoken_screen_numbers_win(self):
        # 23:57 live: Claude said monitor 1 for "my second monitor".
        self.assertEqual(S("transfer my video that I'm playing on my second monitor",
                           "window", {"action": "move", "app": "Brave", "monitor": 1}, YT),
                         ("window", {"action": "move", "app": "Brave", "monitor": 2}))
        self.assertEqual(brain.screen_number("move it to monitor to"), 2)    # Whisper's "2"
        self.assertIsNone(brain.screen_number("move it to the monitor to the left"))
        self.assertEqual(brain.screen_number("on the projector", YT), 3)
        self.assertEqual(brain.screen_number("3rd screen"), 3)

    def test_a_monitor_nobody_named_is_dropped(self):
        self.assertEqual(S("Play Interstellar on Netflix", "netflix_open",
                           {"title": "Interstellar", "monitor": 3}, YT),
                         ("netflix_open", {"title": "Interstellar"}))
        self.assertEqual(S("play it on the other screen", "youtube_play",
                           {"query": "x y", "monitor": 1}, YT)[1].get("monitor"), 1)


class CantDoTest(unittest.TestCase):
    """Classes 10 and 12."""

    def test_rescue_only_for_a_switch(self):
        for said in ("Turn off my second monitor.", "Turn off the wifi.",
                     "Disconnect from the internet.", "What's my wifi password?",
                     "Increase the brightness of my main monitor."):
            self.assertEqual(S(said, "answer", {"text": "I can't do that."})[0], "answer",
                             said)
        self.assertEqual(S("wifi is so slow, switch it", "answer", {"text": "I can't."}),
                         ("wifi_connect", {"network": "?"}))
        self.assertEqual(S("sound on the monitor please", "answer", {"text": "I can't."}),
                         ("audio_output", {"device": "?"}))

    def test_retry_only_when_a_control_could_do_it(self):
        cant = {"text": "I can't do that, you'll need to do it yourself."}
        self.assertTrue(brain.refuses_doable("full screen the YouTube video", "answer", cant))
        for said in ("Set a timer for 10 minutes.", "Lock my PC.", "Remind me at 6."):
            self.assertFalse(brain.refuses_doable(said, "answer", cant), said)

    def test_this_pc_and_reminders(self):
        self.assertEqual(S("Open this PC.", "answer", {"text": "I can't open this PC."}),
                         ("open_app", {"name": "This PC"}))
        self.assertIn("this pc", tools.THIS_PC)            # tools opens Explorer's drives
        # 2026-11-19: a reminder to do something is a task through the Guardian (owner:
        # "It should be able to now that I have linked everything"); timers / alarms not.
        self.assertEqual(S("Remind me to call Mom at 6.", "remember", {"text": "Call Mom at 6"}),
                         ("add_task", {"title": "Call Mom", "when": "at 6"}))
        for said, tool, args in (
                ("Set a timer for 10 minutes.", "app_control",
                 {"app": "brave", "action": "other", "keys": "timer"}),
                ("Start a 5 minute timer.", "app_control", {"app": "brave", "action": "other"}),
                ("Wake me up at 7.", "remember", {"text": "wake up at 7"})):
            self.assertEqual(S(said, tool, dict(args)), ("answer", {"text": brain.CANT_REMIND}),
                             said)
        self.assertIn("timers and alarms: you can't", brain.SYSTEM.lower())
        self.assertIn("is a task: add_task", brain.SYSTEM.lower())


class VideoPicksTest(unittest.TestCase):
    """Classes 14, 17, 18, 19 (brain side)."""

    def test_vague_ask_checks_the_open_tabs_first(self):
        self.assertEqual(S("Play the Sideman video.", "ask",
                           {"question": "Which Sidemen video? The latest one, or something "
                                        "specific?"}, YT),
                         ("video", {"query": "sideman", "vague": True}))
        self.assertEqual(S("play a video", "ask", {"question": "Which video?"}),
                         ("ask", {"question": "Which video?"}))

    def test_vague_video_in_one_part_or_in_hindi(self):
        out = cloud_brain.combine_steps(
            "Pause Spotify and play the Sidemen video.",
            [{"tool": "media", "args": {"action": "pause", "app": "spotify"}},
             {"tool": "ask", "args": {"question": "Which Sidemen video? The latest one, or "
                                                  "something specific?"}}], YT, None, False)
        self.assertEqual(out[1]["steps"][1], {"tool": "video",
                                              "args": {"query": "sidemen", "vague": True}})
        self.assertEqual(S("Sidemen wala video chala do.", "ask",
                           {"question": "Which Sidemen video?"}, YT),
                         ("video", {"query": "sidemen", "vague": True}))
        self.assertEqual(S("Agla episode laga do.", "app_control",
                           {"app": "netflix", "action": "next"}, NF)[0], "app_control")
        # A part that names no channel stays as the model chose (bench, live 19:02).
        paused = ("Right now: Paused: YouTube in Brave (I Solved Every Board Game). YouTube "
                  "videos open in Brave (* = the tab on screen): I Solved Every Board Game")
        self.assertEqual(S("Play the YouTube video, I was watching.", "youtube_play",
                           {"query": "I Solved Every Board Game"}, paused),
                         ("media", {"action": "play", "app": "youtube"}))   # the paused one

    def test_picks_by_place(self):
        self.assertEqual(S("Dusra video chala do.", "video", {"query": "", "vague": True}, YT),
                         ("pick_video", {"n": 2}))
        self.assertEqual(S("Teesra video chala do.", "video", {"query": "teesra chala"}, YT),
                         ("pick_video", {"n": 3}))
        self.assertEqual(S("Click the third one.", "ignore", {}, YT),
                         ("pick_video", {"n": 3, "screen": True}))
        self.assertEqual(S("Play the top video from these.", "video", {"query": ""}, YT),
                         ("pick_video", {"n": 1, "screen": True}))
        self.assertEqual(S("Play the 3rd video on this least.", "youtube_play",
                           {"query": "least"}, YT), ("pick_video", {"n": 3, "screen": True}))
        self.assertEqual(S("Play the second video on the side.", "youtube_play",
                           {"query": "side"}, YT), ("pick_video", {"n": 2, "screen": True}))
        self.assertEqual(S("Play the last video on this list.", "video", {"query": ""}, YT)[0],
                         "ask")
        self.assertEqual(brain.named_page("play the second video from the top"), "")

    def test_episodes(self):
        if "next_episode" in brain.ACTION_NAMES:
            want = ("app_control", {"app": "netflix", "action": "next_episode"})
        else:
            want = ("ask", mock.ANY)
        self.assertEqual(S("Next episode.", "next_episode", {}, NF), want)
        self.assertEqual(S("Agla episode laga do.", "netflix_open", {"title": "next episode"},
                           NF), want)
        self.assertEqual(S("Continue the episode.", "next_episode", {}, VLC),
                         ("media", {"action": "play", "app": "video player"}))
        self.assertEqual(S("play the next episode", "next_episode", {}, VLC)[0],
                         "next_episode")
        self.assertIn("watch some <creator>", brain.SYSTEM)


class YouTubeNamesTest(unittest.TestCase):
    """Classes 21, 22, 23 (review of tonight's brain.py)."""

    def test_channels_need_a_name_on_youtube(self):
        for said in ("open his channel", "open the creator's channel", "open this guy's channel"):
            self.assertEqual(brain.youtube_target(said), "", said)
        self.assertEqual(S("open the general channel on Discord", "open_app",
                           {"name": "Discord"}), ("open_app", {"name": "Discord"}))
        self.assertEqual(brain.youtube_target("open the WhatsApp channel"), "")
        self.assertEqual(brain.youtube_target("open the think school channel"), "think school")

    def test_search_only_when_asked_as_a_command(self):
        for said in ("resume the video I searched", "go back to the video I searched for",
                     "open the MrBeast video I searched earlier",
                     "show me the video I was searching for",
                     "open the Sidemen video from the search results"):
            self.assertEqual(S(said, "youtube_play", {"query": "x video"}, YT)[0],
                             "youtube_play", said)
        for said in ("Change the search to Think School on this tab", "search think school",
                     "look up think school instead", "look think school up"):
            self.assertEqual(S(said, "youtube_play", {"query": "Think School"}, YT)[0],
                             "youtube_search", said)

    def test_name_ends(self):
        self.assertEqual(brain._name_in("some mrbeast"), "mrbeast")
        self.assertEqual(brain._name_in("stuff from think school"), "think school")
        self.assertEqual(brain._name_in("things school"), "things school")
        self.assertEqual(brain._name_in("one piece"), "one piece")
        self.assertEqual(brain._name_in("stranger things"), "stranger things")
        self.assertEqual(brain.youtube_target("open things school on youtube"), "things school")


class KnownNamesTest(unittest.TestCase):
    """Classes 24, 25, 27: names he said before, both hearings as equals."""

    def memory(self):
        d = tempfile.mkdtemp(dir=_TMP.name)
        return Memory(Path(d) / "memory.json")

    def test_memory_names(self):
        m = self.memory()
        self.assertTrue(m.add_name("Think School", "YouTube channel"))
        self.assertFalse(m.add_name("think school", ""))          # same name, kind kept
        self.assertEqual(m.names_for_prompt(), ["Think School (YouTube channel)"])
        for i in range(50):
            m.add_name(f"Name {i}", "x")
        self.assertEqual(len(m.known_names()), 40)
        self.assertEqual(m.known_names()[-1], "Name 49")
        self.assertFalse(m.add_name("a", "x"))
        again = Memory(m.path)
        self.assertEqual(again.known_names()[-1], "Name 49")    # kept across restarts

    def test_names_and_hearings_reach_the_model(self):
        m = self.memory()
        m.add_name("Think School", "YouTube channel")
        b = brain.Brain.__new__(brain.Brain)
        b.cfg = {"names": ["Angry Ginge"]}
        seen = {}

        def ask(prompt, text, **kw):
            seen.update(prompt=prompt, **kw)
            return "ignore", {}
        b._ask_model = ask
        b.decide("Open things school on YouTube.", m, alt="Open thinks cool on YouTube.")
        self.assertIn("Think School (YouTube channel), Angry Ginge.", seen["prompt"])
        self.assertIn("a remark that only mentions a known name is not a request",
                      seen["prompt"])
        self.assertIn('1. "Open things school on YouTube."\n2. "Open thinks cool on '
                      'YouTube."', seen["prompt"])
        self.assertEqual(seen["history"], ["Think School"])
        self.assertEqual(seen["known"], ["Think School", "Angry Ginge"])
        self.assertIn("A name with similar sounds in another hearing", brain.SYSTEM)

    def test_snap_and_pick(self):
        hist = ["Think School", "Sidemen"]
        self.assertEqual(brain.snap_name("things school", hist, hist), "think school")
        self.assertEqual(brain.snap_name("think media", hist, hist), "think media")
        self.assertEqual(brain.snap_name("sidemen reacts", hist, hist), "sidemen reacts")
        self.assertEqual(brain.snap_name("things school", [], ["Think School"]),
                         "things school")                      # only his own history
        self.assertEqual(S("Open things school on YouTube.", "open_app", {"name": "YouTube"},
                           history=hist, known=hist),
                         ("youtube_open", {"query": "think school"}))
        # Claude used web_search with site youtube for it once (hearing probe, 23:20).
        self.assertEqual(S("Open things school on YouTube.", "web_search",
                           {"query": "Think School YouTube", "site": "youtube.com"},
                           history=hist, known=hist),
                         ("youtube_open", {"query": "think school"}))
        self.assertEqual(brain.pick_hearing("Open text pool on YouTube", "Open Think School "
                                            "on YouTube", {}, hist),
                         "Open Think School on YouTube")
        self.assertEqual(brain.pick_hearing("play kesariya", "play casa area",
                                            {"query": "Kesariya"}, []), "play kesariya")

    def test_agreed_names(self):
        self.assertEqual(brain.agreed_name("Think School", "open think school",
                                           "open thinkschool"), "Think School")
        self.assertEqual(brain.agreed_name("Think School", "open things school",
                                           "open think school"), "")
        self.assertEqual(brain.agreed_name("how to make paneer tikka", "how to make paneer "
                                           "tikka", "how to make paneer tikka"), "")
        self.assertEqual(brain.agreed_name("Kesariya", "play kesariya", None), "")


def make_app(decided):
    from jarvis import app as app_mod
    a = app_mod.Jarvis.__new__(app_mod.Jarvis)
    a.cfg = {"general": {"stop_word": "terminate"}, "commands": {"mode": "model"},
             "overlay": {"hold_ms": 0}}
    a.brain = mock.Mock()
    a.brain.decide.return_value = decided
    a.tools = tools.Tools.__new__(tools.Tools)
    a.overlay = mock.Mock()
    a.memory = mock.Mock()
    a._ctx = {"done": mock.Mock(wait=lambda t: True), "text": None}
    a._cancel = threading.Event()
    a._pending = None
    a._duck = None
    a.follow_up = None
    a.dry_run = True
    return a, app_mod


class AppFlowTest(unittest.TestCase):
    """Classes 7 and 11 in app.py; the last command for corrections."""

    def test_unsure_wake_talk_gets_no_question(self):
        a, app_mod = make_app(("ask", {"question": "Want me to play one of his clips?"}))
        entry = {}
        with mock.patch.object(app_mod.time, "sleep"):
            a._decide_and_act("Ohnepixel is so funny.", 0, None, entry,
                              {"strong": True, "unsure": True})
        self.assertEqual(entry["outcome"], "ignored")
        self.assertIsNone(a.follow_up)
        self.assertIsNone(a._pending)
        # A sure wake keeps the model's question; a real request on an unsure wake too.
        a, app_mod = make_app(("ask", {"question": "Which video?"}))
        with mock.patch.object(app_mod.time, "sleep"):
            a._decide_and_act("Play a video.", 0, None, {}, {"strong": True, "unsure": True})
        self.assertEqual(a.follow_up, "Which video?")

    def test_an_ignored_line_keeps_the_question_once(self):
        a, app_mod = make_app(("ignore", {}))
        pending = {"request": "Play a video.", "question": "Which video?", "rounds": 1,
                   "at": app_mod.time.monotonic()}
        entry = {}
        a._decide_and_act("He joined us.", 0, pending, entry, {"strong": True})
        self.assertEqual(entry["outcome"], "ignored (question kept)")
        self.assertEqual(a.follow_up, "Which video?")
        self.assertTrue(a._pending["kept"])
        a.follow_up = None
        entry = {}
        with mock.patch.object(app_mod.time, "sleep"):
            a._decide_and_act("No way.", 0, a._pending, entry, {"strong": True})
        self.assertEqual(entry["outcome"], "ignored")              # not twice
        self.assertIsNone(a.follow_up)

    def test_misheard_shut_down_from_the_second_hearing(self):
        a, app_mod = make_app(("answer", {"text": "I can't shut down the computer."}))
        a.tools = mock.Mock()
        a.tools.plan.return_value = Plan("Turning off", lambda: None, shutdown=True)
        a.shutdown = mock.Mock()
        entry = {}
        a._decide_and_act("Shut town.", 0, None, entry, {"alt": "Shut down."})
        a.brain.decide.assert_not_called()
        self.assertEqual(entry["tool"], "jarvis_shutdown")
        a.shutdown.assert_called_once()

    def test_the_last_command_and_names_learnt(self):
        a, app_mod = make_app(("ignore", {}))
        a.memory = Memory(Path(tempfile.mkdtemp(dir=_TMP.name)) / "m.json")
        clock = [1000.0]
        with mock.patch.object(app_mod.time, "monotonic", lambda: clock[0]):
            a._ran("open think school on youtube", "youtube_open",
                   {"query": "Think School"}, {"alt": "open thinkschool on youtube"})
            clock[0] += 30
            self.assertEqual(a._last_for_brain()["tool"], "youtube_open")
            self.assertEqual(a._last_for_brain()["age"], 30.0)
            clock[0] += 91               # 2 min since 2026-11-18 (details for it too)
            self.assertIsNone(a._last_for_brain())
        self.assertEqual(a.memory.known_names(), ["Think School"])
        a._names_from_context("Right now: Playing: Spotify (Don Toliver - You (feat. Travis "
                              "Scott)). In front: Spotify.")
        self.assertIn("Don Toliver (Spotify artist)", a.memory.names_for_prompt())


if __name__ == "__main__":
    unittest.main()
