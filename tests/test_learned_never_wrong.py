"""The lanes that answer without Claude because Jarvis learnt them never answer a sentence that
only looks like the learnt one (25 Dec 2026): another number, name or direction, "don't" / "mat
karo", a correction, an undone run. Made-up words, temp files and fakes only."""
import logging
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import confirm, habits, learnlocal, nearcmd, patterns, quicklane, second_try, \
    selflearn as sl, soundalike, tools

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
import test_habits as th  # noqa: E402
import test_patterns as tp  # noqa: E402
import test_selflearn as ts  # noqa: E402

SPOTIFY = ("open_app", {"name": "Spotify"})


class DiffersTest(unittest.TestCase):
    def test_other_requests(self):
        for a, b in (("Open Spotify", "Don't open Spotify"), ("Netflix chalao", "Netflix mat chalao"),
                     ("volume to 40", "volume to 14"), ("screen two", "third screen"),
                     ("fifth video", "fifty video"), ("turn it on", "turn it off"),
                     ("go to the next tab", "go to the previous tab")):
            self.assertTrue(soundalike.differs(a, b), (a, b))
            self.assertTrue(soundalike.differs(b, a), (b, a))

    def test_the_same_request_heard_twice(self):
        for a, b in (("shift it to monitor 3", "shift it to the third one"),
                     ("shift it to third monitor", "shift it to turd monitor"),
                     ("the WH-1000XM4", "the WH 1000 XM 4"), ("No, open Spotify", "Open Spotify"),
                     ("volume up", "volume app")):
            self.assertIsNone(soundalike.differs(a, b), (a, b))


class HabitTest(unittest.TestCase):
    def test_the_other_hearing_asks_for_something_else(self):
        rows = th.uses("Set the volume to 40", ("volume", {"direction": "set", "level": 40}), 3) + \
            th.uses("Open Spotify", SPOTIFY, 3, start=100)
        tab = th.table(rows)
        self.assertIsNotNone(th.look(tab, "Open Spotify", "Open Spotify app"))
        self.assertIsNotNone(th.look(tab, "Set the volume to 40", "Set the volume to 40 now"))
        for a, b in (("Open Spotify", "Don't open Spotify"), ("Open Spotify", "Open Spotify nahi"),
                     ("Set the volume to 40", "Set the volume to 14")):
            self.assertIsNone(th.look(tab, a, b), (a, b))
            self.assertIsNone(th.look(tab, b, a), (b, a))

    def used(self, *after, times=3):
        """Open Spotify `times` times, once more, then `after`; what the lane says next."""
        self.tearDown()
        rows = th.uses("Open Spotify", SPOTIFY, times)
        with th.Lane(rows):
            self.assertEqual(habits.decide("Open Spotify"), SPOTIFY)
            for r in (th.row(500, "Open Spotify", *SPOTIFY),) + after:
                habits.saw(r)
            return habits.decide("Open Spotify")

    def test_a_correction_stops_the_habit_at_once(self):
        for said in ("No, the other one", "Not that one", "I meant Netflix", "mat karo", "galat hai"):
            self.assertIsNone(self.used(th.row(500.2, said, "ignore", outcome="ignored")), said)

    def test_other_talk_or_a_new_request_does_not(self):
        self.assertEqual(self.used(th.row(500.2, "No, I am not coming today", "ignore",
                                          outcome="ignored")), SPOTIFY)
        self.assertEqual(self.used(th.row(502, "Not that one", "ignore", outcome="ignored")), SPOTIFY)
        self.assertEqual(self.used(th.row(500.2, "Volume up", "volume", {"direction": "up"})), SPOTIFY)

    def test_a_proven_habit_survives_one_change_of_mind(self):
        self.assertEqual(self.used(th.row(500.2, "Not that one", "ignore", outcome="ignored"),
                                   times=7), SPOTIFY)

    def test_the_next_build_takes_over(self):
        self.assertIsNone(self.used(th.row(500.2, "Not that one", "ignore", outcome="ignored")))
        with mock.patch.object(habits, "_HELD", {"openspotify": 5.0}), \
                mock.patch.object(habits, "build_from", return_value=habits.build([], now=th.END)):
            habits.rebuild(write_file=False)
            self.assertEqual(habits._HELD, {})
        habits._TABLE = None

    def test_the_command_log_tells_it(self):
        import tempfile
        from jarvis import app as app_mod
        a, _mod = th.wired_app()
        with tempfile.TemporaryDirectory() as d, th.Lane(th.uses("Open Spotify", SPOTIFY, 3)):
            a.cfg["commands"]["log"] = d + "/command_log.jsonl"
            app_mod.Jarvis._log_command(a, th.row(500, "Open Spotify", *SPOTIFY))
            app_mod.Jarvis._log_command(a, th.row(500.2, "Not that one", "ignore", outcome="ignored"))
            self.assertIsNone(habits.decide("Open Spotify"))

    def tearDown(self):
        habits._HELD.clear()
        habits._PREV.clear()


class LearntFixTest(unittest.TestCase):
    def test_a_retry_that_asks_for_the_opposite_teaches_nothing(self):
        for failed, then, tool, args in (
                ("Don't open Spotify", "Open Spotify", *SPOTIFY),
                ("Spotify mat kholo", "Spotify kholo", *SPOTIFY),
                ("Turn on the projector", "Turn off the projector", "phone_scene",
                 {"scene": "projector", "state": "Off"}),
                ("Turn up the speaker volume", "Turn down the speaker volume", "volume",
                 {"direction": "down"}),
                ("Open Spotify", "No, not Spotify, open Netflix", "open_app", {"name": "Netflix"})):
            with ts.Lane() as lane:
                lane.feed(ts.row(0, failed, "ignore", outcome="ignored"), ts.row(8, then, tool, args))
                self.assertEqual(lane.fixes(), {}, failed)

    def test_one_learnt_so_before_is_not_used(self):
        st = sl.Store({"fixes": {"donotopenspotify": {
            "say": "do not open spotify", "tool": "open_app", "args": {"name": "Spotify"},
            "slot": None, "from": "Open Spotify"}}})
        self.assertEqual(st.fixes, {})

    def test_a_correction_claude_ignored_still_drops_it(self):
        with ts.Lane() as lane:
            ts.learnt_netflix(lane)
            ts.DropTest.used(self, lane)
            lane.feed(ts.row(208, "Not that one.", "ignore", outcome="ignored"))
            self.assertNotIn("playnetflix", lane.fixes())

    def test_the_other_hearing_says_not_to(self):
        with ts.Lane() as lane:
            ts.learnt_netflix(lane)
            self.assertIsNone(sl.decide("Play Netflix.", "Don't play Netflix."))
            self.assertIsNone(sl.decide("Play Netflix mat karo.", "Play Netflix."))


class MemorizedTest(unittest.TestCase):
    def test_a_pointing_word_means_something_else_next_time(self):
        song = {"query": "Blue Harbour"}
        self.assertTrue(learnlocal.situated("spotify_play", song, "Play that song again"))
        self.assertTrue(learnlocal.situated("open_app", {"name": "Netflix"}, "Open the other one"))
        self.assertFalse(learnlocal.situated("spotify_play", song, "Play that Blue Harbour song"))
        self.assertFalse(learnlocal.situated("spotify_play", song, "Play blew arbor"))


class TelegramTest(unittest.TestCase):
    """His Telegram commands reach the habits through selflearn's log handler."""

    def said(self, *lines):
        """What the lane says after these (source, minute, words, tool, args)."""
        habits._HELD.clear()
        habits._PREV.clear()
        with ts.Lane(telegram=True), th.Lane(th.uses("Open Spotify", SPOTIFY, 3)):
            for where, sec, words, tool, args in lines:
                if where == "pc":
                    r = ts.row(sec, words, tool, args, outcome="ignored" if tool == "ignore" else "done")
                    sl.observe(r)
                    habits.saw(r)
                else:
                    logging.getLogger("jarvis.hooks").handle(ts.tg_record(sec, words, tool, args))
            return habits.decide("Open Spotify")

    def test_a_correction_there_stops_a_habit_used_there(self):
        self.assertEqual(self.said(("tg", 0, "Open Spotify", *SPOTIFY)), SPOTIFY)
        for no in ("Not that one", "mat karo"):
            self.assertIsNone(self.said(("tg", 0, "Open Spotify", *SPOTIFY), ("tg", 9, no, "ignore", {})))
        # ... also with something said at the PC in between
        self.assertIsNone(self.said(("tg", 0, "Open Spotify", *SPOTIFY),
                                    ("pc", 5, "Volume up", "volume", {"direction": "up"}),
                                    ("tg", 9, "Not that one", "ignore", {})))

    def test_never_across_the_phone_and_the_pc(self):
        for a, b in (("pc", "tg"), ("tg", "pc")):
            self.assertEqual(self.said((a, 0, "Open Spotify", *SPOTIFY),
                                       (b, 9, "Not that one", "ignore", {})), SPOTIFY, (a, b))

    def test_nor_in_the_next_build_or_a_learnt_fix(self):
        ran = ts.row(0, "Open Spotify", *SPOTIFY)
        no = ts.row(9, "Not that one", "ignore", outcome="ignored")
        for a, b, want in (({}, {}, True), ({"source": "telegram"}, {"source": "telegram"}, True),
                           ({}, {"source": "telegram"}, False), ({"source": "telegram"}, {}, False)):
            a, b = dict(ran, **a), dict(no, **b)
            self.assertEqual(bool(sl._contradicts(a, b, 9)), want, (a["source"], b["source"]))
            self.assertEqual(confirm.label(a, [b], now=ts.ts(900)).label == "wrong", want)


class SecondTryTest(unittest.TestCase):
    """The other way after a failure stays inside his words (a fake Claude)."""

    def other(self, said, first, second, alt=None, **kw):
        with mock.patch.object(second_try, "ask_claude",
                               return_value=[{"tool": second[0], "args": second[1]}]) as ask, \
                mock.patch.object(second_try.spend, "paused", return_value=False):
            out = second_try.decide(SimpleNamespace(client=1, claude_ok=True, model="x"), said,
                                    first[0], first[1], tools.Failed("nothing found"), alt=alt, **kw)
        self.asked = ask.called
        return out

    SONG = ("spotify_play", {"query": "Blue Harbour"})
    OTHER = ("spotify_play", {"query": "Blue Harbor"})

    def test_a_good_second_way_still_runs(self):
        top = ("spotify_play", {"query": "Lena Marsh", "kind": "top_songs", "count": 10})
        for said, first, second in (
                ("Play Blue Harbour on Spotify", self.SONG, self.OTHER),
                ("Lena Marsh top 10 songs", ("spotify_play", {"query": "Lena Marsh top 10 songs"}), top),
                ("Play Don't Look Back on Spotify", ("spotify_play", {"query": "Don't Look Back"}),
                 ("spotify_play", {"query": "Don't Look Back in Anger"})),
                ("Play Blue Harbour", self.SONG, ("youtube_play", {"query": "Blue Harbour"})),
                ("Find the file Blue Harbour season one", ("find_file", {"query": "blue harbour season one"}),
                 ("open_place", {"query": "Blue Harbour", "kind": "any"})),
                ("Open Notion", ("open_app", {"name": "Notion"}),
                 ("screen_task", {"goal": "open Notion from the start menu"}))):
            self.assertEqual(self.other(said, first, second), second, said)

    def test_he_said_not_to(self):
        for said, alt in (("Don't play Blue Harbour", None), ("Blue Harbour mat chalao", None),
                          ("Play Blue Harbour", "Don't play Blue Harbour")):
            self.assertIsNone(self.other(said, self.SONG, self.OTHER, alt), said)
            self.assertFalse(self.asked)                 # nor paid for

    def test_another_app_person_number_or_direction(self):
        move = {"action": "move", "app": "Brave", "monitor": 3}
        ep = ("netflix_open", {"title": "Blue Harbour episode 5"})
        for said, first, second in (
                ("Play Blue Harbour on Spotify", self.SONG, ("youtube_play", {"query": "Blue Harbour"})),
                ("Open Notion", ("open_app", {"name": "Notion"}), ("open_app", {"name": "Notes"})),
                ("Shift Brave to screen 3", ("window", move), ("window", dict(move, app="Spotify"))),
                ("Message Mira hello on WhatsApp", ("whatsapp_send", {"contact": "Mira", "message": "hello"}),
                 ("whatsapp_send", {"contact": "Rohan", "message": "hello"})),
                ("Open the WhatsApp chat with Mira", ("whatsapp_open", {"contact": "Mira"}),
                 ("whatsapp_open", {"contact": "Rohan"})),
                ("Play Blue Harbour episode 5 on Netflix", ep,
                 ("netflix_open", {"title": "Blue Harbour episode 6"})),
                ("Play Blue Harbour episode 5 on Netflix", ep, ("netflix_open", {"title": "Blue Harbour"})),
                ("Set the volume to 40", ("volume", {"direction": "set", "level": 40}),
                 ("volume", {"direction": "set", "level": 50})),
                ("Turn up the volume", ("volume", {"direction": "up"}), ("volume", {"direction": "down"}))):
            self.assertIsNone(self.other(said, first, second), (said, second))

    def test_never_the_same_thing_twice(self):
        self.assertIsNone(self.other("Play Blue Harbour", self.SONG,
                                     ("spotify_play", {"query": "blue harbour "})))
        # A step of the same request that ran, or is still to come.
        said = "Play Blue Harbour and open Notion"
        step = ("open_app", {"name": "Notion"})
        self.assertIsNone(self.other(said, self.SONG, step, others=[step]))

    def test_the_other_steps_words_are_not_asked_of_this_one(self):
        top = ("spotify_play", {"query": "Lena Marsh", "kind": "top_songs", "count": 10})
        lofi, lofi2 = ("spotify_play", {"query": "some lofi"}), ("spotify_play", {"query": "lofi", "count": 10})
        pause = ("media", {"action": "pause", "app": "Netflix"})
        move = ("window", {"action": "move", "app": "Brave", "monitor": 2})
        up, down = (("brightness", {"direction": d}) for d in ("up", "down"))
        for said, first, second, others in (
                ("Pause Netflix and play Lena Marsh top 10 songs",
                 ("spotify_play", {"query": "Lena Marsh top 10 songs"}), top, [pause]),
                ("Move Brave to screen 2 and play some lofi", lofi, lofi2, [move]),
                ("Play some lofi and pause Netflix", ("media", {"action": "pause"}), pause, [lofi]),
                ("Turn the volume down and the brightness up", ("brightness", {"direction": "up", "by": 5}),
                 up, [("volume", {"direction": "down"})])):
            self.assertEqual(self.other(said, first, second, others=others), second, said)
        # Its own place, number and direction still count, also when another step shares them.
        net = ("netflix_open", {"title": "Blue Harbour"})
        for said, first, second, others in (
                ("Open Netflix and play Blue Harbour", net, self.SONG, [("open_app", {"name": "Netflix"})]),
                ("Pause Netflix and play Lena Marsh top 10 songs", top,
                 ("spotify_play", dict(top[1], count=5)), [pause]),
                ("Pause Netflix and play some lofi on Spotify", lofi, ("youtube_play", {"query": "lofi"}),
                 [pause]),
                ("Move Brave to screen 2 and Notion to screen 3",
                 ("window", {"action": "move", "app": "Notion", "monitor": 3}),
                 ("window", {"action": "move", "app": "Notion", "monitor": 2}), [move]),
                ("Turn the volume down and the brightness up", ("brightness", {"direction": "up", "by": 5}),
                 down, [("volume", {"direction": "down"})])):
            self.assertIsNone(self.other(said, first, second, others=others), (said, second))

    def test_a_first_way_without_a_place_keeps_his_place(self):
        net, play = ("open_app", {"name": "Netflix"}), ("media", {"action": "play"})
        for said, first, second in (
                ("Open Netflix and play", play, ("spotify_resume", {})),
                ("next episode chalao", ("media", {"action": "next"}),      # its part alone
                 ("youtube_play", {"query": "next episode"})),
                ("Netflix kholo aur next episode chalao", ("media", {"action": "next"}),
                 ("youtube_play", {"query": "next episode"}))):
            self.assertIsNone(self.other(said, first, second, others=[net]), said)

    def test_the_same_direction_twice(self):
        spot = {"app": "Spotify", "direction": "set", "level": 80}
        self.assertIsNone(self.other("Turn YouTube up and Spotify up to 80", ("volume", spot),
                                     ("volume", {"app": "Spotify", "direction": "down"}),
                                     others=[("volume", {"app": "YouTube", "direction": "up"})]))

    def test_a_count_that_is_also_in_the_name(self):
        first = ("spotify_play", {"query": "5 songs by Harbour 5"})
        top = {"query": "Harbour 5", "kind": "top_songs"}
        for alt in (None, "Play five songs by Harbour 5"):
            for n in (5, 10):
                got = self.other("Play 5 songs by Harbour 5", first, ("spotify_play", dict(top, count=n)), alt)
                self.assertEqual(got is not None, n == 5, (alt, n))

    def test_a_number_in_a_name_is_no_count(self):
        first = ("spotify_play", {"query": "Harbour 182"})
        top = {"query": "Harbour-182", "kind": "top_songs"}
        for said, n, ok in (("Play Harbour 182", 10, True), ("Play Harbour 182 songs", 10, True),
                            ("Play 5 songs by Harbour 182", 5, True),
                            ("Play 5 songs by Harbour 182", 10, False)):
            got = self.other(said, first, ("spotify_play", dict(top, count=n)))
            self.assertEqual(got is not None, ok, (said, n))

    def test_cant_hear_is_not_dont(self):
        for said in ("I can't hear anything, play Blue Harbour on Spotify",
                     "I cannot hear it, play Blue Harbour"):
            self.assertEqual(self.other(said, self.SONG, self.OTHER), self.OTHER, said)
        for said in ("I can't hear anything, don't play Blue Harbour", "Don't find Blue Harbour",
                     "I don't find YouTube good, play Blue Harbour",
                     "I can't hear you, Blue Harbour mat chalao"):
            self.assertIsNone(self.other(said, self.SONG, self.OTHER), said)

    def test_other_music_places(self):
        for place in ("Apple Music", "SoundCloud", "Sound Cloud"):
            self.assertIsNone(self.other(f"Play Blue Harbour on {place}", self.SONG, self.OTHER), place)


class CorrectsTest(unittest.TestCase):
    def test_a_correction_or_talk(self):
        for s in ("No, not that one", "The other one", "I meant the blue one", "Yeh nahi",
                  "That's wrong", "Don't do that", "I didn't ask for that",
                  "Ye wala nahi", "Yeh wali nahi", "Wrong song", "No, wrong video",
                  "That's the wrong song", "No, I said Netflix", "No, I said on YouTube",
                  "I meant my other playlist", "I meant my mom's playlist"):
            self.assertTrue(confirm._CORRECTION.search(confirm.request_key_spaced(s)), s)
            self.assertTrue(confirm.corrects(s), s)
        self.assertFalse(confirm._CORRECTION.search("move the other one to the second screen"))
        for s in ("No, I am not coming today", "Open Spotify", "Nothing much", "Okay", "No.", "Go back.",
                  "I said I love you so much today", "I meant to call you", "No, no.",
                  "I meant your brother", "No, I meant her", "I meant my brother", "I meant my brothers",
                  "I meant my friends are coming", "No, I said no",
                  "No, I said tomorrow", "No, I said Netflix is boring", "Wrong number",
                  "Wrong song for a wedding", "Go back one song",
                  "The other one was a much better film than this"):
            self.assertFalse(confirm.corrects(s), s)


class NearTest(unittest.TestCase):
    def fix(self, say, a, b=None):
        st = nearcmd.Store()
        st.add(say, "x")
        st.add(say, "x")
        got, _why = nearcmd.repair_with(st, a, b or a)
        return got.say if got else None

    def test_another_name_in_a_small_words_place(self):
        say = "play netflix that is on my browser"
        self.assertEqual(self.fix(say, "play netflix that is on the browser"), say)
        self.assertIsNone(self.fix(say, "play netflix gmail is on my browser"))

    def test_another_number(self):
        self.assertIsNone(self.fix("set the volume to 20", "set the volume to 20",
                                   "set the volume to thirty"))

    def test_an_option_he_turns_down(self):
        q = "Which speaker: Alpha, Bravo, or Charlie?"
        opts = nearcmd.options_in(q)
        self.assertEqual(nearcmd.pick_option("Alpha", "Alpha", opts)[0], "Alpha")
        self.assertIsNone(nearcmd.pick_option("Alpha nahi", "Alpha nahi", opts)[0])


class QuickTest(unittest.TestCase):
    def test_he_says_not_to(self):
        for s in ("Search for gold price mat karo", "Play Breaking Bad on Netflix nahi",
                  "Don't show how much we have spent today", "Open Settings, not that one",
                  "Search for gold price, no don't", "Search YouTube for lofi, do not",
                  "Search for lofi, do not"):
            self.assertIsNone(quicklane.decide(s), s)
            self.assertIsNone(quicklane.decide(s, s), s)

    def test_titles_and_searches_with_such_words_still_work(self):
        for s, tool in (("Search for why not to skip breakfast", "web_search"),
                        ("Search for yoga mat price", "web_search"),
                        ("Search for yoga mat", "web_search"),
                        ("Search for to be or not", "web_search"),
                        ("Play Never Have I Ever on Netflix", "netflix_open")):
            got = quicklane.decide(s)
            self.assertEqual(got and got[0], tool, s)


class PatternsTest(unittest.TestCase):
    def test_a_play_he_undid_or_that_had_a_problem_is_not_his_usual(self):
        play = {"query": "Blue Harbour", "kind": "track"}
        rows = []
        for d in (20, 21, 22):
            rows += [dict(tp.row(f"2026-11-{d} 21:00:00", "spotify_play", play), heard="Play it"),
                     dict(tp.row(f"2026-11-{d} 21:00:05", "media",
                                 {"action": "pause", "app": "spotify"}), heard="Pause")]
        rows.append(tp.row("2026-11-23 21:00:00", "spotify_play", play,
                           outcome="done: couldn't find it"))
        self.assertNotIn("Spotify", patterns.build(rows)["plays"])
        kept = [r for r in rows if r["tool"] == "spotify_play"][:3]
        self.assertEqual(sum(patterns.build(kept)["plays"]["Spotify"].values()), 3)


if __name__ == "__main__":
    unittest.main()
