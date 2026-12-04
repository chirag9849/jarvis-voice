"""Fixes from the 2026-11-24 audit (owner: "go through my list of commands and see what
each of them is supposed to respond to and what each of them is actually responding
to"): every example on the commands page went through the real decision; these are the
ones that went wrong. Pure functions only, no Claude, no real windows."""
import unittest

from jarvis import brain, commands, commands_page, history, labels, routines, vocab

CTX = ("Right now: Playing: Spotify (Metro Boomin - Lock On Me). Paused: YouTube in Brave "
       "(I got invited to rate NEW CS2 Gamemodes, it was Cinema). YouTube videos open in "
       "Brave: SIDEMEN AMONG US GTA 6 EDITION")


class SpendTillDateTest(unittest.TestCase):
    def test_his_words_are_the_tracker(self):
        self.assertEqual(commands.match("How much have we spent till date?", "model"),
                         ("spend", {"period": "all"}))
        self.assertEqual(brain.sanity_check("How much have we spent till date?",
                                            "web_search", {"query": "x"})[0], "spend")


class DictionaryTest(unittest.TestCase):
    ENTS = [vocab.Entry(name="Moneyvest", spoken="moneyvest", kind="youtube")] \
        if hasattr(vocab, "Entry") else []

    def test_same_hearings_are_never_rewritten(self):
        ents = [vocab.Entry("Moneyvest", "YouTube channel", "Moneyvest"),
                vocab.Entry("GabzitoHD", "YouTube channel", "Gabzito HD")]
        for t in ("put on Money Heist on Netflix", "play the newest MKBHD video",
                  "aage ka episode chalao"):
            self.assertEqual(brain.dictionary_hearings(t, t, ents), (t, t))
            self.assertEqual(brain.dictionary_hearings(t, None, ents), (t, None))

    def test_differing_hearings_still_get_the_dictionary(self):
        ents = [vocab.Entry("Kesariya", "song by Arijit Singh", "Kesariya")]
        got = brain.dictionary_hearings("Play Kesari on Spotify.",
                                        "Play Kesariya on Spotify.", ents)
        self.assertIn("Kesariya", got[0])


class AfterClaudeTest(unittest.TestCase):
    def test_a_title_with_no_site_goes_to_the_drives(self):
        self.assertEqual(
            brain.sanity_check("open Modern Family season 2 episode 5", "netflix_open",
                               {"title": "Modern Family season 2 episode 5"}),
            ("open_place", {"query": "Modern Family season 2 episode 5", "kind": "any"}))

    def test_open_my_email_opens_the_mailbox(self):
        bad = {"subject": "<UNKNOWN>", "body": "<UNKNOWN>"}
        self.assertEqual(brain.sanity_check("open my email", "email_draft", bad),
                         ("open_app", {"name": "email"}))
        self.assertEqual(brain.sanity_check("open Gmail", "email_draft", bad),
                         ("open_app", {"name": "Gmail"}))
        self.assertEqual(brain.sanity_check("email Rohan that I'm late", "email_draft",
                                            {"subject": "Late", "body": "I'm late",
                                             "name": "Rohan"})[0], "email_draft")

    def test_a_whole_message_is_sent_not_just_opened(self):
        tool, args = brain.sanity_check("send I'm on my way to Mom", "whatsapp_open",
                                        {"contact": "Mom"})
        self.assertEqual(tool, "screen_task")
        self.assertEqual((args["message"], args["to"], args["app"]),
                         ("I'm on my way", "Mom", "whatsapp"))
        for t in ("send a message to Mom", "open chat with Mom", "check messages from Mom",
                  "send this to my email"):
            self.assertIsNone(brain.chat_message(t), t)

    def test_open_a_wikipedia_page_is_a_search(self):
        self.assertEqual(brain.sanity_check("Open the Wikipedia page on Dragon Ball Z.",
                                            "web_search",
                                            {"query": "Wikipedia Dragon Ball Z"})[0],
                         "web_search")

    def test_to_do_list_title(self):
        self.assertEqual(brain.sanity_check("put the bill split on my to-do list",
                                            "add_task", {"title": "put the bill split"}),
                         ("add_task", {"title": "Bill split"}))

    def test_a_described_video_is_not_the_paused_one(self):
        play = {"action": "play", "app": "youtube"}
        self.assertEqual(brain.sanity_check("continue the cooking video", "media", play,
                                            context=CTX), ("video", {"query": "cooking"}))
        self.assertEqual(brain.sanity_check("play the Sidemen video", "media", play,
                                            context=CTX), ("video", {"query": "sidemen"}))
        for t in ("continue the CS2 video", "resume the video", "continue the paused video"):
            self.assertEqual(brain.sanity_check(t, "media", play, context=CTX),
                             ("media", play), t)


class FeatureLanesTest(unittest.TestCase):
    def test_not_now_button(self):
        self.assertEqual(labels.match("click Not now", "click Not now")[1]["name"],
                         "not now")
        self.assertEqual(labels.match("click Play now", None)[1]["name"], "play")

    def test_reopen_closed_tab_is_not_history(self):
        self.assertIsNone(history.match("reopen the tab I closed", None))
        self.assertIsNotNone(history.match("reopen the PDF from this morning", None))

    def test_i_mean_is_not_a_routine(self):
        self.assertIsNone(routines.match("when I say the projector, I mean screen 3", None))
        self.assertEqual(routines.match("when I say movie time, pause Spotify, open Netflix",
                                        None)[1]["op"], "create")

    def test_commands_here_is_the_app_in_front(self):
        self.assertIsNone(commands_page.match("what commands work here", None))
        self.assertEqual(commands_page.match("tell me all commands", None),
                         ("commands_page", {"bucket": ""}))


class LogSweep27NovTest(unittest.TestCase):
    """Misses found in his 24-27 Nov log (Telegram and voice)."""

    def test_pc_vol_is_volume(self):
        self.assertEqual(brain.sanity_check("Pc vol to 45", "volume",
                                            {"direction": "set", "level": 45})[0], "volume")

    def test_behind_is_a_direction(self):
        args = {"app": "netflix", "action": "back", "seconds": 60}
        self.assertEqual(brain.sanity_check("Netflix put 1 minute behind", "app_control",
                                            args), ("app_control", args))

    def test_numbers_off_in_his_words(self):
        for t in ("Remove numbers from screen", "Don't show numbers on screen"):
            self.assertEqual(labels.match(t, None), ("labels", {"op": "hide"}), t)

    def test_press_n_while_numbers_show(self):
        from unittest import mock
        self.assertIsNone(labels.match("Press five.", None))      # no numbers: not a click
        inst = mock.Mock(shown=object(), shown_at=0.0, cfg={"timeout_s": 60})
        inst.clock = lambda: 5.0
        with mock.patch.object(labels, "_inst", inst):
            self.assertEqual(labels.match("Press five.", None)[1]["n"], 5)
            self.assertIsNone(labels.match("press f", None))
        inst.clock = lambda: 500.0                                 # timed out
        with mock.patch.object(labels, "_inst", inst):
            self.assertIsNone(labels.match("Press five.", None))


class NetflixTitleAndDrivesTest(unittest.TestCase):
    def test_title_after_play_netflix(self):
        self.assertEqual(brain.sanity_check("Play Netflix, Brooklyn Nine-Nine.", "media",
                                            {"action": "play", "app": "netflix"}),
                         ("netflix_open", {"title": "Brooklyn Nine-Nine"}))
        for t in ("play Netflix", "Play Netflix on the third monitor",
                  "play netflix full screen", "Play Netflix."):
            self.assertIsNone(brain.netflix_title_in(t), t)

    def test_episode_on_his_drives_plays_the_file(self):
        from unittest import mock
        from jarvis import files
        idx = mock.Mock()
        idx.search = lambda q, kind, limit, any_drive=False: (
            ["F:/Hannibal S01E04.mkv"] if "hannibal" in q.lower() else [])
        with mock.patch.object(files, "SHARED", idx):
            self.assertEqual(
                brain.sanity_check("Play Hannibal season 1, episode 4.", "netflix_open",
                                   {"title": "Hannibal season 1 episode 4"}),
                ("open_place", {"query": "Hannibal season 1 episode 4", "kind": "file"}))
            # Not on the drives, or Netflix named: Netflix.
            args = {"title": "Dark season 2 episode 1"}
            self.assertEqual(brain.sanity_check("Play Dark season 2 episode 1",
                                                "netflix_open", args)[0], "netflix_open")
            args = {"title": "Hannibal season 1 episode 4"}
            self.assertEqual(brain.sanity_check("Play Hannibal season 1 episode 4 on "
                                                "Netflix", "netflix_open", args)[0],
                             "netflix_open")


class MostUsedTest(unittest.TestCase):
    def test_only_his_plain_commands_never_private_ones(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock
        rows = [{"heard": "Play Netflix.", "tool": "media", "outcome": "done"}] * 3 + \
            [{"heard": "type my password hunter2", "tool": "type_text", "outcome": "done"}] * 5 + \
            [{"heard": "send hi to Mom", "tool": "screen_task", "outcome": "done"}] * 5 + \
            [{"heard": "Open Popcorn", "tool": "phone_scene", "outcome": "failed: x"}] * 4
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "log.jsonl"
            f.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            self.assertEqual(commands_page._mine(f), [])          # off: never reads
            with mock.patch.object(commands_page, "_enabled", True):
                self.assertEqual(commands_page._mine(f), [("Play Netflix", 3)])


if __name__ == "__main__":
    unittest.main()
