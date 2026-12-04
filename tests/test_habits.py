"""The habit lane (design note, jarvis.habits): his words, how a use is judged, what
may and may never become a habit, both hearings, the situation, the templates, the file,
the builder thread, the replay and the app's wiring. Temp files and fakes only: never
data/, his windows, media, volume or Claude."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from jarvis import habits
from jarvis.fastlane import Item, State
from jarvis.tools import Plan

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from test_screen_tiers import make_app  # noqa: E402

T0 = datetime(2026, 11, 21, 10, 0, 0)
END = (T0 + timedelta(days=1)).timestamp()


def at(minutes: float) -> str:
    return (T0 + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")


def row(m, heard, tool, args=None, alt=None, outcome="done", **kw):
    r = {"t": at(m), "heard": heard, "tool": tool, "args": args or {}, "source": "model",
         "outcome": outcome, "wake": {"stock": 0.5, "personal": 0.9, "voice": 0.6}}
    if alt is not None:
        r["heard_2"] = alt
    r.update(kw)
    return r


NF_PLAY = ("media", {"action": "play", "app": "netflix"})
NF_PAUSE = ("media", {"action": "pause", "app": "netflix"})
SPOTIFY = ("open_app", {"name": "Spotify"})


def uses(heard, pair, times, start=0, alt=None, gap=10):
    """The same words carried out `times` times, `gap` minutes apart (no retry window)."""
    return [row(start + i * gap, heard, pair[0], pair[1], alt=alt) for i in range(times)]


def table(rows, tg=(), cfg=None, labels=None):
    return habits.Table(habits.build(rows, tg, labels=labels, now=END, cfg=cfg), cfg)


def look(tab, text, alt=None, state=None):
    hit, _why = habits.decide_with(tab, text, alt, state)
    return hit.pair() if hit else None


def item(site, status="Playing"):
    return Item(site, status, site, site)


def st(*items, player=False, ok=True):
    return State(tuple(items), "explorer.exe", "", "", player, ok, 1.0)


class Lane:
    """habits on, with this history's table in a temp file; off again after."""

    def __init__(self, rows, cfg=None):
        self.rows, self.cfg = rows, dict(cfg or {}, reload_check_s=0.0)

    def __enter__(self):
        self.dir = tempfile.mkdtemp(prefix="habits_test_")
        self.path = Path(self.dir) / "habits.json"
        habits.write(habits.build(self.rows, now=END, cfg=self.cfg), self.path)
        habits.enable(self.cfg, path=self.path)
        return self

    def __exit__(self, *exc):
        habits.disable()
        habits._TABLE = None
        shutil.rmtree(self.dir, ignore_errors=True)


class WordsTest(unittest.TestCase):
    def test_phrase(self):
        cases = {"Play Netflix.": "play netflix", "Hey Jarvis, play Netflix please.":
                 "play netflix", "Open, Wispr Flow.": "open wispr flow",
                 "Uh, open Spotify.": "open spotify", "Pause. Pause. Pause.": "pause",
                 "Open Spotify. Open Spotify.": "open spotify", "Can you open Claude?":
                 "open claude", "I'm here": "i am here", "Hey, Spotify.": "spotify",
                 "ஓபன் ஜூக் பாக்ஸ்.": "", "": ""}
        for text, want in cases.items():
            self.assertEqual(habits.phrase(text), want, text)
        self.assertEqual(habits.squash("open cloud"), habits.squash("OpenCloud".lower()))

    def test_family_and_verb(self):
        self.assertEqual(habits.family("resume netflix"), habits.family("play netflix"))
        self.assertEqual(habits.family("watch the netflix"), "playnetflix")
        self.assertEqual(habits.family("launch my spotify app"), "openspotify")
        self.assertNotEqual(habits.family("stop second brain"),
                            habits.family("pause second brain"))
        for p, v in (("open spotify", "open"), ("opensportify", "open"),
                     ("opens partify", "open"), ("playfoodscreen", "play"),
                     ("player one", None), ("hope this part", None), ("", None),
                     ("pause it", "pause"), ("quit second brain", "close")):
            self.assertEqual(habits.verb(p), v, p)


class JudgeTest(unittest.TestCase):
    def test_two_clean_uses_make_a_habit(self):
        self.assertEqual(look(table(uses("Open Spotify.", SPOTIFY, 2)), "Open Spotify."),
                         SPOTIFY)
        self.assertIsNone(look(table(uses("Open Spotify.", SPOTIFY, 1)), "Open Spotify."))
        self.assertEqual(look(table(uses("Open Spotify.", SPOTIFY, 1), cfg={"min_uses": 1}),
                              "Open Spotify."), SPOTIFY)

    def test_undone_ones_dont_count(self):
        base = uses("Play Netflix.", NF_PLAY, 2)
        # Paused 5 s after it started: wrong. The latest use wrong holds it back.
        undone = base + [row(30, "Play Netflix.", *NF_PLAY),
                         row(30.08, "Pause Netflix.", *NF_PAUSE)]
        self.assertIsNone(look(table(undone), "Play Netflix."))
        # A clean use after that brings it back (1 wrong of 4: under one in three).
        self.assertEqual(look(table(undone + [row(60, "Play Netflix.", *NF_PLAY)]),
                              "Play Netflix."), NF_PLAY)
        # "terminate" right after, a retry, a second "Hey Jarvis": wrong, never clean.
        for after in (row(0.2, "Terminate.", None, outcome="stopped"),
                      row(0.3, "Open Spotify.", *SPOTIFY)):
            rows = [row(0, "Open Spotify.", *SPOTIFY), after]
            self.assertEqual(habits.judge(rows, now=END)[0][0].status, "wrong", after)
        rows = [row(0, "Open Spotify.", *SPOTIFY, replaced="a second Hey Jarvis")]
        self.assertEqual(habits.judge(rows, now=END)[0][0].status, "wrong")

    def test_too_often_wrong(self):
        rows = []
        for i in range(4):                       # 2 clean, 2 undone: 0.5 > 0.34
            rows.append(row(i * 10, "Play Netflix.", *NF_PLAY))
            if i < 2:
                rows.append(row(i * 10 + 0.1, "Pause Netflix.", *NF_PAUSE))
        rows.append(row(50, "Pause Netflix.", "ignore"))
        self.assertIsNone(look(table(rows), "Play Netflix."))

    def test_problems_and_answers_are_not_clean(self):
        for r in (row(0, "Play Netflix.", *NF_PLAY, outcome="done: Netflix didn't start."),
                  row(0, "Play Netflix.", *NF_PLAY, outcome="failed: no"),
                  row(0, "Play Netflix.", *NF_PLAY, answering="Which show?")):
            got, skipped = habits.judge([r], now=END)
            self.assertTrue(not got or got[0].status == "unclear", r)
        self.assertIsNone(look(table([row(i * 10, "Play Netflix.", *NF_PLAY,
                                          answering="Which?") for i in range(3)]),
                               "Play Netflix."))

    def test_inside_the_retry_window_is_unclear(self):
        r = row(0, "Open Spotify.", *SPOTIFY)
        now = datetime.strptime(r["t"], "%Y-%m-%d %H:%M:%S").timestamp() + 5
        self.assertEqual(habits.judge([r], now=now)[0][0].status, "unclear")

    def test_never_off_the_allowlist(self):
        bad = [("screen_task", {"goal": "send hi to mom"}),
               ("whatsapp_open", {"contact": "Mom"}),
               ("email_draft", {"subject": "x", "body": "y"}),
               ("add_task", {"title": "x"}), ("web_search", {"query": "weather"}),
               ("steps", {"steps": [{"tool": "media", "args": {"action": "pause"}}]}),
               ("answer", {"text": "It's 4 PM."}), ("ignore", {}), ("jarvis_shutdown", {}),
               ("app_control", {"app": "brave", "action": "other", "keys": "ctrl+w"}),
               ("app_control", {"app": "spotify", "action": "like"}),
               ("phone_scene", {"scene": "popcorn", "state": "On"}),
               ("window", {"action": "identify"})]
        rows = []
        for i, (tool, args) in enumerate(bad):
            rows += uses(f"do the thing number {i}", (tool, args), 3, start=i * 100)
        tab = table(rows)
        self.assertEqual(len(tab.phrases) + len(tab.families), 0)
        for i in range(len(bad)):
            self.assertIsNone(look(tab, f"do the thing number {i}"))

    def test_targets_from_the_situation_never(self):
        rows = (uses("Pause the video.", ("media", {"action": "pause", "app": "youtube"}), 3)
                + uses("Pause.", ("media", {"action": "pause"}), 3, start=100)
                + uses("Full screen the video.", ("app_control", {"app": "youtube",
                                                                  "action": "full_screen"}),
                       3, start=200)
                + uses("Play the video I was watching.", ("youtube_play", {"query": "Some Title"}),
                       3, start=300)
                + uses("Let's Spotify volume to 80%.", ("volume", {"direction": "set",
                                                                   "level": 80}), 3,
                       start=400)
                + uses("Transfer my video to my second monitor.",
                       ("window", {"action": "move", "app": "Brave", "monitor": 1}), 3,
                       start=500))
        tab = table(rows)
        self.assertEqual(len(tab.phrases), 0, list(tab.phrases))

    def test_safety_tier_words_never(self):
        tab = table(uses("Quit Second Brain.", ("stop_second_brain", {}), 3)
                    + uses("Like this video on YouTube.", ("open_app", {"name": "YouTube"}),
                           3, start=100))
        self.assertEqual(len(tab.phrases), 0)
        self.assertIsNone(look(tab, "Quit Second Brain."))

    def test_never_one_word(self):
        # "Netflix." / "Spotify." alone: a TV line or an ad says them too (a design rule).
        tab = table(uses("Netflix.", NF_PLAY, 3) + uses("Spotify.", ("spotify_resume", {}),
                                                        3, start=100))
        self.assertIsNone(look(tab, "Netflix."))
        self.assertIsNone(look(tab, "Spotify."))
        self.assertIsNone(look(tab, "OpenCloud."))

    def test_two_different_actions_for_the_words(self):
        rows = uses("Netflix.", NF_PLAY, 2) + uses("Netflix.", NF_PAUSE, 1, start=100)
        self.assertIsNone(look(table(rows), "Netflix."))

    def test_labels_file_can_say_wrong(self):
        rows = uses("Open Spotify.", SPOTIFY, 3)
        labels = {rows[-1]["t"]: "wrong"}
        self.assertIsNone(look(table(rows, labels=labels), "Open Spotify."))

    def test_old_history_is_left_out(self):
        rows = uses("Open Spotify.", SPOTIFY, 3)
        data = habits.build(rows, now=END + 40 * 86400, cfg={"days": 30})
        self.assertEqual(data["phrases"], {})

    def test_second_hearing_words_count_when_close(self):
        rows = uses("Switch teams.", ("theme", {"name": "next"}), 2, alt="Switch themes.")
        tab = table(rows)
        self.assertEqual(look(tab, "Switch themes."), ("theme", {"name": "next"}))
        # A garbled second hearing isn't added.
        rows = uses("Open Spotify.", SPOTIFY, 2, alt="Hope this part is fun!")
        self.assertNotIn(habits.squash("hope this part is fun"), table(rows).raw_phrases)


TG_LINES = [
    "2026-11-21 12:46:06,668 INFO telegram 'Play netflix' -> media {'action': 'play', 'app': 'netflix'}\n",
    "2026-11-21 12:46:07,000 INFO jarvis: something else\n",
    "2026-11-21 12:50:00,000 INFO telegram 'Open Wispr Flow' -> dictate {}\n",
    "2026-11-21 12:55:00,000 INFO telegram 'Play netflix' -> media {'action': 'play', 'app': 'netflix'}\n",
    "2026-11-21 12:55:01,000 INFO telegram: the command failed (RuntimeError)\n",
    "2026-11-21 13:05:00,000 INFO telegram \"Shift brave to 3rd monitor\" -> window {'action': 'move', 'app': 'brave', 'monitor': 3}\n",
    "garbage line\n",
]


class TelegramTest(unittest.TestCase):
    def test_lines_become_rows(self):
        tg = habits.telegram_rows(TG_LINES)
        self.assertEqual([r["heard"] for r in tg],
                         ["Play netflix", "Play netflix", "Shift brave to 3rd monitor"])
        self.assertEqual([r["outcome"] for r in tg], ["done", "failed", "done"])
        self.assertTrue(all(r["source"] == "telegram" for r in tg))      # dictate: phone-blocked

    def test_typed_and_spoken_count_together(self):
        tg = habits.telegram_rows(TG_LINES)
        rows = [row(-60, "Play Netflix.", *NF_PLAY)]
        end = datetime(2026, 11, 22).timestamp()
        tab = habits.Table(habits.build(rows, tg, now=end), {})
        self.assertEqual(look(tab, "play netflix"), NF_PLAY)
        a = tab.raw_phrases["playnetflix"].acts
        self.assertEqual(sum(v[0] for v in a.values()), 2)      # the failed one: unclear


def history():
    """A small history like his: Netflix, Spotify, Wispr Flow, his screens, the speaker."""
    rows = []
    rows += uses("Play Netflix.", NF_PLAY, 3, alt="Play Netflix.")
    rows += uses("Pause Netflix.", NF_PAUSE, 2, start=100)
    rows += uses("Open Spotify.", SPOTIFY, 3, start=200, alt="Open Spotify.")
    rows += uses("Open Wispr Flow.", ("dictate", {}), 2, start=300)
    rows += uses("Play Spotify.", ("spotify_resume", {}), 2, start=400)
    rows += [row(500, "Move Spotify to my third monitor.", "window",
                 {"action": "move", "app": "Spotify", "monitor": 3}),
             row(510, "Shift my Brave to the second monitor.", "window",
                 {"action": "move", "app": "Brave", "monitor": 2}),
             row(520, "Switch my speaker to Sound Slick.", "audio_output",
                 {"device": "Sound Slick"})]
    rows += uses("Play Kesariya.", ("spotify_play", {"query": "Kesariya", "kind": "track"}),
                 1, start=600)
    rows += uses("Play Kesariya on Spotify.", ("spotify_play", {"query": "Kesariya",
                                                                "kind": "track"}),
                 1, start=700)
    return rows


class DecideTest(unittest.TestCase):
    def test_off_until_enabled(self):
        habits.disable()
        self.assertIsNone(habits.decide("Play Netflix."))
        self.assertEqual(habits.LAST["why"], "off")

    def test_a_habit_and_what_the_log_gets(self):
        with Lane(history()):
            got = habits.decide("Hey Jarvis, play Netflix.", "Play Netflix.")
            self.assertEqual(got, NF_PLAY)
            self.assertEqual(habits.LAST["hit"], list(NF_PLAY))
            self.assertEqual(habits.LAST["via"], "phrase")
            self.assertGreaterEqual(habits.LAST["uses"], 3)
            self.assertLess(habits.LAST["ms"], 50)
            got[1]["app"] = "youtube"            # a copy: the table stays as it was
            self.assertEqual(habits.decide("Play Netflix."), NF_PLAY)
            self.assertIsNone(habits.decide("Play something nice."))
            self.assertEqual(habits.LAST["why"], "no habit")

    def test_never_for_answers_unsure_wakes_or_a_waiting_module(self):
        with Lane(history()):
            for kw in ({"answering": True}, {"unsure": True}, {"waiting": True}):
                self.assertIsNone(habits.decide("Play Netflix.", **kw), kw)
            self.assertEqual(habits.decide("Play Netflix."), NF_PLAY)

    def test_both_hearings(self):
        tab = table(history())
        ok = [("Open Spotify.", "Open S45."), ("Open Spotify.", "OpenSportify"),
              ("Opens partify.", "Open Spotify."), ("Play Netflix.", "Play Netflix and"),
              ("Play Netflix.", "Play Netflix."), ("Open Spotify.", None),
              ("Open Spotify.", "  ")]
        for main, alt in ok:
            self.assertIsNotNone(look(tab, main, alt), (main, alt))
        no = [("Play Netflix.", "Pause Netflix."),       # another request
              ("Play Netflix.", "Play the next one."),   # a player request of its own
              ("Open Spotify.", "Hope this part is fun!"),
              ("Play Netflix.", "Boss Netflix"),
              ("Open Spotify.", "Open Spotify and play Kesariya by Arijit Singh now"),
              ("Play Netflix.", "Play Spotify.")]        # both habits, different ones
        for main, alt in no:
            self.assertIsNone(look(tab, main, alt), (main, alt))

    def test_words_that_dont_ask_or_ask_for_a_tier(self):
        tab = table(history())
        self.assertIsNone(look(tab, "Open Spotify.", "Open Spotify and delete it"))
        self.assertIsNone(look(tab, "Open Spotify.", "Open, like this video"))

    def test_the_app_must_be_playing_to_pause_it(self):
        tab = table(history())
        self.assertEqual(look(tab, "Pause Netflix.", None, st(item("netflix"))), NF_PAUSE)
        self.assertEqual(look(tab, "Pause Netflix.", None, st(item("browser"))), NF_PAUSE)
        self.assertEqual(look(tab, "Pause Netflix.", None, None), NF_PAUSE)  # unknown
        self.assertIsNone(look(tab, "Pause Netflix.", None, st(item("spotify"))))
        self.assertIsNone(look(tab, "Pause Netflix.", None, st(item("netflix", "Paused"))))
        self.assertEqual(look(tab, "Pause Netflix.", None, st(ok=False)), NF_PAUSE)
        # Playing needs nothing playing: tools._media opens or asks.
        self.assertEqual(look(tab, "Play Netflix.", None, st()), NF_PLAY)

    def test_families(self):
        tab = table(history())
        for text in ("Resume Netflix.", "Watch Netflix.", "Continue the Netflix.",
                     "Launch Spotify.", "Open my Spotify.", "Open the Spotify app."):
            self.assertIsNotNone(look(tab, text), text)
        # Its own history stands against it: Claude decides.
        rows = history() + [row(900, "Watch Netflix.", *NF_PAUSE)]
        self.assertIsNone(look(table(rows), "Watch Netflix."))

    def test_templates(self):
        tab = table(history())
        cases = {
            "Move Spotify to the second monitor.": ("window", {"action": "move", "app":
                                                               "Spotify", "monitor": 2}),
            "Shift my Brave browser to 3rd screen.": ("window", {"action": "move", "app":
                                                                 "Brave", "monitor": 3}),
            "Move Spotify to monitor 1.": ("window", {"action": "move", "app": "Spotify",
                                                      "monitor": 1}),
            "Change the audio to sound slick.": ("audio_output", {"device": "Sound Slick"}),
            "Switch the speaker to Soundslick.": ("audio_output", {"device": "Sound Slick"}),
            "Play Kesariya on Spotify.": ("spotify_play", {"query": "Kesariya",
                                                           "kind": "track"}),
            "Put on Kesariya.": ("spotify_play", {"query": "Kesariya", "kind": "track"}),
            "Open Spotify on the third monitor.": ("open_app", {"name": "Spotify",
                                                                "monitor": 3}),
        }
        for text, want in cases.items():
            self.assertEqual(look(tab, text), want, text)
        for text in ("Move Telegram to the second monitor.",     # never opened or moved
                     "Move Spotify to the fifth monitor.", "Move Spotify to my monitor.",
                     "Change the audio to headphones.", "Play Kesariya on YouTube.",
                     "Play Netflix on the third monitor.",        # media takes no monitor
                     "Open Spotify on the ninth monitor."):
            self.assertIsNone(look(tab, text), text)
        off = habits.Table(habits.build(history(), now=END), {"templates": False})
        self.assertIsNone(look(off, "Move Spotify to the second monitor."))
        self.assertEqual(look(off, "Play Netflix."), NF_PLAY)

    def test_a_tampered_file_gives_nothing_off_the_allowlist(self):
        good = habits.build(uses("Open Spotify.", SPOTIFY, 2), now=END)
        evil = json.loads(json.dumps(good))
        e = evil["phrases"]["openspotify"]
        for tool, args in (("screen_task", {"goal": "send hi"}), ("whatsapp_open", {}),
                           ("app_control", {"app": "brave", "action": "other",
                                            "keys": "ctrl+w"}),
                           ("open_app", {"name": "uninstall tool"}),
                           ("jarvis_shutdown", {})):
            e["actions"] = [{"tool": tool, "args": args, "clean": 9, "wrong": 0,
                             "unclear": 0}]
            self.assertIsNone(look(habits.Table(evil, {}), "Open Spotify."), tool)
        self.assertIsNone(look(habits.Table({"phrases": "x"}, {}), "Open Spotify."))
        self.assertIsNone(look(habits.Table(None, {}), "Open Spotify."))

    def test_reloads_when_the_file_changes(self):
        with Lane(uses("Open Spotify.", SPOTIFY, 2)) as lane:
            self.assertIsNone(habits.decide("Play Netflix."))
            habits.write(habits.build(history(), now=END), lane.path)
            st_ = os.stat(lane.path)
            os.utime(lane.path, (st_.st_atime, st_.st_mtime + 5))
            self.assertEqual(habits.decide("Play Netflix."), NF_PLAY)
            os.remove(lane.path)
            self.assertIsNone(habits.decide("Play Netflix."))       # gone: empty table

    def test_fast(self):
        tab = table(history())
        texts = ["Play Netflix.", "Open Spotify.", "Move Spotify to the second monitor.",
                 "he said something on tv", "Pause the video.", "What time is it?"]
        t = time.perf_counter()
        for _ in range(100):
            for x in texts:
                habits.decide_with(tab, x, x, None)
        per = (time.perf_counter() - t) / 600
        self.assertLess(per, 0.002)


DICTATE = ("dictate", {})
CLAUDE = ("open_app", {"name": "Claude"})
REVIEW = ("second_brain_control", {"action": "review", "text": "day"})


def undo(m, heard="Play Netflix.", pair=NF_PLAY):
    """A use and a pause 5 s later: wrong."""
    return [row(m, heard, *pair), row(m + 0.08, "Pause Netflix.", *NF_PAUSE)]


class ClassesTest(unittest.TestCase):
    """2026-11-22 (owner: "commands that I have given which have appeared more than once
    ... turn them into an auto prerecorded command"): the classes added that day."""

    # ---- a proven phrase isn't held back by one undo ----

    def test_a_proven_phrase_survives_one_undo(self):
        rows = uses("Play Netflix.", NF_PLAY, 6) + undo(100)
        self.assertEqual(look(table(rows), "Play Netflix."), NF_PLAY)
        # Proven needs proven_uses clean ones: 5 isn't enough (the old rule).
        self.assertIsNone(look(table(uses("Play Netflix.", NF_PLAY, 5) + undo(100)),
                               "Play Netflix."))
        self.assertIsNone(look(table(rows, cfg={"proven_uses": 0}), "Play Netflix."))

    def test_two_undos_in_a_row_still_hold_it(self):
        rows = uses("Play Netflix.", NF_PLAY, 8) + undo(100) + undo(120)
        self.assertIsNone(look(table(rows), "Play Netflix."))
        # Clean again: back.
        self.assertEqual(look(table(rows + [row(140, "Play Netflix.", *NF_PLAY)]),
                              "Play Netflix."), NF_PLAY)

    def test_not_proven_when_claude_ever_did_something_else(self):
        rows = uses("Play Netflix.", NF_PLAY, 8)
        rows += [row(90, "Play Netflix.", *NF_PAUSE)]      # once Claude paused it
        rows += uses("Play Netflix.", NF_PLAY, 2, start=100) + undo(130)
        self.assertIsNone(look(table(rows), "Play Netflix."))

    def test_not_proven_when_undone_too_often(self):
        rows = []
        for i in range(6):                          # 6 clean, 4 undone: 0.4 > 0.34
            rows += uses("Play Netflix.", NF_PLAY, 1, start=i * 20)
            if i < 3:
                rows += undo(i * 20 + 10)
        rows += undo(200)
        self.assertIsNone(look(table(rows), "Play Netflix."))

    def test_an_old_file_without_recent_stays_strict(self):
        data = habits.build(uses("Play Netflix.", NF_PLAY, 7) + undo(100), now=END)
        for store in ("phrases", "families"):
            for e in data[store].values():
                e.pop("recent", None)
        self.assertIsNone(look(habits.Table(data, {}), "Play Netflix."))

    # ---- a hearing that sounds like a habit ----

    def test_sounds_like_a_habit_word_by_word(self):
        rows = uses("Open Wispr Flow.", DICTATE, 3)
        tab = table(rows)
        self.assertEqual(look(tab, "Open, Whisper Flow.", "Open whisper flow."), DICTATE)
        hit, _ = habits.decide_with(tab, "Open Whisper Flow.")
        self.assertEqual(hit.via, "soundalike")
        # Another first word, another word count, or a word that doesn't sound like it.
        for text in ("Close Whisper Flow.", "Open Whisper Flow now please today.",
                     "Open Vista Flow.", "Open Whisper Glow Stick."):
            self.assertIsNone(look(tab, text), text)
        self.assertIsNone(look(table(rows, cfg={"soundalike": False}),
                               "Open Whisper Flow."))

    def test_sounds_like_but_its_own_history_says_no(self):
        rows = uses("Open Wispr Flow.", DICTATE, 3)
        # These words were undone last time.
        held = rows + [row(100, "Open Whisper Flow.", *DICTATE),
                       row(100.05, "Terminate.", None, outcome="stopped")]
        self.assertIsNone(look(table(held), "Open Whisper Flow."))
        # Claude did something else with these words.
        other = rows + [row(100, "Open Whisper Flow.", "open_app",
                            {"name": "Whisper Flow"})]
        self.assertIsNone(look(table(other), "Open Whisper Flow."))

    def test_sounds_like_counts_undos_together(self):
        rows = uses("Open Wispr Flow.", DICTATE, 3)
        # Its own words: 1 clean, 1 undone; with the habit's 3 clean: 1 of 5, fine.
        rows += [row(100, "Open Whisper Flow.", *DICTATE),
                 row(100.05, "Terminate.", None, outcome="stopped"),
                 row(120, "Open Whisper Flow.", *DICTATE)]
        self.assertEqual(look(table(rows), "Open Whisper Flow."), DICTATE)

    def test_sounds_like_must_name_the_target(self):
        tab = table(uses("Open Claude.", CLAUDE, 3))
        self.assertEqual(look(tab, "Open Cloud."), CLAUDE)          # Claude's mishearing
        self.assertIsNone(look(tab, "Open Clock."))

    def test_sounds_like_two_habits_means_claude(self):
        rows = uses("Open Claude.", CLAUDE, 3) + \
            uses("Open Cloudy.", ("open_app", {"name": "Cloudy"}), 3, start=100)
        self.assertIsNone(look(table(rows), "Open Clowdy."))

    # ---- open <an app he has opened> ----

    def test_open_an_app_he_opens(self):
        rows = [row(0, "Open YouTube.", "open_app", {"name": "YouTube"}),
                row(20, "Launch the YouTube app.", "open_app", {"name": "YouTube"})]
        tab = table(rows)
        want = ("open_app", {"name": "YouTube"})
        for text in ("Open up YouTube.", "Open my YouTube.", "Open YouTube app."):
            self.assertEqual(look(tab, text), want, text)
        hit, _ = habits.decide_with(tab, "Open up YouTube.")
        self.assertEqual(hit.via, "open")
        self.assertEqual(look(tab, "Open up YouTube on the second monitor."),
                         ("open_app", {"name": "YouTube", "monitor": 2}))
        # Opened once only, or never: Claude.
        once = table([row(0, "Open YouTube.", "open_app", {"name": "YouTube"})])
        self.assertIsNone(look(once, "Open up YouTube."))
        self.assertIsNone(look(tab, "Open up Telegram."))
        self.assertIsNone(look(table(rows, cfg={"templates": False}), "Open up YouTube."))

    def test_open_by_its_usual_mishearing(self):
        rows = uses("Open Claude.", CLAUDE, 1) + [row(20, "Launch Claude.", *CLAUDE)]
        self.assertEqual(look(table(rows), "Open up cloud."), CLAUDE)

    def test_open_held_by_its_own_words(self):
        rows = [row(0, "Open YouTube.", "open_app", {"name": "YouTube"}),
                row(20, "Launch YouTube.", "open_app", {"name": "YouTube"}),
                row(40, "Open up YouTube.", "media", {"action": "play", "app": "youtube"})]
        self.assertIsNone(look(table(rows), "Open up YouTube."))

    def test_window_move_by_the_apps_usual_mishearing(self):
        tab = table(history())
        self.assertEqual(look(tab, "Shift my song to the first monitor."),
                         ("window", {"action": "move", "app": "Spotify", "monitor": 1}))

    # ---- Second Brain's fixed panel buttons ----

    def test_second_brain_review_becomes_a_habit(self):
        rows = uses("Review my day.", REVIEW, 2)
        self.assertEqual(look(table(rows), "Review my day."), REVIEW)

    def test_second_brain_only_safe_buttons(self):
        for args in ({"action": "clear", "text": ""}, {"action": "search", "text": "x"},
                     {"action": "note", "text": "buy milk"},
                     {"action": "review", "text": "my whole life"}):
            self.assertFalse(habits.valid("second_brain_control", args), args)
        self.assertTrue(habits.valid("second_brain_control",
                                     {"action": "pause", "text": ""}))
        rows = uses("Clear Second Brain.", ("second_brain_control",
                                            {"action": "clear", "text": ""}), 3)
        self.assertIsNone(look(table(rows), "Clear Second Brain."))

    def test_second_brain_needs_its_own_forms(self):
        # Words Second Brain's own forms don't read as that button: never a habit.
        rows = uses("Do the daily thing.", REVIEW, 3)
        self.assertIsNone(look(table(rows), "Do the daily thing."))
        tab = table(uses("Review my day.", REVIEW, 2))
        with mock.patch("jarvis.secondbrain.intent", return_value=None):
            self.assertIsNone(look(tab, "Review my day."))


class BuilderTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="habits_build_"))
        with open(self.dir / "command_log.jsonl", "w", encoding="utf-8") as f:
            for r in history():
                f.write(json.dumps(r) + "\n")
        (self.dir / "jarvis.log").write_text("".join(TG_LINES), encoding="utf-8")
        (self.dir / "confirmed.jsonl").write_text("", encoding="utf-8")

    def tearDown(self):
        habits.stop()
        habits.disable()
        habits._TABLE = None
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_build_from_a_folder(self):
        data = habits.build_from(self.dir, now=datetime(2026, 11, 22).timestamp())
        self.assertEqual(data["counts"]["telegram"], 3)
        self.assertIn("playnetflix", data["phrases"])
        self.assertIn("skipped", data)

    def test_the_thread_builds_writes_loads_and_stops(self):
        out = self.dir / "habits.json"
        busy = threading.Event()
        busy.set()
        clock = mock.patch.object(habits, "clock", lambda: END)
        clock.start()
        self.addCleanup(clock.stop)
        habits.enable({"start_delay_s": 0.0, "check_s": 0.05, "reload_check_s": 0.0},
                      path=out)
        habits.start(busy=busy.is_set, data_dir=self.dir)
        time.sleep(0.3)
        self.assertFalse(out.exists())               # never while a command runs
        busy.clear()
        for _ in range(100):
            if out.exists():
                break
            time.sleep(0.05)
        self.assertTrue(out.exists())
        self.assertEqual(habits.decide("Play Netflix."), NF_PLAY)
        habits.stop()
        self.assertIsNone(habits._thread)


class ReplayTest(unittest.TestCase):
    def test_prequential_replay_never_disagrees_here(self):
        rows = history() + [row(800, "Play Netflix.", *NF_PLAY),
                            row(810, "Open Spotify.", *SPOTIFY),
                            row(820, "What time is it?", "answer", {"text": "4 PM"}),
                            row(830, "Play Netflix.", "ignore", source="model")]
        rep = habits.replay(rows, cfg={})
        self.assertGreaterEqual(rep["decided"], 4)
        # The ignored "Play Netflix." (a TV line, say) is the one disagreement on record.
        self.assertEqual(rep["disagree"], 1)
        self.assertEqual(rep["disagreements"][0]["actual"][0], "ignore")
        rep = habits.replay(rows[:-1], cfg={})
        self.assertEqual(rep["disagree"], 0)

    def test_state_from_a_logged_context(self):
        s = habits.state_from_context(
            "Right now: Playing: Netflix in Brave. Paused: Spotify (Lana - Song). In front: "
            "VLC (video player), x.mkv - VLC media player. Screens ...")
        self.assertEqual([(i.site, i.status) for i in s.sessions],
                         [("netflix", "Playing"), ("spotify", "Paused")])
        self.assertTrue(s.player_open)
        self.assertIsNone(habits.state_from_context(None))


def wired_app():
    a, mod = make_app(("answer", {"text": "from Claude"}))
    a._run_plan = mock.Mock(side_effect=lambda plan, *x, **k: plan.run())
    a._resume_after = mock.Mock(return_value=False)
    a._ran = mock.Mock()
    a._pace = mock.Mock(return_value=(0.0, 0.0))
    a._take_agent_report = mock.Mock()
    a._feed_second_brain = mock.Mock()
    a._starts_media = mock.Mock(return_value=False)
    a.tools.plan = mock.Mock(side_effect=lambda n, args: Plan(n, lambda: None))
    return a, mod


def run(a, mod, text, meta=None, pending=None):
    entry = {}
    with mock.patch.object(mod.time, "sleep"):
        a._decide_and_act(text, 0, pending, entry, dict({"strong": True}, **(meta or {})))
    return entry


class AppWiringTest(unittest.TestCase):
    def test_a_habit_skips_claude(self):
        a, mod = wired_app()
        with Lane(history()):
            entry = run(a, mod, "Open Spotify.", {"alt": "Open S45."})
        a.brain.decide.assert_not_called()
        self.assertEqual((entry["tool"], entry["args"], entry["source"], entry["brain"]),
                         ("open_app", {"name": "Spotify"}, "habit", "habit"))
        self.assertEqual(entry["habit"]["hit"], list(SPOTIFY))
        self.assertEqual(entry["model_ms"], 0)
        self.assertTrue(entry["outcome"].startswith("done"))

    def test_claude_when_its_not_a_habit_or_not_the_time(self):
        cases = [("Play something nice.", {}, None),
                 ("Open Spotify.", {"unsure": True}, None),
                 ("Open Spotify.", {}, {"question": "Which?", "request": "x",
                                         "at": time.monotonic()})]
        for text, meta, pending in cases:
            a, mod = wired_app()
            with Lane(history()):
                entry = run(a, mod, text, meta, pending)
            a.brain.decide.assert_called_once()
            self.assertNotEqual(entry.get("source"), "habit", (text, meta))

    def test_not_while_a_module_waits_for_an_answer(self):
        a, mod = wired_app()
        a.extras_on = True
        from jarvis import extras
        with Lane(history()), mock.patch.object(extras, "_on", True), \
                mock.patch.object(extras, "waiting", return_value=True), \
                mock.patch.object(extras, "answer_pending", return_value=None), \
                mock.patch.object(extras, "match", return_value=None), \
                mock.patch.object(extras, "asks", return_value=None), \
                mock.patch("jarvis.fastlane.enabled", return_value=False):
            run(a, mod, "Open Spotify.")
        a.brain.decide.assert_called_once()

    def test_the_fast_lane_goes_first(self):
        a, mod = wired_app()
        a.extras_on = True
        from jarvis import extras, fastlane
        with Lane(history()), mock.patch.object(extras, "_on", True), \
                mock.patch.object(extras, "answer_pending", return_value=None), \
                mock.patch.object(extras, "match", return_value=None), \
                mock.patch.object(fastlane, "enabled", return_value=True), \
                mock.patch.object(fastlane, "snapshot", return_value=st()), \
                mock.patch.object(fastlane, "decide",
                                  return_value=("media", {"action": "play"})):
            entry = run(a, mod, "Play Netflix.")
        self.assertEqual(entry["source"], "fast")
        a.brain.decide.assert_not_called()

    def test_typed_words_from_telegram(self):
        a, _ = wired_app()
        with Lane(history()):
            self.assertEqual(a._decide_words("Play netflix"), NF_PLAY)
            a.brain.decide.assert_not_called()
            a._decide_words("what's the time")
        a.brain.decide.assert_called_once()

    def test_typed_words_get_the_fast_lane_first(self):
        # Telegram's "Next" x5 on 2026-11-21 each took Claude ~2 s.
        a, _ = wired_app()
        a.extras_on = True
        from jarvis import extras, fastlane
        with Lane(history()), mock.patch.object(extras, "_on", True), \
                mock.patch.object(extras, "match", return_value=None), \
                mock.patch.object(extras, "waiting", return_value=False), \
                mock.patch.object(fastlane, "enabled", return_value=True), \
                mock.patch.object(fastlane, "snapshot", return_value=st(item("spotify"))):
            self.assertEqual(a._decide_words("Next"), ("media", {"action": "next"}))
            self.assertEqual(a._decide_words("Play netflix"), NF_PLAY)
        a.brain.decide.assert_not_called()


class ExtrasWaitingTest(unittest.TestCase):
    def test_waiting(self):
        import types
        from jarvis import extras
        mod = types.ModuleType("jarvis.routines")
        mod.waiting, mod.answer = (lambda: True), (lambda text: None)
        broken = types.ModuleType("jarvis.timers")
        broken.waiting = mock.Mock(side_effect=RuntimeError("boom"))
        broken.answer = lambda text: None
        for mods, on, want in (({"routines": mod}, True, True),
                               ({"routines": mod}, False, False),
                               ({"timers": broken}, True, False)):
            with mock.patch.object(extras, "MODULES", tuple(mods)), \
                    mock.patch.dict(extras._loaded, mods, clear=True), \
                    mock.patch.object(extras, "_on", on):
                with self.assertLogs("jarvis.extras", "ERROR") if broken in mods.values() \
                        else _nothing():
                    self.assertEqual(extras.waiting(), want)


class _nothing:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def test_off_means_claude(self):
        a, mod = wired_app()
        habits.disable()
        run(a, mod, "Open Spotify.")
        a.brain.decide.assert_called_once()


class SignatureTest(unittest.TestCase):
    """Rebuild only for new commands (2026-11-21 14:22-14:52: jarvis.log grows with every
    line, so its size alone rebuilt every 10 minutes for nothing)."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "command_log.jsonl").write_text("", encoding="utf-8")
        self.log = self.dir / "jarvis.log"
        self.log.write_text("2026-11-21 14:00:00,000 INFO startup: ready\n", encoding="utf-8")
        p = mock.patch.dict(habits._TG_SEEN, {"offset": 0, "count": 0})
        p.start()
        self.addCleanup(p.stop)

    def add(self, line):
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def test_plain_log_lines_change_nothing(self):
        a = habits._signature(self.dir)
        self.add("2026-11-21 14:01:00,000 INFO mic: Wispr Flow is recording")
        self.assertEqual(habits._signature(self.dir), a)

    def test_a_rewrite_in_place_changes_nothing_a_new_command_does(self):
        cl = self.dir / "command_log.jsonl"
        cl.write_text('{"heard": "Play Netflix."}\n', encoding="utf-8")
        a = habits._signature(self.dir)
        # the learning loop rewrites a row with a label: same commands, new size and time
        time.sleep(0.02)
        cl.write_text('{"heard": "Play Netflix.", "confirmed": "right"}\n', encoding="utf-8")
        self.assertEqual(habits._signature(self.dir), a)
        with open(cl, "a", encoding="utf-8") as f:
            f.write('{"heard": "Open Spotify."}\n')
        self.assertNotEqual(habits._signature(self.dir), a)

    def test_a_telegram_command_counts(self):
        a = habits._signature(self.dir)
        self.add("2026-11-21 14:02:00,000 INFO telegram 'Next' -> media {'action': 'next'}")
        b = habits._signature(self.dir)
        self.assertNotEqual(b, a)
        self.assertEqual(b[-1], ("telegram", 1))

    def test_a_half_written_line_waits_and_a_rotated_log_starts_over(self):
        with open(self.log, "a", encoding="utf-8") as f:
            f.write("2026-11-21 14:03:00,000 INFO telegram 'Pause' -> media")
        self.assertEqual(habits._signature(self.dir)[-1], ("telegram", 0))
        self.add(" {'action': 'pause'}")
        self.assertEqual(habits._signature(self.dir)[-1], ("telegram", 1))
        self.log.write_text("2026-11-21 15:00:00,000 INFO telegram 'Next' -> media {}\n",
                            encoding="utf-8")                  # rotated: a short new file
        self.assertEqual(habits._signature(self.dir)[-1], ("telegram", 2))


if __name__ == "__main__":
    unittest.main()


class OpenGenericTest(unittest.TestCase):
    def test_generic_nouns_are_not_apps(self):
        from jarvis import habits
        for words in ("music", "song", "music app", "player", "browser"):
            self.assertIn(habits.squash(words), habits._OPEN_NOT_NAMES, words)
