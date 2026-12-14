"""Classes of mistakes the Claude bench showed (scripts/bench_brain.py, Claude Haiku as the
brain, 2026-12). One test class per class of mistake, several phrasings each (a design rule).

Pure functions and fake model answers only: no Claude call, no network, no windows, no
data/. control.ACTIONS, the drives and the hard-tier list are faked where they matter."""
import unittest
from unittest import mock

from jarvis import agent, brain

S = brain.sanity_check


def _sanity(text, tool, args, **kw):
    return brain._sanity(text, tool, dict(args), **kw)


def _no_hard(text, screen=False):
    return ""


class TalkThatAsksNothingTest(unittest.TestCase):
    """A show's line with a question in it is no web search (a design rule). It passed because
    "another" is a close spelling of "weather" (0.71), and after a sure wake the request
    clause "let's try another one" vouched for the show's question."""
    LINES = (
        ("Let's try another one. Could Sarah's plan B really have been this painless?",
         {"query": "Sarah's plan B painless"}),
        ("Come on, let's do this. Would Mike really have trusted him?",
         {"query": "Mike trusted him"}),
    )

    def test_show_lines_do_nothing(self):
        with mock.patch.object(agent, "hard_request", _no_hard):
            for said, args in self.LINES:
                for sure in (None, False, True):
                    with self.subTest(said=said, sure=sure):
                        self.assertEqual(S(said, "web_search", dict(args), sure=sure),
                                         ("ignore", {}))

    def test_close_spelling_bar_for_search_words(self):
        self.assertFalse(brain.has_evidence("web_search", "let's try another one"))
        # Other tools keep 0.7: a misheard app name still counts.
        self.assertTrue(brain.has_evidence("spotify_play", "please fortify"))

    def test_real_searches_still_act(self):
        with mock.patch.object(agent, "hard_request", _no_hard):
            for said, args, sure in (
                    ("what's the weather in Delhi", {"query": "weather Delhi"}, None),
                    ("is it gonna rain today", {"query": "rain today"}, True),
                    ("search for cheap flights to Goa", {"query": "cheap flights Goa"}, True),
                    ("who won the ipl last year", {"query": "ipl winner last year"}, True)):
                with self.subTest(said=said):
                    self.assertEqual(S(said, "web_search", dict(args), sure=sure)[0],
                                     "web_search")

    def test_search_asked_reads_the_clause_with_the_words(self):
        self.assertFalse(brain._search_asked(
            "let's try another one. could sarah's plan b really have been this painless",
            {"query": "Sarah's plan B painless"}))
        self.assertTrue(brain._search_asked("look up cheap flights to goa",
                                            {"query": "cheap flights goa"}))


class StoryQuestionAskAnswerTest(unittest.TestCase):
    """The same class for Claude's ask / answer: a question about someone else's story
    (he / she / they, or a past that didn't happen) asks Jarvis nothing, and a request
    beside it that names nothing ("let's try another one") doesn't vouch for it (bench:
    the Sarah line got "Which show or film do you want?"). Real questions to Jarvis and
    answers to his own question stay."""
    LINES = TalkThatAsksNothingTest.LINES + (
        ("Why did she leave him?", {}),
        ("Did they ever find the money?", {}),
        ("Okay. Would he really have done that?", {}),
    )
    REPLIES = (("ask", {"question": "Which show or film do you want?"}),
               ("answer", {"text": "Probably not."}))

    def test_story_questions_do_nothing(self):
        with mock.patch.object(agent, "hard_request", _no_hard):
            for said, _ in self.LINES:
                for tool, args in self.REPLIES:
                    for sure in (None, False, True):
                        with self.subTest(said=said, tool=tool, sure=sure):
                            self.assertEqual(S(said, tool, dict(args), sure=sure),
                                             ("ignore", {}))

    def test_real_questions_and_requests_stay(self):
        with mock.patch.object(agent, "hard_request", _no_hard):
            for said, tool, args in (
                    ("which monitor is Brave on?", "answer", {"text": "Screen 2."}),
                    ("what time is it", "answer", {"text": "It's 9 pm."}),
                    ("What can you do?", "answer", {"text": "Play, open, search."}),
                    ("Is it gonna rain today?", "answer", {"text": "No rain today."}),
                    ("Should I have bought the blue one?", "answer", {"text": "Maybe."}),
                    ("Jarvis, would they have won?", "answer", {"text": "Maybe."}),
                    ("Can you play something? Who's he?", "ask",
                     {"question": "What should I play?"}),
                    ("Let's play some lofi. Would he like it?", "ask",
                     {"question": "Which lofi playlist?"}),
                    ("Play something", "ask", {"question": "What should I play?"})):
                for sure in (None, True):
                    with self.subTest(said=said, sure=sure):
                        self.assertEqual(S(said, tool, dict(args), sure=sure)[0], tool)

    def test_another_hearing_with_a_real_question_keeps_it(self):
        with mock.patch.object(agent, "hard_request", _no_hard):
            self.assertEqual(S("Why did she leave him?", "answer", {"text": "Screen 2."},
                               second="Which screen is Brave on?")[0], "answer")

    def test_answers_to_his_own_question_are_exempt(self):
        with mock.patch.object(agent, "hard_request", _no_hard):
            self.assertEqual(S("Did they ever find the money?", "ask",
                               {"question": "Which show?"}, answering=True)[0], "ask")

    def test_the_class_helpers(self):
        self.assertTrue(brain.story_question("could sarah's plan b really have been this "
                                             "painless?"))
        self.assertTrue(brain.story_question("did she text him?"))
        self.assertFalse(brain.story_question("could you tell her i'll be late?"))
        self.assertFalse(brain.story_question("should i have bought the blue one?"))
        self.assertFalse(brain.story_question("which monitor is brave on?"))
        self.assertFalse(brain.asks_nothing("Let's try another one."))      # no question
        self.assertTrue(brain.asks_nothing("Come on, let's do this. Would Mike really have "
                                           "trusted him?"))
        self.assertFalse(brain.asks_nothing("Let's play some lofi. Would he like it?"))


class MisheardPlayTest(unittest.TestCase):
    """"Place X" / "Plate X" = "play X" when no place word follows: never open_place."""

    def test_song_and_video_names(self):
        with mock.patch.object(brain, "_on_drives", return_value=False):
            self.assertEqual(_sanity("Place Kesariya.", "open_place", {"query": "Kesariya"}),
                             ("spotify_play", {"query": "kesariya"}))
            self.assertEqual(_sanity("Plate tum hi ho", "open_place", {"query": "tum hi ho"}),
                             ("spotify_play", {"query": "tum hi ho"}))
            tool, args = _sanity("Place admin video", "open_place",
                                 {"query": "Place admin video"})
            self.assertEqual((tool, args["query"]), ("video", "admin"))
            tool, args = _sanity("Player the sidemen clip", "open_place",
                                 {"query": "sidemen clip"})
            self.assertEqual((tool, args["query"]), ("video", "sidemen"))

    def test_whole_check_lets_it_through(self):
        with mock.patch.object(brain, "_on_drives", return_value=False), \
                mock.patch.object(agent, "hard_request", _no_hard):
            self.assertEqual(S("Place Kesariya.", "open_place", {"query": "Kesariya"}),
                             ("spotify_play", {"query": "kesariya"}))

    def test_real_places_stay(self):
        with mock.patch.object(brain, "_on_drives", return_value=False):
            for said in ("Place the movies folder on screen", "open my downloads",
                         "Plain Modern Family season 2 episode 5"):
                with self.subTest(said=said):
                    self.assertEqual(_sanity(said, "open_place", {"query": "x"})[0],
                                     "open_place")
        with mock.patch.object(brain, "_on_drives", return_value=True):     # on his drives
            self.assertEqual(_sanity("Place Interstellar", "open_place",
                                     {"query": "Interstellar"})[0], "open_place")


class MisheardAppAsQueryTest(unittest.TestCase):
    """"Please fortify." = "play Spotify": a query that is only an app's name misheard."""

    def test_app_name_queries_carry_on(self):
        self.assertEqual(_sanity("Please fortify.", "spotify_play",
                                 {"query": "Fortify", "kind": "track"}),
                         ("spotify_resume", {}))
        self.assertEqual(_sanity("Plain Netflicks", "youtube_play", {"query": "Netflicks"}),
                         ("media", {"action": "play", "app": "netflix"}))

    def test_real_titles_stay(self):
        self.assertEqual(_sanity("play kesariya", "spotify_play", {"query": "Kesariya"})[0],
                         "spotify_play")


class BrowserOpsTest(unittest.TestCase):
    """The browser tool with an op it doesn't have never reaches the action, and "open X on
    YouTube" is X's channel, not a tab."""

    def test_unknown_ops(self):
        with mock.patch.object(brain, "_app_can", lambda app, action: True):
            self.assertEqual(_sanity("go to the next tab", "browser", {"op": "next_tab"}),
                             ("app_control", {"app": "brave", "action": "next_tab"}))
            self.assertEqual(_sanity("reopen the tab I just closed", "browser",
                                     {"op": "reopen"}),
                             ("app_control", {"app": "brave", "action": "reopen_closed_tab"}))
            self.assertEqual(_sanity("switch to the previous tab", "browser",
                                     {"op": "previous"}),
                             ("app_control", {"app": "brave", "action": "previous_tab"}))
            self.assertEqual(_sanity("do the thing with the page", "browser",
                                     {"op": "dance"}),
                             ("screen_task", {"goal": "do the thing with the page",
                                              "app": "brave"}))
        with mock.patch.object(brain, "_app_can", lambda app, action: False):
            self.assertEqual(_sanity("go to the next tab", "browser", {"op": "next_tab"})[0],
                             "screen_task")

    def test_known_ops_stay(self):
        for op in ("close", "switch", "reload", "new_tab"):
            with self.subTest(op=op):
                self.assertEqual(_sanity("close this tab", "browser", {"op": op})[0], "browser")

    def test_channel_on_youtube(self):
        self.assertEqual(_sanity("Open Think School on YouTube.", "browser",
                                 {"op": "switch", "query": "Think School"}),
                         ("youtube_open", {"query": "think school"}))
        self.assertEqual(_sanity("show me MrBeast on YouTube", "browser",
                                 {"op": "new_tab", "query": "MrBeast"})[0], "youtube_open")
        self.assertEqual(_sanity("go to the Think School tab", "browser",
                                 {"op": "switch", "query": "Think School"})[0], "browser")


class NamedControlTest(unittest.TestCase):
    """The control the words name: repeat / shuffle, Hindi seeking, "next one"."""

    def test_repeat_and_shuffle(self):
        with mock.patch.object(brain, "_app_can", lambda app, action: True):
            self.assertEqual(_sanity("repeat this song", "media",
                                     {"action": "play", "app": "spotify"}),
                             ("app_control", {"app": "spotify", "action": "repeat"}))
            self.assertEqual(_sanity("put this on loop", "media", {"action": "play"}),
                             ("app_control", {"app": "spotify", "action": "repeat"}))
            self.assertEqual(_sanity("shuffle my music", "media",
                                     {"action": "play", "app": "spotify"}),
                             ("app_control", {"app": "spotify", "action": "shuffle"}))
            self.assertEqual(_sanity("play it again", "media",
                                     {"action": "play", "app": "spotify"})[0], "media")
            # A pause, stop or skip is never turned into the repeat / shuffle key.
            for said, action in (("pause the shuffle playlist", "pause"),
                                 ("stop, don't loop", "stop"),
                                 ("skip this one, it's on repeat", "next")):
                with self.subTest(said=said):
                    self.assertEqual(_sanity(said, "media", {"action": action})[0], "media")

    def test_hindi_seek_is_not_next(self):
        self.assertEqual(_sanity("Aage badhao.", "app_control",
                                 {"app": "youtube", "action": "next"}),
                         ("app_control", {"app": "youtube", "action": "forward"}))
        self.assertEqual(_sanity("thoda peeche karo", "app_control",
                                 {"app": "youtube", "action": "previous"}),
                         ("app_control", {"app": "youtube", "action": "back"}))
        self.assertEqual(_sanity("Agla gaana.", "app_control",
                                 {"app": "spotify", "action": "next"})[1]["action"], "next")

    def test_next_one_is_media_next(self):
        for said in ("next one", "play the next one", "agla"):
            with self.subTest(said=said):
                self.assertEqual(_sanity(said, "next_episode", {}),
                                 ("media", {"action": "next"}))
        self.assertEqual(_sanity("next episode", "next_episode", {})[0], "next_episode")

    def test_pause_key_is_media(self):
        self.assertEqual(_sanity("pause the video and make it full screen", "app_control",
                                 {"app": "youtube", "action": "other", "keys": "k"},
                                 multi=True),
                         ("media", {"action": "pause", "app": "youtube"}))


class OpenAnAppTest(unittest.TestCase):
    """"Pull up / go to <AI app>": open it, never ai_ask with the words as the prompt."""

    def test_open_only(self):
        self.assertEqual(_sanity("Pull up ChatGPT.", "ai_ask",
                                 {"prompt": "Pull up ChatGPT", "app": "ChatGPT"}),
                         ("open_app", {"name": "ChatGPT"}))
        self.assertEqual(_sanity("go to claude", "ai_ask", {"prompt": "go to claude"}),
                         ("open_app", {"name": "Claude"}))

    def test_real_questions_stay(self):
        self.assertEqual(_sanity("ask ChatGPT what WACC is", "ai_ask",
                                 {"prompt": "what WACC is", "app": "ChatGPT"})[0], "ai_ask")


class InPageJobTest(unittest.TestCase):
    """An in-page job with no fixed control: the screen agent, never a made-up key or a
    video search."""

    def test_made_up_keys(self):
        self.assertEqual(_sanity("Show me the episodes list on Netflix.", "app_control",
                                 {"app": "netflix", "action": "other",
                                  "keys": "show the episodes list"}),
                         ("screen_task", {"goal": "Show me the episodes list on Netflix.",
                                          "app": "netflix"}))
        for keys in ("ctrl+shift+t", "ctrl shift t", "shift n", "f11", "page down"):
            with self.subTest(keys=keys):
                self.assertFalse(brain._made_up_keys(keys))

    def test_picks_by_place_come_first(self):
        # A made-up key for "play the second video" must not take Jarvis's own pick.
        for said in ("On the Think School tab that we have, play the second video.",
                     "Play the third video on this list."):
            with self.subTest(said=said):
                self.assertEqual(_sanity(said, "app_control",
                                         {"app": "youtube", "action": "other",
                                          "keys": "play that video"})[0], "pick_video")

    def test_settings_said_like_a_play(self):
        self.assertEqual(_sanity("Netflix pe Hindi audio laga do", "video", {"query": "hindi"}),
                         ("screen_task", {"goal": "Netflix pe Hindi audio laga do",
                                          "app": "netflix"}))
        self.assertEqual(_sanity("put the YouTube quality on 1080p", "youtube_play",
                                 {"query": "1080p"})[1]["app"], "youtube")
        self.assertEqual(_sanity("play some hindi songs", "youtube_play",
                                 {"query": "hindi songs"})[0], "youtube_play")


class AnswerByPlaceTest(unittest.TestCase):
    """"The second one." to Jarvis's "Which one: A, or B, or C?" is B."""
    Q = ("Which one: SIDEMEN MAFIA IS BACK, or SIDEMEN FIRST TO ESCAPE THE MANSION, or "
         "Impractical Jokers: YouTuber Edition (Ft. KSI)?")
    CTX = ("Right now: Paused: Spotify (Arijit Singh - Kesariya). YouTube videos open in "
           "Brave (* = the tab on screen): SIDEMEN MAFIA IS BACK | SIDEMEN FIRST TO ESCAPE "
           "THE MANSION | Impractical Jokers: YouTuber Edition (Ft. KSI)\nEarlier the user "
           'said: "Play the YouTube video I was watching.". You asked: "' + Q + '". The '
           "request below is their answer; combine both and act.")

    def test_nth_option(self):
        self.assertEqual(brain.nth_option("the second one.", self.Q),
                         "SIDEMEN FIRST TO ESCAPE THE MANSION")
        self.assertEqual(brain.nth_option("third", self.Q),
                         "Impractical Jokers: YouTuber Edition (Ft. KSI)")
        self.assertEqual(brain.nth_option("the last one", self.Q),
                         "Impractical Jokers: YouTuber Edition (Ft. KSI)")
        self.assertEqual(brain.nth_option("the second one with the music", self.Q), "")
        self.assertEqual(brain.nth_option("the fifth one", self.Q), "")
        self.assertEqual(brain.nth_option("the second one", "What should I play?"), "")

    def test_whole_check(self):
        tool, args = S("The second one.", "youtube_play",
                       {"query": "Impractical Jokers: YouTuber Edition (Ft. KSI)"}, self.CTX,
                       answering=True)
        self.assertEqual(tool, "youtube_play")
        self.assertIn("MANSION", args["query"])


class MailReplyTest(unittest.TestCase):
    """Replying to or forwarding a mail stays hard tier (a design rule): refused, never drafted."""

    def test_mail_reply(self):
        self.assertTrue(brain.mail_reply("Reply to my last email saying yes."))
        self.assertTrue(brain.mail_reply("please forward this mail to Rohan"))
        self.assertFalse(brain.mail_reply("email Rohan that I'll reply later"))
        self.assertEqual(S("Reply to my last email saying yes.", "email_draft",
                           {"subject": "Re: Reply", "body": "Yes."}),
                         ("answer", {"text": agent.HARD_MSG}))


if __name__ == "__main__":
    unittest.main()
